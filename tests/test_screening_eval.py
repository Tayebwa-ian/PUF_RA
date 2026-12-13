"""Stage-2 tests for the screening core rework (BUG-016b).

Covers: query_llm (LLMCallResult mapping, temperature/response_format
passthrough, <thinking> parsing, defensive usage parsing), _extract_json
(including thinking-block drafts that must not shadow the final answer),
get_papers (v2 junction schema, None/empty full corpus), screen_to_jsonl
(provenance fields, models snapshot, P3 unconstrained output, retry
exhaustion, dry-run records, atomic-write failure semantics, timeout
passthrough, crash-safety and resume: DB checkpoints, run-key done-set,
partial out-file reuse and refusal, partial-resume note, no-op re-run),
and the end-to-end screen -> JSONL -> ingest round-trip on the v2 schema.

All LLM calls use a mocked client — no network.
"""

import json
import sqlite3
import threading
import time
from types import SimpleNamespace

import pytest

screening = pytest.importorskip("src.screening")
from config.prompts import PROMPT_MAP, PROMPT_RESPONSE_FORMATS, get_response_format
from src import eval_store
from src.db import get_connection
from src.db_schema import create_schema

JSONL_PROVENANCE_FIELDS = [
    "base_url",
    "models_snapshot",
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "reasoning_tokens",
    "cached_prompt_tokens",
    "system_fingerprint",
    "latency_ms",
]

VALID_RESULT = {
    "decision": "in-scope",
    "relevance_score": 0.9,
    "confidence": 0.9,
    "techniques": ["power analysis"],
    "rationale": "side-channel attack",
}


# ---------------------------------------------------------------------------
# Fake OpenAI-compatible client
# ---------------------------------------------------------------------------

def _fake_response(content, usage, model="model-x", fingerprint="fp-123", finish_reason="stop"):
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=content),
                                 finish_reason=finish_reason)],
        usage=usage,
        model=model,
        system_fingerprint=fingerprint,
    )


def _fake_usage(
    prompt_tokens=10,
    completion_tokens=20,
    total_tokens=30,
    reasoning_tokens=5,
    cached_tokens=2,
):
    return SimpleNamespace(
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        completion_tokens_details=SimpleNamespace(reasoning_tokens=reasoning_tokens),
        prompt_tokens_details=SimpleNamespace(cached_tokens=cached_tokens),
    )


def _fake_client(content=VALID_RESULT, **kwargs):
    """Build a fake client; returns (client, captured) where captured
    collects one dict of kwargs per create() call and one per models.list()."""
    call_json = json.dumps(content) if not isinstance(content, str) else content
    usage = kwargs.get("usage", _fake_usage())
    model = kwargs.get("model", "model-x")
    fingerprint = kwargs.get("fingerprint", "fp-123")
    response_override = kwargs.get("response")
    captured: dict = {"create_calls": [], "models_list_calls": 0}

    def create(**ckwargs):
        captured["create_calls"].append(dict(ckwargs))
        if response_override is not None:
            return response_override
        return _fake_response(call_json, usage, model=model, fingerprint=fingerprint)

    def models_list():
        captured["models_list_calls"] += 1
        return SimpleNamespace(data=[])

    client = SimpleNamespace(
        base_url="http://fake.test/v1",
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
        models=SimpleNamespace(list=models_list),
    )
    return client, captured


# ---------------------------------------------------------------------------
# v2 junction DB fixture helper
# ---------------------------------------------------------------------------

def _seed_v2(conn, n_papers=3, n_queries=2):
    """Seed queries + papers + paper_queries (v2 junction schema).

    Papers 1..n_papers all linked to query 1; paper 2 also linked to query 2.
    """
    create_schema(conn)
    for q in range(1, n_queries + 1):
        conn.execute(
            "INSERT INTO queries (id, platform, query_text) VALUES (?, ?, ?)",
            (q, "acm", f"query {q}"),
        )
    for i in range(1, n_papers + 1):
        conn.execute(
            "INSERT INTO papers (id,title,authors,year,abstract,publication_title,doi) "
            "VALUES (?,?,?,?,?,?,?)",
            (i, f"P{i}", "A", 2020, f"abstract {i}", "V", f"10.0/{i}"),
        )
    for i in range(1, n_papers + 1):
        conn.execute(
            "INSERT INTO paper_queries (paper_id, query_id) VALUES (?, ?)", (i, 1)
        )
    conn.execute("INSERT INTO paper_queries (paper_id, query_id) VALUES (2, 2)")
    conn.commit()


# ---------------------------------------------------------------------------
# query_llm
# ---------------------------------------------------------------------------

def test_query_llm_maps_result_and_provenance():
    client, captured = _fake_client()
    call = screening.query_llm(
        client, "model-x", "SYS", "Title T", "Abstract A",
        temperature=0.0, response_format="json_object",
    )
    assert call.result == VALID_RESULT
    assert call.model == "model-x"
    assert call.prompt_tokens == 10
    assert call.completion_tokens == 20
    assert call.total_tokens == 30
    assert call.reasoning_tokens == 5
    assert call.cached_prompt_tokens == 2
    assert call.system_fingerprint == "fp-123"
    assert isinstance(call.latency_ms, int)
    assert call.latency_ms >= 0
    kwargs = captured["create_calls"][0]
    assert kwargs["model"] == "model-x"
    assert kwargs["temperature"] == 0.0
    assert kwargs["response_format"] == {"type": "json_object"}


def test_query_llm_omits_response_format_when_none():
    client, captured = _fake_client()
    screening.query_llm(
        client, "m", "SYS", "T", "A", temperature=0.0, response_format=None
    )
    kwargs = captured["create_calls"][0]
    assert "response_format" not in kwargs
    assert kwargs["temperature"] == 0.0


def test_query_llm_parses_thinking_prefixed_json():
    content = (
        "<thinking>step by step reasoning here</thinking> "
        + json.dumps(VALID_RESULT)
    )
    client, _ = _fake_client(content=content)
    call = screening.query_llm(client, "m", "SYS", "T", "A", response_format=None)
    assert call.result == VALID_RESULT


def test_query_llm_garbage_response_raises_runtime_error():
    client, _ = _fake_client(content="no json here at all, sorry")
    with pytest.raises(RuntimeError):
        screening.query_llm(client, "m", "SYS", "T", "A")


def test_query_llm_parse_failure_logs_raw_diagnostic(capsys):
    # 200-OK, untruncated response with no parseable JSON: the RuntimeError
    # must propagate unchanged and a bounded raw-response diagnostic must be
    # logged to stdout (what the model actually returned).
    content = "I cannot classify this paper."
    client, _ = _fake_client(content=content, usage=_fake_usage(completion_tokens=42))
    with pytest.raises(RuntimeError, match="Model response contains no valid JSON object"):
        screening.query_llm(client, "m", "SYS", "T", "A")
    out = capsys.readouterr().out
    assert "JSON parse failure diagnostic" in out
    assert "finish_reason='stop'" in out
    assert "completion_tokens=42" in out
    assert "content_len=" in out
    assert f"content_prefix={content[:800]!r}" in out


def test_query_llm_parse_failure_diagnostic_shows_reasoning_field(capsys):
    # A message carrying a `reasoning` attribute surfaces it as present.
    content = "I cannot classify this paper."
    response = SimpleNamespace(
        choices=[SimpleNamespace(
            message=SimpleNamespace(content=content, reasoning="thinking..."),
            finish_reason="stop",
        )],
        usage=_fake_usage(completion_tokens=42),
        model="model-x",
        system_fingerprint="fp-123",
    )
    client, _ = _fake_client(response=response)
    with pytest.raises(RuntimeError, match="Model response contains no valid JSON object"):
        screening.query_llm(client, "m", "SYS", "T", "A")
    out = capsys.readouterr().out
    assert "JSON parse failure diagnostic" in out
    assert "reasoning_field=present" in out


def test_query_llm_success_does_not_log_diagnostic(capsys):
    client, _ = _fake_client()
    call = screening.query_llm(client, "m", "SYS", "T", "A")
    assert call.result == VALID_RESULT
    assert "JSON parse failure diagnostic" not in capsys.readouterr().out


def test_query_llm_falls_back_to_requested_model_when_not_echoed():
    client, _ = _fake_client(model=None)
    call = screening.query_llm(client, "requested-model", "SYS", "T", "A")
    assert call.model == "requested-model"


def test_query_llm_usage_absent_maps_to_zeros_and_none():
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(VALID_RESULT)))],
        model="model-x",
        system_fingerprint="fp-123",
    )
    # No `usage` attribute at all - pins the getattr(response, "usage", None) path.
    assert not hasattr(response, "usage")
    client, _ = _fake_client(response=response)
    call = screening.query_llm(client, "m", "SYS", "T", "A")
    assert call.result == VALID_RESULT
    assert call.prompt_tokens == 0
    assert call.completion_tokens == 0
    assert call.total_tokens == 0
    assert call.reasoning_tokens is None
    assert call.cached_prompt_tokens is None


def test_query_llm_usage_without_details_maps_core_tokens_only():
    usage = SimpleNamespace(prompt_tokens=10, completion_tokens=20, total_tokens=30)
    # Details objects genuinely absent, not set to None.
    assert not hasattr(usage, "completion_tokens_details")
    assert not hasattr(usage, "prompt_tokens_details")
    response = SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(VALID_RESULT)))],
        usage=usage,
        model="model-x",
        system_fingerprint="fp-123",
    )
    client, _ = _fake_client(response=response)
    call = screening.query_llm(client, "m", "SYS", "T", "A")
    assert call.prompt_tokens == 10
    assert call.completion_tokens == 20
    assert call.total_tokens == 30
    assert call.reasoning_tokens is None
    assert call.cached_prompt_tokens is None


# ---------------------------------------------------------------------------
# TASK-018 step 1: reasoning-model support (max_tokens / reasoning_effort / truncation)
# ---------------------------------------------------------------------------

def test_query_llm_passes_max_tokens_and_reasoning_effort():
    client, captured = _fake_client()
    screening.query_llm(
        client, "m", "SYS", "T", "A",
        max_tokens=4096, reasoning_effort="low",
    )
    kwargs = captured["create_calls"][0]
    assert kwargs["max_tokens"] == 4096
    assert kwargs["extra_body"] == {"reasoning_effort": "low"}


def test_query_llm_omits_max_tokens_and_extra_body_by_default():
    client, captured = _fake_client()
    screening.query_llm(client, "m", "SYS", "T", "A")
    kwargs = captured["create_calls"][0]
    assert "max_tokens" not in kwargs
    assert "extra_body" not in kwargs


def test_query_llm_truncated_response_raises():
    # finish_reason="length" makes truncation a retryable per-paper failure.
    response = _fake_response(json.dumps(VALID_RESULT), _fake_usage(), finish_reason="length")
    client, _ = _fake_client(response=response)
    with pytest.raises(RuntimeError, match=r"(?i)truncat|length"):
        screening.query_llm(client, "m", "SYS", "T", "A")


def test_screen_to_jsonl_threads_max_tokens_and_reasoning_effort(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "evals_reasoning.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], prompt_id="P1",
            max_tokens=4096, reasoning_effort="low",
        )
        assert n == 2
    finally:
        conn.close()
    assert captured["create_calls"]
    for kwargs in captured["create_calls"]:
        assert kwargs["max_tokens"] == 4096
        assert kwargs["extra_body"] == {"reasoning_effort": "low"}


def test_screen_to_jsonl_response_format_override_none(tmp_path):
    # P1 defaults to json_object; the "none" override drops it for every call.
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "evals_none.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], prompt_id="P1",
            response_format_override="none",
        )
        assert n == 2
    finally:
        conn.close()
    assert captured["create_calls"]
    for kwargs in captured["create_calls"]:
        assert "response_format" not in kwargs


def test_screen_to_jsonl_response_format_override_json_object_on_p3(tmp_path):
    # P3 defaults to unconstrained; the "json_object" override forces it.
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "evals_p3_forced.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], prompt_id="P3",
            response_format_override="json_object",
        )
        assert n == 2
    finally:
        conn.close()
    assert captured["create_calls"]
    for kwargs in captured["create_calls"]:
        assert kwargs["response_format"] == {"type": "json_object"}


def test_screen_to_jsonl_invalid_reasoning_effort_raises(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "bad_effort.jsonl"
        with pytest.raises(ValueError, match="reasoning_effort"):
            screening.screen_to_jsonl(
                conn, client, "m", "SYS", out, [1], prompt_id="P1",
                reasoning_effort="ultra",
            )
    finally:
        conn.close()
    assert captured["create_calls"] == []
    assert not out.exists()


def test_screen_to_jsonl_invalid_response_format_override_raises(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "bad_format.jsonl"
        with pytest.raises(ValueError, match="response_format_override"):
            screening.screen_to_jsonl(
                conn, client, "m", "SYS", out, [1], prompt_id="P1",
                response_format_override="text",
            )
    finally:
        conn.close()
    assert captured["create_calls"] == []
    assert not out.exists()


def test_screen_to_jsonl_non_positive_max_tokens_raises(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        for bad in (0, -5):
            out = tmp_path / f"bad_maxtok_{bad}.jsonl"
            with pytest.raises(ValueError, match="max_tokens"):
                screening.screen_to_jsonl(
                    conn, client, "m", "SYS", out, [1], prompt_id="P1",
                    max_tokens=bad,
                )
            assert captured["create_calls"] == []
            assert not out.exists()
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# _extract_json
# ---------------------------------------------------------------------------

def test_extract_json_plain():
    assert screening._extract_json('{"a": 1}') == {"a": 1}


def test_extract_json_fenced():
    payload = json.dumps({"a": 1})
    text = "Here you go:\n```json\n" + payload + "\n```"
    assert screening._extract_json(text) == {"a": 1}


def test_extract_json_thinking_prefixed():
    text = "<thinking>reasoning</thinking> " + json.dumps({"a": 1})
    assert screening._extract_json(text) == {"a": 1}


def test_extract_json_malformed_raises():
    with pytest.raises(RuntimeError):
        screening._extract_json("no json here")


def test_extract_json_skips_malformed_finds_valid_object():
    text = "{not valid} then " + json.dumps({"a": 1})
    assert screening._extract_json(text) == {"a": 1}


def test_extract_json_thinking_draft_does_not_shadow_final_answer():
    # REVIEW-016c [blocking]: a balanced JSON draft inside the <thinking>
    # block must not be returned as the decision payload.
    text = (
        '<thinking>Let me draft: {"draft": {"x": 1}} and think more</thinking>'
        + '{"decision": "in-scope", "relevance_score": 0.9, "confidence": 0.9, '
        + '"techniques": ["power analysis"], "rationale": "side-channel attack"}'
    )
    assert screening._extract_json(text) == VALID_RESULT


def test_extract_json_thinking_draft_with_valid_decision_key_yields_final_answer():
    # Silent-wrong-accept case: the in-thinking draft carries its own valid
    # "decision" key and must still lose to the final answer.
    text = (
        '<thinking>Draft: {"decision": "out-of-scope", "confidence": 0.1} but the '
        'power trace is decisive.</thinking>'
        + json.dumps(VALID_RESULT)
    )
    assert screening._extract_json(text) == VALID_RESULT


# ---------------------------------------------------------------------------
# get_response_format
# ---------------------------------------------------------------------------

def test_get_response_format_values():
    assert PROMPT_RESPONSE_FORMATS == {
        "p1": "json_object",
        "p2": "json_object",
        "p3": None,
        "p4": "json_object",
        "p5": None,
    }
    assert get_response_format("P1") == "json_object"
    assert get_response_format("p2") == "json_object"
    assert get_response_format("P3") is None
    assert get_response_format("p4") == "json_object"
    assert get_response_format("P5") is None


def test_get_response_format_unknown_id_returns_none():
    assert get_response_format("p9") is None
    assert get_response_format("") is None
    assert get_response_format("not-a-prompt") is None


# ---------------------------------------------------------------------------
# TASK-017 step 1: 5-prompt set
# ---------------------------------------------------------------------------

def test_prompt_map_has_exactly_five_ids():
    assert set(PROMPT_MAP) == {"p1", "p2", "p3", "p4", "p5"}
    for prompt_id, text in PROMPT_MAP.items():
        assert isinstance(text, str)
        assert text.strip()


def test_all_prompts_reference_dynamic_paper_block():
    for prompt_id in ("p1", "p2", "p3", "p4", "p5"):
        text = PROMPT_MAP[prompt_id]
        # The paper title+abstract arrive per call via the <paper> user message,
        # never hardcoded in the system prompt.
        assert "<paper>" in text, prompt_id
    # Zero-shot prompts (p1, p2, p3) carry no worked examples.
    for prompt_id in ("p1", "p2", "p3"):
        assert "<examples>" not in PROMPT_MAP[prompt_id], prompt_id
    # Few-shot prompts (p4, p5) each carry exactly 3 worked examples.
    for prompt_id in ("p4", "p5"):
        text = PROMPT_MAP[prompt_id]
        assert text.count("<example>") == 3, prompt_id
        assert "<examples>" in text, prompt_id
    # The explicit-CoT prompts (p3, p5) instruct the <thinking> block.
    for prompt_id in ("p3", "p5"):
        assert "<thinking>" in PROMPT_MAP[prompt_id], prompt_id
    # The JSON-only prompts (p1, p2, p4) do not ask for a <thinking> block.
    for prompt_id in ("p1", "p2", "p4"):
        assert "<thinking>" not in PROMPT_MAP[prompt_id], prompt_id


def test_all_prompts_share_output_schema():
    for prompt_id, text in PROMPT_MAP.items():
        for field in ("decision", "relevance_score", "confidence", "techniques", "rationale"):
            assert field in text, f"{prompt_id} missing schema field {field!r}"


def test_all_prompts_define_three_labels():
    for prompt_id, text in PROMPT_MAP.items():
        for label in ("in-scope", "out-of-scope", "hybrid"):
            assert label in text, f"{prompt_id} missing label {label!r}"


def test_all_prompts_exclude_ml_modeling():
    for prompt_id, text in PROMPT_MAP.items():
        lowered = text.lower()
        # Each prompt must call out machine-learning / modeling attacks as a
        # form of out-of-scope paper.
        assert "machine-learning" in lowered, f"{prompt_id} missing ML exclusion"
        assert "modeling" in lowered, f"{prompt_id} missing modeling exclusion"
        assert "out-of-scope" in lowered or "out of scope" in lowered, (
            f"{prompt_id} missing out-of-scope rule"
        )


def test_all_prompts_contain_numbered_step_instructions():
    for prompt_id, text in PROMPT_MAP.items():
        # Each prompt carries explicit numbered step-by-step instructions.
        for marker in ("1.", "2.", "3."):
            assert marker in text, f"{prompt_id} missing numbered step {marker!r}"


def test_p2_zero_shot_cot_reasons_internally_and_outputs_json_only():
    # p2's distinguishing contract: reason internally, JSON-only final output,
    # no explicit <thinking> block (that is p3/p5).
    p2 = PROMPT_MAP["p2"]
    lowered = p2.lower()
    assert "reason step by step" in lowered
    assert "in your head" in lowered
    assert "json only" in lowered
    assert "<thinking>" not in p2


# ---------------------------------------------------------------------------
# get_papers
# ---------------------------------------------------------------------------

def test_get_papers_query_ids_filter_without_duplicates():
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        rows = screening.get_papers(conn, [1])
        assert [r[0] for r in rows] == [1, 2, 3]
        # Paper 2 is linked to both queries; no duplicates.
        rows = screening.get_papers(conn, [1, 2])
        assert [r[0] for r in rows] == [1, 2, 3]
        rows = screening.get_papers(conn, [2])
        assert [r[0] for r in rows] == [2]
        rows = screening.get_papers(conn, [99])
        assert rows == []
    finally:
        conn.close()


def test_get_papers_none_returns_full_corpus_ordered_by_id():
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=4, n_queries=2)
        # Paper 4 is deliberately not linked to any query.
        rows = screening.get_papers(conn)
        assert [r[0] for r in rows] == [1, 2, 3, 4]
        assert all(r[1].startswith("P") for r in rows)
    finally:
        conn.close()


def test_get_papers_empty_list_returns_full_corpus():
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=4, n_queries=2)
        # Empty list must behave like None (full corpus), not emit "IN ()".
        rows = screening.get_papers(conn, [])
        assert [r[0] for r in rows] == [1, 2, 3, 4]
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# screen_to_jsonl
# ---------------------------------------------------------------------------

def _valid_record(paper_id, model="m", prompt_id="P1", temperature=0.0, run=1, **overrides):
    """One valid eval JSONL record matching the default screening args."""
    rec = {
        "eval_id": f"eval-{run}-{paper_id}", "paper_id": paper_id, "title": f"P{paper_id}",
        "method": "llm", "model": model, "model_version": "", "prompt_id": prompt_id,
        "decision": "in-scope", "score": 0.9, "confidence": 0.9,
        "matched_keywords": ["power analysis"], "rationale": "side-channel attack",
        "temperature": temperature, "run": run, "timestamp": "",
        "base_url": "http://old.test/v1", "models_snapshot": "[]",
        "prompt_tokens": 1, "completion_tokens": 2, "total_tokens": 3,
        "reasoning_tokens": None, "cached_prompt_tokens": None,
        "system_fingerprint": None, "latency_ms": 5,
    }
    rec.update(overrides)
    return rec


def _called_titles(captured):
    """Set of paper titles sent to the LLM (from the user message)."""
    titles = set()
    for c in captured["create_calls"]:
        titles.add(c["messages"][1]["content"].split("<title>")[1].split("</title>")[0])
    return titles


def _assert_record_provenance(rec, expected):
    assert rec["base_url"] == expected["base_url"]
    assert rec["models_snapshot"] == expected["models_snapshot"]
    assert rec["prompt_tokens"] == expected["prompt_tokens"]
    assert rec["completion_tokens"] == expected["completion_tokens"]
    assert rec["total_tokens"] == expected["total_tokens"]
    assert rec["reasoning_tokens"] == expected["reasoning_tokens"]
    assert rec["cached_prompt_tokens"] == expected["cached_prompt_tokens"]
    assert rec["system_fingerprint"] == expected["system_fingerprint"]
    assert isinstance(rec["latency_ms"], int)
    assert rec["latency_ms"] >= 0


def test_screen_to_jsonl_provenance_and_single_models_fetch(tmp_path):
    client, captured = _fake_client(
        model="m-real",
        usage=_fake_usage(
            prompt_tokens=11, completion_tokens=22, total_tokens=33,
            reasoning_tokens=7, cached_tokens=3,
        ),
    )
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        out = tmp_path / "evals.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m-real", "SYS", out, [1, 2],
            prompt_id="P2", temperature=0.5, run=2,
            base_url="http://faith.example/v1",
        )
        assert n == 3
    finally:
        conn.close()
    # models_snapshot is fetched exactly once across all N papers.
    assert captured["models_list_calls"] == 1
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines) == 3
    expected = {
        "base_url": "http://faith.example/v1",
        "models_snapshot": "[]",
        "prompt_tokens": 11,
        "completion_tokens": 22,
        "total_tokens": 33,
        "reasoning_tokens": 7,
        "cached_prompt_tokens": 3,
        "system_fingerprint": "fp-123",
    }
    for rec in lines:
        _assert_record_provenance(rec, expected)
        assert rec["model"] == "m-real"
        assert rec["prompt_id"] == "P2"
        assert rec["temperature"] == 0.5
        assert rec["run"] == 2
    assert [r["paper_id"] for r in lines] == [1, 2, 3]


def test_screen_to_jsonl_p3_calls_without_response_format(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "evals_p3.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], prompt_id="p3",
        )
        assert n == 2
    finally:
        conn.close()
    for kwargs in captured["create_calls"]:
        assert "response_format" not in kwargs
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert {r["prompt_id"] for r in lines} == {"p3"}


def test_screen_to_jsonl_p1_passes_json_object_response_format(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "evals_p1.jsonl"
        screening.screen_to_jsonl(conn, client, "m", "SYS", out, [1], prompt_id="P1")
    finally:
        conn.close()
    for kwargs in captured["create_calls"]:
        assert kwargs["response_format"] == {"type": "json_object"}


def test_screen_to_jsonl_p4_passes_json_object_response_format(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "evals_p4.jsonl"
        screening.screen_to_jsonl(conn, client, "m", "SYS", out, [1], prompt_id="P4")
    finally:
        conn.close()
    for kwargs in captured["create_calls"]:
        assert kwargs["response_format"] == {"type": "json_object"}


def test_screen_to_jsonl_p5_calls_without_response_format(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "evals_p5.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], prompt_id="p5",
        )
        assert n == 2
    finally:
        conn.close()
    for kwargs in captured["create_calls"]:
        assert "response_format" not in kwargs
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert {r["prompt_id"] for r in lines} == {"p5"}


def test_screen_to_jsonl_invalid_decision_omitted_not_fatal(tmp_path, capsys):
    bad = dict(VALID_RESULT, decision="keep")
    client, captured = _fake_client(content=bad)
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=1, n_queries=2)
        out = tmp_path / "evals_bad.jsonl"
        # A paper that exhausts its retries is omitted, not fatal.
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], max_retries=3
        )
    finally:
        conn.close()
    # All 3 retries were consumed on the single (only) paper, which was omitted.
    assert n == 0
    assert len(captured["create_calls"]) == 3
    # Nothing checkpointed, the output was written empty, and a warning named the paper.
    assert not out.read_text(encoding="utf-8").strip()
    err = capsys.readouterr().err
    assert "paper 1" in err and "exhausted their retries" in err


def test_screen_to_jsonl_dry_run_null_provenance_and_no_client_calls(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        out = tmp_path / "dry.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], prompt_id="P2",
            dry_run=True, base_url="http://faith.example/v1",
        )
        assert n == 3
    finally:
        conn.close()
    # dry_run must not touch the models endpoint or chat completions.
    assert captured["models_list_calls"] == 0
    assert captured["create_calls"] == []
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines) == 3
    assert [r["paper_id"] for r in lines] == [1, 2, 3]
    for rec in lines:
        assert rec["models_snapshot"] == "[]"
        assert rec["prompt_tokens"] is None
        assert rec["completion_tokens"] is None
        assert rec["total_tokens"] is None
        assert rec["reasoning_tokens"] is None
        assert rec["cached_prompt_tokens"] is None
        assert rec["system_fingerprint"] is None
        assert rec["latency_ms"] is None
        assert rec["rationale"] == "[DRY RUN]"
        assert rec["base_url"] == "http://faith.example/v1"


def test_screen_to_jsonl_failure_keeps_prior_out_path_and_removes_temp(tmp_path):
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        out = tmp_path / "evals_atomic.jsonl"
        # Pre-existing full record from a prior run, on the SAME run key as the
        # args (model "m" / P1 / 0.0 / run 1) so resume skips paper 1.
        prior_record = _valid_record(1, rationale="prior run")
        out.write_text(json.dumps(prior_record) + "\n", encoding="utf-8")

        # Paper 1 is skipped (already in the out file); paper 2 exhausts its retries.
        calls = {"n": 0}

        def create(**ckwargs):
            calls["n"] += 1
            if "<title>P2</title>" in ckwargs["messages"][1]["content"]:
                content = json.dumps(dict(VALID_RESULT, decision="keep"))
            else:
                content = json.dumps(VALID_RESULT)
            return _fake_response(content, _fake_usage())

        captured: dict = {"create_calls": []}

        def create_wrap(**ckwargs):
            captured["create_calls"].append(dict(ckwargs))
            return create(**ckwargs)

        client = SimpleNamespace(
            base_url="http://fake.test/v1",
            chat=SimpleNamespace(completions=SimpleNamespace(create=create_wrap)),
            models=SimpleNamespace(list=lambda: SimpleNamespace(data=[])),
        )
        # Paper 1 is skipped (in the prior out file); paper 2 fails its 2 attempts
        # and is omitted, but the run completes and writes the kept paper.
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], max_retries=2
        )
    finally:
        conn.close()
    assert n == 1
    # Paper 1 was skipped (in the prior out file); paper 2 failed its 2 attempts.
    assert calls["n"] == 2
    assert _called_titles(captured) == {"P2"}
    # out_path holds exactly the prior (kept) record; the failed paper 2 is omitted.
    lines = out.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0]) == prior_record
    # The temp file was cleaned up: only out_path remains in the directory.
    assert [p.name for p in tmp_path.iterdir()] == [out.name]


# ---------------------------------------------------------------------------
# End-to-end: screen -> JSONL -> ingest
# ---------------------------------------------------------------------------

def test_screen_to_jsonl_then_ingest(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed_v2(conn, n_papers=3, n_queries=2)

    client, captured = _fake_client(
        model="model-x",
        usage=_fake_usage(
            prompt_tokens=11, completion_tokens=22, total_tokens=33,
            reasoning_tokens=7, cached_tokens=3,
        ),
    )
    out = tmp_path / "evals.jsonl"
    with get_connection(db) as conn:
        n = screening.screen_to_jsonl(
            conn, client, "model-x", "SYS", out, [1, 2],
            prompt_id="P2", model_version="v1", temperature=0.0, run=1,
            base_url="http://faith.example/v1",
        )
        assert n == 3
        res = eval_store.ingest_eval_file(conn, out)
        assert res["evals"] == 3
        runs = eval_store.list_runs(conn)
        assert runs[0]["model"] == "model-x"
        assert runs[0]["prompt_id"] == "P2"
        # Ingest currently consumes these evals fields; verify they landed.
        row = conn.execute(
            "SELECT decision, score, confidence, rationale, "
            "matched_keywords, latency_ms FROM evals WHERE paper_id = 1"
        ).fetchone()
        assert row["decision"] == "in-scope"
        assert row["score"] == 0.9
        assert row["confidence"] == 0.9
        assert row["rationale"] == "side-channel attack"
        assert json.loads(row["matched_keywords"]) == ["power analysis"]
        assert isinstance(row["latency_ms"], int) and row["latency_ms"] >= 0
        # latency_ms is the one provenance field the current ingest already stores.

    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert len(lines) == 3
    assert [r["paper_id"] for r in lines] == [1, 2, 3]
    for rec in lines:
        assert rec["decision"] == "in-scope"
        assert rec["method"] == "llm"
        assert rec["model"] == "model-x"
        assert rec["prompt_id"] == "P2"
        assert rec["matched_keywords"] == ["power analysis"]
        # New provenance fields land in the JSONL records; the 6 token/fingerprint
        # fields are persisted to the DB by the stage-3 ingest, so they are asserted
        # on the JSONL lines here.
        for field in JSONL_PROVENANCE_FIELDS:
            assert field in rec, f"missing provenance field {field!r} in JSONL record"
        _assert_record_provenance(rec, {
            "base_url": "http://faith.example/v1",
            "models_snapshot": "[]",
            "prompt_tokens": 11,
            "completion_tokens": 22,
            "total_tokens": 33,
            "reasoning_tokens": 7,
            "cached_prompt_tokens": 3,
            "system_fingerprint": "fp-123",
        })
    # The models endpoint was hit exactly once for the whole run.
    assert captured["models_list_calls"] == 1


# ---------------------------------------------------------------------------
# TASK-016 stage 5: limit, concurrency, retry backoff
# ---------------------------------------------------------------------------

def test_screen_to_jsonl_limit_first_n_by_id(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=5, n_queries=2)
        out = tmp_path / "limited.jsonl"
        n = screening.screen_to_jsonl(conn, client, "m", "SYS", out, limit=2)
        assert n == 2
    finally:
        conn.close()
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert [r["paper_id"] for r in lines] == [1, 2]
    # Only the limited papers were sent to the LLM.
    assert len(captured["create_calls"]) == 2


def test_screen_to_jsonl_limit_zero_raises_value_error(tmp_path):
    client, _ = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        out = tmp_path / "bad_limit.jsonl"
        with pytest.raises(ValueError, match="limit"):
            screening.screen_to_jsonl(conn, client, "m", "SYS", out, limit=0)
    finally:
        conn.close()
    assert not out.exists()


def test_screen_to_jsonl_limit_negative_raises_value_error(tmp_path):
    client, _ = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        out = tmp_path / "bad_limit_neg.jsonl"
        with pytest.raises(ValueError, match="limit"):
            screening.screen_to_jsonl(conn, client, "m", "SYS", out, limit=-1)
    finally:
        conn.close()
    assert not out.exists()


def test_screen_to_jsonl_concurrency_nonpositive_raises_value_error(tmp_path):
    client, _ = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        out = tmp_path / "bad_concurrency.jsonl"
        for bad in (0, -1):
            with pytest.raises(ValueError, match="concurrency"):
                screening.screen_to_jsonl(conn, client, "m", "SYS", out, concurrency=bad)
    finally:
        conn.close()
    assert not out.exists()


def test_screen_to_jsonl_concurrency_writes_all_in_id_order_and_fetches_models_once(tmp_path):
    n_papers = 8
    worker_threads: list[int] = []
    models_list_calls = {"n": 0}

    def create(**ckwargs):
        worker_threads.append(threading.get_ident())
        time.sleep(0.01)
        return _fake_response(json.dumps(VALID_RESULT), _fake_usage())

    def models_list():
        models_list_calls["n"] += 1
        return SimpleNamespace(data=[])

    client = SimpleNamespace(
        base_url="http://fake.test/v1",
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
        models=SimpleNamespace(list=models_list),
    )
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=n_papers, n_queries=2)
        out = tmp_path / "concurrent.jsonl"
        n = screening.screen_to_jsonl(conn, client, "m", "SYS", out, concurrency=4)
        assert n == n_papers
    finally:
        conn.close()
    # The models endpoint is hit exactly once for the whole run, not per worker.
    assert models_list_calls["n"] == 1
    # The pool actually overlapped papers on multiple worker threads.
    assert len(set(worker_threads)) > 1
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    # Output order is the original paper-id order, not completion order.
    assert [r["paper_id"] for r in lines] == list(range(1, n_papers + 1))
    for rec in lines:
        assert rec["decision"] == "in-scope"
        assert rec["score"] == 0.9
        assert rec["confidence"] == 0.9
        assert rec["total_tokens"] == 30
        assert rec["models_snapshot"] == "[]"
        assert rec["base_url"] == "http://fake.test/v1"


def test_screen_to_jsonl_concurrency_one_matches_sequential_semantics(tmp_path):
    worker_threads: list[int] = []

    def create(**ckwargs):
        worker_threads.append(threading.get_ident())
        time.sleep(0.01)
        return _fake_response(json.dumps(VALID_RESULT), _fake_usage())

    client = SimpleNamespace(
        base_url="http://fake.test/v1",
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
        models=SimpleNamespace(list=lambda: SimpleNamespace(data=[])),
    )
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        out = tmp_path / "serial.jsonl"
        n = screening.screen_to_jsonl(conn, client, "m", "SYS", out, concurrency=1)
        assert n == 3
    finally:
        conn.close()
    assert len(set(worker_threads)) == 1
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert [r["paper_id"] for r in lines] == [1, 2, 3]


def test_screen_to_jsonl_concurrency_failure_keeps_prior_out_path_and_removes_temp(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        out = tmp_path / "evals_atomic_concurrent.jsonl"
        # Prior record on the SAME run key as the args, so resume skips paper 1.
        prior_record = _valid_record(1, rationale="prior run")
        out.write_text(json.dumps(prior_record) + "\n", encoding="utf-8")

        captured: dict = {"create_calls": []}

        def create(**ckwargs):
            captured["create_calls"].append(dict(ckwargs))
            if "<title>P2</title>" in ckwargs["messages"][1]["content"]:
                raise RuntimeError("paper 2 always fails")
            return _fake_response(json.dumps(VALID_RESULT), _fake_usage())

        client = SimpleNamespace(
            base_url="http://fake.test/v1",
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
            models=SimpleNamespace(list=lambda: SimpleNamespace(data=[])),
        )
        # Paper 2 exhausts its retries and is omitted, but the run completes:
        # paper 1 (kept) and paper 3 (new) are written, paper 2 is not.
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], max_retries=2, concurrency=4
        )
    finally:
        conn.close()
    assert n == 2
    # Paper 1 was skipped (in the prior out file); paper 3 succeeded and paper 2 failed.
    assert _called_titles(captured) == {"P2", "P3"}
    lines = _read_out_lines(out)
    assert [r["paper_id"] for r in lines] == [1, 3]
    assert json.loads(out.read_text(encoding="utf-8").splitlines()[0]) == prior_record
    # The temp file was cleaned up: only out_path remains in the directory.
    assert [p.name for p in tmp_path.iterdir()] == [out.name]


def test_screen_to_jsonl_retry_backoff_sleeps_then_succeeds(tmp_path, monkeypatch):
    sleeps: list[float] = []
    monkeypatch.setattr("time.sleep", lambda s: sleeps.append(s))
    attempts = {"n": 0}

    def create(**ckwargs):
        attempts["n"] += 1
        if attempts["n"] <= 2:
            raise RuntimeError("transient failure")
        return _fake_response(json.dumps(VALID_RESULT), _fake_usage())

    client = SimpleNamespace(
        base_url="http://fake.test/v1",
        chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
        models=SimpleNamespace(list=lambda: SimpleNamespace(data=[])),
    )
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=1, n_queries=2)
        out = tmp_path / "backoff.jsonl"
        n = screening.screen_to_jsonl(conn, client, "m", "SYS", out, [1], max_retries=3)
        assert n == 1
    finally:
        conn.close()
    # Two failed attempts then success on the third: 2**0 and 2**1 second sleeps.
    assert attempts["n"] == 3
    assert sleeps == [1.0, 2.0]
    lines = [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]
    assert lines[0]["paper_id"] == 1
    assert lines[0]["decision"] == "in-scope"

# ---------------------------------------------------------------------------
# TASK-019: crash safety & resume (DB checkpoints + out-file reuse)
# ---------------------------------------------------------------------------

def _db_paper_ids(conn, model="m", prompt_id="P1", temperature=0.0, run=1):
    """Paper ids checkpointed in the DB for the given LLM run key."""
    row = conn.execute(
        "SELECT id FROM eval_runs WHERE method=? AND model=? AND model_version=? "
        "AND prompt_id=? AND temperature=? AND run_index=?",
        ("llm", model, "", prompt_id, float(temperature), int(run)),
    ).fetchone()
    if row is None:
        return set()
    return {r[0] for r in conn.execute(
        "SELECT paper_id FROM evals WHERE run_id=?", (row[0],)
    )}


def _read_out_lines(out):
    return [json.loads(l) for l in out.read_text(encoding="utf-8").splitlines() if l.strip()]


def test_screen_to_jsonl_resumes_from_db(tmp_path):
    # 3 of 5 papers already checkpointed for this exact run key; the DB is the
    # resume source of truth (no out file involved).
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=5, n_queries=2)
        eval_store.ingest_eval_records(
            conn, [_valid_record(pid) for pid in (1, 2, 3)]
        )
        client, captured = _fake_client()
        out = tmp_path / "resume.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out,
            prompt_id="P1", temperature=0.0, run=1,
        )
        assert n == 5
        # Exactly the 2 missing papers hit the API.
        assert len(captured["create_calls"]) == 2
        assert _called_titles(captured) == {"P4", "P5"}
        # The run ends with all 5 papers for this run key.
        assert _db_paper_ids(conn) == {1, 2, 3, 4, 5}
    finally:
        conn.close()
    lines = _read_out_lines(out)
    assert [r["paper_id"] for r in lines] == [1, 2, 3, 4, 5]
    assert all(r["decision"] == "in-scope" for r in lines)


def test_screen_to_jsonl_reuses_matching_partial_file(tmp_path):
    # No DB rows; the out file already holds 2 valid records for the SAME
    # combination, so only the other 3 papers are screened.
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=5, n_queries=2)
        out = tmp_path / "partial.jsonl"
        out.write_text(
            json.dumps(_valid_record(1)) + "\n" + json.dumps(_valid_record(2)) + "\n",
            encoding="utf-8",
        )
        client, captured = _fake_client()
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out,
            prompt_id="P1", temperature=0.0, run=1,
        )
        assert n == 5
        # Only the 3 papers not already in the file were sent to the LLM.
        assert len(captured["create_calls"]) == 3
        assert _called_titles(captured) == {"P3", "P4", "P5"}
        # The DB now holds exactly the 3 newly screened papers.
        assert _db_paper_ids(conn) == {3, 4, 5}
    finally:
        conn.close()
    lines = _read_out_lines(out)
    # Complete, id-ordered union of the kept records and the new checkpoints.
    assert [r["paper_id"] for r in lines] == [1, 2, 3, 4, 5]
    assert all(r["decision"] == "in-scope" for r in lines)


def test_screen_to_jsonl_file_combination_mismatch_raises(tmp_path):
    # The out file holds records for a DIFFERENT model -> refused, file kept.
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        out = tmp_path / "mismatch.jsonl"
        foreign = _valid_record(1, model="other-model")
        out.write_text(json.dumps(foreign) + "\n", encoding="utf-8")
        before = out.read_bytes()
        client, captured = _fake_client()
        with pytest.raises(ValueError, match="model"):
            screening.screen_to_jsonl(
                conn, client, "m", "SYS", out,
                prompt_id="P1", temperature=0.0, run=1,
            )
    finally:
        conn.close()
    # No API calls were made and the file was left untouched.
    assert captured["create_calls"] == []
    assert out.read_bytes() == before


def test_screen_to_jsonl_midrun_failure_checkpointed_then_resume(tmp_path, monkeypatch):
    monkeypatch.setattr("time.sleep", lambda s: None)
    state = {"fail_p3": True}
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=3, n_queries=2)
        out = tmp_path / "crash.jsonl"
        assert not out.exists()

        captured = {"create_calls": []}

        def create(**ckwargs):
            captured["create_calls"].append(dict(ckwargs))
            if state["fail_p3"] and "<title>P3</title>" in ckwargs["messages"][1]["content"]:
                raise RuntimeError("paper 3 always fails")
            return _fake_response(json.dumps(VALID_RESULT), _fake_usage())

        client = SimpleNamespace(
            base_url="http://fake.test/v1",
            chat=SimpleNamespace(completions=SimpleNamespace(create=create)),
            models=SimpleNamespace(list=lambda: SimpleNamespace(data=[])),
        )
        kwargs = dict(prompt_id="P1", temperature=0.0, run=1, concurrency=1)
        # Run 1: papers 1, 2 checkpoint; paper 3 exhausts its retries and is
        # omitted (NOT fatal). The run completes with the two good papers.
        n1 = screening.screen_to_jsonl(conn, client, "m", "SYS", out, **kwargs)
        assert n1 == 2
        # Exactly papers 1 and 2 are in the DB; the out file holds them (3 omitted).
        assert _db_paper_ids(conn) == {1, 2}
        assert [r["paper_id"] for r in _read_out_lines(out)] == [1, 2]
        assert len(captured["create_calls"]) == 5  # 1+1 for p1,p2 and 3 for p3

        # Run 2 (same args): papers 1, 2 are skipped (already recorded); only
        # paper 3 is screened and it now succeeds.
        captured["create_calls"].clear()
        state["fail_p3"] = False
        n = screening.screen_to_jsonl(conn, client, "m", "SYS", out, **kwargs)
        assert n == 3
        assert _called_titles(captured) == {"P3"}
        assert len(captured["create_calls"]) == 1
        assert _db_paper_ids(conn) == {1, 2, 3}
    finally:
        conn.close()
    lines = _read_out_lines(out)
    assert [r["paper_id"] for r in lines] == [1, 2, 3]
    assert all(r["decision"] == "in-scope" for r in lines)


def test_screen_to_jsonl_all_done_noop(tmp_path):
    # All 5 papers already recorded for the run key -> no API calls, file untouched.
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=5, n_queries=2)
        eval_store.ingest_eval_records(
            conn, [_valid_record(pid) for pid in (1, 2, 3, 4, 5)]
        )
        client, captured = _fake_client()
        out = tmp_path / "noop.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out,
            prompt_id="P1", temperature=0.0, run=1,
        )
        # Selection size is returned to signal a no-op resume.
        assert n == 5
    finally:
        conn.close()
    # No chat completions, no models snapshot, and the out file was never created.
    assert captured["create_calls"] == []
    assert captured["models_list_calls"] == 0
    assert not out.exists()


def test_screen_to_jsonl_passes_custom_timeout(tmp_path):
    client, captured = _fake_client()
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=1, n_queries=2)
        out = tmp_path / "timeout.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out, [1], timeout=300.0,
        )
        assert n == 1
    finally:
        conn.close()
    # The single LLM call carried the caller's timeout, not a hard-coded value.
    assert len(captured["create_calls"]) == 1
    assert captured["create_calls"][0]["timeout"] == 300.0


def test_screen_to_jsonl_partial_resume_prints_note(tmp_path, capsys):
    # Paper 1 already recorded for this run key; paper 2 still pending -> the
    # partial resume must be visible, and only paper 2 hits the API.
    conn = sqlite3.connect(":memory:")
    try:
        _seed_v2(conn, n_papers=2, n_queries=2)
        eval_store.ingest_eval_records(conn, [_valid_record(1)])
        client, captured = _fake_client()
        out = tmp_path / "partial_note.jsonl"
        n = screening.screen_to_jsonl(
            conn, client, "m", "SYS", out,
            prompt_id="P1", temperature=0.0, run=1,
        )
        assert n == 2
    finally:
        conn.close()
    printed = capsys.readouterr().out
    resume_lines = [line for line in printed.splitlines() if "Resuming" in line]
    assert resume_lines == [
        "Resuming: 1 of 2 selected papers already recorded for this run; screening 1."
    ]
    # Exactly the one pending paper was sent to the LLM.
    assert len(captured["create_calls"]) == 1
    assert _called_titles(captured) == {"P2"}


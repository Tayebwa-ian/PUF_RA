"""Tests for TASK-016 stage 4: config-driven model resolution and the
`puf eval screen` CLI (env fallbacks, optional --query-ids, model validation).

No network: the OpenAI client is replaced with a capturing stub and screening
runs in --dry-run mode, which never touches the API.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from cli.eval import list_configured_models, resolve_model_endpoint
from cli.eval import main as eval_main
from src.db import get_connection
from src.db_schema import create_schema

# Read from the real config file so no model id is ever hard-coded in tests.
CONFIGURED_MODELS = list_configured_models()
DUMMY_BASE_URL = "http://localhost:9/v1"
DUMMY_API_KEY = "dummy-key"


# ---------------------------------------------------------------------------
# Config helper
# ---------------------------------------------------------------------------

def test_list_configured_models_reads_real_config_file():
    """The real config file registers exactly the 2 FAITH-shared-API models
    of the 5x5 grid (Decision 17)."""
    models = list_configured_models()
    assert len(models) == 2
    assert all(isinstance(m, str) and m for m in models)
    assert len(set(models)) == 2


def test_resolve_model_endpoint_from_env(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", DUMMY_BASE_URL)
    monkeypatch.setenv("LLM_API_KEY", DUMMY_API_KEY)
    assert resolve_model_endpoint(CONFIGURED_MODELS[0]) == (DUMMY_BASE_URL, DUMMY_API_KEY)


def test_resolve_model_endpoint_explicit_flags_win_over_env(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", DUMMY_BASE_URL)
    monkeypatch.setenv("LLM_API_KEY", DUMMY_API_KEY)
    assert resolve_model_endpoint(
        CONFIGURED_MODELS[0], base_url="http://explicit/v1", api_key="explicit-key"
    ) == ("http://explicit/v1", "explicit-key")


def test_resolve_model_endpoint_missing_env_var_names_the_var(monkeypatch):
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    try:
        resolve_model_endpoint(CONFIGURED_MODELS[0])
    except ValueError as exc:
        message = str(exc)
        assert "LLM_BASE_URL" in message
        assert DUMMY_BASE_URL not in message
        assert DUMMY_API_KEY not in message
    else:
        raise AssertionError("expected ValueError for missing LLM_BASE_URL")


def test_resolve_model_endpoint_missing_api_key_names_the_var(monkeypatch):
    monkeypatch.setenv("LLM_BASE_URL", DUMMY_BASE_URL)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    try:
        resolve_model_endpoint(CONFIGURED_MODELS[0])
    except ValueError as exc:
        assert "LLM_API_KEY" in str(exc)
    else:
        raise AssertionError("expected ValueError for missing LLM_API_KEY")


def test_resolve_model_endpoint_unknown_id_lists_configured_ids():
    try:
        resolve_model_endpoint("no-such-model")
    except ValueError as exc:
        message = str(exc)
        assert "no-such-model" in message
        for model_id in CONFIGURED_MODELS:
            assert model_id in message
    else:
        raise AssertionError("expected ValueError for unknown model id")


# ---------------------------------------------------------------------------
# `puf eval screen` CLI
# ---------------------------------------------------------------------------

def _seed_db(db_path, n_papers: int, query_ids: tuple[int, ...] = ()) -> None:
    """Seed the v2 junction schema (queries, papers, paper_queries).

    ``query_ids`` lists which query ids each paper is linked to; paper i is
    linked to query 1 and to every id in ``query_ids``.
    """
    with get_connection(db_path) as conn:
        create_schema(conn)
        for q in (1, *query_ids):
            conn.execute(
                "INSERT INTO queries (id, platform, query_text) VALUES (?, ?, ?)",
                (q, "acm", f"query {q}"),
            )
        for i in range(1, n_papers + 1):
            conn.execute(
                """INSERT INTO papers
                   (id, title, authors, year, abstract, publication_title, doi)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (i, f"Paper {i}", "A", 2020, f"abstract {i}", "Venue", f"10.0/{i}"),
            )
            conn.execute(
                "INSERT INTO paper_queries (paper_id, query_id) VALUES (?, 1)", (i,)
            )
        if query_ids:
            for q in query_ids:
                conn.execute(
                    "INSERT INTO paper_queries (paper_id, query_id) VALUES (3, ?)", (q,)
                )
        conn.commit()


def _read_jsonl(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _install_capturing_openai(monkeypatch) -> dict:
    """Replace openai.OpenAI with a stub; returns a dict filled with the
    client-kwargs captured on first construction (no network)."""
    captured: dict = {}

    import openai

    def fake_openai(**kwargs):
        captured.setdefault("kwargs", dict(kwargs))
        return SimpleNamespace(base_url=kwargs["base_url"])

    monkeypatch.setattr(openai, "OpenAI", fake_openai)
    return captured


def test_screen_dry_run_explicit_flags_full_corpus(tmp_path, monkeypatch):
    """Explicit --api-key/--base-url still work; omitted --query-ids = full corpus."""
    db = tmp_path / "t.db"
    _seed_db(db, 3)
    out = tmp_path / "screen.jsonl"
    captured = _install_capturing_openai(monkeypatch)

    rc = eval_main([
        "screen", "--model", CONFIGURED_MODELS[0],
        "--api-key", "explicit-key", "--base-url", "http://explicit/v1",
        "--out", str(out), "--db", str(db), "--dry-run",
    ])

    assert rc == 0
    assert captured["kwargs"] == {"api_key": "explicit-key", "base_url": "http://explicit/v1"}
    records = _read_jsonl(out)
    assert [r["paper_id"] for r in records] == [1, 2, 3]
    assert all(r["base_url"] == "http://explicit/v1" for r in records)
    assert all(r["model"] == CONFIGURED_MODELS[0] for r in records)


def test_screen_dry_run_env_fallback_and_query_ids_filter(tmp_path, monkeypatch):
    """Without --api-key/--base-url the client is built from the env vars named
    in config/eval_models.json; --query-ids filters the corpus."""
    db = tmp_path / "t.db"
    _seed_db(db, 3, query_ids=(2,))  # paper 3 belongs to queries 1 and 2
    out = tmp_path / "screen.jsonl"
    monkeypatch.setenv("LLM_BASE_URL", DUMMY_BASE_URL)
    monkeypatch.setenv("LLM_API_KEY", DUMMY_API_KEY)
    captured = _install_capturing_openai(monkeypatch)

    rc = eval_main([
        "screen", "--model", CONFIGURED_MODELS[1],
        "--out", str(out), "--db", str(db),
        "--query-ids", "2", "--dry-run",
    ])

    assert rc == 0
    assert captured["kwargs"] == {"api_key": DUMMY_API_KEY, "base_url": DUMMY_BASE_URL}
    records = _read_jsonl(out)
    assert [r["paper_id"] for r in records] == [3]
    assert all(r["base_url"] == DUMMY_BASE_URL for r in records)


def test_screen_unknown_model_lists_configured_ids(tmp_path, capsys, monkeypatch):
    db = tmp_path / "t.db"
    _seed_db(db, 1)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    rc = eval_main([
        "screen", "--model", "no-such-model",
        "--out", str(tmp_path / "screen.jsonl"), "--db", str(db), "--dry-run",
    ])

    assert rc != 0
    stderr = capsys.readouterr().err
    assert "no-such-model" in stderr
    for model_id in CONFIGURED_MODELS:
        assert model_id in stderr



def test_screen_dry_run_explicitly_empty_query_ids_is_full_corpus(tmp_path, monkeypatch):
    """`--query-ids` with no ids (argparse yields []) must mean full corpus,
    same as omitting the flag."""
    db = tmp_path / "t.db"
    _seed_db(db, 3)
    out = tmp_path / "screen.jsonl"
    monkeypatch.setenv("LLM_BASE_URL", DUMMY_BASE_URL)
    monkeypatch.setenv("LLM_API_KEY", DUMMY_API_KEY)

    rc = eval_main([
        "screen", "--model", CONFIGURED_MODELS[0],
        "--out", str(out), "--db", str(db),
        "--query-ids", "--dry-run",
    ])

    assert rc == 0
    records = _read_jsonl(out)
    assert [r["paper_id"] for r in records] == [1, 2, 3]


def test_screen_missing_env_vars_names_var_and_exits_2(tmp_path, capsys, monkeypatch):
    """Without flags or env vars, `screen` exits 2 and stderr names the env var
    LLM_BASE_URL — never a dummy/placeholder value."""
    db = tmp_path / "t.db"
    _seed_db(db, 1)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    rc = eval_main([
        "screen", "--model", CONFIGURED_MODELS[0],
        "--out", str(tmp_path / "screen.jsonl"), "--db", str(db), "--dry-run",
    ])

    assert rc == 2
    stderr = capsys.readouterr().err
    assert "LLM_BASE_URL" in stderr
    assert DUMMY_BASE_URL not in stderr
    assert DUMMY_API_KEY not in stderr


def test_screen_dry_run_limit_and_concurrency_flags(tmp_path, monkeypatch):
    """--limit/--concurrency parse and pass through to screen_to_jsonl; the
    dry-run record count is min(limit, papers) in paper-id order."""
    db = tmp_path / "t.db"
    _seed_db(db, 4)
    out = tmp_path / "screen.jsonl"
    monkeypatch.setenv("LLM_BASE_URL", DUMMY_BASE_URL)
    monkeypatch.setenv("LLM_API_KEY", DUMMY_API_KEY)
    _install_capturing_openai(monkeypatch)

    rc = eval_main([
        "screen", "--model", CONFIGURED_MODELS[0],
        "--out", str(out), "--db", str(db),
        "--limit", "2", "--concurrency", "3", "--dry-run",
    ])

    assert rc == 0
    records = _read_jsonl(out)
    assert len(records) == min(2, 4)
    assert [r["paper_id"] for r in records] == [1, 2]
    assert all(r["rationale"] == "[DRY RUN]" for r in records)


# ---------------------------------------------------------------------------
# TASK-018 step 1: model-agnostic endpoint + reasoning flags + lazy torch
# ---------------------------------------------------------------------------

def test_screen_pass_through_unknown_model_with_explicit_flags(tmp_path, monkeypatch):
    """An unknown model id with BOTH --base-url and --api-key resolves without
    consulting config/eval_models.json (no env needed) — the model-agnostic path."""
    db = tmp_path / "t.db"
    _seed_db(db, 3)
    out = tmp_path / "screen.jsonl"
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    captured = _install_capturing_openai(monkeypatch)

    rc = eval_main([
        "screen", "--model", "gpt-oss-120b",
        "--api-key", "explicit-key", "--base-url", "http://explicit/v1",
        "--out", str(out), "--db", str(db), "--dry-run",
    ])

    assert rc == 0
    assert captured["kwargs"] == {"api_key": "explicit-key", "base_url": "http://explicit/v1"}
    records = _read_jsonl(out)
    assert [r["paper_id"] for r in records] == [1, 2, 3]
    assert all(r["base_url"] == "http://explicit/v1" for r in records)
    assert all(r["model"] == "gpt-oss-120b" for r in records)


def test_screen_partial_explicit_unknown_model_still_errors(tmp_path, capsys, monkeypatch):
    """The pass-through requires BOTH flags: an unknown id with only --base-url
    and no env still errors, listing the configured ids."""
    db = tmp_path / "t.db"
    _seed_db(db, 1)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)

    rc = eval_main([
        "screen", "--model", "gpt-oss-120b",
        "--base-url", "http://explicit/v1",
        "--out", str(tmp_path / "screen.jsonl"), "--db", str(db), "--dry-run",
    ])

    assert rc != 0
    stderr = capsys.readouterr().err
    assert "gpt-oss-120b" in stderr
    for model_id in CONFIGURED_MODELS:
        assert model_id in stderr


# ---------------------------------------------------------------------------
# TASK-018 step 3: key via LLM_API_KEY env var (never the command line)
# ---------------------------------------------------------------------------

def test_screen_pass_through_unknown_model_env_api_key(tmp_path, monkeypatch):
    """An unknown model id with an explicit --base-url and NO --api-key flag
    takes the key from the LLM_API_KEY env var — the model-agnostic pass-through
    with the key delivered via the environment (never a command-line argument)."""
    db = tmp_path / "t.db"
    _seed_db(db, 3)
    out = tmp_path / "screen.jsonl"
    monkeypatch.setenv("LLM_API_KEY", DUMMY_API_KEY)
    captured = _install_capturing_openai(monkeypatch)

    rc = eval_main([
        "screen", "--model", "gpt-oss-120b",
        "--base-url", "http://explicit/v1",
        "--out", str(out), "--db", str(db), "--dry-run",
    ])

    assert rc == 0
    assert captured["kwargs"] == {"api_key": DUMMY_API_KEY, "base_url": "http://explicit/v1"}
    records = _read_jsonl(out)
    assert [r["paper_id"] for r in records] == [1, 2, 3]
    assert all(r["base_url"] == "http://explicit/v1" for r in records)
    assert all(r["model"] == "gpt-oss-120b" for r in records)


def test_screen_pass_through_unknown_model_no_key_errors(tmp_path, monkeypatch):
    """An unknown model id with only --base-url, no --api-key flag and no
    LLM_API_KEY env var: no key can be resolved, so screening errors before any
    client is built and no output file is written."""
    db = tmp_path / "t.db"
    _seed_db(db, 1)
    out = tmp_path / "screen.jsonl"
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("LLM_BASE_URL", raising=False)
    captured = _install_capturing_openai(monkeypatch)

    rc = eval_main([
        "screen", "--model", "gpt-oss-120b",
        "--base-url", "http://explicit/v1",
        "--out", str(out), "--db", str(db), "--dry-run",
    ])

    assert rc != 0
    assert "kwargs" not in captured
    assert not out.exists() or _read_jsonl(out) == []


def test_screen_reasoning_flags_pass_through(tmp_path, monkeypatch):
    """--reasoning-effort / --max-tokens / --response-format reach
    screen_to_jsonl with the expected names and values."""
    import src.screening

    captured: dict = {}

    def fake_screen_to_jsonl(*args, **kwargs):
        captured.update(kwargs)
        return 3

    monkeypatch.setattr(src.screening, "screen_to_jsonl", fake_screen_to_jsonl)

    db = tmp_path / "t.db"
    _seed_db(db, 3)
    out = tmp_path / "screen.jsonl"
    monkeypatch.setenv("LLM_BASE_URL", DUMMY_BASE_URL)
    monkeypatch.setenv("LLM_API_KEY", DUMMY_API_KEY)
    _install_capturing_openai(monkeypatch)

    rc = eval_main([
        "screen", "--model", CONFIGURED_MODELS[0],
        "--out", str(out), "--db", str(db),
        "--reasoning-effort", "low", "--max-tokens", "4096",
        "--response-format", "none", "--dry-run",
    ])

    assert rc == 0
    assert captured["max_tokens"] == 4096
    assert captured["reasoning_effort"] == "low"
    assert captured["response_format_override"] == "none"


def test_cli_eval_import_does_not_load_torch():
    """Importing cli.eval must not pull in torch (src.baselines is lazy-loaded
    only by the `baseline` subcommand). Run in a subprocess so no other test's
    import can contaminate the result."""
    repo_root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, "-c",
         "import sys; import cli.eval; print('torch' in sys.modules)"],
        cwd=repo_root, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "False"

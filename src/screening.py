"""LLM screening module.

Refactored from the original run_llm_screening.py.
Screens papers using an OpenAI-compatible LLM API and stores decisions
in the database.

Usage:
    from src.screening import run_screening, query_llm

    with get_connection("puf.db") as conn:
        run_screening(
            conn,
            client=client,
            model="qwen3-next-80b-a3b-instruct",
            system_prompt=SYSTEM_PROMPT,
            query_ids=[3, 4],
            max_retries=3,
        )
"""

from __future__ import annotations

import concurrent.futures
import html
import json
import logging
import os
import re
import sqlite3
import sys
import threading
import textwrap
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import openai

from config.prompts import get_response_format
from src.eval_store import LABELS, _get_or_create_run, ingest_eval_records

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# HTML / quote normalisation (moved from original run_llm_screening.py)
# ---------------------------------------------------------------------------

ELISION = re.compile(r"\s*(?:\[\.\.\.\]|\.{3,}|…)\s*")
TRAILING_ELLIPSIS = re.compile(r"[\s.…]+$")
QUOTE_MAP = str.maketrans({
    "\u201c": '"', "\u201d": '"',
    "\u2018": "'", "\u2019": "'",
    "\u201e": '"', "\u201a": "'",
    "\u00ab": '"', "\u00bb": '"',
})


def _normalize(s: str) -> str:
    s = s.replace("\u00a0", " ").translate(QUOTE_MAP)
    return re.sub(r"\s+", " ", s).strip()


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def verify_excerpt(excerpt: str, abstract: str) -> bool:
    """Verify that the LLM's excerpt is actually present in the abstract.

    Handles elision (e.g. '[...]') and quote normalisation.

    Args:
        excerpt: Text excerpt claimed to be from the abstract.
        abstract: The full abstract text.

    Returns:
        True if all non-elided fragments are found in order.
    """
    excerpt = TRAILING_ELLIPSIS.sub("", excerpt)
    norm_abstract = _normalize(abstract).lower()
    pos = 0
    for frag in ELISION.split(excerpt):
        frag = _normalize(frag).lower()
        if not frag:
            continue
        idx = norm_abstract.find(frag, pos)
        if idx == -1:
            return False
        pos = idx + len(frag)
    return True


# ---------------------------------------------------------------------------
# LLM interaction
# ---------------------------------------------------------------------------

@dataclass
class LLMCallResult:
    """One LLM screening call: parsed model output plus per-call provenance."""

    result: dict[str, Any]
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    reasoning_tokens: Optional[int]
    cached_prompt_tokens: Optional[int]
    system_fingerprint: Optional[str]
    latency_ms: int


THINKING_BLOCK = re.compile(r"\s*<thinking>.*?</thinking>", re.DOTALL)
CODE_FENCE = re.compile(r"```(?:json|javascript)?\s*(.*?)```", re.DOTALL)


def _extract_json(text: str) -> dict[str, Any]:
    """Extract the first balanced JSON object from a model response.

    Handles plain JSON, markdown-fenced JSON, and responses that prefix the
    JSON with a <thinking>...</thinking> block (P3 / reasoning models). When a
    thinking block is present, the stripped text is searched before the raw
    text so a balanced JSON draft inside the block cannot shadow the final
    answer.

    Raises:
        RuntimeError: If no valid JSON object is found.
    """
    stripped = THINKING_BLOCK.sub("", text)
    if stripped != text:
        candidates = [stripped, text]
        candidates.extend(CODE_FENCE.findall(stripped))
        candidates.extend(CODE_FENCE.findall(text))
    else:
        candidates = [text]
        candidates.extend(CODE_FENCE.findall(text))

    for candidate in candidates:
        start = candidate.find("{")
        while start != -1:
            depth = 0
            in_string = False
            escaped = False
            for i in range(start, len(candidate)):
                ch = candidate[i]
                if in_string:
                    if escaped:
                        escaped = False
                    elif ch == "\\":
                        escaped = True
                    elif ch == '"':
                        in_string = False
                    continue
                if ch == '"':
                    in_string = True
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(candidate[start : i + 1])
                        except json.JSONDecodeError:
                            break
            start = candidate.find("{", start + 1)
    raise RuntimeError("Model response contains no valid JSON object")


def query_llm(
    client: openai.OpenAI,
    model_name: str,
    system_prompt: str,
    title: str,
    abstract: str,
    *,
    temperature: float = 0.0,
    response_format: str | None = "json_object",
    max_tokens: int | None = None,
    reasoning_effort: str | None = None,
    timeout: float = 60.0,
) -> LLMCallResult:
    """Query the LLM for a screening decision on a paper.

    Args:
        client: OpenAI-compatible client.
        model_name: Model identifier.
        system_prompt: System prompt for the screening task.
        title: Paper title.
        abstract: Paper abstract.
        temperature: Sampling temperature, passed through to the API.
        response_format: "json_object" for constrained JSON output, or None to
            omit the constraint (P3, whose <thinking> output conflicts with
            JSON-only mode).
        max_tokens: Maximum completion tokens, sent to the API when set
            (omitted when None so models keep their default budget).
        reasoning_effort: vLLM reasoning effort ("low"/"medium"/"high"), sent
            in the request body via ``extra_body`` for reasoning models
            (omitted when None).
        timeout: Request timeout in seconds.

    Returns:
        LLMCallResult with the parsed result dict plus per-call provenance:
        token usage breakdown (prompt/completion/total), reasoning and cached
        prompt tokens, the echoed model id, the system fingerprint, and the
        client-measured latency_ms around the API call.

    Raises:
        RuntimeError: If the response cannot be parsed as a JSON object, or if
            the response was truncated (finish_reason=length) — in that case
            ``max_tokens`` should be raised so the completion is not cut off.
    """
    kwargs: dict[str, Any] = {
        "model": model_name,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": f"<paper>\n<title>{title}</title>\n<abstract>{abstract}</abstract>\n</paper>"},
        ],
        "temperature": temperature,
        "timeout": timeout,
    }
    if response_format is not None:
        kwargs["response_format"] = {"type": response_format}
    if max_tokens is not None:
        kwargs["max_tokens"] = max_tokens
    if reasoning_effort is not None:
        kwargs["extra_body"] = {"reasoning_effort": reasoning_effort}

    started = time.perf_counter()
    response = client.chat.completions.create(**kwargs)
    latency_ms = int((time.perf_counter() - started) * 1000)

    finish_reason = getattr(response.choices[0], "finish_reason", None)
    if finish_reason == "length":
        raise RuntimeError(
            "LLM response was truncated (finish_reason=length); "
            "raise max_tokens so the completion is not cut off."
        )

    usage = getattr(response, "usage", None)

    content = response.choices[0].message.content or ""
    try:
        result = _extract_json(content)
    except RuntimeError:
        message = response.choices[0].message
        reasoning_field = getattr(message, "reasoning", None)
        print(
            f"  JSON parse failure diagnostic: finish_reason={finish_reason!r} "
            f"completion_tokens={getattr(usage, 'completion_tokens', None)} "
            f"reasoning_tokens={getattr(getattr(usage, 'completion_tokens_details', None), 'reasoning_tokens', None)} "
            f"content_len={len(content)} "
            f"reasoning_field={'present (' + str(len(str(reasoning_field))) + ' chars)' if reasoning_field else 'absent'} "
            f"content_prefix={content[:800]!r}"
        )
        raise

    prompt_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
    completion_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
    total_tokens = int(getattr(usage, "total_tokens", 0) or 0)
    completion_details = getattr(usage, "completion_tokens_details", None)
    prompt_details = getattr(usage, "prompt_tokens_details", None)
    reasoning_raw = getattr(completion_details, "reasoning_tokens", None)
    cached_raw = getattr(prompt_details, "cached_tokens", None)
    reasoning_tokens = int(reasoning_raw) if reasoning_raw is not None else None
    cached_prompt_tokens = int(cached_raw) if cached_raw is not None else None

    system_fingerprint = getattr(response, "system_fingerprint", None)
    if not isinstance(system_fingerprint, str):
        system_fingerprint = None

    echoed_model = getattr(response, "model", None)
    if not isinstance(echoed_model, str) or not echoed_model:
        echoed_model = model_name

    return LLMCallResult(
        result=result,
        model=echoed_model,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        total_tokens=total_tokens,
        reasoning_tokens=reasoning_tokens,
        cached_prompt_tokens=cached_prompt_tokens,
        system_fingerprint=system_fingerprint,
        latency_ms=latency_ms,
    )


# ---------------------------------------------------------------------------
# Models endpoint snapshot (run provenance)
# ---------------------------------------------------------------------------

def _model_payload(model: Any) -> dict[str, Any]:
    """Serialize one /v1/models entry, preserving non-standard fields."""
    payload: dict[str, Any]
    try:
        payload = dict(model.model_dump())
    except Exception:
        try:
            payload = dict(model)
        except Exception:
            payload = {}
    for field in ("id", "object", "created", "owned_by", "mode",
                  "max_input_tokens", "max_output_tokens"):
        if field not in payload and getattr(model, field, None) is not None:
            payload[field] = getattr(model, field, None)
    payload.pop("model_extra", None)
    return payload


def fetch_models_snapshot(client: "openai.OpenAI") -> str:
    """Snapshot the raw /v1/models payload as a JSON string for run provenance.

    Best-effort: any failure logs a warning and returns "[]" so the screening
    run is never blocked by the models endpoint.
    """
    try:
        page = client.models.list()
        snapshot = [_model_payload(item) for item in (getattr(page, "data", None) or [])]
        return json.dumps(snapshot, ensure_ascii=False, default=str)
    except Exception as exc:
        logger.warning("models snapshot unavailable (%s); using []", exc)
        return "[]"


# ---------------------------------------------------------------------------
# Database helpers
# ---------------------------------------------------------------------------

def get_papers(
    conn: sqlite3.Connection,
    query_ids: Optional[list[int]] = None,
) -> list[tuple[int, str, str]]:
    """Return (paper_id, title, abstract) rows for the selected papers.

    ``query_ids`` of None (or an empty list) selects the full corpus;
    otherwise papers are selected via the v2 ``paper_queries`` junction table.
    HTML entities in title and abstract are unescaped.
    """
    if not query_ids:
        query = "SELECT id, title, abstract FROM papers ORDER BY id"
        params: tuple = ()
    else:
        placeholders = ",".join("?" for _ in query_ids)
        query = textwrap.dedent(f"""
            SELECT DISTINCT p.id, p.title, p.abstract
            FROM papers AS p
            JOIN paper_queries AS pq ON pq.paper_id = p.id
            WHERE pq.query_id IN ({placeholders})
            ORDER BY p.id
        """)
        params = tuple(query_ids)
    return [
        (paper_id, html.unescape(title), html.unescape(abstract))
        for paper_id, title, abstract in conn.execute(query, params)
    ]


def insert_run(
    conn: sqlite3.Connection,
    model: str,
    prompt_text: str,
    misc: str = "",
) -> int:
    """Insert a new screening run and return its ID."""
    query = textwrap.dedent("""
        INSERT INTO runs (model, prompt_text, misc)
        VALUES (?, ?, ?)
        RETURNING id
    """)
    (run_id,) = conn.execute(query, (model, prompt_text, misc)).fetchone()
    return run_id


def insert_decision(
    conn: sqlite3.Connection,
    run_id: int,
    paper_id: int,
    decision: str,
    criterion: str,
    justification: str,
    excerpt: str,
    excerpt_verified: bool,
    tokens_used: int,
) -> int:
    """Insert a screening decision for a paper."""
    query = textwrap.dedent("""
        INSERT INTO decisions
            (run_id, paper_id, decision, criterion, justification, excerpt, excerpt_verified, tokens_used)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        RETURNING id
    """)
    (decision_id,) = conn.execute(
        query,
        (run_id, paper_id, decision, criterion, justification, excerpt, excerpt_verified, tokens_used),
    ).fetchone()
    return decision_id


# ---------------------------------------------------------------------------
# Resume / checkpoint helpers (eval JSONL path)
# ---------------------------------------------------------------------------

def _file_combination_mismatch(
    out_path: Path,
    model: str,
    prompt_id: str,
    temperature: float,
    run: int,
) -> list[tuple[str, Any, Any]]:
    """Return the run-key fields where an existing out file disagrees with the args.

    Reads the file's JSONL records and compares every record's model /
    prompt_id / temperature / run against the current arguments. Returns
    ``(field, file_value, current_value)`` for each differing field; an
    empty list means the file matches the current combination (or holds no
    records). The file is only read, never modified.
    """
    mismatches: list[tuple[str, Any, Any]] = []
    for record in _read_jsonl_records(out_path):
        for field, current in (
            ("model", model),
            ("prompt_id", prompt_id),
            ("temperature", temperature),
            ("run", run),
        ):
            file_value = record.get(field)
            if file_value != current and not (
                isinstance(file_value, (int, float))
                and isinstance(current, (int, float))
                and float(file_value) == float(current)
            ):
                if all(f[0] != field for f in mismatches):
                    mismatches.append((field, file_value, current))
    return mismatches


def _read_jsonl_records(out_path: Path) -> list[dict[str, Any]]:
    """Parse a JSONL file into a list of record dicts (blank lines skipped).""" 
    records: list[dict[str, Any]] = []
    with out_path.open(encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if not line:
                continue
            record = json.loads(line)
            if isinstance(record, dict):
                records.append(record)
    return records


def _llm_run_key(
    model: str,
    model_version: str,
    prompt_id: str,
    temperature: float,
    run: int,
) -> tuple:
    """The ``eval_runs`` key for an LLM screening run.

    Mirrors ``src.eval_store._run_key`` for method="llm" (model_version /
    prompt_id normalised to empty string, temperature/run coerced) so DB
    lookups and checkpoints always agree on the same run row.
    """
    return ("llm", model, model_version or "", prompt_id or "",
            float(temperature), int(run))


def _recorded_paper_ids(
    conn: sqlite3.Connection,
    model: str,
    model_version: str,
    prompt_id: str,
    temperature: float,
    run: int,
) -> set[int]:
    """Paper ids already checkpointed in the DB for this exact run key.

    ``model_version`` and ``prompt_id`` are normalised to empty string when
    falsy so the lookup matches ``eval_store._run_key``. Returns an empty
    set when no ``eval_runs`` row exists for the key (nothing recorded yet).
    """
    row = conn.execute(
        "SELECT id FROM eval_runs WHERE method = ? AND model = ? AND "
        "model_version = ? AND prompt_id = ? AND temperature = ? AND run_index = ?",
        ("llm", model, model_version or "", prompt_id or "",
         float(temperature), int(run)),
    ).fetchone()
    if row is None:
        return set()
    return {r[0] for r in conn.execute(
        "SELECT paper_id FROM evals WHERE run_id = ?", (row[0],)
    )}


def _reconstruct_records_from_db(
    conn: sqlite3.Connection,
    run_key: tuple,
    selection: list[tuple[int, str, str]],
) -> dict[int, dict[str, Any]]:
    """Rebuild JSONL records for selected papers that are checkpointed in the DB.

    The final artifact must be the complete, id-ordered union, but after a
    crash the JSONL file is absent or stale — only the DB is the source of
    truth. For each selected paper with an ``evals`` row for the run key,
    rebuild the record from the stored columns plus the run-level
    provenance and the paper title. Returns ``{}`` when no run row exists.
    """
    method, model, model_version, prompt_id, temperature, run_index = run_key
    run = conn.execute(
        "SELECT id, base_url, models_snapshot FROM eval_runs WHERE method=? AND "
        "model=? AND model_version=? AND prompt_id=? AND temperature=? AND "
        "run_index=?",
        (method, model, model_version, prompt_id, temperature, run_index),
    ).fetchone()
    if run is None or not selection:
        return {}
    run_id, base_url, models_snapshot = run
    titles = {pid: title for pid, title, _abstract in selection}
    placeholders = ",".join("?" for _ in selection)
    rows = conn.execute(
        "SELECT paper_id, decision, score, confidence, rationale, "
        "matched_keywords, latency_ms, prompt_tokens, completion_tokens, "
        "total_tokens, reasoning_tokens, cached_prompt_tokens, "
        "system_fingerprint FROM evals WHERE run_id=? AND paper_id IN "
        f"({placeholders}) ORDER BY paper_id",
        (run_id, *(pid for pid, _t, _a in selection)),
    ).fetchall()
    columns = ("paper_id", "decision", "score", "confidence", "rationale",
               "matched_keywords", "latency_ms", "prompt_tokens",
               "completion_tokens", "total_tokens", "reasoning_tokens",
               "cached_prompt_tokens", "system_fingerprint")
    out: dict[int, dict[str, Any]] = {}
    for row in rows:
        # Works for both sqlite3.Row and plain tuples (tests use plain conns).
        v = dict(zip(columns, row))
        matched = v["matched_keywords"]
        if matched:
            try:
                matched = json.loads(matched)
            except (TypeError, ValueError):
                matched = []
        out[v["paper_id"]] = {
            "eval_id": f"eval-{run_index}-{v['paper_id']}",
            "paper_id": v["paper_id"],
            "title": titles.get(v["paper_id"], ""),
            "method": method,
            "model": model,
            "model_version": model_version,
            "prompt_id": prompt_id,
            "decision": v["decision"],
            "score": v["score"],
            "confidence": v["confidence"],
            "matched_keywords": matched,
            "rationale": v["rationale"],
            "temperature": temperature,
            "run": run_index,
            "timestamp": "",
            "base_url": base_url,
            "models_snapshot": models_snapshot,
            "prompt_tokens": v["prompt_tokens"],
            "completion_tokens": v["completion_tokens"],
            "total_tokens": v["total_tokens"],
            "reasoning_tokens": v["reasoning_tokens"],
            "cached_prompt_tokens": v["cached_prompt_tokens"],
            "system_fingerprint": v["system_fingerprint"],
            "latency_ms": v["latency_ms"],
        }
    return out


# ---------------------------------------------------------------------------
# Main screening logic
# ---------------------------------------------------------------------------

def run_screening(
    conn: sqlite3.Connection,
    client: openai.OpenAI,
    model: str,
    system_prompt: str,
    query_ids: list[int],
    max_retries: int = 3,
    dry_run: bool = False,
) -> int:
    """Run LLM screening on papers matching query_ids.

    Args:
        conn: SQLite connection.
        client: OpenAI-compatible client.
        model: Model identifier.
        system_prompt: System prompt for screening.
        query_ids: List of query IDs to screen papers from.
        max_retries: Maximum retry attempts per paper.
        dry_run: If True, print actions without calling the API.

    Returns:
        The run_id.
    """
    run_id = insert_run(conn, model, system_prompt, "")
    print(f"Started screening run {run_id}.")

    papers = get_papers(conn, query_ids)
    print(f"Screening {len(papers)} papers...")

    for paper_id, title, abstract in papers:
        if dry_run:
            print(f"[DRY RUN] Would screen paper {paper_id}: {title}")
            continue

        for attempt in range(max_retries):
            try:
                call = query_llm(client, model, system_prompt, title, abstract)
                res = call.result
                excerpt = res.get("excerpt", "")
                excerpt_verified = verify_excerpt(excerpt, abstract)
                decision = res.get("decision", "EXCLUDE")
                criterion = res.get("criterion", "")
                justification = res.get("justification", "")

                insert_decision(
                    conn, run_id, paper_id,
                    decision, criterion, justification,
                    excerpt, excerpt_verified, call.total_tokens,
                )
                print(
                    f"  Paper {paper_id}: {decision} "
                    f"(verified={excerpt_verified}, tokens={call.total_tokens})"
                )
                break
            except Exception as exc:
                print(f"  attempt {attempt + 1}/{max_retries} failed: {exc}")
        else:
            raise RuntimeError(
                f"Paper {paper_id} failed after {max_retries} attempts"
            )

        conn.commit()

    print(f"Screening run {run_id} complete.")
    return run_id


# ---------------------------------------------------------------------------
# Eval-mode screening: classify into the 3-class scheme and emit JSONL
# ---------------------------------------------------------------------------


def _to_float(value: Any) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except (TypeError, ValueError):
        return None


def _normalize_eval_result(result: dict[str, Any]) -> dict[str, Any]:
    """Validate and normalize an LLM JSON response into eval fields."""
    decision = (result.get("decision") or "").strip().lower()
    if decision not in LABELS:
        raise ValueError(f"LLM returned invalid decision: {decision!r}")
    techniques = result.get("techniques") or []
    if not isinstance(techniques, list):
        techniques = [str(techniques)]
    return {
        "decision": decision,
        "score": _to_float(result.get("relevance_score")),
        "confidence": _to_float(result.get("confidence")),
        "matched_keywords": techniques,
        "rationale": result.get("rationale", ""),
    }


def screen_to_jsonl(
    conn: sqlite3.Connection,
    client: "openai.OpenAI",
    model: str,
    system_prompt: str,
    out_path: str | Path,
    query_ids: Optional[list[int]] = None,
    prompt_id: str = "P1",
    model_version: str = "",
    temperature: float = 0.0,
    max_retries: int = 3,
    run: int = 1,
    dry_run: bool = False,
    base_url: Optional[str] = None,
    limit: Optional[int] = None,
    concurrency: int = 5,
    timeout: float = 60.0,
    max_tokens: int | None = None,
    reasoning_effort: str | None = None,
    response_format_override: str = "auto",
) -> int:
    """Screen papers and write eval JSONL (one line per paper).

    The JSONL matches the schema consumed by
    ``src.eval_store.ingest_eval_file``. The LLM classifies each paper into the
    locked three-class scheme (in-scope / out-of-scope / hybrid). Each record
    carries per-call provenance (token usage breakdown, client-side latency_ms,
    system_fingerprint) plus the run-level ``base_url`` and the raw
    ``models_snapshot`` captured once at run start. ``query_ids=None`` (or an
    empty list) screens the full corpus.

    ``limit`` keeps only the first N papers by id — the corpus is already
    id-ordered, so the selection is deterministic; ``limit=None`` screens all
    selected papers, and a non-positive ``limit`` raises ``ValueError``.

    ``concurrency`` is the number of worker threads issuing LLM requests in
    parallel; the vLLM server batches concurrent requests internally
    (continuous batching), so client-side concurrency gives near-linear
    speedup. ``concurrency=1`` preserves the original sequential semantics.
    ``timeout`` is the per-request client timeout in seconds (default 60).
    ``max_tokens`` and ``reasoning_effort`` are forwarded to every LLM call
    (both omitted from the request when ``None``) so reasoning models such as
    gpt-oss can be screened; ``response_format_override`` selects the output
    mode — ``auto`` keeps the per-prompt default (P1/P2/P4 ``json_object``,
    P3/P5 unconstrained), ``json_object`` forces constrained JSON, and ``none``
    drops it entirely for servers that reject ``response_format``.
    The models snapshot and the base URL are resolved once per run, before the
    pool starts, and records are always written in the original paper-id order
    regardless of completion order, so the output is deterministic.

    Failure isolation: a single paper that exhausts its ``max_retries``
    attempts is skipped and does not abort the run — the remaining papers are
    still screened and the JSONL is written with every successful record. The
    omitted paper ids are logged and can be retried on a later re-run (the
    checkpoint feature resumes from the DB, so only the still-missing papers
    are re-called). Only run-level failures (e.g. an unwritable output path)
    leave ``out_path`` unchanged.

    Atomicity: records are written to a temporary file in the same directory
    as ``out_path`` and moved into place via ``os.replace`` only after the
    whole run completes. The temporary file is removed best-effort on a
    run-level failure.

    Crash safety / resume: every successful LLM call is checkpointed to the
    database immediately (via ``src.eval_store.ingest_eval_records``), with the
    DB as the source of truth — the first checkpoint creates the ``eval_runs``
    row. Re-running the same command (same model / prompt_id / temperature /
    run) resumes: papers already recorded for that run key are skipped with no
    API calls, and a partial ``out_path`` holding the same combination is
    reused. A file that belongs to a different combination raises ``ValueError``
    (the file is left untouched). When nothing is left to screen, the run is a
    no-op (no API calls, ``out_path`` untouched) and the selection size is
    returned. On success the final JSONL is the complete, id-ordered union of
    the kept records and the new checkpoints; the number of records written is
    returned (omitting any paper that exhausted its retries).
    """
    out_path = Path(out_path)
    if base_url is None:
        base_url = str(client.base_url)
    if limit is not None and limit <= 0:
        raise ValueError(f"limit must be a positive integer, got {limit}")
    if concurrency < 1:
        raise ValueError(f"concurrency must be a positive integer, got {concurrency}")
    if response_format_override not in ("auto", "json_object", "none"):
        raise ValueError(
            f"response_format_override must be 'auto', 'json_object', or 'none', "
            f"got {response_format_override!r}"
        )
    if reasoning_effort is not None and reasoning_effort not in ("low", "medium", "high"):
        raise ValueError(
            f"reasoning_effort must be 'low', 'medium', 'high', or None, "
            f"got {reasoning_effort!r}"
        )
    if max_tokens is not None and not (isinstance(max_tokens, int) and max_tokens > 0):
        raise ValueError(f"max_tokens must be a positive integer, got {max_tokens!r}")
    if out_path.exists():
        mismatch = _file_combination_mismatch(
            out_path, model, prompt_id, temperature, run
        )
        if mismatch:
            raise ValueError(
                f"{out_path} already holds records for a different screening "
                "combination: "
                + "; ".join(
                    f"{field}: file has {file_value!r}, this run uses "
                    f"{current_value!r}"
                    for field, file_value, current_value in mismatch
                )
                + " — pass a different --out, or remove the stale file."
            )
        kept_records = _read_jsonl_records(out_path)
    else:
        kept_records = []
    done_ids: set[int] = {
        int(record["paper_id"])
        for record in kept_records
        if isinstance(record.get("paper_id"), int)
    }
    if not dry_run:
        done_ids.update(_recorded_paper_ids(conn, model, model_version, prompt_id, temperature, run))
    if response_format_override == "json_object":
        response_format: str | None = "json_object"
    elif response_format_override == "none":
        response_format = None
    else:
        response_format = get_response_format(prompt_id)
    selection = get_papers(conn, query_ids)
    if limit is not None:
        selection = selection[:limit]
    if not dry_run:
        pending = [p for p in selection if p[0] not in done_ids]
        done_in_selection = len(selection) - len(pending)
        if pending and done_in_selection:
            print(
                f"Resuming: {done_in_selection} of {len(selection)} selected "
                f"papers already recorded for this run; screening {len(pending)}."
            )
        if not pending:
            print(
                f"nothing to screen (all {len(selection)} papers already recorded "
                "for this run combination); no API calls"
            )
            return len(selection)
    # Fetched only when something is actually pending: a no-op resume must
    # make zero API calls, including the /v1/models snapshot.
    models_snapshot = (
        fetch_models_snapshot(client) if client is not None and not dry_run else "[]"
    )
    lines_written = 0
    tmp_path_ = out_path.with_name(f"{out_path.name}.tmp.{os.getpid()}.{time.time_ns()}")
    try:
        with tmp_path_.open("w", encoding="utf-8") as fh:
            if dry_run:
                for paper_id, title, abstract in selection:
                    record = {
                        "eval_id": f"eval-{run}-{paper_id}", "paper_id": paper_id,
                        "title": title, "method": "llm", "model": model,
                        "model_version": model_version, "prompt_id": prompt_id,
                        "decision": "out-of-scope", "score": None, "confidence": None,
                        "matched_keywords": [], "rationale": "[DRY RUN]",
                        "temperature": temperature, "run": run, "timestamp": "",
                        "base_url": base_url, "models_snapshot": models_snapshot,
                        "prompt_tokens": None, "completion_tokens": None,
                        "total_tokens": None, "reasoning_tokens": None,
                        "cached_prompt_tokens": None, "system_fingerprint": None,
                        "latency_ms": None,
                    }
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                    lines_written += 1
            else:
                run_key = _llm_run_key(model, model_version, prompt_id, temperature, run)
                db_write_lock = threading.Lock()
                failed: dict[int, Exception] = {}

                def screen_one(paper_id: int, title: str, abstract: str) -> dict[str, Any] | None:
                    """One paper: retry loop with backoff, then the JSONL record.

                    Returns the record on success. If every attempt fails the
                    paper is recorded in ``failed`` and ``None`` is returned — the
                    run continues and the paper is omitted from the output (it can
                    be retried on a later re-run).
                    """
                    last_error: Exception | None = None
                    for attempt in range(max_retries):
                        try:
                            call = query_llm(
                                client, model, system_prompt, title, abstract,
                                temperature=temperature,
                                response_format=response_format,
                                max_tokens=max_tokens,
                                reasoning_effort=reasoning_effort,
                                timeout=timeout,
                            )
                            ev = _normalize_eval_result(call.result)
                            return {
                                "eval_id": f"eval-{run}-{paper_id}",
                                "paper_id": paper_id,
                                "title": title,
                                "method": "llm",
                                "model": model,
                                "model_version": model_version,
                                "prompt_id": prompt_id,
                                "decision": ev["decision"],
                                "score": ev["score"],
                                "confidence": ev["confidence"],
                                "matched_keywords": ev["matched_keywords"],
                                "rationale": ev["rationale"],
                                "temperature": temperature,
                                "run": run,
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                                "base_url": base_url,
                                "models_snapshot": models_snapshot,
                                "prompt_tokens": call.prompt_tokens,
                                "completion_tokens": call.completion_tokens,
                                "total_tokens": call.total_tokens,
                                "reasoning_tokens": call.reasoning_tokens,
                                "cached_prompt_tokens": call.cached_prompt_tokens,
                                "system_fingerprint": call.system_fingerprint,
                                "latency_ms": call.latency_ms,
                            }
                        except Exception as exc:
                            last_error = exc
                            print(f"  attempt {attempt + 1}/{max_retries} failed for paper {paper_id}: {exc}")
                            if attempt + 1 < max_retries:
                                time.sleep(2 ** attempt)
                    assert last_error is not None
                    failed[paper_id] = last_error

                with concurrent.futures.ThreadPoolExecutor(max_workers=concurrency) as pool:
                    futures: dict[int, concurrent.futures.Future[dict[str, Any]]] = {
                        paper_id: pool.submit(screen_one, paper_id, title, abstract)
                        for paper_id, title, abstract in pending
                    }
                    records: dict[int, dict[str, Any]] = {}
                    for future in concurrent.futures.as_completed(futures.values()):
                        paper_id = next(pid for pid, fut in futures.items() if fut is future)
                        record = future.result()
                        if record is None:
                            continue
                        records[paper_id] = record
                        # Per-paper checkpoint: the DB is the resume source of
                        # truth, so each successful call is committed immediately.
                        with db_write_lock:
                            ingest_eval_records(conn, [record])
                        print(f"  Paper {paper_id}: {record['decision']} (conf={record['confidence']})")
                # Keep the run-level provenance columns (first-writer-wins) and
                # make sure the DB carries every paper in this selection.
                with db_write_lock:
                    _get_or_create_run(conn, run_key, base_url, models_snapshot)
                    conn.commit()
                # Complete, id-ordered union: DB-reconstructed done records
                # (the file may be absent/stale after a crash) < existing file
                # records < new records. The DB is the resume source of truth,
                # so papers checkpointed but not yet in the file are rebuilt.
                all_records: dict[int, dict[str, Any]] = _reconstruct_records_from_db(
                    conn, run_key, selection
                )
                for r in kept_records:
                    if isinstance(r.get("paper_id"), int):
                        all_records[r["paper_id"]] = r
                all_records.update(records)
                for paper_id, _title, _abstract in selection:
                    if paper_id in failed:
                        continue
                    record = all_records[paper_id]
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                    lines_written += 1
                if failed:
                    print(
                        f"WARNING: {len(failed)} of {len(selection)} papers "
                        "exhausted their retries and were omitted from the output "
                        "(re-run to retry them): "
                        + ", ".join(f"paper {pid}" for pid in sorted(failed)),
                        file=sys.stderr,
                    )
                    for pid in sorted(failed):
                        print(f"  paper {pid}: last error: {failed[pid]}", file=sys.stderr)
        os.replace(tmp_path_, out_path)
    except BaseException:
        try:
            tmp_path_.unlink()
        except OSError:
            pass
        raise
    print(f"Wrote {lines_written} eval records to {out_path}")
    return lines_written

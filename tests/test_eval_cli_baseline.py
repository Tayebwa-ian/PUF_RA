"""Tests for TASK-020 S3.5: `puf eval baseline` threshold-derivation + run wiring.

`puf relevance baseline` auto-derives its threshold from
``ground_truth_consensus`` (kept-positive mapping, default ``recall_beta``
criterion), but the ``puf eval baseline`` subcommand — which additionally
supports ``--method embedding`` — only accepted an explicit ``--threshold``
(argparse default ``0.15``) and had no ``--run`` flag (the exporters silently
defaulted to ``run=1``). These tests pin the new subparser configuration
(``_build_parser``) and prove the CLI forwards ``--derive-threshold`` /
``--criterion`` / ``--beta`` / ``--precision-floor`` / ``--run`` to
:func:`derive_threshold` and the JSONL exporters.

No network, no LLM: temp-file DBs built via the repo schema helpers, and the
embedding path is covered with tiny fake vectors cached in
``paper_embeddings`` plus a 3-D topic vector pre-seeded in
``topic_embeddings`` (the cosine code reads both back, so no API call is
ever made).
"""

from __future__ import annotations

import json
from unittest import mock

import pytest

from cli.eval import _build_parser, main as eval_main
from src.db import get_connection
from src.db_schema import create_schema
from src.embeddings import store_embedding
from src.relevance import derive_threshold
from tests.test_embeddings import _seed_topic_row


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

#: Labels where recall_beta and f1 genuinely disagree (same shape as
#: tests/test_relevance_cli.py::_seed_cli_db and
#: tests/test_relevance.py::test_derive_threshold_default_is_recall_beta).
LEXICAL_LABELS: dict[int, str] = {
    1: "in-scope", 2: "in-scope", 3: "hybrid",
    4: "out-of-scope", 5: "out-of-scope",
    6: "out-of-scope", 7: "out-of-scope",
}

#: Deterministic injected keyword scores for papers 1-8 (paper 8 unlabelled).
LEXICAL_SCORES: list[tuple[int, float]] = [
    (1, 0.3), (2, 0.78), (3, 0.96), (4, 0.36),
    (5, 0.37), (6, 0.93), (7, 0.7), (8, 0.13),
]

#: Topic vector vs paper vectors (3-d). Kept papers (1-3) are close to the
#: topic, out-of-scope papers (4-7) far; paper 8 sits in between.
EMBEDDING_TOPIC = [1.0, 0.0, 0.0]
EMBEDDING_VECTORS: dict[int, list[float]] = {
    1: [0.9, 0.3, 0.0],   # sim 0.9487 (kept)
    2: [0.8, 0.4, 0.0],   # sim 0.8944 (kept)
    3: [0.7, 0.5, 0.0],   # sim 0.8137 (kept, min positive)
    4: [0.3, 0.7, 0.0],   # sim 0.3939 (max negative)
    5: [0.2, 0.8, 0.0],   # sim 0.2425
    6: [0.1, 0.9, 0.0],   # sim 0.1104
    7: [0.05, 0.95, 0.0],  # sim 0.0526
    8: [0.5, 0.5, 0.0],   # sim 0.7071 (unlabelled)
}


def _seed_db(
    db_path,
    labels: dict[int, str] | None = None,
    vectors: dict[int, list[float]] | None = None,
) -> None:
    """8 papers + optional ground_truth_consensus / paper_embeddings rows."""
    with get_connection(db_path) as conn:
        create_schema(conn)
        for i in range(1, 9):
            conn.execute(
                """INSERT INTO papers
                   (id, title, authors, year, abstract, publication_title, doi)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (i, f"Paper {i}", "A", 2020, "placeholder", "V", f"10.1/eval{i}"),
            )
        for pid, label in (labels or {}).items():
            conn.execute(
                "INSERT INTO ground_truth_consensus "
                "(paper_id, consensus_label, n_annotators, n_agree, method) "
                "VALUES (?, ?, 2, 2, 'unanimous')",
                (pid, label),
            )
        for pid, vec in (vectors or {}).items():
            store_embedding(conn, pid, "octen-embedding-8b", vec)
        conn.commit()


def _read_jsonl(path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# ---------------------------------------------------------------------------
# (d) Subparser configuration (argparse-level)
# ---------------------------------------------------------------------------

def test_eval_baseline_cli_defaults():
    """The baseline subcommand must default to recall_beta / beta=2.0 / run=1 /
    no precision floor / no explicit threshold (None -> 0.15 in the handler)."""
    args = _build_parser().parse_args(
        ["baseline", "--method", "keyword", "--out", "x.jsonl"]
    )
    assert args.criterion == "recall_beta"
    assert args.beta == 2.0
    assert args.precision_floor is None
    assert args.run == 1
    assert args.threshold is None
    assert args.derive_threshold is False


def test_eval_baseline_cli_accepts_recall_beta_configuration():
    """--criterion recall_beta plus the full recall_beta configuration parses."""
    args = _build_parser().parse_args(
        ["baseline", "--method", "keyword", "--out", "x.jsonl",
         "--criterion", "recall_beta", "--beta", "3", "--precision-floor", "0.5",
         "--run", "7"]
    )
    assert args.criterion == "recall_beta"
    assert args.beta == 3.0
    assert args.precision_floor == 0.5
    assert args.run == 7


def test_eval_baseline_cli_invalid_criterion_exits():
    """An unknown criterion is rejected by argparse (SystemExit, code 2)."""
    with pytest.raises(SystemExit) as exc:
        _build_parser().parse_args(
            ["baseline", "--method", "keyword", "--out", "x.jsonl",
             "--criterion", "bogus"]
        )
    assert exc.value.code == 2


# ---------------------------------------------------------------------------
# (a) derive wiring: the derived threshold actually reaches the JSONL
# ---------------------------------------------------------------------------

def test_eval_baseline_derive_uses_derived_threshold(tmp_path, capsys):
    """--derive-threshold must use the recall_beta threshold from
    ground_truth_consensus (kept-positive mapping), printed and recorded."""
    db = tmp_path / "t.db"
    out = tmp_path / "baseline.jsonl"
    _seed_db(db, labels=LEXICAL_LABELS)

    with get_connection(db) as conn:
        with mock.patch("src.relevance._scores_for_corpus", return_value=LEXICAL_SCORES):
            expected = derive_threshold(conn, method="keyword")
    # Hand-check on LEXICAL_SCORES: max F-beta (beta=2) is 15/19 on the
    # plateau t in [0.00, 0.30] (3 kept kept, 4 discarded discarded); the
    # most-selective tie-break returns the plateau top 0.30. f1 would pick
    # 0.78, so the criteria genuinely disagree.
    assert expected == pytest.approx(0.30, abs=1e-6)

    with mock.patch("src.relevance._scores_for_corpus", return_value=LEXICAL_SCORES):
        rc = eval_main([
            "baseline", "--method", "keyword", "--out", str(out),
            "--derive-threshold", "--db", str(db),
        ])

    assert rc == 0
    printed = capsys.readouterr().out
    assert "Derived threshold (recall_beta) from ground truth: 0.3000" in printed
    records = _read_jsonl(out)
    assert len(records) == 8
    assert all(r["run"] == 1 for r in records)  # default run
    assert all(r["eval_id"] == f"eval-1-{r['paper_id']}" for r in records)
    assert all("vs threshold 0.3" in r["rationale"] for r in records)
    assert "Wrote 8 baseline eval record(s) to" in printed


def test_eval_baseline_derive_fallback_without_ground_truth(tmp_path, capsys):
    """With no usable ground truth, --derive-threshold falls back to the 0.15
    default and says so (today's behaviour, preserved)."""
    db = tmp_path / "t.db"
    out = tmp_path / "baseline.jsonl"
    _seed_db(db)  # papers only, no consensus rows

    rc = eval_main([
        "baseline", "--method", "keyword", "--out", str(out),
        "--derive-threshold", "--db", str(db),
    ])

    assert rc == 0
    printed = capsys.readouterr().out
    assert "No usable ground truth (ground_truth_consensus)" in printed
    assert "fallback threshold 0.15" in printed
    records = _read_jsonl(out)
    assert all("vs threshold 0.15" in r["rationale"] for r in records)


# ---------------------------------------------------------------------------
# (b) --run lands in the JSONL records
# ---------------------------------------------------------------------------

def test_eval_baseline_run_flag_lands_in_records(tmp_path):
    """--run 7 must be carried into every record (run field + eval_id prefix)."""
    db = tmp_path / "t.db"
    out = tmp_path / "baseline.jsonl"
    _seed_db(db, labels=LEXICAL_LABELS)

    rc = eval_main([
        "baseline", "--method", "keyword", "--out", str(out),
        "--run", "7", "--db", str(db),
    ])

    assert rc == 0
    records = _read_jsonl(out)
    assert len(records) == 8
    assert all(r["run"] == 7 for r in records)
    assert all(r["eval_id"] == f"eval-7-{r['paper_id']}" for r in records)


# ---------------------------------------------------------------------------
# (c) explicit --threshold wins over --derive-threshold
# ---------------------------------------------------------------------------

def test_eval_baseline_explicit_threshold_wins_over_derive(tmp_path, capsys):
    """An explicit --threshold 0.5 must be used even when --derive-threshold is
    passed (derive would otherwise return 0.30 on this fixture)."""
    db = tmp_path / "t.db"
    out = tmp_path / "baseline.jsonl"
    _seed_db(db, labels=LEXICAL_LABELS)

    rc = eval_main([
        "baseline", "--method", "keyword", "--out", str(out),
        "--threshold", "0.5", "--derive-threshold", "--db", str(db),
    ])

    assert rc == 0
    printed = capsys.readouterr().out
    assert "Derived threshold" not in printed
    records = _read_jsonl(out)
    assert all("vs threshold 0.5" in r["rationale"] for r in records)


# ---------------------------------------------------------------------------
# (e) embedding derive with cached vectors (no API)
# ---------------------------------------------------------------------------

def test_derive_threshold_embedding_uses_cached_vectors(tmp_path):
    """derive_threshold(method='embedding') must sweep the cosine similarities
    of the CACHED paper_embeddings vectors (no API call) and return a float.
    Hand-check: all-kept/all-discarded holds for t in (0.3939, 0.8137]; the
    most-selective point on the 0.01 grid is 0.81 (F-beta = 1.0 there)."""
    db = tmp_path / "t.db"
    _seed_db(db, labels=LEXICAL_LABELS, vectors=EMBEDDING_VECTORS)

    with get_connection(db) as conn:
        _seed_topic_row(conn, "puf_physical_attack", EMBEDDING_TOPIC)
        derived = derive_threshold(conn, method="embedding")

    assert derived is not None
    assert derived == pytest.approx(0.81, abs=1e-6)


def test_eval_baseline_embedding_cli_derive_no_api(tmp_path, capsys):
    """`puf eval baseline --method embedding --derive-threshold` end-to-end:
    the derived threshold (from cached vectors) is used for both the derive
    and the export — no network anywhere."""
    db = tmp_path / "t.db"
    out = tmp_path / "embedding.jsonl"
    _seed_db(db, labels=LEXICAL_LABELS, vectors=EMBEDDING_VECTORS)

    with get_connection(db) as conn:
        _seed_topic_row(conn, "puf_physical_attack", EMBEDDING_TOPIC)
    rc = eval_main([
        "baseline", "--method", "embedding", "--out", str(out),
        "--derive-threshold", "--run", "3", "--db", str(db),
    ])

    assert rc == 0
    printed = capsys.readouterr().out
    assert "Derived threshold (recall_beta) from ground truth: 0.8100" in printed
    records = _read_jsonl(out)
    assert len(records) == 8
    assert all(r["method"] == "embedding" for r in records)
    assert all(r["run"] == 3 for r in records)
    assert all(r["eval_id"] == f"eval-3-{r['paper_id']}" for r in records)
    assert all("vs 0.81" in r["rationale"] for r in records)
    # The derived cut actually classifies: paper 1 (sim 0.9487) kept,
    # paper 4 (sim 0.3939) discarded.
    by_id = {r["paper_id"]: r for r in records}
    assert by_id[1]["decision"] == "in-scope"
    assert by_id[4]["decision"] == "out-of-scope"

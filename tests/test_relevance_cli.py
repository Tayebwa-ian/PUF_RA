"""Tests for the `puf relevance` CLI threshold-derivation wiring.

TASK-020: the CLI used to pin ``--criterion`` to ``f1``/``youden`` and default to
``f1``, so the threshold it printed DISAGREED with the recall_beta threshold that
``evaluate_corpus`` auto-derives at evaluation time. These tests pin the
subparser configuration (``_build_parser``) and prove the CLI actually forwards
the chosen criterion / beta / precision-floor to :func:`derive_threshold`.

No network, in-memory DBs only.
"""

from __future__ import annotations

from unittest import mock

import pytest

from cli.relevance import _build_parser, main
from src.db import get_connection
from src.db_schema import create_schema
from src.relevance import derive_threshold


# ---------------------------------------------------------------------------
# Subparser configuration (argparse-level)
# ---------------------------------------------------------------------------

def test_derive_threshold_cli_defaults_to_recall_beta():
    """The derive-threshold subcommand must default to the recall_beta criterion
    (F-beta, beta=2.0, no precision floor) to match evaluate_corpus."""
    parser = _build_parser()
    args = parser.parse_args(["derive-threshold"])
    assert args.criterion == "recall_beta"
    assert args.beta == 2.0
    assert args.precision_floor is None


def test_baseline_cli_defaults_to_recall_beta():
    """The baseline subcommand (which also auto-derives) shares the same default."""
    parser = _build_parser()
    args = parser.parse_args(["baseline"])
    assert args.criterion == "recall_beta"
    assert args.beta == 2.0
    assert args.precision_floor is None


def test_derive_threshold_cli_accepts_recall_beta_beta_and_floor():
    """--criterion recall_beta plus the full recall_beta configuration parses."""
    parser = _build_parser()
    args = parser.parse_args(
        ["derive-threshold", "--criterion", "recall_beta",
         "--beta", "3", "--precision-floor", "0.5"]
    )
    assert args.criterion == "recall_beta"
    assert args.beta == 3.0
    assert args.precision_floor == 0.5


def test_evaluate_cli_defaults_beta_and_precision_floor():
    """The evaluate subcommand (auto-derives when no --threshold) exposes the
    recall_beta configuration with the correct defaults."""
    parser = _build_parser()
    args = parser.parse_args(["evaluate"])
    assert args.beta == 2.0
    assert args.precision_floor is None


def test_derive_threshold_cli_invalid_criterion_exits():
    """An unknown criterion is rejected by argparse (SystemExit, code 2)."""
    parser = _build_parser()
    with pytest.raises(SystemExit) as exc:
        parser.parse_args(["derive-threshold", "--criterion", "bogus"])
    assert exc.value.code == 2


# ---------------------------------------------------------------------------
# End-to-end wiring: the criterion actually reaches derive_threshold
# ---------------------------------------------------------------------------

def _seed_cli_db(db_path) -> None:
    """Papers + a consensus where recall_beta and f1 disagree (same shape as
    tests/test_relevance.py::test_derive_threshold_default_is_recall_beta)."""
    with get_connection(db_path) as conn:
        create_schema(conn)
        for i in range(1, 9):
            conn.execute(
                """INSERT INTO papers
                   (id, title, authors, year, abstract, publication_title, doi)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (i, f"Paper {i}", "A", 2020, "placeholder", "V", f"10.1/cli{i}"),
            )
        labels = {
            1: "in-scope", 2: "in-scope", 3: "hybrid",
            4: "out-of-scope", 5: "out-of-scope",
            6: "out-of-scope", 7: "out-of-scope",
        }
        for pid, label in labels.items():
            conn.execute(
                "INSERT INTO ground_truth_consensus "
                "(paper_id, consensus_label, n_annotators, n_agree, method) "
                "VALUES (?, ?, 2, 2, 'unanimous')",
                (pid, label),
            )
        conn.commit()


def _printed_threshold(capsys, db_path, extra: list[str]) -> float:
    rc = main(["derive-threshold", "--method", "keyword", "--db", str(db_path), *extra])
    assert rc == 0
    out = capsys.readouterr().out
    line = next(ln for ln in out.splitlines() if ln.strip().startswith("keyword:"))
    return float(line.split(":", 1)[1].strip())


def test_cli_derive_threshold_forwards_criterion(tmp_path, capsys):
    """The CLI's printed threshold must equal derive_threshold run with the same
    criterion — proving the CLI no longer derives a different (F1) cutoff than
    evaluate_corpus' recall_beta auto-derivation. The existing mock-patched scores
    make the thresholds deterministic and the two criteria genuinely differ."""
    db = tmp_path / "t.db"
    _seed_cli_db(db)
    scores = [(1, 0.3), (2, 0.78), (3, 0.96), (4, 0.36),
              (5, 0.37), (6, 0.93), (7, 0.7), (8, 0.13)]

    with get_connection(db) as conn:
        with mock.patch("src.relevance._scores_for_corpus", return_value=scores):
            rb = derive_threshold(conn, method="keyword", criterion="recall_beta")
            f1 = derive_threshold(conn, method="keyword", criterion="f1")
    assert rb is not None and f1 is not None
    assert rb != f1  # the criteria genuinely disagree on this dataset

    with mock.patch("src.relevance._scores_for_corpus", return_value=scores):
        default_thr = _printed_threshold(capsys, db, [])
        f1_thr = _printed_threshold(capsys, db, ["--criterion", "f1"])

    # the default CLI run must match the recall_beta auto-derivation (not f1)
    assert abs(default_thr - rb) < 1e-6
    assert abs(f1_thr - f1) < 1e-6
    assert abs(default_thr - f1) > 1e-6  # proves the CLI switched from f1

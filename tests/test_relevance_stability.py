"""Tests for the `puf relevance stability` subcommand.

Wires the orphaned :func:`src.bootstrap_thresholds.bootstrap_threshold_stability`
into the CLI so the bootstrap threshold CIs documented in docs/relevance.md are
reproducible by command. All tests use a tiny synthetic on-disk DB (tmp_path,
create_schema) — no network, no real results.db.
"""

from __future__ import annotations

import json

import pytest

from cli.relevance import _build_parser, main
from src.db import get_connection
from src.db_schema import create_schema


def _seed_stability_db(db_path) -> None:
    """A few papers spanning in-scope / out-of-scope / hybrid with distinct
    abstracts so keyword scoring yields varied scores and all three criterion
    distributions are non-empty."""
    papers = [
        # in-scope: physical side-channel signals
        (1, "Side-Channel Power Analysis of PUFs",
         "We present a power analysis and side-channel attack on PUFs, "
         "exploiting electromagnetic leakage to clone challenge-response pairs."),
        # in-scope: invasive / fault injection
        (2, "Invasive Fault Injection on PUFs",
         "An invasive semi-invasive delayering and laser fault injection "
         "attack extracts the secret of the PUF under test."),
        # hybrid: physical + ML
        (3, "Hybrid ML and Side-Channel Attack",
         "A machine learning attack is combined with a power analysis "
         "side-channel to model and clone PUF responses."),
        # out-of-scope: ML only, no physical signal
        (4, "Modeling PUFs with Neural Networks",
         "We model PUF challenge-response behavior with a deep learning "
         "neural network to predict the responses without any hardware "
         "access."),
        # out-of-scope: ML only
        (5, "Machine Learning Model of PUFs",
         "A machine learning attack predicts PUF outputs from public "
         "challenge-response pairs; no side channel is required."),
    ]
    labels = {1: "in-scope", 2: "in-scope", 3: "hybrid",
              4: "out-of-scope", 5: "out-of-scope"}
    with get_connection(db_path) as conn:
        create_schema(conn)
        for pid, title, abstract in papers:
            conn.execute(
                """INSERT INTO papers
                   (id, title, authors, year, abstract, publication_title, doi)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (pid, title, "A", 2020, abstract, "V", f"10.1/stab{pid}"),
            )
        for pid, label in labels.items():
            conn.execute(
                "INSERT INTO ground_truth_consensus "
                "(paper_id, consensus_label, n_annotators, n_agree, method) "
                "VALUES (?, ?, 2, 2, 'unanimous')",
                (pid, label),
            )
        conn.commit()


def test_stability_cli_table_output(tmp_path, capsys):
    """`stability --method keyword --n 50` exits 0 and prints the method block
    with a CI95= line."""
    db = tmp_path / "stab.db"
    _seed_stability_db(db)
    rc = main(["stability", "--method", "keyword", "--n", "50", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    assert "keyword:" in out
    assert "CI95=" in out


def test_stability_cli_json_output(tmp_path, capsys):
    """--json emits a parseable object keyed by method, with each of the three
    CI fields either null or a 2-element list and all three distributions."""
    db = tmp_path / "stab.db"
    _seed_stability_db(db)
    rc = main(["stability", "--method", "keyword", "--n", "50", "--json", "--db", str(db)])
    assert rc == 0
    out = capsys.readouterr().out
    data = json.loads(out)
    assert "keyword" in data
    entry = data["keyword"]
    for ci in ("f1_threshold_ci_95", "youden_threshold_ci_95", "recall_beta_threshold_ci_95"):
        assert ci in entry
        assert entry[ci] is None or (isinstance(entry[ci], list) and len(entry[ci]) == 2)
    for dist in ("threshold_f1_distribution",
                 "threshold_youden_distribution",
                 "threshold_recall_beta_distribution"):
        assert isinstance(entry[dist], list)
        assert len(entry[dist]) > 0


def test_stability_cli_invalid_method_exits():
    """An unknown method is rejected by argparse (SystemExit, code 2)."""
    with pytest.raises(SystemExit) as exc:
        _build_parser().parse_args(["stability", "--method", "bogus"])
    assert exc.value.code == 2

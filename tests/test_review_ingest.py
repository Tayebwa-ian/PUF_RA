"""Tests for the RQ0 two-stage human-review ingest.

Covers the ``src.eval_store`` RQ0 functions (manifest loading, label
ingest, manifest-vs-DB validation, consensus resolution) and the
``puf eval review-ingest`` CLI subcommand. Hermetic: in-memory DBs built
via ``create_schema`` + ``apply_migrations`` (v10/v11 review_sample
tables) with known strata/k, and a synthetic manifest written to
``tmp_path``. No network, no real results.db.
"""

from __future__ import annotations

import json
import sqlite3

import pytest

from cli.eval import main as eval_main
from src.db import get_connection
from src.db_schema import apply_migrations, create_schema
from src import eval_store

IN = "in-scope"
HY = "hybrid"
OUT = "out-of-scope"


def _make_db(tmp_path, entries, filename="t.db") -> "Path[str]":
    """Fully-migrated temp DB; ``entries`` is a list of
    ``(paper_id, stratum, k)`` rows inserted into ``review_sample``."""
    from pathlib import Path

    db = tmp_path / filename
    with get_connection(db) as conn:
        create_schema(conn)
        apply_migrations(conn)
        for paper_id, stratum, k in entries:
            conn.execute(
                "INSERT INTO papers (id, title, authors, year, abstract, "
                "publication_title) VALUES (?, ?, ?, ?, ?, ?)",
                (paper_id, f"Paper {paper_id}", "Author", 2020,
                 f"Abstract {paper_id}", "Venue"),
            )
            conn.execute(
                "INSERT INTO review_sample (paper_id, stratum, k, prompt_id, "
                "draw_seed) VALUES (?, ?, ?, 'p1', 42)",
                (paper_id, stratum, k),
            )
        conn.commit()
    return db


def _write_manifest(tmp_path, entries, filename="manifest.json"):
    """Write a synthetic manifest; ``entries`` is a list of
    ``(index, paper_id, stratum, k)``. Returns the path."""
    from pathlib import Path

    path = tmp_path / filename
    payload = {
        "generated_by": "test",
        "prompt_id": "p1",
        "sample_size": len(entries),
        "entries": [
            {"index": idx, "paper_id": pid, "stratum": stratum, "k": k}
            for idx, pid, stratum, k in entries
        ],
    }
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


SAMPLE = [("S001", 1, "kept", 3),
          ("S002", 2, "boundary_k1", 1),
          ("S003", 3, "out_of_scope", 0),
          ("S004", 4, "kept", 5)]


def _ingest_rater(conn, annotator, labels_by_index, manifest):
    rows = [
        (idx, labels_by_index[idx], f"rationale {idx}")
        for idx in sorted(labels_by_index)
    ]
    return eval_store.ingest_review_labels(conn, rows, annotator, manifest)


# ---------------------------------------------------------------------------
# Manifest loading
# ---------------------------------------------------------------------------

def test_manifest_load_returns_mapping(tmp_path):
    path = _write_manifest(tmp_path, SAMPLE)
    mapping = eval_store.load_review_sample_manifest(path)
    assert mapping == {"S001": 1, "S002": 2, "S003": 3, "S004": 4}


def test_manifest_duplicate_index_raises(tmp_path):
    path = _write_manifest(
        tmp_path, [("S001", 1, "kept", 3), ("S001", 2, "kept", 4)]
    )
    with pytest.raises(ValueError, match="duplicate index 'S001'"):
        eval_store.load_review_sample_manifest(path)


@pytest.mark.parametrize("bad_index", ["S12", "X001", "S001A", "s001", "001", ""])
def test_manifest_bad_index_format_raises(tmp_path, bad_index):
    path = _write_manifest(tmp_path, [(bad_index, 1, "kept", 3)])
    with pytest.raises(ValueError, match="index"):
        eval_store.load_review_sample_manifest(path)


def test_manifest_missing_entries_raises(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(json.dumps({"entries": {}}), encoding="utf-8")
    with pytest.raises(ValueError, match="'entries'"):
        eval_store.load_review_sample_manifest(path)


def test_manifest_non_int_paper_id_raises(tmp_path):
    path = tmp_path / "m.json"
    path.write_text(
        json.dumps({"entries": [{"index": "S001", "paper_id": "1"}]}),
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="paper_id"):
        eval_store.load_review_sample_manifest(path)


# ---------------------------------------------------------------------------
# Ingest validation
# ---------------------------------------------------------------------------

def _db_and_manifest(tmp_path):
    db = _make_db(tmp_path, [(pid, s, k) for _, pid, s, k in SAMPLE])
    manifest = eval_store.load_review_sample_manifest(
        _write_manifest(tmp_path, SAMPLE)
    )
    return db, manifest


def test_ingest_unknown_row_index_raises(tmp_path):
    db, manifest = _db_and_manifest(tmp_path)
    with get_connection(db) as conn:
        with pytest.raises(ValueError, match="S999"):
            eval_store.ingest_review_labels(
                conn, [("S999", IN, None)], "rater-a", manifest
            )
    with get_connection(db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM review_sample_labels"
        ).fetchone()[0] == 0


def test_ingest_bad_label_raises(tmp_path):
    db, manifest = _db_and_manifest(tmp_path)
    with get_connection(db) as conn:
        with pytest.raises(ValueError, match="'bogus'"):
            eval_store.ingest_review_labels(
                conn, [("S001", "bogus", None)], "rater-a", manifest
            )


def test_ingest_duplicate_row_index_in_one_call_raises(tmp_path):
    db, manifest = _db_and_manifest(tmp_path)
    with get_connection(db) as conn:
        with pytest.raises(ValueError, match="duplicate row_index"):
            eval_store.ingest_review_labels(
                conn,
                [("S001", IN, None), ("S001", OUT, None)],
                "rater-a",
                manifest,
            )


def test_ingest_collects_multiple_errors_in_one_message(tmp_path):
    db, manifest = _db_and_manifest(tmp_path)
    with get_connection(db) as conn:
        with pytest.raises(ValueError) as exc_info:
            eval_store.ingest_review_labels(
                conn,
                [("S001", "bogus", None),      # bad label
                 ("S999", IN, None),           # unknown row_index
                 ("S002", IN, None),
                 ("S002", OUT, None)],         # duplicate row_index
                "rater-a",
                manifest,
            )
    message = str(exc_info.value)
    assert "row 1" in message and "'bogus'" in message
    assert "row 2" in message and "S999" in message
    assert "duplicate row_index 'S002'" in message


def test_ingest_empty_annotator_id_raises(tmp_path):
    db, manifest = _db_and_manifest(tmp_path)
    with get_connection(db) as conn:
        with pytest.raises(ValueError, match="annotator_id"):
            eval_store.ingest_review_labels(
                conn, [("S001", IN, None)], "  ", manifest
            )


# ---------------------------------------------------------------------------
# Ingest upsert
# ---------------------------------------------------------------------------

def test_ingest_upsert_second_call_wins(tmp_path):
    db, manifest = _db_and_manifest(tmp_path)
    with get_connection(db) as conn:
        first = _ingest_rater(conn, "rater-a",
                              {"S001": IN, "S002": OUT}, manifest)
        second = _ingest_rater(conn, "rater-a",
                               {"S001": HY, "S002": OUT, "S003": IN}, manifest)
    assert (first, second) == (2, 3)
    with get_connection(db) as conn:
        rows = {
            row[0]: (row[1], row[2])
            for row in conn.execute(
                "SELECT paper_id, label, rationale FROM review_sample_labels"
            )
        }
        n = conn.execute("SELECT COUNT(*) FROM review_sample_labels").fetchone()[0]
    assert n == 3  # S001 + S002 upserted in place, S003 new
    assert rows[1] == (HY, "rationale S001")  # second call wins
    assert rows[2] == (OUT, "rationale S002")
    assert rows[3] == (IN, "rationale S003")


# ---------------------------------------------------------------------------
# Manifest-vs-DB validation
# ---------------------------------------------------------------------------

def _entries_list(tmp_path):
    return eval_store.load_manifest_entries(
        _write_manifest(tmp_path, SAMPLE)
    )


def test_validate_manifest_matches_db(tmp_path):
    db = _make_db(tmp_path, [(pid, s, k) for _, pid, s, k in SAMPLE])
    with get_connection(db) as conn:
        eval_store.validate_manifest_against_db(conn, _entries_list(tmp_path))


def test_validate_manifest_wrong_k_raises(tmp_path):
    db = _make_db(tmp_path, [(1, "kept", 3), (2, "boundary_k1", 1),
                             (3, "out_of_scope", 0), (4, "kept", 5)])
    entries = _entries_list(tmp_path)
    for entry in entries:
        if entry["paper_id"] == 2:
            entry["k"] = 3  # DB says k=1
    with get_connection(db) as conn:
        with pytest.raises(ValueError, match="paper 2"):
            eval_store.validate_manifest_against_db(conn, entries)


def test_validate_manifest_wrong_stratum_raises(tmp_path):
    db = _make_db(tmp_path, [(1, "kept", 3), (2, "boundary_k1", 1),
                             (3, "out_of_scope", 0), (4, "kept", 5)])
    entries = _entries_list(tmp_path)
    for entry in entries:
        if entry["paper_id"] == 3:
            entry["stratum"] = "kept"  # DB says out_of_scope
    with get_connection(db) as conn:
        with pytest.raises(ValueError, match="paper 3"):
            eval_store.validate_manifest_against_db(conn, entries)


def test_validate_manifest_missing_paper_raises(tmp_path):
    db = _make_db(
        tmp_path, [(1, "kept", 3), (3, "out_of_scope", 0), (4, "kept", 5)],
        filename="missing.db",
    )  # paper 2 absent from review_sample
    with get_connection(db) as conn:
        with pytest.raises(ValueError, match="paper 2"):
            eval_store.validate_manifest_against_db(conn, _entries_list(tmp_path))


# ---------------------------------------------------------------------------
# Consensus resolution
# ---------------------------------------------------------------------------

def test_resolve_all_agreed(tmp_path):
    db = _make_db(tmp_path, [(1, "kept", 3), (2, "kept", 4)],
                  filename="agreed.db")
    with get_connection(db) as conn:
        manifest = {"S001": 1, "S002": 2}
        _ingest_rater(conn, "rater-a", {"S001": IN, "S002": OUT}, manifest)
        _ingest_rater(conn, "rater-b", {"S001": IN, "S002": OUT}, manifest)
        status = eval_store.resolve_review_sample(conn)
    assert status == {
        "n_agreed": 2, "n_resolved": 0, "n_disagree": 0, "n_pending_labels": []
    }
    with get_connection(db) as conn:
        rows = {
            row[0]: (row[1], row[2], row[3], row[4], row[5])
            for row in conn.execute(
                "SELECT paper_id, consensus_label, n_annotators, n_agree, "
                "method, notes FROM review_sample_consensus ORDER BY paper_id"
            )
        }
    assert rows[1] == (IN, 2, 2, "agreed", None)
    assert rows[2] == (OUT, 2, 2, "agreed", None)


def test_resolve_mixed(tmp_path):
    db = _make_db(
        tmp_path, [(pid, s, k) for _, pid, s, k in SAMPLE], filename="mixed.db"
    )
    with get_connection(db) as conn:
        manifest = {"S001": 1, "S002": 2, "S003": 3, "S004": 4}
        _ingest_rater(conn, "rater-a",
                      {"S001": IN, "S002": IN, "S003": HY, "S004": OUT}, manifest)
        _ingest_rater(conn, "rater-b",
                      {"S001": IN, "S002": HY, "S003": IN}, manifest)  # S004 missing
        status = eval_store.resolve_review_sample(
            conn, {2: (HY, "side-channel + ML, agreed after discussion")}
        )
    assert status == {
        "n_agreed": 1, "n_resolved": 1, "n_disagree": 1,
        "n_pending_labels": [4],
    }
    with get_connection(db) as conn:
        rows = {
            row[0]: (row[1], row[2], row[3], row[4], row[5])
            for row in conn.execute(
                "SELECT paper_id, consensus_label, n_annotators, n_agree, "
                "method, notes FROM review_sample_consensus ORDER BY paper_id"
            )
        }
        n_labels = conn.execute(
            "SELECT COUNT(*) FROM review_sample_labels"
        ).fetchone()[0]
    assert rows[1] == (IN, 2, 2, "agreed", None)
    assert rows[2] == (HY, 2, 1, "consensus-resolved",
                       "side-channel + ML, agreed after discussion")
    assert rows[3] == ("disagree", 2, 1, "disagree", None)
    assert 4 not in rows  # pending: not written
    assert n_labels == 7  # 4 + 3 independent labels, untouched


def test_resolve_idempotent(tmp_path):
    db = _make_db(
        tmp_path, [(pid, s, k) for _, pid, s, k in SAMPLE], filename="idem.db"
    )
    with get_connection(db) as conn:
        manifest = {"S001": 1, "S002": 2, "S003": 3, "S004": 4}
        _ingest_rater(conn, "rater-a",
                      {"S001": IN, "S002": OUT, "S003": IN, "S004": HY}, manifest)
        _ingest_rater(conn, "rater-b",
                      {"S001": IN, "S002": HY, "S003": IN, "S004": HY}, manifest)
        first = eval_store.resolve_review_sample(conn, {2: (OUT, "note")})
        second = eval_store.resolve_review_sample(conn, {2: (OUT, "note")})
    assert first == second
    with get_connection(db) as conn:
        n = conn.execute(
            "SELECT COUNT(*) FROM review_sample_consensus"
        ).fetchone()[0]
    assert n == 4  # one row per sample paper, no duplicates


def test_resolve_resolution_on_agreed_paper_raises(tmp_path):
    db = _make_db(tmp_path, [(1, "kept", 3), (2, "kept", 4)],
                  filename="res_agreed.db")
    with get_connection(db) as conn:
        manifest = {"S001": 1, "S002": 2}
        _ingest_rater(conn, "rater-a", {"S001": IN, "S002": OUT}, manifest)
        _ingest_rater(conn, "rater-b", {"S001": IN, "S002": OUT}, manifest)
        with pytest.raises(ValueError, match="paper 1"):
            eval_store.resolve_review_sample(conn, {1: (HY, "note")})
        assert conn.execute(
            "SELECT COUNT(*) FROM review_sample_consensus"
        ).fetchone()[0] == 0  # validation runs before any write


def test_resolve_resolution_label_disagree_raises(tmp_path):
    db = _make_db(tmp_path, [(1, "kept", 3), (2, "kept", 4)],
                  filename="res_disagree.db")
    with get_connection(db) as conn:
        manifest = {"S001": 1, "S002": 2}
        _ingest_rater(conn, "rater-a", {"S001": IN, "S002": IN}, manifest)
        _ingest_rater(conn, "rater-b", {"S001": HY, "S002": OUT}, manifest)
        with pytest.raises(ValueError, match="'disagree'"):
            eval_store.resolve_review_sample(conn, {1: ("disagree", "note")})
        with pytest.raises(ValueError, match="paper 2"):
            eval_store.resolve_review_sample(conn, {2: ("bogus", "note")})


# ---------------------------------------------------------------------------
# CLI: puf eval review-ingest
# ---------------------------------------------------------------------------

def _seed_cli_db(tmp_path, filename="cli.db"):
    db = _make_db(tmp_path, [(pid, s, k) for _, pid, s, k in SAMPLE],
                  filename=filename)
    manifest_path = _write_manifest(tmp_path, SAMPLE, filename="cli_manifest.json")
    return db, manifest_path


def _label_csv(tmp_path, rows, filename="labels.csv"):
    from pathlib import Path

    path = tmp_path / filename
    lines = ["row_index,label,rationale"]
    for row_index, label, rationale in rows:
        lines.append(f"{row_index},{label},{rationale}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def test_cli_labels_end_to_end(tmp_path, capsys):
    db, manifest_path = _seed_cli_db(tmp_path)
    labels = _label_csv(
        tmp_path,
        [("S001", IN, "FIB depackaging"),
         ("S002", OUT, "pure ML modeling"),
         ("S003", HY, "power trace + ML")],
    )
    rc = eval_main([
        "review-ingest", "labels", str(labels),
        "--annotator-id", "rater-a", "--manifest", str(manifest_path),
        "--db", str(db),
    ])
    assert rc == 0
    printed = capsys.readouterr().out
    assert "rater-a" in printed
    assert "3 row(s) ingested" in printed
    assert "sample size 4" in printed
    assert "  in-scope: 1" in printed
    assert "  out-of-scope: 1" in printed
    assert "  hybrid: 1" in printed
    with get_connection(db) as conn:
        rows = {
            row[0]: (row[1], row[2])
            for row in conn.execute(
                "SELECT paper_id, label, rationale FROM review_sample_labels"
            )
        }
    assert rows == {
        1: (IN, "FIB depackaging"),
        2: (OUT, "pure ML modeling"),
        3: (HY, "power trace + ML"),
    }


def test_cli_labels_without_rationale_column(tmp_path, capsys):
    db, manifest_path = _seed_cli_db(tmp_path, filename="cli2.db")
    labels = tmp_path / "labels_noreas.csv"
    labels.write_text("row_index,label\nS001,in-scope\nS002,out-of-scope\n",
                      encoding="utf-8")
    rc = eval_main([
        "review-ingest", "labels", str(labels),
        "--annotator-id", "rater-b", "--manifest", str(manifest_path),
        "--db", str(db),
    ])
    assert rc == 0
    printed = capsys.readouterr().out
    assert "2 row(s) ingested" in printed
    with get_connection(db) as conn:
        rationales = [
            row[0]
            for row in conn.execute(
                "SELECT rationale FROM review_sample_labels ORDER BY paper_id"
            )
        ]
    assert rationales == [None, None]


def test_cli_labels_bad_label_csv_errors(tmp_path, capsys):
    db, manifest_path = _seed_cli_db(tmp_path, filename="cli3.db")
    labels = _label_csv(tmp_path, [("S001", "bogus", "")],
                        filename="bad.csv")
    rc = eval_main([
        "review-ingest", "labels", str(labels),
        "--annotator-id", "rater-a", "--manifest", str(manifest_path),
        "--db", str(db),
    ])
    assert rc == 2
    out, err = capsys.readouterr()
    assert "review-ingest:" in err
    assert "'bogus'" in err
    assert "Traceback" not in err
    assert "Traceback" not in out
    with get_connection(db) as conn:
        assert conn.execute(
            "SELECT COUNT(*) FROM review_sample_labels"
        ).fetchone()[0] == 0


def test_cli_labels_header_only_csv_errors(tmp_path, capsys):
    db, manifest_path = _seed_cli_db(tmp_path, filename="cli4.db")
    labels = tmp_path / "empty.csv"
    labels.write_text("row_index,label,rationale\n", encoding="utf-8")
    rc = eval_main([
        "review-ingest", "labels", str(labels),
        "--annotator-id", "rater-a", "--manifest", str(manifest_path),
        "--db", str(db),
    ])
    assert rc == 2
    out, err = capsys.readouterr()
    assert "empty (header only)" in err
    assert "Traceback" not in err


def _ingest_both_raters(tmp_path, db):
    manifest = eval_store.load_review_sample_manifest(
        _write_manifest(tmp_path, SAMPLE, filename="cli_manifest2.json")
    )
    with get_connection(db) as conn:
        _ingest_rater(conn, "rater-a",
                      {"S001": IN, "S002": IN, "S003": HY, "S004": OUT}, manifest)
        _ingest_rater(conn, "rater-b",
                      {"S001": IN, "S002": HY, "S003": IN}, manifest)


def test_cli_resolve_with_resolution_file(tmp_path, capsys):
    db, manifest_path = _seed_cli_db(tmp_path, filename="res1.db")
    _ingest_both_raters(tmp_path, db)
    resolution = tmp_path / "resolution.csv"
    resolution.write_text(
        "row_index,resolved_label,resolution_note\n"
        'S002,hybrid,"single power-trace feature, so hybrid after discussion"\n',
        encoding="utf-8",
    )
    rc = eval_main([
        "review-ingest", "resolve",
        "--file", str(resolution), "--manifest", str(manifest_path),
        "--db", str(db),
    ])
    assert rc == 0
    printed = capsys.readouterr().out
    assert (
        "review-ingest: resolved 4 sample row(s): agreed 1, "
        "consensus-resolved 1, disagree 1, pending (0-1 labels) 1"
    ) in printed
    assert "  disagree paper ids: 3" in printed
    with get_connection(db) as conn:
        rows = {
            row[0]: (row[1], row[2], row[3], row[4])
            for row in conn.execute(
                "SELECT paper_id, consensus_label, n_agree, method, notes "
                "FROM review_sample_consensus ORDER BY paper_id"
            )
        }
    assert rows == {
        1: (IN, 2, "agreed", None),
        2: (HY, 1, "consensus-resolved",
            "single power-trace feature, so hybrid after discussion"),
        3: ("disagree", 1, "disagree", None),
    }


def test_cli_resolve_without_resolution_file(tmp_path, capsys):
    db, manifest_path = _seed_cli_db(tmp_path, filename="res2.db")
    _ingest_both_raters(tmp_path, db)
    rc = eval_main([
        "review-ingest", "resolve",
        "--manifest", str(manifest_path), "--db", str(db),
    ])
    assert rc == 0
    printed = capsys.readouterr().out
    assert (
        "review-ingest: resolved 4 sample row(s): agreed 1, "
        "consensus-resolved 0, disagree 2, pending (0-1 labels) 1"
    ) in printed
    assert "  disagree paper ids: 2, 3" in printed


def test_cli_resolve_resolution_on_agreed_paper_errors(tmp_path, capsys):
    db, manifest_path = _seed_cli_db(tmp_path, filename="res3.db")
    with get_connection(db) as conn:
        manifest = eval_store.load_review_sample_manifest(
            _write_manifest(tmp_path, SAMPLE, filename="cli_manifest3.json")
        )
        _ingest_rater(conn, "rater-a",
                      {"S001": IN, "S002": IN, "S003": IN, "S004": IN}, manifest)
        _ingest_rater(conn, "rater-b",
                      {"S001": IN, "S002": IN, "S003": IN, "S004": IN}, manifest)
    resolution = tmp_path / "resolution.csv"
    resolution.write_text(
        "row_index,resolved_label,resolution_note\nS001,hybrid,note\n",
        encoding="utf-8",
    )
    rc = eval_main([
        "review-ingest", "resolve",
        "--file", str(resolution), "--manifest", str(manifest_path),
        "--db", str(db),
    ])
    assert rc == 2
    out, err = capsys.readouterr()
    assert "paper 1" in err
    assert "Traceback" not in err

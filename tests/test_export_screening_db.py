"""Tests for scripts/export_screening_db (slim screening DB export)."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from scripts.export_screening_db import _build_parser, export_screening_db, main
from src.db import get_connection
from src.db_schema import create_schema


def make_source_db(path: Path) -> None:
    """Build a small synthetic full-schema database at ``path``."""
    with get_connection(path) as conn:
        create_schema(conn)
        for i in range(1, 4):
            conn.execute(
                "INSERT INTO papers (id, title, authors, year, abstract, "
                "publication_title, doi) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (i, f"Paper {i}", "A. Author", 2020 + i, f"Abstract {i}", "J. PUF", f"10.1000/p{i}"),
            )
        for i in (1, 2):
            conn.execute(
                "INSERT INTO queries (id, platform, query_text) VALUES (?, ?, ?)",
                (i, "IEEE", f"PUF attack query {i}"),
            )
        for paper_id, query_id in ((1, 1), (2, 1), (2, 2)):
            conn.execute(
                "INSERT INTO paper_queries (paper_id, query_id) VALUES (?, ?)",
                (paper_id, query_id),
            )
        conn.execute(
            "INSERT INTO eval_runs (id, method, model) VALUES (1, 'baseline', 'kw-bm25')"
        )
        conn.execute(
            "INSERT INTO evals (id, run_id, paper_id, decision, score) "
            "VALUES (1, 1, 1, 'in-scope', 0.9)"
        )
        conn.execute(
            "INSERT INTO ground_truth (id, paper_id, annotator_id, label) "
            "VALUES (1, 1, 'a1', 'in-scope')"
        )
        conn.execute(
            "INSERT INTO ground_truth_consensus (paper_id, consensus_label, "
            "n_annotators, n_agree) VALUES (1, 'in-scope', 2, 2)"
        )


@pytest.fixture
def source_db(tmp_path: Path) -> Path:
    path = tmp_path / "source.db"
    make_source_db(path)
    return path


@pytest.fixture
def target_db(tmp_path: Path) -> Path:
    return tmp_path / "screening.db"


def test_export_copies_corpus_tables(source_db: Path, target_db: Path) -> None:
    export_screening_db(source_db, target_db)
    with sqlite3.connect(str(target_db)) as conn:
        assert conn.execute("SELECT count(*) FROM papers").fetchone()[0] == 3
        assert conn.execute("SELECT count(*) FROM queries").fetchone()[0] == 2
        assert conn.execute("SELECT count(*) FROM paper_queries").fetchone()[0] == 3
        paper_ids = {row[0] for row in conn.execute("SELECT id FROM papers")}
        assert paper_ids == {1, 2, 3}
        links = {
            (row[0], row[1]) for row in conn.execute("SELECT paper_id, query_id FROM paper_queries")
        }
        assert links == {(1, 1), (2, 1), (2, 2)}
        assert conn.execute(
            "SELECT title, doi FROM papers WHERE id = 2"
        ).fetchone() == ("Paper 2", "10.1000/p2")


def test_export_excludes_eval_and_ground_truth(source_db: Path, target_db: Path) -> None:
    export_screening_db(source_db, target_db)
    with sqlite3.connect(str(target_db)) as conn:
        for table in ("evals", "eval_runs", "ground_truth", "ground_truth_consensus"):
            assert conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0] == 0, table


def test_export_returns_counts(source_db: Path, target_db: Path) -> None:
    counts = export_screening_db(source_db, target_db)
    assert counts == {"papers": 3, "queries": 2, "paper_queries": 3}


def test_export_target_recreated(source_db: Path, target_db: Path) -> None:
    target_db.write_bytes(b"GARBAGE-NOT-SQLITE" * 16)
    export_screening_db(source_db, target_db)
    with sqlite3.connect(str(target_db)) as conn:
        assert conn.execute("SELECT count(*) FROM papers").fetchone()[0] == 3
    header = target_db.read_bytes()[:16]
    assert header == b"SQLite format 3\x00"


def test_export_source_unmodified(source_db: Path, target_db: Path) -> None:
    with sqlite3.connect(f"file:{source_db}?mode=ro", uri=True) as conn:
        before = {
            table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("papers", "evals")
        }
    export_screening_db(source_db, target_db)
    with sqlite3.connect(f"file:{source_db}?mode=ro", uri=True) as conn:
        after = {
            table: conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            for table in ("papers", "evals")
        }
    assert after == before == {"papers": 3, "evals": 1}


def test_export_cli_main(source_db: Path, target_db: Path, capsys: pytest.CaptureFixture) -> None:
    assert main(["--source", str(source_db), "--target", str(target_db)]) == 0
    assert target_db.is_file()
    out = capsys.readouterr().out
    assert "papers=3" in out
    assert "queries=2" in out
    assert "paper_queries=3" in out
    assert str(target_db) in out


def test_export_creates_missing_target_parent(source_db: Path, tmp_path: Path) -> None:
    nested = tmp_path / "a" / "b" / "screening.db"
    assert not nested.parent.exists()
    export_screening_db(source_db, nested)
    assert nested.is_file()


def test_export_missing_source(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        export_screening_db(tmp_path / "nope.db", tmp_path / "out.db")
    assert not (tmp_path / "out.db").exists()


def test_argparse_default_target_is_committed_corpus_db() -> None:
    args = _build_parser().parse_args([])
    assert args.source == "results.db"
    assert args.target == "data/corpus/screening.db"

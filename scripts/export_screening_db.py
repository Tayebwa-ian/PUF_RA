"""Export a slim screening-only SQLite DB from the full results database.

The cluster screening job (TASK-018) only needs the corpus plus empty
checkpoint tables, so this copies ``papers``, ``queries`` and
``paper_queries`` into a fresh database that carries the full schema while
leaving all data tables (evals, ground truth, embeddings, ...) empty.

Usage:
    python scripts/export_screening_db.py --source results.db --target data/corpus/screening.db
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.db_schema import create_schema


SCREENING_TABLES = ("papers", "queries", "paper_queries")


def _remove_database(path: Path) -> None:
    for suffix in ("", "-wal", "-shm", "-journal"):
        candidate = Path(str(path) + suffix)
        if candidate.exists():
            candidate.unlink()


def _copy_corpus_tables(conn: sqlite3.Connection) -> dict[str, int]:
    """Copy the corpus tables from the attached ``src`` into the main DB."""
    counts: dict[str, int] = {}
    for table in SCREENING_TABLES:
        source_cols = [
            row[1] for row in conn.execute(f'PRAGMA src.table_info("{table}")')
        ]
        target_cols = {
            row[1] for row in conn.execute(f'PRAGMA main.table_info("{table}")')
        }
        cols = [col for col in source_cols if col in target_cols]
        if not cols:
            raise RuntimeError(f"no shared columns between src and main for table {table}")
        col_list = ", ".join(f'"{col}"' for col in cols)
        cursor = conn.execute(
            f'INSERT INTO main."{table}" ({col_list}) SELECT {col_list} FROM src."{table}"'
        )
        counts[table] = cursor.rowcount
    return counts


def export_screening_db(source: str | Path, target: str | Path) -> dict[str, int]:
    """Build a slim screening-only database at ``target`` from ``source``.

    The target is rebuilt from scratch on every run and its parent
    directories are created if missing. The source is opened
    read-only via ``ATTACH DATABASE`` and the corpus tables are copied with
    server-side ``INSERT ... SELECT`` statements (no row streaming through
    Python). Returns the number of rows copied per corpus table.

    On any failure the partially built target is removed and the exception
    is re-raised.
    """
    source = Path(source).resolve()
    target = Path(target)
    if not source.is_file():
        raise FileNotFoundError(f"source database not found: {source}")

    target.parent.mkdir(parents=True, exist_ok=True)
    _remove_database(target)
    conn = sqlite3.connect(str(target))
    try:
        create_schema(conn)
        conn.execute("ATTACH DATABASE ? AS src", (f"file:{source}?mode=ro",))
        counts = _copy_corpus_tables(conn)
        conn.commit()
        conn.execute("DETACH DATABASE src")
        conn.execute("VACUUM")
        conn.close()
    except Exception:
        conn.close()
        _remove_database(target)
        raise
    return counts


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Export a slim screening-only SQLite DB (papers, queries, paper_queries)."
    )
    parser.add_argument(
        "--source", default="results.db", help="full source database (default: results.db)"
    )
    parser.add_argument(
        "--target",
        default="data/corpus/screening.db",
        help="slim screening database to write (default: data/corpus/screening.db)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        counts = export_screening_db(args.source, args.target)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    size_mb = Path(args.target).stat().st_size / (1024 * 1024)
    print(
        f"Exported screening DB: papers={counts['papers']} "
        f"queries={counts['queries']} paper_queries={counts['paper_queries']} "
        f"-> {args.target} ({size_mb:.1f} MB)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())

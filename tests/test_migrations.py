"""Tests for the forward, data-preserving migration framework."""

import sqlite3

import pytest

from src.db_schema import (
    MIGRATIONS,
    apply_migrations,
    create_schema,
    ensure_schema,
    get_applied_versions,
    get_schema_version,
    table_exists,
)


def test_schema_migrations_table_exists():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    assert table_exists(conn, "schema_migrations")
    conn.close()


def test_apply_migrations_records_versions():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    applied = apply_migrations(conn)
    assert applied, "at least one migration should be applied"
    assert get_schema_version(conn) > 0
    rows = conn.execute(
        "SELECT version, name FROM schema_migrations ORDER BY version"
    ).fetchall()
    assert rows, "schema_migrations should have rows"
    versions = {r[0] for r in rows}
    assert 1 in versions
    # The example migration actually added the column.
    cols = {r[1] for r in conn.execute("PRAGMA table_info(papers)")}
    assert "notes" in cols
    conn.close()


def test_apply_migrations_idempotent():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    first = apply_migrations(conn)
    version_after_first = get_schema_version(conn)
    # Second call should apply nothing new and not error.
    second = apply_migrations(conn)
    assert second == []
    assert get_schema_version(conn) == version_after_first
    # Column exists exactly once (membership check).
    cols = {r[1] for r in conn.execute("PRAGMA table_info(papers)")}
    assert "notes" in cols
    conn.close()


def test_migration_preserves_data():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    conn.execute(
        "INSERT INTO papers (title, authors, year, abstract, publication_title) "
        "VALUES (?, ?, ?, ?, ?)",
        ("Paper A", "Smith", 2023, "Abstract A", "Journal A"),
    )
    paper_id = conn.execute("SELECT id FROM papers").fetchone()[0]

    # Run migrations (adds a column) -- must not touch existing data.
    apply_migrations(conn)

    row = conn.execute(
        "SELECT id, title, authors, year, abstract, publication_title, notes "
        "FROM papers WHERE id = ?",
        (paper_id,),
    ).fetchone()
    assert row is not None
    assert row[0] == paper_id
    assert row[1] == "Paper A"
    assert row[2] == "Smith"
    assert row[3] == 2023
    assert row[4] == "Abstract A"
    assert row[5] == "Journal A"
    assert row[6] is None  # newly added column, NULL for existing rows
    assert conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0] == 1
    conn.close()


def test_ensure_schema_applies_migrations():
    conn = sqlite3.connect(":memory:")
    ensure_schema(conn)
    assert table_exists(conn, "schema_migrations")
    assert get_schema_version(conn) > 0
    conn.close()


def test_get_applied_versions_empty():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    assert get_applied_versions(conn) == set()
    conn.close()


# ---------------------------------------------------------------------------
# v7: add_evals_call_provenance
# ---------------------------------------------------------------------------

EVALS_V7_COLUMNS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "reasoning_tokens",
    "cached_prompt_tokens",
    "system_fingerprint",
)

EVAL_RUNS_V7_COLUMNS = (
    "base_url",
    "models_snapshot",
)


def _make_legacy_evals_db() -> sqlite3.Connection:
    """Create a pre-v7 database with the old evals/eval_runs definitions.

    The legacy tables carry the old column sets only (no v7 provenance
    columns), with sample rows so the migration's data-preservation can be
    verified.
    """
    conn = sqlite3.connect(":memory:")
    conn.executescript("""
        CREATE TABLE papers (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            authors TEXT NOT NULL,
            year INTEGER NOT NULL,
            abstract TEXT NOT NULL,
            publication_title TEXT NOT NULL,
            doi TEXT UNIQUE,
            keywords TEXT,
            created_at TEXT NOT NULL DEFAULT current_timestamp,
            updated_at TEXT NOT NULL DEFAULT current_timestamp
        );
        CREATE TABLE relevance_evals (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL,
            method TEXT NOT NULL,
            score REAL NOT NULL,
            is_relevant BOOLEAN NOT NULL,
            threshold REAL NOT NULL,
            details TEXT,
            evaluated_at TEXT NOT NULL DEFAULT current_timestamp
        );
        CREATE TABLE eval_runs (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            method TEXT NOT NULL,
            model TEXT NOT NULL,
            model_version TEXT NOT NULL DEFAULT '',
            prompt_id TEXT NOT NULL DEFAULT '',
            temperature REAL NOT NULL DEFAULT 0.0,
            run_index INTEGER NOT NULL DEFAULT 1,
            config_hash TEXT,
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT current_timestamp,
            UNIQUE (method, model, model_version, prompt_id, temperature, run_index)
        );
        CREATE TABLE evals (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            run_id INTEGER NOT NULL,
            paper_id INTEGER NOT NULL,
            decision TEXT NOT NULL
                CHECK (decision IN ('in-scope', 'out-of-scope', 'hybrid')),
            score REAL,
            confidence REAL,
            rationale TEXT,
            matched_keywords TEXT,
            latency_ms INTEGER,
            created_at TEXT NOT NULL DEFAULT current_timestamp,
            UNIQUE (run_id, paper_id)
        );
    """)
    conn.execute(
        "INSERT INTO papers (title, authors, year, abstract, publication_title) "
        "VALUES (?, ?, ?, ?, ?)",
        ("Paper A", "Smith", 2023, "Abstract A", "Journal A"),
    )
    conn.execute(
        "INSERT INTO eval_runs (method, model, notes) VALUES (?, ?, ?)",
        ("llm", "test-model", "legacy note"),
    )
    run_id = conn.execute("SELECT id FROM eval_runs").fetchone()[0]
    conn.execute(
        "INSERT INTO evals (run_id, paper_id, decision, score, latency_ms) "
        "VALUES (?, ?, ?, ?, ?)",
        (run_id, 1, "in-scope", 0.9, 42),
    )
    conn.commit()
    return conn


def test_fresh_db_has_v7_columns():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    ensure_schema(conn)
    eval_cols = {r[1] for r in conn.execute("PRAGMA table_info(evals)")}
    assert set(EVALS_V7_COLUMNS) <= eval_cols
    run_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_runs)")}
    assert set(EVAL_RUNS_V7_COLUMNS) <= run_cols
    assert 7 in get_applied_versions(conn)
    conn.close()


def test_legacy_db_migration_adds_v7_columns_and_preserves_data():
    conn = _make_legacy_evals_db()
    applied = apply_migrations(conn)
    assert 7 in applied

    eval_cols = {r[1] for r in conn.execute("PRAGMA table_info(evals)")}
    assert set(EVALS_V7_COLUMNS) <= eval_cols
    run_cols = {r[1] for r in conn.execute("PRAGMA table_info(eval_runs)")}
    assert set(EVAL_RUNS_V7_COLUMNS) <= run_cols

    run = conn.execute(
        "SELECT method, model, notes, base_url, models_snapshot FROM eval_runs"
    ).fetchone()
    assert (run[0], run[1], run[2]) == ("llm", "test-model", "legacy note")
    assert (run[3], run[4]) == (None, None)

    ev = conn.execute(
        "SELECT decision, score, latency_ms, prompt_tokens, completion_tokens, "
        "total_tokens, reasoning_tokens, cached_prompt_tokens, system_fingerprint "
        "FROM evals"
    ).fetchone()
    assert (ev[0], ev[1], ev[2]) == ("in-scope", 0.9, 42)
    assert ev[3:] == (None,) * 6

    count_v7 = conn.execute(
        "SELECT COUNT(*) FROM schema_migrations WHERE version = 7"
    ).fetchone()[0]
    assert count_v7 == 1

    # The old UNIQUE constraints survive the additive migration.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO evals (run_id, paper_id, decision) VALUES (1, 1, 'hybrid')"
        )
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO eval_runs (method, model) VALUES ('llm', 'test-model')"
        )
    conn.close()


def test_apply_migrations_idempotent_v7():
    conn = _make_legacy_evals_db()
    apply_migrations(conn)
    eval_cols_after_first = [r[1] for r in conn.execute("PRAGMA table_info(evals)")]
    second = apply_migrations(conn)
    assert second == []
    eval_cols = [r[1] for r in conn.execute("PRAGMA table_info(evals)")]
    assert eval_cols == eval_cols_after_first
    assert len(eval_cols) == len(set(eval_cols))
    run_cols = [r[1] for r in conn.execute("PRAGMA table_info(eval_runs)")]
    assert len(run_cols) == len(set(run_cols))
    count_v7 = conn.execute(
        "SELECT COUNT(*) FROM schema_migrations WHERE version = 7"
    ).fetchone()[0]
    assert count_v7 == 1
    conn.close()


def test_migration_7_registered_in_order():
    v7 = [(version, name) for (version, name, _) in MIGRATIONS if version == 7]
    assert v7 == [(7, "add_evals_call_provenance")]
    versions = sorted(version for (version, _, _) in MIGRATIONS)
    assert versions == [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11]


# ---------------------------------------------------------------------------
# v8: add_topic_embeddings
# ---------------------------------------------------------------------------

TOPIC_EMBEDDINGS_COLUMNS = (
    "id",
    "topic_id",
    "topic_text",
    "model_name",
    "embedding_vector",
    "computed_at",
)


def _insert_topic_row(conn: sqlite3.Connection, topic_id: str, model_name: str, vector: list[float]) -> None:
    conn.execute(
        "INSERT INTO topic_embeddings (topic_id, topic_text, model_name, embedding_vector, computed_at) "
        "VALUES (?, ?, ?, ?, current_timestamp)",
        (topic_id, "topic text", model_name, str(vector)),
    )


def test_fresh_db_has_topic_embeddings_table():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    ensure_schema(conn)
    assert table_exists(conn, "topic_embeddings")
    assert 8 in get_applied_versions(conn)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(topic_embeddings)")}
    assert set(TOPIC_EMBEDDINGS_COLUMNS) <= cols
    conn.close()


def test_topic_embeddings_unique_constraint_enforced():
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    create_schema(conn)
    _insert_topic_row(conn, "t1", "octen-embedding-8b", [0.1])
    # Same (topic_id, model_name) with different text/vector must be rejected.
    with pytest.raises(sqlite3.IntegrityError):
        _insert_topic_row(conn, "t1", "octen-embedding-8b", [0.2])
    conn.close()


def test_legacy_db_migration_creates_topic_embeddings_and_preserves_data():
    conn = _make_legacy_evals_db()
    applied = apply_migrations(conn)
    assert 8 in applied
    assert table_exists(conn, "topic_embeddings")
    # v8 is purely additive: existing v7 data is untouched.
    run = conn.execute("SELECT method, model, notes FROM eval_runs").fetchone()
    assert (run[0], run[1], run[2]) == ("llm", "test-model", "legacy note")
    count_v8 = conn.execute(
        "SELECT COUNT(*) FROM schema_migrations WHERE version = 8"
    ).fetchone()[0]
    assert count_v8 == 1
    conn.close()


# ---------------------------------------------------------------------------
# v9: add_llm_consensus_tables
# ---------------------------------------------------------------------------

LLM_CONSENSUS_VOTES_COLUMNS = (
    "id",
    "paper_id",
    "prompt_id",
    "model",
    "run_id",
    "vote",
    "created_at",
)

LLM_CONSENSUS_COLUMNS = (
    "id",
    "paper_id",
    "prompt_id",
    "n_in",
    "n_hybrid",
    "n_out",
    "n_total",
    "k",
    "consensus_label",
    "created_at",
)


def _make_consensus_db() -> tuple[sqlite3.Connection, int, int]:
    """Create a fully-migrated in-memory DB with one paper and one eval run."""
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    apply_migrations(conn)
    conn.execute(
        "INSERT INTO papers (title, authors, year, abstract, publication_title) "
        "VALUES (?, ?, ?, ?, ?)",
        ("Paper A", "Smith", 2023, "Abstract A", "Journal A"),
    )
    conn.execute(
        "INSERT INTO eval_runs (method, model, prompt_id) VALUES (?, ?, ?)",
        ("llm", "test-model", "p1"),
    )
    paper_id = conn.execute("SELECT id FROM papers").fetchone()[0]
    run_id = conn.execute("SELECT id FROM eval_runs").fetchone()[0]
    conn.commit()
    return conn, paper_id, run_id


def test_fresh_db_has_llm_consensus_tables():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    ensure_schema(conn)
    assert table_exists(conn, "llm_consensus_votes")
    assert table_exists(conn, "llm_consensus")
    assert 9 in get_applied_versions(conn)
    vote_cols = {r[1] for r in conn.execute("PRAGMA table_info(llm_consensus_votes)")}
    assert set(LLM_CONSENSUS_VOTES_COLUMNS) <= vote_cols
    consensus_cols = {r[1] for r in conn.execute("PRAGMA table_info(llm_consensus)")}
    assert set(LLM_CONSENSUS_COLUMNS) <= consensus_cols
    conn.close()


def test_legacy_db_migration_creates_consensus_tables_and_preserves_data():
    conn = _make_legacy_evals_db()
    applied = apply_migrations(conn)
    assert 9 in applied
    assert table_exists(conn, "llm_consensus_votes")
    assert table_exists(conn, "llm_consensus")
    # v9 is purely additive: existing data is untouched.
    run = conn.execute("SELECT method, model, notes FROM eval_runs").fetchone()
    assert (run[0], run[1], run[2]) == ("llm", "test-model", "legacy note")
    count_v9 = conn.execute(
        "SELECT COUNT(*) FROM schema_migrations WHERE version = 9"
    ).fetchone()[0]
    assert count_v9 == 1
    conn.close()


def test_apply_migrations_idempotent_v9():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    apply_migrations(conn)
    vote_cols_after_first = [r[1] for r in conn.execute("PRAGMA table_info(llm_consensus_votes)")]
    sql_after_first = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name = 'llm_consensus'"
    ).fetchone()[0]
    second = apply_migrations(conn)
    assert second == []
    vote_cols = [r[1] for r in conn.execute("PRAGMA table_info(llm_consensus_votes)")]
    assert vote_cols == vote_cols_after_first
    assert len(vote_cols) == len(set(vote_cols))
    consensus_cols = [r[1] for r in conn.execute("PRAGMA table_info(llm_consensus)")]
    assert len(consensus_cols) == len(set(consensus_cols))
    assert (
        conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = 'llm_consensus'"
        ).fetchone()[0]
        == sql_after_first
    )
    count_v9 = conn.execute(
        "SELECT COUNT(*) FROM schema_migrations WHERE version = 9"
    ).fetchone()[0]
    assert count_v9 == 1
    conn.close()


def test_llm_consensus_votes_rejects_invalid_vote():
    conn, paper_id, run_id = _make_consensus_db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO llm_consensus_votes (paper_id, prompt_id, model, run_id, vote) "
            "VALUES (?, 'p1', 'test-model', ?, 'bogus')",
            (paper_id, run_id),
        )
    conn.close()


def test_llm_consensus_rejects_invalid_consensus_label():
    conn, paper_id, _ = _make_consensus_db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO llm_consensus "
            "(paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k, consensus_label) "
            "VALUES (?, 'p1', 1, 2, 2, 5, 3, 'bogus')",
            (paper_id,),
        )
    conn.close()


def test_llm_consensus_votes_unique_per_paper_prompt_model():
    conn, paper_id, run_id = _make_consensus_db()
    conn.execute(
        "INSERT INTO llm_consensus_votes (paper_id, prompt_id, model, run_id, vote) "
        "VALUES (?, 'p1', 'model-a', ?, 'in-scope')",
        (paper_id, run_id),
    )
    conn.commit()
    # Same (paper_id, prompt_id, model) with a different vote must be rejected.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO llm_consensus_votes (paper_id, prompt_id, model, run_id, vote) "
            "VALUES (?, 'p1', 'model-a', ?, 'hybrid')",
            (paper_id, run_id),
        )
    conn.close()


def test_llm_consensus_unique_per_paper_prompt():
    conn, paper_id, _ = _make_consensus_db()
    conn.execute(
        "INSERT INTO llm_consensus "
        "(paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k, consensus_label) "
        "VALUES (?, 'p1', 3, 1, 1, 5, 4, 'kept')",
        (paper_id,),
    )
    conn.commit()
    # Same (paper_id, prompt_id) with different counts/label must be rejected.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO llm_consensus "
            "(paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k, consensus_label) "
            "VALUES (?, 'p1', 1, 1, 3, 5, 2, 'out-of-scope')",
            (paper_id,),
        )
    conn.close()


def test_llm_consensus_valid_inserts_incomplete_and_kept():
    conn, paper_id, run_id = _make_consensus_db()
    conn.execute(
        "INSERT INTO llm_consensus_votes (paper_id, prompt_id, model, run_id, vote) "
        "VALUES (?, 'p1', 'model-a', ?, 'in-scope')",
        (paper_id, run_id),
    )
    # Incomplete: one rater run is missing the paper -> n_total = 4, k NULL.
    conn.execute(
        "INSERT INTO llm_consensus "
        "(paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k, consensus_label) "
        "VALUES (?, 'p1', 2, 1, 1, 4, NULL, 'incomplete')",
        (paper_id,),
    )
    # Kept: all 5 votes in, k = n_in + n_hybrid = 3 >= 3 (Decision 15 k-rule).
    conn.execute(
        "INSERT INTO llm_consensus "
        "(paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k, consensus_label) "
        "VALUES (?, 'p2', 2, 1, 2, 5, 3, 'kept')",
        (paper_id,),
    )
    conn.commit()
    rows = conn.execute(
        "SELECT prompt_id, n_in, n_hybrid, n_out, n_total, k, consensus_label "
        "FROM llm_consensus WHERE paper_id = ? ORDER BY prompt_id",
        (paper_id,),
    ).fetchall()
    assert rows == [
        ("p1", 2, 1, 1, 4, None, "incomplete"),
        ("p2", 2, 1, 2, 5, 3, "kept"),
    ]
    assert conn.execute(
        "SELECT COUNT(*) FROM llm_consensus_votes WHERE paper_id = ?", (paper_id,)
    ).fetchone()[0] == 1
    conn.close()


# ---------------------------------------------------------------------------
# v10: add_review_sample_tables
# ---------------------------------------------------------------------------

REVIEW_SAMPLE_COLUMNS = (
    "paper_id",
    "stratum",
    "k",
    "prompt_id",
    "draw_seed",
    "drawn_at",
)

REVIEW_SAMPLE_LABELS_COLUMNS = (
    "id",
    "paper_id",
    "annotator_id",
    "label",
    "rationale",
    "created_at",
)

REVIEW_SAMPLE_CONSENSUS_COLUMNS = (
    "paper_id",
    "consensus_label",
    "n_annotators",
    "n_agree",
    "method",
    "notes",
    "created_at",
)

GOLD_TABLES = ("ground_truth", "ground_truth_consensus")


def _make_review_sample_db() -> tuple[sqlite3.Connection, int]:
    """Create a fully-migrated in-memory DB with one paper in review_sample.

    ``PRAGMA foreign_keys=ON`` mirrors ``get_connection`` so FK cascade
    behavior matches production.
    """
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys=ON")
    create_schema(conn)
    apply_migrations(conn)
    conn.execute(
        "INSERT INTO papers (title, authors, year, abstract, publication_title) "
        "VALUES (?, ?, ?, ?, ?)",
        ("Paper A", "Smith", 2023, "Abstract A", "Journal A"),
    )
    conn.execute(
        "INSERT INTO review_sample (paper_id, stratum, k, prompt_id, draw_seed) "
        "VALUES (?, 'kept', 4, 'p1', 20261215)",
        (1,),
    )
    conn.commit()
    return conn, 1


def test_fresh_db_has_review_sample_tables():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    ensure_schema(conn)
    for table in (
        "review_sample",
        "review_sample_labels",
        "review_sample_consensus",
    ):
        assert table_exists(conn, table)
    assert 10 in get_applied_versions(conn)
    sample_cols = {r[1] for r in conn.execute("PRAGMA table_info(review_sample)")}
    assert set(REVIEW_SAMPLE_COLUMNS) <= sample_cols
    label_cols = {r[1] for r in conn.execute("PRAGMA table_info(review_sample_labels)")}
    assert set(REVIEW_SAMPLE_LABELS_COLUMNS) <= label_cols
    consensus_cols = {
        r[1] for r in conn.execute("PRAGMA table_info(review_sample_consensus)")
    }
    assert set(REVIEW_SAMPLE_CONSENSUS_COLUMNS) <= consensus_cols
    conn.close()


def test_apply_migrations_idempotent_v10():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    apply_migrations(conn)
    sql_after_first = {
        name: conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = ?", (name,)
        ).fetchone()[0]
        for name in (
            "review_sample",
            "review_sample_labels",
            "review_sample_consensus",
        )
    }
    sample_cols_after_first = [r[1] for r in conn.execute("PRAGMA table_info(review_sample)")]
    # Re-applying must not raise and must leave the schema byte-identical.
    second = apply_migrations(conn)
    assert second == []
    sample_cols = [r[1] for r in conn.execute("PRAGMA table_info(review_sample)")]
    assert sample_cols == sample_cols_after_first
    assert len(sample_cols) == len(set(sample_cols))
    for name, sql in sql_after_first.items():
        assert (
            conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = ?", (name,)
            ).fetchone()[0]
            == sql
        )
    count_v10 = conn.execute(
        "SELECT COUNT(*) FROM schema_migrations WHERE version = 10"
    ).fetchone()[0]
    assert count_v10 == 1
    conn.close()


def test_review_sample_rejects_invalid_stratum():
    conn, paper_id = _make_review_sample_db()
    conn.execute("DELETE FROM review_sample")
    conn.commit()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO review_sample (paper_id, stratum, k, prompt_id, draw_seed) "
            "VALUES (?, 'bogus', NULL, 'p1', 1)",
            (paper_id,),
        )
    conn.close()


def test_review_sample_labels_rejects_invalid_label():
    conn, paper_id = _make_review_sample_db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO review_sample_labels (paper_id, annotator_id, label) "
            "VALUES (?, 'A', 'bogus')",
            (paper_id,),
        )
    conn.close()


def test_review_sample_consensus_rejects_invalid_consensus_label():
    conn, paper_id = _make_review_sample_db()
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO review_sample_consensus "
            "(paper_id, consensus_label, n_annotators, n_agree) "
            "VALUES (?, 'bogus', 2, 2)",
            (paper_id,),
        )
    conn.close()


def test_review_sample_labels_unique_per_paper_annotator():
    conn, paper_id = _make_review_sample_db()
    conn.execute(
        "INSERT INTO review_sample_labels (paper_id, annotator_id, label) "
        "VALUES (?, 'A', 'in-scope')",
        (paper_id,),
    )
    conn.commit()
    # Same (paper_id, annotator_id) with a different label must be rejected.
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO review_sample_labels (paper_id, annotator_id, label) "
            "VALUES (?, 'A', 'hybrid')",
            (paper_id,),
        )
    conn.close()


def test_review_sample_delete_cascades_to_labels_and_consensus():
    conn, paper_id = _make_review_sample_db()
    conn.execute(
        "INSERT INTO review_sample_labels (paper_id, annotator_id, label, rationale) "
        "VALUES (?, 'A', 'in-scope', 'FIB attack')",
        (paper_id,),
    )
    conn.execute(
        "INSERT INTO review_sample_consensus "
        "(paper_id, consensus_label, n_annotators, n_agree, method) "
        "VALUES (?, 'in-scope', 1, 1, 'unanimous')",
        (paper_id,),
    )
    conn.commit()
    conn.execute("DELETE FROM review_sample WHERE paper_id = ?", (paper_id,))
    conn.commit()
    assert conn.execute("SELECT COUNT(*) FROM review_sample").fetchone()[0] == 0
    assert (
        conn.execute("SELECT COUNT(*) FROM review_sample_labels").fetchone()[0] == 0
    )
    assert (
        conn.execute("SELECT COUNT(*) FROM review_sample_consensus").fetchone()[0] == 0
    )
    conn.close()


def test_v10_does_not_modify_gold_ground_truth_tables():
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    apply_migrations(conn)
    gold_before = {
        name: conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = ?", (name,)
        ).fetchone()[0]
        for name in GOLD_TABLES
    }
    # v10 is purely additive: re-applying it must leave the gold tables' DDL
    # and column sets byte-identical.
    apply_migrations(conn)
    for name, sql in gold_before.items():
        assert (
            conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = ?", (name,)
            ).fetchone()[0]
            == sql
        )
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({name})")]
        assert len(cols) == len(set(cols))
    assert 10 in get_applied_versions(conn)
    conn.close()


# ---------------------------------------------------------------------------
# v11: widen_review_sample_strata
# ---------------------------------------------------------------------------

def _v11_up():
    """Fetch the v11 up function from the migration registry."""
    return [up for (version, _, up) in MIGRATIONS if version == 11][0]


def _make_v10_review_sample_db(rows) -> sqlite3.Connection:
    """Simulated v10 DB: ``review_sample`` with the old ``boundary_k2`` CHECK.

    ``rows`` is an iterable of ``(paper_id, stratum, k, draw_seed)``. Only the
    minimal tables the v11 up function touches (``papers`` + the v10
    ``review_sample``) are created, so the rebuild can be exercised in
    isolation without the full migration chain.
    """
    conn = sqlite3.connect(":memory:")
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(
        """
        CREATE TABLE papers (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            authors TEXT NOT NULL,
            year INTEGER NOT NULL,
            abstract TEXT NOT NULL,
            publication_title TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE review_sample (
            paper_id INTEGER NOT NULL PRIMARY KEY,
            stratum TEXT NOT NULL
                CHECK (stratum IN ('kept', 'boundary_k2', 'out_of_scope')),
            k INTEGER,
            prompt_id TEXT NOT NULL,
            draw_seed INTEGER NOT NULL,
            drawn_at TEXT NOT NULL DEFAULT current_timestamp,
            FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
        )
        """
    )
    for pid, stratum, k, seed in rows:
        conn.execute(
            "INSERT INTO papers (id, title, authors, year, abstract, "
            "publication_title) VALUES (?, 'Paper', 'A. Author', 2020, "
            "'Abstract', 'J. PUF')",
            (pid,),
        )
        conn.execute(
            "INSERT INTO review_sample (paper_id, stratum, k, prompt_id, "
            "draw_seed) VALUES (?, ?, ?, 'p1', ?)",
            (pid, stratum, k, seed),
        )
    conn.commit()
    return conn


def test_v11_widens_check_and_remaps_strata_by_stored_k():
    # Under v10 the boundary is k = 2 ('boundary_k2'); after the amended
    # k-rule (kept <=> k >= 2) the same stored k-values map to the new strata:
    #   boundary_k2, k=2 -> kept ; boundary_k2, k=1 -> boundary_k1
    #   out_of_scope, k=0 -> out_of_scope ; kept, k=4 -> kept
    conn = _make_v10_review_sample_db(
        [
            (1, "boundary_k2", 2, 42),
            (2, "boundary_k2", 1, 42),
            (3, "out_of_scope", 0, 42),
            (4, "kept", 4, 42),
        ]
    )
    _v11_up()(conn)

    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='review_sample'"
    ).fetchone()[0]
    # The widened CHECK is present and the old stratum is gone.
    assert "'boundary_k1'" in sql
    assert "'kept'" in sql
    assert "'out_of_scope'" in sql
    assert "boundary_k2" not in sql

    remapped = {
        pid: stratum
        for pid, stratum in conn.execute(
            "SELECT paper_id, stratum FROM review_sample ORDER BY paper_id"
        )
    }
    assert remapped == {1: "kept", 2: "boundary_k1", 3: "out_of_scope", 4: "kept"}
    # k / prompt_id / draw_seed are carried through unchanged.
    carried = conn.execute(
        "SELECT k, prompt_id, draw_seed FROM review_sample WHERE paper_id = 2"
    ).fetchone()
    assert carried == (1, "p1", 42)
    conn.close()


def test_v11_idempotent_noop_when_already_widened():
    conn = _make_v10_review_sample_db([(1, "boundary_k2", 2, 42)])
    _v11_up()(conn)
    sql_after_first = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='review_sample'"
    ).fetchone()[0]
    count_after_first = conn.execute(
        "SELECT COUNT(*) FROM review_sample"
    ).fetchone()[0]
    # Second application: the stored DDL no longer carries 'boundary_k2', so
    # the rebuild is skipped and the schema is left byte-identical.
    _v11_up()(conn)
    assert (
        conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='review_sample'"
        ).fetchone()[0]
        == sql_after_first
    )
    assert conn.execute("SELECT COUNT(*) FROM review_sample").fetchone()[0] == count_after_first
    assert conn.execute("SELECT stratum FROM review_sample").fetchone()[0] == "kept"
    conn.close()

    # A fresh (already-widened) table is a no-op: create_schema now carries the
    # widened CHECK, so applying v11 over it must not rebuild or drop anything.
    fresh = sqlite3.connect(":memory:")
    create_schema(fresh)
    fresh.execute(
        "INSERT INTO papers (title, authors, year, abstract, publication_title) "
        "VALUES ('P', 'A', 2020, 'Ab', 'J')"
    )
    pid = fresh.execute("SELECT id FROM papers").fetchone()[0]
    fresh.execute(
        "INSERT INTO review_sample (paper_id, stratum, k, prompt_id, draw_seed) "
        "VALUES (?, 'boundary_k1', 1, 'p1', 42)",
        (pid,),
    )
    fresh.commit()
    _v11_up()(fresh)
    assert fresh.execute(
        "SELECT stratum FROM review_sample WHERE paper_id = ?",
        (pid,),
    ).fetchone()[0] == "boundary_k1"
    fresh.close()


def test_v11_check_rejects_boundary_k2_and_accepts_boundary_k1():
    conn = _make_v10_review_sample_db([(1, "kept", 3, 42)])
    _v11_up()(conn)
    # Two more papers so both test inserts have valid FK targets and the
    # reject below can only fail on the widened CHECK, not the FK.
    conn.executemany(
        "INSERT INTO papers (id, title, authors, year, abstract, publication_title) "
        "VALUES (?, 'Paper', 'A. Author', 2020, 'Abstract', 'J. PUF')",
        [(11,), (12,)],
    )
    conn.commit()
    # The old boundary stratum is now rejected by the widened CHECK...
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO review_sample (paper_id, stratum, k, prompt_id, draw_seed) "
            "VALUES (?, 'boundary_k2', 2, 'p1', 42)",
            (11,),
        )
    # ...and the new boundary stratum is accepted.
    conn.execute(
        "INSERT INTO review_sample (paper_id, stratum, k, prompt_id, draw_seed) "
        "VALUES (?, 'boundary_k1', 1, 'p1', 42)",
        (12,),
    )
    conn.commit()
    # 1 original row (remapped to 'kept') + 1 accepted 'boundary_k1' insert.
    assert conn.execute("SELECT COUNT(*) FROM review_sample").fetchone()[0] == 2
    conn.close()


def test_v11_skips_null_k_rows_defensively():
    # k is nullable in the schema; a NULL-k row cannot be remapped, so v11 must
    # skip it (and drop it) rather than raise on the NOT NULL stratum.
    conn = _make_v10_review_sample_db(
        [
            (1, "kept", None, 42),
            (2, "out_of_scope", 0, 42),
        ]
    )
    _v11_up()(conn)
    remaining = conn.execute(
        "SELECT paper_id, stratum FROM review_sample ORDER BY paper_id"
    ).fetchall()
    assert remaining == [(2, "out_of_scope")]
    conn.close()


def test_v11_does_not_modify_gold_ground_truth_tables():
    conn = _make_v10_review_sample_db([(1, "boundary_k2", 2, 42)])
    # Add the gold tables (v10 schema) and a couple of rows so the no-touch
    # guarantee is observable.
    conn.execute(
        """
        CREATE TABLE ground_truth (
            id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
            paper_id INTEGER NOT NULL,
            annotator_id TEXT NOT NULL,
            label TEXT NOT NULL
                CHECK (label IN ('in-scope', 'out-of-scope', 'hybrid')),
            confidence REAL,
            rationale TEXT,
            created_at TEXT NOT NULL DEFAULT current_timestamp,
            UNIQUE (paper_id, annotator_id),
            FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE ground_truth_consensus (
            paper_id INTEGER NOT NULL PRIMARY KEY,
            consensus_label TEXT NOT NULL
                CHECK (consensus_label IN ('in-scope', 'out-of-scope', 'hybrid', 'disagree')),
            n_annotators INTEGER NOT NULL,
            n_agree INTEGER NOT NULL,
            method TEXT,
            notes TEXT,
            created_at TEXT NOT NULL DEFAULT current_timestamp,
            FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        "INSERT INTO ground_truth (paper_id, annotator_id, label) VALUES (1, 'A', 'in-scope')"
    )
    conn.execute(
        "INSERT INTO ground_truth_consensus (paper_id, consensus_label, n_annotators, n_agree) "
        "VALUES (1, 'in-scope', 2, 2)"
    )
    conn.commit()

    gold_before = {
        name: conn.execute(
            "SELECT sql FROM sqlite_master WHERE name = ?", (name,)
        ).fetchone()[0]
        for name in ("ground_truth", "ground_truth_consensus")
    }
    _v11_up()(conn)

    for name, sql in gold_before.items():
        assert (
            conn.execute(
                "SELECT sql FROM sqlite_master WHERE name = ?", (name,)
            ).fetchone()[0]
            == sql
        )
    # The gold rows and the review_sample row both survive the rebuild.
    assert conn.execute("SELECT COUNT(*) FROM ground_truth").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM ground_truth_consensus").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(*) FROM review_sample").fetchone()[0] == 1
    assert conn.execute("SELECT stratum FROM review_sample").fetchone()[0] == "kept"
    conn.close()

"""Schema definition, creation, and migration utilities.

This module holds the canonical CREATE TABLE statements and provides
helpers to create the schema on a fresh database or migrate an existing
database from the legacy schema (v1) to the current schema (v2).

Usage:
    from src.db_schema import create_schema, migrate_from_v1

    with get_connection("new.db") as conn:
        create_schema(conn)

    with get_connection("old_results.db") as conn:
        migrate_from_v1(conn, dry_run=False)
"""

from __future__ import annotations

import sqlite3
from typing import Optional


# ---------------------------------------------------------------------------
# Canonical CREATE TABLE statements (v2)
# ---------------------------------------------------------------------------

CREATE_SOURCES = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT
);
"""

CREATE_QUERIES = """
CREATE TABLE IF NOT EXISTS queries (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL DEFAULT current_timestamp,
    platform TEXT NOT NULL,
    query_text TEXT NOT NULL
);
"""

CREATE_PAPERS = """
CREATE TABLE IF NOT EXISTS papers (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    authors TEXT NOT NULL,
    year INTEGER NOT NULL,
    abstract TEXT NOT NULL,
    publication_title TEXT NOT NULL,
    doi TEXT UNIQUE,
    keywords TEXT,
    pdf_url TEXT,
    is_relevant BOOLEAN DEFAULT NULL,
    relevance_score REAL,
    relevance_class TEXT,
    created_at TEXT NOT NULL DEFAULT current_timestamp,
    updated_at TEXT NOT NULL DEFAULT current_timestamp
);
"""

CREATE_PAPER_QUERIES = """
CREATE TABLE IF NOT EXISTS paper_queries (
    paper_id INTEGER NOT NULL,
    query_id INTEGER NOT NULL,
    PRIMARY KEY (paper_id, query_id),
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE,
    FOREIGN KEY (query_id) REFERENCES queries(id) ON DELETE CASCADE
);
"""

CREATE_PAPER_SOURCES = """
CREATE TABLE IF NOT EXISTS paper_sources (
    paper_id INTEGER NOT NULL,
    source_id INTEGER NOT NULL,
    PRIMARY KEY (paper_id, source_id),
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE,
    FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE CASCADE
);
"""

CREATE_SNOWBALL_EDGES = """
CREATE TABLE IF NOT EXISTS snowball_edges (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    child_paper_id INTEGER NOT NULL,
    parent_paper_id INTEGER NOT NULL,
    depth INTEGER NOT NULL DEFAULT 1,
    discovered_at TEXT NOT NULL DEFAULT current_timestamp,
    FOREIGN KEY (child_paper_id) REFERENCES papers(id) ON DELETE CASCADE,
    FOREIGN KEY (parent_paper_id) REFERENCES papers(id) ON DELETE CASCADE
);
"""

CREATE_RELEVANCE_EVALS = """
CREATE TABLE IF NOT EXISTS relevance_evals (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL,
    method TEXT NOT NULL,
    score REAL NOT NULL,
    is_relevant BOOLEAN NOT NULL,
    threshold REAL NOT NULL,
    decision TEXT,
    details TEXT,
    evaluated_at TEXT NOT NULL DEFAULT current_timestamp,
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);
"""

CREATE_RUNS = """
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL DEFAULT current_timestamp,
    model TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    misc TEXT NOT NULL
);
"""

CREATE_DECISIONS = """
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL,
    paper_id INTEGER NOT NULL,
    decision TEXT NOT NULL,
    criterion TEXT NOT NULL,
    justification TEXT NOT NULL,
    excerpt TEXT NOT NULL,
    excerpt_verified BOOLEAN NOT NULL,
    tokens_used INT NOT NULL,
    FOREIGN KEY (run_id) REFERENCES runs(id),
    FOREIGN KEY (paper_id) REFERENCES papers(id)
);
"""

CREATE_GROUND_TRUTH = """
CREATE TABLE IF NOT EXISTS ground_truth (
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
);
"""

CREATE_GROUND_TRUTH_CONSENSUS = """
CREATE TABLE IF NOT EXISTS ground_truth_consensus (
    paper_id INTEGER NOT NULL PRIMARY KEY,
    consensus_label TEXT NOT NULL
        CHECK (consensus_label IN ('in-scope', 'out-of-scope', 'hybrid', 'disagree')),
    n_annotators INTEGER NOT NULL,
    n_agree INTEGER NOT NULL,
    method TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT current_timestamp,
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);
"""

CREATE_EVAL_RUNS = """
CREATE TABLE IF NOT EXISTS eval_runs (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    method TEXT NOT NULL,
    model TEXT NOT NULL,
    model_version TEXT NOT NULL DEFAULT '',
    prompt_id TEXT NOT NULL DEFAULT '',
    temperature REAL NOT NULL DEFAULT 0.0,
    run_index INTEGER NOT NULL DEFAULT 1,
    config_hash TEXT,
    notes TEXT,
    base_url TEXT,
    models_snapshot TEXT,
    created_at TEXT NOT NULL DEFAULT current_timestamp,
    UNIQUE (method, model, model_version, prompt_id, temperature, run_index)
);
"""

CREATE_EVALS = """
CREATE TABLE IF NOT EXISTS evals (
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
    prompt_tokens INTEGER,
    completion_tokens INTEGER,
    total_tokens INTEGER,
    reasoning_tokens INTEGER,
    cached_prompt_tokens INTEGER,
    system_fingerprint TEXT,
    created_at TEXT NOT NULL DEFAULT current_timestamp,
    UNIQUE (run_id, paper_id),
    FOREIGN KEY (run_id) REFERENCES eval_runs(id) ON DELETE CASCADE,
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);
"""

CREATE_LLM_JUDGE = """
CREATE TABLE IF NOT EXISTS llm_judge (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    eval_id INTEGER NOT NULL,
    judge_model TEXT NOT NULL,
    judge_prompt_id TEXT NOT NULL DEFAULT '',
    score REAL,
    verdict TEXT,
    rationale TEXT,
    created_at TEXT NOT NULL DEFAULT current_timestamp,
    UNIQUE (eval_id, judge_model, judge_prompt_id),
    FOREIGN KEY (eval_id) REFERENCES evals(id) ON DELETE CASCADE
);
"""

CREATE_REFERENCE_LISTS = """
CREATE TABLE IF NOT EXISTS reference_lists (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    parent_paper_id INTEGER NOT NULL,
    direction TEXT NOT NULL DEFAULT 'backward'
        CHECK (direction IN ('backward', 'forward')),
    ref_index INTEGER,
    ref_doi TEXT,
    ref_title TEXT,
    ref_year INTEGER,
    ref_authors TEXT,
    ref_unstructured TEXT,
    resolved_paper_id INTEGER,
    source TEXT,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'resolved', 'unresolved_no_doi',
                          'unresolved_title_failed', 'fetch_error')),
    discovered_at TEXT NOT NULL DEFAULT current_timestamp,
    FOREIGN KEY (parent_paper_id) REFERENCES papers(id) ON DELETE CASCADE,
    FOREIGN KEY (resolved_paper_id) REFERENCES papers(id) ON DELETE SET NULL
);
"""

CREATE_REFERENCE_LISTS_INDEX = """
CREATE UNIQUE INDEX IF NOT EXISTS uq_reference_lists
    ON reference_lists (
        parent_paper_id, direction,
        COALESCE(ref_doi, ''), COALESCE(ref_unstructured, '')
    );
"""

CREATE_SNOWBALL_RUNS = """
CREATE TABLE IF NOT EXISTS snowball_runs (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    direction TEXT,
    source TEXT,
    seed_count INTEGER,
    references_harvested INTEGER NOT NULL DEFAULT 0,
    new_papers INTEGER NOT NULL DEFAULT 0,
    edges INTEGER NOT NULL DEFAULT 0,
    api_calls INTEGER NOT NULL DEFAULT 0,
    started_at TEXT NOT NULL DEFAULT current_timestamp,
    finished_at TEXT,
    note TEXT
);
"""

CREATE_SCHEMA_MIGRATIONS = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER NOT NULL PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT current_timestamp
);
"""

CREATE_ANALYSIS_RUNS = """
CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    generated_at TEXT NOT NULL DEFAULT current_timestamp,
    result_json TEXT NOT NULL
);
"""

# Ordered list of CREATE TABLE statements.
# The order respects foreign key dependencies.
SCHEMA_STATEMENTS = [
    CREATE_SOURCES,
    CREATE_QUERIES,
    CREATE_PAPERS,
    CREATE_PAPER_QUERIES,
    CREATE_PAPER_SOURCES,
    CREATE_SNOWBALL_EDGES,
    CREATE_REFERENCE_LISTS,
    CREATE_REFERENCE_LISTS_INDEX,
    CREATE_SNOWBALL_RUNS,
    CREATE_RELEVANCE_EVALS,
    CREATE_RUNS,
    CREATE_DECISIONS,
    CREATE_GROUND_TRUTH,
    CREATE_GROUND_TRUTH_CONSENSUS,
    CREATE_EVAL_RUNS,
    CREATE_EVALS,
    CREATE_LLM_JUDGE,
    CREATE_SCHEMA_MIGRATIONS,
    CREATE_ANALYSIS_RUNS,
]


# ---------------------------------------------------------------------------
# Schema management
# ---------------------------------------------------------------------------

def create_schema(conn: sqlite3.Connection) -> None:
    """Create all tables in the database if they do not already exist."""
    for stmt in SCHEMA_STATEMENTS:
        conn.execute(stmt)
    conn.commit()


def drop_all_tables(conn: sqlite3.Connection) -> None:
    """Drop all PUF_RA tables. Use with caution."""
    tables = [
        "llm_judge",
        "evals",
        "eval_runs",
        "ground_truth_consensus",
        "ground_truth",
        "decisions",
        "runs",
        "relevance_evals",
        "snowball_edges",
        "paper_sources",
        "paper_queries",
        "papers",
        "queries",
        "sources",
    ]
    for table in tables:
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    conn.commit()


def table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    """Return True if the given table exists in the database."""
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name=?",
        (table_name,),
    ).fetchone()
    return row is not None


# ---------------------------------------------------------------------------
# Migration from v1 (legacy schema)
# ---------------------------------------------------------------------------
# The v1 schema had: queries, papers (with query_id FK), runs, decisions.
# The v2 schema replaces the single query_id with junction tables and adds
# new tables (sources, paper_sources, snowball_edges, relevance_evals).
#
# Migration strategy:
#   1. Create all v2 tables.
#   2. Copy data from v1 tables into v2 tables.
#   3. Populate junctions from legacy data.
#   4. Leave old query_id column in papers for reference (do not drop to
#      avoid data loss if something goes wrong).

def migrate_from_v1(conn: sqlite3.Connection, dry_run: bool = False) -> None:
    """Migrate a v1 database to v2 schema.

    Args:
        conn: Connection to the v1 database.
        dry_run: If True, print actions without executing them.

    Raises:
        RuntimeError: If the database does not appear to be v1.
    """
    if not table_exists(conn, "papers"):
        raise RuntimeError("Expected v1 database with 'papers' table; none found.")

    # Check for v1-specific column (query_id on papers)
    columns = {
        row[1]
        for row in conn.execute("PRAGMA table_info(papers)").fetchall()
    }
    if "query_id" not in columns:
        raise RuntimeError(
            "papers table does not have 'query_id' column; "
            "database may already be v2 or an unknown schema."
        )

    if dry_run:
        print("[DRY RUN] Would migrate v1 -> v2")
        return

    # Step 1: Create v2 tables
    create_schema(conn)

    # Step 2: Ensure default sources exist
    default_sources = [
        ("ACM", "ACM Digital Library"),
        ("IEEE", "IEEE Xplore"),
        ("Springer", "Springer Link"),
        ("Semantic Scholar", "Semantic Scholar API"),
        ("snowball", "Backward snowball search"),
    ]
    for name, desc in default_sources:
        conn.execute(
            "INSERT OR IGNORE INTO sources (name, description) VALUES (?, ?)",
            (name, desc),
        )

    # Step 3: Migrate queries (unchanged structure)
    for row in conn.execute("SELECT id, run_at, platform, query_text FROM queries"):
        conn.execute(
            "INSERT OR IGNORE INTO queries (id, run_at, platform, query_text) VALUES (?, ?, ?, ?)",
            (row[0], row[1], row[2], row[3]),
        )

    # Step 4: Migrate papers (drop legacy query_id, keep everything else)
    paper_cols = [
        "id", "title", "authors", "year", "abstract",
        "publication_title", "doi", "keywords",
    ]
    cols_str = ", ".join(paper_cols)
    placeholders = ", ".join("?" for _ in paper_cols)
    for row in conn.execute(f"SELECT {cols_str} FROM papers"):
        conn.execute(
            f"INSERT OR IGNORE INTO papers ({cols_str}) VALUES ({placeholders})",
            row,
        )

    # Step 5: Populate paper_queries from legacy query_id
    for paper_id, query_id in conn.execute("SELECT id, query_id FROM papers WHERE query_id IS NOT NULL"):
        conn.execute(
            "INSERT OR IGNORE INTO paper_queries (paper_id, query_id) VALUES (?, ?)",
            (paper_id, query_id),
        )

    # Step 6: Infer sources from query platform names
    _migrate_sources_from_queries(conn)

    # Step 7: Copy runs and decisions (structure unchanged)
    for row in conn.execute("SELECT id, run_at, model, prompt_text, misc FROM runs"):
        conn.execute(
            "INSERT OR IGNORE INTO runs (id, run_at, model, prompt_text, misc) VALUES (?, ?, ?, ?, ?)",
            (row[0], row[1], row[2], row[3], row[4]),
        )
    for row in conn.execute(
        "SELECT id, run_id, paper_id, decision, criterion, justification, excerpt, excerpt_verified, tokens_used FROM decisions"
    ):
        conn.execute(
            "INSERT OR IGNORE INTO decisions (id, run_id, paper_id, decision, criterion, justification, excerpt, excerpt_verified, tokens_used) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            row,
        )

    conn.commit()


def _migrate_sources_from_queries(conn: sqlite3.Connection) -> None:
    """Heuristically create source entries and paper_sources links based on query platform names."""
    # Map platform name fragments to source names
    platform_to_source = {
        "acm": "ACM",
        "ieee": "IEEE",
        "springer": "Springer",
        "semantic": "Semantic Scholar",
        "scholar": "Semantic Scholar",
    }
    for row in conn.execute("SELECT DISTINCT platform FROM queries"):
        platform = row[0].lower()
        source_name = None
        for key, name in platform_to_source.items():
            if key in platform:
                source_name = name
                break
        if source_name is None:
            source_name = platform.title()

        # Ensure source exists
        conn.execute(
            "INSERT OR IGNORE INTO sources (name) VALUES (?)",
            (source_name,),
        )
        source_id = conn.execute(
            "SELECT id FROM sources WHERE name = ?", (source_name,)
        ).fetchone()[0]

        # Link all papers from queries of this platform to the source
        for q_row in conn.execute(
            "SELECT id FROM queries WHERE lower(platform) = ?", (platform,)
        ):
            query_id = q_row[0]
            for pq_row in conn.execute(
                "SELECT paper_id FROM paper_queries WHERE query_id = ?", (query_id,)
            ):
                conn.execute(
                    "INSERT OR IGNORE INTO paper_sources (paper_id, source_id) VALUES (?, ?)",
                    (pq_row[0], source_id),
                )


# ---------------------------------------------------------------------------
# Forward, additive, data-preserving migration framework
# ---------------------------------------------------------------------------
# All future schema changes are expressed as forward-only, ADDITIVE migrations
# (ALTER TABLE ... ADD COLUMN, CREATE TABLE). Migrations never drop columns,
# drop tables, or delete data, so user data is always preserved.
#
# Each migration is a tuple: (version: int, name: str, up_fn).
# `up_fn(conn)` performs the additive change and must be safe to re-run
# (idempotent) — typically guarded with a PRAGMA table_info / table_exists
# check before issuing the DDL.

from typing import Callable, Tuple

MIGRATIONS: "list[Tuple[int, str, Callable[[sqlite3.Connection], None]]]" = []


def register_migration(version: int, name: str):
    """Decorator/helper to register an additive, forward migration.

    Usage::

        @register_migration(2, "add_evals_latency_bucket")
        def up(conn):
            cols = {r[1] for r in conn.execute("PRAGMA table_info(evals)")}
            if "latency_bucket" not in cols:
                conn.execute("ALTER TABLE evals ADD COLUMN latency_bucket TEXT;")

    The decorated function is stored in the module-level MIGRATIONS registry,
    ordered by version when applied.
    """
    def _wrap(up_fn: Callable[[sqlite3.Connection], None]):
        MIGRATIONS.append((version, name, up_fn))
        return up_fn
    return _wrap


@register_migration(1, "add_papers_notes_column")
def _migration_1_add_papers_notes_column(conn: sqlite3.Connection) -> None:
    """Example forward migration: add an optional notes column to papers."""
    cols = {row[1] for row in conn.execute("PRAGMA table_info(papers)").fetchall()}
    if "notes" not in cols:
        conn.execute("ALTER TABLE papers ADD COLUMN notes TEXT;")


@register_migration(2, "add_reference_lists_runs_pdf")
def _migration_2_reference_lists_runs_pdf(conn: sqlite3.Connection) -> None:
    """Add reference_lists + snowball_runs tables and papers.pdf_url column."""
    conn.execute(CREATE_REFERENCE_LISTS)
    conn.execute(CREATE_REFERENCE_LISTS_INDEX)
    conn.execute(CREATE_SNOWBALL_RUNS)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(papers)").fetchall()}
    if "pdf_url" not in cols:
        conn.execute("ALTER TABLE papers ADD COLUMN pdf_url TEXT;")


@register_migration(3, "add_reference_lists_status")
def _migration_3_reference_lists_status(conn: sqlite3.Connection) -> None:
    """Add the ``status`` column to reference_lists (assured-retrieval accounting).

    Idempotent: the ALTER only runs when the column is missing, so re-applying
    migrations over an already-migrated database is a no-op. Existing rows
    default to 'pending' and are promoted to 'resolved' by the resolution code.
    """
    cols = {row[1] for row in conn.execute("PRAGMA table_info(reference_lists)").fetchall()}
    if "status" not in cols:
        conn.execute(
            "ALTER TABLE reference_lists ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'"
        )


def get_applied_versions(conn: sqlite3.Connection) -> "set[int]":
    """Return the set of migration versions already recorded."""
    if not table_exists(conn, "schema_migrations"):
        return set()
    rows = conn.execute("SELECT version FROM schema_migrations").fetchall()
    return {row[0] for row in rows}


def get_schema_version(conn: sqlite3.Connection) -> int:
    """Return the highest applied migration version, or 0 if none."""
    applied = get_applied_versions(conn)
    return max(applied) if applied else 0


def apply_migrations(
    conn: sqlite3.Connection, up_to: "Optional[int]" = None
) -> "list[int]":
    """Apply all pending forward migrations in ascending version order.

    Already-applied migrations (present in schema_migrations) are skipped,
    making this safe to call repeatedly. The schema_migrations table is
    created if missing. Each applied migration records its (version, name).

    Args:
        conn: The database connection.
        up_to: Optional upper version bound (inclusive). If None, apply all.

    Returns:
        The list of versions actually applied in this call.
    """
    conn.execute(CREATE_SCHEMA_MIGRATIONS)
    conn.commit()

    pending = [
        (version, name, up_fn)
        for (version, name, up_fn) in sorted(MIGRATIONS, key=lambda m: m[0])
        if (up_to is None or version <= up_to)
        and version not in get_applied_versions(conn)
    ]

    applied_now: "list[int]" = []
    for version, name, up_fn in pending:
        up_fn(conn)
        conn.execute(
            "INSERT INTO schema_migrations (version, name) VALUES (?, ?)",
            (version, name),
        )
        applied_now.append(version)

    conn.commit()
    return applied_now


def ensure_schema(conn: sqlite3.Connection) -> None:
    """Create the base schema and apply any pending forward migrations."""
    create_schema(conn)
    apply_migrations(conn)


@register_migration(4, "add_relevance_class")
def _migration_4_add_relevance_class(conn: sqlite3.Connection) -> None:
    """Add papers.relevance_class and relevance_evals.decision (3-class scheme).

    Idempotent: each ALTER only runs when the column is missing, so re-applying
    migrations over an already-migrated database is a no-op. Fresh databases
    already get ``relevance_class`` from CREATE_PAPERS.
    """
    pcols = {row[1] for row in conn.execute("PRAGMA table_info(papers)").fetchall()}
    if "relevance_class" not in pcols:
        conn.execute("ALTER TABLE papers ADD COLUMN relevance_class TEXT;")
    rcols = {row[1] for row in conn.execute("PRAGMA table_info(relevance_evals)").fetchall()}
    if "decision" not in rcols:
        conn.execute("ALTER TABLE relevance_evals ADD COLUMN decision TEXT;")


@register_migration(5, "add_analysis_runs")
def _migration_5_add_analysis_runs(conn: sqlite3.Connection) -> None:
    """Create the analysis_runs table for persisting computed analyses.

    Idempotent: uses CREATE TABLE IF NOT EXISTS so re-applying migrations over
    an already-migrated database (or a fresh schema that already lists the table
    in SCHEMA_STATEMENTS) is a no-op.
    """
    conn.execute(CREATE_ANALYSIS_RUNS)


CREATE_PAPER_EMBEDDINGS = """
CREATE TABLE IF NOT EXISTS paper_embeddings (
    paper_id INTEGER NOT NULL,
    model_name TEXT NOT NULL,
    embedding_vector TEXT NOT NULL,
    computed_at TEXT NOT NULL DEFAULT current_timestamp,
    PRIMARY KEY (paper_id, model_name),
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);
"""

# Add to SCHEMA_STATEMENTS
SCHEMA_STATEMENTS.append(CREATE_PAPER_EMBEDDINGS)

CREATE_TOPIC_EMBEDDINGS = """
CREATE TABLE IF NOT EXISTS topic_embeddings (
    id INTEGER PRIMARY KEY,
    topic_id TEXT NOT NULL,
    topic_text TEXT NOT NULL,
    model_name TEXT NOT NULL,
    embedding_vector TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    UNIQUE(topic_id, model_name)
);
"""

# Add to SCHEMA_STATEMENTS
SCHEMA_STATEMENTS.append(CREATE_TOPIC_EMBEDDINGS)


@register_migration(6, "add_paper_embeddings")
def _migration_6_add_paper_embeddings(conn: sqlite3.Connection) -> None:
    """Add the paper_embeddings table for storing paper embeddings.

    Idempotent: uses CREATE TABLE IF NOT EXISTS so re-applying migrations over
    an already-migrated database is a no-op.
    """
    conn.execute(CREATE_PAPER_EMBEDDINGS)


@register_migration(7, "add_evals_call_provenance")
def _migration_7_add_evals_call_provenance(conn: sqlite3.Connection) -> None:
    """Add per-call LLM provenance columns to evals and eval_runs.

    Adds to ``evals``: prompt_tokens, completion_tokens, total_tokens,
    reasoning_tokens, cached_prompt_tokens, system_fingerprint.
    Adds to ``eval_runs``: base_url, models_snapshot.

    Idempotent: each ALTER only runs when its column is missing, so
    re-applying migrations over an already-migrated database is a no-op.
    Fresh databases already get these columns from the CREATE statements.
    """
    eval_cols = {row[1] for row in conn.execute("PRAGMA table_info(evals)").fetchall()}
    for column, coltype in [
        ("prompt_tokens", "INTEGER"),
        ("completion_tokens", "INTEGER"),
        ("total_tokens", "INTEGER"),
        ("reasoning_tokens", "INTEGER"),
        ("cached_prompt_tokens", "INTEGER"),
        ("system_fingerprint", "TEXT"),
    ]:
        if column not in eval_cols:
            conn.execute(f"ALTER TABLE evals ADD COLUMN {column} {coltype};")
    run_cols = {row[1] for row in conn.execute("PRAGMA table_info(eval_runs)").fetchall()}
    for column, coltype in [
        ("base_url", "TEXT"),
        ("models_snapshot", "TEXT"),
    ]:
        if column not in run_cols:
            conn.execute(f"ALTER TABLE eval_runs ADD COLUMN {column} {coltype};")



@register_migration(8, "add_topic_embeddings")
def _migration_8_add_topic_embeddings(conn: sqlite3.Connection) -> None:
    """Add the topic_embeddings table for storing study-topic embeddings.

    The topic sentence of the embedding baseline is encoded once and cached
    here (JSON vector as TEXT, mirroring paper_embeddings) so that
    threshold derivation and baseline exports never recompute it via the
    Uni Passau API.

    Idempotent: uses CREATE TABLE IF NOT EXISTS so re-applying migrations over
    an already-migrated database is a no-op.
    """
    conn.execute(CREATE_TOPIC_EMBEDDINGS)

CREATE_LLM_CONSENSUS_VOTES = """
CREATE TABLE IF NOT EXISTS llm_consensus_votes (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL,
    prompt_id TEXT NOT NULL
        CHECK (prompt_id IN ('p1', 'p2', 'p3', 'p4', 'p5')),
    model TEXT NOT NULL,
    run_id INTEGER NOT NULL,
    vote TEXT NOT NULL
        CHECK (vote IN ('in-scope', 'out-of-scope', 'hybrid')),
    created_at TEXT NOT NULL DEFAULT current_timestamp,
    UNIQUE (paper_id, prompt_id, model),
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE,
    FOREIGN KEY (run_id) REFERENCES eval_runs(id)
);
"""

CREATE_LLM_CONSENSUS = """
CREATE TABLE IF NOT EXISTS llm_consensus (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL,
    prompt_id TEXT NOT NULL
        CHECK (prompt_id IN ('p1', 'p2', 'p3', 'p4', 'p5')),
    n_in INTEGER NOT NULL CHECK (n_in BETWEEN 0 AND 5),
    n_hybrid INTEGER NOT NULL CHECK (n_hybrid BETWEEN 0 AND 5),
    n_out INTEGER NOT NULL CHECK (n_out BETWEEN 0 AND 5),
    n_total INTEGER NOT NULL CHECK (n_total BETWEEN 0 AND 5),
    k INTEGER CHECK (k IS NULL OR k BETWEEN 0 AND 5),
    consensus_label TEXT NOT NULL
        CHECK (consensus_label IN ('kept', 'out-of-scope', 'incomplete')),
    created_at TEXT NOT NULL DEFAULT current_timestamp,
    UNIQUE (paper_id, prompt_id),
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);
"""

# Add to SCHEMA_STATEMENTS
SCHEMA_STATEMENTS.append(CREATE_LLM_CONSENSUS_VOTES)
SCHEMA_STATEMENTS.append(CREATE_LLM_CONSENSUS)


@register_migration(9, "add_llm_consensus_tables")
def _migration_9_add_llm_consensus_tables(conn: sqlite3.Connection) -> None:
    """Create the Decision-15 LLM-consensus tables (schema v9).

    ``llm_consensus_votes`` stores the raw per-rater votes: 5 family-distinct
    models vote per paper, and agreement statistics are computed on these raw
    votes, never on the resolved labels. ``run_id`` is provenance — which
    screening run the vote came from.

    ``llm_consensus`` stores the resolved consensus label per paper x
    designated prompt under the Decision 15 k-rule (k = n_in + n_hybrid,
    defined for 5 raters):

    - ``kept``         <=> n_total = 5 and k >= 3
    - ``out-of-scope`` <=> n_total = 5 and k <= 2
    - ``incomplete``   <=> n_total < 5 (a rater run is missing the paper; the
                           k-rule is defined for 5 votes only, so the row is
                           never silently resolved and k is NULL)

    ``prompt_id`` is part of both unique keys because the consensus is computed
    per designated prompt; all 5 prompts are stored for sensitivity comparison.

    Idempotent: uses CREATE TABLE IF NOT EXISTS so re-applying migrations over
    an already-migrated database (or a fresh schema that already lists the
    tables in SCHEMA_STATEMENTS) is a no-op.
    """
    conn.execute(CREATE_LLM_CONSENSUS_VOTES)
    conn.execute(CREATE_LLM_CONSENSUS)


CREATE_REVIEW_SAMPLE = """
CREATE TABLE IF NOT EXISTS review_sample (
    paper_id INTEGER NOT NULL PRIMARY KEY,
    stratum TEXT NOT NULL
        CHECK (stratum IN ('kept', 'boundary_k1', 'out_of_scope')),
    k INTEGER,
    prompt_id TEXT NOT NULL,
    draw_seed INTEGER NOT NULL,
    drawn_at TEXT NOT NULL DEFAULT current_timestamp,
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);
"""

# v11 rebuild DDL: the widened review_sample created as ``review_sample_new``
# (identical column list/order, PK, and FK; only the stratum CHECK is widened
# relative to v10, and the table name differs). Derived from the canonical
# CREATE_REVIEW_SAMPLE so the column list can never drift; only the ``CREATE
# TABLE`` header is rewritten (drops IF NOT EXISTS and renames the table).
_CREATE_REVIEW_SAMPLE_WIDENED = (
    CREATE_REVIEW_SAMPLE.replace(
        "CREATE TABLE IF NOT EXISTS review_sample",
        "CREATE TABLE review_sample_new",
    )
)

# v11 row remap: re-derive ``stratum`` from the stored p1 k-value under the
# amended k-rule (kept <=> k >= 2). A NULL k is impossible per the schema
# (every non-incomplete row carries k in 0..5) but is skipped defensively.
_REVIEW_SAMPLE_REMAP_INSERT = """
INSERT INTO review_sample_new (paper_id, stratum, k, prompt_id, draw_seed, drawn_at)
SELECT paper_id,
       CASE
           WHEN k >= 2 THEN 'kept'
           WHEN k = 1 THEN 'boundary_k1'
           WHEN k = 0 THEN 'out_of_scope'
       END,
       k,
       prompt_id,
       draw_seed,
       drawn_at
FROM review_sample
WHERE k IS NOT NULL
"""

CREATE_REVIEW_SAMPLE_LABELS = """
CREATE TABLE IF NOT EXISTS review_sample_labels (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    paper_id INTEGER NOT NULL,
    annotator_id TEXT NOT NULL,
    label TEXT NOT NULL
        CHECK (label IN ('in-scope', 'out-of-scope', 'hybrid')),
    rationale TEXT,
    created_at TEXT NOT NULL DEFAULT current_timestamp,
    UNIQUE (paper_id, annotator_id),
    FOREIGN KEY (paper_id) REFERENCES review_sample(paper_id) ON DELETE CASCADE
);
"""

CREATE_REVIEW_SAMPLE_CONSENSUS = """
CREATE TABLE IF NOT EXISTS review_sample_consensus (
    paper_id INTEGER NOT NULL PRIMARY KEY,
    consensus_label TEXT NOT NULL
        CHECK (consensus_label IN ('in-scope', 'out-of-scope', 'hybrid', 'disagree')),
    n_annotators INTEGER NOT NULL,
    n_agree INTEGER NOT NULL,
    method TEXT,
    notes TEXT,
    created_at TEXT NOT NULL DEFAULT current_timestamp,
    FOREIGN KEY (paper_id) REFERENCES review_sample(paper_id) ON DELETE CASCADE
);
"""

# Add to SCHEMA_STATEMENTS
SCHEMA_STATEMENTS.append(CREATE_REVIEW_SAMPLE)
SCHEMA_STATEMENTS.append(CREATE_REVIEW_SAMPLE_LABELS)
SCHEMA_STATEMENTS.append(CREATE_REVIEW_SAMPLE_CONSENSUS)


@register_migration(10, "add_review_sample_tables")
def _migration_10_add_review_sample_tables(conn: sqlite3.Connection) -> None:
    """Create the stratified human-review sample tables (schema v10).

    ``review_sample`` is the RQ0 reference-standard sample: one row per drawn
    paper, tagged with the consensus stratum it was drawn from
    (``kept`` / ``boundary_k2`` / ``out_of_scope``), the p1 ensemble k-value
    (in-scope + hybrid votes, NULL for non-kept strata), the consensus prompt
    the strata were defined at, and the RNG seed of the SRS draw
    (reproducibility). The draw itself happens in the draw script (later step);
    this migration only creates the schema.

    ``review_sample_labels`` stores the raw per-annotator human labels
    (``in-scope`` / ``out-of-scope`` / ``hybrid``), mirroring the gold
    ``ground_truth`` convention; agreement statistics are computed on these raw
    labels, never on the resolved label.

    ``review_sample_consensus`` mirrors ``ground_truth_consensus`` semantics
    (unanimous / majority / disagree, see ``src/eval_store._compute_consensus``)
    but is populated by a separate Step-3 ingest function, not by this
    migration.

    Idempotent: uses CREATE TABLE IF NOT EXISTS so re-applying migrations over
    an already-migrated database (or a fresh schema that already lists the
    tables in SCHEMA_STATEMENTS) is a no-op.
    """
    conn.execute(CREATE_REVIEW_SAMPLE)
    conn.execute(CREATE_REVIEW_SAMPLE_LABELS)
    conn.execute(CREATE_REVIEW_SAMPLE_CONSENSUS)


@register_migration(11, "widen_review_sample_strata")
def _migration_11_widen_review_sample_strata(conn: sqlite3.Connection) -> None:
    """Widen ``review_sample.stratum`` to the amended k-rule strata (schema v11).

    The Decision-15 k-rule was amended (2026-12-16) so a paper is kept when
    ``k >= 2`` (was ``k >= 3``). The strata the review sample is drawn from are
    re-baselined accordingly: ``kept`` now covers ``k >= 2``, the new boundary
    is ``k = 1`` (``boundary_k1``), and ``out_of_scope`` is ``k = 0``. The v10
    CHECK only allowed ``('kept', 'boundary_k2', 'out_of_scope')``.

    SQLite cannot ALTER a CHECK constraint, so the table is rebuilt: create
    ``review_sample_new`` with the identical column list/order, PK, and FK but
    the widened CHECK (``'kept'`` / ``'boundary_k1'`` / ``'out_of_scope'``),
    copy every row re-deriving ``stratum`` from the stored k-value (``k >= 2``
    -> ``kept``, ``k = 1`` -> ``boundary_k1``, ``k = 0`` -> ``out_of_scope``;
    a NULL k — impossible per the schema — is skipped and counted), drop the
    old table, and rename the new one back to ``review_sample``. Any index that
    existed on the old table is re-created on the new one (the current schema
    has none). The ``review_sample_labels`` / ``review_sample_consensus``
    tables are untouched: their FKs target ``review_sample(paper_id)``, which
    survives the rename.

    Idempotent: the rebuild runs only when the stored DDL still carries the
    old ``boundary_k2`` constraint, so re-applying over an already-widened
    table is a no-op (and the applier skips already-recorded versions).
    """
    if not table_exists(conn, "review_sample"):
        # Fresh databases already get the widened table from create_schema
        # (CREATE_REVIEW_SAMPLE carries the widened CHECK); nothing to do.
        return
    sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='table' AND name='review_sample'"
    ).fetchone()[0]
    if "boundary_k2" not in sql:
        # Already widened (or never built on the v10 CHECK); no-op.
        return

    # Re-create any index that existed on the old table (none in the current
    # schema, but keep the rebuild faithful if one is ever added).
    old_indexes = conn.execute(
        "SELECT name, sql FROM sqlite_master "
        "WHERE type='index' AND tbl_name='review_sample' AND sql IS NOT NULL"
    ).fetchall()

    conn.execute(_CREATE_REVIEW_SAMPLE_WIDENED)
    conn.execute(_REVIEW_SAMPLE_REMAP_INSERT)

    skipped = conn.execute(
        "SELECT COUNT(*) FROM review_sample WHERE k IS NULL"
    ).fetchone()[0]
    if skipped:
        print(
            f"[migration v11] skipped {skipped} review_sample row(s) with NULL k"
        )

    conn.execute("DROP TABLE review_sample")
    conn.execute("ALTER TABLE review_sample_new RENAME TO review_sample")

    # After the drop + rename, the (rebuilt) table is named ``review_sample``
    # again, so the original index DDL (which references ``review_sample``)
    # re-creates each index on the rebuilt table unchanged.
    for name, index_sql in old_indexes:
        conn.execute(index_sql)
    conn.commit()

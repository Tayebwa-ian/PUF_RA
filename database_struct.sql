-- =====================================================================
-- PUF Research Pipeline — SQLite Schema (v8)
-- =====================================================================
-- Generated from src/db_schema.SCHEMA_STATEMENTS — that list is the
-- single source of truth for the DDL. Do not hand-edit this file.
--
-- Tables: sources, queries, papers, paper_queries, paper_sources, snowball_edges, reference_lists, snowball_runs,
--         relevance_evals, runs, decisions, ground_truth, ground_truth_consensus, eval_runs, evals, llm_judge,
--         schema_migrations, analysis_runs, paper_embeddings, topic_embeddings
-- =====================================================================

-- sources
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    description TEXT
);

-- queries
CREATE TABLE IF NOT EXISTS queries (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL DEFAULT current_timestamp,
    platform TEXT NOT NULL,
    query_text TEXT NOT NULL
);

-- papers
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

-- paper_queries
CREATE TABLE IF NOT EXISTS paper_queries (
    paper_id INTEGER NOT NULL,
    query_id INTEGER NOT NULL,
    PRIMARY KEY (paper_id, query_id),
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE,
    FOREIGN KEY (query_id) REFERENCES queries(id) ON DELETE CASCADE
);

-- paper_sources
CREATE TABLE IF NOT EXISTS paper_sources (
    paper_id INTEGER NOT NULL,
    source_id INTEGER NOT NULL,
    PRIMARY KEY (paper_id, source_id),
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE,
    FOREIGN KEY (source_id) REFERENCES sources(id) ON DELETE CASCADE
);

-- snowball_edges
CREATE TABLE IF NOT EXISTS snowball_edges (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    child_paper_id INTEGER NOT NULL,
    parent_paper_id INTEGER NOT NULL,
    depth INTEGER NOT NULL DEFAULT 1,
    discovered_at TEXT NOT NULL DEFAULT current_timestamp,
    FOREIGN KEY (child_paper_id) REFERENCES papers(id) ON DELETE CASCADE,
    FOREIGN KEY (parent_paper_id) REFERENCES papers(id) ON DELETE CASCADE
);

-- reference_lists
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

-- uq_reference_lists
CREATE UNIQUE INDEX IF NOT EXISTS uq_reference_lists
    ON reference_lists (
        parent_paper_id, direction,
        COALESCE(ref_doi, ''), COALESCE(ref_unstructured, '')
    );

-- snowball_runs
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

-- relevance_evals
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

-- runs
CREATE TABLE IF NOT EXISTS runs (
    id INTEGER NOT NULL PRIMARY KEY AUTOINCREMENT,
    run_at TEXT NOT NULL DEFAULT current_timestamp,
    model TEXT NOT NULL,
    prompt_text TEXT NOT NULL,
    misc TEXT NOT NULL
);

-- decisions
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

-- ground_truth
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

-- ground_truth_consensus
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

-- eval_runs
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

-- evals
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

-- llm_judge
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

-- schema_migrations
CREATE TABLE IF NOT EXISTS schema_migrations (
    version INTEGER NOT NULL PRIMARY KEY,
    name TEXT NOT NULL,
    applied_at TEXT NOT NULL DEFAULT current_timestamp
);

-- analysis_runs
CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    generated_at TEXT NOT NULL DEFAULT current_timestamp,
    result_json TEXT NOT NULL
);

-- paper_embeddings
CREATE TABLE IF NOT EXISTS paper_embeddings (
    paper_id INTEGER NOT NULL,
    model_name TEXT NOT NULL,
    embedding_vector TEXT NOT NULL,
    computed_at TEXT NOT NULL DEFAULT current_timestamp,
    PRIMARY KEY (paper_id, model_name),
    FOREIGN KEY (paper_id) REFERENCES papers(id) ON DELETE CASCADE
);

-- topic_embeddings
CREATE TABLE IF NOT EXISTS topic_embeddings (
    id INTEGER PRIMARY KEY,
    topic_id TEXT NOT NULL,
    topic_text TEXT NOT NULL,
    model_name TEXT NOT NULL,
    embedding_vector TEXT NOT NULL,
    computed_at TEXT NOT NULL,
    UNIQUE(topic_id, model_name)
);


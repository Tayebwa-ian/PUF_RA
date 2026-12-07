# Prewritten SQL Statements for Analyst Agent

This file is the single home for analyst SQL. Every statement here is
read-only, tested against `results.db`, and served verbatim by the MCP tool
`get_prewritten_sql` (function `get_prewritten_sql_statements` in
`src/mcp_server.py`). Statements are grouped for corpus, snowball, eval-run,
gold, embedding, and provenance analysis.

**Kept-positive convention (used throughout):** KEPT = `decision`/`relevance_class` in ('in-scope','hybrid'); EXCLUDED = 'out-of-scope'. Gold = `ground_truth_consensus.consensus_label` ('disagree' rows are excluded from gold metrics).

## 1. Corpus by Source

**Purpose**: How many distinct papers came from each source?

```sql
SELECT s.name AS source, COUNT(DISTINCT ps.paper_id) AS n_papers
FROM sources s
JOIN paper_sources ps ON ps.source_id = s.id
GROUP BY s.name
ORDER BY n_papers DESC;
```

**Expected Output**: One row per source (5 rows) with distinct paper counts, ordered descending. Top: snowball 2801, then query1:ACM 1000, query2:IEEE 756, query2:ACM 609, query1:IEEE 418.

## 2. Corpus by Year

**Purpose**: What is the publication-year spread of the corpus?

```sql
SELECT year, COUNT(*) AS n_papers
FROM papers
WHERE year > 0
GROUP BY year
ORDER BY year;
```

**Expected Output**: One row per publication year (65 rows), ordered by year ascending; earliest 1854, excluding papers with year 0/unknown.

## 3. Relevance Distribution (run-14 hybrid snapshot)

**Purpose**: What is the 3-class relevance split across the whole corpus?

`papers.relevance_*` is the canonical run-14 (hybrid, t=0.19) snapshot.

```sql
SELECT COALESCE(relevance_class, 'unlabeled') AS relevance_class,
       COUNT(*) AS n_papers
FROM papers
GROUP BY relevance_class
ORDER BY n_papers DESC;
```

**Expected Output**: One row per relevance class (3 rows), ordered descending: out-of-scope 4124, in-scope 757, hybrid 111.

## 4. Corpus by Method Category

**Purpose**: How many distinct papers were found by snowball vs. database query?

```sql
SELECT
    CASE
        WHEN lower(s.name) LIKE '%snowball%' THEN 'snowball'
        WHEN lower(s.name) LIKE 'query%'
          OR lower(s.name) IN ('acm', 'ieee', 'springer', 'semantic scholar')
        THEN 'database_query'
        ELSE 'other'
    END AS category,
    COUNT(DISTINCT ps.paper_id) AS n_papers
FROM sources s
JOIN paper_sources ps ON ps.source_id = s.id
GROUP BY category
ORDER BY n_papers DESC;
```

**Expected Output**: One row per discovery-method category (2 rows): snowball 2801, database_query 2198 (note: papers found by both are counted in each category, so totals exceed 4992).

## 5. Corpus Multi-Method Overlap

**Purpose**: How many papers were found by more than one source?

```sql
SELECT COUNT(*) AS n
FROM (
    SELECT paper_id
    FROM paper_sources
    GROUP BY paper_id
    HAVING COUNT(DISTINCT source_id) > 1
);
```

**Expected Output**: Single integer (1 row) — the number of papers found by multiple methods (577).

## 6. Snowball Status Counts

**Purpose**: How are reference-list rows distributed across resolution status?

```sql
SELECT status, COUNT(*) AS n
FROM reference_lists
GROUP BY status
ORDER BY n DESC;
```

**Expected Output**: One row per status (5 rows), ordered descending: resolved 2993, unresolved_no_doi 1405, pending 232, unresolved_title_failed 51, fetch_error 24.

## 7. Snowball Edges + Discovered

**Purpose**: How large is the snowball graph (edges) and how many distinct child papers did it discover?

### Edges

```sql
SELECT COUNT(*) AS n FROM snowball_edges;
```

### Discovered

```sql
SELECT COUNT(DISTINCT child_paper_id) AS n FROM snowball_edges;
```

**Expected Output**: Edges block: single integer — total parent-child edges (2952). Discovered block: single integer — distinct child papers discovered (2867).

## 8. Eval Runs Index

**Purpose**: Which eval runs exist, with their method/model/prompt provenance?

```sql
SELECT id, method, model, prompt_id, run_index, base_url, created_at
FROM eval_runs
ORDER BY id;
```

**Expected Output**: 9 rows — the 9 remaining runs: ids 5-8 = LLM (gemma4-31b-it & qwen38-27b × prompts p1 & p4, run_index 1), ids 12-14 = lexical baselines (keyword, bm25, hybrid, run_index 5), ids 15-16 = embedding (run 15 = superseded t=0.13 provenance run, run_index 5; run 16 = canonical t=0.12 run, run_index 6). LLM rows carry a base_url; baseline rows have base_url NULL.

## 9. Per-Run Decision Tallies

**Purpose**: How many papers did each run decide as in-scope / out-of-scope / hybrid / kept (KEPT = in-scope ∪ hybrid)?

These tallies reproduce the per-run distribution numbers in `docs/runs_summary.md`, so this SQL is the reproducible path to those figures.

```sql
SELECT e.run_id, r.method,
       SUM(e.decision='in-scope') AS n_in,
       SUM(e.decision='out-of-scope') AS n_out,
       SUM(e.decision='hybrid') AS n_hybrid,
       SUM(e.decision IN ('in-scope','hybrid')) AS n_kept,
       COUNT(*) AS n_evals
FROM evals e JOIN eval_runs r ON r.id=e.run_id
GROUP BY e.run_id, r.method ORDER BY e.run_id;
```

**Expected Output**: 9 rows, one per run; `n_evals` = 4992 each. Baseline kept totals: keyword 735, bm25 962, hybrid 868, embedding 4194 (run 15, superseded) / 4256 (run 16, canonical). LLM runs keep far fewer (kept 61/65/46/44).

## 10. Per-Run Gold 3-Class Confusion

**Purpose**: For each run, what is the 3×3 confusion of predicted decision vs. gold consensus label over the gold papers?

```sql
SELECT e.run_id, c.consensus_label AS gold, e.decision AS pred, COUNT(*) AS n
FROM evals e JOIN ground_truth_consensus c ON c.paper_id=e.paper_id
WHERE c.consensus_label != 'disagree'
GROUP BY e.run_id, c.consensus_label, e.decision
ORDER BY e.run_id, c.consensus_label, e.decision;
```

**Expected Output**: Per-run 3×3 confusion over the 50 gold papers (55 non-empty cells total across the 9 runs; runs 15 and 16 have identical gold cells). Rows are (run_id, gold, pred, n); a run's gold-kept cells sum to 31 (16 in-scope + 15 hybrid) and gold out-of-scope to 19.

## 11. Per-Run Kept-Binary 2×2 (P/R/F1)

**Purpose**: For each run, what is the kept-binary (KEPT vs. EXCLUDED) 2×2 and derived precision/recall against gold?

This reproduces the kept-binary metrics in `docs/runs_summary.md`, so this SQL is the reproducible path to those numbers. Recall is computed as `tp / NULLIF(tp + fn, 0)` (equivalent to the standard kept-recall because gold-kept = tp + fn here).

```sql
SELECT e.run_id,
  SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) AS tp,
  SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label = 'out-of-scope' THEN 1 ELSE 0 END) AS fp,
  SUM(CASE WHEN e.decision = 'out-of-scope' AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) AS fn,
  SUM(CASE WHEN e.decision = 'out-of-scope' AND c.consensus_label = 'out-of-scope' THEN 1 ELSE 0 END) AS tn,
  ROUND(1.0*SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) /
        NULLIF(SUM(e.decision IN ('in-scope','hybrid')),0), 4) AS precision,
  ROUND(1.0*SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) /
        NULLIF(SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) +
               SUM(CASE WHEN e.decision = 'out-of-scope' AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END),0), 4) AS recall
FROM evals e JOIN ground_truth_consensus c ON c.paper_id=e.paper_id
WHERE c.consensus_label != 'disagree'
GROUP BY e.run_id ORDER BY e.run_id;
```

**Expected Output**: 9 rows (run_id, tp, fp, fn, tn, precision, recall). Baseline runs (12-16) all show tp=31, fp=2, fn=0, tn=17 → kept-precision 31/33 = 0.9394, kept-recall 31/31 = 1.0000. LLM runs (5-8) trade recall for precision (e.g. run 5: precision 0.963, recall 0.8387).

## 12. Kept Funnel

**Purpose**: For each run, how many kept papers across the whole corpus, and how many of the gold-kept papers did it keep?

```sql
SELECT e.run_id,
  SUM(e.decision IN ('in-scope','hybrid')) AS kept,
  SUM(CASE WHEN c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) AS gold_kept,
  SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) AS tp
FROM evals e LEFT JOIN ground_truth_consensus c ON c.paper_id=e.paper_id
GROUP BY e.run_id ORDER BY e.run_id;
```

**Expected Output**: 9 rows (run_id, kept, gold_kept, tp). `kept` is the whole-corpus kept count (matches #9 n_kept: 735/962/868/4194 (run 15) / 4256 (run 16) for the baselines, 61/65/46/44 for LLM); `gold_kept` = 31 every row (the 31 gold-kept papers, LEFT JOIN keeps non-gold rows with c NULL); `tp` = gold overlap (31 for all five baseline runs, 26/26/24/25 for LLM).

## 13. Cross-Run Pairwise Kept Agreement

**Purpose**: For each pair of runs, what fraction of the 4992 papers agree on kept-vs-excluded?

```sql
SELECT a.run_id AS run_a, b.run_id AS run_b,
  SUM(CASE WHEN (a.decision IN ('in-scope','hybrid')) = (b.decision IN ('in-scope','hybrid')) THEN 1 ELSE 0 END) AS agree,
  COUNT(*) AS n,
  ROUND(1.0*SUM(CASE WHEN (a.decision IN ('in-scope','hybrid')) = (b.decision IN ('in-scope','hybrid')) THEN 1 ELSE 0 END)/COUNT(*), 4) AS agreement
FROM evals a JOIN evals b ON a.paper_id=b.paper_id
WHERE a.run_id < b.run_id
GROUP BY a.run_id, b.run_id ORDER BY 1,2;
```

**Expected Output**: 36 rows (9 choose 2 pairs), `n` = 4992 each. Baseline-vs-baseline pairs agree ~0.95-0.98 (13↔14 = 0.9812); LLM-vs-LLM pairs ~0.996-0.999; LLM-vs-embedding pairs agree lowest (~0.156-0.171, since the embedding runs keep 4194/4256 papers); lexical-vs-embedding ~0.29-0.35; the two embedding runs agree with each other at 15↔16 = 0.9876 (only 62 kept-decision flips between them).

## 14. Gold Consensus Label Distribution

**Purpose**: What is the gold 3-class distribution over the consensus papers?

```sql
SELECT consensus_label, COUNT(*) AS n_papers
FROM ground_truth_consensus
GROUP BY consensus_label;
```

**Expected Output**: One row per consensus label (3 rows, no 'disagree' present in the current gold): in-scope 16, out-of-scope 19, hybrid 15 (50 total; kept-positives = 16+15 = 31).

## 15. Inter-Rater Annotator x Gold x Pred

**Purpose**: How did each annotator's labels align with the consensus gold (basis for Cohen's κ)?

```sql
SELECT g.annotator_id, c.consensus_label AS gold, g.label AS pred, COUNT(*) AS n
FROM ground_truth g JOIN ground_truth_consensus c ON c.paper_id=g.paper_id
WHERE c.consensus_label != 'disagree'
GROUP BY g.annotator_id, c.consensus_label, g.label ORDER BY 1,2,3;
```

**Expected Output**: Per-annotator 3×3 vs. gold (7 non-empty rows total). Annotator A agrees on all 50 (16/19/15 diagonal); annotator B has 2 out-of-scope→hybrid disagreements (17/2 split), which is the source of the 0.94 inter-rater κ.

## 16. Consensus Resolution Method

**Purpose**: How many consensus labels were unanimous vs. manually resolved?

```sql
SELECT method, COUNT(*) AS n FROM ground_truth_consensus GROUP BY method ORDER BY n DESC;
```

**Expected Output**: One row per resolution method (2 rows): unanimous 48, resolved 2 (50 total).

## 17. Embedding Cache Coverage

**Purpose**: How many paper embeddings are cached per model, and is the topic vector present?

### Paper Embeddings by Model

```sql
SELECT model_name, COUNT(*) AS n FROM paper_embeddings GROUP BY model_name;
```

### Topic Embedding

```sql
SELECT topic_id, model_name, LENGTH(embedding_vector) AS vec_json_len, computed_at
FROM topic_embeddings;
```

**Expected Output**: Paper block: 1 row — octen-embedding-8b with 4992 cached embeddings (one per corpus paper). Topic block: 1 row — topic_id 'puf_physical_attack', octen-embedding-8b, with the JSON vector length and computed_at timestamp.

## 18. Provenance & Counts

**Purpose**: What are the authoritative row counts per core table and the applied schema migrations?

### Table Counts

```sql
SELECT 'papers' AS tbl, COUNT(*) AS n FROM papers
UNION ALL SELECT 'evals', COUNT(*) FROM evals
UNION ALL SELECT 'eval_runs', COUNT(*) FROM eval_runs
UNION ALL SELECT 'ground_truth', COUNT(*) FROM ground_truth
UNION ALL SELECT 'ground_truth_consensus', COUNT(*) FROM ground_truth_consensus;
```

### Schema Migrations

```sql
SELECT version, name FROM schema_migrations ORDER BY version;
```

**Expected Output**: Counts block (5 rows): papers 4992, evals 44928, eval_runs 9, ground_truth 100 (2 annotators × 50), ground_truth_consensus 50. Migrations block: 8 rows, versions 1..8 (notes column → reference_lists/runs/pdf → reference status → relevance_class → analysis_runs → paper_embeddings → evals call provenance → topic_embeddings).

# Prewritten SQL Statements for Analyst Agent

This file is the single home for analyst SQL. Every statement here is
read-only, tested against `results.db`, and served verbatim by the MCP tool
`get_prewritten_sql` (function `get_prewritten_sql_statements` in
`src/mcp_server.py`). Statements are grouped for corpus, snowball, eval-run,
gold, embedding, provenance, and LLM cross-model & per-prompt analysis.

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

**Expected Output**: 15 rows — all 15 runs: ids 5-8 = LLM (gemma4-31b-it & qwen38-27b × prompts p1 & p4, run_index 1), ids 12-14 = lexical baselines (keyword, bm25, hybrid, run_index 5), ids 15-16 = embedding (run 15 = superseded t=0.13 provenance run, run_index 5; run 16 = canonical t=0.12 run, run_index 6), ids 17-22 = LLM (gemma4-31b-it & qwen38-27b × prompts p2, p3, p5, run_index 1). LLM rows carry a base_url; baseline rows have base_url NULL.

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

**Expected Output**: 15 rows, one per run; `n_evals` = 4992 each. Baseline kept totals: keyword 735, bm25 962, hybrid 868, embedding 4194 (run 15, superseded) / 4256 (run 16, canonical). LLM runs keep far fewer (kept 61/65/46/44 for runs 5–8, 66/47/62/59/46/46 for runs 17–22).

## 10. Per-Run Gold 3-Class Confusion

**Purpose**: For each run, what is the 3×3 confusion of predicted decision vs. gold consensus label over the gold papers?

```sql
SELECT e.run_id, c.consensus_label AS gold, e.decision AS pred, COUNT(*) AS n
FROM evals e JOIN ground_truth_consensus c ON c.paper_id=e.paper_id
WHERE c.consensus_label != 'disagree'
GROUP BY e.run_id, c.consensus_label, e.decision
ORDER BY e.run_id, c.consensus_label, e.decision;
```

**Expected Output**: Per-run 3×3 confusion over the 50 gold papers (94 non-empty cells total across the 15 runs; the five baseline runs 12–16 have identical gold cells, and among LLM runs 5/6/17/20 are identical and 8/18/21 are identical). Rows are (run_id, gold, pred, n); a run's gold-kept cells sum to 31 (16 in-scope + 15 hybrid) and gold out-of-scope to 19.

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

**Expected Output**: 15 rows (run_id, tp, fp, fn, tn, precision, recall). Baseline runs (12-16) all show tp=31, fp=2, fn=0, tn=17 → kept-precision 31/33 = 0.9394, kept-recall 31/31 = 1.0000. LLM runs (5-8, 17-22) trade recall for precision (e.g. run 5: precision 0.963, recall 0.8387; run 7: 0.960 / 0.7742).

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

**Expected Output**: 15 rows (run_id, kept, gold_kept, tp). `kept` is the whole-corpus kept count (matches #9 n_kept: 735/962/868/4194 (run 15) / 4256 (run 16) for the baselines, 61/65/46/44 (runs 5–8) / 66/47/62/59/46/46 (runs 17–22) for LLM); `gold_kept` = 31 every row (the 31 gold-kept papers, LEFT JOIN keeps non-gold rows with c NULL); `tp` = gold overlap (31 for all five baseline runs, 26/26/24/25 (runs 5–8) / 26/25/26/26/25/25 (runs 17–22) for LLM).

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

**Expected Output**: 105 rows (15 choose 2 pairs), `n` = 4992 each. Baseline-vs-baseline pairs agree ~0.95-0.98 (12↔13 = 0.9525, 13↔14 = 0.9812); LLM-vs-LLM pairs 0.9956-0.9998; LLM-vs-embedding pairs agree lowest (~0.156-0.171, since the embedding runs keep 4194/4256 papers); lexical-vs-embedding ~0.295-0.352; the two embedding runs agree with each other at 15↔16 = 0.9876 (only 62 kept-decision flips between them). LLM-vs-lexical pairs sit mid-range (~0.815-0.862).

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

**Expected Output**: Counts block (5 rows): papers 4992, evals 74880, eval_runs 15, ground_truth 100 (2 annotators × 50), ground_truth_consensus 50. Migrations block: 8 rows, versions 1..8 (notes column → reference_lists/runs/pdf → reference status → relevance_class → analysis_runs → paper_embeddings → evals call provenance → topic_embeddings).

## 19. Cross-Model Per-Paper 3-Class Disagreement

**Purpose**: Which papers do the two LLM models' 5-prompt majority labels classify into different 3-class labels?

The per-model majority is each paper's 3-class label across the model's 5 prompt runs (ties are impossible with 5 runs); kept flag = majority in ('in-scope','hybrid').

```sql
WITH llm_decisions AS (
    SELECT r.model, e.paper_id, e.decision
    FROM evals e
    JOIN eval_runs r ON r.id = e.run_id
    WHERE r.method = 'llm' AND r.run_index = 1
),
label_counts AS (
    SELECT model, paper_id, decision, COUNT(*) AS n
    FROM llm_decisions
    GROUP BY model, paper_id, decision
),
majority AS (
    SELECT lc.model, lc.paper_id, lc.decision AS majority_label, lc.n AS n_major
    FROM label_counts lc
    WHERE lc.n = (SELECT MAX(lc2.n) FROM label_counts lc2
                  WHERE lc2.model = lc.model AND lc2.paper_id = lc.paper_id)
)
SELECT g.paper_id AS paper_id,
       g.majority_label AS gemma_majority,
       q.majority_label AS qwen_majority,
       (g.majority_label IN ('in-scope','hybrid')) AS gemma_kept,
       (q.majority_label IN ('in-scope','hybrid')) AS qwen_kept
FROM majority g
JOIN majority q ON q.paper_id = g.paper_id AND q.model = 'qwen38-27b'
WHERE g.model = 'gemma4-31b-it'
  AND g.majority_label <> q.majority_label
ORDER BY g.paper_id;
```

**Expected Output**: 19 rows (paper_id, gemma_majority, qwen_majority, gemma_kept, qwen_kept), ordered by paper_id: 23, 172, 1063, 1073, 1091, 1123, 1135, 1155, 1333, 1336, 1498, 1663, 1739, 1882, 1959, 2021, 2104, 2111, 2156. Transition split: gemma in-scope → qwen out-of-scope (12: 23, 1063, 1073, 1123, 1155, 1333, 1336, 1498, 1663, 1882, 2021, 2111), gemma hybrid → qwen out-of-scope (3: 172, 1739, 2104), gemma hybrid → qwen in-scope (2: 1091, 1135), gemma in-scope → qwen hybrid (2: 1959, 2156).

## 20. Cross-Model Kept-Status Flips

**Purpose**: Which papers flip KEPT status between the two models' 5-prompt majority labels?

Same majority CTE as #19.

```sql
WITH llm_decisions AS (
    SELECT r.model, e.paper_id, e.decision
    FROM evals e
    JOIN eval_runs r ON r.id = e.run_id
    WHERE r.method = 'llm' AND r.run_index = 1
),
label_counts AS (
    SELECT model, paper_id, decision, COUNT(*) AS n
    FROM llm_decisions
    GROUP BY model, paper_id, decision
),
majority AS (
    SELECT lc.model, lc.paper_id, lc.decision AS majority_label, lc.n AS n_major
    FROM label_counts lc
    WHERE lc.n = (SELECT MAX(lc2.n) FROM label_counts lc2
                  WHERE lc2.model = lc.model AND lc2.paper_id = lc.paper_id)
)
SELECT g.paper_id AS paper_id,
       g.majority_label AS gemma_majority,
       q.majority_label AS qwen_majority,
       (g.majority_label IN ('in-scope','hybrid')) AS gemma_kept,
       (q.majority_label IN ('in-scope','hybrid')) AS qwen_kept,
       CASE
         WHEN g.majority_label IN ('in-scope','hybrid') AND q.majority_label = 'out-of-scope'
           THEN 'gemma-kept/qwen-excluded'
         ELSE 'qwen-kept/gemma-excluded'
       END AS flip_direction
FROM majority g
JOIN majority q ON q.paper_id = g.paper_id AND q.model = 'qwen38-27b'
WHERE g.model = 'gemma4-31b-it'
  AND (g.majority_label IN ('in-scope','hybrid')) <> (q.majority_label IN ('in-scope','hybrid'))
ORDER BY g.paper_id;
```

**Expected Output**: 15 rows, all with flip_direction = 'gemma-kept/qwen-excluded' (gemma_kept=1, qwen_kept=0), ordered by paper_id: 23, 172, 1063, 1073, 1123, 1155, 1333, 1336, 1498, 1663, 1739, 1882, 2021, 2104, 2111 — the 12 in-scope→out-of-scope plus the 3 hybrid→out-of-scope papers of #19; the four kept-vs-kept disagreements (1091, 1135, 1959, 2156) do not flip kept-status.

## 21. Cross-Model Majority 3x3 Confusion

**Purpose**: How often do the two models' per-paper majority labels agree, and in which off-diagonal cells?

Same majority CTE as #19; the 'total' row is the full 4,992-paper join.

```sql
WITH llm_decisions AS (
    SELECT r.model, e.paper_id, e.decision
    FROM evals e
    JOIN eval_runs r ON r.id = e.run_id
    WHERE r.method = 'llm' AND r.run_index = 1
),
label_counts AS (
    SELECT model, paper_id, decision, COUNT(*) AS n
    FROM llm_decisions
    GROUP BY model, paper_id, decision
),
majority AS (
    SELECT lc.model, lc.paper_id, lc.decision AS majority_label, lc.n AS n_major
    FROM label_counts lc
    WHERE lc.n = (SELECT MAX(lc2.n) FROM label_counts lc2
                  WHERE lc2.model = lc.model AND lc2.paper_id = lc.paper_id)
)
SELECT g.majority_label AS gemma_majority,
       q.majority_label AS qwen_majority,
       COUNT(*) AS n_papers
FROM majority g
JOIN majority q ON q.paper_id = g.paper_id AND q.model = 'qwen38-27b'
WHERE g.model = 'gemma4-31b-it'
GROUP BY g.majority_label, q.majority_label
UNION ALL
SELECT 'total', 'total', COUNT(*)
FROM majority g
JOIN majority q ON q.paper_id = g.paper_id AND q.model = 'qwen38-27b'
WHERE g.model = 'gemma4-31b-it'
ORDER BY gemma_majority, qwen_majority;
```

**Expected Output**: 7 cell rows + 1 'total' row. Diagonal (agreement): in-scope→in-scope 27, hybrid→hybrid 16, out-of-scope→out-of-scope 4930 → 4973/4992 agree (99.62%). Off-diagonal: in-scope→out-of-scope 12, in-scope→hybrid 2, hybrid→in-scope 2, hybrid→out-of-scope 3 (19 papers total — the #19 list). total row: 4992.

## 22. Per-Model Pooled Kept-Binary 2x2 (5-prompt aggregate, n=250)

**Purpose**: What is each model's pooled kept precision/recall/F1 across its 5 prompt runs (each gold paper counted 5 times)?

```sql
SELECT r.model AS model,
  SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) AS tp,
  SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label = 'out-of-scope' THEN 1 ELSE 0 END) AS fp,
  SUM(CASE WHEN e.decision = 'out-of-scope' AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) AS fn,
  SUM(CASE WHEN e.decision = 'out-of-scope' AND c.consensus_label = 'out-of-scope' THEN 1 ELSE 0 END) AS tn,
  ROUND(1.0*SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) /
        NULLIF(SUM(e.decision IN ('in-scope','hybrid')),0), 4) AS precision,
  ROUND(1.0*SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) /
        NULLIF(SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) +
               SUM(CASE WHEN e.decision = 'out-of-scope' AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END),0), 4) AS recall,
  ROUND(2.0*SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) /
        NULLIF(2.0*SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END) +
               SUM(CASE WHEN e.decision IN ('in-scope','hybrid') AND c.consensus_label = 'out-of-scope' THEN 1 ELSE 0 END) +
               SUM(CASE WHEN e.decision = 'out-of-scope' AND c.consensus_label IN ('in-scope','hybrid') THEN 1 ELSE 0 END),0), 4) AS f1
FROM evals e
JOIN eval_runs r ON r.id = e.run_id
JOIN ground_truth_consensus c ON c.paper_id = e.paper_id
WHERE r.method = 'llm' AND r.run_index = 1
  AND c.consensus_label != 'disagree'
GROUP BY r.model
ORDER BY r.model;
```

**Expected Output**: 2 rows (model, tp, fp, fn, tn, precision, recall, f1). gemma4-31b-it: 130/5/25/90 → precision 0.963, recall 0.8387, F1 0.8966. qwen38-27b: 124/5/31/90 → precision 0.9612, recall 0.8, F1 0.8732. n = 250 per model (50 gold papers × 5 prompt runs); the pooled cells are the sums of the per-run #11 rows.

## 23. Per-Model Majority 3-Class Confusion vs Gold

**Purpose**: What is each model's 5-prompt majority 3-class confusion against the 50-row gold, and its accuracy?

Same majority CTE as #19; the 'accuracy' row is the diagonal sum per model.

```sql
WITH llm_decisions AS (
    SELECT r.model, e.paper_id, e.decision
    FROM evals e
    JOIN eval_runs r ON r.id = e.run_id
    WHERE r.method = 'llm' AND r.run_index = 1
),
label_counts AS (
    SELECT model, paper_id, decision, COUNT(*) AS n
    FROM llm_decisions
    GROUP BY model, paper_id, decision
),
majority AS (
    SELECT lc.model, lc.paper_id, lc.decision AS majority_label, lc.n AS n_major
    FROM label_counts lc
    WHERE lc.n = (SELECT MAX(lc2.n) FROM label_counts lc2
                  WHERE lc2.model = lc.model AND lc2.paper_id = lc.paper_id)
)
SELECT m.model AS model,
       c.consensus_label AS gold_label,
       m.majority_label AS pred_label,
       COUNT(*) AS n_pairs
FROM majority m
JOIN ground_truth_consensus c ON c.paper_id = m.paper_id
WHERE c.consensus_label != 'disagree'
GROUP BY m.model, c.consensus_label, m.majority_label
UNION ALL
SELECT m.model, 'accuracy', 'correct',
       SUM(m.majority_label = c.consensus_label)
FROM majority m
JOIN ground_truth_consensus c ON c.paper_id = m.paper_id
WHERE c.consensus_label != 'disagree'
GROUP BY m.model
ORDER BY model, gold_label, pred_label;
```

**Expected Output**: 15 rows = 13 gold×pred rows + 2 'accuracy' rows. gemma4-31b-it: in-scope→in-scope 15, in-scope→out-of-scope 1, hybrid→hybrid 11, hybrid→out-of-scope 4, out-of-scope→out-of-scope 18, out-of-scope→hybrid 1; accuracy 44/50. qwen38-27b: in-scope→in-scope 14, in-scope→out-of-scope 2, hybrid→hybrid 10, hybrid→in-scope 1, hybrid→out-of-scope 4, out-of-scope→out-of-scope 18, out-of-scope→in-scope 1; accuracy 42/50.

## 24. Gold-Kept Papers Missed by >=1 LLM Run

**Purpose**: Which gold in-scope/hybrid papers did at least one LLM run call out-of-scope (false negatives), and in how many of the 10 runs?

The 10 LLM runs = both models × prompts p1-p5 (run ids 5-8, 17-22).

```sql
WITH gold_kept AS (
    SELECT paper_id FROM ground_truth_consensus
    WHERE consensus_label IN ('in-scope','hybrid')
),
misses AS (
    SELECT e.paper_id AS paper_id,
           COUNT(*) AS missed_runs,
           GROUP_CONCAT(e.run_id, ', ') AS missed_run_ids
    FROM evals e
    JOIN eval_runs r ON r.id = e.run_id
    JOIN gold_kept g ON g.paper_id = e.paper_id
    WHERE r.method = 'llm' AND r.run_index = 1
      AND e.decision = 'out-of-scope'
    GROUP BY e.paper_id
)
SELECT paper_id, missed_runs, missed_run_ids
FROM misses
WHERE missed_runs > 0
ORDER BY missed_runs DESC, paper_id;
```

**Expected Output**: 7 rows (paper_id, missed_runs, missed_run_ids), ordered by missed_runs DESC, paper_id: 89, 1044, 1053, 1117, 1659 each missed by all 10 LLM runs (runs 5-8, 17-22 — both models, every prompt); 1123 missed by 5 runs (qwen38-27b p1-p5: runs 7, 8, 18, 21, 22); 1004 missed by 1 run (qwen38-27b p1: run 7).

## 25. Gold Out-of-Scope False-Kept by >=1 LLM Run

**Purpose**: Which gold out-of-scope papers did at least one LLM run keep (false positives), and in how many of the 10 runs?

Mirror of #24 for gold out-of-scope papers with decision in ('in-scope','hybrid').

```sql
WITH gold_out AS (
    SELECT paper_id FROM ground_truth_consensus
    WHERE consensus_label = 'out-of-scope'
),
false_kept AS (
    SELECT e.paper_id AS paper_id,
           COUNT(*) AS false_kept_runs,
           GROUP_CONCAT(e.run_id, ', ') AS false_kept_run_ids
    FROM evals e
    JOIN eval_runs r ON r.id = e.run_id
    JOIN gold_out g ON g.paper_id = e.paper_id
    WHERE r.method = 'llm' AND r.run_index = 1
      AND e.decision IN ('in-scope','hybrid')
    GROUP BY e.paper_id
)
SELECT paper_id, false_kept_runs, false_kept_run_ids
FROM false_kept
WHERE false_kept_runs > 0
ORDER BY false_kept_runs DESC, paper_id;
```

**Expected Output**: 1 row (paper_id, false_kept_runs, false_kept_run_ids): paper 1135 kept by all 10 LLM runs (runs 5-8, 17-22). Per-run detail: gemma4-31b-it calls it hybrid in all 5 prompts (runs 5, 6, 17, 19, 20); qwen38-27b calls it in-scope in 4 prompts (runs 7, 8, 18, 21) and hybrid in 1 (run 22).

## 26. Per-Model Prompt-Stability Distribution

**Purpose**: How stable is each model's per-paper decision across its 5 prompts (distribution by 5/5, 4/5, 3/5 agreement with its own majority)?

Same majority CTE as #19; n_major is the count of the 5 runs matching the model's own majority label.

```sql
WITH llm_decisions AS (
    SELECT r.model, e.paper_id, e.decision
    FROM evals e
    JOIN eval_runs r ON r.id = e.run_id
    WHERE r.method = 'llm' AND r.run_index = 1
),
label_counts AS (
    SELECT model, paper_id, decision, COUNT(*) AS n
    FROM llm_decisions
    GROUP BY model, paper_id, decision
),
majority AS (
    SELECT lc.model, lc.paper_id, lc.decision AS majority_label, lc.n AS n_major
    FROM label_counts lc
    WHERE lc.n = (SELECT MAX(lc2.n) FROM label_counts lc2
                  WHERE lc2.model = lc.model AND lc2.paper_id = lc.paper_id)
)
SELECT s.model AS model,
       s.n_matching_prompts,
       s.n_papers,
       t.n_at_5,
       ROUND(1.0 * t.n_at_5 / t.total_papers, 4) AS fraction_at_5_of_5
FROM (
    SELECT model, n_major AS n_matching_prompts, COUNT(*) AS n_papers
    FROM majority
    GROUP BY model, n_major
) s
JOIN (
    SELECT model, COUNT(*) AS total_papers, SUM(n_major = 5) AS n_at_5
    FROM majority
    GROUP BY model
) t ON t.model = s.model
ORDER BY s.model, s.n_matching_prompts DESC;
```

**Expected Output**: 6 rows (model, n_matching_prompts, n_papers, n_at_5, fraction_at_5_of_5); n_papers and n_at_5 repeat the model's totals on each of its rows. gemma4-31b-it: 5/5 = 4974 papers, 4/5 = 13, 3/5 = 5; fraction at 5/5 = 4974/4992 = 0.9964. qwen38-27b: 5/5 = 4981, 4/5 = 6, 3/5 = 5; fraction at 5/5 = 4981/4992 = 0.9978. No paper has only 2/5 or 1/5 prompts matching its own majority (impossible with 5 runs and a unique majority). 27 papers are non-unanimous for at least one model; the 19 papers whose majority labels disagree between the models (#19) include 7 that are unanimous (5/5) for both models and 12 that are non-unanimous for at least one.

## 27. Consensus Distribution + k-Tally Per Prompt

**Purpose**: Decision-15 consensus class counts and the full k-tally (k=0..5, where k = in-scope + hybrid votes) per designated prompt, over the `llm_consensus` table.

```sql
SELECT prompt_id,
       SUM(consensus_label='kept') AS kept,
       SUM(consensus_label='out-of-scope') AS out_of_scope,
       SUM(consensus_label='incomplete') AS incomplete,
       SUM(k=0) AS k0, SUM(k=1) AS k1, SUM(k=2) AS k2,
       SUM(k=3) AS k3, SUM(k=4) AS k4, SUM(k=5) AS k5
FROM llm_consensus
GROUP BY prompt_id
ORDER BY prompt_id;
```

**Expected Output**: 5 rows (prompt_id, kept, out_of_scope, incomplete, k0, k1, k2, k3, k4, k5): p1 = 51, 4941, 0, 4808, 116, 17, 6, 7, 38; p2 = 51, 4941, 0, 4798, 122, 21, 4, 9, 38; p3 = 54, 4937, 1, 4869, 53, 15, 7, 1, 46; p4 = 49, 4943, 0, 4799, 132, 12, 4, 12, 33; p5 = 49, 4943, 0, 4864, 67, 12, 3, 8, 38. The single `incomplete` row is paper 4973 at p3 (llama-4-scout vote missing).

## 28. Per-Model Kept-Vote Counts Per Prompt

**Purpose**: Each rater's raw-vote counts per prompt over `llm_consensus_votes` — in-scope (`n_in`), hybrid (`n_hybrid`), kept = in-scope + hybrid (`n_kept`), and total votes. Basis for the per-model kept-rate (report §1, `docs/llm_consensus.md` §6).

```sql
SELECT prompt_id, model,
       SUM(vote='in-scope') AS n_in,
       SUM(vote='hybrid') AS n_hybrid,
       SUM(vote IN ('in-scope','hybrid')) AS n_kept,
       COUNT(*) AS n_votes
FROM llm_consensus_votes
GROUP BY prompt_id, model
ORDER BY prompt_id, model;
```

**Expected Output**: 25 rows (prompt_id, model, n_in, n_hybrid, n_kept, n_votes); models in alphabetical order (gemma4-31b-it, gpt-oss-120b, llama-4-scout, mistral-small-4, qwen38-27b). n_votes is 4992 everywhere except llama-4-scout at p3 = 4991 (missing paper 4973). Per-prompt kept counts — p1: gemma 40/21/61, gpt-oss 30/20/50, llama 145/25/170, mistral 37/22/59, qwen 28/18/46; p2: gemma 44/22/66, gpt-oss 33/20/53, llama 145/30/175, mistral 41/20/61, qwen 28/19/47; p3: gemma 39/23/62, gpt-oss 29/20/49, llama 67/33/100, mistral 55/26/81, qwen 29/17/46; p4: gemma 44/21/65, gpt-oss 29/19/48, llama 155/25/180, mistral 31/13/44, qwen 27/17/44; p5: gemma 37/22/59, gpt-oss 29/19/48, llama 92/23/115, mistral 38/16/54, qwen 27/19/46 (each n_in/n_hybrid/n_kept).

## 29. Pairwise Kept-vs-Out Discordant 2x2 (McNemar Input)

**Purpose**: Discordant kept-vs-out counts between **two rater models** on **one prompt** — the 2x2 input to the exact McNemar test. Parameterize by swapping `a.model` / `b.model` and `a.prompt_id`; the example below is `qwen38-27b` vs `gemma4-31b-it` on p1. n10 = a kept & b out-of-scope; n01 = a out-of-scope & b kept; concordant = same 3-class vote.

```sql
SELECT SUM(a.vote IN ('in-scope','hybrid') AND b.vote='out-of-scope') AS n10,
       SUM(a.vote='out-of-scope' AND b.vote IN ('in-scope','hybrid')) AS n01,
       SUM(a.vote=b.vote) AS concordant,
       COUNT(*) AS n_papers
FROM llm_consensus_votes a
JOIN llm_consensus_votes b
  ON b.paper_id=a.paper_id AND b.prompt_id=a.prompt_id
 AND b.model='gemma4-31b-it'
WHERE a.model='qwen38-27b' AND a.prompt_id='p1';
```

**Expected Output**: 1 row (n10, n01, concordant, n_papers) = 0, 15, 4975, 4992 (qwen38-27b vs gemma4-31b-it on p1: qwen keeps nothing gemma drops, and 15 papers where qwen drops but gemma keeps — the exact McNemar input for that pair, report §3).

## 30. Designated-Prompt (p1) Consensus vs Human Gold

**Purpose**: The 2x3 crosstab of the p1 consensus label against the human gold class over the 50 `ground_truth_consensus` papers — basis for the binary κ, recall, and precision (report §6, `docs/llm_consensus.md` §10).

```sql
SELECT c.consensus_label AS p1_consensus,
       g.consensus_label AS gold,
       COUNT(*) AS n
FROM llm_consensus c
JOIN ground_truth_consensus g ON g.paper_id=c.paper_id
WHERE c.prompt_id='p1'
GROUP BY c.consensus_label, g.consensus_label
ORDER BY c.consensus_label, g.consensus_label;
```

**Expected Output**: 6 rows (p1_consensus, gold, n): kept/in-scope 15, kept/hybrid 11, kept/out-of-scope 1, out-of-scope/in-scope 1, out-of-scope/hybrid 4, out-of-scope/out-of-scope 18. (Kept row total 27; out-of-scope row total 23; column totals 16/15/19; no incomplete row on the gold papers.)

**Historical (2026-12-16):** the gold is frozen to baseline threshold tuning only (Decision 21); this statement is retained for the provenance of the 2026-12-14 report, not for LLM validation.

## 31. Stable-Kept Across All 5 Prompts + Flip Papers

**Purpose**: (a) Papers kept under all 5 prompts (stable-kept); (b) papers whose consensus label flips — kept under 1-4 prompts (and out-of-scope under the rest). Both over `llm_consensus` grouped by paper (report §5, `docs/llm_consensus.md` §9).

```sql
-- (a) stable-kept: kept under all 5 prompts
SELECT paper_id FROM llm_consensus
GROUP BY paper_id
HAVING SUM(consensus_label='kept')=5
ORDER BY paper_id;

-- (b) flip papers: kept under 1-4 prompts
SELECT paper_id FROM llm_consensus
GROUP BY paper_id
HAVING SUM(consensus_label='kept') BETWEEN 1 AND 4
ORDER BY paper_id;
```

**Expected Output**: (a) 49 rows (stable-kept): 442, 454, 623, 691, 695, 779, 823, 839, 884, 1004, 1010, 1016, 1019, 1040, 1043, 1052, 1079, 1091, 1092, 1095, 1106, 1122, 1123, 1126, 1129, 1135, 1139, 1165, 1167, 1186, 1217, 1223, 1285, 1336, 1410, 1412, 1425, 1676, 1707, 1709, 1741, 1767, 1783, 1874, 1959, 1979, 2154, 2156, 2311. (b) exactly 6 rows (flip papers): 172, 1073, 1155, 1333, 1663, 2021.

## 32. Boundary Papers at the Designated Prompt (k in 2,3)

**Purpose**: The k-boundary papers at the designated prompt p1 — k=3 (kept-stratum oversample targets) and k=2 (out-stratum priority), the human-review allocation targets of Decision 15 items 6-7. k-order DESC so k=3 kept rows precede the k=2 out-of-scope rows (report §8, `docs/llm_consensus.md` §11-12).

```sql
SELECT paper_id, k, consensus_label
FROM llm_consensus
WHERE prompt_id='p1' AND k IN (2,3)
ORDER BY k DESC, paper_id;
```

**Expected Output**: 23 rows (paper_id, k, consensus_label) — 6 kept rows at k=3: 1123, 1155, 1336, 1663, 1767, 1959; then 17 out-of-scope rows at k=2: 23, 172, 834, 1041, 1073, 1177, 1253, 1333, 1658, 1735, 1780, 1911, 1942, 2021, 2064, 2104, 2153.

**Historical (2026-12-16):** under the amended k-rule (kept <=> k >= 2) the human-review boundary stratum is k=1; this statement documents the pre-amendment k in (2,3) boundary.

## 33. Collective Blind Spot — Gold-Kept Papers the p1 Consensus Calls Out-of-Scope

**Purpose**: The gold in-scope/hybrid (gold-kept) papers that the p1 consensus labels out-of-scope — the Decision-15 recall-failure / collective blind-spot list the stratified human review must target (report §6c, `docs/llm_consensus.md` §10).

```sql
SELECT c.paper_id, p.title, c.k, g.consensus_label AS gold_label
FROM llm_consensus c
JOIN ground_truth_consensus g ON g.paper_id=c.paper_id
JOIN papers p ON p.id=c.paper_id
WHERE c.prompt_id='p1' AND c.consensus_label='out-of-scope'
  AND g.consensus_label IN ('in-scope','hybrid')
ORDER BY c.paper_id;
```

**Expected Output**: 5 rows (paper_id, title, k, gold_label): 89 / "Re4PUF: A Reliable, Reconfigurable ReRAM-based PUF Resilient to DNN and Side Channel Attacks" / 0 / hybrid; 1044 / "Energy-{Efficient} and {Attacks} {Resilient} {PUF} {Design} {Exploiting} {VGSOT}-{MTJ}" / 0 / hybrid; 1053 / "Using {Unstable} {SRAM} {Bits} for {Physical} {Unclonable} {Function} {Applications} on {Off}-{The}-{Shelf} {SRAM}" / 1 / in-scope; 1117 / "A {Reconfigurable} {Arbiter} {MPUF} {With} {High} {Resistance} {Against} {Machine} {Learning} {Attack}" / 0 / hybrid; 1659 / "A {Novel} {PUF} {Architecture} {Against} {Non}-{Invasive} {Attacks}" / 0 / hybrid. (Paper 1053 is the only one with k>0; the other four are k=0 unanimous misses.)

**Historical (2026-12-16):** the gold is frozen to baseline threshold tuning only (Decision 21); this statement is retained for the provenance of the 2026-12-14 report, not for LLM validation.

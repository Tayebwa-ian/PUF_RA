# PUF_RA Baseline Evaluation Results and Analysis

## Executive Summary

This document presents the results of running the entire corpus (4992 papers) through the BM25/keywords and embeddings baseline methods, storing the results, performing comprehensive analysis, and generating insights and graphs. The analysis focuses on physical attacks on Physical Unclonable Functions (PUFs), with ML/modeling attacks explicitly out of scope.

## Data Quality and Filtering Decision

### Papers with Complete Metadata

Before running the analysis, the data quality of the papers table was assessed:

- **Total papers in database**: 4992
- **Papers with title, abstract, and doi**: 4139
- **Papers with missing title**: 157
- **Papers with missing abstract**: 530
- **Papers with missing doi**: 228

**Decision**: Only papers with DOI, title, and abstract were used for the embedding computation and analysis. This ensures that the embedding model has sufficient context to generate meaningful vector representations. Papers missing these fields were excluded from the embedding computation, as the title and abstract are the primary text components used for generating cosine similarity scores.

## Threshold Derivation Methodology

### Ground Truth Consensus

The ground truth consensus table contains 50 labeled papers with the following classes:
- `in-scope`: Physical attacks on PUFs (pure physical attack)
- `out-of-scope`: ML/modeling attacks or other non-physical attacks
- `hybrid`: Side-channel + ML attacks

The **post-correction** consensus distribution is 16 `in-scope` / 19 `out-of-scope` / 15 `hybrid` (papers 1135 and 1852 were recoded `hybrid` → `out-of-scope` on 2026-11-30; see `docs/inter_rater_agreement.md`).

### Selector: recall-primary F-β (β = 2), kept-positive mapping

The decision threshold is now derived with the **`recall_beta`** criterion — F-β with **β = 2.0**, i.e. recall is weighted four times more heavily than precision (F-β = (1+β²)·P·R / (β²·P + R)). This is a **recall-primary** choice: in a screening context the study prioritises *not missing* in-scope papers over maximising F1 or a Youden-style balanced cut-off. The binary positive class is **kept** = `in-scope` + `hybrid` (the papers the screen must keep) and the negative class is `out-of-scope`; `disagree` rows are skipped. A kept-gold paper predicted out-of-scope is a *miss*. `derive_threshold(conn, method, criterion="recall_beta", beta=2.0)` sweeps a 0.01-step grid covering `[0, 1]` **and** the observed score range against `ground_truth_consensus`.

> **Historical (superseded).** The earlier justification — Youden's J / max-F1 with the *0.62-style* embedding cut-off and positive = `in-scope` only — is **superseded** by the recall-primary kept-positive selector above and is retained only for provenance in the per-run table further down. Do not reuse those thresholds (0.22 / 0.52 / 0.55 / 0.62).

### Derived Thresholds (recall_beta, β = 2, kept-positive)

Re-derived on the **corrected** gold (`derive_threshold(conn, method, criterion="recall_beta")`):

- **keyword**: 0.15
- **bm25**: 0.21
- **hybrid**: 0.19
- **embedding (octen-embedding-8b)**: 0.12 (run 15 was stored at 0.13, see `docs/runs_summary.md`)

These are the values the current baselines (runs 12–15) were exported with, except the embedding run which remains at its run-time 0.13 (no re-run yet — see `docs/runs_summary.md`).

### How the threshold is found: a single full-gold sweep

The threshold is found by **one sweep over the entire 50-paper gold set** (the kept-positive mapping above). **Bootstrap does not find the threshold** — `src/bootstrap_thresholds.bootstrap_threshold_stability` is a **stability diagnostic only**: it resamples `ground_truth_consensus` with replacement (seed 42), re-runs the sweep per sample, and reports the resulting threshold distribution and its 95% CI. So the sweep *selects* the threshold; the bootstrap *measures how stable that selection is* under resampling of the 50 labels. The split is exact: single full-gold sweep = the threshold; bootstrap (n = 1000) = its confidence interval.

### Bootstrap stability (95% CI, recall_beta, n = 1000, corrected gold)

| method | threshold | 95% CI (bootstrap) |
|---|---|---|
| keyword | 0.15 | [0.15, 0.20] |
| bm25 | 0.21 | [0.21, 0.41] |
| hybrid | 0.19 | [0.19, 0.34] |
| embedding | 0.12 | [0.12, 0.55] |

The left edge of each CI equals the point estimate (the threshold is *downward-bounded* by the most-selective tie-break: resampling can only ever raise the optimum, never lower it below the selected value). The wide right edges for bm25/hybrid/embedding reflect how little a single kept-positive miss is worth under the recall-primary objective — bootstrap samples that drop one kept paper keep the full-keep recall at 1.0 and so push the threshold up.

### Keep-all plateau and most-selective tie-break

Under F-β with β = 2, keeping **all** kept-gold papers (recall = 1.0) is strongly favoured, so the objective is *flat* across every threshold that keeps all 31 kept-gold papers (only out-of-scope papers are being dropped, which barely moves F-β). The sweep runs **ascending** with a `>=` update, so on a flat argmax plateau the **largest (most selective) threshold wins** — it keeps every kept-gold paper while excluding the most out-of-scope papers the plateau allows. On the corrected gold the plateaus are:

- **bm25**: flat on `[0.00, 0.21]` → most-selective **0.21**
- **hybrid**: flat on `[0.00, 0.19]` → most-selective **0.19**
- **embedding**: flat on `[0.00, 0.12]` → most-selective **0.12** (run 15's live topic vector placed the plateau end at 0.13)
- **keyword**: **not** a keep-all plateau — its F-β rises to a unique strict maximum at **0.15** (its lowest kept-gold score is 0.1549, so the single point 0.15 is the unique optimum, not a tied end of a flat region)

### Decision-level result on the corrected gold (runs 12–15 at their stored thresholds)

At each baseline's run threshold, against the corrected gold (31 kept / 19 out-of-scope), all four methods are identical at the decision level:

- **kept-recall** = 31/31 = **1.000** (no kept-gold paper missed)
- **kept-precision** = 31/33 = **0.9394** (the two recoded papers 1135/1852 are now **false positives** — kept but out-of-scope)

The **AUC (kept)** recompute on the corrected gold (vs. the pre-correction value in parentheses, which is what the task's "unchanged" claim referred to):

| method | AUC (kept), corrected gold | (pre-correction) |
|---|---|---|
| keyword | 0.5713 | (0.509) |
| bm25 | 0.6774 | (0.613) |
| hybrid | 0.6367 | (0.569) |
| embedding | 0.6638 | (0.658) |

AUC is a rank statistic over all 50 gold papers, so moving the two recoded papers from the kept side to the out-of-scope side *does* change it (the pre-correction values were not invariant); the decision-level kept-recall/precision above are the invariant, threshold-relevant results.

## Binary Classification Focus

> **Superseded mapping (historical).** This section states that `hybrid` is treated as *exclude* (positive = `in-scope` only). That was the **old** binary mapping used together with the max-F1 / Youden selector. The current policy is **kept-positive** (positive = `in-scope` + `hybrid`, negative = `out-of-scope`) with the recall-primary `recall_beta` selector — see the *Threshold Derivation Methodology* section above and `docs/relevance.md`. The `in-scope`-positive numbers further down in this document are historical and should not be reused.

The ultimate goal of the literature screening process is a **binary classification problem**: whether to include or exclude a paper from the systematic review corpus.

- **Include (Positive)**: `in-scope` (physical attacks on PUFs)
- **Exclude (Negative)**: `out-of-scope` + `hybrid` (ML/modeling attacks or side-channel + ML attacks)

The `hybrid` class was added as a **helper class for LLMs** to prevent misclassification of borderline papers that do not clearly belong to `in-scope` or `out-of-scope`. For the final include/exclude decision, `hybrid` papers are treated as `exclude` (negative class).

### Binary Classification Metrics

The primary evaluation metrics for the screening tool are the binary metrics:

- **Accuracy**: (TP + TN) / Total
- **Precision (for in-scope)**: TP / (TP + FP)
- **Recall (for in-scope)**: TP / (TP + FN)
- **F1 (for in-scope)**: 2 * Precision * Recall / (Precision + Recall)
- **Cohen's Kappa**: for binary classification
- **AUC (in-scope)**: binary AUC measuring ability to rank in-scope papers higher than out-of-scope + hybrid papers

## Baseline Evaluation Results

> **Historical (superseded).** The pre-correction, `in-scope`-positive results in this section (the metrics table under §Evaluation Metrics and the Run 1–4 blocks) are **historical** and **superseded** by the corrected-gold, kept-positive results in the *Threshold Derivation Methodology* section above (recall-primary `recall_beta` selector). Do not reuse the old `in-scope`-positive metrics or the old thresholds (0.22 / 0.52 / 0.55 / 0.62).

### Methods Evaluated

1. **keyword**: Lexical matching with category-based weights
2. **bm25**: BM25 scoring over the corpus of abstracts
3. **hybrid**: Combination of keyword (weight: 0.4) and BM25 (weight: 0.6)
4. **embedding**: Cosine similarity with octen-embedding-8b model

### Evaluation Metrics (vs 50 ground truth consensus papers)

| Method | Accuracy | Macro Precision | Macro Recall | Macro F1 | Cohen's Kappa | AUC (in-scope) |
|--------|----------|-----------------|--------------|----------|---------------|----------------|
| embedding | 0.86 | 0.8603 | 0.8615 | 0.8604 | 0.7900 | 0.6746 |
| baseline_keyword | 0.88 | 0.8811 | 0.8811 | 0.8811 | 0.8199 | 0.4954 |
| baseline_bm25 | 0.88 | 0.8811 | 0.8811 | 0.8811 | 0.8199 | 0.7224 |
| baseline_hybrid | 0.88 | 0.8811 | 0.8811 | 0.8811 | 0.8199 | 0.6397 |

### Per-Class Metrics

#### in-scope (Physical attacks on PUFs)

| Method | Precision | Recall | F1 |
|--------|-----------|--------|-----|
| embedding | 0.8824 | 0.9375 | 0.9091 |
| baseline_keyword | 0.9375 | 0.9375 | 0.9375 |
| baseline_bm25 | 0.9375 | 0.9375 | 0.9375 |
| baseline_hybrid | 0.9375 | 0.9375 | 0.9375 |

#### out-of-scope (ML/modeling and other non-physical)

| Method | Precision | Recall | F1 |
|--------|-----------|--------|-----|
| embedding | 0.8750 | 0.8235 | 0.8485 |
| baseline_keyword | 0.8824 | 0.8824 | 0.8824 |
| baseline_bm25 | 0.8824 | 0.8824 | 0.8824 |
| baseline_hybrid | 0.8824 | 0.8824 | 0.8824 |

#### hybrid (Side-channel + ML)

| Method | Precision | Recall | F1 |
|--------|-----------|--------|-----|
| embedding | 0.8235 | 0.8235 | 0.8235 |
| baseline_keyword | 0.8235 | 0.8235 | 0.8235 |
| baseline_bm25 | 0.8235 | 0.8235 | 0.8235 |
| baseline_hybrid | 0.8235 | 0.8235 | 0.8235 |

### Confusion Matrices (Gold vs Predicted)

All four methods produced the same confusion matrix:

| Gold \ Predicted | in-scope | out-of-scope | hybrid |
|------------------|----------|--------------|--------|
| **in-scope** | 15 | 0 | 1 |
| **out-of-scope** | 0 | 15 | 2 |
| **hybrid** | 1 | 2 | 14 |

**Explanation of Confusion Matrix**:
- **in-scope**: 15 correctly classified, 1 misclassified as hybrid
- **out-of-scope**: 15 correctly classified, 2 misclassified as hybrid
- **hybrid**: 14 correctly classified, 1 misclassified as in-scope, 2 misclassified as out-of-scope

The confusion matrices are identical across all four methods, indicating that the 3-class classification rule (`_classify`) produces the same decisions for all methods when using their respective derived thresholds.

## Classification Results for All 4992 Papers

The classification results for **all 4992 papers** (not just the 4139 with complete metadata) using the 4 methods are recorded in the `evals` table and the JSONL files. Here are the distribution of decisions (`in-scope`, `out-of-scope`, `hybrid`) for each method:

### Run 1 (embedding - octen-embedding-8b, threshold 0.62)
- **in-scope**: 1738 papers
- **out-of-scope**: 3181 papers
- **hybrid**: 73 papers
- **Total**: 4992 papers

### Run 2 (baseline_keyword, threshold 0.22)
- **in-scope**: 549 papers
- **out-of-scope**: 4332 papers
- **hybrid**: 111 papers
- **Total**: 4992 papers

### Run 3 (baseline_bm25, threshold 0.52)
- **in-scope**: 492 papers
- **out-of-scope**: 4389 papers
- **hybrid**: 111 papers
- **Total**: 4992 papers

### Run 4 (baseline_hybrid, threshold 0.55 Youden's J)
- **in-scope**: 481 papers
- **out-of-scope**: 4400 papers
- **hybrid**: 111 papers
- **Total**: 4992 papers

## Where the Results Are Recorded

The classification results are recorded in:

1. **`evals` table**: Contains 4992 records per run (4 runs total = 19968 records), with columns including `paper_id`, `decision`, `score`, `method`, `run_id`, etc.

2. **JSONL files**:
   - `data/evals/baseline_keyword_1.jsonl` (4992 records)
   - `data/evals/baseline_bm25_2.jsonl` (4992 records)
   - `data/evals/baseline_hybrid_3.jsonl` (4992 records)
   - `data/evals/embedding_octen.jsonl` (4992 records)

## Classification Results in the Papers Table

The classification results from the hybrid method are now recorded in the `papers` table's `relevance_class`, `is_relevant`, and `relevance_score` columns. These columns are populated with the hybrid method classification results.

## Corpus Statistics

### Corpus Size by Source

| Source | Papers |
|--------|--------|
| snowball | 2801 |
| query1:ACM | 1000 |
| query2:IEEE | 756 |
| query2:ACM | 609 |
| query1:IEEE | 418 |

**Total distinct papers**: 4992
**Multi-method papers**: 577 (papers found by multiple methods)

### Corpus by Discovery Method

- **snowball**: 2801 papers
- **database_query**: 2198 distinct papers

### Corpus by Year

The corpus spans from 1854 to 2026, with the following distribution:

- **0 (unknown year)**: 157 papers
- **1950s-1970s**: Minimal papers (1-3 per year)
- **1980s-1990s**: Gradual increase (1-12 papers per year)
- **2000-2009**: Steady growth (14-54 papers per year)
- **2010-2019**: Rapid growth (69-345 papers per year)
- **2020-2026**: Peak activity (377-473 papers per year)

The corpus shows a clear upward trend in PUF-related research, with significant growth starting around 2010 and peaking in 2024 (473 papers).

## Snowball Status

### Reference-List Status

| Status | Count |
|--------|-------|
| resolved | 2993 |
| unresolved_no_doi | 1405 |
| pending | 232 |
| unresolved_title_failed | 51 |
| fetch_error | 24 |

### Snowball Edges and Discovered Papers

- **Total snowball edges**: 2952
- **Papers discovered via snowball**: 2867

## Insights and Explanations

### 1. Identical Performance Across Deterministic Methods

The keyword, BM25, and hybrid methods all produced identical performance metrics (accuracy: 0.88, macro_f1: 0.8811, kappa: 0.8199) and identical confusion matrices. This is because:

- The 3-class classification rule (`_classify`) is the same for all methods
- The derived thresholds (keyword: 0.22, bm25: 0.52, hybrid: 0.55) are calibrated to produce the same 3-class decisions
- The classification rule considers both the score and the abstract text to determine the final class

### 2. Embedding Method Performance

The embedding method (octen-embedding-8b) showed slightly lower performance:
- Accuracy: 0.86 (vs 0.88 for deterministic methods)
- Macro F1: 0.8604 (vs 0.8811 for deterministic methods)
- Cohen's Kappa: 0.7900 (vs 0.8199 for deterministic methods)

**Explanation**: The embedding method relies on cosine similarity with the topic sentence embedding. While it captures semantic meaning, it may not be as precise as the lexical/BM25 methods for identifying specific physical attack terminology. The embedding threshold of 0.62 is higher than the hybrid threshold of 0.55, reflecting the different score distributions.

### 3. AUC (in-scope) Variation

The AUC (in-scope) metric varies across methods:
- baseline_bm25: 0.7224 (highest)
- baseline_hybrid: 0.6397
- embedding: 0.6746
- baseline_keyword: 0.4954 (lowest)

**Explanation**: AUC (in-scope) measures the ability to rank in-scope papers higher than out-of-scope/hybrid papers. The BM25 method has the highest AUC, indicating it is better at ranking physical attack papers higher than non-physical papers. The keyword method has the lowest AUC, suggesting its lexical matching alone is less effective at discrimination.

### 4. Multi-Method Overlap

577 papers (11.5% of the corpus) were found by multiple methods, indicating significant overlap in the discovery process. This overlap is valuable for ensuring comprehensive coverage and reducing the risk of missing relevant papers.

## Generated Graphs and Plots

The following graphs were generated and stored in `data/analysis/`:

1. **analysis_all_corpus.png**: Horizontal bar chart of papers per source
2. **analysis_all_years.png**: Bar chart of papers per publication year
3. **analysis_all_snowball.png**: Bar chart of reference-list status counts
4. **analysis_all_eval_metrics.png**: Grouped bar of macro Precision/Recall/F1 across eval runs
5. **analysis_all_confusion.png**: Per-run 3x3 confusion-matrix heatmaps

## Database Deliverable and Provenance Tracking

### Database as a Deliverable

The database is a deliverable alongside the paper we will write. It contains comprehensive provenance tracking from retrieval to final classification, ensuring that every paper in the corpus can be traced back to its source and classification decision.

### Provenance Tracking Tables

The database has the following tables for provenance:

- **`papers`**: Contains classification results (`is_relevant`, `relevance_score`, `relevance_class`)
- **`paper_sources`**: Tracks which sources found each paper
- **`paper_queries`**: Tracks which queries found each paper
- **`snowball_edges`**: Tracks snowball discovery relationships
- **`relevance_evals`**: Per-method classification results (paper_id, method, score, is_relevant, threshold, decision, details, evaluated_at)
- **`eval_runs` and `evals`**: Evaluation results with decisions, scores, and metadata

### Classification Methods Stored

The following classification methods are stored in the `relevance_evals` table:

- **lexical (keyword)**: Stored in `relevance_evals` with method='keyword'
- **BM25**: Stored in `relevance_evals` with method='bm25'
- **hybrid**: Stored in `relevance_evals` with method='hybrid'
- **embedding**: Stored in `relevance_evals` with method='embedding'

### Database Statistics

- The database has **4992 papers** with complete provenance from retrieval to final classification
- **4 classification methods** with **19,968 total classification records**
- **Ground truth consensus labels** for **50 papers**

## Conclusion

The baseline evaluation demonstrates that all four methods (keyword, bm25, hybrid, embedding) achieve high accuracy (0.86-0.88) and strong Cohen's Kappa scores (0.79-0.82) against the 50 ground truth consensus papers. The deterministic methods (keyword, bm25, hybrid) show slightly better performance than the embedding method, with BM25 having the highest AUC (in-scope) at 0.7224.

The threshold is now derived with the **`recall_beta`** criterion — recall-primary F-β (β = 2) with the most-selective tie-break on a tied plateau and a kept-positive mapping — which prioritizes not missing in-scope papers, the objective that is critical for a literature screening tool in a systematic review context; the earlier **Youden's J** / max-F1 criterion with the `in-scope`-positive mapping (thresholds 0.22 / 0.52 / 0.55 / 0.62) is **historical (superseded)** and retained only for provenance.

All baseline evaluation results have been stored in the database and the comprehensive analysis has been documented with generated graphs for further reference.

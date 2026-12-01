# Evaluation runs in `results.db`

This document is the index of the evaluation runs currently stored in
`results.db`. Every run's authoritative 3-class decisions live in `evals`,
keyed by `evals.run_id = eval_runs.id` (see `docs/evaluation.md` §5). Baseline
runs additionally record their decision threshold in the eval `rationale`
string and in `relevance_evals.threshold` / `relevance_evals.details.threshold`.

As of this revision the database holds **8 runs / 39,936 evals**: four LLM
runs (ids 5–8) and the four current deterministic / embedding baselines
(ids 12–15). Seven earlier runs (ids 1–4 and 9–11) were deleted during the
run-hygiene pass on 2026-11-30 (see below); a pre-deletion backup is at
`results.db.bak-20261130`.

## Remaining runs

| id | type | method / model | prompt_id | run_index | n_evals | threshold | in-scope / out-of-scope / hybrid | kept | what it is / why it exists |
|---|---|---|---|---|---|---|---|---|---|
| 5 | LLM | `gemma4-31b-it` | `p1` | 1 | 4,992 | — | 40 / 4,931 / 21 | 61 | LLM screening under study — zero-shot prompt (p1) on gemma4-31b-it |
| 6 | LLM | `gemma4-31b-it` | `p4` | 1 | 4,992 | — | 44 / 4,927 / 21 | 65 | LLM screening under study — few-shot prompt (p4) on gemma4-31b-it |
| 7 | LLM | `qwen38-27b` | `p1` | 1 | 4,992 | — | 28 / 4,946 / 18 | 46 | LLM screening under study — zero-shot prompt (p1) on qwen38-27b |
| 8 | LLM | `qwen38-27b` | `p4` | 1 | 4,992 | — | 27 / 4,948 / 17 | 44 | LLM screening under study — few-shot prompt (p4) on qwen38-27b |
| 12 | baseline | `baseline_keyword` / deterministic | `n/a` | 5 | 4,992 | 0.15 | 624 / 4,257 / 111 | 735 | Current deterministic **keyword** baseline (full corpus, run index 5) |
| 13 | baseline | `baseline_bm25` / deterministic | `n/a` | 5 | 4,992 | 0.21 | 851 / 4,030 / 111 | 962 | Current deterministic **BM25** baseline (full corpus, run index 5) |
| 14 | baseline | `baseline_hybrid` / deterministic | `n/a` | 5 | 4,992 | 0.19 | 757 / 4,124 / 111 | 868 | Current deterministic **hybrid** (0.4 keyword + 0.6 BM25) baseline |
| 15 | baseline | `embedding` / octen-embedding-8b | `n/a` | 5 | 4,992 | 0.13 | 4,083 / 798 / 111 | 4,194 | Current **embedding** baseline (octen-embedding-8b cosine similarity) |

* `kept` = `in-scope` + `hybrid` (the papers the screen must keep). The
  3-class `hybrid` count is 111 across all four baselines because the `hybrid`
  label is driven by the abstract's physical+ML signal match (word-boundary),
  not by the score threshold.
* Baseline thresholds are the values each run was exported with (recorded in the
  eval rationale). See *Derivation provenance* below for how they were derived
  and what a re-derivation on the corrected gold yields.

## Superseded & deleted runs

The following runs were **deleted from `results.db` on 2026-11-30** during a
run-hygiene pass (7 runs, 34,944 evals):

- **Runs 1–4** — the first full-corpus baseline export, derived under the
  *old* threshold policy (max-F1 / Youden, positive = `in-scope`) on the
  *pre-correction* ground truth. Superseded by runs 12–15, which were
  re-derived under the current recall-primary (`recall_beta`, kept-positive)
  policy.
- **Runs 9–11** — duplicate index-4 lexical runs (keyword/BM25/hybrid) that
  duplicated run-5 baseline content under the wrong repetition index; removed
  to keep the `run_index` namespace clean.

A pre-deletion backup of the full database is preserved at
`results.db.bak-20261130`. The deletion and the gold-standard correction that
followed (papers 1135 and 1852 recoded, see `docs/inter_rater_agreement.md`)
both occurred on 2026-11-30.

## Derivation provenance

Runs 12–15 were exported on 2026-11-30 with thresholds derived from the
**pre-correction** ground truth (consensus distribution 16 in-scope / 17
out-of-scope / 17 hybrid). The gold standard was subsequently corrected on the
same date (1135 and 1852 recoded out-of-scope → 16 / 19 / 15). A read-only
re-derivation of the threshold on the **corrected** gold
(`derive_threshold(conn, method, criterion="recall_beta")`, β=2) gives:

| method | run-time threshold (runs 12–15) | re-derived (corrected gold) | status |
|---|---|---|---|
| keyword | 0.15 | 0.15 | unchanged |
| bm25 | 0.21 | 0.21 | unchanged |
| hybrid | 0.19 | 0.19 | unchanged |
| embedding | 0.13 | 0.12 | changed |

- The three **lexical** methods are fully invariant to the gold correction:
  their 0.15 / 0.21 / 0.19 are unchanged, so runs 12–14 remain valid.
- The **embedding** threshold moves 0.13 → 0.12 on re-derivation. This is
  *not* caused by the gold recode (a pre-correction recompute with the current
  scores also yields 0.12); it comes from re-deriving with the newly-cached
  `topic_embeddings` vector (backfilled 2026-12-01), whose cosine scores differ
  from run-15's live-computed ones by up to ~0.02. With the current scores the
  kept-positive minimum is 0.1279 (paper 442), so the most-selective tied
  optimum sits at 0.12.
- **No re-run yet**, per user instruction. Run 15 remains valid at its stored
  threshold 0.13; the corrected value (0.12) is recorded here for provenance
  only. A future re-export would use the re-derived values above.

## Decision-level results (corrected gold, runs 12–15 at their stored thresholds)

Evaluated against the corrected gold (31 kept / 19 out-of-scope) at each
baseline's run threshold, all four methods are identical at the decision level:

- **kept-recall** = 31/31 = **1.000** (no kept-gold paper missed)
- **kept-precision** = 31/33 = **0.9394** (papers 1135 and 1852, recoded
  `out-of-scope` on 2026-11-30, are the two false positives — kept but out-of-scope)

| method | AUC (kept), corrected gold | (pre-correction) |
|---|---|---|
| keyword | 0.5713 | (0.509) |
| bm25 | 0.6774 | (0.613) |
| hybrid | 0.6367 | (0.569) |
| embedding | 0.6638 | (0.658) |

AUC is a rank statistic over all 50 gold papers, so moving the two recoded
papers from the kept side to the out-of-scope side changes it; the
decision-level kept-recall/precision above are the threshold-relevant results.
These per-run P/R/F1 are reproducible from the DB via
`docs/prewritten_sql_statements.md` statement #11 (per-run kept-binary 2×2).

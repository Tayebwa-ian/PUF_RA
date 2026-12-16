# Evaluation runs in `results.db`

This document is the index of the evaluation runs currently stored in
`results.db`. Every run's authoritative 3-class decisions live in `evals`,
keyed by `evals.run_id = eval_runs.id` (see `docs/evaluation.md` §5). Baseline
runs additionally record their decision threshold in the eval `rationale`
string and in `relevance_evals.threshold` / `relevance_evals.details.threshold`.

As of this revision the database holds **15 runs / 74,880 evals**: ten LLM
runs (ids 5–8 and 17–22) and the five deterministic / embedding baselines (ids 12–16).
Seven earlier runs (ids 1–4 and 9–11) were deleted during the run-hygiene pass
on 2026-11-30 (see below); a pre-deletion backup is at
`results.db.bak-20261130`.

## Run inventory

| run id | method | model / prompt | threshold | run_index | AUC(kept) | kept P | kept R | kept F1 | notes |
|---|---|---|---|---|---|---|---|---|---|
| 5 | llm | `gemma4-31b-it` / `p1` | — | 1 | 0.9228 | 0.9630 | 0.8387 | 0.8966 | LLM screening under study — zero-shot prompt (p1); replication 1 of ≥3, temperature 0 |
| 6 | llm | `gemma4-31b-it` / `p4` | — | 1 | 0.9669 | 0.9630 | 0.8387 | 0.8966 | LLM screening under study — few-shot prompt (p4); replication 1 of ≥3, temperature 0 |
| 7 | llm | `qwen38-27b` / `p1` | — | 1 | 0.9864 | 0.9600 | 0.7742 | 0.8571 | LLM screening under study — zero-shot prompt (p1); replication 1 of ≥3, temperature 0 |
| 8 | llm | `qwen38-27b` / `p4` | — | 1 | 0.9898 | 0.9615 | 0.8065 | 0.8772 | LLM screening under study — few-shot prompt (p4); replication 1 of ≥3, temperature 0 |
| 17 | llm | `gemma4-31b-it` / `p2` | — | 1 | 0.9228 | 0.9630 | 0.8387 | 0.8966 | LLM screening under study — zero-shot + CoT (JSON-only) prompt (p2); replication 1 of ≥3, temperature 0 |
| 18 | llm | `qwen38-27b` / `p2` | — | 1 | 0.9890 | 0.9615 | 0.8065 | 0.8772 | LLM screening under study — zero-shot + CoT (JSON-only) prompt (p2); replication 1 of ≥3, temperature 0 |
| 19 | llm | `gemma4-31b-it` / `p3` | — | 1 | 0.9389 | 0.9630 | 0.8387 | 0.8966 | LLM screening under study — explicit-CoT `<thinking>` prompt (p3); replication 1 of ≥3, temperature 0 |
| 20 | llm | `gemma4-31b-it` / `p5` | — | 1 | 0.9457 | 0.9630 | 0.8387 | 0.8966 | LLM screening under study — few-shot + CoT prompt (p5); replication 1 of ≥3, temperature 0 |
| 21 | llm | `qwen38-27b` / `p3` | — | 1 | 0.9898 | 0.9615 | 0.8065 | 0.8772 | LLM screening under study — explicit-CoT `<thinking>` prompt (p3); replication 1 of ≥3, temperature 0 |
| 22 | llm | `qwen38-27b` / `p5` | — | 1 | 0.9694 | 0.9615 | 0.8065 | 0.8772 | LLM screening under study — few-shot + CoT prompt (p5); replication 1 of ≥3, temperature 0 |
| 12 | baseline_keyword | deterministic / n/a | 0.15 | 5 | 0.5713 | 0.9394 | 1.0000 | 0.9688 | Current deterministic **keyword** baseline (full corpus, run batch 5) |
| 13 | baseline_bm25 | deterministic / n/a | 0.21 | 5 | 0.6774 | 0.9394 | 1.0000 | 0.9688 | Current deterministic **BM25** baseline (full corpus, run batch 5) |
| 14 | baseline_hybrid | deterministic / n/a | 0.19 | 5 | 0.6367 | 0.9394 | 1.0000 | 0.9688 | Current deterministic **hybrid** (0.4 keyword + 0.6 BM25) baseline |
| 15 | embedding | octen-embedding-8b / n/a | 0.13 | 5 | 0.6638 | 0.9394 | 1.0000 | 0.9688 | **Superseded provenance** embedding run — scored against the pre-drift live topic vector, cut at the pre-re-derivation threshold 0.13; kept for provenance, **not** the canonical embedding result |
| 16 | embedding | octen-embedding-8b / n/a | 0.12 | 6 | 0.6808 | 0.9394 | 1.0000 | 0.9688 | **Canonical** embedding baseline — current cached topic vector + re-derived threshold 0.12 (recall_beta sweep on the corrected gold) |
| — | llm | `llama-4-scout` / `p1` | — | — | — | — | — | — | **not yet run — replacement model (Decision 18)** |
| — | llm | `llama-4-scout` / `p2` | — | — | — | — | — | — | **not yet run — replacement model (Decision 18)** |
| — | llm | `llama-4-scout` / `p3` | — | — | — | — | — | — | **not yet run — replacement model (Decision 18)** |
| — | llm | `llama-4-scout` / `p4` | — | — | — | — | — | — | **not yet run — replacement model (Decision 18)** |
| — | llm | `llama-4-scout` / `p5` | — | — | — | — | — | — | **not yet run — replacement model (Decision 18)** |
| — | llm | `deepseek-v4.1-flash` / `p1` | — | — | — | — | — | — | **not yet run — 6th model (Decision 19); FAITH HPC Kuat2 8×H200, TP=8** |
| — | llm | `deepseek-v4.1-flash` / `p2` | — | — | — | — | — | — | **not yet run — 6th model (Decision 19); FAITH HPC Kuat2 8×H200, TP=8** |
| — | llm | `deepseek-v4.1-flash` / `p3` | — | — | — | — | — | — | **not yet run — 6th model (Decision 19); FAITH HPC Kuat2 8×H200, TP=8** |
| — | llm | `deepseek-v4.1-flash` / `p4` | — | — | — | — | — | — | **not yet run — 6th model (Decision 19); FAITH HPC Kuat2 8×H200, TP=8** |
| — | llm | `deepseek-v4.1-flash` / `p5` | — | — | — | — | — | — | **not yet run — 6th model (Decision 19); FAITH HPC Kuat2 8×H200, TP=8** |

AUC(kept) is the rank-based ROC-AUC over the 50 gold papers with KEPT =
in-scope ∪ hybrid as the positive class; it is computed over the continuous
`evals.score`, not the threshold decision, and is reproducible via
`docs/prewritten_sql_statements.md` (statement #9 tallies, #11 kept-binary P/R).

**Grid status (2026-12-13):** the **2-model FAITH grid — 10 runs, prompts p1–p5 ×
`gemma4-31b-it` & `qwen38-27b` — is complete** (runs 5–8 and 17–22 above), and
the first two HPC families have landed: `gpt-oss-120b` and `mistral-small-4`
× p1–p5 (TASK-018, served by a user vLLM via the co-located Apptainer job,
`docs/slurm_client.md`, Decision 16) — so **20 LLM runs are complete (4 models ×
5 prompts)**. `nemotron-3-super`'s 5 runs completed 2026-12-13 with 127
omissions (p3: 6, p5: 121) and are **excluded from all analysis** (Decision 18,
`docs/failure_findings.md`) — ingested (24,833 evals) and retained in the DB
for provenance. The original third grid model (the qwen-family world model) was
removed from the study on 2026-12-12 (Decision 17 — same Qwen family as
`qwen38-27b`; it never had a run). The LLM comparison set is therefore **30
configurations = 5 prompts × 6 LLMs** (Decision 19: the 6th model is
`deepseek-v4.1-flash`, added 2026-12-13); full replications 2–3 were
**superseded** by Decision 15 (budget-aware stratified human-review sampling
replaces the run-≥3 replication program), so the grid is not extended beyond
run 1. With `llama-4-scout` (Decision 18) and `deepseek-v4.1-flash`
(Decision 19) still pending, **10 LLM runs remain**; after they land,
`results.db` holds **35 LLM runs in the analysis set (6 models × 5 prompts) +
5 baselines = 40 runs total** (35 in analysis + the 5 excluded nemotron
runs). The Decision-15 consensus rater set (open parameter ②) now has
**6 candidate families** (Qwen, Gemma, OpenAI, Mistral, Meta, DeepSeek); one
family will be dropped from the 5-rater consensus when human validation starts
— deferred, documented as open in Decision 19.
Per-model and per-prompt classification analysis (confusion matrices, cross-model agreement, hard cases, insights): `docs/llm_classification_analysis.md`.

### `run id` vs `run_index`

These two numbers are different things and are often confused. The **run id**
(`eval_runs.id`) is just the SQLite autoincrement label of the row — gaps exist
because ids 1–4 and 9–11 were deleted earlier (see below) — and it is the
canonical `eval_run_id` used to key `evals`. The **run_index** is the
replication number of that exact (method, model, prompt, temperature)
configuration — the thesis protocol's run-≥3 axis — and for the LLM rows it is
the replication number (currently 1; the run-≥3 replication program was
superseded by Decision 15, so no further replications are planned).
The baseline rows' run_index values (5, and 6 for run 16) are historical batch
labels from the `--run` CLI flag; baselines are deterministic and run once, so
the index carries no replication meaning there.

* `kept` = `in-scope` + `hybrid` (the papers the screen must keep). Whole-corpus
  kept counts: LLM 61/65/46/44 (runs 5–8) / 66/47/62/59/46/46 (runs 17–22),
  keyword 735, bm25 962, hybrid 868, embedding 4,194 (run 15) / 4,256 (run 16).
  The 3-class `hybrid` count is 111
  across all four lexical/embedding baselines because the `hybrid` label is
  driven by the abstract's physical+ML signal match (word-boundary), not by the
  score threshold.
* Baseline thresholds are the values each run was exported with (recorded in the
  eval rationale). See *Derivation provenance* below for how they were derived
  and what a re-derivation on the corrected gold yields.

## Superseded & deleted runs

The following runs were **deleted from `results.db` on 2026-11-30** during a
run-hygiene pass (7 runs, 34,944 evals):

- **Runs 1–4** — the first full-corpus baseline export, derived under the
  *old* threshold policy (max-F1 / Youden, positive = `in-scope`) on the
  *pre-correction* ground truth. Superseded by runs 12–16, which were
  re-derived under the current recall-primary (`recall_beta`, kept-positive)
  policy.
- **Runs 9–11** — duplicate index-4 lexical runs (keyword/BM25/hybrid) that
  duplicated run-5 baseline content under the wrong repetition index; removed
  to keep the `run_index` namespace clean.

A pre-deletion backup of the full database is preserved at
`results.db.bak-20261130`. The deletion and the gold-standard correction that
followed (papers 1135 and 1852 recoded, see `docs/inter_rater_agreement.md`)
both occurred on 2026-11-30. The `eval_runs` id gaps (1–4 and 9–11) are the
expected residue of that pass.

## Provenance — the two embedding runs (15 and 16)

**Run 15** (2026-11-30, threshold 0.13) was exported against the **live-computed**
topic vector at that moment, before the `topic_embeddings` cache existed (the
cache was backfilled 2026-12-01) and before the gold-standard correction
re-derived the threshold. It was the first canonical embedding baseline.

**Run 16** (2026-12-02, threshold 0.12) is the **canonical, reproducible**
embedding baseline: it scores the corpus against the **cached** topic vector in
`topic_embeddings` (a stored hit, no API call) and cuts at the threshold
re-derived by the single `recall_beta` sweep (β=2, kept-positive) on the
corrected gold.

The topic-vector drift between run 15's live vector and the cached vector
(cosine difference ≤ ~0.02 on the per-paper scores) is what moved the
re-derived threshold 0.13 → 0.12 (it is **not** caused by the gold recode — a
pre-correction recompute with the current cached scores also yields 0.12; with
the current scores the kept-positive minimum is 0.1279, paper 442, so the
most-selective tied optimum sits at 0.12). On the full corpus the drift flips
the kept decision for **62 of 4,992** papers (kept 4,194 → 4,256) and shifts
AUC(kept) 0.6638 → 0.6808; **none** of the flips falls within the 50
ground-truth rows, so the kept decision-level numbers (P/R/F1) are identical
for both runs: 0.9394 / 1.000 / 0.96875.

**Convention:** when a document references "the embedding baseline" as a single
method, it refers to **run 16** (t=0.12, AUC(kept) 0.6808). Run 15 is retained
solely for provenance and must be cited as superseded.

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
  their 0.15 / 0.21 / 0.19 are unchanged, so runs 12–14 remain valid as-is.
- The **embedding** threshold moves 0.13 → 0.12 on re-derivation (see the
  *two embedding runs* note above). The re-run at the re-derived threshold was
  executed on 2026-12-02 as **run 16**, which is now canonical; run 15 remains
  in the DB as superseded provenance.

Bootstrap 95% CIs on the derived thresholds (n=1000, stability diagnostic —
the bootstrap does not re-select the threshold, see
`docs/relevance.md` *Bootstrapping for Threshold Stability*): keyword
[0.15, 0.20], bm25 [0.21, 0.41], hybrid [0.19, 0.34], embedding [0.12, 0.55].

## Decision-level results (corrected gold, all five baselines at their derived thresholds)

Evaluated against the corrected gold (31 kept / 19 out-of-scope) at each
baseline's derived threshold (0.15 / 0.21 / 0.19 / 0.13 for runs 12–15 and
0.12 for run 16), all baselines are identical at the decision level:

- **kept-recall** = 31/31 = **1.000** (no kept-gold paper missed)
- **kept-precision** = 31/33 = **0.9394** (the two false positives are papers
  1062 and 1442, both predicted `hybrid` — kept but out-of-scope. The 2026-11-30
  recoding of 1135/1852 to `out-of-scope` is separate: the baselines correctly
  exclude both, so they are not false positives here)
- **kept-F1** = **0.96875**

| method | AUC (kept), corrected gold | (pre-correction) |
|---|---|---|
| keyword | 0.5713 | (0.509) |
| bm25 | 0.6774 | (0.613) |
| hybrid | 0.6367 | (0.569) |
| embedding — run 16, t=0.12 (canonical) | 0.6808 | (0.658) |
| embedding — run 15, t=0.13 (superseded, provenance) | 0.6638 | (0.658) |

AUC is a rank statistic over all 50 gold papers, so moving the two recoded
papers from the kept side to the out-of-scope side changes it; the
decision-level kept-recall/precision above are the threshold-relevant results.
These per-run P/R/F1 are reproducible from the DB via
`docs/prewritten_sql_statements.md` statement #11 (per-run kept-binary 2×2).

2026-12-14: Decision-15 LLM-consensus computed + persisted for all 5 prompts (124,799 votes / 24,960 consensus rows; 1 incomplete: paper 4973 p3) — docs/llm_consensus.md.

2026-12-16: Decision-15 consensus RE-STORED under the amended k-rule (kept ⇔ k ≥ 2, Decision 15 Addendum 2026-12-16) + `data/analysis/llm_consensus_analysis.{md,json}` regenerated (new per-prompt kept totals p1-p5: 68/72/69/61/61; k-tally and 124,799-vote/24,960-consensus row counts unchanged; gold cross-check section removed per Decision 21).

2026-12-16: RQ0 stratified human-review sample drawn (TASK-035, Decision 20/21) — pools post-gold K=24 / B=17 / O=4901, sample size 172 (24 kept + 17 boundary_k2 + 131 out_of_scope, SRS of O, seed 42); 50 gold excluded (frozen to baseline tuning); artifacts `data/analysis/review_sample.json` + `data/analysis/review_sample_blinded.csv`, canonical rows in `review_sample` (schema v10); pre-registered protocol: `docs/review_sample_protocol.md`.
2026-12-16: RQ0 stratified human-review sample **RE-BASELINED under the amended k-rule (kept ⇔ k ≥ 2, TASK-035 S9b2)** — strata re-baselined to K2 (k ≥ 2) / B1 (k = 1) / O (k = 0); pools post-gold kept=41 / boundary_k1=115 / out_of_scope=4786 (gold overlap k≥2=27, k=1=1, k=0=22), sample size **287** (41 kept + 115 boundary_k1 + 131 out_of_scope, SRS of O, seed 42); schema v11 (`widen_review_sample_strata`) widens the `review_sample.stratum` CHECK and the p1 rows are **fully replaced**; **supersedes the 2026-12-16 172-paper draw; blinded CSV regenerated** (`data/analysis/review_sample.json` + `data/analysis/review_sample_blinded.csv`), protocol addendum in `docs/review_sample_protocol.md`.

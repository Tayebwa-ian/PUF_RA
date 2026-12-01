# Inter-Rater Agreement Analysis for Ground Truth Labeling

## Approach Explanation

The ground truth labeling process for this study involves human annotators (the primary researcher and a co-annotator) classifying a stratified set of 50 papers. The papers are distributed across three mutually exclusive categories:

- `in-scope`: Papers describing physical attacks on Physical Unclonable Functions (PUFs), including side-channel attacks (power/EM/timing analysis), fault injection (laser/voltage/clock glitching), and invasive/semi-invasive attacks (probing, FIB, depackaging, delayering).
- `out-of-scope`: Papers describing non-physical attacks, such as machine learning/modeling attacks, which are logical, non-invasive CRP-based attacks and explicitly outside the scope of physical attacks.
- `hybrid`: Papers describing hybrid attacks that combine side-channel techniques with machine learning.

To assess the reliability of the labeling process, inter-rater agreement is measured using Cohen's Kappa (κ), a statistical metric that evaluates the level of agreement between two raters classifying items into mutually exclusive categories.

## Justifications for Using Cohen's Kappa

Cohen's Kappa is the selected metric for evaluating inter-rater agreement in this study for the following reasons:

1. **Accounts for Chance Agreement**: Cohen's Kappa provides a more robust measure of inter-rater agreement than simple percent agreement by accounting for the probability of chance agreement. This ensures that the reported agreement reflects true consensus rather than random alignment.

2. **Appropriate for Categorical Data**: The metric is specifically designed for categorical (nominal) data with mutually exclusive classes, making it ideal for the `in-scope`, `out-of-scope`, and `hybrid` classification scheme.

3. **Standard Metric in Research**: Cohen's Kappa is the standard metric for evaluating inter-rater reliability in machine learning and empirical research contexts, particularly for classification tasks with two raters assigning items to discrete categories.

4. **Facilitates Comparison**: Using Cohen's Kappa allows for meaningful comparison of labeling reliability across different labeling studies, datasets, and methodological approaches in the literature.

## Results and Consensus Distribution

The final ground truth dataset consists of 50 papers with the following **post-correction** consensus distribution, reflecting the human annotator inter-rater agreement analysis:

- `in-scope`: 16 papers
- `out-of-scope`: 19 papers
- `hybrid`: 15 papers

**Total**: 50 papers stratified across `in-scope` (16), `out-of-scope` (19), and `hybrid` (15). The binary kept-positive / negative split used for threshold derivation is therefore **31 kept** (`in-scope` + `hybrid`) and **19 out-of-scope**.

> The pre-correction distribution was 16 `in-scope` / 17 `out-of-scope` / 17 `hybrid`; it changed when papers 1135 and 1852 were recoded (see *Label Correction* below).

The aggregated labels are stored in the `ground_truth_consensus` database table. This table contains the `consensus_label` column, which records the final classification as 'in-scope', 'out-of-scope', or 'hybrid' when the annotators agree, or 'disagree' when the annotators do not reach a consensus. Papers marked as 'disagree' are subsequently resolved through discussion to ensure a definitive ground truth label for each paper in the evaluation pipeline.

## Inter-Rater Agreement (Cohen's κ)

Agreement is measured with Cohen's κ (two human raters, three classes, 50 papers), computed by `src/eval_store._overall_kappa` from the per-annotator rows in `ground_truth`:

| Stage | Disagreements (A vs B) | Cohen's κ |
|---|---|---|
| Pre-correction | 0 | **1.0** |
| **Post-correction** | 2 | **0.9400** |

Post-correction κ is **0.9400**: the two annotators agree on 48 of 50 papers (observed agreement 0.96) and the two disagreements are exactly the recoded papers 1135 and 1852. This is a *documented residual disagreement*, not an error: after the resolution process below, annotator A reclassified both papers to `out-of-scope` while annotator B keeps them `hybrid`. The consensus label follows the adjudication (out-of-scope); annotator B's labels remain `hybrid` in `ground_truth`.

## Label Correction (papers 1135 & 1852)

Two papers — **1135** and **1852** — were recoded from `hybrid` to `out-of-scope` on 2026-11-30. Both had originally been labelled `hybrid` by both annotators; the recode therefore *introduced* the two A/B disagreements reported above (κ 1.0 → 0.9400).

**Process.** The trigger was a **human–AI disagreement**: the deterministic baselines' ML-only branch had already predicted `out-of-scope` for both papers despite above-threshold scores. To resolve it, the human reviewer (annotator A) requested the model's **explanation of its label**, studied it, and **reclassified both papers as `out-of-scope`** (no physical-attack signal — purely ML/modelling). Annotator B's labels were left unchanged and remain `hybrid` (documented residual disagreement).

**Consensus metadata.** On both rows the `ground_truth_consensus` now reads `consensus_label='out-of-scope'`, `n_agree=1`, `method='resolved'`, with a `notes` field recording the resolution. The per-annotator rows in `ground_truth` are: annotator A = `out-of-scope`, annotator B = `hybrid`.

**Effect on the gold set.** The recode shifts the consensus distribution from 16/17/17 to 16/19/15 (31 kept / 19 out-of-scope) and moves the two papers from the kept-positive side to the negative side of the binary mapping. Downstream effects (threshold re-derivation and per-method metrics on the corrected gold) are recorded in `docs/runs_summary.md` (per-run P/R/F1 are reproducible via `docs/prewritten_sql_statements.md` #11).

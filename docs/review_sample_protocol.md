# RQ0 Pre-Registered Protocol — Stratified Human-Review Reference Sample

**Status:** PRE-REGISTERED (locked 2026-12-15, before any human screens).
**Draw executed:** 2026-12-16 (seed 42, n_O = 131) — `scripts/draw_review_sample.py`.
**Artifacts:** `data/analysis/review_sample.json` (analyst key + manifest),
`data/analysis/review_sample_blinded.csv` (reviewer instrument),
`results.db` table `review_sample` (canonical sample rows, schema v10).

This document is the pre-registered contract for RQ0. All numbers below are the
ACTUAL drawn values from the 2026-12-16 run on `results.db`. No post-hoc
revision is permitted (see §10).

> **Amendment 2026-12-16:** the LLM comparison actor is the k≥2 ensemble (Decision 15 k-rule amended for recall maximization); the review-sample strata are re-baselined under the amended rule in a subsequent addendum.

---

## Addendum — Strata re-baselining under the amended k-rule (2026-12-16)

> **STATUS:** this addendum SUPERSEDES the strata of the original 2026-12-16 design (§3 table: 172 = 24 kept + 17 boundary_k2 + 131 out-of-scope) and of the 2026-12-16 draw. The original design text below is retained for the historical record and is not rewritten; the amended strata and the re-drawn sample are authoritative from this addendum onward. Reviewers **must use the regenerated blinded CSV** (`data/analysis/review_sample_blinded.csv`) — the prior instrument is superseded.

**Why the strata moved.** The Decision-15 k-rule was amended on 2026-12-16 so a paper is **kept ⇔ k ≥ 2** (was k ≥ 3). That moves the decision boundary from k = 2 to **k = 1**: papers with exactly one in-scope/hybrid vote are now auto-kept rather than excluded. The strata are therefore re-baselined to follow the amended boundary:

| Stratum | Definition (p1, amended rule) | Corpus | Pool (post-gold) | Sampled | Fraction |
|---|---|---|---|---|---|
| **K2** (kept) | k ≥ 2 | 68 | **41** | 41 (ALL) | 1.0 |
| **B1** (boundary) | k = 1 | 116 | **115** | 115 (ALL) | 1.0 |
| **O** (confident-out) | k = 0 | 4,808 | **4,786** | 131 (SRS, seed 42) | 131/4786 = 0.02737 |
| **Total** | — | 4,992 complete | **4,942** | **287** | — |

**Exact draw (verified against `results.db` 2026-12-16).** Corpus p1 k-tally: k0 = 4,808, k1 = 116, k2 = 17, k3 = 6, k4 = 7, k5 = 38 (4,992 complete rows, 0 incomplete). Gold (50, frozen, Decision 21) overlaps k = 0 by **22**, k = 1 by **1**, k ≥ 2 by **27** (all 27 were k ≥ 3 under the old rule; none was k = 2). Pools = corpus − gold: **K2 = 68 − 27 = 41**, **B1 = 116 − 1 = 115**, **O = 4,808 − 22 = 4,786**; pool total **4,942**. Sample = **41 + 115 + 131 = 287**; sample ∩ gold = **0**.

**Why the k = 1 stratum is fully sampled.** k = 1 is the decision boundary under the amended rule — the new auto-keep line — so these are the **closest-call papers** and exactly the 'borderline papers matter most' class: a false inclusion (an out-of-scope paper with a single in-scope/hybrid vote that the amended rule keeps) or a false exclusion of a genuinely kept near-miss is the consequential error, and recall is the primary screening metric. Full sampling gives **zero sampling variance** within K2 and B1, so their human error rates are exact and the prevalence-weighted CI (§2, §7) is driven entirely by the O stratum — the same design principle as the original K/B full sampling, now applied to the re-baselined boundary.

**Why n_O stays 131.** The O stratum is now k = 0 only (it no longer includes k = 1), so its corpus weight drops to **W_O = 4,808 / 4,992 = 0.963** (was 0.98638 under the old k ≤ 1 O stratum). Re-solving the pre-registered SRS size (§4) with W_O = 0.963, H = 0.05, z = 1.96, p = 0.10 gives a required **n_O ≈ 125** — so the locked **n_O = 131 still meets** the precision target (a 6-paper margin over the 125 requirement). n_O is unchanged, and because the seeded permutation is a fixed bijection on the (now smaller) O pool, the 131-draw is still the exact prefix of any later up-tier.

**Updated reviewer-load estimate.** The sample grows 172 → **287** papers. At 1–2 min per paper each of the 2 independent reviewers screens all 287: ≈ **287–574 min (≈4.8–9.6 h) per rater**, ≈ **9.6–19.1 h** across both independent passes (before the separate consensus-discussion step for disagreements, §7).

**Supersession.** The original 2026-12-16 draw (172 = 24 kept + 17 boundary_k2 + 131 k ≤ 1) is **superseded**: its manifest and blinded CSV remain in git history, and the `review_sample` table was **fully replaced** (schema v11 widened the stratum CHECK to `('kept','boundary_k1','out_of_scope')`; no labels had been ingested, so nothing was lost). The blinded instrument was regenerated — **reviewers must use the NEW `data/analysis/review_sample_blinded.csv`** (287 rows, S001–S287).

**Everything else is UNCHANGED:** the blinding scheme (§6), the two-rater independent-screening + consensus-discussion rule (§7), κ-on-independent-labels and all pre-specified statistics (§7), the pre-registered interpretation criterion (§8), the Wang benchmark, and the caveats (§9). Only the strata definitions, pool/sample sizes, and the O-stratum weight W_O changed.

---

## 1. Purpose

**RQ0 (verbatim):** *"How does LLM-based title/abstract screening error
compare to human expert screening error?"*

RQ0 is the thesis justification for using LLMs at all in SoK screening: it
establishes, on the same corpus and the same title/abstract evidence, whether
the LLM ensemble (p1, k-rule k ≥ 2 of 5 raters, min_kept = 2 as amended
2026-12-16) screens at least as reliably as a human expert. It produces the reference standard (human-adjudicated labels)
against which the LLM error rates of RQ1–RQ3 are measured.

**Human-error benchmark:** Wang Z, Nayfeh T, Tetzlaff J, O'Blenis P, Murad MH
(2020). *Error rates of human reviewers during abstract screening in
systematic reviews.* PLoS ONE 15(1):e0227742,
doi:10.1371/journal.pone.0227742. Across 329,332 dual-reviewer abstract
screening decisions, Wang et al. report a **total human abstract-screening
error rate of 10.76% (95% CI 7.43–14.09%)**, and conclude that screening error
rates similar to humans may be adequate for a systematic review. That number is
the external yardstick against which both the human reviewers and the LLM
ensemble in this study are compared (§7, §9).

## 2. Why stratified sampling

The p1 ensemble resolves the corpus to **~1% kept / 99% out-of-scope**
(51 kept of 4,992 complete rows). Proportional sampling of a ~170-paper sample
would yield ~2 kept papers and essentially no boundary (k = 2) papers — a
useless confidence interval on the recall-critical false-exclusion rate, where
the consequential in/out decisions actually live. Stratified sampling instead
samples each decision-relevant stratum deliberately and **recovers population
rates by prevalence weighting**:

```
error_rate_pop = Σ_h  W_h · error_rate_h
```

where `W_h` is the stratum's proportion in the corpus (`N_h / N_complete`) and
`error_rate_h` is the human error rate measured within stratum `h` (§7). The
K and B strata are fully sampled (sampling fraction 1.0), so their stratum
error rates carry **zero sampling variance** — the weighted population CI is
dominated by the O stratum alone, which is what the sample size targets (§4).

## 3. Strata

Strata are defined by the p1 ensemble k-value (k = in-scope + hybrid votes
over the 5 family-distinct raters, `llm_consensus` at `prompt_id='p1'`,
k-rule: kept ⇔ k ≥ 3, out-of-scope ⇔ k ≤ 2, incomplete ⇔ n_total < 5).
**Reference prompt: p1** (the designated consensus prompt, Decision 15 /
user direction 2026-12-14).

| Stratum | Definition (p1) | Corpus count | Pool after gold exclusion | Sampled | Sampling fraction |
|---|---|---|---|---|---|
| **K** (kept) | consensus `kept`, k ≥ 3 | 51 | **24** | 24 (ALL) | 1.0 |
| **B** (boundary) | consensus `out-of-scope`, k = 2 | 17 | **17** | 17 (ALL) | 1.0 |
| **O** (confident-out) | consensus `out-of-scope`, k ≤ 1 (k = 0: 4808, k = 1: 116) | 4,924 | **4,901** | 131 (SRS) | 131/4901 = 0.02673 |
| **Total** | — | 4,992 complete rows | **4,942** | **172** | — |

Corpus-wide p1 k-tally (verified against the DB by the draw script before any
write): kept = 51 (k = 3: 6, k = 4: 7, k = 5: 38), k = 2: 17, k = 0: 4,808,
k = 1: 116; 4,992 complete rows, 0 incomplete at p1.

Gold-overlap accounting (how the pools are derived): all 50 gold papers are
present in the p1 corpus (27 resolve kept, 0 resolve k = 2, 23 resolve k ≤ 1);
pool = corpus stratum − gold papers in that stratum (51 − 27 = 24, 17 − 0 = 17,
4,924 − 23 = 4,901; total 4,942).

**Why K and B are fully sampled:** the borderline papers are exactly where the
consequential in/out decisions live — a false exclusion of a kept paper (K) or
a false inclusion of a near-miss (B) is the error class the thesis cares about
most (recall is the primary screening metric). Full sampling gives zero
sampling variance within those strata, so their error rates are exact and the
population CI is driven entirely by the O stratum, where a random sample is
both sufficient and economical.

## 4. Sample-size derivation (O stratum)

**Formula** (finite-population SRS size for a stratum weight W_O, target
half-width H on the prevalence-weighted population rate, planning error rate
p):

```
n_O = [ H^2 / (z^2 · W_O^2 · p·(1−p)) + 1/N_O ]^(−1)
```

**Inputs, each named and justified:**

- **H = 0.05** — target 95% half-width on the prevalence-weighted population
  error rate. A ±5 pp half-width is the planning precision needed to separate
  a ~10–12% error rate from the Wang benchmark band (7.43–14.09%): at H = 0.05
  the two bands just touch; at the coarser H = 0.10 they overlap uninformingly.
- **z = 1.96** — 95% normal quantile (Wald planning approximation; exact
  Clopper–Pearson CIs are computed at analysis time, §7).
- **W_O = 4,924/4,992 = 0.98638** — the O stratum's proportion of the corpus
  (the prevalence weight; it nears 1 because the screen excludes ~99% of
  papers, so the weighted rate is almost entirely the O-stratum rate).
- **p = 0.10** — planning error rate: the midpoint of Wang's 10.76% human
  abstract-screening error and the p1 ensemble's 12% error on the 50-paper
  tuning sample (6/50: 5 false exclusions + 1 false inclusion). p(1−p) is
  maximized at 0.5 and the rate is low, so using 0.10 (rather than a smaller
  guess) is deliberately conservative — it over-samples relative to the true
  variance at 10.76% or 12%.
- **N_O = 4,924** — the O stratum's corpus size (the finite population the
  finite-correction term `1/N_O` corrects against).

**Solution:**

```
n_O = [ 0.05^2 / (1.96^2 · 0.98638^2 · 0.10·0.90) + 1/4924 ]^(−1)
    = [ 0.0025 / 0.034075 + 0.0002031 ]^(−1)
    = 130.98 → 131 (ceiling)
```

The finite-correction term is immaterial (0.1% of the main term): the 4,924
population is large, so the draw is effectively an SRS of 131 with replacement-
equivalent variance. (With the post-gold pool N_O = 4,901 the value is
130.96 — the same 131; the formula's N_O is the corpus count by construction,
and the pool is used only for feasibility.)

**CI structure:** because K and B are fully sampled, the 95% CI on the
prevalence-weighted population error rate is dominated by the O stratum (the
only stratum with a sampling fraction < 1). The achieved **exact
Clopper–Pearson** CI is reported at analysis time; the Wald approximation is
used for planning only.

## 5. Gold exclusion (policy change, user direction 2026-12-15)

The 50-paper gold (`ground_truth_consensus`) is **frozen to baseline threshold
tuning only**. It is **excluded from the sample pool** and **must not be used
for any LLM validation**. Rationale: (a) the gold was labeled by the same
experts who will screen the review sample — re-presenting those 50 papers would
add memory/consistency bias to the human error rate; (b) the gold has already
driven the deterministic baseline thresholds, so it is a tuning artifact, not
an independent validation set. This supersedes the 2026-12-14 use of the gold
as an LLM cross-check (that usage remains in the historical record,
`docs/llm_consensus.md` §6; see the design-decision addendum).

## 6. Blinding

The reviewer instrument (`data/analysis/review_sample_blinded.csv`) contains
**only three columns: `row_index`, `title`, `abstract`** — titles and abstracts
exactly as stored in `papers` (LaTeX braces preserved). No paper_id, no DOI,
no model names, no LLM labels, no k, no stratum. The `row_index` values
(S001–S172) are assigned in a **seeded-shuffled order** (seed 42, same seeded
stream as the O-stratum permutation) over the whole sample, so the order is
deterministic and reveals no stratum membership.

- **No full-text lookup** during the initial pass — this mirrors Wang's
  abstract screening and the LLM's own title+abstract input, keeping the human
  and LLM error rates on the same evidence base.
- **Key custody:** the mapping index → (paper_id, stratum, k, the 5 raters' p1
  votes, p1 ensemble label) lives in `data/analysis/review_sample.json`, held
  by the analyst only. Reviewers receive the blinded CSV alone; the key is
  joined only after both reviewers' passes are locked.

## 7. Labeling contract and statistics

**Labels (3-class):** `in-scope` / `out-of-scope` / `hybrid`, exactly per
`docs/ground_truth_guidelines.md` — the same contract as the gold, so the
review-sample consensus is directly comparable to the gold consensus.
**Binary collapse for error rates:** in-scope + hybrid = kept, out-of-scope =
out (matches Wang's binary inclusion/exclusion).

**Screening procedure:** **dual independent screening by exactly 2 expert
reviewers** (the rater team is fixed at 2; no third reviewer is available).
Disagreements — the two independent 3-class labels differ — are resolved by
**consensus discussion between the two raters**, recorded as a separate
resolution step: the resolution outcome and a short note of the resolution
path are stored separately from the independent labels. This is the consensus
branch of Wang et al. 2020's own protocol, which allowed "consensus or
arbitration by a third reviewer"; with a fixed 2-rater team the consensus
branch is the applicable one. If consensus is still unattainable, the paper is
labeled `disagree` and is **EXCLUDED from the RQ0 error analysis** but
**REPORTED** (count + row list) with its stratum.

**Pre-specified statistics** (error analysis on the resolved consensus;
`disagree` rows excluded from the error analysis and reported; human–human κ
on the independent pre-resolution labels):

- **False exclusion (FE):** excluded a finally-kept paper.
- **False inclusion (FI):** kept a finally-excluded paper.
- **Error rate** = (FE + FI) / decisions, with **EXACT Clopper–Pearson 95% CIs**
  (per reviewer, per stratum, and pooled), alongside recall, precision,
  specificity, and negative predictive value (binary kept/out).
- **Human–human agreement:** Cohen's κ on both the 3-class labels and the
  binary collapse, computed on the **independent pre-resolution labels** (not
  the resolved labels — so the agreement estimate is not inflated by the
  resolution).
- **LLM-vs-human contrasts:** **exact McNemar** for each paired
  LLM-actor-vs-human contrast on the same papers (ensemble vs each reviewer;
  per-rater vs reviewer contrasts as secondary).
- **Prevalence-weighted population error rate** = Σ_h W_h · error_rate_h
  (W_h = corpus stratum proportion, §2) — the Wang-comparable quantity —
  reported **alongside** the unweighted sample rate. Benchmark row:
  **Wang 10.76% (95% CI 7.43–14.09%)**.

## 8. Pre-registered interpretation criterion

**Locked before any human screens; no post-hoc revision.**

The claim *"the LLM ensemble (p1, k-rule k ≥ 2) screens at least as reliably as
a single human expert on this corpus"* **HOLDS iff** the ensemble's
prevalence-weighted error rate is (a) within the 95% CI range spanned by the
two human reviewers' weighted error rates, or (b) at or below the worse human
reviewer's point estimate. **Otherwise** the LLM's defensible role is **triage
assistance rather than substitution**.

## 9. Caveats

- **Abstract-level resolved reference vs Wang's full-text final included
  list** — the Wang benchmark is an adequacy yardstick (human abstract-screen
  error), not a same-distribution test; we compare error *rates*, not final
  included lists.
- **Prevalence mismatch** — ~1% kept here vs ~18% abstract inclusion in Wang's
  corpus, so absolute rates are not directly comparable across studies; the
  **within-study human-vs-LLM contrast is the primary claim** (same corpus,
  same evidence, same labels).
- **CI width at n ≈ 172** — the pooled sample is dominated by O-stratum
  papers, so stratum-specific (K/B) rates are exact but the weighted CI is
  still O-driven; small FE/FI counts in K/B shift the weighted rate more than
  naive pooling suggests.
- **The resolved consensus is itself an estimate** — human–human κ (on the
  independent pre-resolution labels) is reported; the reference standard is
  the best available, not ground truth.
- **Dual-erroneous-exclusion blind spot** — shared with Wang: if both human
  reviewers miss the same paper and the consensus discussion does not surface it, it is
  invisible to the error rate; the K/B full-sampling and per-rater McNemar contrasts are the
  mitigations, not a cure.
- **5 raters, temperature = 0, run = 1** — the consensus design's
  prompt-sensitivity analysis (5 prompts × 6 models, `docs/llm_consensus.md`)
  substitutes for the ≥3-run replication the locked protocol would otherwise
  demand; run-to-run stability is quantified at the prompt-variant level.

## 10. Reproducibility

- **Draw command:**
  `python scripts/draw_review_sample.py --db results.db --out-dir data/analysis --n-o 131 --seed 42`
  (reads `results.db` read-only; single write = the `review_sample` upsert via
  the repo's normal v10 migration path; hard-fails on any invariant before
  writing — gold integrity 50 = 16/15/19/0, p1 completeness 4,992 with the
  locked k-tally, gold ⊂ p1 corpus, pool arithmetic, disjointness).
- **Ingest (Step 3, planned, two-stage):** `puf eval review-ingest` — stage 1
  reads the two reviewers' independently labeled CSVs into `review_sample_labels`
  (per-reviewer independent labels); stage 2 reads a separate resolution file
  (resolution outcome + a short note of the resolution path) for the
  disagreement rows and writes `review_sample_consensus` (agreed /
  consensus-resolved / disagree).
- **Consensus analysis:** `python scripts/consensus_analysis.py --db results.db`.
- **Seed: 42** — one seeded stream drives both the O-stratum permutation
  (sorted O pool shuffled, first 131 taken) and the blinded row-index shuffle.
- **Tier nestability:** an up-tier (larger n_O) takes further papers from the
  **same permutation** — no re-draw. The 131-draw is the exact prefix of any
  later 200-draw, etc.
- **Committed artifacts:** `data/analysis/review_sample.json` and
  `data/analysis/review_sample_blinded.csv` are committed; two runs with the
  same DB and parameters produce byte-identical artifacts except `drawn_at`.

## 11. Roles of the files

| File | Role |
|---|---|
| `data/analysis/review_sample_blinded.csv` | **Reviewer instrument** — `row_index,title,abstract` only; the only thing reviewers see. |
| `data/analysis/review_sample.json` | **Analyst key + manifest** — strata, k, the 5 raters' p1 votes, ensemble label, seed, pool/corpus counts, sampling parameters; held by the analyst only. |
| `results.db` → `review_sample` | **Canonical sample rows** — paper_id, stratum, k, prompt_id, draw_seed, drawn_at (schema v10); labels and consensus land here in Step 3. |

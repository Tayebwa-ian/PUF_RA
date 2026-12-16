# Decision-15 LLM-Consensus Labeling & Inter-Rater Agreement

Canonical results home for the **Decision 15** 5-rater LLM-consensus labeling
(`docs/design_decisions.md`), its inter-rater agreement statistics, and the
downstream inputs to the stratified human-review sample design. Per the repo
convention, per-model / per-prompt LLM classification results live in their own
`docs/*.md` file with citations to prewritten SQL statement numbers
(`docs/prewritten_sql_statements.md`). The original numbers were computed on
**2026-12-14** under the pre-amendment k-rule (kept ⇔ k ≥ 3) and cross-checked
against the analysis report `data/analysis/llm_consensus_analysis.md`. The
report was **REGENERATED 2026-12-16** under the amended k-rule (kept ⇔ k ≥ 2,
Decision 15 Addendum 2026-12-16); every number below is from the regenerated
artifact (sections 0–7, all self-checks OK).

## 1. Purpose & provenance

This doc records, for the designated prompt **p1** and for all five prompts
(p1–p5, computed for comparison per user direction 2026-12-14): the
**Decision-15 consensus labeling** (k-rule resolution of the 5 raters' raw
votes per paper); the **inter-rater agreement** statistics (Fleiss' κ overall
+ per class, Krippendorff's α, pairwise raw agreement, two-model McNemar); the
**per-model** leniency / cross-prompt-stability profile; the
**reasoning-vs-non-reasoning** contrast; the **consensus robustness** across
prompts; the **gold cross-check** (50 human-labeled papers); the **disagreement
entropy** triage list; and the **sample-design inputs** (stratum sizes).

**Provenance.** Results are persisted in the `results.db` **v9** tables:
`llm_consensus_votes` (**124,799** rows) and `llm_consensus` (**24,960** rows).
Exactly **1** row is `incomplete`: **paper 4973** at **p3**, where
`llama-4-scout` is missing its p3 vote (3-retry budget exhausted) — correctly
left incomplete by the k-rule (never silently resolved). Computed 2026-12-14.
**p1 = recommended designated prompt** (see §2).

**Reproducible via:**

```bash
# Per-prompt consensus + agreement (one prompt per invocation; --store persists)
puf eval consensus --prompt-id p1 --db results.db --store      # ... p2 .. p5
# Full read-only analysis report (self-checks the step-4 numbers on every run)
python scripts/consensus_analysis.py --db results.db
# Artifacts: data/analysis/llm_consensus_analysis.md / .json
```

Prewritten SQL statements **27–33** reproduce the SQL-derivable numbers; each
section below cites its statement.

## 2. Panel & designated prompt

**Rater panel (5 family-distinct models):** `qwen38-27b`, `gemma4-31b-it`,
`gpt-oss-120b`, `mistral-small-4`, `llama-4-scout` (nemotron-3-super excluded
per Decision 18).

**Reasoning-capability grouping** (source: model serving configuration,
`scripts/consensus_analysis.py` §4 comment):

- **REASONING** = {`qwen38-27b` (server-side thinking always on), `gpt-oss-120b`
  (medium reasoning-effort default)}
- **NON-REASONING** = {`gemma4-31b-it`, `mistral-small-4`, `llama-4-scout`}

**Recommended designated prompt: p1** — the zero-shot baseline variant. Four
data-backed reasons:

1. **Fully complete 5/5 rater panel.** p1 is the only prompt with zero
   incomplete papers; the sole grid gap in the whole p1–p5 × 5-rater grid is
   `llama-4-scout` at **p3** (paper 4973).
2. **Kept prevalence is mid-range and prompt-stable.** kept = **68** at p1
   (amended k-rule), within the 61–72 range across prompts (~1.2–1.4% of the
   4,992 corpus), so the designated-prompt choice does not materially move the
   stratified-sampling population.
3. **Inter-rater agreement in range.** Fleiss' overall κ = **0.5744** at p1,
   within the 0.5402–0.7092 range across prompts (§5).
4. **Clean sensitivity analysis.** Anchoring downstream human-review allocation
   to the simplest (zero-shot) prompt makes p2–p5 a clean sensitivity analysis
   of prompt sensitivity (§9).

## 3. Method (pre-specified)

- **k-rule.** **k** = (# rater votes in-scope) + (# rater votes hybrid), the
  number of "physical" votes (out-of-scope votes = 5 − k). The rule is **total**:
  it resolves all 21 possible order-insensitive vote splits of 5 votes, including
  `2-2-1` (e.g. 2 in + 2 hybrid + 1 out → k=4 → kept). **As amended 2026-12-16
  (Decision 15 Addendum): k ≥ 2 → kept (hybrid); k ≤ 1 → out-of-scope** — the
  k=2 stratum is now auto-kept; `incomplete` handling is unchanged (n_total < 5,
  k NULL). The pre-amendment rule (k ≥ 3 → kept; k ≤ 2 → out-of-scope) remains
  reachable via `puf eval consensus --min-kept 3`. `in-scope` never appears as a
  consensus stratum; the design is effectively 2-stratum (kept vs out-of-scope).
- **Incomplete handling.** If any rater vote is missing (n_total < 5), the row is
  `incomplete` with **k NULL** — never silently resolved.
- **Statistics on raw votes only, never resolved labels, over complete papers
  only** (n_excluded_incomplete reported alongside).
- **Tests:** exact McNemar (`p_exact`, primary) for paired kept-vs-out contrasts;
  Fisher exact for the pooled and per-prompt group × kept 2×2; Mann–Whitney U
  with tie correction for the reasoning-token association; Holm–Bonferroni across
  each multiple-comparison family. Implementations in `src/consensus.py`:
  `apply_k_rule`, `resolve_corpus`, `collect_votes`, `fleiss_kappa`,
  `krippendorff_alpha`, `pairwise_confusion`, `mcnemar`, `fisher_exact`,
  `mann_whitney_u`, `holm_bonferroni`, `shannon_entropy`.

## 4. Consensus distribution per prompt

SQL **statement 27**.

| prompt | kept | out-of-scope | incomplete | k=0 | k=1 | k=2 | k=3 | k=4 | k=5 |
|---|---|---|---|---|---|---|---|---|---|
| p1 | 68 | 4924 | 0 | 4808 | 116 | 17 | 6 | 7 | 38 |
| p2 | 72 | 4920 | 0 | 4798 | 122 | 21 | 4 | 9 | 38 |
| p3 | 69 | 4922 | 1 | 4869 | 53 | 15 | 7 | 1 | 46 |
| p4 | 61 | 4931 | 0 | 4799 | 132 | 12 | 4 | 12 | 33 |
| p5 | 61 | 4931 | 0 | 4864 | 67 | 12 | 3 | 8 | 38 |

Kept prevalence is 61–72 (~1.2–1.4% of the corpus) under the amended k-rule. The
k-mass is concentrated at **k=0** (4,798–4,869 papers) with a thin decision
boundary now at **k=1** (53–132 out-of-scope) and **k=2** (12–21 **auto-kept**);
the k=2 stratum moved from the out-stratum priority to the auto-kept set. The
k=1/k=2 boundary **is** the human-review allocation target (Decision 15 items
6–7, amended: oversample kept, undersample out-of-scope, prioritize the k=2
auto-kept and k=1 out-of-scope boundary papers).

## 5. Inter-rater agreement

Per-prompt Fleiss' κ (overall + per class) and Krippendorff's α (α equals
overall κ per prompt because every complete paper has exactly 5 raters):

| prompt | Fleiss overall | κ in-scope | κ out-of-scope | κ hybrid | Krippendorff α |
|---|---|---|---|---|---|
| p1 | 0.5744 | 0.4907 | 0.5856 | 0.7537 | 0.5744 |
| p2 | 0.5609 | 0.4819 | 0.5740 | 0.7195 | 0.5609 |
| p3 | 0.7092 | 0.6637 | 0.7391 | 0.7087 | 0.7092 |
| p4 | 0.5402 | 0.4571 | 0.5522 | 0.7411 | 0.5402 |
| p5 | 0.6690 | 0.5996 | 0.6932 | 0.7465 | 0.6690 |

Pooled (5-prompt) raw 3-class vote agreement per rater pair:

| rater pair | raw agreement | | rater pair | raw agreement |
|---|---|---|---|---|
| qwen–gemma | 0.9960 | | gpt-oss–mistral | 0.9945 |
| qwen–gpt-oss | 0.9986 | | gpt-oss–llama | 0.9781 |
| qwen–mistral | 0.9943 | | mistral–llama | 0.9787 |
| qwen–llama | 0.9778 | | gemma–gpt-oss | 0.9968 |
| gemma–mistral | 0.9932 | | gemma–llama | 0.9778 |

**Findings.** (a) Agreement is high on raw votes but only **moderate** on κ
(0.54–0.71). (b) Per-class κ is **lowest for in-scope** (0.4571–0.6637) and
**highest for hybrid** (0.7087–0.7537) — the panel separates "clearly not
physical" easily and splits on borderline physical papers (the recall-critical
class). (c) **llama-4-scout's** four pairs (0.9778–0.9787) sit below the other
six (0.9932–0.9986) — llama is the outlier rater.

## 6. Per-model analysis

**Leniency ranking** (report §1; kept-rate = in-scope + hybrid votes over the
rater's votes, all 5 prompts; panel-mean kept-rate **0.0147**):

| rank | model | kept_rate | Δ vs panel mean |
|---|---|---|---|
| 1 | llama-4-scout | 0.0296 | +1.4993 pp |
| 2 | gemma4-31b-it | 0.0125 | −0.2116 pp |
| 3 | mistral-small-4 | 0.0120 | −0.2677 pp |
| 4 | gpt-oss-120b | 0.0099 | −0.4720 pp |
| 5 | qwen38-27b | 0.0092 | −0.5481 pp |

**Cross-prompt stability** (report §2; exact McNemar on kept-vs-out per prompt
pair, Holm across 50):

- **qwen38-27b, gemma4-31b-it, gpt-oss-120b** — stable kept-sets: kept-set
  Jaccard 0.86–0.98 and **0/10** prompt pairs survive Holm.
- **mistral-small-4** — prompt-sensitive: **5/10** pairs survive Holm; p3 inflates
  its kept to **81** vs 44–61 elsewhere.
- **llama-4-scout** — prompt-sensitive: **6/10** pairs survive Holm; kept ranges
  **100–180**; p3 is its most conservative prompt (100), p4 its most lenient (180).

## 7. Two-model pairwise

All 10 rater pairs × 5 prompts (exact McNemar, Holm across 50; pooled n10−n01 =
Σ over prompts, positive = first-named keeps more; raw agreement = fraction of
papers where the two 3-class votes are equal, pooled) — report §3:

| rater pair | pooled n10−n01 | more lenient | min p_exact | min p_holm | n_sig/5 | raw agreement |
|---|---|---|---|---|---|---|
| qwen vs gemma | −84 | gemma4-31b-it | 0.0000 | 0.0000 | 5 | 0.9960 |
| qwen vs gpt-oss | −19 | gpt-oss-120b | 0.0312 | 0.4375 | 0 | 0.9986 |
| qwen vs mistral | −70 | mistral-small-4 | 0.0000 | 0.0000 | 1 | 0.9943 |
| qwen vs llama | −511 | llama-4-scout | 0.0000 | 0.0000 | 5 | 0.9778 |
| gemma vs gpt-oss | 65 | gemma4-31b-it | 0.0000 | 0.0004 | 5 | 0.9968 |
| gemma vs mistral | 14 | gemma4-31b-it | 0.0003 | 0.0075 | 2 | 0.9932 |
| gemma vs llama | −427 | llama-4-scout | 0.0000 | 0.0000 | 5 | 0.9778 |
| gpt-oss vs mistral | −51 | mistral-small-4 | 0.0000 | 0.0000 | 1 | 0.9945 |
| gpt-oss vs llama | −492 | llama-4-scout | 0.0000 | 0.0000 | 5 | 0.9781 |
| mistral vs llama | −441 | llama-4-scout | 0.0000 | 0.0000 | 4 | 0.9787 |

**Findings.** **llama-4-scout** keeps significantly more than every other rater on
(nearly) every prompt (pooled n10−n01 −427 to −511; 4–5/5 prompts significant
after Holm). The two reasoning models **qwen vs gpt-oss are statistically
indistinguishable** (0/5 survive Holm). **qwen38-27b** is the most conservative
rater relative to all others (loses every pairwise contrast it is in).

## 8. Reasoning vs non-reasoning

**H1:** reasoning-capable raters (qwen38-27b, gpt-oss-120b) keep a different
fraction of papers than non-reasoning raters (gemma4-31b-it, mistral-small-4,
llama-4-scout).

**Pooled Fisher** (report §4a): reasoning kept **477 / 49,920 = 0.9555%** vs
non-reasoning **1,352 / 74,879 = 1.8056%**; **p < 0.0001**, **OR 0.5247**.

**Per prompt** (Fisher exact, Holm across 5) — all 5 significant:

| prompt | r_kept | r_not | nr_kept | nr_not | p_value |
|---|---|---|---|---|---|
| p1 | 96 | 9888 | 290 | 14686 | 0.0000 |
| p2 | 100 | 9884 | 302 | 14674 | 0.0000 |
| p3 | 95 | 9889 | 243 | 14732 | 0.0000 |
| p4 | 92 | 9892 | 289 | 14687 | 0.0000 |
| p5 | 94 | 9890 | 228 | 14748 | 0.0001 |

**Model-pair McNemar** (6 reasoning×non-reasoning pairs × 5 prompts = 30 tests,
Holm across 30). Significant pattern: every **qwen-vs-gemma** and
**gpt-oss-vs-gemma** prompt is significant (10/10); **qwen/gpt-oss-vs-mistral**
only at **p3** (2/10); **all reasoning-vs-llama** prompts are significant
(10/10). Total 22/30 survive Holm.

**Reasoning-token association** (Mann–Whitney U within each reasoning model,
kept vs out-of-scope, per prompt; Holm across 10): **10/10 significant**,
rank-biserial **r 0.80–0.93**; kept papers' median reasoning tokens exceed the
out-of-scope median (report §4d: e.g. qwen38-27b p3 618 vs 143, gpt-oss-120b p2
174 vs 66) — within each reasoning model, deeper thinking is associated with
keeping.

**Interpretation (factual).** The raw reasoning-vs-non-reasoning contrast is
materially driven by **llama-4-scout** — the one lenient non-reasoning rater,
whose 2.96% kept-rate alone exceeds the pooled reasoning rate (0.9555%). The
supported statement is therefore: *the lenient outlier rater is non-reasoning,
and within the reasoning models thinking depth strongly predicts keeping* — not
that "reasoning per se changes kept-rate." **Confound:** family, size, and
reasoning capability are not separable in a 5-rater panel.

## 9. Consensus robustness across prompts

Over 4,992 papers (5 consensus rows each): **stable-kept** (kept under all 5) =
**52**; **stable-out** (out-of-scope under all 5) = **4,901**; their
intersection is empty (report §5). Distribution of papers kept under exactly m
prompts:

| kept under exactly m | 0 | 1 | 2 | 3 | 4 | 5 |
|---|---|---|---|---|---|---|
| count | 4902 | 20 | 6 | 9 | 3 | 52 |

**38 papers flip** their consensus label between prompts (SQL **statement 31**
computes the same stable-kept / kept-under-1–4 sets; its recorded output is the
pre-amendment historical values):

| paper_id | p1 | p2 | p3 | p4 | p5 |
|---|---|---|---|---|---|
| 23 | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) | kept(k=2) |
| 131 | out-of-scope(k=1) | out-of-scope(k=1) | out-of-scope(k=0) | out-of-scope(k=1) | kept(k=2) |
| 564 | out-of-scope(k=0) | out-of-scope(k=0) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=0) |
| 834 | kept(k=2) | kept(k=2) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=1) |
| 1041 | kept(k=2) | kept(k=2) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=0) |
| 1063 | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) | kept(k=2) |
| 1067 | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) |
| 1068 | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) |
| 1117 | out-of-scope(k=0) | out-of-scope(k=0) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=0) |
| 1118 | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) |
| 1155 | kept(k=3) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) |
| 1162 | out-of-scope(k=1) | out-of-scope(k=1) | out-of-scope(k=0) | out-of-scope(k=1) | kept(k=2) |
| 1177 | kept(k=2) | kept(k=2) | kept(k=2) | kept(k=2) | out-of-scope(k=0) |
| 1253 | kept(k=2) | kept(k=2) | out-of-scope(k=0) | kept(k=2) | out-of-scope(k=1) |
| 1362 | out-of-scope(k=1) | out-of-scope(k=0) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=0) |
| 1554 | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=1) | out-of-scope(k=1) |
| 1658 | kept(k=2) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) | out-of-scope(k=0) |
| 1663 | kept(k=3) | kept(k=3) | kept(k=3) | kept(k=2) | out-of-scope(k=0) |
| 1677 | out-of-scope(k=0) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=0) |
| 1697 | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) |
| 1735 | kept(k=2) | kept(k=2) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) |
| 1739 | out-of-scope(k=1) | out-of-scope(k=1) | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) |
| 1780 | kept(k=2) | kept(k=2) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) |
| 1787 | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) | out-of-scope(k=1) |
| 1877 | out-of-scope(k=0) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=0) | out-of-scope(k=0) |
| 1911 | kept(k=2) | kept(k=2) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=1) |
| 1933 | out-of-scope(k=0) | out-of-scope(k=0) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=0) |
| 1942 | kept(k=2) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=1) | out-of-scope(k=0) |
| 2021 | kept(k=2) | kept(k=2) | kept(k=3) | kept(k=2) | out-of-scope(k=0) |
| 2064 | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=0) | out-of-scope(k=0) | out-of-scope(k=0) |
| 2104 | kept(k=2) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) |
| 2111 | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) | kept(k=2) |
| 2145 | out-of-scope(k=0) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=1) | out-of-scope(k=0) |
| 2153 | kept(k=2) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) | out-of-scope(k=1) |
| 2183 | out-of-scope(k=1) | out-of-scope(k=1) | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) |
| 3116 | out-of-scope(k=0) | kept(k=2) | out-of-scope(k=0) | out-of-scope(k=0) | out-of-scope(k=0) |
| 3143 | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=1) |
| 4330 | out-of-scope(k=1) | out-of-scope(k=1) | kept(k=2) | out-of-scope(k=1) | out-of-scope(k=0) |

Paper **4973** (p3) is incomplete (`llama-4-scout` vote missing) and is never
counted as kept or out-of-scope.

## 10. Gold cross-check (p1) — SUPERSEDED (historical note)

> **SUPERSEDED (2026-12-16).** Per the 2026-12-15 gold policy (**Decision 21**),
> the 50-paper gold is **frozen to baseline threshold tuning only** and is
> **NOT used for LLM validation**. The numbers below are retained **solely as
> the provenance of the original 2026-12-14 report** (computed under the
> pre-amendment k ≥ 3 rule); do **not** interpret them as LLM performance.

The 50-paper human gold (discovered from `ground_truth_consensus`, not
hard-coded): **16 in-scope / 15 hybrid / 19 out-of-scope**; gold-kept
(in-scope + hybrid) = **31**.

**2×3 table** (rows = p1 consensus; cols = gold class) — SQL **statement 30**:

| p1 consensus | in-scope | hybrid | out-of-scope | row total |
|---|---|---|---|---|
| kept | 15 | 11 | 1 | 27 |
| out-of-scope | 1 | 4 | 18 | 23 |

Binary kept-vs-kept over the 50: **Cohen's κ = 0.7537**; recall of the 31
gold-kept = **0.8387** (26/31); precision = **0.9630**.

**Collective blind spot** (SQL **statement 33**) — the 5 gold-kept papers the
p1 consensus calls out-of-scope (raw p1 votes):

| paper_id | gold | k | qwen | gemma | gpt-oss | mistral | llama |
|---|---|---|---|---|---|---|---|
| 89 | hybrid | 0 | out | out | out | out | out |
| 1044 | hybrid | 0 | out | out | out | out | out |
| 1053 | in-scope | 1 | out | out | out | in-scope | out |
| 1117 | hybrid | 0 | out | out | out | out | out |
| 1659 | hybrid | 0 | out | out | out | out | out |

These are the papers the **full panel missed** — precisely what the Decision-15
stratified human review must target.

**Per-rater vs gold** (p1 votes; binary kept-vs-gold-kept κ + recall of the 31):

| rater | κ | recall | n_correct |
|---|---|---|---|
| qwen38-27b | 0.6753 | 0.7742 | 24/31 |
| gemma4-31b-it | 0.7537 | 0.8387 | 26/31 |
| gpt-oss-120b | 0.7144 | 0.8065 | 25/31 |
| mistral-small-4 | 0.7537 | 0.8387 | 26/31 |
| llama-4-scout | 0.7537 | 0.8387 | 26/31 |

Per-rater 3×3 confusion matrices (rater vote row × gold class column; report §6d):

| qwen38-27b | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 13 | 0 | 1 |
| hybrid | 0 | 11 | 0 |
| out-of-scope | 3 | 4 | 18 |

| gemma4-31b-it | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 15 | 0 | 0 |
| hybrid | 0 | 11 | 1 |
| out-of-scope | 1 | 4 | 18 |

| gpt-oss-120b | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 14 | 0 | 0 |
| hybrid | 0 | 11 | 1 |
| out-of-scope | 2 | 4 | 18 |

| mistral-small-4 | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 15 | 0 | 0 |
| hybrid | 0 | 11 | 1 |
| out-of-scope | 1 | 4 | 18 |

| llama-4-scout | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 15 | 2 | 0 |
| hybrid | 0 | 9 | 1 |
| out-of-scope | 1 | 4 | 18 |

**Note.** llama's leniency costs nothing on gold recall (it misses none of the
31). qwen is the most conservative rater and misses the most (7/31). The
consensus recall (0.8387) **ties the best single raters** — the panel adds no
recall over the best rater on this 50-paper sample; its value is the structured
disagreement evidence (§5–§8) and the blind-spot list above.

## 11. Disagreement entropy (p1) & human-review triage

Shannon entropy (bits) of the 3-class vote-count distribution, p1, complete
papers only (4,992): **min 0.0000 / median 0.0000 / p90 0.0000 / max 1.5219**.
Mean by consensus stratum: **kept 0.4640 (n=68)** vs **out-of-scope 0.0170
(n=4,924)**. The top-20 highest-entropy papers are the priority human-review
candidate list (SQL **statement 32** documents the pre-amendment k∈{2,3}
boundary — see its Historical note):

| paper_id | title | in/hybrid/out | entropy | consensus |
|---|---|---|---|---|
| 1959 | Side channel modeling attacks on 65nm arbiter {PUFs} exploiting {CMOS} device n… | 2/1/2 | 1.5219 | kept |
| 172 | PhasePrint: Exposing Cloud FPGA Fingerprints by Inducing Timing Faults at Runti… | 1/1/3 | 1.3710 | kept |
| 1658 | Reversible {Logic}-based {RO}-{PUF} {Architecture} with {Enhanced} {Security} {… | 1/1/3 | 1.3710 | kept |
| 2156 | {PUFs} {Physical} {Learning}: {Accelerating} the {Enrollment} via {Delay}-{Base… | 1/3/1 | 1.3710 | kept |
| 23 | Attacking the Protections of Hardware using Trojan-Assisted Meta Attacks | 2/0/3 | 0.9710 | kept |
| 834 | Hybrid side-channel/machine-learning attacks on PUFs: a new threat? | 0/2/3 | 0.9710 | kept |
| 1041 | {PUFMon}: {Security} monitoring of {FPGAs} using physically unclonable functions | 2/0/3 | 0.9710 | kept |
| 1073 | A {Spintronics} {Memory} {PUF} for {Resilience} {Against} {Cloning} {Counterfei… | 2/0/3 | 0.9710 | kept |
| 1123 | Early {RTL} {Analysis} for {SCA} {Vulnerability} in {Fuzzy} {Extractors} of {Me… | 3/0/2 | 0.9710 | kept |
| 1155 | Testing {Techniques} for {Hardware} {Security} | 3/0/2 | 0.9710 | kept |
| 1177 | A {SC} {PUF} {Standard} {Cell} {Used} for {Key} {Generation} and {Anti}-{Invasi… | 2/0/3 | 0.9710 | kept |
| 1253 | The {Key} is {Left} under the {Mat}: {On} the {Inappropriate} {Security} {Assum… | 2/0/3 | 0.9710 | kept |
| 1333 | Capture the {Pulse}: {Impact} of {FPGA} {Resource} {Utilization} on {EM} {Fault… | 2/0/3 | 0.9710 | kept |
| 1336 | Harmonic {Response} of {Ring} {Oscillators} under {Single} {ElectroMagnetic} {P… | 3/0/2 | 0.9710 | kept |
| 1663 | Side-{Channel} {Resistance} {Evaluation} {Method} using {Statistical} {Tests} f… | 3/0/2 | 0.9710 | kept |
| 1735 | Hardware {Trojan} {Detection} employing {Machine} {Learning}, {Physical} {Unclo… | 0/2/3 | 0.9710 | kept |
| 1767 | Effect of {Aging} on {PUF} {Modeling} {Attacks} based on {Power} {Side}-{Channe… | 0/3/2 | 0.9710 | kept |
| 1780 | Veritas-{PUF}: {A} {Countermeasure} against {X}-{Ray} {Tampering} and {Side} {C… | 2/0/3 | 0.9710 | kept |
| 1911 | Hybrid side-channel/machine-learning attacks on {PUFs}: {A} new threat? | 0/2/3 | 0.9710 | kept |
| 1942 | Electromagnetic analysis on ring oscillator-based true random number generators | 2/0/3 | 0.9710 | kept |

## 12. Sample-design inputs (Decision 15 stratification)

Per-prompt stratum sizes (SQL **statement 27**):

| prompt | kept | out-of-scope | incomplete | k=1 out | k=2 kept |
|---|---|---|---|---|---|
| p1 | 68 | 4924 | 0 | 116 | 17 |
| p2 | 72 | 4920 | 0 | 122 | 21 |
| p3 | 69 | 4922 | 1 | 53 | 15 |
| p4 | 61 | 4931 | 0 | 132 | 12 |
| p5 | 61 | 4931 | 0 | 67 | 12 |

Under the amended rule the **k=2 kept** papers (12–21 per prompt) are the
auto-kept boundary stratum; the **k=1 out-of-scope** papers (53–132 per prompt)
are the out-stratum priority. The full boundary id lists live in
`data/analysis/llm_consensus_analysis.json` (key `sample_design`) and are
reproduced by SQL **statement 32** for p1 (which documents the pre-amendment
k∈{2,3} boundary — see its Historical note). **Sampling weights**
(`w = population_stratum_size / sample_stratum_size`) are to be computed at
sampling time from these stratum sizes — not pre-specified here.

The review-sample strata were re-baselined under the amended rule — see the
re-baselining addendum in `docs/review_sample_protocol.md` (separate step).

## 13. Limitations

- **(a)** run_index=1, temperature=0, one vote per rater per paper. The
  ≥3-run replication protocol of the screening evaluation does **not** apply to
  the consensus labels — consensus stability across prompts (§9) is used as the
  sensitivity analysis instead.
- **(b)** Paper **4973** is missing its `llama-4-scout` p3 vote (3-retry budget
  exhausted) — left incomplete by design.
- **(c)** The 50-paper gold is a small validation sample: per-rater recall CIs
  are wide, and κ = 0.7537 is an estimate, not a guarantee.
- **(d)** Cross-model confounds — family × size × reasoning capability are not
  separable in a 5-rater panel.
- **(e)** The reasoning-capability grouping is a coarse proxy (qwen thinking
  always on server-side; gpt-oss medium reasoning effort).
- **(f)** The consensus is a **screening aid, not ground truth**: its 5
  gold-missed papers (§10) are recall failures to be captured by human review.

## 14. Reproducibility

```bash
puf eval consensus --prompt-id p1 --db results.db --store   # p1..p5
python scripts/consensus_analysis.py --db results.db
```

The amended rule (kept ⇔ k ≥ 2) is the CLI default; the **pre-amendment k ≥ 3
rule remains available for audit re-runs** via
`puf eval consensus --prompt-id <pX> --db results.db --store --min-kept 3`.

Prewritten SQL statements **27–33** reproduce the SQL-derivable tables. The
analysis script's **section 0** hard-asserts the step-4 reference numbers on
every run (fresh per-prompt totals must match the CLI values exactly; Fleiss
overall κ within 5e-5; fresh resolution must match the stored `llm_consensus`
table row-by-row; table counts 124,799 votes / 24,960 consensus). `results.db`
and `data/` are gitignored; the numbers in this doc were regenerated on
**2026-12-16** under the amended k-rule (original computation 2026-12-14 under
the pre-amendment k ≥ 3 rule).

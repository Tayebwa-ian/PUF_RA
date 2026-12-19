# TASK-035 HANDOFF — RQ0 (LLM-vs-human screening error) + consensus RQ suite

**Purpose:** self-contained handoff so a new orchestrator session can resume TASK-035 without losing context. Read top-to-bottom, then `AGENTS.md` ("Research aim & locked design decisions"), then start at §6 (remaining tasks), beginning with **Task T1**.

**Operating mode:** execute one task at a time; one subagent dispatch per task (split large ones where noted); stop and report after each; commit+push at each major step (pre-approved per the user's standing instruction — confirm the first commit with the user on wake). This document is committed to the repo root.

---

## 1. Current state (verified 2026-12-17)

**Git:**
- `HEAD == origin/main == 14d3734edab044151ecddaeb8d049bb03237d1f0` (branch `main`, pushed).
- Working tree clean except: `?? data/llm_eval_summary.md` (NEVER commit — standing rule).
- `results.db`, `data/evals/*` are gitignored.

**Session commits (oldest → newest):**
- `6b4b8bc` — pre-session HEAD (Decision-15 consensus work, prior session)
- `dd01b3f` — S1: review-sample schema v10
- `edd7802` — S2: stratified sample draw + pre-registered protocol
- `d46ae05` — S9a: k-rule amended to k>=2 (engine + tests + CLI + Decision-15 addendum + protocol actor amendment)
- `972d3a3` — S9b1: re-store consensus under k>=2 + retire gold cross-check + sync docs
- `08babe5` — S9b2: re-baseline sample (287) + schema v11 + protocol re-baselining addendum
- `14d3734` — S3a+S3b: RQ0 statistics (exact_binomial_ci / cohens_kappa / screening_errors) + two-stage review-ingest + CLI

**Test baseline: `484 passed / 0 failed`** (green at HEAD). Full suite ~8–11 min (subprocess MCP/CLI tests are slow — pre-existing, not a regression).

---

## 2. Locked policies (govern ALL remaining work)

1. **RQ0 reference standard** = the RESOLVED HUMAN LABELS of the stratified review sample (`review_sample_consensus`), NOT the 50 gold. RQ0 results are PENDING until the 2 raters label + resolve (Phase 2).
2. **50-gold freeze (Decision 21):** `ground_truth` / `ground_truth_consensus` (50 papers: 16 in-scope / 15 hybrid / 19 out-of-scope) is FROZEN to baseline threshold tuning only. Excluded from the review-sample pool. NEVER used for LLM validation. Any analysis measuring LLM error against humans uses the review sample.
3. **k-rule (Decision 15, Addendum 2026-12-16):** kept <=> k >= 2 (`min_kept = 2`, was 3); k = in-scope + hybrid votes of the 5 raters; out-of-scope <=> k <= 1; incomplete (n_total != 5) unchanged. The pre-amendment k>=3 path is reachable for audit via `puf eval consensus --min-kept 3`.
4. **RQ0 design (Decision 20 + protocol):** exactly 2 expert raters, dual independent BLINDED screening (anonymized index + title + abstract only, seeded-shuffled, no full-text lookup, no LLM output), disagreements resolved by consensus discussion between the two (recorded separately), unresolvable -> `disagree` (excluded from RQ0, reported). Cohen's kappa on the INDEPENDENT pre-resolution labels. Binary collapse: in-scope + hybrid = kept.
5. **Reproducibility:** zero LLM API calls in Phase 1 (all read-only DB analysis); zero new dependencies (stdlib only); deterministic seed 42; committed artifacts in `data/analysis/`; one-command reproduction.
6. **Guardrails:** no file deletions; writes only to repo files + temp dir; never stage `data/llm_eval_summary.md` / `results.db` / `data/evals/*`; `data/analysis/` IS committed.

---

## 3. Key reference numbers (p1, amended rule — verified)

- **p1 k-tally:** k0=4808, k1=116, k2=17, k3=6, k4=7, k5=38 (4992 complete, 0 incomplete).
- **Per-prompt kept (amended k>=2):** p1=68, p2=72, p3=69, p4=61, p5=61.
- **Per-prompt k-tally (k0/k1/k2/k3/k4/k5):** p1 4808/116/17/6/7/38; p2 4798/122/21/4/9/38; p3 4869/53/15/7/1/46; p4 4799/132/12/4/12/33; p5 4864/67/12/3/8/38.
- **Gold (50) overlap at p1:** k>=2 = 27, k=1 = 1, k=0 = 22.
- **Post-gold pools:** K2 = 68−27 = 41; B1 = 116−1 = 115; O = 4808−22 = 4786 (total 4942).
- **Review sample:** 287 = 41 (kept k>=2) + 115 (boundary_k1) + 131 (out k=0, SRS seed 42). sample ∩ gold = 0.
- **Tables:** `llm_consensus_votes` = 124,799 rows (raw votes, rule-invariant); `llm_consensus` = 24,960 rows.
- **Regenerated robustness** (`data/analysis/llm_consensus_analysis.*`): stable-kept 52, stable-out 4901, kept-under-m (0/1/2/3/4/5) = 4902/20/6/9/3/52, flip-papers 38; entropy kept-stratum mean 0.4640 (n=68), out 0.0170 (n=4924).
- **Wang et al. 2020 benchmark:** total human abstract-screening error 10.76% (95% CI 7.43–14.09%), 329,332 dual-reviewer decisions, PLoS ONE 15(1):e0227742, doi:10.1371/journal.pone.0227742.

---

## 4. Key file map

- `src/consensus.py` — Decision-15 engine + statistics (signatures in §5).
- `src/eval_store.py` — ingest incl. RQ0 review-sample ingest (§5).
- `src/db_schema.py` — migrations; v10 (review_sample tables), v11 (widened stratum CHECK).
- `cli/eval.py` — `consensus` and `review-ingest` subcommands.
- `scripts/draw_review_sample.py` — the stratified draw (deterministic, seed 42).
- `scripts/consensus_analysis.py` — read-only analysis runner; sections via `_guard`; writes `data/analysis/llm_consensus_analysis.{json,md}`. CURRENT sections: self_check, per_model_profile, per_model_cross_prompt, two_model_pairwise, reasoning_analysis, consensus_robustness, entropy, sample_design (gold cross-check DELETED in S9b1). PENDING: `section_rq0_human_vs_llm` (Task S3c).
- `data/analysis/review_sample.json` — manifest (analyst key: index -> paper_id, stratum, k, the 5 raters' p1 votes, ensemble_label; 287 entries).
- `data/analysis/review_sample_blinded.csv` — reviewer instrument (row_index, title, abstract; 287 rows S001–S287).
- `data/analysis/llm_consensus_analysis.{json,md}` — regenerated analysis artifacts (committed).
- `results.db` — local, gitignored; schema v11 applied; 287 `review_sample` rows at p1.
- `docs/review_sample_protocol.md` — pre-registered RQ0 protocol (has a re-baselining addendum; some ORIGINAL sections still show the superseded 172-sample numbers — see Task T1).
- `docs/llm_consensus.md` — consensus home doc (rule-synced; §10 gold = SUPERSEDED banner; needs RQ restructure in S7).
- `docs/design_decisions.md` — Decision 15 (+2026-12-14 and 2026-12-16 addenda), Decision 20 (RQ0 design — some items stale, see T1), Decision 21 (gold freeze).
- `docs/prewritten_sql_statements.md` — statements #1–33 (some with Historical notes). S7 adds #34–46.
- `docs/evaluation.md` — has an "RQ0 human review ingest" section (points at the rq0 section as a later step — update pointer in S3c).

---

## 5. Verified API signatures (trust these; re-read the file before use)

**src/consensus.py:**
- Module constants: `MIN_KEPT: int = 2`, `CONSENSUS_RATERS` (5 models), `DESIGNATED_PROMPT = "p1"`.
- `apply_k_rule(votes_per_paper: dict[str, str], min_kept: int = MIN_KEPT) -> dict[str, object]`
- `resolve_corpus(votes: dict[int, dict[str, str]], min_kept: int = MIN_KEPT) -> list[dict[str, object]]`
- `mcnemar(n00: int, n10: int, n01: int, n11: int) -> dict` (n10 = A kept & B out, n01 = A out & B kept; keys incl. p_exact, p_chi2_cc, method, table)
- `fisher_exact(a, b, c, d) -> dict` (keys: p_value, odds_ratio, table)
- `mann_whitney_u(sample_a: list[float], sample_b: list[float]) -> dict` (keys: z, p_value, rank_biserial_r)
- `holm_bonferroni(p_values: list[float], labels: list[str] | None = None, alpha: float = 0.05) -> list[dict]`
- `shannon_entropy(counts) -> float`
- `cohens_kappa(labels_a: list[str], labels_b: list[str]) -> float`
- `exact_binomial_ci(k: int, n: int, confidence: float = 0.95) -> tuple[float, float]` (Clopper-Pearson; bisection; closed forms at k=0/n)
- `screening_errors(decisions: list[str], labels: list[str]) -> dict` (keys: n, tp, fp, fn, tn, n_false_inclusion, n_false_exclusion, error_rate, recall, precision, specificity, npv, error_rate_ci)

**src/eval_store.py:**
- `load_manifest_entries(manifest_path: str | Path) -> list[dict[str, Any]]`
- `load_review_sample_manifest(manifest_path: str | Path) -> dict[str, int]`
- `validate_manifest_against_db(conn, manifest_entries: list[dict[str, Any]], prompt_id: str = "p1") -> None`
- `ingest_review_labels(conn, rows: list[tuple[str, str, Optional[str]]], annotator_id: str, manifest: dict[str, int]) -> int`
- `resolve_review_sample(conn, resolutions: Optional[dict[int, tuple[str, str]]] = None) -> dict[str, Any]`
- `_ROW_INDEX_RE = re.compile(r"^S\d{3,}$")`

**cli/eval.py subcommands:**
- `puf eval consensus --prompt-id {p1..p5} [--models ...] [--min-kept N] [--store] [--db results.db]`
- `puf eval review-ingest labels <file.csv> --annotator-id <id> [--manifest data/analysis/review_sample.json] [--db results.db]`
- `puf eval review-ingest resolve [--file resolution.csv] [--manifest ...] [--db results.db]`

**DB tables:**
- `review_sample(paper_id PK, stratum CHECK(kept,boundary_k1,out_of_scope), k, prompt_id, draw_seed, drawn_at)` — 287 rows at p1
- `review_sample_labels(id, paper_id FK, annotator_id, label CHECK(in-scope,out-of-scope,hybrid), rationale, created_at, UNIQUE(paper_id,annotator_id))`
- `review_sample_consensus(paper_id PK, consensus_label CHECK(in-scope,out-of-scope,hybrid,disagree), n_annotators, n_agree, method, notes, created_at)`
- `ground_truth` / `ground_truth_consensus` (50 gold — FROZEN)
- `llm_consensus_votes(paper_id, prompt_id, model, run_id, vote)`
- `llm_consensus(paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k, consensus_label)`
---

## 6. REMAINING TASKS (execute in order; one at a time; commit+push at each major step)

### Task T1 — Stale-doc fixes (do FIRST; docs-only)
**Goal:** the re-baselining (S9b2) updated the sample to 287 but a few CURRENT-facing doc references still carry the superseded 172-sample numbers or the pre-amendment k>=3. Fix them so no reader is misled. All fixes are additive banners or single-value in-place edits; DO NOT delete the original (historical) sections.
**Files:** `docs/review_sample_protocol.md`, `docs/design_decisions.md`.
**Fixes (exact):**
1. `docs/review_sample_protocol.md` blinding section (the line reading "S001–S172 are assigned in a seeded-shuffled order"): "S001–S172" -> "S001–S287" (describes the CURRENT instrument — genuinely stale).
2. `docs/review_sample_protocol.md` caveats (the line "CI width at n ≈ 172"): "n ≈ 172" -> "n ≈ 287".
3. `docs/review_sample_protocol.md` §3 (the ORIGINAL strata table showing O = k<=1 / 4924 / 4901 / 131 and Total 172): add a one-line banner immediately above that table: `**SUPERSEDED — see the 2026-12-16 strata re-baselining addendum (287 = 41 kept + 115 boundary_k1 + 131 out_of_scope).**` Do NOT delete the table (retained historical design).
4. `docs/design_decisions.md` Decision 20 item 5 (the line "row indices S001–S172 in a"): "S001–S172" -> "S001–S287".
5. `docs/design_decisions.md` Decision 20 item 7 (the interpretation criterion line that says "k-rule k ≥ 3"): change to "k-rule k ≥ 2" (the actor was amended to k>=2 in the protocol but this decision text still says k>=3 — a real inconsistency).
6. `docs/design_decisions.md` Decision 20: add a dated addendum (2026-12-16) noting items 3 & 4 (the 172-sample sizing: W_O=4924/4992, N_O=4924, sample 172 = 24+17+131) are SUPERSEDED by the re-baselined draw (287 = 41 kept k>=2 + 115 boundary_k1 + 131 out k=0; pools K2=41/B1=115/O=4786; W_O = 4808/4992; documented in the protocol addendum + schema v11). Point to the protocol addendum.
**Verify:** grep the two files for "S172", "n ≈ 172", and "k ≥ 3" inside Decision 20 item 7 (the current-facing occurrences must be gone; historical supersession lines in the addenda/runs_summary are OK to remain); confirm the SUPERSEDED banner and the Decision-20 addendum are present. Report exact edits.
**Commit+push:** yes — "docs: fix stale sample-size + k-rule references after re-baseline".

### Task S3c — RQ0 analysis section (SPLITS into two dispatches: S3c-i code, then S3c-ii tests)
**Goal:** add `section_rq0_human_vs_llm` to `scripts/consensus_analysis.py` so RQ0 computes in one command once human labels land; cleanly reports PENDING now.

**S3c-i (CODE — one dispatch; keep it TIGHT):**
Files: `scripts/consensus_analysis.py`, `docs/evaluation.md`, `data/analysis/llm_consensus_analysis.{json,md}` (regenerated).
Do:
1. `section_rq0_human_vs_llm(conn) -> dict`:
   - PENDING GATE: review_sample empty OR review_sample_consensus empty OR any sampled paper lacks a consensus row -> raise `RuntimeError('RQ0 PENDING: human labels not yet ingested (Phase 2: `puf eval review-ingest labels <csv> --annotator-id <id>` for both raters, then `puf eval review-ingest resolve [--file <csv>]`; results then appear in this section)')`.
   - COMPUTED PATH (data exists; only sampled papers; reference = `review_sample_consensus.consensus_label` EXCLUDING `disagree` rows — count + list them as `n_disagree_excluded` + `disagree_paper_ids`; binary in-scope+hybrid = kept):
     * actors: one per distinct annotator_id in `review_sample_labels` (expect exactly 2; if != 2 raise ValueError naming the ids); the 5 raters (p1 votes from `llm_consensus_votes`); the ensemble (p1 `llm_consensus` consensus_label; if any sampled label is not kept/out-of-scope, raise).
     * per actor: `screening_errors(actor, ref)` + per-stratum error rates (stratum from `review_sample`) + prevalence-weighted population rate using CORPUS p1 weights read from `llm_consensus` (W_k2 = count(k>=2)/count(complete), W_k1, W_k0 — read, don't hard-code; document 68/116/4808 of 4992 as the 2026-12-16 reference) + non-parametric bootstrap CI on the weighted rate resampling ONLY the out_of_scope (k=0) stratum papers (K2/B1 fully sampled -> exact), n_boot=10000, `random.Random(42)`, percentile 2.5/97.5.
     * `human_human_kappa`: `cohens_kappa` on the two raters' INDEPENDENT labels (from `review_sample_labels`), three_class + binary_kept.
     * `mcnemar_llm_vs_human`: for the 6 LLM actors (5 raters + ensemble) x 2 humans: binary 2x2 discordant cells (n10 = LLM kept & human out; n01 = LLM out & human kept; plus concordants) over their shared papers, `src.consensus.mcnemar`.
     * `wang_2020_benchmark` constant: `{'source': 'Wang et al. 2020, PLoS ONE 15(1):e0227742', 'total_error_rate': 0.1076, 'ci95': [0.0743, 0.1409], 'n_decisions': 329332, 'note': 'human abstract screening, dual independent reviewers; adequacy benchmark'}`.
     * `pre_registered_verdict` via a NEW exported pure helper `pre_registered_verdict(ensemble_rate, ensemble_ci, human_rates, human_cis) -> dict`: human_rates = 2 floats, human_cis = 2 [lo,hi]; spanned = [min(lo_a,lo_b), max(hi_a,hi_b)]; worse = max(human_rates); holds = (spanned[0] <= ensemble_rate <= spanned[1]) or (ensemble_rate <= worse); return `{'holds', 'ensemble_weighted_rate', 'ci_spanned', 'worse_human_rate', 'verdict'}` with a one-line verdict string. (Encodes protocol §8: the ensemble claim holds iff its weighted error rate is within the CI range spanned by the two humans' weighted rates, or at/below the worse human's point estimate.)
     * return dict: `{'reference', 'n_sampled', 'n_reference', 'n_disagree_excluded', 'disagree_paper_ids', 'strata_sample_counts', 'corpus_strata', 'weights', 'actors' {name: {**screening_errors, 'weighted_error_rate', 'weighted_ci95', 'per_stratum_rates'}}, 'human_human_kappa', 'mcnemar_llm_vs_human', 'wang_2020_benchmark', 'pre_registered_verdict', 'n_bootstrap': 10000, 'bootstrap_seed': 42}`.
2. Register via the existing `_guard` under key `'rq0_human_vs_llm'` (live DB has no consensus labels -> live run marks it unavailable and STILL exits 0).
3. MD renderer for the rq0 section in the script's existing style (actor table FI/FE/error rate/95% CI/weighted rate/weighted CI; kappa line; compact McNemar table; Wang row; verdict line; pending entry renders its message).
4. `docs/evaluation.md`: the "RQ0 human review ingest" section points at the rq0 section as "a later step" — update that pointer to "now exists; reports PENDING until the Phase-2 ingest". 1–2 lines.
5. Regenerate the live artifacts ONCE: `python scripts/consensus_analysis.py --db results.db` -> exit 0, rq0 entry = the unavailable/pending entry in both JSON and MD. Leave the regenerated artifacts in the tree (part of the deliverable).
Verify: (1) `python scripts/consensus_analysis.py --db results.db` exit 0 + quote the exact pending entry from the JSON and the MD line; (2) inline functional check: a temp in-memory DB with migrations + `review_sample` rows + NO consensus rows -> the section raises the RuntimeError (print the message); `pre_registered_verdict(0.10, [0.05,0.15], [0.08, 0.12], [[0.04,0.12],[0.08,0.16]])` -> holds True, and `(0.20, [0.15,0.25], [0.08,0.12], [[0.04,0.12],[0.08,0.16]])` -> holds False (report both); (3) `pytest -q` fully green (baseline 484) — exact line.
Constraints: stdlib only; no new deps; typed; no dead code; NO deletions; keep all existing sections' outputs byte-identical except the new rq0 key + timestamp; `results.db` read-only (the script's existing read-only URI pattern); never commit.

**S3c-ii (TESTS — one dispatch):**
Files: `tests/test_rq0_section.py` (new).
Build a SYNTHETIC mini-universe (in-memory DB via the repo migration path; ~16 sampled papers across all 3 strata; a synthetic manifest in tmp_path; 2 raters' labels with a controlled pattern: exactly 2 disagreements, 1 resolved via `review_sample_consensus` consensus-resolved, 1 `disagree` excluded; the 5 raters' p1 votes in `llm_consensus_votes` with a hand-designed pattern; `llm_consensus` rows at p1 for those 16 papers consistent with the votes under k>=2; make the 16 sampled papers the ENTIRE p1 corpus in this synthetic DB so corpus strata counts = sample strata counts and the weighted-rate hand-computation is tractable — document this).
Assert (hand-computed, arithmetic in comments): PENDING gate (empty consensus -> RuntimeError with exact message); per-actor `screening_errors` for >= 3 actors (one human, the ensemble, one rater) with FI/FE/error/CI; the weighted rate + bootstrap CI brackets the point estimate; human-human kappa 3-class + binary; one McNemar pair's 4 cells + p_exact; the verdict HOLDS in one constructed case and FAILS in another (call the exported `pre_registered_verdict` directly); the MD renderer on the synthetic results contains the actor names, verdict line, and Wang source string; the `_guard` degradation path marks the key unavailable.
Verify: `pytest tests/test_rq0_section.py -q` exact line + count; `pytest -q` fully green (baseline 484 + new) exact line.
Then commit+push the whole S3c (S3c-i + S3c-ii) as one commit: "feat: RQ0 analysis section (pending-gated) + synthetic coverage".

### Task S4 — RQ2: ensemble size x rule error surface (corpus-computable)
**Goal:** "Is a 3-model ensemble as good as 5?" — all C(5,s) subsets x rules; corpus agreement now; error terms land in Phase 2.
**Files:** `scripts/consensus_analysis.py` (new section), `data/analysis/llm_consensus_analysis.{json,md}`, `docs/prewritten_sql_statements.md` (SQL 37–40, executed + verified in-step).
**Approach:** enumerate all C(5,s) subsets (s=1..5: 5 singles, 10 pairs, 10 triples, 5 quads, the full panel); for each subset x applicable rule (strict-majority generalization of the k-rule: s=3 -> >=2, s=4 -> >=3, s=5 -> >=2 [amended] with >=3 historical, s=2 -> {>=1,>=2}) compute the kept set per prompt; compare each to the 5-rater amended (k>=2) reference: kept counts per prompt, Jaccard, exact McNemar vs the 5-rater, Holm across the family. Full-panel rule curve k>=1/k>=2/k>=3 from the k-tally (the k-tally is rule-invariant, so at p1: k>=1 = 4992−4808 = 184, k>=2 = 68, k>=3 = 51 — verify each prompt at run). NO gold (Decision 21). Pre-registered "3 ≈ 5" criterion: the best triple's McNemar vs the 5-rater is non-significant after Holm AND Jaccard >= 0.9 -> 3 suffices.
**Verify:** script clean; self-checks pass; SQL 37–40 executed + outputs match; `pytest -q` green. **Commit+push.**

### Task S5 — RQ3: k-rule sensitivity (k>=1 vs k>=2 vs k>=3)
**Goal:** quantify the threshold dimension (no gold — Decision 21).
**Files:** `scripts/consensus_analysis.py` (new section), artifacts, `docs/prewritten_sql_statements.md` (SQL 36, 38).
**Approach:** per prompt: kept counts at k>=1/k>=2/k>=3 (from the k-tally — self-check pins the exact values); exact McNemar k>=2 vs k>=3 (nested rules -> discordant = exactly the k=2 stratum; at p1 n10 = 17, n01 = 0) and k>=1 vs k>=2 (discordant = the k=1 stratum, at p1 n10 = 116, n01 = 0); per-prompt added-paper id lists (the k=2 and k=1 strata).
**Verify:** script clean; SQL 36/38 outputs match; `pytest -q` green. **Commit+push.**

### Task S6 — RQ1: baseline x LLM-ensemble overlap
**Goal:** "What % of papers kept by the baselines are also kept by the LLM ensemble?" (no gold).
**Files:** `scripts/consensus_analysis.py` (new section), artifacts, `docs/prewritten_sql_statements.md` (SQL 41–42).
**Approach:** enumerate non-LLM `eval_runs` (keyword/bm25/hybrid/embedding at their stored derived thresholds); kept set = decision in (in-scope, hybrid); vs the p1 ensemble kept set (primary) and the 5-prompt union/intersection (robustness): |B∩E|/|B|, |B∩E|/|E|, Jaccard, raw counts; McNemar baseline-vs-ensemble on the corpus (paired kept/out decisions — an agreement contrast, not a reference standard; label it as such).
**Verify:** script clean; SQL 41–42 outputs match; `pytest -q` green. **Commit+push.**

### Task S7 — RQ-format restructure + SQL 34–46
**Goal:** `docs/llm_consensus.md` restructured so every finding is an explicit RQ (question, method & why that statistic, result, interpretation vs the RQ); RQ0 as the LEAD RQ (methodology + Wang benchmark + "results pending Phase 2" table); all existing tables/numbers preserved verbatim.
**Final RQ set:** RQ0 LLM-vs-human error (lead, pending), RQ1 baseline overlap, RQ2 ensemble size, RQ3 k-rule sensitivity, RQ4 inter-rater agreement (Fleiss' kappa / Krippendorff's alpha / pairwise), RQ5 per-model leniency & prompt sensitivity, RQ6 reasoning-capability contrast (state the llama confound), RQ7 prompt robustness (stable-kept/flip), RQ8 disagreement-entropy triage, RQ9 sampling-stratum inputs. (The old "gold validation" is NOT an RQ — it stays as the SUPERSEDED historical note already in the gold section.)
**Files:** `docs/llm_consensus.md` (restructure), `docs/prewritten_sql_statements.md` (SQL 34–46), `docs/review_sample_protocol.md` (cross-refs), `docs/runs_summary.md` (dated line), artifacts.
**SQL 34–46** (each: Purpose -> SQL -> Expected Output; corpus-computable ones EXECUTED read-only in-step with verified values; the PENDING ones state the expected shape + "fills after Phase-2 ingest"):
- 34 Review-sample stratum census (post-gold pools: K2=41, B1=115, O=4786, total 4942; corpus k-tally) — CONCRETE.
- 35 Drawn sample composition (reproduces review_sample.json; 287) — CONCRETE.
- 36 Full-panel rule-curve kept counts per prompt (k>=1/2/3) — CONCRETE (S5).
- 37 Leave-one-out 4-rater kept counts per prompt (majority) — CONCRETE at run (S4).
- 38 McNemar input: 5-rater k>=2 vs k>=3 (nested), per prompt — CONCRETE (n10 = k=2 stratum 17/21/15/12/12, n01=0) (S5).
- 39 McNemar input: leave-one-out 4-rater (majority) vs 5-rater (k>=2), parameterized by model — CONCRETE at run (S4).
- 40 McNemar input: 3-rater majority vs 5-rater (k>=2), parameterized by triple — CONCRETE at run (S4).
- 41 Baseline vs ensemble kept-set overlap (4 methods, p1 + 5-prompt union/intersection) — CONCRETE at run (S6).
- 42 McNemar input: baseline vs p1 ensemble (corpus agreement), parameterized by method — CONCRETE at run (S6).
- 43 RQ0 per-actor FI/FE confusion vs sample resolved labels (2 humans, 5 raters, ensemble x3 rules) — PENDING.
- 44 RQ0 human inter-rater 2x2 + resolution crosstab — PENDING.
- 45 RQ0 McNemar LLM-actor vs human (paired, on sample) — PENDING.
- 46 RQ0 prevalence-weighted rate inputs (per-stratum error counts + corpus weights) — PENDING.
**Verify:** doc numbers cross-check the JSON artifact; SQL statements re-executed as a final pass; `pytest -q` green (no code change expected, but the S4–S6 analysis sections must still render). **Commit+push.**

### Task S8 — README: Research Goals
**Goal:** README states the research aims (not just the toolchain).
**Files:** `README.md`.
**Do:** add a `## Research Goals` section immediately after the opening paragraph (before `## Features`) + lightly extend the opening line. Content: scope (physical attacks on PUFs; ML/modeling attacks out of scope; 3-class labels in-scope/out-of-scope/hybrid); the MOTIVATING RQ0 ("How does LLM-based title/abstract screening error compare to human expert screening error?") with the Wang 2020 benchmark (10.76%, 95% CI 7.43–14.09%, doi:10.1371/journal.pone.0227742); RQ1–RQ3 one-liners + pointers to `docs/llm_consensus.md` and `docs/review_sample_protocol.md`; the LLMs are screening aids under evaluation, not co-authors. Add `docs/review_sample_protocol.md` to the Documentation list. NOTE: the README's CLI reference is stale (missing `puf eval consensus` and `puf eval review-ingest`) — add a low-risk companion fix to the CLI Reference block; otherwise flag it as a separate follow-up.
**Verify:** renders; links valid; no structural damage. **Commit+push.**

### Task S10 — Final verify + report
**Goal:** final green gate + report (commits already landed at each step).
**Do:** full `pytest -q` green (exact line); a final `python scripts/consensus_analysis.py --db results.db` exit 0 with the rq0 section PENDING; confirm `git status --short` clean (only `?? data/llm_eval_summary.md` + the committed HANDOFF_TASK035.md) and `HEAD == origin/main`. Report the full session summary to the user (all commits, the RQ0 PENDING state, the Phase-2 checklist).
**No new commit** unless something changed.

---

## 7. Phase 2 (AFTER the human review is complete — out of Phase 1's scope)
- The user runs the human review: hand the two experts `data/analysis/review_sample_blinded.csv` (287 rows, title/abstract only, no lookup); each fills a CSV `row_index,label[,rationale]`; disagreements -> consensus discussion -> a resolution CSV `row_index,resolved_label,resolution_note`.
- **H1:** `puf eval review-ingest labels <rater_a.csv> --annotator-id rater-a` and same for rater-b; then `puf eval review-ingest resolve --file <resolution.csv>` -> labels + resolved consensus in `results.db` (verify row counts; `disagree` rows excluded + reported).
- **H2:** `python scripts/consensus_analysis.py --db results.db` -> the rq0 section COMPUTES the full table (per-actor FI/FE/error/CI, kappa, McNemar, weighted rates + bootstrap CI, Wang benchmark, pre-registered verdict). Results + interpretation replace the "pending" table in the RQ0 section of `docs/llm_consensus.md`; SQL 43–46 expected outputs filled in + verified.
- **H3:** verify + commit (separate approval).

---

## 8. Open decisions for the user (do NOT block Phase 1 on these)
1. Confirm the first commit+push of the new session (the standing pre-approval carries, but confirm on wake).
2. Human-review scheduling: the 2 raters must screen 287 papers (~5–10 h each) before Phase 2. This is the critical path for RQ0 results.
3. If any new LLM model (e.g. DeepSeek) is added later, the 5-rater panel and all C(5,s) subset math change — re-derive (the panel is currently fixed at the 5: qwen38-27b, gemma4-31b-it, gpt-oss-120b, mistral-small-4, llama-4-scout).

---

## 9. Board protocol
- Read `.kilo/board/BOARD.md` (or the runtime board) before dependent decisions; post TASK/RESULT/GIT entries with ISO-8601 timestamps (tz offset). The file board is condensed-empty — use the runtime board for live coordination. TASK-035 is the parent.
- The runtime board's TASK-035 entry (posted 2026-12-15/16) carries the full plan + the k-rule amendment + the sample re-baseline + the gold-freeze policy.

---

## 10. Standing guardrails (repeat for the new session)
- No file deletions; writes only to repo files + temp dir (`/tmp`).
- Zero LLM API calls in Phase 1; zero new dependencies (stdlib only).
- Never stage: `data/llm_eval_summary.md`, `results.db`, `data/evals/*`.
- `data/analysis/` IS committed.
- 50-gold frozen to baseline tuning (Decision 21) — never for LLM validation.
- k-rule = k>=2 (Decision 15, 2026-12-16); audit the historical rule via `--min-kept 3`.
- Commits at major steps pre-approved per the user's standing instruction; confirm the first on wake. No force-push. `main` only.

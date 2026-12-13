# LLM Classification Analysis (2 models x 5 prompts, replication 1)

This document analyses the per-model and per-prompt classification results of
the completed 2-model x 5-prompt LLM grid (replication 1) and contrasts them
with the deterministic / embedding baselines. All numbers are read from
`results.db` (15 runs / 74,880 evals, 2026-12-08) and are reproducible via the
read-only statements in `docs/prewritten_sql_statements.md`, cited per table.
Conventions: KEPT = `in-scope` ∪ `hybrid`; EXCLUDED = `out-of-scope`; gold =
`ground_truth_consensus` (50 papers: 16 in-scope / 19 out-of-scope / 15 hybrid,
so 31 kept-positives).

## Scope and caveats

- **Runs:** ten LLM runs, `run_index=1`, `temperature=0`, full corpus (4,992
  papers each): `gemma4-31b-it` p1=run 5, p2=17, p3=19, p4=6, p5=20;
  `qwen38-27b` p1=7, p2=18, p3=21, p4=8, p5=22. Prompt designs: p1 zero-shot,
  p2 zero-shot + CoT (JSON-only), p3 explicit-CoT `<thinking>`, p4 few-shot,
  p5 few-shot + CoT (`docs/evaluation.md` §3).
- **Baselines for contrast** (deterministic, single run): 12 keyword (t=0.15),
  13 bm25 (t=0.21), 14 hybrid (t=0.19), 16 embedding canonical (t=0.12); run 15
  (t=0.13) is superseded/provenance (`docs/runs_summary.md`).
- **Caveats, stated explicitly:**
  - (a) **Replication 1 only** — cross-replication stability (the run-≥3
    protocol) is NOT yet established; every LLM number here is a
    single-replicate point estimate.
  - (b) **Scope of the LLM grid** — both configured FAITH-grid models are
    covered above; the original third FAITH-grid model (the qwen-family world
    model) was removed from the grid on 2026-12-12 (Decision 17, same Qwen
    family as `qwen38-27b`). The 3 HPC-hosted models (`gpt-oss-120b`,
    `nemotron-3-super`, `mistral-small-4`) are the remaining LLM runs (Decision
    16, `docs/slurm_client.md`).
  - (c) **Gold n=50** — small; decision metrics are point estimates.

## 1. Selectivity (full corpus, 4,992 papers)

Per-model statistics over the 5 prompt runs (SQL #9):

| model | class | mean | median | min | max |
|---|---|---|---|---|---|
| `gemma4-31b-it` | in-scope | 40.8 | 40 | 37 | 44 |
| `gemma4-31b-it` | hybrid | 21.8 | 22 | 21 | 23 |
| `gemma4-31b-it` | out-of-scope | 4929.4 | 4930 | 4926 | 4933 |
| `gemma4-31b-it` | kept | 62.6 | 62 | 59 | 66 |
| `qwen38-27b` | in-scope | 27.8 | 28 | 27 | 29 |
| `qwen38-27b` | hybrid | 18.0 | 18 | 17 | 19 |
| `qwen38-27b` | out-of-scope | 4946.2 | 4946 | 4945 | 4948 |
| `qwen38-27b` | kept | 45.8 | 46 | 44 | 47 |

Baselines (deterministic, single run; SQL #9, #3):

| run | method (threshold) | kept | in-scope | hybrid |
|---|---|---|---|---|
| 12 | keyword (t=0.15) | 735 | 624 | 111 |
| 13 | bm25 (t=0.21) | 962 | 851 | 111 |
| 14 | hybrid (t=0.19) | 868 | 757 | 111 |
| 16 | embedding canonical (t=0.12) | 4256 | 4145 | 111 |
| 15 | embedding superseded (t=0.13, provenance) | 4194 | 4083 | 111 |

The LLMs keep ~1% of the corpus (mean 62.6 / 45.8 kept), the lexical baselines
15–19% (735 / 962 / 868), and the embedding baseline ~85% (4,256) — its cosine
score barely separates the classes at the derived t=0.12, so it keeps almost
everything.

## 2. Prompt stability within model

Per-prompt decision counts (SQL #9, #26):

| prompt | model | kept | in-scope | hybrid | out-of-scope |
|---|---|---|---|---|---|
| p1 | `gemma4-31b-it` | 61 | 40 | 21 | 4931 |
| p2 | `gemma4-31b-it` | 66 | 44 | 22 | 4926 |
| p3 | `gemma4-31b-it` | 62 | 39 | 23 | 4930 |
| p4 | `gemma4-31b-it` | 65 | 44 | 21 | 4927 |
| p5 | `gemma4-31b-it` | 59 | 37 | 22 | 4933 |
| p1 | `qwen38-27b` | 46 | 28 | 18 | 4946 |
| p2 | `qwen38-27b` | 47 | 28 | 19 | 4945 |
| p3 | `qwen38-27b` | 46 | 29 | 17 | 4946 |
| p4 | `qwen38-27b` | 44 | 27 | 17 | 4948 |
| p5 | `qwen38-27b` | 46 | 27 | 19 | 4946 |

Per-paper prompt stability — how many of a model's 5 prompts match its own
per-paper majority label (SQL #26):

| model | 5/5 prompts | 4/5 | 3/5 | fraction 5/5 |
|---|---|---|---|---|
| `gemma4-31b-it` | 4974 | 13 | 5 | 0.9964 |
| `qwen38-27b` | 4981 | 6 | 5 | 0.9978 |

Prompt choice moves the kept count within a narrow band (gemma 59–66, qwen
44–47) — at most ±5 (gemma) and ±1.5 (qwen) around the model mean — while
model identity (mean kept 62.6 vs 45.8, ~37% higher for gemma) dominates
prompt choice.

## 3. 3-class confusion vs gold (50 papers)

Per-model pooled over n=250 (paper, prompt) pairs (50 gold × 5 prompts;
SQL #10, #23):

| model | gold class (pairs) | → in-scope | → hybrid | → out-of-scope |
|---|---|---|---|---|
| `gemma4-31b-it` | in-scope (80) | 74 | 1 | 5 |
| `gemma4-31b-it` | hybrid (75) | 0 | 55 | 20 |
| `gemma4-31b-it` | out-of-scope (95) | 0 | 5 | 90 |
| `qwen38-27b` | in-scope (80) | 69 | 0 | 11 |
| `qwen38-27b` | hybrid (75) | 3 | 52 | 20 |
| `qwen38-27b` | out-of-scope (95) | 4 | 1 | 90 |

Per model × prompt (n=50 each; each cell is in/hybrid/out for that gold class;
SQL #10):

| model | prompt | gold in-scope (16) | gold hybrid (15) | gold out-of-scope (19) |
|---|---|---|---|---|
| `gemma4-31b-it` | p1 | 15/0/1 | 0/11/4 | 0/1/18 |
| `gemma4-31b-it` | p2 | 15/0/1 | 0/11/4 | 0/1/18 |
| `gemma4-31b-it` | p3 | 14/1/1 | 0/11/4 | 0/1/18 |
| `gemma4-31b-it` | p4 | 15/0/1 | 0/11/4 | 0/1/18 |
| `gemma4-31b-it` | p5 | 15/0/1 | 0/11/4 | 0/1/18 |
| `qwen38-27b` | p1 | 13/0/3 | 0/11/4 | 1/0/18 |
| `qwen38-27b` | p2 | 14/0/2 | 1/10/4 | 1/0/18 |
| `qwen38-27b` | p3 | 14/0/2 | 1/10/4 | 1/0/18 |
| `qwen38-27b` | p4 | 14/0/2 | 1/10/4 | 1/0/18 |
| `qwen38-27b` | p5 | 14/0/2 | 0/11/4 | 0/1/18 |

Both models miss exactly the same 4 gold-hybrid papers — 89, 1044, 1117, 1659 —
in ALL 10 runs: the hybrid class (side-channel + ML) is the systematic weakness.
On gold in-scope, both models miss 1053 in all 10 runs; qwen additionally misses
1123 (all 5 prompts) and 1004 (p1 only). The models otherwise differ on the gold
only in label splits: gemma calls gold-hybrid 1091 and gold out-of-scope 1135
hybrid in all 5 prompts, while qwen calls 1135 in-scope in 4/5 prompts and 1091
in-scope in 3/5 prompts (majority in-scope for both).

## 4. Kept-binary per model (pooled, n=250; SQL #22)

| model | tp | fp | fn | tn | precision | recall | F1 |
|---|---|---|---|---|---|---|---|
| `gemma4-31b-it` (5-prompt pooled) | 130 | 5 | 25 | 90 | 0.963 | 0.8387 | 0.8966 |
| `qwen38-27b` (5-prompt pooled) | 124 | 5 | 31 | 90 | 0.9612 | 0.80 | 0.8732 |
| baselines (each run, n=50; SQL #11) | 31 | 2 | 0 | 17 | 0.9394 | 1.0 | 0.96875 |

Per-run AUC(kept) — rank-based ROC-AUC over the 50 gold papers (SQL #9, #11
context; values as in `data/analysis/analysis_all.json` `evaluation.runs`):

| run | method / prompt | AUC(kept) |
|---|---|---|
| 5 | `gemma4-31b-it` / p1 | 0.9228 |
| 17 | `gemma4-31b-it` / p2 | 0.9228 |
| 19 | `gemma4-31b-it` / p3 | 0.9389 |
| 6 | `gemma4-31b-it` / p4 | 0.9669 |
| 20 | `gemma4-31b-it` / p5 | 0.9457 |
| 7 | `qwen38-27b` / p1 | 0.9864 |
| 18 | `qwen38-27b` / p2 | 0.9890 |
| 21 | `qwen38-27b` / p3 | 0.9898 |
| 8 | `qwen38-27b` / p4 | 0.9898 |
| 22 | `qwen38-27b` / p5 | 0.9694 |
| 12 | keyword (t=0.15) | 0.5713 |
| 13 | bm25 (t=0.21) | 0.6774 |
| 14 | hybrid (t=0.19) | 0.6367 |
| 16 | embedding canonical (t=0.12) | 0.6808 |
| 15 | embedding superseded (t=0.13, provenance) | 0.6638 |

Qwen is the sharper ranker (higher AUC) but the less aggressive keeper (lower
pooled recall); both LLMs miss 25–31 of the 155 gold-kept (paper, prompt) pairs
(31 gold-kept × 5 prompts) versus 0 for the baselines.

## 5. Cross-model comparison (4,992 papers, 5-prompt majority per model)

The per-paper 5-prompt majority labels (ties are impossible with 5 runs) agree
on 4,973/4,992 = 99.62% of papers (SQL #21).

Majority 3×3 — gemma majority (rows) × qwen majority (columns) (SQL #21):

| gemma \ qwen | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 27 | 2 | 12 |
| hybrid | 2 | 16 | 3 |
| out-of-scope | 0 | 0 | 4930 |

The 19 papers whose 3-class majority labels disagree (SQL #19), by transition:

- in-scope → out-of-scope (12): 23, 1063, 1073, 1123, 1155, 1333, 1336, 1498,
  1663, 1882, 2021, 2111
- hybrid → out-of-scope (3): 172, 1739, 2104
- hybrid → in-scope (2): 1091, 1135
- in-scope → hybrid (2): 1959, 2156

Kept-status flips: 15 papers (SQL #20), ALL in one direction
(gemma-kept → qwen-excluded): 23, 172, 1063, 1073, 1123, 1155, 1333, 1336,
1498, 1663, 1739, 1882, 2021, 2104, 2111. Zero qwen-kept/gemma-excluded flips.
Gemma's majority keeps 62 papers, qwen's 47 — qwen's majority kept-set is a
strict subset of gemma's (the 15 flips are exactly the gemma-only keeps).

On the 50 gold papers (majority; SQL #19–#23): gemma 44/50 correct, qwen 42/50.
Both miss the same 4 gold-hybrids (89, 1044, 1117, 1659) and gold-in-scope 1053;
qwen additionally misses gold-in-scope 1123. Both false-keep gold out-of-scope
1135 (gemma as hybrid, qwen as in-scope); qwen additionally mislabels
gold-hybrid 1091 as in-scope.

Gemma is strictly the more permissive model — every cross-model kept flip goes
gemma-kept → qwen-excluded.

## 6. Hard cases (gold x 10 LLM runs; SQL #24, #25)

Gold-kept papers called out-of-scope by ≥1 run (7 papers; SQL #24):

| paper | gold | missed by (of 10 runs) | run ids |
|---|---|---|---|
| 89 | hybrid | 10 — all | 5, 6, 7, 8, 17, 18, 19, 20, 21, 22 |
| 1044 | hybrid | 10 — all | 5, 6, 7, 8, 17, 18, 19, 20, 21, 22 |
| 1053 | in-scope | 10 — all | 5, 6, 7, 8, 17, 18, 19, 20, 21, 22 |
| 1117 | hybrid | 10 — all | 5, 6, 7, 8, 17, 18, 19, 20, 21, 22 |
| 1659 | hybrid | 10 — all | 5, 6, 7, 8, 17, 18, 19, 20, 21, 22 |
| 1123 | in-scope | 5 — qwen p1–p5 | 7, 18, 21, 8, 22 |
| 1004 | in-scope | 1 — qwen p1 | 7 |

Gold out-of-scope kept by ≥1 run (1 paper; SQL #25): 1135, kept by all 10 runs
(gemma → hybrid in all 5 prompts; qwen → in-scope in 4 (runs 7, 8, 18, 21),
hybrid in 1 (run 22)).

The errors are prompt-stable — changing the prompt does NOT change any gold
decision except paper 1004 (qwen p1) and the in-scope/hybrid label split on
1091 and 1135. These are model-level blind spots, not prompt artifacts.

## 7. Baseline contrast (50 gold; SQL #10, #11)

`baseline_hybrid` (run 14) and the embedding canonical (run 16) are IDENTICAL
on the gold set (as are all five baseline runs 12–16):

| gold class (n) | → in-scope | → hybrid | → out-of-scope |
|---|---|---|---|
| in-scope (16) | 15 | 1 | 0 |
| hybrid (15) | 1 | 14 | 0 |
| out-of-scope (19) | 0 | 2 | 17 |

Zero missed gold-kept (fn=0), 2 false-kept — the same 2 gold out-of-scope
papers in all five baseline runs, both labelled hybrid.

## 8. Insights (the comparison result)

1. **Model identity dominates prompt choice.** The kept-count gap between
   models (~17 papers; gemma ~37% higher) far exceeds the within-model prompt
   swing (gemma 59–66, qwen 44–47), and per-paper decisions are
   99.6–99.8% prompt-stable (SQL #26).
2. **The hybrid class (side-channel + ML) is the shared systematic weakness of
   both LLMs:** the same 4 gold-hybrid papers (89, 1044, 1117, 1659) are missed
   by all 10 runs, and hybrid recall is the main drag on both models'
   kept-recall (0.8387 / 0.80).
3. **Gemma is strictly more permissive than qwen** (all 15 kept flips
   one-directional, gemma-kept → qwen-excluded); qwen is the sharper ranker
   (AUC 0.969–0.990) but keeps less.
4. **The central tension — ranking vs decisions.** The LLMs rank the gold far
   better (AUC(kept) 0.92–0.99 vs 0.57–0.68 for the baselines) yet the
   baselines are more decision-accurate on the 50-row gold (0 missed kept,
   F1 0.969 vs LLM 0.897 / 0.873). Since the project's primary metric is
   RECALL (not missing in-scope papers), the recall-primary criterion favors
   the deterministic baselines at their derived thresholds; the LLMs' value is
   in ranking (AUC) and in scaling to the full corpus without a
   ground-truth-derived threshold. The small, lexically-dense gold set is part
   of why: it favors methods whose signals (keywords / hybrid cues)
   concentrate on it.
5. **Errors are prompt-stable model blind spots** (Section 6) — the realistic
   mitigation is model ensembling / a 3rd model / annotation review of the 8
   hard papers (the 7 missed gold-kept + the 1 false-kept 1135), not prompt
   engineering.
6. **Limitations:** replication 1 only (no cross-replication variance / McNemar
   across runs yet), 2 of 3 models, gold n=50.

## Reproducibility

Every table above is produced by the read-only statements in
`docs/prewritten_sql_statements.md` (#9, #10, #11, #19–#26) against
`results.db`; DB state: 15 eval_runs / 74,880 evals (2026-12-08). Per-run
AUC(kept) + kept P/R/F1 are also in `data/analysis/analysis_all.json`
(`evaluation.runs`).

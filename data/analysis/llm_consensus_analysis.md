# LLM-Consensus Analysis Report (Decision 15)

- Generated (UTC): 2026-12-14T21:29:04.957605+00:00
- Database: results.db (opened read-only)
- Corpus size: 4992 papers
- Rater panel: qwen38-27b, gemma4-31b-it, gpt-oss-120b, mistral-small-4, llama-4-scout
- Designated prompt: **p1** (recommended per user direction 2026-12-14)

## 0. Self-Check

Fresh per-prompt totals (recomputed from raw votes) versus the step-4 CLI reference values. Counts must match exactly; Fleiss overall kappa within 5e-5. The fresh resolution also matches the stored `llm_consensus` table row-by-row (0 mismatches), and the table row counts are 124799 (votes) / 24960 (consensus).

| prompt | kept | out | incomplete | k3 | k2 | kappa | OK |
|---|---|---|---|---|---|---|---|
| p1 | 51 | 4941 | 0 | 6 | 17 | 0.5744 | OK |
| p2 | 51 | 4941 | 0 | 4 | 21 | 0.5609 | OK |
| p3 | 54 | 4937 | 1 | 7 | 15 | 0.7092 | OK |
| p4 | 49 | 4943 | 0 | 4 | 12 | 0.5402 | OK |
| p5 | 49 | 4943 | 0 | 3 | 12 | 0.6690 | OK |

## 1. Per-Model Profile

Panel-mean kept-rate: **0.0147**. Rank 1 = most lenient (highest kept-rate).

**Per rater, per prompt** (n_kept = in-scope + hybrid votes; kept-rate over the rater's votes for that prompt):

_p1_

| model | n_in | n_hybrid | n_kept | n_votes | kept_rate |
|---|---|---|---|---|---|
| qwen38-27b | 28 | 18 | 46 | 4992 | 0.0092 |
| gemma4-31b-it | 40 | 21 | 61 | 4992 | 0.0122 |
| gpt-oss-120b | 30 | 20 | 50 | 4992 | 0.0100 |
| mistral-small-4 | 37 | 22 | 59 | 4992 | 0.0118 |
| llama-4-scout | 145 | 25 | 170 | 4992 | 0.0341 |

_p2_

| model | n_in | n_hybrid | n_kept | n_votes | kept_rate |
|---|---|---|---|---|---|
| qwen38-27b | 28 | 19 | 47 | 4992 | 0.0094 |
| gemma4-31b-it | 44 | 22 | 66 | 4992 | 0.0132 |
| gpt-oss-120b | 33 | 20 | 53 | 4992 | 0.0106 |
| mistral-small-4 | 41 | 20 | 61 | 4992 | 0.0122 |
| llama-4-scout | 145 | 30 | 175 | 4992 | 0.0351 |

_p3_

| model | n_in | n_hybrid | n_kept | n_votes | kept_rate |
|---|---|---|---|---|---|
| qwen38-27b | 29 | 17 | 46 | 4992 | 0.0092 |
| gemma4-31b-it | 39 | 23 | 62 | 4992 | 0.0124 |
| gpt-oss-120b | 29 | 20 | 49 | 4992 | 0.0098 |
| mistral-small-4 | 55 | 26 | 81 | 4992 | 0.0162 |
| llama-4-scout | 67 | 33 | 100 | 4991 | 0.0200 |

_p4_

| model | n_in | n_hybrid | n_kept | n_votes | kept_rate |
|---|---|---|---|---|---|
| qwen38-27b | 27 | 17 | 44 | 4992 | 0.0088 |
| gemma4-31b-it | 44 | 21 | 65 | 4992 | 0.0130 |
| gpt-oss-120b | 29 | 19 | 48 | 4992 | 0.0096 |
| mistral-small-4 | 31 | 13 | 44 | 4992 | 0.0088 |
| llama-4-scout | 155 | 25 | 180 | 4992 | 0.0361 |

_p5_

| model | n_in | n_hybrid | n_kept | n_votes | kept_rate |
|---|---|---|---|---|---|
| qwen38-27b | 27 | 19 | 46 | 4992 | 0.0092 |
| gemma4-31b-it | 37 | 22 | 59 | 4992 | 0.0118 |
| gpt-oss-120b | 29 | 19 | 48 | 4992 | 0.0096 |
| mistral-small-4 | 38 | 16 | 54 | 4992 | 0.0108 |
| llama-4-scout | 92 | 23 | 115 | 4992 | 0.0230 |

**Per-rater summary (all 5 prompts)**:

| model | total_kept | total_votes | kept_rate | rank | delta_vs_panel_mean |
|---|---|---|---|---|---|
| qwen38-27b | 229 | 24960 | 0.0092 | 5 | -0.5481 pp |
| gemma4-31b-it | 313 | 24960 | 0.0125 | 2 | -0.2116 pp |
| gpt-oss-120b | 248 | 24960 | 0.0099 | 4 | -0.4720 pp |
| mistral-small-4 | 299 | 24960 | 0.0120 | 3 | -0.2677 pp |
| llama-4-scout | 740 | 24959 | 0.0296 | 1 | +1.4993 pp |

## 2. Per-Model Cross-Prompt Agreement

Agreement between different prompts on the **same** model. For each rater: kept-set Jaccard `|A∩B|/|A∪B|` and exact McNemar p on kept-vs-out for each of the 10 prompt pairs (base prompt = first in the pair, so n10 = base kept & other out). Holm-Bonferroni across all 50 tests (5 models × 10 pairs); alpha = 0.05.

**qwen38-27b** — 0/10 prompt pairs survive Holm:

| pair | |A| | |B| | |A∩B| | Jaccard | n10 | n01 | p_exact | p_holm | significant |
|---|---|---|---|---|---|---|---|---|---|
| p1-p2 | 46 | 47 | 45 | 0.9375 | 1 | 2 | 1.0000 | 1.0000 | no |
| p1-p3 | 46 | 46 | 44 | 0.9167 | 2 | 2 | 1.0000 | 1.0000 | no |
| p1-p4 | 46 | 44 | 43 | 0.9149 | 3 | 1 | 0.6250 | 1.0000 | no |
| p1-p5 | 46 | 46 | 44 | 0.9167 | 2 | 2 | 1.0000 | 1.0000 | no |
| p2-p3 | 47 | 46 | 46 | 0.9787 | 1 | 0 | 1.0000 | 1.0000 | no |
| p2-p4 | 47 | 44 | 44 | 0.9362 | 3 | 0 | 0.2500 | 1.0000 | no |
| p2-p5 | 47 | 46 | 45 | 0.9375 | 2 | 1 | 1.0000 | 1.0000 | no |
| p3-p4 | 46 | 44 | 43 | 0.9149 | 3 | 1 | 0.6250 | 1.0000 | no |
| p3-p5 | 46 | 46 | 44 | 0.9167 | 2 | 2 | 1.0000 | 1.0000 | no |
| p4-p5 | 44 | 46 | 43 | 0.9149 | 1 | 3 | 0.6250 | 1.0000 | no |

**gemma4-31b-it** — 0/10 prompt pairs survive Holm:

| pair | |A| | |B| | |A∩B| | Jaccard | n10 | n01 | p_exact | p_holm | significant |
|---|---|---|---|---|---|---|---|---|---|
| p1-p2 | 61 | 66 | 61 | 0.9242 | 0 | 5 | 0.0625 | 1.0000 | no |
| p1-p3 | 61 | 62 | 59 | 0.9219 | 2 | 3 | 1.0000 | 1.0000 | no |
| p1-p4 | 61 | 65 | 61 | 0.9385 | 0 | 4 | 0.1250 | 1.0000 | no |
| p1-p5 | 61 | 59 | 57 | 0.9048 | 4 | 2 | 0.6875 | 1.0000 | no |
| p2-p3 | 66 | 62 | 60 | 0.8824 | 6 | 2 | 0.2891 | 1.0000 | no |
| p2-p4 | 66 | 65 | 64 | 0.9552 | 2 | 1 | 1.0000 | 1.0000 | no |
| p2-p5 | 66 | 59 | 58 | 0.8657 | 8 | 1 | 0.0391 | 1.0000 | no |
| p3-p4 | 62 | 65 | 59 | 0.8676 | 3 | 6 | 0.5078 | 1.0000 | no |
| p3-p5 | 62 | 59 | 56 | 0.8615 | 6 | 3 | 0.5078 | 1.0000 | no |
| p4-p5 | 65 | 59 | 58 | 0.8788 | 7 | 1 | 0.0703 | 1.0000 | no |

**gpt-oss-120b** — 0/10 prompt pairs survive Holm:

| pair | |A| | |B| | |A∩B| | Jaccard | n10 | n01 | p_exact | p_holm | significant |
|---|---|---|---|---|---|---|---|---|---|
| p1-p2 | 50 | 53 | 49 | 0.9074 | 1 | 4 | 0.3750 | 1.0000 | no |
| p1-p3 | 50 | 49 | 48 | 0.9412 | 2 | 1 | 1.0000 | 1.0000 | no |
| p1-p4 | 50 | 48 | 48 | 0.9600 | 2 | 0 | 0.5000 | 1.0000 | no |
| p1-p5 | 50 | 48 | 48 | 0.9600 | 2 | 0 | 0.5000 | 1.0000 | no |
| p2-p3 | 53 | 49 | 49 | 0.9245 | 4 | 0 | 0.1250 | 1.0000 | no |
| p2-p4 | 53 | 48 | 47 | 0.8704 | 6 | 1 | 0.1250 | 1.0000 | no |
| p2-p5 | 53 | 48 | 47 | 0.8704 | 6 | 1 | 0.1250 | 1.0000 | no |
| p3-p4 | 49 | 48 | 47 | 0.9400 | 2 | 1 | 1.0000 | 1.0000 | no |
| p3-p5 | 49 | 48 | 47 | 0.9400 | 2 | 1 | 1.0000 | 1.0000 | no |
| p4-p5 | 48 | 48 | 47 | 0.9592 | 1 | 1 | 1.0000 | 1.0000 | no |

**mistral-small-4** — 5/10 prompt pairs survive Holm:

| pair | |A| | |B| | |A∩B| | Jaccard | n10 | n01 | p_exact | p_holm | significant |
|---|---|---|---|---|---|---|---|---|---|
| p1-p2 | 59 | 61 | 56 | 0.8750 | 3 | 5 | 0.7266 | 1.0000 | no |
| p1-p3 | 59 | 81 | 50 | 0.5556 | 9 | 31 | 0.0007 | 0.0272 | yes |
| p1-p4 | 59 | 44 | 43 | 0.7167 | 16 | 1 | 0.0003 | 0.0113 | yes |
| p1-p5 | 59 | 54 | 45 | 0.6618 | 14 | 9 | 0.4049 | 1.0000 | no |
| p2-p3 | 61 | 81 | 48 | 0.5106 | 13 | 33 | 0.0045 | 0.1768 | no |
| p2-p4 | 61 | 44 | 43 | 0.6935 | 18 | 1 | 0.0001 | 0.0032 | yes |
| p2-p5 | 61 | 54 | 43 | 0.5972 | 18 | 11 | 0.2649 | 1.0000 | no |
| p3-p4 | 81 | 44 | 39 | 0.4535 | 42 | 5 | 0.0000 | 0.0000 | yes |
| p3-p5 | 81 | 54 | 52 | 0.6265 | 29 | 2 | 0.0000 | 0.0000 | yes |
| p4-p5 | 44 | 54 | 37 | 0.6066 | 7 | 17 | 0.0639 | 1.0000 | no |

**llama-4-scout** — 6/10 prompt pairs survive Holm:

| pair | |A| | |B| | |A∩B| | Jaccard | n10 | n01 | p_exact | p_holm | significant |
|---|---|---|---|---|---|---|---|---|---|
| p1-p2 | 170 | 175 | 161 | 0.8750 | 9 | 14 | 0.4049 | 1.0000 | no |
| p1-p3 | 170 | 100 | 85 | 0.4595 | 85 | 15 | 0.0000 | 0.0000 | yes |
| p1-p4 | 170 | 180 | 151 | 0.7588 | 19 | 29 | 0.1934 | 1.0000 | no |
| p1-p5 | 170 | 115 | 98 | 0.5241 | 72 | 17 | 0.0000 | 0.0000 | yes |
| p2-p3 | 175 | 100 | 85 | 0.4474 | 90 | 15 | 0.0000 | 0.0000 | yes |
| p2-p4 | 175 | 180 | 156 | 0.7839 | 19 | 24 | 0.5424 | 1.0000 | no |
| p2-p5 | 175 | 115 | 99 | 0.5183 | 76 | 16 | 0.0000 | 0.0000 | yes |
| p3-p4 | 100 | 180 | 84 | 0.4286 | 16 | 96 | 0.0000 | 0.0000 | yes |
| p3-p5 | 100 | 115 | 73 | 0.5141 | 27 | 42 | 0.0912 | 1.0000 | no |
| p4-p5 | 180 | 115 | 102 | 0.5285 | 78 | 13 | 0.0000 | 0.0000 | yes |

## 3. Two-Model Pairwise

All 10 unordered rater pairs × 5 prompts: exact McNemar on kept-vs-out (n10 = model A kept & model B out; n01 = A out & B kept), Holm across all 50 tests. Pooled leniency = Σ(n10 − n01) over the 5 prompts (positive = A keeps more). Raw agreement = fraction of papers where the two raters' 3-class votes are equal (pooled over 5 prompts).

**Summary (10 rater pairs)**:

| pair | pooled n10-n01 | more_lenient | min_p_exact | min_p_holm | n_sig_prompts | raw_agreement |
|---|---|---|---|---|---|---|
| qwen38-27b vs gemma4-31b-it | -84 | gemma4-31b-it | 0.0000 | 0.0000 | 5 | 0.9960 |
| qwen38-27b vs gpt-oss-120b | -19 | gpt-oss-120b | 0.0312 | 0.4375 | 0 | 0.9986 |
| qwen38-27b vs mistral-small-4 | -70 | mistral-small-4 | 0.0000 | 0.0000 | 1 | 0.9943 |
| qwen38-27b vs llama-4-scout | -511 | llama-4-scout | 0.0000 | 0.0000 | 5 | 0.9778 |
| gemma4-31b-it vs gpt-oss-120b | 65 | gemma4-31b-it | 0.0000 | 0.0004 | 5 | 0.9968 |
| gemma4-31b-it vs mistral-small-4 | 14 | gemma4-31b-it | 0.0003 | 0.0075 | 2 | 0.9932 |
| gemma4-31b-it vs llama-4-scout | -427 | llama-4-scout | 0.0000 | 0.0000 | 5 | 0.9778 |
| gpt-oss-120b vs mistral-small-4 | -51 | mistral-small-4 | 0.0000 | 0.0000 | 1 | 0.9945 |
| gpt-oss-120b vs llama-4-scout | -492 | llama-4-scout | 0.0000 | 0.0000 | 5 | 0.9781 |
| mistral-small-4 vs llama-4-scout | -441 | llama-4-scout | 0.0000 | 0.0000 | 4 | 0.9787 |

**Detail (50 tests)**:

| pair | prompt | n10 | n01 | p_exact | p_holm | significant |
|---|---|---|---|---|---|---|
| qwen38-27b vs gemma4-31b-it | p1 | 0 | 15 | 0.0001 | 0.0015 | yes |
| qwen38-27b vs gemma4-31b-it | p2 | 0 | 19 | 0.0000 | 0.0001 | yes |
| qwen38-27b vs gemma4-31b-it | p3 | 0 | 16 | 0.0000 | 0.0008 | yes |
| qwen38-27b vs gemma4-31b-it | p4 | 0 | 21 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs gemma4-31b-it | p5 | 0 | 13 | 0.0002 | 0.0059 | yes |
| qwen38-27b vs gpt-oss-120b | p1 | 0 | 4 | 0.1250 | 1.0000 | no |
| qwen38-27b vs gpt-oss-120b | p2 | 0 | 6 | 0.0312 | 0.4375 | no |
| qwen38-27b vs gpt-oss-120b | p3 | 0 | 3 | 0.2500 | 1.0000 | no |
| qwen38-27b vs gpt-oss-120b | p4 | 0 | 4 | 0.1250 | 1.0000 | no |
| qwen38-27b vs gpt-oss-120b | p5 | 2 | 4 | 0.6875 | 1.0000 | no |
| qwen38-27b vs mistral-small-4 | p1 | 7 | 20 | 0.0192 | 0.2874 | no |
| qwen38-27b vs mistral-small-4 | p2 | 8 | 22 | 0.0161 | 0.2580 | no |
| qwen38-27b vs mistral-small-4 | p3 | 0 | 35 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs mistral-small-4 | p4 | 11 | 11 | 1.0000 | 1.0000 | no |
| qwen38-27b vs mistral-small-4 | p5 | 5 | 13 | 0.0963 | 1.0000 | no |
| qwen38-27b vs llama-4-scout | p1 | 3 | 127 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs llama-4-scout | p2 | 4 | 132 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs llama-4-scout | p3 | 0 | 54 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs llama-4-scout | p4 | 1 | 137 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs llama-4-scout | p5 | 4 | 73 | 0.0000 | 0.0000 | yes |
| gemma4-31b-it vs gpt-oss-120b | p1 | 11 | 0 | 0.0010 | 0.0215 | yes |
| gemma4-31b-it vs gpt-oss-120b | p2 | 14 | 1 | 0.0010 | 0.0215 | yes |
| gemma4-31b-it vs gpt-oss-120b | p3 | 15 | 2 | 0.0023 | 0.0423 | yes |
| gemma4-31b-it vs gpt-oss-120b | p4 | 17 | 0 | 0.0000 | 0.0004 | yes |
| gemma4-31b-it vs gpt-oss-120b | p5 | 11 | 0 | 0.0010 | 0.0215 | yes |
| gemma4-31b-it vs mistral-small-4 | p1 | 17 | 15 | 0.8601 | 1.0000 | no |
| gemma4-31b-it vs mistral-small-4 | p2 | 23 | 18 | 0.5327 | 1.0000 | no |
| gemma4-31b-it vs mistral-small-4 | p3 | 7 | 26 | 0.0013 | 0.0251 | yes |
| gemma4-31b-it vs mistral-small-4 | p4 | 27 | 6 | 0.0003 | 0.0075 | yes |
| gemma4-31b-it vs mistral-small-4 | p5 | 11 | 6 | 0.3323 | 1.0000 | no |
| gemma4-31b-it vs llama-4-scout | p1 | 11 | 120 | 0.0000 | 0.0000 | yes |
| gemma4-31b-it vs llama-4-scout | p2 | 15 | 124 | 0.0000 | 0.0000 | yes |
| gemma4-31b-it vs llama-4-scout | p3 | 6 | 44 | 0.0000 | 0.0000 | yes |
| gemma4-31b-it vs llama-4-scout | p4 | 12 | 127 | 0.0000 | 0.0000 | yes |
| gemma4-31b-it vs llama-4-scout | p5 | 10 | 66 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs mistral-small-4 | p1 | 9 | 18 | 0.1221 | 1.0000 | no |
| gpt-oss-120b vs mistral-small-4 | p2 | 11 | 19 | 0.2005 | 1.0000 | no |
| gpt-oss-120b vs mistral-small-4 | p3 | 1 | 33 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs mistral-small-4 | p4 | 12 | 8 | 0.5034 | 1.0000 | no |
| gpt-oss-120b vs mistral-small-4 | p5 | 6 | 12 | 0.2379 | 1.0000 | no |
| gpt-oss-120b vs llama-4-scout | p1 | 6 | 126 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs llama-4-scout | p2 | 6 | 128 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs llama-4-scout | p3 | 1 | 52 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs llama-4-scout | p4 | 3 | 135 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs llama-4-scout | p5 | 4 | 71 | 0.0000 | 0.0000 | yes |
| mistral-small-4 vs llama-4-scout | p1 | 5 | 116 | 0.0000 | 0.0000 | yes |
| mistral-small-4 vs llama-4-scout | p2 | 5 | 119 | 0.0000 | 0.0000 | yes |
| mistral-small-4 vs llama-4-scout | p3 | 17 | 36 | 0.0127 | 0.2152 | no |
| mistral-small-4 vs llama-4-scout | p4 | 2 | 138 | 0.0000 | 0.0000 | yes |
| mistral-small-4 vs llama-4-scout | p5 | 9 | 70 | 0.0000 | 0.0000 | yes |

**llama-4-scout pairs.** llama is the lenient outlier: its four pairwise raw-agreement values span 0.9778-0.9787, versus 0.9932-0.9986 for the six pairs that do not involve it. vs qwen38-27b: pooled -511 (llama-4-scout keeps more); vs gemma4-31b-it: pooled -427 (llama-4-scout keeps more); vs gpt-oss-120b: pooled -492 (llama-4-scout keeps more); vs mistral-small-4: pooled -441 (llama-4-scout keeps more). The pooled n10−n01 signs confirm llama keeps more papers than every other rater on every prompt pair it is involved in.

## 4. Reasoning vs Non-Reasoning

**Hypothesis (H1):** reasoning-capable raters (qwen38-27b, gpt-oss-120b) keep a different fraction of papers than non-reasoning raters (gemma4-31b-it, mistral-small-4, llama-4-scout).

**(a) Pooled 2×2** (group × kept/not-kept):

| group | kept | not_kept | kept_rate |
|---|---|---|---|
| reasoning | 477 | 49443 | 0.0096 |
| non-reasoning | 1352 | 73527 | 0.0181 |

Fisher exact p = **0.0000**, odds ratio = **0.5247** (reasoning row over non-reasoning row).

**(b) Per prompt** (Fisher exact; Holm across 5):

| prompt | r_kept | r_not | nr_kept | nr_not | p_value | p_holm | significant |
|---|---|---|---|---|---|---|---|
| p1 | 96 | 9888 | 290 | 14686 | 0.0000 | 0.0000 | yes |
| p2 | 100 | 9884 | 302 | 14674 | 0.0000 | 0.0000 | yes |
| p3 | 95 | 9889 | 243 | 14732 | 0.0000 | 0.0000 | yes |
| p4 | 92 | 9892 | 289 | 14687 | 0.0000 | 0.0000 | yes |
| p5 | 94 | 9890 | 228 | 14748 | 0.0001 | 0.0001 | yes |

**(c) Model-pair McNemar** (6 reasoning×non-reasoning pairs × 5 prompts = 30 tests; n10 = reasoning kept & non-reasoning out; Holm across 30):

| pair | prompt | n10 | n01 | p_exact | p_holm | significant |
|---|---|---|---|---|---|---|
| qwen38-27b vs gemma4-31b-it | p1 | 0 | 15 | 0.0001 | 0.0009 | yes |
| qwen38-27b vs gemma4-31b-it | p2 | 0 | 19 | 0.0000 | 0.0001 | yes |
| qwen38-27b vs gemma4-31b-it | p3 | 0 | 16 | 0.0000 | 0.0005 | yes |
| qwen38-27b vs gemma4-31b-it | p4 | 0 | 21 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs gemma4-31b-it | p5 | 0 | 13 | 0.0002 | 0.0032 | yes |
| qwen38-27b vs mistral-small-4 | p1 | 7 | 20 | 0.0192 | 0.1341 | no |
| qwen38-27b vs mistral-small-4 | p2 | 8 | 22 | 0.0161 | 0.1290 | no |
| qwen38-27b vs mistral-small-4 | p3 | 0 | 35 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs mistral-small-4 | p4 | 11 | 11 | 1.0000 | 1.0000 | no |
| qwen38-27b vs mistral-small-4 | p5 | 5 | 13 | 0.0963 | 0.5775 | no |
| qwen38-27b vs llama-4-scout | p1 | 3 | 127 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs llama-4-scout | p2 | 4 | 132 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs llama-4-scout | p3 | 0 | 54 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs llama-4-scout | p4 | 1 | 137 | 0.0000 | 0.0000 | yes |
| qwen38-27b vs llama-4-scout | p5 | 4 | 73 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs gemma4-31b-it | p1 | 0 | 11 | 0.0010 | 0.0117 | yes |
| gpt-oss-120b vs gemma4-31b-it | p2 | 1 | 14 | 0.0010 | 0.0117 | yes |
| gpt-oss-120b vs gemma4-31b-it | p3 | 2 | 15 | 0.0023 | 0.0211 | yes |
| gpt-oss-120b vs gemma4-31b-it | p4 | 0 | 17 | 0.0000 | 0.0002 | yes |
| gpt-oss-120b vs gemma4-31b-it | p5 | 0 | 11 | 0.0010 | 0.0117 | yes |
| gpt-oss-120b vs mistral-small-4 | p1 | 9 | 18 | 0.1221 | 0.6104 | no |
| gpt-oss-120b vs mistral-small-4 | p2 | 11 | 19 | 0.2005 | 0.8020 | no |
| gpt-oss-120b vs mistral-small-4 | p3 | 1 | 33 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs mistral-small-4 | p4 | 12 | 8 | 0.5034 | 1.0000 | no |
| gpt-oss-120b vs mistral-small-4 | p5 | 6 | 12 | 0.2379 | 0.8020 | no |
| gpt-oss-120b vs llama-4-scout | p1 | 6 | 126 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs llama-4-scout | p2 | 6 | 128 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs llama-4-scout | p3 | 1 | 52 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs llama-4-scout | p4 | 3 | 135 | 0.0000 | 0.0000 | yes |
| gpt-oss-120b vs llama-4-scout | p5 | 4 | 71 | 0.0000 | 0.0000 | yes |

**(d) Reasoning-token association** (Mann-Whitney U within each reasoning model, per prompt; sample A = kept papers, sample B = out-of-scope papers; Holm across 10). `reasoning_tokens` for non-reasoning models is 0/NULL by design and is excluded here.

Excluded token rows (NULL/zero) by reasoning model: qwen38-27b: 0+0 NULL, 0+0 zero tokens excluded; gpt-oss-120b: 0+0 NULL, 0+0 zero tokens excluded.

| model | prompt | n_a(kept) | n_b(out) | median_a | median_b | u | z | p_value | p_holm | r | significant |
|---|---|---|---|---|---|---|---|---|---|---|---|
| qwen38-27b | p1 | 46 | 4946 | 409.0000 | 108.0000 | 14343.5000 | -10.2182 | 0.0000 | 0.0000 | 0.8739 | yes |
| qwen38-27b | p2 | 47 | 4945 | 374.0000 | 116.0000 | 16939.5000 | -10.0949 | 0.0000 | 0.0000 | 0.8542 | yes |
| qwen38-27b | p3 | 46 | 4946 | 618.0000 | 143.0000 | 14332.5000 | -10.2192 | 0.0000 | 0.0000 | 0.8740 | yes |
| qwen38-27b | p4 | 44 | 4948 | 324.0000 | 144.0000 | 20549.0000 | -9.2785 | 0.0000 | 0.0000 | 0.8112 | yes |
| qwen38-27b | p5 | 46 | 4946 | 530.0000 | 155.0000 | 12238.0000 | -10.4343 | 0.0000 | 0.0000 | 0.8924 | yes |
| gpt-oss-120b | p1 | 50 | 4942 | 164.0000 | 60.0000 | 9085.0000 | -11.2903 | 0.0000 | 0.0000 | 0.9265 | yes |
| gpt-oss-120b | p2 | 53 | 4939 | 174.0000 | 66.0000 | 9364.5000 | -11.6478 | 0.0000 | 0.0000 | 0.9285 | yes |
| gpt-oss-120b | p3 | 49 | 4943 | 174.0000 | 64.0000 | 8835.5000 | -11.1846 | 0.0000 | 0.0000 | 0.9270 | yes |
| gpt-oss-120b | p4 | 48 | 4944 | 192.0000 | 81.0000 | 17259.0000 | -10.2050 | 0.0000 | 0.0000 | 0.8545 | yes |
| gpt-oss-120b | p5 | 48 | 4944 | 170.0000 | 83.0000 | 23524.0000 | -9.5743 | 0.0000 | 0.0000 | 0.8017 | yes |

**(e) Interpretation.** H1 (reasoning-capable raters keep a different fraction of papers than non-reasoning raters) is supported pooled: reasoning kept-rate 0.9555% vs non-reasoning 1.8056% (Fisher exact p=0.0000, odds ratio=0.5247). The gap is not uniform across the panel: the two reasoning models keep 0.9175% (qwen38-27b) and 0.9936% (gpt-oss-120b), while the non-reasoning raters range from 1.1979% to 2.9649% (llama-4-scout). llama-4-scout alone keeps 2.9649% of papers, which exceeds the pooled reasoning rate, so the raw reasoning-vs-non-reasoning contrast is materially driven by llama-4-scout rather than by reasoning capability per se. Within the reasoning models, thinking depth significantly predicts keeping in 10/10 model-prompt Mann-Whitney tests: qwen38-27b: kept papers use higher reasoning tokens (mean r=0.8612); gpt-oss-120b: kept papers use higher reasoning tokens (mean r=0.8877).

## 5. Consensus Robustness Across Prompts

Over 4992 papers (5 consensus rows each): **STABLE-KEPT** (kept under all 5) = 49; **STABLE-OUT** (out-of-scope under all 5) = 4936. stable-kept ∩ stable-out is empty (asserted).

**Distribution of papers kept under exactly m prompts:**

| kept under exactly m prompts | count |
|---|---|
| 0 | 4937 |
| 1 | 4 |
| 2 | 1 |
| 3 | 1 |
| 4 | 0 |
| 5 | 49 |

**Papers whose consensus label FLIPS between prompts** (resolved kept under ≥1 prompt and out-of-scope under ≥1 other) = 6:

- **172** — PhasePrint: Exposing Cloud FPGA Fingerprints by Inducing Timing Faults at Runti…
  - p1=out-of-scope(k=2), p2=out-of-scope(k=2), p3=kept(k=3), p4=out-of-scope(k=2), p5=out-of-scope(k=2)
- **1073** — A {Spintronics} {Memory} {PUF} for {Resilience} {Against} {Cloning} {Counterfei…
  - p1=out-of-scope(k=2), p2=out-of-scope(k=2), p3=kept(k=3), p4=out-of-scope(k=2), p5=out-of-scope(k=2)
- **1155** — Testing {Techniques} for {Hardware} {Security}
  - p1=kept(k=3), p2=out-of-scope(k=2), p3=out-of-scope(k=1), p4=out-of-scope(k=1), p5=out-of-scope(k=2)
- **1333** — Capture the {Pulse}: {Impact} of {FPGA} {Resource} {Utilization} on {EM} {Fault…
  - p1=out-of-scope(k=2), p2=kept(k=4), p3=kept(k=3), p4=out-of-scope(k=2), p5=out-of-scope(k=2)
- **1663** — Side-{Channel} {Resistance} {Evaluation} {Method} using {Statistical} {Tests} f…
  - p1=kept(k=3), p2=kept(k=3), p3=kept(k=3), p4=out-of-scope(k=2), p5=out-of-scope(k=0)
- **2021** — {FPGA} implementation technique for power consumption aware tamper resistance a…
  - p1=out-of-scope(k=2), p2=out-of-scope(k=2), p3=kept(k=3), p4=out-of-scope(k=2), p5=out-of-scope(k=0)

Incomplete paper(s) (a rater vote missing, so never counted as kept or out-of-scope): paper 4973 (p3) — Towards Explaining Epsilon: A Worst-Case Study of Differential Privacy Risks.

## 6. Gold Cross-Check

Gold set = 50 papers discovered from `ground_truth_consensus` (class distribution: in-scope=16, hybrid=15, out-of-scope=19); gold-kept (in-scope + hybrid) = 31. Designated prompt: **p1**.

**(a) 2×3 table** (rows = p1 consensus; cols = gold class):

| p1 consensus | in-scope | hybrid | out-of-scope | row total |
|---|---|---|---|---|
| kept | 15 | 11 | 1 | 27 |
| out-of-scope | 1 | 4 | 18 | 23 |
| incomplete | 0 | 0 | 0 | 0 |
| col total | 16 | 15 | 19 | 50 |

**(b) Binary kept vs p1-consensus-kept** (2×2, over the 50 papers):

|  | gold kept | gold out |
|---|---|---|
| p1 kept | 26 | 1 |
| p1 out | 5 | 18 |

Cohen's kappa = **0.7537**; recall of gold-kept (31) = **0.8387**; precision = **0.9630**.

**(c) Collective blind spot** — gold-kept papers that p1-consensus calls out-of-scope (Decision-15 recall-failure list) = 5:

- **89** (gold=hybrid, k=0) — Re4PUF: A Reliable, Reconfigurable ReRAM-based PUF Resilient to DNN and Side Ch…
  - votes: qwen38-27b=out-of-scope, gemma4-31b-it=out-of-scope, gpt-oss-120b=out-of-scope, mistral-small-4=out-of-scope, llama-4-scout=out-of-scope
- **1044** (gold=hybrid, k=0) — Energy-{Efficient} and {Attacks} {Resilient} {PUF} {Design} {Exploiting} {VGSOT…
  - votes: qwen38-27b=out-of-scope, gemma4-31b-it=out-of-scope, gpt-oss-120b=out-of-scope, mistral-small-4=out-of-scope, llama-4-scout=out-of-scope
- **1053** (gold=in-scope, k=1) — Using {Unstable} {SRAM} {Bits} for {Physical} {Unclonable} {Function} {Applicat…
  - votes: qwen38-27b=out-of-scope, gemma4-31b-it=out-of-scope, gpt-oss-120b=out-of-scope, mistral-small-4=in-scope, llama-4-scout=out-of-scope
- **1117** (gold=hybrid, k=0) — A {Reconfigurable} {Arbiter} {MPUF} {With} {High} {Resistance} {Against} {Machi…
  - votes: qwen38-27b=out-of-scope, gemma4-31b-it=out-of-scope, gpt-oss-120b=out-of-scope, mistral-small-4=out-of-scope, llama-4-scout=out-of-scope
- **1659** (gold=hybrid, k=0) — A {Novel} {PUF} {Architecture} {Against} {Non}-{Invasive} {Attacks}
  - votes: qwen38-27b=out-of-scope, gemma4-31b-it=out-of-scope, gpt-oss-120b=out-of-scope, mistral-small-4=out-of-scope, llama-4-scout=out-of-scope

**(d) Per-rater vs gold** (p1 votes on the 50 papers; binary kept-vs-gold-kept Cohen's kappa + recall of the 31 gold-kept papers):

| rater | kappa | recall(gold-kept) | n_correct_kept |
|---|---|---|---|
| qwen38-27b | 0.6753 | 0.7742 | 24 |
| gemma4-31b-it | 0.7537 | 0.8387 | 26 |
| gpt-oss-120b | 0.7144 | 0.8065 | 25 |
| mistral-small-4 | 0.7537 | 0.8387 | 26 |
| llama-4-scout | 0.7537 | 0.8387 | 26 |

3×3 confusion matrices (rater vote row × gold class column):

_qwen38-27b_

| rater \ gold | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 13 | 0 | 1 |
| hybrid | 0 | 11 | 0 |
| out-of-scope | 3 | 4 | 18 |

_gemma4-31b-it_

| rater \ gold | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 15 | 0 | 0 |
| hybrid | 0 | 11 | 1 |
| out-of-scope | 1 | 4 | 18 |

_gpt-oss-120b_

| rater \ gold | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 14 | 0 | 0 |
| hybrid | 0 | 11 | 1 |
| out-of-scope | 2 | 4 | 18 |

_mistral-small-4_

| rater \ gold | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 15 | 0 | 0 |
| hybrid | 0 | 11 | 1 |
| out-of-scope | 1 | 4 | 18 |

_llama-4-scout_

| rater \ gold | in-scope | hybrid | out-of-scope |
|---|---|---|---|
| in-scope | 15 | 2 | 0 |
| hybrid | 0 | 9 | 1 |
| out-of-scope | 1 | 4 | 18 |

## 7. Disagreement Entropy

Shannon entropy (bits) of the 3-class vote-count distribution, p1, complete papers only (4992). min=0.0000, median=0.0000, p90=0.0000, max=1.5219. Mean entropy by consensus stratum: kept=0.2793 (n=51), out-of-scope=0.0205 (n=4941).

**Top-20 highest-entropy papers** (panel most split → priority human-review candidates for Decision-15 stratified sampling):

| paper_id | title | in/hybrid/out | entropy | consensus |
|---|---|---|---|---|
| 1959 | Side channel modeling attacks on 65nm arbiter {PUFs} exploiting {CMOS} device n… | 2/1/2 | 1.5219 | kept |
| 172 | PhasePrint: Exposing Cloud FPGA Fingerprints by Inducing Timing Faults at Runti… | 1/1/3 | 1.3710 | out-of-scope |
| 1658 | Reversible {Logic}-based {RO}-{PUF} {Architecture} with {Enhanced} {Security} {… | 1/1/3 | 1.3710 | out-of-scope |
| 2156 | {PUFs} {Physical} {Learning}: {Accelerating} the {Enrollment} via {Delay}-{Base… | 1/3/1 | 1.3710 | kept |
| 23 | Attacking the Protections of Hardware using Trojan-Assisted Meta Attacks | 2/0/3 | 0.9710 | out-of-scope |
| 834 | Hybrid side-channel/machine-learning attacks on PUFs: a new threat? | 0/2/3 | 0.9710 | out-of-scope |
| 1041 | {PUFMon}: {Security} monitoring of {FPGAs} using physically unclonable functions | 2/0/3 | 0.9710 | out-of-scope |
| 1073 | A {Spintronics} {Memory} {PUF} for {Resilience} {Against} {Cloning} {Counterfei… | 2/0/3 | 0.9710 | out-of-scope |
| 1123 | Early {RTL} {Analysis} for {SCA} {Vulnerability} in {Fuzzy} {Extractors} of {Me… | 3/0/2 | 0.9710 | kept |
| 1155 | Testing {Techniques} for {Hardware} {Security} | 3/0/2 | 0.9710 | kept |
| 1177 | A {SC} {PUF} {Standard} {Cell} {Used} for {Key} {Generation} and {Anti}-{Invasi… | 2/0/3 | 0.9710 | out-of-scope |
| 1253 | The {Key} is {Left} under the {Mat}: {On} the {Inappropriate} {Security} {Assum… | 2/0/3 | 0.9710 | out-of-scope |
| 1333 | Capture the {Pulse}: {Impact} of {FPGA} {Resource} {Utilization} on {EM} {Fault… | 2/0/3 | 0.9710 | out-of-scope |
| 1336 | Harmonic {Response} of {Ring} {Oscillators} under {Single} {ElectroMagnetic} {P… | 3/0/2 | 0.9710 | kept |
| 1663 | Side-{Channel} {Resistance} {Evaluation} {Method} using {Statistical} {Tests} f… | 3/0/2 | 0.9710 | kept |
| 1735 | Hardware {Trojan} {Detection} employing {Machine} {Learning}, {Physical} {Unclo… | 0/2/3 | 0.9710 | out-of-scope |
| 1767 | Effect of {Aging} on {PUF} {Modeling} {Attacks} based on {Power} {Side}-{Channe… | 0/3/2 | 0.9710 | kept |
| 1780 | Veritas-{PUF}: {A} {Countermeasure} against {X}-{Ray} {Tampering} and {Side} {C… | 2/0/3 | 0.9710 | out-of-scope |
| 1911 | Hybrid side-channel/machine-learning attacks on {PUFs}: {A} new threat? | 0/2/3 | 0.9710 | out-of-scope |
| 1942 | Electromagnetic analysis on ring oscillator-based true random number generators | 2/0/3 | 0.9710 | out-of-scope |

## 8. Sample-Design Inputs

Per-prompt population stratum sizes, full k-tally (k=0..5), and boundary lists for human-review priority: k=3 kept ids (kept-stratum oversample targets) and k=2 out-of-scope ids (out-stratum priority).

**p1** — strata: kept=51, out-of-scope=4941, incomplete=0; k-tally: k0=4808, k1=116, k2=17, k3=6, k4=7, k5=38

- k=3 kept ids (6): 1123, 1155, 1336, 1663, 1767, 1959
- k=2 out-of-scope ids (17): 23, 172, 834, 1041, 1073, 1177, 1253, 1333, 1658, 1735, 1780, 1911, 1942, 2021, 2064, 2104, 2153

**p2** — strata: kept=51, out-of-scope=4941, incomplete=0; k-tally: k0=4798, k1=122, k2=21, k3=4, k4=9, k5=38

- k=3 kept ids (4): 839, 1425, 1663, 1767
- k=2 out-of-scope ids (21): 172, 834, 1041, 1073, 1155, 1177, 1253, 1554, 1658, 1697, 1735, 1780, 1787, 1877, 1911, 1942, 2021, 2104, 2145, 2153, 3116

**p3** — strata: kept=54, out-of-scope=4937, incomplete=1; k-tally: k0=4869, k1=53, k2=15, k3=7, k4=1, k5=46

- k=3 kept ids (7): 172, 1073, 1123, 1333, 1336, 1663, 2021
- k=2 out-of-scope ids (15): 564, 834, 1063, 1067, 1068, 1117, 1118, 1177, 1362, 1677, 1911, 1933, 2111, 3143, 4330

**p4** — strata: kept=49, out-of-scope=4943, incomplete=0; k-tally: k0=4799, k1=132, k2=12, k3=4, k4=12, k5=33

- k=3 kept ids (4): 839, 1123, 1336, 1425
- k=2 out-of-scope ids (12): 23, 172, 1041, 1073, 1177, 1253, 1333, 1663, 1697, 1735, 1780, 2021

**p5** — strata: kept=49, out-of-scope=4943, incomplete=0; k-tally: k0=4864, k1=67, k2=12, k3=3, k4=8, k5=38

- k=3 kept ids (3): 1123, 1139, 1336
- k=2 out-of-scope ids (12): 23, 131, 172, 1063, 1073, 1155, 1162, 1333, 1739, 2104, 2111, 2183


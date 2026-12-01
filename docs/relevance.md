# Relevance Engine Documentation

## Overview

The relevance engine scores papers against the topic:

> *"Physical attacks on Physical Unclonable Functions (PUFs)"*

It is the **deterministic baseline** of the evaluation study (see
[`docs/evaluation.md`](evaluation.md)). Like every method in the study, it
assigns each paper one of the three classes `in-scope` / `out-of-scope` /
`hybrid` (the **hybrid rule**: a physical side-channel attack *combined with* ML
modeling → `hybrid`; pure ML/modeling → `out-of-scope`). The decision threshold
can be **derived from ground truth** with `src.relevance.derive_threshold`
(by default the recall-primary `recall_beta` criterion — F-β with β=2 —
vs `ground_truth_consensus`, with the binary positive class = *kept*
(`in-scope` + `hybrid`) and negative = `out-of-scope`; `f1` and `youden` are
also available; exposed as `puf relevance baseline --derive-threshold`); when
no ground truth is available the configurable default `0.15` applies. The resulting 3-class decisions are
ingested into `eval_runs` / `evals` so they share one `eval_run_id` namespace
with the embedding baseline and the LLM prompts.

## Methodology

## Baseline Methods Overview

The relevance engine supports the following categories of screening methods, all of which assign each paper one of the three classes `in-scope` / `out-of-scope` / `hybrid`:

1. **Deterministic baselines**: `keyword`, `bm25`, and `hybrid` (a weighted combination of keyword + BM25 scoring) implemented in `src/relevance.py`.
2. **Embedding baseline**: Cosine similarity using the Uni Passau `octen-embedding-8b` API via `src.embeddings.get_or_compute_embedding`.

### Uni Passau octen-embedding-8b Embedding Approach

The primary method for storing paper embeddings in the `paper_embeddings` table is the Uni Passau-hosted `octen-embedding-8b` model via an OpenAI-compatible API. This approach:

- **Avoids local dependencies**: Uses a hosted API from Uni Passau to avoid local `sentence-transformers`, `torch`, or `loky` multiprocessing issues in Python 3.14.
- **Endpoint**: `https://llms.innkube.fim.uni-passau.de/v1/embeddings`
- **Model**: `octen-embedding-8b`
- **Document encoding**: Text is prefixed with `- ` for document encoding as per the model's known issue.
- **Storage**: Embeddings are stored systematically in the `paper_embeddings` database table with columns `paper_id`, `model_name`, `embedding_vector` (JSON array of floats), and `computed_at` to avoid recomputation during threshold setting and classification.
- **API key requirement**: The Uni Passau API requires an access key, provided via the `api_key` parameter or the `UNIPASSAU_EMBEDDING_API_KEY` environment variable.

See `src/embeddings.py` for the implementation of `get_or_compute_embedding(conn, paper_id, model_name="octen-embedding-8b", api_key=None)`.

### Embedding Baseline Details

**How it works:**
1. It defines a `TOPIC_SENTENCE`: 
   ```
   physical attack on physically unclonable function side-channel analysis fault injection invasive semi-invasive probing
   ```
2. For each paper in the corpus, it encodes the title + abstract and the `TOPIC_SENTENCE` using the Uni Passau octen-embedding-8b API.
3. It computes the **cosine similarity** between the paper embedding and the topic sentence embedding.
4. The resulting score is a floating-point value (typically in the range `[-1.0, 1.0]`, though cosine scores may be negative or outside the `[0, 1]` band).
5. The `_classify` function maps the score and threshold to one of the 3 classes: `in-scope`, `out-of-scope`, or `hybrid`.

**First-class status:**
The embedding baseline is a **first-class method** of the study. `puf eval baseline --method embedding` runs it (model `octen-embedding-8b`) and emits 3-class decisions into the same `eval_runs` / `evals` tables as the deterministic baselines and LLM configurations.

### Batched Embedding Computation and Caching

To avoid API rate limits and timeout issues when computing embeddings for all 4992 papers, the pipeline uses **batched API calls** and **database caching**:

- **Database caching**: Before computing any embedding via the Uni Passau API, the pipeline checks the `paper_embeddings` table using `get_embedding_from_db(conn, paper_id, model_name)`. If an embedding exists, it is retrieved from the database and **not recomputed**. This ensures that already-embedded papers are never repeated.
- **Batched API calls**: For papers that do not have embeddings in the database, the pipeline computes embeddings in **batches of 64** using the `compute_embeddings_batch(texts, model, api_key)` function in `src/embeddings.py`. This reduces the number of API requests from ~4576 individual calls to ~72 batched calls, significantly reducing API timeout issues and rate limit exposure.
- **Storage**: Each computed embedding is stored in the `paper_embeddings` table immediately after computation via `store_embedding(conn, paper_id, model_name, embedding)`, ensuring the cache is updated for future runs.

This approach ensures that:
1. Already-embedded papers are never recomputed or repeated.
2. API budget and rate limits are respected by minimizing the number of API requests.
3. Embeddings of different papers are separable (verified by cosine similarity checks between different paper embeddings, which show distinct 4096-dimensional vectors with low cosine similarity values between different papers).

### Threshold Derivation for All Baselines

Just like the deterministic baselines, the embedding baseline's threshold is **derived from the ground truth** using the same optimization criteria:
- `derive_threshold(conn, method, criterion="recall_beta")` (default) finds the threshold that maximizes recall-primary F-β (β=2) under the kept-positive mapping (positive = `in-scope` + `hybrid`, negative = `out-of-scope`).
- `criterion="f1"` maximizes F1; `criterion="youden"` maximizes Youden's index. Both use the same kept-positive mapping.
- **Tie-break:** on a flat argmax plateau the sweep (ascending, `>=` update) returns the **largest (most selective)** threshold.
- The threshold used at evaluation time is stored as `effective_threshold` in the eval rationale / `relevance_evals.details`.

The `derive_threshold` function:
1. Calls `_scores_for_corpus(conn, method)` to get the scores for every paper.
2. Builds a candidate threshold grid that covers the **OBSERVED score range** (since cosine scores may be negative or outside the `[0, 1]` band, the grid is dynamically generated based on the min/max observed scores).
3. Evaluates each candidate threshold against the `ground_truth_consensus` labels to find the optimal one.

### Threshold derivation details for deterministic baselines (keyword/bm25/hybrid):
- The threshold is derived from `ground_truth_consensus` using **`recall_beta`** (F-β, β=2, recall-primary) by default; `f1` (max-F1) and `youden` (Youden's J) are also selectable.
- **Positive class (kept)**: `in-scope` **or** `hybrid` — the papers the screen must keep.
- **Negative class**: `out-of-scope` (to be discarded). A kept-gold paper predicted out-of-scope is a *miss*.
- **Disagree rows**: `disagree` rows are skipped (not yet adjudicated).
- **Candidate threshold grid**: Covers both the conventional `[0, 1]` band and the observed score range.
- **Tie-break:** the **most selective** (largest) threshold on a tied argmax plateau.
- **Fallback threshold**: `0.15` when no usable ground truth exists (this is the *only* role of 0.15).

### Derived Thresholds for Hybrid Method (keyword+BM25)

Based on the **post-correction** 50 ground truth consensus rows (in-scope: 16, out-of-scope: 19, hybrid: 15), with the **kept-positive** mapping (positive = `in-scope` + `hybrid`, negative = `out-of-scope`):

- **`recall_beta` threshold (default, β=2)**: `0.19` (95% CI from 1,000 bootstraps: 0.19–0.34)

**Recommendation:** Use the **`recall_beta` threshold of `0.19`** — recall-primary (F-β, β=2) under the kept-positive mapping. It keeps all 31 kept-gold papers (kept-recall 1.000) and is the most selective threshold on the flat keep-all plateau.

> **Historical (superseded):** the earlier max-F1 (`0.29`) and Youden's J (`0.55`) thresholds were derived with positive = `in-scope` only; they are superseded by the kept-positive `recall_beta` value above. The legacy in-scope-positive numbers (0.29 / 0.55 and their CIs) are retained only for provenance.

### Derived Thresholds for Embedding Baseline (octen-embedding-8b)

Based on the **post-correction** 50 ground truth consensus rows (in-scope: 16, out-of-scope: 19, hybrid: 15), with the **kept-positive** mapping (positive = `in-scope` + `hybrid`, negative = `out-of-scope`):

- **`recall_beta` threshold (default, β=2)**: `0.12` (95% CI from 1,000 bootstraps: 0.12–0.55)

The cosine similarity scores come from the paper's (title + abstract) embedding and the topic-sentence embedding (the topic vector is cached in `topic_embeddings`, so derivation is fully offline).

**Recommendation:** Use the **`recall_beta` threshold of `0.12`** for the embedding baseline. The run currently stored (`embedding`, run 15) still uses its run-time value `0.13`, which differs because run 15 was exported against a live-computed topic vector before the `topic_embeddings` cache was backfilled; a re-derivation with the cached vector gives `0.12` (see `docs/runs_summary.md` for provenance; no re-run yet).

> **Historical (superseded):** the earlier max-F1 / Youden's J threshold of `0.62` (positive = `in-scope` only) is superseded by the kept-positive `recall_beta` value above; the 0.56–0.64 CI belongs to that legacy in-scope-positive derivation and is retained only for provenance.

**Fallback threshold:**
If no usable ground truth exists (i.e., `ground_truth_consensus` is empty or unusable), the system falls back to a default threshold. **Via the CLI** (`puf relevance baseline` and `puf eval baseline`), the fallback is **`0.15` for every method, including the embedding baseline** — the CLI initialises the threshold to `0.15` before any derivation, and a missing/failed derivation keeps that `0.15`.

> **Note on the `0.3` library default:** the *library function* `src.baselines.export_embedding_jsonl(..., threshold=0.3)` has a default of `0.3`, but the CLI always passes an explicit value (derived, or the `0.15` fallback), so `0.3` is reached **only** when the library function is called directly without a threshold. In practice, the effective no-ground-truth fallback is `0.15` across all four methods.

This is explicitly documented: an explicit `--threshold` argument always overrides the auto-derived threshold, and when `--threshold` is not provided and no consensus labels exist, the CLI uses `0.15` for every method.

### Bootstrapping for Threshold Stability

To assess the stability of the derived thresholds and avoid overfitting risks associated with a 50-paper curated dataset, we employ a bootstrapping approach with 1,000 iterations to obtain confidence intervals for the threshold (all three criteria, with `recall_beta` as the default), along with per-class metric stability.

**What the bootstrap does and does not do.** The threshold is found by a **single sweep over the full 50-paper gold set** (`derive_threshold`). The bootstrap (`src.bootstrap_thresholds.bootstrap_threshold_stability`, seed 42) does **not** re-select the threshold — it is a **stability diagnostic only**: it resamples the 50 ground-truth-consensus papers with replacement, re-runs the sweep per sample, and reports the resulting threshold distribution and its 95% CI. In short: the sweep *finds* the threshold; the bootstrap *estimates its stability* (CI).

The per-sample sweep uses the **kept-positive** mapping (positive = `in-scope` + `hybrid`, negative = `out-of-scope`) and the same most-selective tie-break as `derive_threshold`. The resulting CIs (corrected gold, `recall_beta`) — keyword [0.15, 0.20], bm25 [0.21, 0.41], hybrid [0.19, 0.34], embedding [0.12, 0.55] — quantify how the chosen threshold would shift under sampling variability of the 50-paper ground-truth set. The wide right edges reflect the recall-primary objective: dropping a kept paper costs little in F-β, so resamples that miss one kept paper can only ever push the threshold up.

### Topic Keyword Set

Curated from domain expertise, organised by category:

| Category | Keywords | Weight |
|---|---|---|
| Core | `puf`, `physical unclonable function` | 2.0 |
| Attacks | `power analysis`, `side-channel`, `electromagnetic`, `em analysis`, `probing`, `invasive attack`, `semi-invasive`, `delayering`, `cloning`, `modeling attack`, `machine learning attack`, `fault injection`, `laser`, `focused ion beam`, `fib`, `physical attack` | 3.0 |
| PUF types | `arbiter puf`, `ring oscillator`, `ro puf`, `sram puf`, `bistable ring`, `puf-based`, `memory puf`, `butterfly puf` | 1.5 |

### Scoring Algorithm

1. **Preprocessing:** Lowercase, remove punctuation, normalise whitespace.
2. **Keyword matching:** Count **word-boundary** matches of topic keywords in the
   abstract (`\bkeyword(s|es)?\b`, longest keyword first, overlapping spans
   counted once). Word boundaries matter: bare substring containment made the
   3-letter signal `fib` match "fiber" / "fibrosis" / "Fibonacci"; the optional
   plural keeps "physical attacks" / "PUFs" / "side-channels" matching. Weight
   by category.
3. **BM25 scoring:** Build a corpus from all abstracts. Compute BM25 score of each abstract against the concatenated topic keyword set.
4. **Composite score:** `score = 0.4 * normalized_keyword_score + 0.6 * BM25_score`
5. **Threshold (auto-derived per method from ground truth):** whenever
   `ground_truth_consensus` has rows, the cut-off used by the fall-back branch of
   the 3-class rule is **derived automatically** by
   `derive_threshold(conn, method, criterion="recall_beta", step=0.01)` (default `recall_beta`, F-β β=2; `f1` / `youden` also available) — this is
   done internally by `evaluate_corpus`, `puf relevance baseline` and
   `puf eval baseline --method embedding`, so the same threshold that was optimised against the
   curated labels is the one applied to the corpus. The sweep covers the `[0, 1]`
   band **and** the observed score range (cosine similarities may be negative or
   values outside the `[0, 1]` band) and maximises recall-primary F-β by default (or F1 /
   sensitivity+specificity−1 for the other criteria) against `ground_truth_consensus`, with the
   **kept** class (`in-scope` + `hybrid`) as positives, `out-of-scope` as negatives and `disagree`
   skipped; on a tied argmax plateau the **most selective** (largest) threshold wins. It returns
   `None` (→ keep the `0.15` fallback via the CLI for every method)
   when there is no usable ground truth, and it never writes to
   the database (scores come from `_scores_for_corpus`). An explicit `--threshold` always
   overrides the derived value. The applied value is recorded as `effective_threshold`. When storing, the engine writes the 3-class
   `relevance_class` onto `papers` and ingests decisions into `eval_runs` / `evals`;
   with `store=False` nothing is persisted.

### BM25 Parameters

- `k1 = 1.5` (term frequency saturation)
- `b = 0.75` (length normalisation)

## Usage

```bash
# Evaluate the whole corpus with the hybrid baseline. The threshold is
# AUTO-derived from ground truth when curated labels exist; 0.15 is only the
# fallback when there is no usable ground truth.
puf relevance evaluate --method hybrid

# Same, without persisting anything
puf relevance evaluate --method hybrid --no-store

# Evaluate a single paper
puf relevance paper 42 --method hybrid

# Deterministic baseline: threshold is AUTO-derived from ground truth when it
# exists; --derive-threshold forces re-derivation, --threshold overrides it.
puf relevance baseline --method hybrid --derive-threshold [--criterion youden]
puf relevance baseline --method hybrid --threshold 0.2   # explicit override

# Print the ground-truth-derived threshold for every baseline method
puf relevance derive-threshold --method all [--criterion youden]

# Embedding baseline (octen-embedding-8b) -> 3-class decisions
# (threshold also auto-derived from ground truth when present)
puf eval baseline --method embedding --out data/evals/embedding.jsonl
```

The deterministic baseline and embedding baseline both land in `eval_runs` / `evals`; analyse
them together via [`docs/analysis.md`](analysis.md) (e.g. `puf analyze all`).

## Interpreting Scores

The composite score is continuous, but the decision is the 3-class label
(`papers.relevance_class`, also in `evals.decision`):

| Label | Meaning |
|---|---|
| `in-scope` | Physical attack on a PUF (side-channel / fault injection / invasive-semi) |
| `out-of-scope` | Not a physical attack (e.g. pure ML/modeling CRP attack) |
| `hybrid` | Physical side-channel **+** ML/modeling combined |
| (unlabeled) | Not yet evaluated |

The continuous score still orders borderline papers; use it for ranking, not as
a binary gate.

## Tuning

To adjust relevance sensitivity:
- Prefer deriving the threshold from ground truth (`derive_threshold(...)`, run via
  `puf relevance derive-threshold`) over hand-tuning `--threshold`; the `0.15`
  default is only the fallback for corpora without consensus labels (the CLI uses
  `0.15` for every method, including the embedding baseline; `0.3` is only the
  library-level default of `export_embedding_jsonl` when called directly), and
  `evaluate`/`baseline`/`embedding` already auto-derive it. An explicit
  `--threshold` still overrides the derived value.
- The 15 LLM methods (`config/eval_models.json`) are **threshold-free**: they return
  `in-scope`/`out-of-scope`/`hybrid` directly from the prompt, so no cut-off applies.
- Adjust `--keyword-weight` and `--bm25-weight` to change method preference.

## Extending Keywords

Edit `src/relevance.py` and modify `TOPIC_KEYWORDS`. Add new categories or keywords as needed for your specific research question.

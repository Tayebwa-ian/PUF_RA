# Evaluation Study — Protocol & Methodology

This document specifies how the pipeline **evaluates the tools** (LLM prompts and
baselines) used to build a Systematication-of-Knowledge (SoK) paper on physical
attacks on PUFs. It is the study protocol; follow it *before* tuning anything.

> **Thesis framing (locked):** we evaluate screening *tools*, not the paper
> itself. The LLMs under study are screening aids under evaluation, never
> co-authors. ML/modeling attacks are explicitly **out of scope** as physical
> attacks.

---

## 1. Research questions

- **RQ1** — Do LLM-based screening prompts agree with the expert ground truth
  more than the deterministic baseline?
- **RQ2** — Which prompt design (zero-shot / zero-shot+CoT / explicit-CoT /
  few-shot / few-shot+CoT) yields the best precision-recall trade-off at the
  lowest cost?
- **RQ3** — Which LLM (3 models, configurable) is most reliable?
- **RQ4** — Does an embedding baseline help where keyword/BM25 fails
  (e.g. paraphrase, hybrid cases)?
- **RQ5** — What are the cost / reproducibility trade-offs, and do LLM judges
  exhibit bias on this task?

## 2. Design

**Methods compared (factorial) — all emit the same 3-class labels.**
Every method (the deterministic keyword/BM25/hybrid baseline, the embedding
baseline using the Uni Passau octen-embedding-8b API, and the 30 LLM
configurations) assigns each paper one of the three classes `in-scope` /
`out-of-scope` / `hybrid`, so metrics are directly comparable. **Hybrid rule:**
a paper that combines a *physical* side-channel measurement *with* ML/modeling
(e.g. power/EM traces fed to an ML model) is labelled `hybrid`; a pure
ML/modeling CRP attack stays `out-of-scope`, and a pure physical attack is
`in-scope`.

- Deterministic baseline: `keyword`, `bm25`, `hybrid` (`src/relevance.py`). **Thresholds are auto-generated and applied** once `ground_truth_consensus` is populated: `evaluate_corpus`, `puf relevance baseline` and `puf eval baseline --method embedding` derive the per-method cut-off via `src.relevance.derive_threshold(conn, method, criterion)` automatically and use it (default criterion `recall_beta`, F-beta with beta=2; `f1` and `youden` are available), falling back to the `0.15` default only when no usable consensus labels exist (inspect with `puf relevance derive-threshold --method all`). `puf eval baseline` (all four methods incl. `embedding`) accepts the same flags explicitly — `--derive-threshold`, `--criterion`, `--beta`, `--precision-floor` (plus `--run`, the repetition index recorded in the JSONL) — so a full-corpus export derives its cut-off when `--derive-threshold` is passed (an explicit `--threshold` always wins over the derivation; without ground truth it falls back to the `0.15` default). The 30 LLM configurations are **threshold-free** — they return the 3-class decision directly from the prompt. Baseline decisions are written into `evals` via `eval_store`.
- **Embedding baseline — first-class method.** Uses the Uni Passau-hosted
  `octen-embedding-8b` model via the OpenAI-compatible API endpoint
  `https://llms.innkube.fim.uni-passau.de/v1/embeddings`. `puf eval baseline --method embedding` runs it, emits 3-class decisions, and
  ingests them into `eval_runs` / `evals` (method `embedding`, `eval_runs.model` =
  `octen-embedding-8b`). It is a
  required comparison point.
- **Uni Passau octen-embedding-8b API approach — primary method for paper embeddings storage.** Uses a hosted embedding API from Uni Passau to avoid local `sentence-transformers`, `torch`, or `loky` multiprocessing issues in Python 3.14. The API endpoint is `https://llms.innkube.fim.uni-passau.de/v1/embeddings` with model `octen-embedding-8b`. Embeddings are stored in the `paper_embeddings` table to avoid recomputation during threshold setting and classification. See `src/embeddings.py` for `get_or_compute_embedding`.
- **30 LLM configurations = 5 prompts (P1-P5) × 6 LLMs** — 2 configured in
  `config/eval_models.json` (FAITH shared API: `qwen38-27b`, `gemma4-31b-it`) and 4
  (`gpt-oss-120b`, `mistral-small-4`, `llama-4-scout`, `deepseek-v4.1-flash`) served by
  the FAITH-HPC vLLM job (Decisions 16/19, `docs/slurm_client.md`; deliberately not
  in `eval_models.json`). No hard-coded model ids in source.

**Ground truth (human task — you + one co-annotator):**
- 30–50 papers, stratified across `in-scope` / `out-of-scope` / `hybrid`.
- Two independent annotators; inter-rater agreement reported (Cohen's κ for 2,
  Fleiss' κ for >2). Disagreements flagged `disagree` for adjudication.
- Exact format & labels: `docs/ground_truth_guidelines.md`.

## 3. Prompts (best-practice design)

All LLM prompts are stored in `config/prompts.py` as string constants with XML tags for sections. The five prompt templates are:

- **P1 — zero-shot (`P1_ZERO_SHOT_PROMPT`)**: minimal, just the label definitions + JSON schema.
- **P2 — zero-shot + implicit CoT (`P2_ZERO_SHOT_COT_PROMPT`)**: numbered reasoning steps worked through in the model's head; JSON-only final output.
- **P3 — explicit CoT (`P3_EXPLICIT_COT_PROMPT`)**: step-by-step reasoning in a `<thinking>` block before a single JSON object.
- **P4 — few-shot (`P4_FEWSHOT_PROMPT`)**: 3 worked examples (in/out/hybrid) targeting the hard borderline cases; JSON-only final output.
- **P5 — few-shot + CoT (`P5_FEWSHOT_COT_PROMPT`)**: 3 worked examples + `<thinking>` reasoning before the JSON.

Prompts are accessed via the `get_prompt(prompt_id)` function in `config/prompts.py`, which returns the appropriate template string based on the prompt ID (`p1`-`p5`).

Designed per current prompt-engineering guidance (system/user split, explicit role,
structured JSON output, few-shot only where the boundary is subtle, recency-bias
restatement of the critical rule). See `docs/prompts.md` for the rationale.

## 4. Output contract

Each evaluation is one line of JSONL (`data/evals/*.jsonl`) with the schema
consumed by `src/eval_store.ingest_eval_file`:

```json
{"eval_id":"eval-1-42","paper_id":42,"title":"...","method":"llm","model":"gpt-4o",
 "model_version":"2024-08","prompt_id":"P2","decision":"in-scope","score":0.9,
 "confidence":0.9,"matched_keywords":["power analysis"],"rationale":"...",
 "temperature":0.0,"run":1,"timestamp":"ISO8601",
 "base_url":"https://llms.innkube.fim.uni-passau.de/v1",
 "models_snapshot":"[<raw /v1/models payload>]",
 "prompt_tokens":1234,
 "completion_tokens":56,
 "total_tokens":1290,
 "reasoning_tokens":12,
 "cached_prompt_tokens":1024,
 "system_fingerprint":"vllm-0.29.0-tp2-374bd135",
 "latency_ms":842}
```

`decision` is always one of the three labels (matching ground truth), so metrics
align directly. LLM records additionally carry per-call provenance:
`base_url` (the API endpoint called) and `models_snapshot` (the raw `/v1/models`
payload captured once at run start — the API exposes no model version field),
plus token usage (`prompt_tokens`, `completion_tokens`, `total_tokens`,
`reasoning_tokens`, `cached_prompt_tokens` — the last two `null` when the API
does not report them), `system_fingerprint`, and `latency_ms`, which is
measured client-side (the API reports no server-side latency).

## 5. Database & the single source of truth for `eval_run_id`

Tables (see `database_struct.sql` / `src/db_schema.py`):
- `ground_truth` (per annotator), `ground_truth_consensus` (agreed labels + κ).
- `eval_runs` (method/model/prompt/temp/repetition — idempotent key;
  LLM runs additionally store `base_url` and `models_snapshot` — set on run
  creation, first-writer-wins),
  `evals` (per-paper 3-class decision + score; LLM records additionally store
  `prompt_tokens`, `completion_tokens`, `total_tokens`, `reasoning_tokens`,
  `cached_prompt_tokens`, `system_fingerprint`, `latency_ms` — all `NULL` for
  baseline records, which carry none of these fields).
- `llm_judge` (optional LLM-as-judge quality scores).
- `paper_embeddings` (paper embeddings storage: `paper_id`, `model_name`,
  `embedding_vector` [JSON array of floats], `computed_at`).

**Contract — `eval_runs.id` is the canonical `eval_run_id`.** It is the single
source of truth for a run:
- *Every* method's decisions (keyword, BM25, hybrid baseline, embedding, and all 30 LLM configs) live in `evals`, keyed by `evals.run_id = eval_runs.id`. There is one row per `(run_id, paper_id)`.
- `relevance_evals` is **only** a raw-score detail (per-method continuous
  scores for the deterministic baselines) — it is *not* where run identity or
  the authoritative 3-class decisions live. Query `evals` + `eval_runs` for any
  cross-method comparison.
- This is what makes the embedding, deterministic, and LLM results directly
  comparable under one `eval_run_id` namespace.

Analysis of these results (plots, distributions, per-run metrics) is described in
[`docs/analysis.md`](analysis.md); the analyst agent computes them via the MCP
server.

## 6. Metrics & statistics

For each `eval_runs` row vs the consensus gold standard (`src/eval_store.compute_metrics`):
- Per-class **Precision / Recall / F1** (macro), overall **accuracy**. Per-class metrics are computed for both the 2-class mapping (keep vs. discard: kept = `in-scope` ∪ `hybrid` positive vs. `out-of-scope` negative) and the 3-class labels (`in-scope`, `out-of-scope`, `hybrid`).
- **Cohen's κ** between method decisions and consensus.
- **ROC-AUC** (binary, kept positive) where a continuous `score` exists,
  reported as the scalar `auc_kept` (no per-threshold curve is stored, so the
  per-run plot is the 3×3 confusion matrix — `analysis.plot_confusion`).
- **Threshold derivation** for the deterministic baselines: recall-primary F-β (`recall_beta`, β=2) sweep
  vs `ground_truth_consensus` (`src.relevance.derive_threshold`), now applied
  **automatically** by `evaluate` / `baseline` / `embedding` once curated labels exist;
  the LLM methods skip it (threshold-free). Reproducibility (`temperature=0`, ≥3
  runs) is unchanged.
- Paired comparisons: **McNemar's test**, **bootstrap CIs**, **Holm–Bonferroni**
  across the 10+ methods.
- **LLM-as-judge** (optional): pin an *out-of-family* judge model, swap candidate
  order, length-control, and report bias diagnostics (position / verbosity /
  self-preference). See [`docs/llm_judge.md`](llm_judge.md).

## 7. Reproducibility

- `temperature = 0` (greedy); each configuration run **≥ 3 times**, report mean ±
  variance.
- Models and prompts are **config-driven** (`config/eval_models.json`,
  `config/prompts.py`) — never hard-coded.
- The protocol above is fixed up front (pre-registration-style) to avoid post-hoc
  tuning. Log `config_hash` per run.

## 8. Threats to validity

- **Construct** — the baseline's keyword set conflates ML/modeling with physical
  attacks; this is corrected by the scope lock and the 3-class scheme.
- **Internal** — prompt wording / order; mitigated by the critical rule being
  repeated at the end of every prompt (recency bias) and the bias-controlled
  judge.
- **External** — corpus size / representativeness; mitigated by stratification
  and ≥30 papers.
- **Conclusion** — multiple comparisons; mitigated by Holm–Bonferroni and CIs.

## 9. End-to-end commands

```bash
# 1. (You) import papers, then export a fill-in sheet
puf eval export-papers data/ground_truth/ground_truth_template.csv
# 2. (You + co-annotator) fill data/ground_truth/ground_truth.csv
puf eval groundtruth data/ground_truth/ground_truth.csv   # reports κ

# 3. Baselines -> JSONL -> DB
puf eval baseline --method hybrid --derive-threshold --run 1 \
  --out data/evals/baseline_hybrid.jsonl
puf eval baseline --method embedding --derive-threshold --run 1 \
  --out data/evals/embedding.jsonl   # derived from cached paper_embeddings
# explicit --threshold (default 0.15) wins over --derive-threshold
puf eval ingest data/evals/*.jsonl

# 4. LLM prompts (needs API) -> JSONL -> DB
puf eval screen --prompt-id P2 --model "$M" \
  --api-key "$KEY" --base-url "$URL" --query-ids 3 4 \
  --out data/evals/llm_p2_${M}.jsonl
puf eval ingest data/evals/*.jsonl

# 5. Metrics
puf eval runs
puf eval metrics <run_id>
```

### LLM screening: model-agnostic endpoint & reasoning models

`puf eval screen` accepts **any** OpenAI-compatible model id. When **both**
`--base-url` and `--api-key` are given, the id need not be registered in
`config/eval_models.json` — this is how HPC-hosted models (e.g. a local vLLM
service serving `gpt-oss-120b`) are screened with the same command. For a
registered model, the endpoint falls back to the configured env vars
(`LLM_BASE_URL` / `LLM_API_KEY`) when the flags are omitted.

Three flags extend the LLM call for reasoning models (e.g. `gpt-oss`):

- `--reasoning-effort {low,medium,high}` (default: unset) — sent to the
  server in the request body (`extra_body`) for reasoning models; omitted
  when unset.
- `--max-tokens` (default: unset) — max completion tokens; omitted when
  unset (a truncated response, `finish_reason=length`, is surfaced as a
  per-paper retry failure — raise `--max-tokens`).
- `--response-format {auto,json_object,none}` (default: `auto`) — `auto`
  keeps the per-prompt default (P1/P2/P4 `json_object`, P3/P5 unconstrained);
  use `json_object` or `none` to force a mode for servers that reject
  `response_format`.

## RQ0 human review ingest

The RQ0 reference-standard sample (the stratified 287-paper draw; see
[`docs/review_sample_protocol.md`](review_sample_protocol.md)) is ingested in
**two stages** against the `review_sample` / `review_sample_labels` /
`review_sample_consensus` tables (schema v10/v11):

1. **Stage 1 — independent labels.** Each of the two expert reviewers fills in
   a per-rater CSV using the **blinded row indices** from the review instrument
   (`S001`..`S287`) — never paper ids:

   ```bash
   puf eval review-ingest labels data/review/rater_a.csv --annotator-id rater-a
   puf eval review-ingest labels data/review/rater_b.csv --annotator-id rater-b
   ```

   CSV header `row_index,label` with an optional third column `rationale`
   (absent -> `NULL`). Labels are one of `in-scope` / `out-of-scope` /
   `hybrid`. Re-running a rater's command (e.g. after correcting the CSV) is an
   idempotent upsert on `(paper_id, annotator_id)`.
2. **Stage 2 — resolution of disagreements.** After both raters have ingested,
   disagreements (the two independent labels differ) are resolved by consensus
   discussion between the two; the outcome is recorded in a resolution CSV:

   ```bash
   puf eval review-ingest resolve \
     --file data/review/resolution.csv \
     --manifest data/analysis/review_sample.json
   ```

   CSV header `row_index,resolved_label,resolution_note` (an empty note is
   allowed); without `--file` no resolutions are applied.

**`row_index` -> paper_id contract.** The CSVs only ever carry blinded row
indices. The committed manifest
`data/analysis/review_sample.json` (`{index, paper_id, stratum, k, votes,
ensemble_label}` per row) maps them to `paper_id`s, and **every ingest
cross-checks the manifest against the DB**: each manifest `paper_id` must have a
`review_sample` row at `prompt_id='p1'` with the same `stratum` and `k`. A
stale or wrong manifest hard-fails (a one-line `ValueError` naming the paper)
instead of silently mislabelling.

**`disagree` handling.** A paper whose two independent labels differ and has no
resolution is stored with `consensus_label='disagree'`; such papers are
**excluded from the RQ0 error analysis but reported** (count + id list, as
printed by `resolve`).

**Cohen's kappa for RQ0** (3-class and binary collapse) is computed on the
**independent pre-resolution labels** — the resolved labels must not inflate the
agreement estimate. That is a protocol rule; the kappa itself is produced by the
RQ0 statistics, not by this ingest step.

**RQ0 results** then appear in
`python scripts/consensus_analysis.py --db results.db` (section
`rq0_human_vs_llm`) — a separate (later) step that reads the ingested
`review_sample_consensus` + `llm_consensus` rows.

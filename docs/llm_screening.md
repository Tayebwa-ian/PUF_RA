# LLM Screening Documentation

## Overview

The LLM screening module classifies each paper into the **three-class scheme** used by
the study — `in-scope` (physical attack on a PUF), `out-of-scope` (e.g. ML/modeling
attack), or `hybrid` (side-channel + ML) — using an OpenAI-compatible API. It emits
**structured JSONL** that feeds the evaluation harness (`src/eval_store`).

> This study *evaluates the tools* (LLM prompts) used to build the SoK paper. The
> LLM is a screening aid under evaluation, not a co-author.

These three classes are **shared by every method in the study** — the
deterministic keyword/BM25/hybrid baseline, the embedding baseline (octen-embedding-8b), and the
30 LLM configurations all emit them, so their decisions are comparable under one
`eval_run_id` namespace (`evals.run_id = eval_runs.id`; see
[`docs/evaluation.md`](evaluation.md) and [`docs/analysis.md`](analysis.md)). The
LLM prompts are one of several screening aids under evaluation, not the only
path.

## Prompt Management

All LLM prompts are stored in `config/prompts.py` as string constants with XML tags for sections. The five prompt templates are:

- **`P1_ZERO_SHOT_PROMPT`**: Minimal zero-shot prompt with label definitions and JSON schema.
- **`P2_ZERO_SHOT_COT_PROMPT`**: Zero-shot prompt with implicit chain-of-thought: the numbered reasoning steps are worked through in the model's head, and the response is JSON-only (compatible with `json_object` mode).
- **`P3_EXPLICIT_COT_PROMPT`**: Zero-shot prompt with explicit chain-of-thought: the step-by-step reasoning is written in a `<thinking>` block before a single JSON object (requires unconstrained output).
- **`P4_FEWSHOT_PROMPT`**: Few-shot prompt with 3 worked examples (in-scope / out-of-scope / hybrid) targeting hard borderline cases; JSON-only final output.
- **`P5_FEWSHOT_COT_PROMPT`**: Few-shot prompt with explicit chain-of-thought: 3 worked examples plus a `<thinking>` reasoning step before the JSON.

Prompts are accessed via the `get_prompt(prompt_id)` function in `config/prompts.py`, which returns the appropriate template string based on the prompt ID (`p1`-`p5`).

## Dynamic Ingestion of Title and Abstract

The LLM screening module dynamically ingests the paper's title and abstract using XML tags. The title and abstract are formatted and passed to the LLM as:

```xml
<paper>
<title>{title}</title>
<abstract>{abstract}</abstract>
</paper>
```

This XML structure ensures consistent formatting and clear section demarcation for the model to process.

## System Prompt Design

The five prompts are designed per current best practices (see `docs/prompts.md` and
`docs/evaluation.md`): durable rules in the system prompt, explicit role framing,
structured JSON output with a schema, few-shot examples targeting the borderline
hybrid cases (P4/P5), and the critical "ML/modeling is OUT OF SCOPE" rule repeated
at the end of every prompt (recency bias). The model must return:

```json
{
  "decision": "in-scope" | "out-of-scope" | "hybrid",
  "relevance_score": 0.0,
  "confidence": 0.0,
  "techniques": ["power analysis"],
  "rationale": "one sentence"
}
```

## Usage (emit eval JSONL)

```bash
puf eval screen \
  --model "$MODEL" \
  --prompt-id P2 \
  --out data/evals/llm_p2_${MODEL}.jsonl \
  --limit 500 \
  --concurrency 5
```

This writes one JSONL line per paper. Ingest it into the database with:

```bash
puf eval ingest data/evals/*.jsonl
```

HPC-hosted models (user vLLM) use the same command with an explicit
`--base-url http://localhost:PORT/v1 --api-key ...` and the model id as served
— see `docs/slurm_client.md`.

### Model, endpoint, and secrets

- **Explicit endpoint — any model id.** When **both** `--base-url` and
  `--api-key` are given, **any** OpenAI-compatible model id is accepted — no
  `config/eval_models.json` entry is needed. This is how the HPC-hosted vLLM
  models (`gpt-oss-120b`, `nemotron-3-super`, `mistral-small-4`) are screened;
  the cluster runbook is `docs/slurm_client.md`.
- **Registered id (or a non-explicit case).** The model must then be registered
  in `config/eval_models.json`; each missing value falls back to the
  environment variable named in that entry (currently `LLM_BASE_URL` /
  `LLM_API_KEY`, the Uni Passau FAITH endpoint). With an explicit `--base-url`
  and no `--api-key`, the key additionally falls back to the `LLM_API_KEY` env
  var. Explicit flags always win over the environment. Secrets are carried by
  the environment variables and are never stored in `config/eval_models.json`.
- **Reasoning-model flags.** `--reasoning-effort {low,medium,high}`,
  `--max-tokens N`, and `--response-format {auto,json_object,none}` are sent or
  set only when non-default (omitted otherwise) — see
  `docs/evaluation.md` §"LLM screening: model-agnostic endpoint & reasoning
  models".

### Paper selection

`--query-ids` is optional. Omit it (or pass no ids) to screen the **full
corpus**; pass one or more ids to screen only the papers attached to those
queries via the `paper_queries` junction table.

Other flags keep their defaults: `--prompt-id` (default `P1`),
`--model-version` (default empty), `--temperature` (default `0.0`), `--run`
(default `1`), `--db` (default `results.db`), `--limit` (default: all papers),
`--concurrency` (default `5`), and `--dry-run`.

```bash
# Screen a subset of papers against a specific query, full flags explicit:
puf eval screen \
  --model "$MODEL" \
  --api-key "$API_KEY" \
  --base-url "$BASE_URL" \
  --query-ids 3 4 \
  --prompt-id P2 \
  --out data/evals/llm_p2_${MODEL}.jsonl
```

### Batching

The endpoint exposes single-conversation chat completions (no multi-input
batch API); `--concurrency` issues parallel requests which the vLLM server
batches internally (continuous batching). Output order is deterministic
(paper id) regardless of completion order. Default 5 — lower it if you see
rate limiting.

## Resume & checkpoints

`puf eval screen` is crash-safe: if a run dies mid-way (API error, timeout,
or a killed process), every already-successful call stays in the database,
and re-running the **same** command resumes without re-screening.

- **Every successful call is checkpointed to the DB immediately** — each
  paper is written to `evals` (and its `eval_runs` row created on the first
  checkpoint) as soon as its LLM call returns, before the next paper starts.
  The database is the source of truth for resume, so a crash can never lose a
  completed call.
- **Re-running the same command resumes it.** The run key is
  `(method, model, model_version, prompt_id, temperature, run)` — i.e. the
  same `--model` / `--prompt-id` / `--model-version` / `--temperature` /
  `--run`. Papers already recorded for that key are skipped with **0 API
  calls**; only the missing ones are screened. If nothing is left to screen,
  the run is a no-op (no API calls, the out file is left as-is) and the
  selection size is reported.
- **The out file is reusable or refused, never silently mixed.** A partial
  out file that matches the current combination is read and its papers are
  reused (skipped). An out file that belongs to a **different** combination
  is refused with a clear `ValueError` naming the mismatched fields, and the
  file is left untouched.
- **The final JSONL is always the complete, id-ordered union.** On success,
  the file is rewritten atomically as the union of the existing (kept) records
  and the new checkpoints, sorted by paper id — so it always reflects the full
  selection, even if the previous run crashed before writing the file.

## Pilot (2026-11-05)

First end-to-end pilot of the LLM path against the real endpoint, run before
the full 15-config grid.

- **Scope:** 10 papers (first 10 by id) x qwen38-27b x P3 (prompt p3),
  temperature 0, run 1, concurrency 5; endpoint
  https://llms.innkube.fim.uni-passau.de (via `LLM_BASE_URL`/`LLM_API_KEY`);
  output `data/evals/pilot_qwen38-27b_p3_run1.jsonl`; ingested into a scratch
  DB (the live `results.db` was not modified by the pilot).
- **Result:** 10/10 classified out-of-scope (confidence 0.98-1.0); wall time
  24.7s for the 10 calls; per-call `latency_ms` 5.7-9.8s (avg 7.5s);
  `prompt_tokens` avg ~1305; `completion_tokens` avg ~327 (reasoning_tokens
  avg ~142 — thinking path active); `system_fingerprint`
  `vllm-0.29.0-tp2-374bd135` on all rows; `models_snapshot` stored (raw
  `/v1/models`, 1136 chars).
- **Provenance check:** all 7 per-call columns non-NULL;
  `total_tokens` = `prompt_tokens` + `completion_tokens` on every row; one row
  cross-checked JSONL vs DB field-by-field (match).
- **Note:** the pilot verifies the pipeline and provenance, NOT label quality
  (label accuracy is evaluated in stage 8 against `ground_truth_consensus`).
- **Prompt note:** the pilot used the former few-shot+CoT prompt (then `p3`), which
  is now `p5` — the old P3 text was moved to p5 in the 2026-11-15 prompt
  restructure. The `p3` id now denotes the explicit-CoT prompt without examples.
- **Throughput:** ~12.4s per 5-call batch at concurrency 5 -> full 15-config
  grid (4,992 papers x 15 = 74,880 calls) estimated ~52h wall at concurrency 5
  (proportionally less at higher concurrency, subject to endpoint limits).

## Model configurations & reasoning behavior

All six models in the study are screened (or pending) here. Locked shared
settings across every LLM run: `temperature=0`, `run=1`, `max_tokens=4096`,
concurrency 64 on the HPC, and the client's **auto** `response_format` mapping
(`p1`/`p2`/`p4` → `json_object`, `p3`/`p5` → none). Every JSONL / DB record
carries per-call provenance including `reasoning_tokens`, so reasoning behavior
below is *measured*, not assumed.

| Model | Served by | Reasoning behavior (measured) | Level / flags | Status |
|---|---|---|---|---|
| `qwen38-27b` | FAITH shared API (vLLM 0.29.0, TP=2) | **Reasoning model** — server-side thinking active on EVERY call (endpoint behavior; the client sends no reasoning flag) | hidden thinking, always-on; no flag | Active — 24,960/24,960 `reasoning_tokens>0` (per-prompt sums 688,408 / 701,415 / 923,356 / 803,054 / 899,973; max 7,440; fingerprint `vllm-0.29.0-tp2-374bd135`) |
| `gemma4-31b-it` | FAITH shared API (vLLM 0.29.0, TP=2) | **Non-reasoning** — p3/p5 CoT lives in the visible completion text only | no thinking budget; flag N/A | Active — 24,960/24,960 `reasoning_tokens=0` (fingerprint `vllm-0.29.0-tp2-0332c36f`) |
| `gpt-oss-120b` | FAITH HPC (in-cluster vLLM 0.31.0, TP=2, `gpt_oss_mxfp4`) | **Reasoning model** — vLLM separates the reasoning tokens; the model's built-in default effort | **medium** (`REASONING_EFFORT` deliberately omitted — decision 2026-12-12) | Active — 24,960/24,960 `reasoning_tokens>0` (sums 356,466 / 393,206 / 393,650 / 479,018 / 465,002; max 727; fingerprint `vllm-0.31.0-tp2-720bfcc6`) |
| `mistral-small-4` | FAITH HPC (in-cluster vLLM, TP=2, FP8) | **Non-reasoning** — vLLM reports no reasoning breakdown | no thinking budget; flag omitted | Active — 24,960/24,960 `reasoning_tokens=null` |
| `nemotron-3-super` | FAITH HPC (in-cluster vLLM, TP=2, FP8) | **Reasoning model** (2026-12-13 diagnostic; the earlier "non-thinking" label was wrong — its responses carry a blank line + `<thinking>` markers folded into `content`; vLLM does not separate its reasoning) | degenerate on unconstrained prompts: unclosed `<thinking>`, EOS mid-thinking, no JSON (`docs/failure_findings.md`) | **EXCLUDED from analysis (Decision 18)** — runs retained in `results.db` (24,833 evals; p3/p5 short 6/121) |
| `llama-4-scout` | FAITH HPC (in-cluster vLLM, TP=4, native BF16 ~217 GB on 4×A100) | **Non-reasoning instruct model** (Meta Llama 4 Scout, 109.4B MoE / 17B active) | no thinking budget; flag omitted | Pending — replacement for nemotron (Decision 18) |
| `deepseek-v4.1-flash` | FAITH HPC — Kuat2 8×H200-141G, in-cluster vLLM, TP=8 | **REASONING model** per vendor docs (thinking mode + numeric reasoning effort) — measured `reasoning_tokens` pending smoke run; `REASONING_EFFORT` omitted (model default) until measured, same policy as gpt-oss-120b | vendor recommends temperature=1.0/top_p=1.0/max_tokens≥256K — study keeps temperature=0 (locked protocol; Decision 19) | Pending — 6th model (Decision 19); native 763B checkpoint, no quantization; `--language-model-only` (text-only, multimodal off) |

- Reasoning behavior is **measured** from the per-call `reasoning_tokens` / raw
  responses, never assumed — the nemotron mislabel is the cautionary case.
- `qwen38-27b`'s hidden thinking is constant across the 5 prompts (the prompts
  restructure only the **visible** output).
- For the 3 HPC models the reasoning level is a fixed serving property, so
  cross-model prompt comparisons hold reasoning behavior constant.
- The two unconstrained prompts (p3/p5) are the only ones at per-model parse
  risk — the nemotron case is the measured instance (127/24,960); any new model
  gets a p5 smoke check first.

## Verification

`verify_excerpt` (legacy 2-class path) still checks excerpt presence. For the eval
path, `screen_to_jsonl` validates that `decision` is one of the three classes and
writes the fixed schema; invalid responses raise so they can be retried.

## Dry Run

`puf eval screen --dry-run` writes placeholder JSONL without calling the API.

## Legacy 2-class storage

The older `puf screen` (REVIEW/EXCLUDE) path stores decisions in the `decisions`
table (`run_id`, `paper_id`, `decision`, `criterion`, `justification`, `excerpt`,
`excerpt_verified`, `tokens_used`). The evaluation study uses the newer 3-class
`evals` / `eval_runs` tables instead.

All evaluation results (baseline, embedding, LLM) are analysed together via the
analyst agent / `/analyze` command — see [`docs/analysis.md`](analysis.md).

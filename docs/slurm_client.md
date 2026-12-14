# TASK-018 — FAITH HPC model-agnostic screening client (runbook)

## What this is
A model-agnostic screening-client job for **FAITH-HPC-hosted vLLM models** (first:
`gpt-oss-120b` on a user-hosted vLLM; any OpenAI-compatible model works). One
co-located GPU job starts the user's existing vLLM image on a compute node and runs
the screening client against `http://localhost:PORT/v1` — **no SSH tunnel**
(Apptainer shares the host network namespace). Checkpoint/resume uses the committed slim corpus DB (`data/corpus/screening.db`,
shipped in the clone; checkpointed in place on `/shared`); the **JSONL is the
deliverable**, ingested locally. This design is recorded as Decision 16 in `docs/design_decisions.md`.

## Prerequisites
- FAITH access + account. Find your account:
  ```
  sacctmgr show associations where user=$USER format=Account%20,Partition%20,QOS%30
  ```
  Fill the placeholder `<MY_ACCOUNT>` in `cluster/screen_model.sbatch`
  (`#SBATCH --account=`) with the account that has `gpu` partition access.
- Login node hostname — placeholder below is **`FAITH_LOGIN`**
  (e.g. `freia.fim.uni-passau.de`). Replace it in every command.
- Existing user-managed artifacts under `/shared/$USER/jobs/`:
  - `vllm.sif` — the proven vLLM Apptainer image.
  - `api_key.txt` — the vLLM API key; `chmod 600 api_key.txt`.
- This repo's venv (local machine) for export/ingest: `.venv/`.

## Step A — put the repo on the cluster (login node)

The slim corpus DB (`data/corpus/screening.db`, ~8.8 MB, 4992 papers) is committed to the repo, so a clone contains everything the job needs — no local export, no rsync of the DB:

```
cd /shared/$USER/jobs
git clone <REPO_URL> puf
```

- Replace `<REPO_URL>` with the remote's clone URL (e.g. the FIM GitLab SSH/HTTPS url of this repo; `git remote -v` on any existing clone shows it).
- If the corpus grows later: regenerate locally with `.venv/bin/python scripts/export_screening_db.py` (default target `data/corpus/screening.db`), commit + push the updated DB, then `cd puf && git pull` on the login node.
- Alternative if you cannot clone from the login node (offline cluster): from your local machine, `rsync -avz --exclude .git --exclude .venv --exclude results.db --exclude .kilo /home/passwd/PUF_RA/ ${USER}@FAITH_LOGIN:/shared/$USER/jobs/puf/` (the committed `data/corpus/screening.db` is inside the repo, so it ships; the job validates `${PUF_DIR}/data/corpus/screening.db`).

## Step B — build the client image (login node)
```
systemctl --user start buildkitd.socket
export BUILDKIT_HOST=unix:///run/user/$(id -u)/buildkit/buildkitd.sock
cd /shared/$USER/jobs/puf/cluster
apptainer build /shared/$USER/jobs/puf/puf.sif buildkit:.
```
- BuildKit cache lives in `/local/$USER/buildkit`; `buildctl prune` to clean up.
- Rebuild only if `cluster/Dockerfile` changes — **code edits do NOT require a rebuild**
  (the repo is bind-mounted at runtime).

## Step C — smoke test (login node)
```
PAPER_LIMIT=5 PROMPTS="p1" sbatch cluster/screen_model.sbatch
```
Expect 1 job, ~5–30 min (mostly vLLM model load; faster with a warm HF cache /
torch-compile cache). Watch it live — the job prints timestamped lines to its
`.out` file, and each prompt's full client output (the per-paper
`Paper N: <decision> (conf=...)` lines) is teed to its own log:

    tail -f /shared/$USER/jobs/logs/puf-screen_<jobid>.out
    tail -f /shared/$USER/jobs/logs/screen_gpt-oss-120b_p1_1.log

**Done =** `squeue --me` no longer lists the job AND the `.out` ends with
`SCREENING DONE model=gpt-oss-120b prompts=p1` followed by `JOB END (exit 0)`,
AND the JSONL has 5 lines:

    wc -l /shared/$USER/jobs/results/gpt-oss-120b/llm_gpt-oss-120b_p1_1.jsonl

## Step D — full run (login node)
```
sbatch cluster/screen_model.sbatch
```
Defaults: all 5 prompts, full 4992-paper corpus, concurrency 64. Expected wall time:
a few hours (22 h job cap; the `gpu` partition max is 28 h).

Monitor the same way as Step C: `tail -f` the job `.out` for the per-prompt
`=== Screening ... ===` / `--- prompt pN done: N records ---` lines, or the
per-prompt `screen_<model>_<prompt>_1.log` for per-paper progress. **Done =**
`SCREENING DONE model=<MODEL_ID> prompts=...` + `JOB END (exit 0)` in the `.out`
and 5 JSONL files with 4,992 lines each under `/shared/$USER/jobs/results/<MODEL_ID>/`
(the final summary table in the `.out` lists them). If the job stops early with
`JOB END (exit 1)` it fail-fasted (a prompt failed or wrote 0 records) — the
`.out` names the cause and the prompt log; re-submit to resume from the checkpoint.

If a future model or corpus outgrows one job's time limit, split across jobs:
```
PROMPTS="p1 p2" sbatch cluster/screen_model.sbatch
PROMPTS="p3 p4 p5" sbatch cluster/screen_model.sbatch
```
The shared `screening.db` checkpoint makes the second job skip already-done papers
(no re-calls).

## Dynamic resource sizing (per-model GPU/RAM/flags)

**Why:** Slurm parses `#SBATCH` directives **before** the script body runs, so GPU/RAM/CPUs cannot be set with env vars. The file's `#SBATCH` defaults (2× `a100-sxm`, 16 cpus, 128G, 22h) suit the FP8 models that fit in ≤ ~110 GB at `TP=2`. Larger models override the resources with **sbatch command-line flags**, which take precedence over the in-file `#SBATCH` directives:

    sbatch cluster/screen_model.sbatch --gres=gpu:<TYPE>:<N> --cpus-per-task=<N> --mem=<SIZE>

**FAITH GPU nodes** (source: https://faith.pages.fim.uni-passau.de/public-docs/slurm/hardware/, 2026-12-13):

| node | partition | GPUs (VRAM each) | GRES | node RAM | use case here |
|---|---|---|---|---|---|
| Kuat2 | gpu | 8× H200 SXM (141 GiB) | `h200` | 2048 GiB | DeepSeek-V4.1-Flash (763B params, ~511 GB checkpoint) |
| Rhaegal / Starforge | gpu | 8× A100 SXM (80 GiB) | `a100-sxm` | 1024 / 2048 GiB | TP=8 A100 fallback; the current 2×A100 jobs use these |
| Corellia / Deathstar | short, gpu | 4× L40S / RTX A6000 (48 GiB) | `l40s` / `rtx_a6000` | 512 GiB | smaller models only |

- All Nvidia nodes carry the `nvidiagpu` feature; GPU-size constraints `--constraint=gpumem.<N>gib` exist for 11/16/20/24/48/80/141 GiB (request the smallest size that fits).
- **Budget (FAITH docs):** requesting more or larger GPUs raises your compute-budget usage and lowers the priority of subsequent jobs — request only what the model needs, and profile with `seff-gpu` if unsure.

**New serving env vars** (override at sbatch time, `set -u` safe):

| var | default | meaning |
|---|---|---|
| `MAX_MODEL_LEN` | `131072` | passed to `vllm serve --max-model-len` (max context length) |
| `MAX_NUM_SEQS` | `64` | passed to `vllm serve --max-num-seqs` (max concurrent sequences) |
| `EXTRA_VLLM_ARGS` | `""` (empty) | arbitrary extra `vllm serve` flags, spliced onto the serve command — e.g. `--model-impl transformers --trust-remote-code` for architectures the `vllm.sif` build (vLLM 0.31.0) lacks natively (vLLM's official Transformers modeling backend), or `--enable-expert-parallel` |

**Text-only serving:** the job always passes `--language-model-only`. For multimodal repos (e.g. DeepSeek-V4.1-Flash, `Image-Text-to-Text`) this skips the vision tower, so the job serves **text inference only** and frees VRAM for KV cache — which is what screening needs.

**Example (DeepSeek smoke form; finalized in the per-model matrix):**

    MODEL_ID=deepseek-v4.1-flash HF_REPO=deepseek-ai/DeepSeek-V4.1-Flash-1017 TP_SIZE=8 PAPER_LIMIT=5 PROMPTS="p1" sbatch cluster/screen_model.sbatch --gres=gpu:h200:8 --cpus-per-task=64 --mem=1T

## Per-model configuration matrix

All six study models in one table: where each is served, the exact `sbatch`
submit line, and the measured (or planned) reasoning behavior. The two FAITH
shared-API models need no HPC job at all — they are configured in
`config/eval_models.json` and screened with `puf eval screen`.

| Model | HF repo (quant) | Size / VRAM | GPUs (sbatch submit line) | TP | Serving flags (EXTRA_VLLM_ARGS / MAX_MODEL_LEN / MAX_NUM_SEQS) | Reasoning (measured/planned) | HF token | Notes |
|---|---|---|---|---|---|---|---|---|
| `qwen38-27b` | n/a — FAITH shared LLM API | 27B, vLLM 0.29.0 behind the shared API | FAITH shared API — no HPC job (`config/eval_models.json`) | 2 (server-side) | n/a — service-managed | Measured — reasoning model: 24,960/24,960 `reasoning_tokens>0` (max 7,440); fingerprint `vllm-0.29.0-tp2-374bd135` | none | Server-side hidden thinking, always on; the client sends no reasoning flag |
| `gemma4-31b-it` | n/a — FAITH shared LLM API | 31B, vLLM 0.29.0 behind the shared API | FAITH shared API — no HPC job (`config/eval_models.json`) | 2 (server-side) | n/a — service-managed | Measured — non-reasoning: 24,960/24,960 `reasoning_tokens=0`; fingerprint `vllm-0.29.0-tp2-0332c36f` | none | p3/p5 CoT lives in the visible completion text only |
| `gpt-oss-120b` | `openai/gpt-oss-120b` (gpt_oss_mxfp4) | ~60.8 GB | `sbatch cluster/screen_model.sbatch` (all defaults: 2× `a100-sxm`, 16 cpus, 128G) | 2 | defaults (`MAX_MODEL_LEN=131072`, `MAX_NUM_SEQS=64`, no `EXTRA_VLLM_ARGS`) | Measured — reasoning model: 24,960/24,960 `reasoning_tokens>0`; model default effort (`REASONING_EFFORT` omitted — decision 2026-12-12) | none | Proven config; the 5 smoke papers are reused in the full run (same run key → no re-calls) |
| `mistral-small-4` | `mistralai/Mistral-Small-4-119B-2603` (FP8) | 119B MoE, ~119 GB (FP8) | `MODEL_ID=mistral-small-4 HF_REPO=mistralai/Mistral-Small-4-119B-2603 sbatch cluster/screen_model.sbatch` | 2 | defaults (`MAX_MODEL_LEN=131072`, `MAX_NUM_SEQS=64`, no `EXTRA_VLLM_ARGS`) | Measured — non-reasoning: 24,960/24,960 `reasoning_tokens=null` | none | Apache-2.0; fast (few active params); `REASONING_EFFORT=""` omits the flag |
| `nemotron-3-super` | `nvidia/NVIDIA-Nemotron-3-Super-120B-A12B-FP8` | 120B-A12B MoE, ~120 GB (FP8) | `MODEL_ID=nemotron-3-super HF_REPO=nvidia/NVIDIA-Nemotron-3-Super-120B-A12B-FP8 sbatch cluster/screen_model.sbatch` | 2 | defaults (`MAX_MODEL_LEN=131072`, `MAX_NUM_SEQS=64`, no `EXTRA_VLLM_ARGS`) | Measured — reasoning model, degenerate on unconstrained CoT (127 omissions on p3/p5) | none | **EXCLUDED from analysis (Decision 18, `docs/failure_findings.md`) — provenance only; do not submit.** Runs kept in `results.db` |
| `llama-4-scout` | `meta-llama/Llama-4-Scout-17B-16E-Instruct` (native BF16 — official release, NOT the community `-FP8` variant) | 109.4B MoE / 17B active (16 experts), ~217 GB (≈202 GiB); native BF16 does not fit 2× A100-80G (160 GiB) — 4× A100-80G (320 GiB) at TP=4 is the minimum | `MODEL_ID=llama-4-scout HF_REPO=meta-llama/Llama-4-Scout-17B-16E-Instruct TP_SIZE=4 sbatch --gres=gpu:a100-sxm:4 --cpus-per-task=32 --mem=256G cluster/screen_model.sbatch` | 4 | defaults (`MAX_MODEL_LEN=131072` — native 10M context capped for screening; `MAX_NUM_SEQS=64`, no `EXTRA_VLLM_ARGS`); `--language-model-only` (job default — text-only, vision tower not loaded) | Confirmed non-reasoning (model card, 2026-12-14): `chat_template.jinja` has no thinking mode; `REASONING_EFFORT` omitted | **required** — Llama 4 license, `hf_token.txt` (see *Gated models*); the job logs `hf_token=present`/`hf_token=absent` on the `Starting vLLM:` line | Submitted 2026-12-14 (in flight) — pending completion + ingest; nemotron-3-super replacement (Decision 18); first run downloads ~217 GB into the HF cache |
| `deepseek-v4.1-flash` | `deepseek-ai/DeepSeek-V4.1-Flash-1017` (native mixed precision — FP8 dense + FP4 experts; no separate quantization step) | 763B params (763,205,315,794); ~511 GB (475 GiB) checkpoint (fits 8× H200-141G = 1.128 TB with ~650 GiB headroom for KV + activations; 8× A100-80G = 640 GiB does not fit) | `MODEL_ID=deepseek-v4.1-flash HF_REPO=deepseek-ai/DeepSeek-V4.1-Flash-1017 TP_SIZE=8 sbatch cluster/screen_model.sbatch --gres=gpu:h200:8 --cpus-per-task=64 --mem=1T` (smoke: prefix `PAPER_LIMIT=5 PROMPTS="p1"`) | 8 | `EXTRA_VLLM_ARGS="--model-impl transformers --trust-remote-code"` if `vllm.sif` (vLLM 0.31.0) lacks the `deepseek_v41` arch tag (`DeepseekV41ForCausalLM`, transformers 5.6.0), else rebuild the sif; `MAX_MODEL_LEN=131072` (default — repo's `max_position_embeddings` is 1,048,576 (1M)); `MAX_NUM_SEQS=64` (default) | Reasoning model — thinking ON by default (numeric effort 1–100, default budget 75) when `REASONING_EFFORT` is omitted (card-verified 2026-12-14); smoke run measures `reasoning_tokens` | none (MIT) | Pending — 6th model (Decision 19); smoke-before-full: p1 AND a p5 parse check (`docs/failure_findings.md`); max_tokens watch: the study uses `MAX_TOKENS=4096` with thinking budget 75 — smoke must watch for `finish_reason=length` (truncations retryable); raise `MAX_TOKENS` for this model only if truncation is frequent; vendor recommends temperature=1.0/top_p=1.0 — study keeps temperature=0 (locked protocol, Decision 19) |

**Locked shared settings (all 6 LLMs):** `temperature=0`, `run=1`, `max_tokens=4096`,
concurrency 64 (HPC), the client's **auto** `response_format` mapping (`p1`/`p2`/`p4` →
`json_object`, `p3`/`p5` → none), 300 s per-call timeout, 3 retries per paper, and
per-paper checkpointing into the shared `screening.db` (resume semantics below).

**DeepSeek-V4.1-Flash serving notes.** Serve the official native checkpoint — no
separate quantization step: the weights are native mixed precision (dense
weights FP8 / F8_E4M3, 204B params; MoE experts stored FP4, 557B params,
[32,32] block scales, `scale_fmt ue8m0`; BF16/F32 remainder), and the actual
download is ~511 GB (475 GiB) — 763B (763,205,315,794) is the parameter count,
not the artifact size. It fits 8× H200-141G (1.128 TB) on Kuat2 with ~650 GiB
headroom for KV cache + activations; 8× A100-80G (640 GiB) stays rejected —
besides the footprint, Ampere (A100) has no fast FP8/FP4 kernels, so Hopper
H200 is the serving target. The repo ships `chat_template.jinja` (plus an
embedded jinja template in `tokenizer_config.json`) which vLLM picks up
automatically; the card's "This release does not include a Jinja-format chat
template" refers to the `encoding/` self-contained Python reference
implementation only, not the repo file. The template implements thinking mode
with a numeric reasoning effort (1–100): we omit `REASONING_EFFORT`, so it
defaults to thinking ON with budget 75 (card-verified 2026-12-14). The job
always passes `--language-model-only`, so the repo's vision tower is not
loaded — serving is **text-only** (multimodal off), which is what screening
needs. With 1 KV head (GQA) plus sliding-window/compressed sparse attention the
KV cache per token is small — headroom is dominated by the 511 GB weights.
vLLM fallback order: (1) default flags; (2) if `vllm.sif` (vLLM 0.31.0) lacks
the `deepseek_v41` arch tag (`DeepseekV41ForCausalLM`, transformers 5.6.0),
submit with `EXTRA_VLLM_ARGS="--model-impl transformers
--trust-remote-code"` (vLLM's official Transformers modeling backend); (3) if
that is insufficient, rebuild the sif. Context: the repo's
`max_position_embeddings` is 1,048,576 (1M); the job's `MAX_MODEL_LEN=131072`
default cap is fine for screening. max_tokens watch: the vendor recommends
`max_tokens≥256K`; the study uses `MAX_TOKENS=4096` with thinking budget 75 —
the smoke run must watch for `finish_reason=length` (truncated responses are
retryable per paper); if truncation is frequent, raise `MAX_TOKENS` for this
model only. Smoke before full: `PAPER_LIMIT=5 PROMPTS="p1"` first, then a p5
check (`PAPER_LIMIT=5 PROMPTS="p5"`) — p3/p5 are unconstrained-CoT and the
measured parse-risk class (nemotron, `docs/failure_findings.md`). Temperature
deviation: the vendor recommends `temperature=1.0` / `top_p=1.0` /
`max_tokens≥256K`; the study keeps `temperature=0` per the locked protocol
(documented in Decision 19).

**Llama 4 Scout serving notes.** Serve the official native BF16 checkpoint —
`meta-llama/Llama-4-Scout-17B-16E-Instruct` — not a community variant: the model
card's quantization section says "The Llama 4 Scout model is released as BF16
weights" (official FP8 weights exist only for Maverick; the `-FP8` Scout repo on
HF is a community variant and is NOT what we serve). The ~217 GB (≈202 GiB)
weight footprint does not fit 2× A100-80G (160 GiB), so 4× A100-80G (320 GiB)
at `TP=4` is the minimum, leaving ~110 GiB for KV cache + activations — submit
with `MODEL_ID=llama-4-scout HF_REPO=meta-llama/Llama-4-Scout-17B-16E-Instruct TP_SIZE=4 sbatch --gres=gpu:a100-sxm:4 --cpus-per-task=32 --mem=256G cluster/screen_model.sbatch`.
The first run downloads the full ~217 GB into the HF cache
(`/local/$USER/cache/huggingface`). Native context is 10M tokens (Scout is the
long-context model of the family); the job's `MAX_MODEL_LEN=131072` default cap
is fine for screening. The repo is early-fusion multimodal
(`Image-Text-to-Text`), so the job's `--language-model-only` flag serves
**text-only** (vision tower not loaded) — which is what screening needs.
Non-reasoning: the repo's `chat_template.jinja` has no thinking mode (unlike
DeepSeek's) — confirmed by the model card (2026-12-14) — so `REASONING_EFFORT`
is omitted. The repo is gated (manual acceptance of the Llama 4 Community
License) → `hf_token.txt` is required; the job logs `hf_token=present` /
`hf_token=absent` on its `Starting vLLM:` line — check it when the gated
download fails. We deliberately do NOT use the community `-FP8` repo: the
official native release keeps the run comparable with the other models' native
checkpoints, and the on-the-fly int4 path is not used.

## Running other models

The job is model-agnostic: every model-specific choice is made at `sbatch` time via
environment variables — no code change, no image rebuild. For each model, run the
smoke test (Step C, `PAPER_LIMIT=5 PROMPTS="p1"`) first, then the full run
(Step D): all 5 prompts, the full 4992-paper corpus, a few hours per model.

The per-model serving choices — submit line, TP, serving flags, reasoning
behavior, and HF token — are in the **Per-model configuration matrix** above.

**`REASONING_EFFORT` and non-reasoning models — code/doc note.** The job sends `--reasoning-effort` only when `REASONING_EFFORT` is non-empty: `cluster/screen_model.sbatch` sets `REASONING_EFFORT="${REASONING_EFFORT:-}"` (empty default) and builds the flag into the client command only when `REASONING_EFFORT`/`MAX_TOKENS` are non-empty (conditional `extra_args`). So `REASONING_EFFORT=""` genuinely omits `reasoning_effort` from the request — which is what the non-reasoning models in the matrix above use. No sbatch change needed.

Any other model works with the same env vars:

- `MODEL_ID` — the served model name (`--served-model-name`); it is also the model
  label in the JSONL filenames and in the local `results.db` rows.
- `HF_REPO` — the HuggingFace repo id vLLM loads (default `openai/gpt-oss-120b`).
- `TP_SIZE` — tensor-parallel size (default 2, one per A100).
- `REASONING_EFFORT` — `low`/`medium`/`high`; empty (default for non-reasoning models) omits the flag entirely — vLLM then applies the model's built-in default (gpt-oss-120b: medium; non-reasoning models such as nemotron-3-super / mistral-small-4: N/A).
- `MAX_TOKENS` (default 4096) — a truncated response (`finish_reason=length`) is a
  retryable per-paper error; raise it if you see truncation.
- `PAPER_LIMIT` — screen only the first N papers (smoke test; empty = full corpus).

**2× A100-80 GB budget rule of thumb:** FP8 ≈ 1 byte per parameter, so with TP=2 the
ceiling is a ≈160 B-param FP8 model (both targets above sit under it). Anything
larger needs a different quantization (smaller) or more GPUs / higher `TP_SIZE`.

**vLLM version note (important):** `vllm.sif` must know the model architecture.
`gpt-oss-120b`, Nemotron-3 (`nemotron_h` MoE) and Mistral-3 (`mistral3` MoE) all
need a recent vLLM (≥ 0.11.x for gpt-oss; check
`apptainer exec vllm.sif vllm --version` on the login node). If a model fails to load
with an "unsupported architecture" error, rebuild the image:
`apptainer build /shared/$USER/jobs/vllm.sif docker://vllm/vllm-openai:latest`, then
re-run the job (the `screening.db` checkpoint preserves any progress).

## Gated models (Hugging Face token)

The job reads an optional `${JOBDIR}/hf_token.txt` and, when present, passes it to
vLLM as `HF_TOKEN` — the same hygiene as `api_key.txt` (read at job start, `chmod 600`,
never echoed, never committed). Without it, gated Hugging Face repos (e.g. the Llama 4
family) fail to download. For `llama-4-scout`: accept the Llama 4 license on the model's
Hugging Face page, create a fine-grained (or read) access token, save it to
`/shared/$USER/jobs/hf_token.txt` with `chmod 600 hf_token.txt`, then submit the job as
usual — the token is picked up automatically.

The `Starting vLLM:` log line of the job shows `hf_token=present`/`hf_token=absent` (the token value is never logged) — check it when a gated-repo download fails.

## Step E — collect + ingest locally

Substitute your `MODEL_ID` (the served model name) in the paths below:
```
rsync -avz ${USER}@FAITH_LOGIN:/shared/$USER/jobs/results/${MODEL_ID}/ data/evals/
.venv/bin/python -m cli.eval ingest \
  data/evals/llm_${MODEL_ID}_p1_1.jsonl data/evals/llm_${MODEL_ID}_p2_1.jsonl \
  data/evals/llm_${MODEL_ID}_p3_1.jsonl data/evals/llm_${MODEL_ID}_p4_1.jsonl \
  data/evals/llm_${MODEL_ID}_p5_1.jsonl --db results.db
```
For the concrete gpt-oss-120b example, the verification queries, and why the JSONL
is the transfer vehicle, see **Data transfer: cluster → local results.db** below.

## Data transfer: cluster → local results.db

The transfer happens **after each model's job finishes** (one model at a time):
(1) rsync that model's JSONL dir down, (2) ingest the 5 files into `results.db`,
(3) verify. Exact commands (gpt-oss-120b as the example — substitute the model id):

```
rsync -avz ${USER}@FAITH_LOGIN:/shared/$USER/jobs/results/gpt-oss-120b/ data/evals/
.venv/bin/python -m cli.eval ingest \
  data/evals/llm_gpt-oss-120b_p1_1.jsonl data/evals/llm_gpt-oss-120b_p2_1.jsonl \
  data/evals/llm_gpt-oss-120b_p3_1.jsonl data/evals/llm_gpt-oss-120b_p4_1.jsonl \
  data/evals/llm_gpt-oss-120b_p5_1.jsonl --db results.db
.venv/bin/python -m cli.eval runs --db results.db
.venv/bin/python -c "import sqlite3; c=sqlite3.connect('results.db'); [print(r) for r in c.execute(\"SELECT r.model, r.prompt_id, COUNT(*) FROM evals e JOIN eval_runs r ON e.run_id=r.id WHERE r.model='gpt-oss-120b' GROUP BY r.prompt_id\")]"
```

Expect 5 new runs, 4992 evals each.

**Why JSONL and not the cluster DB:** the slim `screening.db` on `/shared` is a
*checkpoint/working* DB for the job (crash-resume, dedup). The JSONL files are the
complete, auditable, id-ordered artifact — the transfer vehicle. Ingest is
**idempotent** (runs are looked up by `(method, model, prompt_id, temperature, run)`;
eval rows upsert on `(run_id, paper_id)`), so re-running the ingest after a partial
pull is safe. After all 4 HPC models: `results.db` holds 6 models × 5 prompts = 30 LLM
runs (2 FAITH-API + 4 HPC; + nemotron-3-super excluded, Decision 18) + 5 baselines.

## Resume & failure semantics
- Every successful LLM call is checkpointed into `screening.db` (shared FS) **immediately**;
  re-submitting the same job resumes — done papers are skipped, zero re-calls.
- **One job at a time (global lock):** `screen_model.sbatch` takes an exclusive `flock` on `/shared/$USER/jobs/locks/screening.lock` (auto-released when the job exits, even on SIGKILL). Every screening job — any model — checkpoints into the same shared `screening.db`, so a concurrent second job (any `MODEL_ID`) exits 1 in seconds with the holder's job/model info. (Incident 2026-12-12: two concurrent gpt-oss jobs — the second hit `sqlite3.OperationalError: database is locked` in `get_connection`; the checkpoint preserved the survivor's progress. The lock was per-model at first; it went global 2026-12-13 because different-model jobs share the same checkpoint DB.)
- A paper that exhausts its 3 retries is omitted and warned in the log; re-submit to retry just those.
- vLLM startup failures: check the `.err` file + `squeue`; raise `VLLM_ENGINE_READY_TIMEOUT_S`
  (env) if model download is slow (HF cache under `/local/$USER/cache/huggingface`).
- **Fail-fast:** the job exits 1 as soon as a prompt's client fails or writes
  0 records (unless it is a legitimate full-resume no-op) — so a broken run
  cannot silently burn the 22 h time limit. The cause is in the `.out` (ERROR
  lines) and the per-prompt log; re-submit to resume from the checkpoint.

## Troubleshooting
| Symptom | Likely cause / action |
|---|---|
| Health-wait timeout | Model still loading or node issue — check `.err`, resubmit. |
| Client `ConnectionRefused` | vLLM died — check `.err`, resubmit; checkpoint preserves progress. |
| Ceph slowness | DB on `/shared` by design for checkpoint persistence; single writer, per-paper inserts — seconds of overhead is expected. |
| Time limit hit | Split prompts across jobs (Step D). |
| Post-mortem | `sacct -j JOBID --format JOBID,State,ExitCode,Elapsed` |
| Client `srun` retries `Requested nodes are busy` (no per-paper output) | Do NOT `srun` the client in a single-node job — it deadlocks behind the vLLM step. The shipped sbatch already runs the client apptainer directly (no `srun`). If you see this, confirm the client line has no `srun` prefix. |
| Another job holds the model lock (`flock` refusal with holder jobid in the `.out`) | Two screening jobs were submitted — the guard dies the second fast instead of letting it race the shared checkpoint DB (2026-12-12 double-submit incident: concurrent jobs → `database is locked`). Check `squeue --me` / `sacct -j <jobid>`; wait for the holder to finish or `scancel` it if stuck (JSONL + checkpoint survive), then re-submit. |

## Security
- `api_key.txt` is `chmod 600` and is read **only at job start**; no secret is committed.
- The sbatch never runs `set -x` and never echoes the key.
- The key is passed to the client container via `--env LLM_API_KEY` only (never a command-line argument), so it is not visible in `ps`/`/proc/*/cmdline` on shared nodes.
- Job logs under `/shared/$USER/jobs/logs` may contain the endpoint but never the key —
  tighten with `chmod 700 /shared/$USER/jobs/logs` if desired.

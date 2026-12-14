#!/bin/bash
#SBATCH --account=<MY_ACCOUNT>      # set your account: sacctmgr show associations where user=$USER
#SBATCH --partition=gpu
#SBATCH --job-name=puf-screen
#SBATCH --nodes=1
#SBATCH --gres=gpu:a100-sxm:2
#SBATCH --cpus-per-task=16
#SBATCH --mem=128G
#SBATCH --time=0-22:00:00
#SBATCH --output=/shared/%u/jobs/logs/%x_%j.out
#SBATCH --error=/shared/%u/jobs/logs/%x_%j.err
#
# TASK-018 Step 3 — co-located FAITH-HPC screening job (model-agnostic).
# Brings up the user's vLLM image (vllm.sif, 2xA100) on a free local port, then runs
# the screening client (puf.sif, bind-mounted from /shared/$USER/jobs/puf) against
# http://localhost:${VLLM_PORT}/v1 (Apptainer shares the host net ns — no SSH tunnel).
# Screens every prompt in PROMPTS, checkpointing each successful call into the shared
# slim DB (data/corpus/screening.db) for resume; JSONL lands in /shared/$USER/jobs/results/${MODEL_ID}/.
# All job lines are timestamped; each prompt's client stdout/stderr is captured in
# /shared/$USER/jobs/logs/screen_<model>_<prompt>_<run>.log. Fail-fast: the job exits 1
# if a prompt fails or writes 0 records without a full resume — re-submit to resume.
# Global lock: one screening job at a time, ANY model (flock on /shared/$USER/jobs/locks/screening.lock — jobs share the checkpoint DB; a second concurrent job dies fast with the holder's info — 2026-12-12 incident).
# On exit a trap stops vLLM. Set MODEL_ID / HF_REPO / TP_SIZE to serve any model; the
# explicit --base-url means the model need not be in config/eval_models.json. Runbook:
# docs/slurm_client.md. Env vars (override at sbatch time) with defaults:
#   MODEL_ID=gpt-oss-120b HF_REPO=openai/gpt-oss-120b TP_SIZE=2 PROMPTS="p1 p2 p3 p4 p5"
#   CONCURRENCY=64 MAX_TOKENS=4096 REASONING_EFFORT="" (omit; empty default = not sent) TIMEOUT=300 RUN=1 PAPER_LIMIT=""
#   MAX_MODEL_LEN=131072 MAX_NUM_SEQS=64 EXTRA_VLLM_ARGS="" (extra vllm serve flags; set -u safe)
# GPU/RAM/CPUs: #SBATCH directives are parsed before env exists, so resources are set per-model via sbatch command-line overrides (they take precedence over the #SBATCH defaults below, which suit FP8 models up to ~110 GB on 2xA100): e.g. sbatch screen_model.sbatch --gres=gpu:h200:8 --cpus-per-task=64 --mem=1T (FAITH node table: docs/slurm_client.md §Dynamic resource sizing).
# Security: the API key is read at runtime from ${JOBDIR}/api_key.txt (chmod 600) into a
# shell variable; it is NEVER echoed and never appears in this file. No `set -x`; the
# endpoint line prints host:port only.
# Optional Hugging Face token: ${JOBDIR}/hf_token.txt (chmod 600) for gated repos (e.g. Llama 4) is read at job start like api_key.txt and passed to vLLM as HF_TOKEN - never echoed or committed.
set -euo pipefail

MODEL_ID="${MODEL_ID:-gpt-oss-120b}"
HF_REPO="${HF_REPO:-openai/gpt-oss-120b}"
TP_SIZE="${TP_SIZE:-2}"
PROMPTS="${PROMPTS:-p1 p2 p3 p4 p5}"
CONCURRENCY="${CONCURRENCY:-64}"
MAX_TOKENS="${MAX_TOKENS:-4096}"
REASONING_EFFORT="${REASONING_EFFORT:-}"
TIMEOUT="${TIMEOUT:-300}"
RUN="${RUN:-1}"
PAPER_LIMIT="${PAPER_LIMIT:-}"
MAX_MODEL_LEN="${MAX_MODEL_LEN:-131072}"
MAX_NUM_SEQS="${MAX_NUM_SEQS:-64}"
EXTRA_VLLM_ARGS="${EXTRA_VLLM_ARGS:-}"   # extra vllm serve flags, e.g. "--model-impl transformers --trust-remote-code"

JOBDIR="/shared/${USER}/jobs"
PUF_DIR="${JOBDIR}/puf"
VLLM_SIF="${JOBDIR}/vllm.sif"
PUF_SIF="${PUF_DIR}/puf.sif"
API_KEY_FILE="${JOBDIR}/api_key.txt"
OUT_DIR="${JOBDIR}/results/${MODEL_ID}"
LOG_DIR="${JOBDIR}/logs"
CACHE_ROOT="/local/${USER}/cache"
HF_HOME="${CACHE_ROOT}/huggingface/"
VLLM_HOME="${JOBDIR}/vllm_home"
VLLM_ENGINE_READY_TIMEOUT_S="${VLLM_ENGINE_READY_TIMEOUT_S:-3600}"
MAX_WAIT="${MAX_WAIT:-3600}"
JOB_START_EPOCH="$(date +%s)"

# --- logging helpers (timestamped, greppable; land in the job .out/.err) -------
log() {
    echo "[$(date '+%H:%M:%S')] $*"
}
err() {
    echo "[$(date '+%H:%M:%S')] ERROR: $*" >&2
}
die() {
    err "$*"
    exit 1
}

mkdir -p "${OUT_DIR}" "${LOG_DIR}"
log "JOB START model=${MODEL_ID} repo=${HF_REPO} TP=${TP_SIZE} prompts='${PROMPTS}' concurrency=${CONCURRENCY} max_tokens=${MAX_TOKENS:-none} reasoning_effort=${REASONING_EFFORT:-none} timeout=${TIMEOUT}s run=${RUN} limit=${PAPER_LIMIT:-full} out=${OUT_DIR} logs=${LOG_DIR}"

for required in "${PUF_SIF}" "${VLLM_SIF}" "${API_KEY_FILE}" "${PUF_DIR}/data/corpus/screening.db" "${PUF_DIR}/cli/eval.py"; do
    if [ ! -f "${required}" ]; then
        die "required file not found: ${required} (prepare it first — see docs/slurm_client.md)"
    fi
done

LOCK_DIR="${JOBDIR}/locks"; mkdir -p "${LOCK_DIR}"
# Global (all-model) lock: every screening job checkpoints into the same shared
# DB (${PUF_DIR}/data/corpus/screening.db), so jobs must never run concurrently —
# even different models (2026-12-12: two concurrent gpt-oss jobs ->
# sqlite3.OperationalError: database is locked).
LOCK_FILE="${LOCK_DIR}/screening.lock"; LOCK_INFO="${LOCK_FILE}.info"
if command -v flock >/dev/null 2>&1; then
    exec 9>>"${LOCK_FILE}"
    if flock -n 9; then
        printf 'job=%s host=%s started=%s model=%s\n' "${SLURM_JOBID:-local}" "$(hostname)" "$(date -Is)" "${MODEL_ID}" > "${LOCK_INFO}"
        log "Lock acquired: ${LOCK_FILE} (holder: job=${SLURM_JOBID:-local} host=$(hostname) model=${MODEL_ID})"
    else
        cat "${LOCK_INFO}" 2>/dev/null || true
        die "another screening job holds the global lock (see ${LOCK_INFO}) — all screening jobs share one checkpoint DB and must run one at a time (any model): check squeue/sacct, wait for the holder to finish, or scancel it if it is stuck (its JSONL + DB checkpoint survive; re-submit to resume)"
    fi
else
    log "flock not found — global lock DISABLED for this job; do not run two screening jobs concurrently (2026-12-12 incident: concurrent jobs corrupted the shared checkpoint DB via 'database is locked')"
fi

find_free_port() {
    python3 - <<'PY'
import socket
s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
s.bind(("", 0))
print(s.getsockname()[1])
s.close()
PY
}

VLLM_PID="" ENDPOINT_FILE=""
cleanup() {
    rc=$?
    if [ -n "${VLLM_PID}" ]; then
        kill -TERM "${VLLM_PID}" 2>/dev/null || true
        for _ in 1 2 3 4 5 6 7 8 9 10; do
            kill -0 "${VLLM_PID}" 2>/dev/null || break
            sleep 1
        done
        kill -KILL "${VLLM_PID}" 2>/dev/null || true
        wait "${VLLM_PID}" 2>/dev/null || true
    fi
    rm -f "${ENDPOINT_FILE}" 2>/dev/null || true
    # Always-visible end state: how the job stopped and where to inspect.
    log "JOB END (exit ${rc}) — 0: all prompts finished; 1: fail-fast (see ERROR lines above); 143: cancelled/timeout. JSONL checkpoints under ${OUT_DIR} survive; re-submit to resume."
    return 0
}
trap cleanup EXIT
trap 'exit 143' TERM INT
# --- start vLLM --------------------------------------------------------------
VLLM_API_KEY="$(cat "${API_KEY_FILE}")"
HF_TOKEN="" ; if [ -f "${JOBDIR}/hf_token.txt" ]; then HF_TOKEN="$(cat "${JOBDIR}/hf_token.txt")"; fi
HF_TOKEN_ARGS=()
HF_TOKEN_STATE="absent"
if [ -n "${HF_TOKEN}" ]; then
    HF_TOKEN_ARGS+=(--env HF_TOKEN="${HF_TOKEN}")
    HF_TOKEN_STATE="present"
fi
VLLM_PORT="$(find_free_port)"
mkdir -p "${VLLM_HOME}" "${HF_HOME}"
read -r -a EXTRA_VLLM_ARG_ARRAY <<< "${EXTRA_VLLM_ARGS}"
log "Starting vLLM: sif=${VLLM_SIF} repo=${HF_REPO} port=${VLLM_PORT} TP=${TP_SIZE} max_model_len=${MAX_MODEL_LEN} max_num_seqs=${MAX_NUM_SEQS} extra='${EXTRA_VLLM_ARGS:-none}' engine-ready-timeout=${VLLM_ENGINE_READY_TIMEOUT_S}s hf_token=${HF_TOKEN_STATE} (vLLM stderr goes to the job .err file)"

srun apptainer exec --nv --home "${VLLM_HOME}" \
    --env HF_HOME="${HF_HOME}" --env VLLM_ENGINE_READY_TIMEOUT_S="${VLLM_ENGINE_READY_TIMEOUT_S}" \
    --bind "${CACHE_ROOT}" --env VLLM_API_KEY="${VLLM_API_KEY}" \
    ${HF_TOKEN_ARGS[@]+"${HF_TOKEN_ARGS[@]}"} \
    --cwd /vllm-workspace "${VLLM_SIF}" \
    vllm serve "${HF_REPO}" --host 0.0.0.0 --port "${VLLM_PORT}" \
    --served-model-name "${MODEL_ID}" --tensor-parallel-size "${TP_SIZE}" \
    ${EXTRA_VLLM_ARG_ARRAY[@]+"${EXTRA_VLLM_ARG_ARRAY[@]}"} \
    --language-model-only --max-model-len "${MAX_MODEL_LEN}" --max-num-seqs "${MAX_NUM_SEQS}" &
VLLM_PID=$!

# --- wait for vLLM to become healthy -----------------------------------------
ENDPOINT_FILE="${LOG_DIR}/vllm_endpoint_${VLLM_PORT}.txt"
VLLM_ERR_FILE="${LOG_DIR}/${SLURM_JOB_NAME:-puf-screen}_${SLURM_JOBID:-?}.err"
health_url="http://localhost:${VLLM_PORT}/health"
log "Waiting for vLLM health at ${health_url} (up to ${MAX_WAIT}s)..."
waited=0
while [ "${waited}" -lt "${MAX_WAIT}" ]; do
    if curl -sf "${health_url}" >/dev/null 2>&1; then
        log "vLLM health OK after ${waited}s"
        break
    fi
    if ! kill -0 "${VLLM_PID}" 2>/dev/null; then
        err "vLLM process ${VLLM_PID} died during startup — last 40 lines of ${VLLM_ERR_FILE}:"
        tail -n 40 "${VLLM_ERR_FILE}" >&2 2>/dev/null || true
        exit 1
    fi
    sleep 10
    waited=$((waited + 10))
done
if [ "${waited}" -ge "${MAX_WAIT}" ]; then
    err "vLLM did not become healthy within ${MAX_WAIT}s — last 40 lines of ${VLLM_ERR_FILE}:"
    tail -n 40 "${VLLM_ERR_FILE}" >&2 2>/dev/null || true
    exit 1
fi
echo "http://localhost:${VLLM_PORT}/v1" > "${ENDPOINT_FILE}"
log "vLLM READY at http://localhost:${VLLM_PORT}/v1  model=${MODEL_ID} prompts=${PROMPTS} reasoning_effort=${REASONING_EFFORT:-none} max_tokens=${MAX_TOKENS:-none} limit=${PAPER_LIMIT:-full}"
# --- screening client loop ---------------------------------------------------
extra_args=()
if [ -n "${REASONING_EFFORT}" ]; then
    extra_args+=(--reasoning-effort "${REASONING_EFFORT}")
fi
if [ -n "${MAX_TOKENS}" ]; then
    extra_args+=(--max-tokens "${MAX_TOKENS}")
fi
for prompt_id in ${PROMPTS}; do
    out_file="/output/llm_${MODEL_ID}_${prompt_id}_${RUN}.jsonl"
    prompt_log="${LOG_DIR}/screen_${MODEL_ID}_${prompt_id}_${RUN}.log"
    log "=== Screening ${MODEL_ID} / ${prompt_id} -> ${out_file} (client log: ${prompt_log}) ==="
    # No `srun` here on purpose: a second Slurm step in this single-node batch job
    # deadlocks on "Requested nodes are busy" (the vLLM step holds the allocation).
    # The client needs no GPU, so run apptainer directly as a child of the batch step.
    set +e
    apptainer exec --no-home --cwd /workspace \
        --bind "${PUF_DIR}:/workspace" --bind "${OUT_DIR}:/output" \
        --env LLM_API_KEY="${VLLM_API_KEY}" --env PYTHONUNBUFFERED=1 "${PUF_SIF}" \
        python -m cli.eval screen \
        --model "${MODEL_ID}" --base-url "http://localhost:${VLLM_PORT}/v1" \
        --prompt-id "${prompt_id}" --out "${out_file}" \
        --db /workspace/data/corpus/screening.db --concurrency "${CONCURRENCY}" \
        ${extra_args[@]+"${extra_args[@]}"} \
        --timeout "${TIMEOUT}" --run "${RUN}" ${PAPER_LIMIT:+--limit "${PAPER_LIMIT}"} \
        2>&1 | tee "${prompt_log}"
    client_rc=${PIPESTATUS[0]}
    set -e
    client_done=$(wc -l < "${OUT_DIR}/llm_${MODEL_ID}_${prompt_id}_${RUN}.jsonl" 2>/dev/null) || client_done=0
    if [ "${client_rc}" -ne 0 ]; then
        err "prompt ${prompt_id} FAILED: client exit ${client_rc} — see ${prompt_log}. Stopping the job (vLLM is torn down); fix and re-submit — the checkpoint resumes from where it left off."
        exit 1
    fi
    if [ "${client_done}" -eq 0 ] && ! grep -q "nothing to screen" "${prompt_log}"; then
        err "prompt ${prompt_id} wrote 0 records and is not a full resume — see ${prompt_log}. Stopping the job to avoid a wasted multi-hour run; re-submit after fixing (checkpoint preserves progress)."
        exit 1
    fi
    log "--- prompt ${prompt_id} done: ${client_done} records -> ${OUT_DIR}/llm_${MODEL_ID}_${prompt_id}_${RUN}.jsonl ---"
done

# --- final summary -----------------------------------------------------------
log "=== Final summary: ${MODEL_ID} (job runtime: $(( ($(date +%s) - JOB_START_EPOCH) / 60 )) min) ==="
for f in ${OUT_DIR}/llm_${MODEL_ID}_*.jsonl; do
    if [ -e "${f}" ]; then
        printf "%10s  %s\n" "$(wc -l < "${f}")" "${f}"
    fi
done
log "SCREENING DONE model=${MODEL_ID} prompts=${PROMPTS} — JSONL under ${OUT_DIR}; ingest locally per docs/slurm_client.md (Step E)."

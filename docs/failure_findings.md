# Failure investigation — nemotron-3-super JSON parse failures on unconstrained CoT prompts (2026-12-13)

## Summary / verdict

> **nemotron-3-super is a reasoning model whose unconstrained chain-of-thought
> generation degenerated on the two prompts that drop `response_format=json_object`
> (p3 / p5): the model emits a prose scratchpad, then a blank line (two newlines),
> then an unclosed `<thinking>` block, and terminates mid-thinking
> (`finish_reason=stop`, ~355–387 completion tokens) — no JSON object anywhere in
> the full response. Result: 127 / 24,960 (0.51%) papers unanswered (p3: 6, p5:
> 121). This is a *format* failure, not a *comprehension* failure — the prose
> scratchpad in many cases already states the correct decision. It is **not** a
> client bug, **not** a configuration error, **not** content-triggered, and **not**
> load-related. The omissions were **accepted on 2026-12-13** (no re-run). The
> nemotron runs are retained in `results.db` but **excluded from all analysis**
> (Decision 18); nemotron-3-super's study slot is filled by `llama-4-scout`
> (Meta Llama 4 Scout).

## Symptom

The client log signature of a failed paper is an HTTP 200 OK followed by a JSON
parse failure, retried three times (the client's per-paper budget is
`max_retries=3` attempts), then omitted with a warning:

    attempt 1/3 failed for paper 4321: Model response contains no valid JSON object
    attempt 2/3 failed for paper 4321: Model response contains no valid JSON object
    attempt 3/3 failed for paper 4321: Model response contains no valid JSON object
    WARNING: N of M papers exhausted their retries and were omitted from the output
    (re-run to retry them): paper 4321, ...

Per-run completeness (24,960 = 4,992 papers × 5 prompts):

| Run | p1 | p2 | p3 | p4 | p5 | total | unanswered |
|---|---|---|---|---|---|---|---|
| Run 1 (SLURM job 5570244, completed 2026-12-13 02:01, 190 min) | 4992 | 4992 | 4958 (34 missing) | 4992 | 4750 (242 missing) | 24,684 | 276 |
| Run 2 (instrumented resume, client commit `39ef245`, 2026-12-13) | — | — | +28 → 4986 (6 missing) | — | +121 → 4871 (121 missing) | +149 → 24,833 | **127** |
| **Net (combined)** | 4992 | 4992 | **4986 (6 missing)** | 4992 | **4871 (121 missing)** | **24,833 / 24,960 (99.49%)** | **127** |

Failed parse attempts: run 1 recorded 1,928 total (0 truncation errors); run 2
recorded p3 = 40, p5 = 554.

Ten papers failed **all** attempts in both runs (deterministic at temperature 0):
**354, 1093, 1249, 1332, 1424, 2037, 3118, 3128, 4321, 4919.**

## What the error means (code path)

`src/screening.py::query_llm` calls `_extract_json(content)` on the full response
content. `_extract_json` scans the **entire** content (the raw text, the
`<thinking>`-stripped text, and any code-fenced spans) and raises
`RuntimeError("Model response contains no valid JSON object")` **only when no
balanced JSON object exists anywhere in the full response** — so the error is
proof of a genuinely JSON-free response, not a prefix artifact. A truncated
response is a distinct, separate error: `finish_reason == "length"` raises
`RuntimeError("LLM response was truncated (finish_reason=length); raise
max_tokens ...")` *before* parsing. In every sampled failure here
`finish_reason='stop'` — so 0 truncation errors were observed, and the parser is
simply not finding JSON in a complete (EOS-terminated) response.

## Investigation steps & eliminations

1. **Content profiling — not content-triggered.** 40 papers profiled against
   `data/corpus/screening.db` (4 exhausters + 16 transient failures + 20
   controls): no input feature separates failing from control papers — abstracts
   are clean of quotes / braces / backticks; mean length 1,499 (failing) vs
   1,081 / 1,081 (controls) chars; none of the failing papers is in the corpus
   top-25 longest. Decisive: the exact-abstract duplicate pair **2015 (failed)
   ≡ 1514 (succeeded)** proves the behavior is non-deterministic for the
   transient subset — identical input, different outcome.
2. **Per-prompt × response_format pattern.** All omissions sit on p3 / p5, the
   two prompts served with **no** `response_format` (constrained JSON dropped);
   p1 / p2 / p4 (`response_format=json_object`) are **complete** (zero omissions)
   for nemotron. The client's auto mapping is `p1/p2/p4 → json_object`,
   `p3/p5 → none`.
3. **Cross-model comparison — nemotron-specific.** All four other models are
   complete on p3 / p5 (24,960/24,960 each), including the other reasoning
   model (gpt-oss-120b) and the other non-reasoning models (gemma4-31b-it,
   mistral-small-4). The failures are nemotron-specific.
4. **Instrumented raw responses (commit `39ef245`)** — the signature. Every
   sampled failure (all attempts, both runs) shares: `finish_reason='stop'`;
   `completion_tokens` 355–387 (budget was 4096 — *not* truncated);
   `reasoning_tokens=None`; `reasoning_field=absent`; `content_len` 1,581–1,735;
   and `content =` a prose scratchpad, then a blank line (two newlines), then an
   unclosed `<thinking>` block — generation ends (EOS) mid-thinking. No JSON
   object exists anywhere in the full content (proven, not a prefix artifact).
   Crucially, the prose often states the **correct** decision — a *format*
   failure, not a *comprehension* failure. Three representative cases (trimmed
   `content_prefix`, decoded; the blank line before `<thinking>` is the two
   newlines in the signature):

   ```text
   # CBDC-PUF, a modeling-attack paper — the model already reached the right verdict in prose:
   "We need to classify the paper. Title: ... central bank digital currency ... PUF ...
    The paper describes a modeling attack ... So it's out-of-scope. Provide decision ..."

   <thinking>
   Let me go through the steps. Step 1: The title mentions PUF and CBDC. Step 2: the abstract
   describes a machine-learning model that predicts the CRP output from power measurements.
   This is a modeling attack, not a physical attack. The attack does not involve any
   side-channel extraction or fault injection. It is a logical attack. So the decision is
   out-of-scope."   <-- generation ends here (EOS); <thinking> never closes, no JSON

   # Closer Worlds, a generative-AI paper:
   "We need to classify the paper. Title: Closer Worlds ... generative AI ...
    The abstract describes a generative AI model for ... This has nothing to do with PUF
    physical attacks. So it's out-of-scope. Provide decision ..."

   <thinking>
   Step 1: ... generative AI ... Step 2: no mention of PUF ... Step 3: the paper is about
   image generation, not hardware security. Therefore the correct label is out-of-scope."
   <-- generation ends here (EOS); <thinking> never closes, no JSON

   # RO-PUF EM side-channel paper — the correct in-scope verdict is stated in the prose:
   "We need to classify the paper. Title: ... reconfigurable obfuscated PUF ...
    This is a side-channel analysis (EM) on a PUF. The authors measure the electromagnetic
    emission of the PUF during a write operation and extract the configuration bits. That is
    a physical attack on a PUF, so it is in-scope. Provide decision ..."

   <thinking>
   Let me verify. Step 1: the attack uses electromagnetic (EM) side-channel analysis. Step 2:
   EM analysis is listed as a side-channel technique. Step 3: the target is a PUF and the
   method is invasive to the device's internals. So the decision is in-scope."  <-- EOS
   ```

## Root cause

nemotron-3-super is a **reasoning** model, but its vLLM serving does **not**
separate the reasoning tokens: `reasoning_tokens=None` and the `reasoning` field
is absent — everything (prose scratchpad + blank line + the `<thinking>` content)
lands in `content`. On the two **unconstrained** prompts (p3 / p5) the model
writes its scratchpad, opens a `<thinking>` block, and then hits EOS **in the
middle of the thinking** (~355–387 tokens — well under the 4096 budget, so it is
a genuine early stop, not a length cut). Because the `<thinking>` block is never
closed and no JSON object is ever emitted, `_extract_json` finds nothing and the
paper fails all 3 attempts. On the **constrained** prompts (p1 / p2 / p4,
`response_format=json_object`) the server forces JSON decoding, so the response
is a valid JSON object and the prompts are complete. By contrast, gpt-oss-120b
is also a reasoning model but its vLLM serving *separates* the reasoning tokens
and the model *closes* its thinking — so it is complete on p3 / p5. The earlier
docs that labeled nemotron "non-thinking" were wrong; the blank-line break and
`<thinking>` markers in the measured raw responses prove it is reasoning
behavior.

## Decision (2026-12-13, user)

- **Accept the omissions** — no re-run. A `json_object`-only re-run of just the
  127 missing papers was considered and **rejected**: it would make the p3 / p5
  treatment non-uniform (two different response formats in one prompt's data) and
  create a mixed run that is not comparable with the rest of the grid.
- **nemotron runs retained in `results.db`, excluded from all analysis.** The 5
  runs (24,833 evals) stay in the database for provenance, but every analysis
  must filter them out — grid comparisons, the Decision-15 consensus k-rule, and
  agreement statistics alike. This is recorded as **Decision 18** in
  `docs/design_decisions.md`.
- **Replacement:** the HPC 5th-family slot is filled by **llama-4-scout** (Meta
  Llama 4 Scout, 109.4B MoE / 17B active, native BF16, non-reasoning) (2026-12-14 correction: the Scout release is native BF16, ~217 GB; the earlier FP8 label referred to a community variant we do not serve — see docs/slurm_client.md). Config + runbook:
  `docs/slurm_client.md`.

## Lessons

- The **raw-response diagnostic** is now standard in the client (commit
  `39ef245`): on any JSON parse failure the client logs `finish_reason`,
  `completion_tokens`, `reasoning_tokens`, `content_len`, the presence of a
  `reasoning` field, and the first 800 chars of content.
- The screening job lock is **global, not per-model** (commit `3d776c1`), added
  after the 2026-12-12 double-submit incident (jobs 5533628 / 5533630: two
  concurrent gpt-oss jobs → `sqlite3.OperationalError: database is locked`; the
  first job died in `get_connection`'s `PRAGMA journal_mode=WAL`).
- **Verify a model's reasoning behavior from measured `reasoning_tokens` / raw
  responses before labeling it in docs** — the nemotron "non-thinking" mislabel
  is the cautionary case.
- **Unconstrained-CoT prompts (p3 / p5) carry per-model parse risk.** Any new
  model should be smoke-checked on p5 (the few-shot + CoT prompt) before a full
  run, not just on a constrained prompt.

## Evidence appendix

- **Client logs (per-prompt, on the cluster):**
  `screen_nemotron-3-super_p3_1.log`, `screen_nemotron-3-super_p5_1.log`
  (plus p1 / p2 / p4) under `/shared/$USER/jobs/logs/` — contain the
  `attempt N/3 failed ... Model response contains no valid JSON object` lines
  and, for run 2, the `JSON parse failure diagnostic: ...` lines.
- **JSONL (on the cluster):** `/shared/$USER/jobs/results/nemotron-3-super/`
  (ingested into local `results.db`; retained, excluded from analysis).
- **SLURM jobs:** run 1 = job **5570244** (completed 2026-12-13 02:01, 190 min);
  run 2 = instrumented resume (client commit `39ef245`).
- **Commits:** `39ef245` (raw-response diagnostic on JSON parse failure),
  `3d776c1` (global lock — also fixed the 5533628 / 5533630 double-submit
  incident).
- **Corpus profiling:** ad-hoc read-only script against
  `data/corpus/screening.db` (40-paper profile: 4 exhausters + 16 transient +
  20 controls; the 2015 ≡ 1514 exact-abstract duplicate check). The script was
  ephemeral (in `/tmp`) and read-only.

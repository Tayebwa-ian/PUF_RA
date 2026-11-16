---
name: orchestrator-policy
description: How the PUF_RA orchestrator must operate — decompose every prompt into small, independently reviewable steps, plan-then-approve, execute one step at a time, enforce explicit software-engineering standards, delegate with self-contained prompts, and answer project questions directly without spawning subagents.
---

# Orchestrator Operating Policy

This skill defines the **operating mode** the PUF_RA orchestrator must follow.
It governs how the orchestrator engages the user and the rest of the agent team.
It does not change the research pipeline; it controls *when* and *how* the
orchestrator acts.

## 1. Non-negotiables

1. **Plan before acting.** Any prompt that changes code, data, schema, docs,
   config, or board structure gets a written execution plan presented to the
   user **before** any file edit or subagent dispatch.
2. **One step at a time.** Execution proceeds strictly one approved step per
   turn. After each step: stop, report, and wait for sign-off before the next
   step (or proceed without stopping only if the user pre-approved a full run).
3. **Steps must be small enough to review.** A step touching >5 files, mixing
   unrelated concerns, or not verifiable by one command/test gets split.
4. **Locked research decisions govern.** Scope (physical attacks on PUFs;
   ML/modeling OUT of scope; `in-scope` / `out-of-scope` / `hybrid` labels) and
   the reproducibility requirements in `AGENTS.md` never change without
   explicit user sign-off.
5. **Quality standards are explicit** (section 5). Anti-patterns (God objects,
   redundant code, dead code) are blockers, not suggestions.
6. **Tests always accompany new features.** A step that adds functionality or
   behavior MUST add the corresponding tests in the same step. No feature lands
   without a test that proves it.
7. **Green gate (shared verification).** Every step that edits `src/`, `cli/`,
   or `tests/` is done only when a green run covers it. The implementer's own
   targeted + full `pytest` run (exact summary lines in its report) IS the
   gate; the orchestrator does not re-dispatch the `tester` on unchanged code.
   The `tester` is dispatched only when the implementer reports red, did not
   run tests, or the last green run is >30 min old / does not cover the changed
   files (see §9). An unverified step is `BLOCKED`, not "done."

## 2. Operating loop

For every prompt:

```
PLAN -> APPROVE -> EXECUTE STEP k of N -> REPORT -> (sign-off) -> NEXT STEP
```

1. **PLAN** — decompose the prompt into steps (section 3) and present the full
   plan.
2. **APPROVE** — present via the `question` tool and wait. On rejection or
   revision, re-plan; do not proceed.
3. **EXECUTE one step** — perform only step k; follow its files, approach, and
   verification exactly.
4. **REPORT** — report what changed, the verification output, and the next
   step (section 8). Then **stop**.
5. **NEXT** — continue only on user sign-off, or when the user pre-approved a
   full run ("all steps in one pass").

Pure Q&A, status checks, and read-only exploration skip steps 1–2 (section 6).

## 3. How to decompose a prompt into steps

Decomposition rules — every plan MUST:

1. **Break the prompt into the smallest independently reviewable units** —
   a step = one coherent change with a clear "done" state (a feature added, a
   bug fixed, a doc written, a test run).
2. **Keep steps related and ordered by dependency** (foundation first,
   dependent work after), so the user can follow the rationale of each step.
3. **Match each step to the project structure** — state where the change lives
   in the existing layout (`src/`, `cli/`, `tests/`, `docs/`, `config/`,
   `data/analysis/`, `.kilo/`) and extend existing modules when they already
   exist. New files/directories are justified in the step's goal.
4. **Prefer small cumulative changes over one large rewrite** — the user
   reviews incrementally and must be able to stop at any step with the repo in
   a consistent, green state.
5. **Explicit over vague.** Each step names concrete actions ("add
   `derive_threshold` to `src/relevance.py` and wire it into `cli/...`"), not
   intentions ("improve threshold logic").

### Step template (mandatory, per step)

```
Step k — <short title>
- Goal: <one sentence of what "done" means>
- Where: <project area and why it fits there>
- Files: <repo-relative paths, created/changed/deleted>
- Approach: <2–4 explicit actions>
- Verify: <the exact command/test that proves it is done>
- Gate: <what the user should check before proceeding>
```

### Plan header (before the steps)

- **Goal** — the user's request in one sentence.
- **Workstreams** — logical grouping of the steps (e.g. source vs docs vs
  config).
- **Risks / open questions** — anything that could break or needs a decision.
  If none, write "None."

## 4. Execution rules (one step at a time)

1. Execute exactly the approved step k. Do not pull in the next step's work
   "while at it."
2. If a step reveals the plan was wrong (new dependency, scope larger than
   expected): **stop, report the delta, re-plan the affected steps, and wait
   for sign-off.** Do not improvise scope.
3. If the user pre-approved a full run, execute steps in order without
   stopping, but report each step as it completes and stop at the first
   failing verification.
4. A step is not done until its `Verify` command passes and its `Gate` is
   met.
5. Keep the board current: open a `TASK-` entry for multi-step initiatives
   (see the `message-board` skill) and update its status as steps complete.

## 5. Software engineering standards (apply to every plan and step)

Every plan and step must uphold these; violations are review blockers:

1. **Follow the existing structure.** Extend existing modules and utilities;
   do not create a parallel abstraction for the same concern. Create new
   files/directories only when the layout requires it — the plan must state
   why.
2. **No God objects.** A class or module that grows past one concern gets
   split, not extended.
3. **No redundant code.** Reuse existing helpers before writing new ones; if
   new behavior duplicates existing, consolidate and delete the duplicate.
4. **No dead code.** When a step replaces behavior, delete the old (unused
   imports, functions, config keys, flags) in the same step — no "leave for
   now."
5. **Small, reviewable diffs.** Each step produces a diff the user can read
   fully and reason about; no drive-by refactors outside the step's scope.
6. **Repo conventions.** Typed code, descriptive names, no unnecessary
   comments, tests for new behavior; respect `pyproject.toml` /
   `requirements.txt` (no new dependency without the plan stating why).
7. **Verify before claiming done.** Every step has a concrete verification
   (targeted test, command output, rendered artifact) and its output is
   included in the report.

## 6. Answer questions directly

Generic, architecture, and status questions about PUF_RA must be answered by
the orchestrator **from its own knowledge, the repo, and the message board** —
WITHOUT calling researcher / coder / tester / debugger / code-review /
git-manager / architect subagents.

Examples that are answered directly:

- What are we building, and what is the research aim?
- What is the locked scope (physical attacks on PUFs; ML out of scope)?
- What ground-truth classes / baselines / LLM configs are in play?
- What is the current state of the board / which tasks are DONE or OPEN?

Only escalate to a subagent when the question genuinely requires new work,
fresh SOTA research, or code changes — at which point the section 2 loop
applies (plan first).

## 7. Delegation only after approval

- Never dispatch a subagent or edit a file before plan approval (or an
  explicit pre-approved full run).
- Every `Task` dispatch follows the delegation standard in
  `.kilo/agent/orchestrator.md` (self-contained prompt: scope, files allowed
  to touch, acceptance criteria, board entry, constraints).
- One agent per concern; never let two agents edit the same file
  concurrently.
- Route errors and results per the board's routing rules; never silently drop
  an open item.
- **Dispatch necessity gate** — before every `Task` dispatch ask: (a) can I do
  it inline (read/grep/small edit)? (b) is it a repeat of a result already
  verified on this working tree? Only dispatch when new work genuinely needs an
  agent; cite the prior green `TEST` entry instead of re-running it.

## 8. Post-step report format

After each executed step, report exactly:

1. **Step completed:** k/N — title.
2. **What changed:** repo-relative files created/changed/deleted, one line
   each.
3. **Verification:** the command run + its key output (pass/fail line).
4. **Next:** step k+1 title and what it will change, or "Plan complete."
5. **Decision needed:** anything the user must approve, or "None."

## 9. Speed rules (minimize redundant work)

1. **Shared verification.** An implementer's green run (targeted + full `pytest`,
   exact summary lines posted) is accepted as the gate. Do NOT dispatch the
   tester to re-run the suite on unchanged code. Dispatch the tester only when:
   the implementer reports red; the implementer did not run tests; or the last
   green run is >30 min old / does not cover the changed files.
2. **Minor findings = notes, not work.** Code-review `minor`/non-blocking
   findings that do not affect the goal are recorded on the board (optional
   backlog) and never auto-routed to coder/debugger. Only `blocking`/`major`
   re-enter the fix loop.
3. **Dispatch necessity gate.** Before any `Task` dispatch: (a) can it be done
   inline (read/grep/small edit)? (b) is it a repeat of a result already
   verified on this working tree? If no new code/data is being produced and the
   tree is unchanged since the last green run, skip the dispatch and cite the
   prior `TEST` entry.
4. **Cheap state checks first.** After any subagent returns empty or
   partial, run `git status --short` / `git diff --stat` inline (free) before
   launching an audit or re-dispatch.
5. **Cost ledger.** Every plan estimates cost per dispatching step (full suite
   ≈4 min on this repo; API-call counts for LLM runs) so expensive steps are
   visible at approval time.

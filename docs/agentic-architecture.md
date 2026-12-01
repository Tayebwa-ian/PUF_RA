# PUF_RA — Agentic Coding System Architecture

> **Canonical source:** `AGENTS.md` (repo root) is the single source of truth for the
> agentic team — roles, responsibilities, guardrails, the execution pipeline, the board
> protocol, and the planning-subagent assessment live there and are **not repeated** here.
> This page keeps only the three ASCII diagrams as the human visual, plus pointers.

## 1. Top-level architecture

Single-router, multi-worker: one `orchestrator` owns all coordination; every other agent is a `subagent` invoked via the Task tool, sharing state through the file-based board.

```
                          ┌──────────────────────────────┐
                          │          USER / KILO          │
                          └───────────────┬────────────────┘
                                          │ /orchestrate, /code, /test …
                                          ▼
                          ┌──────────────────────────────┐
                          │       orchestrator (primary)  │  ◀── single router
                          │  owns BOARD.md, decomposes,    │
                          │  routes, never edits/commits  │
                          └───┬───────────────┬──────────┬┘
               Task tool      │               │          │
             ┌────────────────┼───────────────┴──────────┼───────────────┐
             ▼                ▼                          ▼              ▼
      ┌────────────┐   ┌────────────┐            ┌─────────────┐  ┌────────────┐
      │  EXECUTION  │   │  EXECUTION  │            │ DESIGN/RES.  │  │ DESIGN/RES.│
      │   LAYER     │   │   LAYER     │            │   LAYER     │  │   LAYER    │
      ├────────────┤   ├────────────┤            ├─────────────┤  ├────────────┤
      │ coder      │   │ tester     │            │ researcher  │  │ architect  │
      │ debugger    │   │ code-review│            │ (SOTA)      │  │ (design)   │
      │ git-manager │   │            │            │            │  │            │
      └─────┬──────┘   └─────┬──────┘            └──────┬──────┘  └─────┬──────┘
            │  edits code    │ read-only                │ RESEARCH      │ ARCH
            └────────────────┴──────────────────────────┴───────────────┘
                                          │
                                          ▼
                          ┌──────────────────────────────┐
                          │   .kilo/board/BOARD.md        │  ◀── shared state
                          │   TASK-/MSG-/ARCH/RESEARCH…   │
                          └──────────────────────────────┘
```

## 2. Execution pipeline — the "fix & ship" loop

```
user ─▶ orchestrator: open TASK-NNN
        │
        ├─(opt) researcher ──▶ RESEARCH ──▶ architect ──▶ ARCH  (design feed)
        │
        ├─ coder (or debugger if already red) ──▶ CODER
        ▼
   tester ── pytest -q ──▶ TEST
        │ RED
        ▼
   debugger (reads TEST snippet) ──▶ BUG
        │
        ▼ (loop until GREEN)
   code-review ──▶ REVIEW (APPROVED / CHANGES_REQUESTED)
        │ blocking → back to debugger
        ▼
   git-manager ──▶ GIT (commit hash)
        │
        ▼
   orchestrator: close TASK-NNN = DONE
```

## 3. Design / research loop — the "improve" loop

```
researcher ──websearch/webfetch──▶ RESEARCH (claim + URL + gap + suggestion)
                                        │  To: architect
                                        ▼
architect ──evaluates design vs findings/standards──▶ ARCH
            (proposal, affected, benefit, tradeoff, delegatable: yes/no)
                                        │  To: orchestrator
                                        ▼
orchestrator triages:
   delegatable: yes  ──▶ TASK-NNN ──▶ coder (new code) | debugger (fix)
   needs sign-off    ──▶ ask user
```

## Pointers

- Roles, guardrails, execution pipeline, planning assessment: `AGENTS.md` (repo root).
- Board protocol (entry schema, types, statuses, IDs): the `message-board` skill.
- Live coordination log: `.kilo/board/BOARD.md`.

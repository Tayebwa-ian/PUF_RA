# Prompt Design — Rationale & Best Practices

The five screening prompts (Python string constants `P1`–`P5` in
`config/prompts.py`) were designed from current prompt-engineering best
practices. This note records *why* each choice was made so the study is
defensible to an IEEE reviewer.

## Principles applied (source: llmbestpractices.com, Anthropic/Claude & OpenAI
guidance, prompt-eval literature)

1. **System/user split.** Durable rules (role, label definitions, output schema,
   non-goals) live in the *system* prompt; the variable paper content is the
   *user* message. This avoids instruction drift across repeated calls.
2. **Explicit role framing.** Each prompt opens with a domain-expert role ("meticulous
   annotation assistant …"; P5 uses "senior security reviewer …") — vague roles
   produce vague output.
3. **Structured JSON output + schema.** The model returns a fixed schema
   (`decision`, `relevance_score`, `confidence`, `techniques`, `rationale`). We use
   the provider's JSON mode and validate the result (invalid `decision` → retry).
4. **State non-goals explicitly.** "ML/modeling attacks are OUT OF SCOPE" is
   stated as a positive rule, not just a negation.
5. **Recency-bias restatement.** The critical "ML/modeling is out of scope" rule is
   repeated at the *end* of every prompt (all five), because models attend most to
   the last instructions.
6. **Few-shot only where the boundary is subtle.** The in-scope vs hybrid vs
   out-of-scope boundary is genuinely ambiguous, so P4/P5 use 3 diverse worked
   examples (clear in-scope, clear ML-only, borderline hybrid) rather than abstract
   rules alone.
7. **Escape hatch / confidence.** Every prompt returns a `confidence` so weak
   cases are visible rather than forced.
8. **No co-authoring.** Prompts never ask the model to *write* the paper; they
   only classify. This honours the thesis framing.
9. **Factorial prompt design.** The five prompts form a 2×2 factorial of
   prompting style (zero-shot × few-shot) and reasoning style (plain ×
   chain-of-thought); P1 (plain zero-shot) is the lower bound, testing whether
   the task is statable in words alone.
10. **Two CoT styles.** Implicit CoT (P2: the model reasons step by step in its
    head and emits JSON only) stays compatible with the provider's `json_object`
    mode; explicit CoT (P3/P5: the step-by-step reasoning is written in a
    `<thinking>` block before the JSON) requires unconstrained output.
11. **Why both CoT styles.** The grid answers RQ2 — does reasoning help at all,
    and does making the reasoning explicit change accuracy relative to its cost
    (extra tokens, longer wall time, parsing)?

## Per-prompt design

| Prompt | Intended role in the study | Key design choice |
|---|---|---|
| **P1 — zero-shot** | Lower bound; tests whether the task is statable in words alone. | Minimal instructions + JSON schema; no examples. |
| **P2 — zero-shot + implicit CoT** | Tests whether internal step-by-step reasoning helps while keeping JSON-only output. | Numbered reasoning steps worked through in the model's head; JSON-only final output (compatible with `json_object` mode). |
| **P3 — explicit CoT** | Tests whether *visible* step-by-step reasoning changes accuracy vs cost. | `<thinking>` step-by-step block before a single JSON object; no examples. |
| **P4 — few-shot** | Tests whether worked examples help on borderline (hybrid) cases. | 3 worked examples (in-scope / out-of-scope / hybrid) inside `<example>` tags; JSON-only final output. |
| **P5 — few-shot + CoT** | Tests whether examples and visible reasoning together are most effective on borderline cases. | 3 worked examples + `<thinking>` reasoning step before the JSON. |

## LLM-as-judge bias controls

When using an LLM to grade the *quality* of a decision/rationale (optional
`llm_judge` table), the judge must be:
- an **out-of-family** model relative to the evaluated models (avoid self/family
  preference bias),
- run with **candidate order swapped** (position bias),
- given **length-controlled** inputs (verbosity bias),
- **pinned** (model + prompt version logged) so scores are reproducible.

## Iteration discipline

Treat each prompt as production code: keep the eval set (ground truth) fixed,
change one prompt at a time, and compare on κ / F1 / AUC before promoting a new
prompt. Never tune against the gold set; only audit with it.

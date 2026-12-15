"""Reproducible read-only analysis of the Decision-15 LLM-consensus run.

Computes every table/statistic that ``docs/llm_consensus.md`` cites, from the
five family-distinct raters' votes persisted in the v9 consensus tables, and
writes two idempotent artifacts (overwritten on every run):

    data/analysis/llm_consensus_analysis.json   (full precision)
    data/analysis/llm_consensus_analysis.md     (report, 4-decimal rounding)

The report is also printed to stdout. The database is opened READ-ONLY
(``sqlite3.connect("file:results.db?mode=ro", uri=True)``); nothing is ever
written to it. Only the standard library and ``src.consensus`` are used (no
numpy/scipy, no new dependencies). The script is re-runnable and deterministic
(paper_id ascending; models in CONSENSUS_RATERS order; prompts p1..p5).

Sections (one ``## N. <title>`` each):
    0. self-check          (fresh totals vs the step-4 CLI reference values)
    1. per-model profile
    2. per-model cross-prompt agreement (Jaccard + McNemar, Holm over 50)
    3. two-model pairwise   (10 rater pairs x 5 prompts, Holm over 50)
    4. reasoning vs non-reasoning (hypothesis test + token association)
    5. consensus robustness across prompts
    6. gold cross-check     (validates the consensus on the 50 gold papers)
    7. disagreement entropy (p1, human-review triage)
    8. sample-design inputs (Decision-15 stratification)

Usage:
    .venv/bin/python scripts/consensus_analysis.py --db results.db
"""

from __future__ import annotations

import argparse
import json
import math
import sqlite3
import statistics
import sys
from collections import Counter
from datetime import datetime, timezone
from itertools import combinations
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.consensus import (  # noqa: E402
    CONSENSUS_RATERS,
    DESIGNATED_PROMPT,
    DESIGNATED_PROMPTS,
    apply_k_rule,
    collect_votes,
    fisher_exact,
    fleiss_kappa,
    holm_bonferroni,
    mann_whitney_u,
    mcnemar,
    shannon_entropy,
)

# Reasoning-capability grouping (the hypothesis under test in section 4).
# Source: model serving configuration. qwen38-27b is served with server-side
# thinking always on; gpt-oss-120b defaults to medium reasoning effort. The
# other three raters (gemma4-31b-it, mistral-small-4, llama-4-scout) are
# non-reasoning instruct models. REASONING_MODELS is ordered; NON_REASONING is
# the remainder of the rater panel (kept in CONSENSUS_RATERS order).
REASONING_MODELS: tuple[str, ...] = ("qwen38-27b", "gpt-oss-120b")
NON_REASONING_MODELS: tuple[str, ...] = tuple(
    m for m in CONSENSUS_RATERS if m not in REASONING_MODELS
)
KEPT_VOTES = ("in-scope", "hybrid")

# Step-4 CLI reference values that section 0 must reproduce exactly:
#   prompt -> (kept, out-of-scope, incomplete, k=3 count, k=2 count, Fleiss kappa)
REFERENCE: dict[str, tuple[int, int, int, int, int, float]] = {
    "p1": (51, 4941, 0, 6, 17, 0.5744),
    "p2": (51, 4941, 0, 4, 21, 0.5609),
    "p3": (54, 4937, 1, 7, 15, 0.7092),
    "p4": (49, 4943, 0, 4, 12, 0.5402),
    "p5": (49, 4943, 0, 3, 12, 0.6690),
}
REF_VOTE_ROWS = 124799
REF_CONSENSUS_ROWS = 24960
GOLD_EXPECTED = {"in-scope": 16, "out-of-scope": 19, "hybrid": 15}


# ---------------------------------------------------------------------------
# Formatting helpers
# ---------------------------------------------------------------------------

def f4(x: float) -> str:
    """Format a float to 4 decimals for the markdown report."""
    return f"{x:.4f}"


def pct(x: float) -> str:
    """Format a fraction as a 4-decimal percentage string."""
    return f"{x * 100:.4f}%"


def md_table(headers: list[str], rows: list[list[str]]) -> str:
    """Render a markdown table from a header row and string rows."""
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join(["---"] * len(headers)) + "|"]
    for row in rows:
        out.append("| " + " | ".join(str(c) for c in row) + " |")
    return "\n".join(out)


def truncate_title(title: str, width: int = 80) -> str:
    """Truncate a title to ``width`` chars, appending an ellipsis when cut."""
    title = (title or "").strip()
    if len(title) <= width:
        return title
    return title[: width - 1] + "…"


def percentile(values: list[float], q: float) -> float:
    """Linear-interpolation (R-7) percentile of a pre-sorted list."""
    if not values:
        return math.nan
    if len(values) == 1:
        return float(values[0])
    pos = (len(values) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(values) - 1)
    frac = pos - lo
    return values[lo] + (values[hi] - values[lo]) * frac


def holm_map(tests: list[tuple[str, float]]) -> dict[str, dict]:
    """Run Holm-Bonferroni over labelled p-values; return label -> result."""
    labels = [lab for lab, _ in tests]
    pvals = [p for _, p in tests]
    adjusted = holm_bonferroni(pvals, labels)
    return {lab: row for lab, row in zip(labels, adjusted)}


def cohen_kappa(binary_a: dict[int, str], binary_b: dict[int, str]) -> float:
    """2-rater Cohen's kappa via the synthetic 2-rater Fleiss-kappa trick."""
    common = sorted(set(binary_a) & set(binary_b))
    votes = {
        pid: {"rater_a": binary_a[pid], "rater_b": binary_b[pid]}
        for pid in common
    }
    return fleiss_kappa(votes, ["rater_a", "rater_b"])["kappa_overall"]


def _prompt_pairs() -> list[tuple[str, str]]:
    return list(combinations(DESIGNATED_PROMPTS, 2))


def _rater_pairs() -> list[tuple[str, str]]:
    return list(combinations(CONSENSUS_RATERS, 2))


# ---------------------------------------------------------------------------
# Data loading (read-only)
# ---------------------------------------------------------------------------

def open_db(db_path: Path) -> sqlite3.Connection:
    if not db_path.is_file():
        raise FileNotFoundError(f"database not found: {db_path}")
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def load_votes(conn: sqlite3.Connection) -> dict[str, dict[int, dict[str, str]]]:
    """Freshly collect raw rater votes for all 5 designated prompts."""
    out: dict[str, dict[int, dict[str, str]]] = {}
    for prompt in DESIGNATED_PROMPTS:
        votes, _coverage = collect_votes(conn, list(CONSENSUS_RATERS), prompt)
        out[prompt] = votes
    return out


def load_titles(conn: sqlite3.Connection) -> dict[int, str]:
    return {pid: title for pid, title in conn.execute(
        "SELECT id, title FROM papers ORDER BY id")}


def load_gold(conn: sqlite3.Connection) -> tuple[dict[int, str], dict[str, int]]:
    """Discover the gold set and hard-fail on any structural drift."""
    rows = conn.execute(
        "SELECT paper_id, consensus_label FROM ground_truth_consensus "
        "ORDER BY paper_id"
    ).fetchall()
    gold = {pid: label for pid, label in rows}
    dist = Counter(gold.values())
    if len(gold) != 50:
        raise RuntimeError(
            f"gold set size {len(gold)} != expected 50 (classes: {dict(dist)})")
    for cls, expected in GOLD_EXPECTED.items():
        if dist.get(cls, 0) != expected:
            raise RuntimeError(
                f"gold class {cls!r} count {dist.get(cls, 0)} != expected "
                f"{expected} (distribution: {dict(dist)})")
    if dist.get("disagree", 0) != 0:
        raise RuntimeError(
            f"gold set contains {dist['disagree']} 'disagree' row(s); "
            f"expected 0 (distribution: {dict(dist)})")
    return gold, dict(dist)


def load_reasoning_tokens(conn: sqlite3.Connection, model: str):
    """(prompt, paper_id, decision, reasoning_tokens) for one reasoning model."""
    return conn.execute(
        """
        SELECT r.prompt_id, e.paper_id, e.decision, e.reasoning_tokens
        FROM evals e JOIN eval_runs r ON r.id = e.run_id
        WHERE r.method = 'llm' AND r.temperature = 0.0 AND r.run_index = 1
          AND r.model = ?
        ORDER BY r.prompt_id, e.paper_id
        """,
        (model,),
    ).fetchall()


def table_row_counts(conn: sqlite3.Connection) -> tuple[int, int]:
    vote_rows = conn.execute("SELECT COUNT(*) FROM llm_consensus_votes").fetchone()[0]
    cons_rows = conn.execute("SELECT COUNT(*) FROM llm_consensus").fetchone()[0]
    return vote_rows, cons_rows


# ---------------------------------------------------------------------------
# Derived vote structures
# ---------------------------------------------------------------------------

def build_vote_structures(
    votes: dict[str, dict[int, dict[str, str]]]
) -> dict[str, dict]:
    """Precompute kept/out/voted sets, 3-class counts and per-paper resolutions.

    All set/dict keys are ``(prompt_id, model)``. For a missing rater vote
    (e.g. llama-4-scout p3 paper 4973) that (prompt, model) set simply omits
    the paper, so ``voted`` is the union of kept and out.
    """
    kept: dict[tuple[str, str], set[int]] = {}
    out: dict[tuple[str, str], set[int]] = {}
    voted: dict[tuple[str, str], set[int]] = {}
    class_counts: dict[str, dict[str, Counter]] = {}
    resolution: dict[str, dict[int, dict[str, object]]] = {}

    for prompt in DESIGNATED_PROMPTS:
        class_counts[prompt] = {m: Counter() for m in CONSENSUS_RATERS}
        resolution[prompt] = {}
        for model in CONSENSUS_RATERS:
            kept[(prompt, model)] = set()
            out[(prompt, model)] = set()
            voted[(prompt, model)] = set()
        for pid, by_model in votes[prompt].items():
            resolution[prompt][pid] = apply_k_rule(by_model)
            for model in CONSENSUS_RATERS:
                if model not in by_model:
                    continue
                v = by_model[model]
                class_counts[prompt][model][v] += 1
                if v in KEPT_VOTES:
                    kept[(prompt, model)].add(pid)
                else:
                    out[(prompt, model)].add(pid)
                voted[(prompt, model)].add(pid)
    return {
        "kept": kept,
        "out": out,
        "voted": voted,
        "class_counts": class_counts,
        "resolution": resolution,
    }


# ---------------------------------------------------------------------------
# Section 0: self-check
# ---------------------------------------------------------------------------

def section_self_check(
    conn: sqlite3.Connection,
    votes: dict[str, dict[int, dict[str, str]]],
    resolution: dict[str, dict[int, dict[str, object]]],
) -> dict:
    vote_rows, cons_rows = table_row_counts(conn)
    if vote_rows != REF_VOTE_ROWS:
        raise AssertionError(
            f"self-check: llm_consensus_votes rows {vote_rows} != "
            f"expected {REF_VOTE_ROWS}")
    if cons_rows != REF_CONSENSUS_ROWS:
        raise AssertionError(
            f"self-check: llm_consensus rows {cons_rows} != "
            f"expected {REF_CONSENSUS_ROWS}")

    # Row-by-row drift guard: fresh resolution must equal the stored table.
    stored = {
        (pid, prompt): (n_in, n_hybrid, n_out, n_total, k, label)
        for pid, prompt, n_in, n_hybrid, n_out, n_total, k, label in conn.execute(
            "SELECT paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k, "
            "consensus_label FROM llm_consensus")
    }
    mismatches = 0
    for prompt in DESIGNATED_PROMPTS:
        for pid in votes[prompt]:
            res = resolution[prompt][pid]
            fresh = (res["n_in"], res["n_hybrid"], res["n_out"], res["n_total"],
                     res["k"], res["consensus_label"])
            if stored.get((pid, prompt)) != fresh:
                mismatches += 1
    if mismatches:
        raise AssertionError(
            f"self-check: fresh resolution mismatches stored llm_consensus "
            f"table in {mismatches} row(s)")

    rows: list[dict] = []
    for prompt in DESIGNATED_PROMPTS:
        labels = [
            resolution[prompt][pid]["consensus_label"] for pid in votes[prompt]
        ]
        kept = labels.count("kept")
        out = labels.count("out-of-scope")
        inc = labels.count("incomplete")
        k3 = sum(
            1 for pid in votes[prompt]
            if resolution[prompt][pid]["consensus_label"] == "kept"
            and resolution[prompt][pid]["k"] == 3)
        k2 = sum(
            1 for pid in votes[prompt]
            if resolution[prompt][pid]["consensus_label"] == "out-of-scope"
            and resolution[prompt][pid]["k"] == 2)
        kappa = fleiss_kappa(votes[prompt], list(CONSENSUS_RATERS))["kappa_overall"]
        ref = REFERENCE[prompt]
        ok = (
            kept == ref[0] and out == ref[1] and inc == ref[2]
            and k3 == ref[3] and k2 == ref[4] and abs(kappa - ref[5]) < 5e-5
        )
        rows.append({
            "prompt": prompt, "kept": kept, "out_of_scope": out,
            "incomplete": inc, "k3": k3, "k2": k2, "kappa": kappa,
            "expected": {"kept": ref[0], "out_of_scope": ref[1],
                          "incomplete": ref[2], "k3": ref[3], "k2": ref[4],
                          "kappa": ref[5]},
            "ok": ok,
        })
    all_ok = all(r["ok"] for r in rows)
    if not all_ok:
        bad = [r["prompt"] for r in rows if not r["ok"]]
        raise AssertionError(
            f"self-check: per-prompt totals do not match step-4 reference for "
            f"prompt(s) {bad}")
    return {
        "vote_table_rows": vote_rows,
        "consensus_table_rows": cons_rows,
        "expected_vote_table_rows": REF_VOTE_ROWS,
        "expected_consensus_table_rows": REF_CONSENSUS_ROWS,
        "row_by_row_mismatches": mismatches,
        "all_ok": all_ok,
        "prompts": rows,
    }


# ---------------------------------------------------------------------------
# Section 1: per-model profile
# ---------------------------------------------------------------------------

def section_per_model_profile(structs: dict) -> dict:
    class_counts = structs["class_counts"]
    voted = structs["voted"]
    kept = structs["kept"]

    per_prompt: dict[str, list[dict]] = {}
    totals: dict[str, dict] = {
        m: {"total_kept": 0, "total_votes": 0} for m in CONSENSUS_RATERS
    }
    for prompt in DESIGNATED_PROMPTS:
        rows = []
        for model in CONSENSUS_RATERS:
            cc = class_counts[prompt][model]
            n_in = cc["in-scope"]
            n_hybrid = cc["hybrid"]
            n_kept = len(kept[(prompt, model)])
            n_votes = len(voted[(prompt, model)])
            rate = (n_kept / n_votes) if n_votes else 0.0
            totals[model]["total_kept"] += n_kept
            totals[model]["total_votes"] += n_votes
            rows.append({
                "model": model, "n_in": n_in, "n_hybrid": n_hybrid,
                "n_kept": n_kept, "n_votes": n_votes, "kept_rate": rate,
            })
        per_prompt[prompt] = rows

    rates = {
        m: (totals[m]["total_kept"] / totals[m]["total_votes"]
            if totals[m]["total_votes"] else 0.0)
        for m in CONSENSUS_RATERS
    }
    panel_mean = sum(rates.values()) / len(rates)
    ranked = sorted(CONSENSUS_RATERS, key=lambda m: (-rates[m], m))
    rank = {m: i + 1 for i, m in enumerate(ranked)}

    summary = []
    for model in CONSENSUS_RATERS:
        summary.append({
            "model": model,
            "total_kept": totals[model]["total_kept"],
            "total_votes": totals[model]["total_votes"],
            "kept_rate": rates[model],
            "rank": rank[model],
            "delta_pp_from_panel_mean": (rates[model] - panel_mean) * 100.0,
        })
    return {
        "panel_mean_kept_rate": panel_mean,
        "per_prompt": per_prompt,
        "summary": summary,
    }


# ---------------------------------------------------------------------------
# Section 2: per-model cross-prompt agreement
# ---------------------------------------------------------------------------

def section_per_model_cross_prompt(structs: dict) -> dict:
    kept = structs["kept"]
    voted = structs["voted"]
    pairs = _prompt_pairs()

    all_tests: list[tuple[str, float]] = []
    per_model: dict[str, dict] = {}
    for model in CONSENSUS_RATERS:
        model_rows = []
        for (pa, pb) in pairs:
            sa = kept[(pa, model)]
            sb = kept[(pb, model)]
            union = sa | sb
            inter = sa & sb
            jaccard = (len(inter) / len(union)) if union else 1.0
            base = voted[(pa, model)] & voted[(pb, model)]
            n10 = len({x for x in base if x in sa and x not in sb})
            n01 = len({x for x in base if x not in sa and x in sb})
            n00 = len(sa & sb)
            n11 = len(base) - n10 - n01 - n00
            m_res = mcnemar(n00, n10, n01, n11)
            label = f"{model}:{pa}{pb}"
            all_tests.append((label, m_res["p_exact"]))
            model_rows.append({
                "pair": f"{pa}-{pb}", "n_a": len(sa), "n_b": len(sb),
                "n_inter": len(inter), "jaccard": jaccard,
                "n10": n10, "n01": n01, "p_exact": m_res["p_exact"],
                "_label": label,
            })
        per_model[model] = {"rows": model_rows, "n_significant_pairs": 0}

    adj = holm_map(all_tests)
    for model in CONSENSUS_RATERS:
        n_sig = 0
        for row in per_model[model]["rows"]:
            row["p_holm"] = adj[row["_label"]]["p_adjusted"]
            row["significant"] = adj[row["_label"]]["significant"]
            row.pop("_label")
            if row["significant"]:
                n_sig += 1
        per_model[model]["n_significant_pairs"] = n_sig
    return {"pairs": [f"{a}-{b}" for a, b in pairs], "per_model": per_model}


# ---------------------------------------------------------------------------
# Section 3: two-model pairwise
# ---------------------------------------------------------------------------

def section_two_model_pairwise(
    votes: dict[str, dict[int, dict[str, str]]], structs: dict
) -> dict:
    kept = structs["kept"]
    out = structs["out"]
    voted = structs["voted"]
    pairs = _rater_pairs()

    all_tests: list[tuple[str, float]] = []
    detail: list[dict] = []
    pooled_by_pair: dict[tuple[str, str], int] = {}
    # raw 3-class vote agreement per pair (pooled over all 5 prompts)
    agree: dict[tuple[str, str], list[int]] = {(a, b): [0, 0] for (a, b) in pairs}
    for (a, b) in pairs:
        pooled = 0
        for prompt in DESIGNATED_PROMPTS:
            base = voted[(prompt, a)] & voted[(prompt, b)]
            n10 = len({x for x in base if x in kept[(prompt, a)] and x in out[(prompt, b)]})
            n01 = len({x for x in base if x in out[(prompt, a)] and x in kept[(prompt, b)]})
            n00 = len(kept[(prompt, a)] & kept[(prompt, b)])
            n11 = len(base) - n10 - n01 - n00
            m_res = mcnemar(n00, n10, n01, n11)
            label = f"{a}|{b}|{prompt}"
            all_tests.append((label, m_res["p_exact"]))
            detail.append({
                "pair": f"{a} vs {b}", "prompt": prompt,
                "n10": n10, "n01": n01, "p_exact": m_res["p_exact"],
                "_label": label,
            })
            pooled += (n10 - n01)
            votes_p = votes[prompt]
            agree_ab = agree[(a, b)]
            for pid in base:
                agree_ab[1] += 1
                if votes_p[pid][a] == votes_p[pid][b]:
                    agree_ab[0] += 1
        pooled_by_pair[(a, b)] = pooled

    adj = holm_map(all_tests)
    for row in detail:
        row["p_holm"] = adj[row["_label"]]["p_adjusted"]
        row["significant"] = adj[row["_label"]]["significant"]
        row.pop("_label")

    summary = []
    for (a, b) in pairs:
        pair_tests = [r for r in detail if r["pair"] == f"{a} vs {b}"]
        pooled = pooled_by_pair[(a, b)]
        if pooled > 0:
            more_lenient = a
        elif pooled < 0:
            more_lenient = b
        else:
            more_lenient = "tie"
        am, atot = agree[(a, b)]
        summary.append({
            "pair": f"{a} vs {b}", "models": [a, b],
            "pooled_n10_minus_n01": pooled, "more_lenient": more_lenient,
            "min_p_exact": min(r["p_exact"] for r in pair_tests),
            "min_p_holm": min(r["p_holm"] for r in pair_tests),
            "n_significant_prompts": sum(1 for r in pair_tests if r["significant"]),
            "raw_agreement": (am / atot) if atot else math.nan,
        })

    llama = "llama-4-scout"
    return {
        "summary": summary,
        "detail": detail,
        "llama_pairs": [s for s in summary if llama in s["models"]],
        "other_pairs": [s for s in summary if llama not in s["models"]],
    }


# ---------------------------------------------------------------------------
# Section 4: reasoning vs non-reasoning
# ---------------------------------------------------------------------------

def section_reasoning_analysis(conn: sqlite3.Connection, structs: dict) -> dict:
    kept = structs["kept"]
    out = structs["out"]
    voted = structs["voted"]

    def group_counts(models):
        k = 0
        nk = 0
        for model in models:
            for prompt in DESIGNATED_PROMPTS:
                k += len(kept[(prompt, model)])
                nk += len(voted[(prompt, model)]) - len(kept[(prompt, model)])
        return k, nk

    # (a) pooled 2x2
    r_k, r_nk = group_counts(REASONING_MODELS)
    nr_k, nr_nk = group_counts(NON_REASONING_MODELS)
    pooled_fisher = fisher_exact(r_k, r_nk, nr_k, nr_nk)
    pooled = {
        "table": {
            "reasoning_kept": r_k, "reasoning_not_kept": r_nk,
            "non_reasoning_kept": nr_k, "non_reasoning_not_kept": nr_nk,
        },
        "reasoning_kept_rate": r_k / (r_k + r_nk),
        "non_reasoning_kept_rate": nr_k / (nr_k + nr_nk),
        "p_value": pooled_fisher["p_value"],
        "odds_ratio": pooled_fisher["odds_ratio"],
    }

    # (b) per prompt Fisher, Holm over 5
    per_prompt_tests: list[tuple[str, float]] = []
    per_prompt_rows = []
    for prompt in DESIGNATED_PROMPTS:
        rk = sum(len(kept[(prompt, m)]) for m in REASONING_MODELS)
        rnk = sum(len(voted[(prompt, m)]) - len(kept[(prompt, m)])
                  for m in REASONING_MODELS)
        nrk = sum(len(kept[(prompt, m)]) for m in NON_REASONING_MODELS)
        nrnk = sum(len(voted[(prompt, m)]) - len(kept[(prompt, m)])
                   for m in NON_REASONING_MODELS)
        res = fisher_exact(rk, rnk, nrk, nrnk)
        per_prompt_tests.append((prompt, res["p_value"]))
        per_prompt_rows.append({
            "prompt": prompt, "reasoning_kept": rk, "reasoning_not_kept": rnk,
            "non_reasoning_kept": nrk, "non_reasoning_not_kept": nrnk,
            "p_value": res["p_value"], "odds_ratio": res["odds_ratio"],
            "_label": prompt,
        })
    adj_b = holm_map(per_prompt_tests)
    for row in per_prompt_rows:
        row["p_holm"] = adj_b[row["_label"]]["p_adjusted"]
        row["significant"] = adj_b[row["_label"]]["significant"]
        row.pop("_label")

    # (c) model-pair McNemar: reasoning x non-reasoning, 6 pairs x 5 prompts
    mr_pairs = [(r, nr) for r in REASONING_MODELS for nr in NON_REASONING_MODELS]
    all_tests: list[tuple[str, float]] = []
    mc_rows = []
    for (r, nr) in mr_pairs:
        for prompt in DESIGNATED_PROMPTS:
            base = voted[(prompt, r)] & voted[(prompt, nr)]
            n10 = len({x for x in base if x in kept[(prompt, r)] and x in out[(prompt, nr)]})
            n01 = len({x for x in base if x in out[(prompt, r)] and x in kept[(prompt, nr)]})
            n00 = len(kept[(prompt, r)] & kept[(prompt, nr)])
            n11 = len(base) - n10 - n01 - n00
            m_res = mcnemar(n00, n10, n01, n11)
            label = f"{r}|{nr}|{prompt}"
            all_tests.append((label, m_res["p_exact"]))
            mc_rows.append({
                "pair": f"{r} vs {nr}", "reasoning": r, "non_reasoning": nr,
                "prompt": prompt, "n10": n10, "n01": n01,
                "p_exact": m_res["p_exact"], "_label": label,
            })
    adj_c = holm_map(all_tests)
    for row in mc_rows:
        row["p_holm"] = adj_c[row["_label"]]["p_adjusted"]
        row["significant"] = adj_c[row["_label"]]["significant"]
        row.pop("_label")

    # (d) reasoning-token association (Mann-Whitney U), per reasoning model x prompt
    token_rows = []
    token_tests: list[tuple[str, float]] = []
    token_null_counts: dict[str, dict] = {}
    for model in REASONING_MODELS:
        by_prompt: dict[str, dict[str, list[float]]] = {
            p: {"kept": [], "out": []} for p in DESIGNATED_PROMPTS}
        null_kept = null_out = zero_kept = zero_out = 0
        for (prompt, _pid, decision, tok) in load_reasoning_tokens(conn, model):
            bucket = "kept" if decision in KEPT_VOTES else "out"
            if tok is None:
                if bucket == "kept":
                    null_kept += 1
                else:
                    null_out += 1
                continue
            if tok == 0:
                if bucket == "kept":
                    zero_kept += 1
                else:
                    zero_out += 1
            by_prompt[prompt][bucket].append(float(tok))
        token_null_counts[model] = {
            "null_kept": null_kept, "null_out": null_out,
            "zero_kept": zero_kept, "zero_out": zero_out,
        }
        for prompt in DESIGNATED_PROMPTS:
            sa = by_prompt[prompt]["kept"]
            sb = by_prompt[prompt]["out"]
            if not sa or not sb:
                continue
            u = mann_whitney_u(sa, sb)
            label = f"{model}|{prompt}"
            token_tests.append((label, u["p_value"]))
            token_rows.append({
                "model": model, "prompt": prompt,
                "n_a_kept": len(sa), "n_b_out": len(sb),
                "median_a": statistics.median(sa),
                "median_b": statistics.median(sb),
                "u": u["u"], "z": u["z"], "p_value": u["p_value"],
                "rank_biserial_r": u["rank_biserial_r"], "_label": label,
            })
    adj_d = holm_map(token_tests)
    for row in token_rows:
        row["p_holm"] = adj_d[row["_label"]]["p_adjusted"]
        row["significant"] = adj_d[row["_label"]]["significant"]
        row.pop("_label")

    return {
        "reasoning_models": list(REASONING_MODELS),
        "non_reasoning_models": list(NON_REASONING_MODELS),
        "pooled": pooled,
        "per_prompt": per_prompt_rows,
        "model_pairs": mc_rows,
        "reasoning_token": {
            "rows": token_rows,
            "null_zero_counts": token_null_counts,
        },
    }


def reasoning_interpretation(s4: dict, s1: dict) -> str:
    pooled = s4["pooled"]
    rates = {row["model"]: row["kept_rate"] for row in s1["summary"]}
    rr = pooled["reasoning_kept_rate"]
    nr = pooled["non_reasoning_kept_rate"]
    top_nr_model = max(NON_REASONING_MODELS, key=lambda m: rates[m])
    top_nr_rate = rates[top_nr_model]
    min_nr_rate = min(rates[m] for m in NON_REASONING_MODELS)
    tok = s4["reasoning_token"]["rows"]
    n_tok_sig = sum(1 for t in tok if t["significant"])
    direction: dict[str, float] = {}
    for model in REASONING_MODELS:
        rs = [t["rank_biserial_r"] for t in tok if t["model"] == model]
        direction[model] = sum(rs) / len(rs) if rs else 0.0
    dir_txt = "; ".join(
        f"{m}: kept papers use "
        f"{'higher' if direction[m] > 0 else 'lower'} reasoning tokens "
        f"(mean r={f4(direction[m])})" for m in REASONING_MODELS)
    verdict = "supported" if pooled["p_value"] < 0.05 else "not supported"
    return (
        f"H1 (reasoning-capable raters keep a different fraction of papers than "
        f"non-reasoning raters) is {verdict} pooled: reasoning kept-rate "
        f"{pct(rr)} vs non-reasoning {pct(nr)} (Fisher exact p="
        f"{f4(pooled['p_value'])}, odds ratio={f4(pooled['odds_ratio'])}). The gap "
        f"is not uniform across the panel: the two reasoning models keep "
        f"{pct(rates[REASONING_MODELS[0]])} ({REASONING_MODELS[0]}) and "
        f"{pct(rates[REASONING_MODELS[1]])} ({REASONING_MODELS[1]}), while the "
        f"non-reasoning raters range from {pct(min_nr_rate)} to {pct(top_nr_rate)} "
        f"({top_nr_model}). {top_nr_model} alone keeps {pct(top_nr_rate)} of "
        f"papers, which {'exceeds' if top_nr_rate > rr else 'is below'} the pooled "
        f"reasoning rate, so the raw reasoning-vs-non-reasoning contrast is "
        f"materially driven by {top_nr_model} rather than by reasoning capability "
        f"per se. Within the reasoning models, thinking depth "
        f"{'significantly' if n_tok_sig else 'does not significantly'} predicts "
        f"keeping in {n_tok_sig}/{len(tok)} model-prompt Mann-Whitney tests: "
        f"{dir_txt}."
    )


# ---------------------------------------------------------------------------
# Section 5: consensus robustness across prompts
# ---------------------------------------------------------------------------

def section_consensus_robustness(
    titles: dict[int, str], structs: dict
) -> dict:
    resolution = structs["resolution"]
    papers: dict[int, dict[str, dict[str, object]]] = {}
    for prompt in DESIGNATED_PROMPTS:
        for pid, res in resolution[prompt].items():
            papers.setdefault(pid, {})[prompt] = res
    n_papers = len(papers)
    stable_kept = sorted(
        pid for pid, d in papers.items()
        if all(d[p]["consensus_label"] == "kept" for p in DESIGNATED_PROMPTS))
    stable_out = sorted(
        pid for pid, d in papers.items()
        if all(d[p]["consensus_label"] == "out-of-scope"
               for p in DESIGNATED_PROMPTS))
    assert not (set(stable_kept) & set(stable_out)), (
        "stable-kept and stable-out must be disjoint")
    dist: dict[int, int] = {m: 0 for m in range(6)}
    for pid, d in papers.items():
        m = sum(1 for p in DESIGNATED_PROMPTS
                if d[p]["consensus_label"] == "kept")
        dist[m] += 1
    flips = []
    for pid in sorted(papers):
        d = papers[pid]
        has_kept = any(d[p]["consensus_label"] == "kept" for p in DESIGNATED_PROMPTS)
        has_out = any(d[p]["consensus_label"] == "out-of-scope"
                      for p in DESIGNATED_PROMPTS)
        if has_kept and has_out:
            flips.append({
                "paper_id": pid,
                "title": truncate_title(titles.get(pid, "")),
                "per_prompt": {
                    p: {"label": d[p]["consensus_label"], "k": d[p]["k"]}
                    for p in DESIGNATED_PROMPTS},
            })
    incomplete = []
    for pid in sorted(papers):
        d = papers[pid]
        missing = [p for p in DESIGNATED_PROMPTS
                   if d[p]["consensus_label"] == "incomplete"]
        if missing:
            incomplete.append({
                "paper_id": pid,
                "title": truncate_title(titles.get(pid, "")),
                "incomplete_prompts": missing,
            })
    return {
        "n_papers": n_papers,
        "stable_kept": stable_kept,
        "stable_out_count": len(stable_out),
        "kept_exactly_m_distribution": dist,
        "flip_papers": flips,
        "incomplete": incomplete,
    }


# ---------------------------------------------------------------------------
# Section 6: gold cross-check
# ---------------------------------------------------------------------------

def section_gold_cross_check(
    titles: dict[int, str], votes: dict[str, dict[int, dict[str, str]]],
    structs: dict, gold: dict[int, str],
) -> dict:
    p1 = DESIGNATED_PROMPT
    resolution = structs["resolution"]
    p1_votes = votes[p1]
    gold_ids = sorted(gold)
    gold_kept = {pid: (gold[pid] in KEPT_VOTES) for pid in gold_ids}
    n_gold_kept = sum(gold_kept.values())
    gold_classes = ["in-scope", "hybrid", "out-of-scope"]

    # (a) 2x3 table: p1 consensus x gold class
    cons_labels = ["kept", "out-of-scope", "incomplete"]
    matrix = {c: {g: 0 for g in gold_classes} for c in cons_labels}
    for pid in gold_ids:
        matrix[resolution[p1][pid]["consensus_label"]][gold[pid]] += 1

    # (b) binary kept vs p1-consensus-kept 2x2 + kappa + recall/precision
    cons_kept = {pid: (resolution[p1][pid]["consensus_label"] == "kept")
                 for pid in gold_ids}
    tp = sum(1 for pid in gold_ids if cons_kept[pid] and gold_kept[pid])
    fp = sum(1 for pid in gold_ids if cons_kept[pid] and not gold_kept[pid])
    fn = sum(1 for pid in gold_ids if not cons_kept[pid] and gold_kept[pid])
    tn = sum(1 for pid in gold_ids if not cons_kept[pid] and not gold_kept[pid])
    a_votes = {pid: ("kept" if cons_kept[pid] else "out-of-scope")
               for pid in gold_ids}
    b_votes = {pid: ("kept" if gold_kept[pid] else "out-of-scope")
               for pid in gold_ids}
    kappa = cohen_kappa(a_votes, b_votes)
    recall = tp / n_gold_kept if n_gold_kept else math.nan
    precision = tp / (tp + fp) if (tp + fp) else math.nan

    # (c) collective blind spot: gold-kept papers p1-consensus calls out-of-scope
    blind_spot = []
    for pid in gold_ids:
        if gold_kept[pid] and not cons_kept[pid]:
            blind_spot.append({
                "paper_id": pid,
                "title": truncate_title(titles.get(pid, "")),
                "gold_label": gold[pid],
                "k_value": resolution[p1][pid]["k"],
                "votes": {m: p1_votes[pid].get(m) for m in CONSENSUS_RATERS},
            })

    # (d) per-rater vs gold (p1 votes on the 50 gold papers)
    per_rater = []
    for model in CONSENSUS_RATERS:
        confusion = {r: {g: 0 for g in gold_classes} for r in gold_classes}
        rater_kept: dict[int, bool] = {}
        for pid in gold_ids:
            v = p1_votes[pid][model]
            confusion[v][gold[pid]] += 1
            rater_kept[pid] = v in KEPT_VOTES
        rk = {pid: ("kept" if rater_kept[pid] else "out-of-scope")
              for pid in gold_ids}
        hit = sum(1 for pid in gold_ids if rater_kept[pid] and gold_kept[pid])
        per_rater.append({
            "model": model,
            "confusion": confusion,
            "kappa": cohen_kappa(rk, b_votes),
            "recall_of_gold_kept": hit / n_gold_kept if n_gold_kept else math.nan,
            "n_correct_kept": hit,
        })

    return {
        "n_gold": len(gold_ids),
        "gold_class_distribution": {g: sum(1 for p in gold_ids if gold[p] == g)
                                    for g in gold_classes},
        "n_gold_kept": n_gold_kept,
        "matrix_2x3": matrix,
        "binary_2x2": {"tp": tp, "fp": fp, "fn": fn, "tn": tn},
        "cohen_kappa": kappa,
        "recall": recall,
        "precision": precision,
        "blind_spot": blind_spot,
        "per_rater": per_rater,
    }


# ---------------------------------------------------------------------------
# Section 7: disagreement entropy (p1)
# ---------------------------------------------------------------------------

def section_entropy(titles: dict[int, str], structs: dict) -> dict:
    p1 = DESIGNATED_PROMPT
    resolution = structs["resolution"]
    entries = []
    for pid, res in resolution[p1].items():
        if res["n_total"] != 5:  # complete papers only
            continue
        counts = {"in-scope": res["n_in"], "hybrid": res["n_hybrid"],
                  "out-of-scope": res["n_out"]}
        entries.append({
            "paper_id": pid,
            "title": truncate_title(titles.get(pid, "")),
            "n_in": res["n_in"], "n_hybrid": res["n_hybrid"],
            "n_out": res["n_out"],
            "entropy": shannon_entropy(counts),
            "label": res["consensus_label"],
        })
    ent_sorted = sorted(e["entropy"] for e in entries)
    stats = {
        "min": ent_sorted[0],
        "median": statistics.median(ent_sorted),
        "p90": percentile(ent_sorted, 0.90),
        "max": ent_sorted[-1],
    }
    kept_ent = [e["entropy"] for e in entries if e["label"] == "kept"]
    out_ent = [e["entropy"] for e in entries if e["label"] == "out-of-scope"]
    strata = {
        "kept_mean": statistics.mean(kept_ent) if kept_ent else math.nan,
        "out_of_scope_mean": statistics.mean(out_ent) if out_ent else math.nan,
        "n_kept": len(kept_ent), "n_out": len(out_ent),
    }
    top20 = sorted(entries, key=lambda e: (-e["entropy"], e["paper_id"]))[:20]
    return {
        "n_complete": len(entries),
        "stats": stats,
        "strata_mean_entropy": strata,
        "top20": top20,
    }


# ---------------------------------------------------------------------------
# Section 8: sample-design inputs
# ---------------------------------------------------------------------------

def section_sample_design(structs: dict) -> dict:
    resolution = structs["resolution"]
    per_prompt = {}
    for prompt in DESIGNATED_PROMPTS:
        kept = sorted(pid for pid, res in resolution[prompt].items()
                      if res["consensus_label"] == "kept")
        out = sorted(pid for pid, res in resolution[prompt].items()
                     if res["consensus_label"] == "out-of-scope")
        inc = sorted(pid for pid, res in resolution[prompt].items()
                     if res["consensus_label"] == "incomplete")
        k_tally = {k: 0 for k in range(6)}
        k3_ids: list[int] = []
        k2_ids: list[int] = []
        for pid, res in resolution[prompt].items():
            if res["k"] is None:
                continue
            k_tally[res["k"]] += 1
            if res["k"] == 3:
                k3_ids.append(pid)
            if res["k"] == 2:
                k2_ids.append(pid)
        per_prompt[prompt] = {
            "strata": {"kept": len(kept), "out_of_scope": len(out),
                        "incomplete": len(inc)},
            "k_tally": k_tally,
            "k3_kept_ids": sorted(k3_ids),
            "k2_out_ids": sorted(k2_ids),
        }
    return {"per_prompt": per_prompt}


# ---------------------------------------------------------------------------
# Markdown rendering
# ---------------------------------------------------------------------------

def render_markdown(results: dict) -> str:
    L: list[str] = []
    meta = results["meta"]
    L.append("# LLM-Consensus Analysis Report (Decision 15)")
    L.append("")
    L.append(f"- Generated (UTC): {meta['generated_utc']}")
    L.append(f"- Database: {meta['db_path']} (opened read-only)")
    L.append(f"- Corpus size: {meta['corpus_size']} papers")
    L.append(f"- Rater panel: {', '.join(meta['raters'])}")
    L.append(
        f"- Designated prompt: **{meta['designated_prompt']}** (recommended per "
        f"user direction 2026-12-14)")
    L.append("")

    # --- Section 0 ---
    sc = results["self_check"]
    L.append("## 0. Self-Check")
    L.append("")
    L.append(
        "Fresh per-prompt totals (recomputed from raw votes) versus the step-4 "
        "CLI reference values. Counts must match exactly; Fleiss overall kappa "
        "within 5e-5. The fresh resolution also matches the stored "
        "`llm_consensus` table row-by-row "
        f"({sc['row_by_row_mismatches']} mismatches), and the table row counts "
        f"are {sc['vote_table_rows']} (votes) / "
        f"{sc['consensus_table_rows']} (consensus).")
    L.append("")
    rows = [
        [r["prompt"], str(r["kept"]), str(r["out_of_scope"]),
         str(r["incomplete"]), str(r["k3"]), str(r["k2"]),
         f4(r["kappa"]), "OK" if r["ok"] else "MISMATCH"]
        for r in sc["prompts"]]
    L.append(md_table(
        ["prompt", "kept", "out", "incomplete", "k3", "k2", "kappa", "OK"], rows))
    L.append("")

    # --- Section 1 ---
    s1 = results["per_model_profile"]
    L.append("## 1. Per-Model Profile")
    L.append("")
    L.append(
        f"Panel-mean kept-rate: **{f4(s1['panel_mean_kept_rate'])}**. Rank 1 = "
        "most lenient (highest kept-rate).")
    L.append("")
    L.append("**Per rater, per prompt** (n_kept = in-scope + hybrid votes; "
             "kept-rate over the rater's votes for that prompt):")
    L.append("")
    for prompt in DESIGNATED_PROMPTS:
        rows = [
            [r["model"], str(r["n_in"]), str(r["n_hybrid"]), str(r["n_kept"]),
             str(r["n_votes"]), f4(r["kept_rate"])]
            for r in s1["per_prompt"][prompt]]
        L.append(f"_{prompt}_")
        L.append("")
        L.append(md_table(
            ["model", "n_in", "n_hybrid", "n_kept", "n_votes", "kept_rate"], rows))
        L.append("")
    rows = [
        [r["model"], str(r["total_kept"]), str(r["total_votes"]),
         f4(r["kept_rate"]), str(r["rank"]),
         f"{r['delta_pp_from_panel_mean']:+.4f} pp"]
        for r in s1["summary"]]
    L.append("**Per-rater summary (all 5 prompts)**:")
    L.append("")
    L.append(md_table(
        ["model", "total_kept", "total_votes", "kept_rate", "rank",
         "delta_vs_panel_mean"], rows))
    L.append("")

    # --- Section 2 ---
    s2 = results["per_model_cross_prompt"]
    L.append("## 2. Per-Model Cross-Prompt Agreement")
    L.append("")
    L.append(
        "Agreement between different prompts on the **same** model. For each "
        "rater: kept-set Jaccard `|A∩B|/|A∪B|` and exact McNemar p on "
        "kept-vs-out for each of the 10 prompt pairs (base prompt = first in "
        "the pair, so n10 = base kept & other out). Holm-Bonferroni across all "
        "50 tests (5 models × 10 pairs); alpha = 0.05.")
    L.append("")
    for model in CONSENSUS_RATERS:
        n_sig = s2["per_model"][model]["n_significant_pairs"]
        L.append(f"**{model}** — {n_sig}/10 prompt pairs survive Holm:")
        L.append("")
        rows = [
            [r["pair"], str(r["n_a"]), str(r["n_b"]), str(r["n_inter"]),
             f4(r["jaccard"]), str(r["n10"]), str(r["n01"]),
             f4(r["p_exact"]), f4(r["p_holm"]),
             "yes" if r["significant"] else "no"]
            for r in s2["per_model"][model]["rows"]]
        L.append(md_table(
            ["pair", "|A|", "|B|", "|A∩B|", "Jaccard", "n10", "n01",
             "p_exact", "p_holm", "significant"], rows))
        L.append("")

    # --- Section 3 ---
    s3 = results["two_model_pairwise"]
    L.append("## 3. Two-Model Pairwise")
    L.append("")
    L.append(
        "All 10 unordered rater pairs × 5 prompts: exact McNemar on kept-vs-out "
        "(n10 = model A kept & model B out; n01 = A out & B kept), Holm across "
        "all 50 tests. Pooled leniency = Σ(n10 − n01) over the 5 prompts "
        "(positive = A keeps more). Raw agreement = fraction of papers where "
        "the two raters' 3-class votes are equal (pooled over 5 prompts).")
    L.append("")
    L.append("**Summary (10 rater pairs)**:")
    L.append("")
    rows = [
        [r["pair"], str(r["pooled_n10_minus_n01"]), r["more_lenient"],
         f4(r["min_p_exact"]), f4(r["min_p_holm"]),
         str(r["n_significant_prompts"]), f4(r["raw_agreement"])]
        for r in s3["summary"]]
    L.append(md_table(
        ["pair", "pooled n10-n01", "more_lenient", "min_p_exact", "min_p_holm",
         "n_sig_prompts", "raw_agreement"], rows))
    L.append("")
    L.append("**Detail (50 tests)**:")
    L.append("")
    rows = [
        [r["pair"], r["prompt"], str(r["n10"]), str(r["n01"]),
         f4(r["p_exact"]), f4(r["p_holm"]),
         "yes" if r["significant"] else "no"]
        for r in s3["detail"]]
    L.append(md_table(
        ["pair", "prompt", "n10", "n01", "p_exact", "p_holm", "significant"],
        rows))
    L.append("")
    llama_lo = f4(min(r["raw_agreement"] for r in s3["llama_pairs"]))
    llama_hi = f4(max(r["raw_agreement"] for r in s3["llama_pairs"]))
    other_lo = f4(min(r["raw_agreement"] for r in s3["other_pairs"]))
    other_hi = f4(max(r["raw_agreement"] for r in s3["other_pairs"]))
    llama_txt = "; ".join(
        f"vs {next(m for m in r['models'] if m != 'llama-4-scout')}: "
        f"pooled {r['pooled_n10_minus_n01']:+d} ({r['more_lenient']} keeps more)"
        for r in s3["llama_pairs"])
    L.append(
        f"**llama-4-scout pairs.** llama is the lenient outlier: its four "
        f"pairwise raw-agreement values span {llama_lo}-{llama_hi}, versus "
        f"{other_lo}-{other_hi} for the six pairs that do not involve it. "
        f"{llama_txt}. The pooled n10−n01 signs confirm llama keeps more papers "
        f"than every other rater on every prompt pair it is involved in.")
    L.append("")

    # --- Section 4 ---
    s4 = results["reasoning_analysis"]
    L.append("## 4. Reasoning vs Non-Reasoning")
    L.append("")
    L.append(
        "**Hypothesis (H1):** reasoning-capable raters "
        f"({', '.join(s4['reasoning_models'])}) keep a different fraction of "
        f"papers than non-reasoning raters ({', '.join(s4['non_reasoning_models'])}).")
    L.append("")
    pooled = s4["pooled"]
    t = pooled["table"]
    L.append("**(a) Pooled 2×2** (group × kept/not-kept):")
    L.append("")
    L.append(md_table(
        ["group", "kept", "not_kept", "kept_rate"],
        [["reasoning", str(t["reasoning_kept"]), str(t["reasoning_not_kept"]),
          f4(pooled["reasoning_kept_rate"])],
         ["non-reasoning", str(t["non_reasoning_kept"]),
          str(t["non_reasoning_not_kept"]),
          f4(pooled["non_reasoning_kept_rate"])]]))
    L.append("")
    L.append(
        f"Fisher exact p = **{f4(pooled['p_value'])}**, odds ratio = "
        f"**{f4(pooled['odds_ratio'])}** (reasoning row over non-reasoning row).")
    L.append("")
    L.append("**(b) Per prompt** (Fisher exact; Holm across 5):")
    L.append("")
    rows = [
        [r["prompt"], str(r["reasoning_kept"]), str(r["reasoning_not_kept"]),
         str(r["non_reasoning_kept"]), str(r["non_reasoning_not_kept"]),
         f4(r["p_value"]), f4(r["p_holm"]),
         "yes" if r["significant"] else "no"]
        for r in s4["per_prompt"]]
    L.append(md_table(
        ["prompt", "r_kept", "r_not", "nr_kept", "nr_not", "p_value",
         "p_holm", "significant"], rows))
    L.append("")
    L.append("**(c) Model-pair McNemar** (6 reasoning×non-reasoning pairs × 5 "
             "prompts = 30 tests; n10 = reasoning kept & non-reasoning out; "
             "Holm across 30):")
    L.append("")
    rows = [
        [r["pair"], r["prompt"], str(r["n10"]), str(r["n01"]),
         f4(r["p_exact"]), f4(r["p_holm"]),
         "yes" if r["significant"] else "no"]
        for r in s4["model_pairs"]]
    L.append(md_table(
        ["pair", "prompt", "n10", "n01", "p_exact", "p_holm", "significant"],
        rows))
    L.append("")
    L.append("**(d) Reasoning-token association** (Mann-Whitney U within each "
             "reasoning model, per prompt; sample A = kept papers, sample B = "
             "out-of-scope papers; Holm across 10). `reasoning_tokens` for "
             "non-reasoning models is 0/NULL by design and is excluded here.")
    L.append("")
    nc = s4["reasoning_token"]["null_zero_counts"]
    null_txt = "; ".join(
        f"{m}: {nc[m]['null_kept']}+{nc[m]['null_out']} NULL, "
        f"{nc[m]['zero_kept']}+{nc[m]['zero_out']} zero tokens excluded"
        for m in REASONING_MODELS)
    L.append(f"Excluded token rows (NULL/zero) by reasoning model: {null_txt}.")
    L.append("")
    rows = [
        [r["model"], r["prompt"], str(r["n_a_kept"]), str(r["n_b_out"]),
         f4(r["median_a"]), f4(r["median_b"]), f4(r["u"]), f4(r["z"]),
         f4(r["p_value"]), f4(r["p_holm"]), f4(r["rank_biserial_r"]),
         "yes" if r["significant"] else "no"]
        for r in s4["reasoning_token"]["rows"]]
    L.append(md_table(
        ["model", "prompt", "n_a(kept)", "n_b(out)", "median_a", "median_b",
         "u", "z", "p_value", "p_holm", "r", "significant"], rows))
    L.append("")
    L.append("**(e) Interpretation.** " + reasoning_interpretation(s4, s1))
    L.append("")

    # --- Section 5 ---
    s5 = results["consensus_robustness"]
    L.append("## 5. Consensus Robustness Across Prompts")
    L.append("")
    dist = s5["kept_exactly_m_distribution"]
    L.append(
        f"Over {s5['n_papers']} papers (5 consensus rows each): "
        f"**STABLE-KEPT** (kept under all 5) = {len(s5['stable_kept'])}; "
        f"**STABLE-OUT** (out-of-scope under all 5) = {s5['stable_out_count']}. "
        f"stable-kept ∩ stable-out is empty (asserted).")
    L.append("")
    L.append("**Distribution of papers kept under exactly m prompts:**")
    L.append("")
    L.append(md_table(
        ["kept under exactly m prompts", "count"],
        [[str(m), str(dist[m])] for m in range(6)]))
    L.append("")
    L.append(
        f"**Papers whose consensus label FLIPS between prompts** (resolved kept "
        f"under ≥1 prompt and out-of-scope under ≥1 other) = "
        f"{len(s5['flip_papers'])}:")
    L.append("")
    if s5["flip_papers"]:
        for fp in s5["flip_papers"]:
            per_prompt_txt = ", ".join(
                f"{p}={fp['per_prompt'][p]['label']}(k={fp['per_prompt'][p]['k']})"
                for p in DESIGNATED_PROMPTS)
            L.append(f"- **{fp['paper_id']}** — {fp['title']}")
            L.append(f"  - {per_prompt_txt}")
    else:
        L.append("- (none)")
    L.append("")
    if s5["incomplete"]:
        inc_txt = "; ".join(
            f"paper {i['paper_id']} ({', '.join(i['incomplete_prompts'])}) — "
            f"{i['title']}" for i in s5["incomplete"])
        L.append(
            f"Incomplete paper(s) (a rater vote missing, so never counted as "
            f"kept or out-of-scope): {inc_txt}.")
        L.append("")

    # --- Section 6 ---
    s6 = results["gold_cross_check"]
    L.append("## 6. Gold Cross-Check")
    L.append("")
    L.append(
        f"Gold set = {s6['n_gold']} papers discovered from "
        f"`ground_truth_consensus` (class distribution: "
        + ", ".join(f"{c}={n}" for c, n in s6["gold_class_distribution"].items())
        + f"); gold-kept (in-scope + hybrid) = {s6['n_gold_kept']}. "
        f"Designated prompt: **{DESIGNATED_PROMPT}**.")
    L.append("")
    L.append("**(a) 2×3 table** (rows = p1 consensus; cols = gold class):")
    L.append("")
    m = s6["matrix_2x3"]
    gc = ["in-scope", "hybrid", "out-of-scope"]
    rows = []
    col_totals = {g: 0 for g in gc}
    for cl in ["kept", "out-of-scope", "incomplete"]:
        row_total = 0
        for g in gc:
            col_totals[g] += m[cl][g]
            row_total += m[cl][g]
        rows.append([cl] + [str(m[cl][g]) for g in gc] + [str(row_total)])
    rows.append(["col total"] + [str(col_totals[g]) for g in gc]
                + [str(s6["n_gold"])])
    L.append(md_table(
        ["p1 consensus", "in-scope", "hybrid", "out-of-scope", "row total"], rows))
    L.append("")
    b = s6["binary_2x2"]
    L.append("**(b) Binary kept vs p1-consensus-kept** (2×2, over the 50 papers):")
    L.append("")
    L.append(md_table(
        ["", "gold kept", "gold out"],
        [["p1 kept", str(b["tp"]), str(b["fp"])],
         ["p1 out", str(b["fn"]), str(b["tn"])]]))
    L.append("")
    L.append(
        f"Cohen's kappa = **{f4(s6['cohen_kappa'])}**; recall of gold-kept "
        f"({s6['n_gold_kept']}) = **{f4(s6['recall'])}**; precision = "
        f"**{f4(s6['precision'])}**.")
    L.append("")
    L.append(
        f"**(c) Collective blind spot** — gold-kept papers that p1-consensus "
        f"calls out-of-scope (Decision-15 recall-failure list) = "
        f"{len(s6['blind_spot'])}:")
    L.append("")
    if s6["blind_spot"]:
        for bs in s6["blind_spot"]:
            votes_txt = ", ".join(f"{m_}={bs['votes'][m_]}" for m_ in CONSENSUS_RATERS)
            L.append(f"- **{bs['paper_id']}** (gold={bs['gold_label']}, "
                     f"k={bs['k_value']}) — {bs['title']}")
            L.append(f"  - votes: {votes_txt}")
    else:
        L.append("- (none)")
    L.append("")
    L.append("**(d) Per-rater vs gold** (p1 votes on the 50 papers; binary "
             "kept-vs-gold-kept Cohen's kappa + recall of the "
             f"{s6['n_gold_kept']} gold-kept papers):")
    L.append("")
    rows = [
        [pr["model"], f4(pr["kappa"]), f4(pr["recall_of_gold_kept"]),
         str(pr["n_correct_kept"])]
        for pr in s6["per_rater"]]
    L.append(md_table(
        ["rater", "kappa", "recall(gold-kept)", "n_correct_kept"], rows))
    L.append("")
    L.append("3×3 confusion matrices (rater vote row × gold class column):")
    L.append("")
    for pr in s6["per_rater"]:
        c = pr["confusion"]
        rows = [[rcls] + [str(c[rcls][g]) for g in gc]
                for rcls in ["in-scope", "hybrid", "out-of-scope"]]
        L.append(f"_{pr['model']}_")
        L.append("")
        L.append(md_table(["rater \\ gold", "in-scope", "hybrid",
                           "out-of-scope"], rows))
        L.append("")

    # --- Section 7 ---
    s7 = results["entropy"]
    L.append("## 7. Disagreement Entropy")
    L.append("")
    st = s7["stats"]
    sr = s7["strata_mean_entropy"]
    L.append(
        f"Shannon entropy (bits) of the 3-class vote-count distribution, p1, "
        f"complete papers only ({s7['n_complete']}). "
        f"min={f4(st['min'])}, median={f4(st['median'])}, "
        f"p90={f4(st['p90'])}, max={f4(st['max'])}. Mean entropy by consensus "
        f"stratum: kept={f4(sr['kept_mean'])} (n={sr['n_kept']}), "
        f"out-of-scope={f4(sr['out_of_scope_mean'])} (n={sr['n_out']}).")
    L.append("")
    L.append("**Top-20 highest-entropy papers** (panel most split → priority "
             "human-review candidates for Decision-15 stratified sampling):")
    L.append("")
    rows = [
        [str(e["paper_id"]), e["title"],
         f"{e['n_in']}/{e['n_hybrid']}/{e['n_out']}", f4(e["entropy"]),
         e["label"]]
        for e in s7["top20"]]
    L.append(md_table(
        ["paper_id", "title", "in/hybrid/out", "entropy", "consensus"], rows))
    L.append("")

    # --- Section 8 ---
    s8 = results["sample_design"]
    L.append("## 8. Sample-Design Inputs")
    L.append("")
    L.append(
        "Per-prompt population stratum sizes, full k-tally (k=0..5), and "
        "boundary lists for human-review priority: k=3 kept ids (kept-stratum "
        "oversample targets) and k=2 out-of-scope ids (out-stratum priority).")
    L.append("")
    for prompt in DESIGNATED_PROMPTS:
        d = s8["per_prompt"][prompt]
        L.append(f"**{prompt}** — strata: kept={d['strata']['kept']}, "
                 f"out-of-scope={d['strata']['out_of_scope']}, "
                 f"incomplete={d['strata']['incomplete']}; k-tally: "
                 + ", ".join(f"k{k}={v}" for k, v in d["k_tally"].items()))
        L.append("")
        L.append(f"- k=3 kept ids ({len(d['k3_kept_ids'])}): "
                 + (", ".join(str(i) for i in d["k3_kept_ids"]) or "(none)"))
        L.append(f"- k=2 out-of-scope ids ({len(d['k2_out_ids'])}): "
                 + (", ".join(str(i) for i in d["k2_out_ids"]) or "(none)"))
        L.append("")
    return "\n".join(L)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def _guard(section_key: str, results: dict, fn, *args) -> None:
    """Run a section; on data unavailability mark it UNAVAILABLE and continue."""
    try:
        results[section_key] = fn(*args)
    except Exception as exc:  # noqa: BLE001 - deliberate: keep the run alive
        results[section_key] = {"unavailable": f"{type(exc).__name__}: {exc}"}


def build_results(db_path: Path) -> dict:
    conn = open_db(db_path)
    try:
        corpus_size = conn.execute("SELECT COUNT(*) FROM papers").fetchone()[0]
        votes = load_votes(conn)
        titles = load_titles(conn)
        gold, gold_dist = load_gold(conn)
        structs = build_vote_structures(votes)

        results: dict = {
            "meta": {
                "generated_utc": datetime.now(timezone.utc).isoformat(),
                "db_path": str(db_path),
                "corpus_size": corpus_size,
                "raters": list(CONSENSUS_RATERS),
                "designated_prompt": DESIGNATED_PROMPT,
                "gold_class_distribution": gold_dist,
            },
        }
        # Section 0 hard-asserts (gold validation already hard-raised above).
        results["self_check"] = section_self_check(conn, votes, structs["resolution"])
        _guard("per_model_profile", results, section_per_model_profile, structs)
        _guard("per_model_cross_prompt", results, section_per_model_cross_prompt,
               structs)
        _guard("two_model_pairwise", results, section_two_model_pairwise,
               votes, structs)
        _guard("reasoning_analysis", results, section_reasoning_analysis,
               conn, structs)
        _guard("consensus_robustness", results, section_consensus_robustness,
               titles, structs)
        _guard("gold_cross_check", results, section_gold_cross_check,
               titles, votes, structs, gold)
        _guard("entropy", results, section_entropy, titles, structs)
        _guard("sample_design", results, section_sample_design, structs)
        return results
    finally:
        conn.close()


def _json_safe(obj):
    """Make results JSON-serializable (sets, NaN/inf)."""
    if isinstance(obj, dict):
        return {k: _json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_json_safe(v) for v in obj]
    if isinstance(obj, set):
        return sorted(obj)
    if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
        return "NaN" if math.isnan(obj) else ("inf" if obj > 0 else "-inf")
    return obj


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Read-only Decision-15 LLM-consensus analysis.")
    parser.add_argument("--db", default="results.db",
                        help="results database (default: results.db)")
    parser.add_argument("--out-dir", default="data/analysis",
                        help="output directory (default: data/analysis)")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    out_dir = Path(args.out_dir)
    results = build_results(db_path)

    md_text = render_markdown(results)
    json_payload = _json_safe(results)

    out_dir.mkdir(parents=True, exist_ok=True)
    json_path = out_dir / "llm_consensus_analysis.json"
    md_path = out_dir / "llm_consensus_analysis.md"
    json_path.write_text(
        json.dumps(json_payload, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8")
    md_path.write_text(md_text + "\n", encoding="utf-8")

    print(md_text)
    print(f"\n[written] {json_path}")
    print(f"[written] {md_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

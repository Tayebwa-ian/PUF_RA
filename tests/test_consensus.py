"""Tests for src.consensus (Decision 15 consensus + agreement statistics).

Hermetic: in-memory SQLite databases built via ``create_schema`` +
``apply_migrations`` (the v9 consensus tables). The statistic tests audit
the hand-rolled math against values derived by hand in the test bodies.

Mixed fixture (3 complete papers x 3 raters, models m1/m2/m3):
    paper 1: in-scope, in-scope, in-scope
    paper 2: hybrid,   hybrid,   out-of-scope
    paper 3: in-scope, out-of-scope, out-of-scope
    paper 4: in-scope, hybrid   (m3 missing -> excluded, n_excluded=1)

Hand-computed references (exact fractions; audited in the tests):
    Fleiss overall: per-paper terms (sum_c n_ic^2 - m)/(m(m-1)) =
        p1: (9-3)/6 = 1,  p2: (4+1-3)/6 = 1/3,  p3: (1+4-3)/6 = 1/3
        -> p = (1 + 1/3 + 1/3)/3 = 5/9;
           p_e = (4/9)^2 + (2/9)^2 + (3/9)^2 = 29/81;
           kappa = (5/9 - 29/81)/(1 - 29/81) = (45-29)/52 = 4/13.
    Per-class binary Fleiss (categories {c, not-c}):
        in-scope:     p = 7/9, p_e = (4/9)^2 + (5/9)^2 = 41/81
                      -> kappa = (63-41)/40 = 11/20.
        hybrid:       p = 7/9, p_e = (2/9)^2 + (7/9)^2 = 53/81
                      -> kappa = (63-53)/28 = 5/14.
        out-of-scope: p = 5/9, p_e = (3/9)^2 + (6/9)^2 = 45/81
                      -> kappa = 0.
    Krippendorff nominal alpha (coincidence matrix; m_u = 3 per unit,
    ordered-pair weight 1/(m_u-1) = 1/2; n = 3 papers * 3 raters = 9):
        o_II = 3, o_IO = o_OI = o_HH = o_HO = o_OH = o_OO = 1
        marginals: I = 4, H = 2, O = 3
        D_o = 4;  D_e = (n^2 - sum_v n_v^2)/(n-1) = (81 - 29)/8 = 13/2
        alpha = 1 - 4/(13/2) = 5/13.

Confusion fixture (3 complete papers x 3 raters + 1 incomplete, excluded):
    paper 1: in-scope,     hybrid,       out-of-scope
    paper 2: in-scope,     hybrid,       hybrid
    paper 3: out-of-scope, hybrid,       out-of-scope
    (m1,m2): {(in,hyb): 2, (out,hyb): 1}          agreement 0
    (m1,m3): {(in,out): 1, (in,hyb): 1, (out,out): 1}  agreement 1/3
    (m2,m3): {(hyb,out): 2, (hyb,hyb): 1}         agreement 1/3
"""

from __future__ import annotations

import math
import sqlite3
from fractions import Fraction as F

import pytest

from src.consensus import (
    DESIGNATED_PROMPT,
    DESIGNATED_PROMPTS,
    MIN_KEPT,
    apply_k_rule,
    collect_votes,
    cohens_kappa,
    exact_binomial_ci,
    fisher_exact,
    find_rater_run,
    fleiss_kappa,
    holm_bonferroni,
    krippendorff_alpha,
    mann_whitney_u,
    mcnemar,
    pairwise_confusion,
    resolve_corpus,
    screening_errors,
    shannon_entropy,
    store_consensus,
)
from src.db_schema import apply_migrations, create_schema

IN = "in-scope"
HY = "hybrid"
OUT = "out-of-scope"
MODELS_3 = ["m1", "m2", "m3"]


def _db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    apply_migrations(conn)
    return conn


# ---------------------------------------------------------------------------
# k-rule: all 21 order-insensitive vote splits
# ---------------------------------------------------------------------------

#: All 21 distinct order-insensitive (n_in, n_hybrid, n_out) vote splits
#: of 5 votes, enumerated explicitly. Splits per k = n_in + n_hybrid:
#: k = 0: 1 split;  k = 1: 2;  k = 2: 3;  k = 3: 4;  k = 4: 5;
#: k = 5: 6  (1 + 2 + 3 + 4 + 5 + 6 = 21).
ALL_21_SPLITS: tuple[tuple[int, int, int], ...] = (
    # k = 0
    (0, 0, 5),
    # k = 1
    (1, 0, 4),
    (0, 1, 4),
    # k = 2
    (2, 0, 3),
    (1, 1, 3),
    (0, 2, 3),
    # k = 3
    (3, 0, 2),
    (2, 1, 2),
    (1, 2, 2),
    (0, 3, 2),
    # k = 4
    (4, 0, 1),
    (3, 1, 1),
    (2, 2, 1),
    (1, 3, 1),
    (0, 4, 1),
    # k = 5
    (5, 0, 0),
    (4, 1, 0),
    (3, 2, 0),
    (2, 3, 0),
    (1, 4, 0),
    (0, 5, 0),
)


def _votes_for_split(n_in: int, n_hybrid: int, n_out: int) -> dict[str, str]:
    labels = [IN] * n_in + [HY] * n_hybrid + [OUT] * n_out
    return {f"rater{i}": label for i, label in enumerate(labels)}


def _assert_split_table(min_kept: int, n_kept: int, n_out_label: int) -> None:
    """Every one of the 21 splits resolves per k >= min_kept, and the
    kept/out tally matches the stated combinatorics."""
    seen_kept = seen_out = 0
    for n_in, n_hybrid, n_out in ALL_21_SPLITS:
        result = apply_k_rule(_votes_for_split(n_in, n_hybrid, n_out), min_kept)
        k = n_in + n_hybrid
        expected_label = "kept" if k >= min_kept else "out-of-scope"
        assert result == {
            "n_in": n_in,
            "n_hybrid": n_hybrid,
            "n_out": n_out,
            "n_total": 5,
            "k": k,
            "consensus_label": expected_label,
        }, f"split ({n_in}, {n_hybrid}, {n_out})"
        seen_kept += expected_label == "kept"
        seen_out += expected_label == "out-of-scope"
    assert seen_kept == n_kept
    assert seen_out == n_out_label


def test_k_rule_all_21_splits_amended_min_kept_2():
    """Amended rule (2026-12-16, MIN_KEPT = 2): kept <=> k >= 2.

    kept: the 18 splits with k in {2, 3, 4, 5} (3 + 4 + 5 + 6);
    out-of-scope: the 3 splits with k in {0, 1} (1 + 2).
    """
    assert MIN_KEPT == 2
    _assert_split_table(MIN_KEPT, n_kept=18, n_out_label=3)


def test_k_rule_all_21_splits_historical_min_kept_3():
    """Historical rule (pre-amendment, min_kept = 3): kept <=> k >= 3.

    kept: the 15 splits with k in {3, 4, 5} (4 + 5 + 6);
    out-of-scope: the 6 splits with k in {0, 1, 2} (1 + 2 + 3).
    """
    _assert_split_table(3, n_kept=15, n_out_label=6)


def test_k_rule_boundary_splits():
    """The named boundaries (hand-verified), amended rule 2026-12-16."""
    # (n_in, n_hybrid, n_out) -> (k, label)
    cases = {
        (3, 2, 0): (5, "kept"),           # k = 5
        (3, 0, 2): (3, "kept"),           # k = 3
        (2, 0, 3): (2, "kept"),           # k = 2: amended keep boundary
                                          # (out-of-scope pre-2026-12-16)
        (2, 2, 1): (4, "kept"),           # 2-2-1: no majority, still total
        (1, 1, 3): (2, "kept"),           # k = 2 (amended: kept)
        (0, 1, 4): (1, "out-of-scope"),   # k = 1: amended out-of-scope boundary
    }
    for (n_in, n_hybrid, n_out), (expected_k, expected_label) in cases.items():
        votes = {
            f"rater{i}": label
            for i, label in enumerate([IN] * n_in + [HY] * n_hybrid + [OUT] * n_out)
        }
        result = apply_k_rule(votes)
        assert result["k"] == expected_k
        assert result["consensus_label"] == expected_label
        assert result["n_total"] == 5


def test_apply_k_rule_incomplete_never_resolved():
    """n_total < 5 -> 'incomplete' with k None, for any min_kept."""
    r4 = apply_k_rule({"r1": IN, "r2": HY, "r3": OUT, "r4": IN})
    assert r4 == {"n_in": 2, "n_hybrid": 1, "n_out": 1, "n_total": 4,
                  "k": None, "consensus_label": "incomplete"}
    r3 = apply_k_rule({"r1": IN, "r2": OUT, "r3": HY})
    assert r3 == {"n_in": 1, "n_hybrid": 1, "n_out": 1, "n_total": 3,
                  "k": None, "consensus_label": "incomplete"}
    r0 = apply_k_rule({})
    assert r0 == {"n_in": 0, "n_hybrid": 0, "n_out": 0, "n_total": 0,
                  "k": None, "consensus_label": "incomplete"}
    # Incomplete handling is unchanged under any valid min_kept (the
    # n_total != 5 check precedes the k comparison).
    for min_kept in (1, 2, 3, 4, 5):
        assert apply_k_rule(
            {"r1": IN, "r2": HY, "r3": OUT, "r4": IN}, min_kept
        ) == {"n_in": 2, "n_hybrid": 1, "n_out": 1, "n_total": 4,
              "k": None, "consensus_label": "incomplete"}
        assert apply_k_rule({}, min_kept)["consensus_label"] == "incomplete"


def test_apply_k_rule_default_min_kept():
    """No min_kept given -> the amended default (MIN_KEPT = 2) applies:
    a k = 2 paper is kept, a k = 1 paper is out-of-scope."""
    k2 = apply_k_rule({"r1": IN, "r2": IN, "r3": OUT, "r4": OUT, "r5": OUT})
    assert k2["k"] == 2
    assert k2["consensus_label"] == "kept"
    k1 = apply_k_rule({"r1": IN, "r2": OUT, "r3": OUT, "r4": OUT, "r5": OUT})
    assert k1["k"] == 1
    assert k1["consensus_label"] == "out-of-scope"


def test_apply_k_rule_min_kept_validation():
    votes = {"r1": IN, "r2": OUT, "r3": OUT, "r4": OUT, "r5": OUT}
    for bad in (0, 6, 2.0, "2", None, True):
        with pytest.raises(ValueError, match="min_kept must be an int in 1"):
            apply_k_rule(votes, min_kept=bad)  # type: ignore[arg-type]
    # The historical threshold 3 remains a valid value (audit re-runs).
    assert apply_k_rule(votes, min_kept=3)["consensus_label"] == "out-of-scope"


def test_apply_k_rule_unknown_vote_label_raises():
    with pytest.raises(ValueError, match="unknown vote label"):
        apply_k_rule({"r1": "bogus"})
    with pytest.raises(ValueError, match="votes_per_paper must be a"):
        apply_k_rule("in-scope")  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# find_rater_run + collect_votes (mini DB: 6 papers, 3 rater runs)
# ---------------------------------------------------------------------------

def _seed_mini_db(conn: sqlite3.Connection) -> dict[str, int]:
    """6 papers + 3 LLM rater runs for p1 with matching eval rows.

    Explicit per-paper votes (paper_id -> vote) per model; a paper
    absent from a model's dict is deliberately missing from that run
    (mirroring the real llama p3 paper-4973 gap). m1 covers all 6
    papers; m2 misses paper 6; m3 misses paper 3. A decoy run
    (m1 at run_index 2) must NOT be located by find_rater_run.
    """
    for i in range(1, 7):
        conn.execute(
            "INSERT INTO papers (id, title, authors, year, abstract, "
            "publication_title) VALUES (?, ?, ?, ?, ?, ?)",
            (i, f"Paper {i}", "Author", 2020, f"Abstract {i}", "Venue"),
        )
    for run_id, model in ((11, "m1"), (12, "m2"), (13, "m3")):
        conn.execute(
            "INSERT INTO eval_runs (id, method, model, prompt_id, "
            "temperature, run_index) VALUES (?, 'llm', ?, 'p1', 0.0, 1)",
            (run_id, model),
        )
    # Decoy: same model+prompt but run_index 2 -> must NOT be found.
    conn.execute(
        "INSERT INTO eval_runs (id, method, model, prompt_id, temperature, "
        "run_index) VALUES (?, 'llm', 'm1', 'p1', 0.0, 2)", (14,)
    )
    votes = {
        "m1": {1: IN, 2: HY, 3: OUT, 4: IN, 5: HY, 6: OUT},
        "m2": {1: HY, 2: OUT, 3: IN, 4: HY, 5: OUT},  # missing paper 6
        "m3": {1: OUT, 2: IN, 4: HY, 5: OUT, 6: IN},  # missing paper 3
    }
    run_ids = {"m1": 11, "m2": 12, "m3": 13}
    for model, by_paper in votes.items():
        for paper_id, decision in by_paper.items():
            conn.execute(
                "INSERT INTO evals (run_id, paper_id, decision) "
                "VALUES (?, ?, ?)",
                (run_ids[model], paper_id, decision),
            )
    conn.commit()
    return run_ids


def test_find_rater_run_locates_unique_run_key():
    conn = _db()
    run_ids = _seed_mini_db(conn)
    assert find_rater_run(conn, "m1", "p1") == 11
    assert find_rater_run(conn, "m3", "p1") == 13
    conn.close()


def test_find_rater_run_raises_on_unknown():
    conn = _db()
    _seed_mini_db(conn)
    with pytest.raises(ValueError, match="no screening run"):
        find_rater_run(conn, "no-such-model", "p1")
    with pytest.raises(ValueError, match="no screening run"):
        find_rater_run(conn, "m1", "p2")
    with pytest.raises(ValueError, match="prompt_id must be one of"):
        find_rater_run(conn, "m1", "p9")
    conn.close()


def test_collect_votes_votes_and_coverage_report():
    conn = _db()
    run_ids = _seed_mini_db(conn)
    votes, report = collect_votes(conn, ["m1", "m2", "m3"], "p1")

    assert report.prompt_id == "p1"
    assert report.n_corpus_papers == 6
    assert set(report.models) == {"m1", "m2", "m3"}
    cov_m1 = report.models["m1"]
    assert cov_m1.run_id == run_ids["m1"] and cov_m1.n_rows == 6
    assert cov_m1.missing_paper_ids == []
    cov_m2 = report.models["m2"]
    assert cov_m2.run_id == run_ids["m2"] and cov_m2.n_rows == 5
    assert cov_m2.missing_paper_ids == [6]  # deliberate gap, explicit
    cov_m3 = report.models["m3"]
    assert cov_m3.run_id == run_ids["m3"] and cov_m3.n_rows == 5
    assert cov_m3.missing_paper_ids == [3]  # deliberate gap, explicit

    # Votes: paper 3 lacks m3, paper 6 lacks m2, others carry all 3.
    assert set(votes) == {1, 2, 3, 4, 5, 6}
    assert votes[1] == {"m1": IN, "m2": HY, "m3": OUT}
    assert votes[3] == {"m1": OUT, "m2": IN}
    assert votes[6] == {"m1": OUT, "m3": IN}
    assert votes[4] == {"m1": IN, "m2": HY, "m3": HY}
    conn.close()


def test_collect_votes_rejects_empty_and_duplicate_models():
    conn = _db()
    _seed_mini_db(conn)
    with pytest.raises(ValueError, match="non-empty"):
        collect_votes(conn, [], "p1")
    with pytest.raises(ValueError, match="duplicate"):
        collect_votes(conn, ["m1", "m1"], "p1")
    with pytest.raises(ValueError, match="no screening run"):
        collect_votes(conn, ["m4"], "p1")
    conn.close()


def test_collect_votes_rejects_invalid_prompt():
    conn = _db()
    _seed_mini_db(conn)
    with pytest.raises(ValueError, match="prompt_id must be one of"):
        collect_votes(conn, ["m1"], "bogus")
    conn.close()


# ---------------------------------------------------------------------------
# store_consensus (idempotency + in-place update, single transaction)
# ---------------------------------------------------------------------------

def _mini_votes():
    """votes dict over the 6-paper mini corpus for the 3 rater models."""
    return {
        1: {"m1": IN, "m2": HY, "m3": OUT},
        2: {"m1": HY, "m2": OUT, "m3": IN},
        3: {"m1": OUT, "m2": IN},  # m3 missing -> incomplete
        4: {"m1": IN, "m2": HY, "m3": HY},
        5: {"m1": HY, "m2": OUT, "m3": OUT},
        6: {"m1": OUT, "m3": IN},  # m2 missing -> incomplete
    }


def test_store_consensus_idempotent_no_duplicates():
    conn = _db()
    _seed_mini_db(conn)
    run_ids = {"m1": 11, "m2": 12, "m3": 13}
    votes = _mini_votes()
    resolved = resolve_corpus(votes)
    store_consensus(conn, "p1", votes, resolved, run_ids)
    snapshot = (
        conn.execute(
            "SELECT paper_id, prompt_id, model, run_id, vote FROM "
            "llm_consensus_votes ORDER BY paper_id, model"
        ).fetchall(),
        conn.execute(
            "SELECT paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k, "
            "consensus_label FROM llm_consensus ORDER BY paper_id"
        ).fetchall(),
    )
    # Re-store the same data: nothing may change (no duplicates, same rows).
    store_consensus(conn, "p1", votes, resolve_corpus(votes), run_ids)
    after = (
        conn.execute(
            "SELECT paper_id, prompt_id, model, run_id, vote FROM "
            "llm_consensus_votes ORDER BY paper_id, model"
        ).fetchall(),
        conn.execute(
            "SELECT paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k, "
            "consensus_label FROM llm_consensus ORDER BY paper_id"
        ).fetchall(),
    )
    assert after == snapshot
    assert len(after[0]) == 16  # 16 raw votes:
    # 4 papers x 3 raters + 2 incomplete papers x 2 raters
    assert len(after[1]) == 6  # one consensus row per paper, no duplicates
    conn.close()


def _five_rater_votes():
    """5-rater votes over 3 papers (run_ids 1-5 are the provenance)."""
    return {
        # 2 in-scope + 1 hybrid -> k = 3 -> kept (kept under both the
# amended and the historical k-rule)
        1: {"a": IN, "b": IN, "c": HY, "d": OUT, "e": OUT},
        # e missing (the paper-4973-style gap) -> n_total = 4, k NULL
        2: {"a": HY, "b": HY, "c": OUT, "d": IN},
        # 1 in-scope + 0 hybrid -> k = 1 -> out-of-scope
        3: {"a": IN, "b": OUT, "c": OUT, "d": OUT, "e": OUT},
    }


FIVE_RUN_IDS = {"a": 1, "b": 2, "c": 3, "d": 4, "e": 5}


def test_store_consensus_changed_vote_updates_in_place():
    conn = _db()
    _seed_mini_db(conn)
    votes = {
        4: {"a": IN, "b": HY, "c": HY, "d": OUT, "e": OUT},
    }  # 1 in + 2 hybrid -> k = 3 -> kept
    store_consensus(conn, "p1", votes, resolve_corpus(votes), FIVE_RUN_IDS)
    # Flip rater a to out-of-scope and rater b from hybrid to out-of-scope:
    # 0 in + 1 hybrid -> k = 1 -> out-of-scope. The row must update in
    # place, not duplicate. (Amended rule 2026-12-16: a single-vote flip
    # to k = 2 would now stay kept, so two votes flip to move the label.)
    votes[4] = {"a": OUT, "b": OUT, "c": HY, "d": OUT, "e": OUT}
    store_consensus(conn, "p1", votes, resolve_corpus(votes), FIVE_RUN_IDS)
    row = conn.execute(
        "SELECT n_in, n_hybrid, n_out, n_total, k, consensus_label FROM "
        "llm_consensus WHERE paper_id = 4 AND prompt_id = 'p1'"
    ).fetchall()
    assert len(row) == 1
    assert row[0] == (0, 1, 4, 5, 1, "out-of-scope")
    vote_row = conn.execute(
        "SELECT vote FROM llm_consensus_votes WHERE paper_id = 4 AND "
        "model = 'a' AND prompt_id = 'p1'"
    ).fetchone()
    assert vote_row[0] == OUT
    conn.close()


def test_store_consensus_incomplete_row_has_null_k():
    conn = _db()
    _seed_mini_db(conn)
    votes = _five_rater_votes()
    store_consensus(conn, "p1", votes, resolve_corpus(votes), FIVE_RUN_IDS)
    rows = conn.execute(
        "SELECT paper_id, n_in, n_hybrid, n_out, n_total, k, "
        "consensus_label FROM llm_consensus "
        "WHERE prompt_id = 'p1' ORDER BY paper_id"
    ).fetchall()
    assert rows == [
        (1, 2, 1, 2, 5, 3, "kept"),           # k = 2 + 1 = 3 (kept at any valid threshold)
        (2, 1, 2, 1, 4, None, "incomplete"),  # rater e missing; k NULL
        (3, 1, 0, 4, 5, 1, "out-of-scope"),   # k = 1
    ]
    conn.close()


def test_store_consensus_rejects_missing_run_provenance():
    conn = _db()
    _seed_mini_db(conn)
    votes = {1: {"m1": IN, "m2": HY, "m3": OUT}}
    with pytest.raises(ValueError, match="run_ids missing provenance"):
        store_consensus(
            conn, "p1", votes, resolve_corpus(votes), {"m1": 11}
        )
    with pytest.raises(ValueError, match="prompt_id must be one of"):
        store_consensus(conn, "p9", votes, resolve_corpus(votes),
                        {"m1": 11, "m2": 12, "m3": 13})
    conn.close()


def test_store_consensus_rejects_mismatched_resolved():
    conn = _db()
    _seed_mini_db(conn)
    votes = {1: {"m1": IN, "m2": HY, "m3": OUT}}
    with pytest.raises(ValueError, match="resolved has 2 rows"):
        store_consensus(
            conn, "p1", votes,
            resolve_corpus({1: votes[1], 2: {"m1": IN}}),
            {"m1": 11, "m2": 12, "m3": 13},
        )
    conn.close()


# ---------------------------------------------------------------------------
# resolve_corpus
# ---------------------------------------------------------------------------

def test_resolve_corpus_ascending_and_fields():
    votes = {
        7: {"a": IN},  # incomplete
        3: {"a": IN, "b": OUT, "c": HY, "d": OUT, "e": HY},  # k=3 kept
        5: {"a": OUT, "b": OUT, "c": OUT, "d": OUT, "e": IN},  # k=1 out
    }
    rows = resolve_corpus(votes)
    assert [row["paper_id"] for row in rows] == [3, 5, 7]
    assert rows[0] == {
        "paper_id": 3, "n_in": 1, "n_hybrid": 2, "n_out": 2,
        "n_total": 5, "k": 3, "consensus_label": "kept",
    }
    assert rows[1] == {
        "paper_id": 5, "n_in": 1, "n_hybrid": 0, "n_out": 4,
        "n_total": 5, "k": 1, "consensus_label": "out-of-scope",
    }
    assert rows[2] == {
        "paper_id": 7, "n_in": 1, "n_hybrid": 0, "n_out": 0,
        "n_total": 1, "k": None, "consensus_label": "incomplete",
    }


def test_resolve_corpus_min_kept_passthrough():
    """resolve_corpus passes min_kept through to the k-rule; the default
    is the amended MIN_KEPT = 2."""
    votes = {3: {"a": IN, "b": IN, "c": OUT, "d": OUT, "e": OUT}}  # k = 2
    # Amended default: k = 2 is kept.
    assert resolve_corpus(votes)[0]["consensus_label"] == "kept"
    # Historical threshold: k = 2 is out-of-scope.
    assert resolve_corpus(votes, min_kept=3)[0]["consensus_label"] == (
        "out-of-scope"
    )
    # Validation propagates from apply_k_rule.
    with pytest.raises(ValueError, match="min_kept must be an int in 1"):
        resolve_corpus(votes, min_kept=0)


# ---------------------------------------------------------------------------
# Fleiss' kappa (overall + per class) — audited against hand computation
# ---------------------------------------------------------------------------

def _mixed_votes():
    """The mixed fixture from the module docstring (paper 4 incomplete)."""
    return {
        1: {"m1": IN, "m2": IN, "m3": IN},
        2: {"m1": HY, "m2": HY, "m3": OUT},
        3: {"m1": IN, "m2": OUT, "m3": OUT},
        4: {"m1": IN, "m2": HY},  # m3 missing -> excluded
    }


def test_fleiss_kappa_perfect_agreement():
    votes = {
        1: {m: IN for m in MODELS_3},
        2: {m: OUT for m in MODELS_3},
        3: {m: HY for m in MODELS_3},
    }
    result = fleiss_kappa(votes, MODELS_3)
    # Perfect agreement on every paper: p = 1.0 and p_e = 1.0 (the
    # fraction 0/0), so kappa is reported as its limit, 1.0.
    assert result["kappa_overall"] == pytest.approx(1.0)
    for cls in (IN, HY, OUT):
        assert result["kappa_per_class"][cls] == pytest.approx(1.0)
    assert result["n_papers"] == 3
    assert result["n_raters"] == 3
    assert result["n_excluded_incomplete"] == 0


def test_fleiss_kappa_mixed_fixture_overall():
    """Overall kappa = 4/13, derived in the module docstring:

    per-paper terms [sum_c n_ic^2 - m] / [m (m-1)] with m = 3:
        paper 1 (I,I,I): (9-3)/6   = 1
        paper 2 (H,H,O): (4+1-3)/6 = 1/3
        paper 3 (I,O,O): (1+4-3)/6 = 1/3
        p   = (1 + 1/3 + 1/3) / 3 = 5/9
    marginals over N = 9 votes: in=4, hybrid=2, out=3
        p_e = (4/9)^2 + (2/9)^2 + (3/9)^2 = (16+4+9)/81 = 29/81
        kappa = (5/9 - 29/81) / (1 - 29/81) = (45 - 29) / (81 - 29)
              = 16/52 = 4/13
    """
    result = fleiss_kappa(_mixed_votes(), MODELS_3)
    assert result["kappa_overall"] == pytest.approx(
        float(F(4, 13)), abs=1e-12
    )


def test_fleiss_kappa_mixed_fixture_per_class():
    """Per-class binary Fleiss (categories {c, not-c}), derived here:

    in-scope:  per-paper terms (n_c^2 + (m-n_c)^2 - m) / (m (m-1)), m=3:
                 p1 (3 in, 0 not): (9 + 0 - 3)/6 = 1
                 p2 (0 in, 3 not): (0 + 9 - 3)/6 = 1
                 p3 (1 in, 2 not): (1 + 4 - 3)/6 = 1/3
                 p = (1 + 1 + 1/3)/3 = 7/9
                 marginals: in=4, not-in=5 -> p_e = (16 + 25)/81 = 41/81
                 kappa = (63 - 41)/(81 - 41) = 22/40 = 11/20
    hybrid:     p1 (0 h): (0 + 9 - 3)/6 = 1
                 p2 (2 h): (4 + 1 - 3)/6 = 1/3
                 p3 (0 h): (0 + 9 - 3)/6 = 1
                 p = (1 + 1/3 + 1)/3 = 7/9
                 marginals: hybrid=2, not-hybrid=7 -> p_e = (4 + 49)/81
                           = 53/81
                 kappa = (63 - 53)/(81 - 53) = 10/28 = 5/14
    out-of-scope: p1 (0 o): (0 + 9 - 3)/6 = 1
                 p2 (1 o): (1 + 4 - 3)/6 = 1/3
                 p3 (2 o): (4 + 1 - 3)/6 = 1/3
                 p = (1 + 1/3 + 1/3)/3 = 5/9
                 marginals: out=3, not-out=6 -> p_e = (9 + 36)/81
                           = 45/81 = 5/9
                 kappa = (45 - 45)/(81 - 45) = 0
    """
    result = fleiss_kappa(_mixed_votes(), MODELS_3)
    assert result["kappa_per_class"][IN] == pytest.approx(float(F(11, 20)),
                                                          abs=1e-12)
    assert result["kappa_per_class"][HY] == pytest.approx(float(F(5, 14)),
                                                          abs=1e-12)
    assert result["kappa_per_class"][OUT] == pytest.approx(0.0, abs=1e-12)


def test_fleiss_kappa_excludes_incomplete_papers():
    """n_excluded_incomplete counts papers missing any panel rater.

    The mixed fixture has 4 papers. Panel {m1, m2}: every paper carries
    both votes -> 4 complete, 0 excluded. Panel {m1, m3}: paper 4 lacks
    m3 -> 3 complete, 1 excluded. A panel containing a model that
    voted on no paper leaves nothing complete -> ValueError.
    """
    votes = _mixed_votes()
    with pytest.raises(ValueError, match="no complete papers"):
        fleiss_kappa(votes, ["m4"])  # m4 voted on no paper
    result_m2 = fleiss_kappa(votes, ["m1", "m2"])
    assert result_m2["n_papers"] == 4
    assert result_m2["n_excluded_incomplete"] == 0
    result_m3 = fleiss_kappa(votes, ["m1", "m3"])
    assert result_m3["n_papers"] == 3
    assert result_m3["n_excluded_incomplete"] == 1


# ---------------------------------------------------------------------------
# Krippendorff's alpha (nominal) — audited against the coincidence matrix
# ---------------------------------------------------------------------------

def test_krippendorff_alpha_perfect_agreement():
    votes = {
        1: {m: IN for m in MODELS_3},
        2: {m: OUT for m in MODELS_3},
        3: {m: HY for m in MODELS_3},
    }
    assert krippendorff_alpha(votes, MODELS_3) == pytest.approx(1.0)


def test_krippendorff_alpha_mixed_fixture():
    """Nominal alpha = 5/13 via the coincidence matrix (module docstring):

    Each unit has m_u = 3 raters, so each ordered pair (i, i') of
    distinct raters contributes weight 1/(m_u - 1) = 1/2:
        paper 1 (I,I,I): 6 ordered (I,I) pairs -> o_II = 6 * 1/2 = 3
        paper 2 (H,H,O): 2 (H,H) -> o_HH = 1; 2 (H,O) -> o_HO = 1;
                         2 (O,H) -> o_OH = 1
        paper 3 (I,O,O): 2 (I,O) -> o_IO = 1; 2 (O,I) -> o_OI = 1;
                         2 (O,O) -> o_OO = 1
    n = 3 + 1 + 1 + 1 + 1 + 1 + 1 = 9 pairable values
    marginals: n_I = 4, n_H = 2, n_O = 3
    D_o = o_IO + o_OI + o_HO + o_OH = 4
    D_e = (n^2 - (n_I^2 + n_H^2 + n_O^2)) / (n - 1)
        = (81 - (16 + 4 + 9)) / 8 = 52/8 = 13/2
    alpha = 1 - D_o / D_e = 1 - 4/(13/2) = 1 - 8/13 = 5/13
    """
    votes = _mixed_votes()  # paper 4 (I,H, missing m3) is excluded
    assert krippendorff_alpha(votes, MODELS_3) == pytest.approx(
        float(F(5, 13)), abs=1e-12
    )


def test_krippendorff_alpha_incomplete_paper_excluded():
    """{m1, m2} on the mixed fixture (2 raters, weight 1/(2-1) = 1):

    Every paper carries both votes, so all 4 units are pairable:
        paper 1 (I,I): o_II = 2
        paper 2 (H,H): o_HH = 2
        paper 3 (I,O): o_IO = 1, o_OI = 1
        paper 4 (I,H): o_IH = 1, o_HI = 1
    n = 8; marginals I=4, H=3, O=1
    D_o = 4; D_e = (64 - (16 + 9 + 1)) / 7 = 38/7
    alpha = 1 - 4/(38/7) = 1 - 28/38 = 5/19
    """
    votes = _mixed_votes()
    assert krippendorff_alpha(votes, ["m1", "m2"]) == pytest.approx(
        float(F(5, 19)), abs=1e-12
    )


def test_krippendorff_alpha_rejects_no_complete_papers():
    with pytest.raises(ValueError, match="no complete papers"):
        krippendorff_alpha(_mixed_votes(), ["no-such-model"])
    with pytest.raises(ValueError, match="at least 2 raters"):
        krippendorff_alpha(_mixed_votes(), ["m1"])


# ---------------------------------------------------------------------------
# Pairwise 3x3 confusion matrices — exact cells by inspection
# ---------------------------------------------------------------------------

def _confusion_votes():
    return {
        1: {"m1": IN, "m2": HY, "m3": OUT},
        2: {"m1": IN, "m2": HY, "m3": HY},
        3: {"m1": OUT, "m2": HY, "m3": OUT},
        4: {"m1": IN, "m2": OUT},  # m3 missing -> excluded from statistics
    }


def test_pairwise_confusion_exact_cells_and_agreement():
    """Exact 3x3 cells by inspection (3 complete papers, paper 4 excluded):

    paper 1: (I, H, O)   paper 2: (I, H, H)   paper 3: (O, H, O)
    (m1,m2): (I,H) x2, (O,H) x1          -> agreement 0/3
    (m1,m3): (I,O) x1, (I,H) x1, (O,O) x1 -> agreement 1/3
    (m2,m3): (H,O) x2, (H,H) x1          -> agreement 1/3
    """
    result = pairwise_confusion(_confusion_votes(), MODELS_3)
    assert result["n_pairs"] == 3
    assert result["n_papers"] == 3  # paper 4 (incomplete) excluded
    assert result["matrix"] == {
        ("m1", "m2"): {(IN, HY): 2, (OUT, HY): 1},
        ("m1", "m3"): {(IN, OUT): 1, (IN, HY): 1, (OUT, OUT): 1},
        ("m2", "m3"): {(HY, OUT): 2, (HY, HY): 1},
    }
    assert result["agreement"] == {
        ("m1", "m2"): 0.0,
        ("m1", "m3"): pytest.approx(1 / 3),
        ("m2", "m3"): pytest.approx(1 / 3),
    }


def test_pairwise_confusion_perfect_agreement():
    votes = {
        1: {m: IN for m in MODELS_3},
        2: {m: OUT for m in MODELS_3},
    }
    result = pairwise_confusion(votes, MODELS_3)
    assert result["n_pairs"] == 3
    assert result["n_papers"] == 2
    for pair, cells in result["matrix"].items():
        assert sum(cells.values()) == 2
        # Each pair agrees on both papers: the only non-zero cell is
        # the (vote, vote) diagonal cell.
        assert all(va == vb for (va, vb) in cells)
    assert all(result["agreement"][pair] == 1.0
               for pair in result["agreement"])


def test_pairwise_confusion_rejects_no_complete_papers():
    with pytest.raises(ValueError, match="no complete papers"):
        pairwise_confusion(_confusion_votes(), ["no-such-model"])


# ---------------------------------------------------------------------------
# Designated prompt constant
# ---------------------------------------------------------------------------

def test_designated_prompt_constant():
    # p1 is the user-directed (2026-12-14) recommended designated prompt;
    # all five prompts p1-p5 are computed for comparison.
    assert DESIGNATED_PROMPT == "p1"
    assert DESIGNATED_PROMPT in DESIGNATED_PROMPTS
    assert tuple(DESIGNATED_PROMPTS) == ("p1", "p2", "p3", "p4", "p5")


# ---------------------------------------------------------------------------
# Hypothesis-testing + effect-size statistics (hand-rolled, stdlib only)
# ---------------------------------------------------------------------------

class TestStatisticsFunctions:
    """Audits the five hypothesis-testing / effect-size helpers against
    values derived by hand in each test body (stdlib math only)."""

    # --- mcnemar -----------------------------------------------------------

    def test_mcnemar_exact_case(self):
        # m = n10 + n01 = 12; p_exact = 2*(C(12,0)+C(12,1)+C(12,2))/2^12
        #                            = 2*(1+12+66)/4096 = 158/4096
        result = mcnemar(4980, 2, 10, 10)
        assert result["n10"] == 2
        assert result["n01"] == 10
        assert result["n_discordant"] == 12
        assert result["method"] == "exact"
        assert result["p_exact"] == 158 / 4096 == 0.03857421875
        # p_chi2_cc = (|2 - 10| - 1)^2 / 12 = 49/12
        assert abs(result["p_chi2_cc"] - 49 / 12) < 1e-12

    def test_mcnemar_symmetry_in_swapped_discordants(self):
        # Swapping the two discordant cells must not change p_exact
        # (the binomial tail is symmetric in min(n10, n01)).
        a = mcnemar(4980, 2, 10, 10)
        b = mcnemar(4980, 10, 2, 10)
        assert a["p_exact"] == b["p_exact"]
        assert a["n_discordant"] == b["n_discordant"]

    def test_mcnemar_zero_discordant_is_non_informative(self):
        # m == 0 -> no discordant pairs; the test is non-informative, so
        # both statistics are reported as 1.0.
        result = mcnemar(5, 0, 0, 3)
        assert result["n_discordant"] == 0
        assert result["p_exact"] == 1.0
        assert result["p_chi2_cc"] == 1.0

    def test_mcnemar_rejects_negative_cell(self):
        with pytest.raises(ValueError, match="n10 must be a non-negative int"):
            mcnemar(4980, -1, 10, 10)
        with pytest.raises(ValueError, match="n11 must be a non-negative int"):
            mcnemar(4980, 2, 10, -1)

    # --- fisher_exact ------------------------------------------------------

    def test_fisher_exact_two_sided_case(self):
        # Table [[2,1],[1,10]]: n1 = 3, n2 = 11, K1 = 3, N = 14.
        # P(x) = C(3,x)*C(11,3-x)/C(14,3), C(14,3) = 364:
        #   P(0) = 165/364, P(1) = 165/364, P(2) = 33/364, P(3) = 1/364
        # observed x = 2 -> tail {x: P(x) <= P(2)} = {2, 3}
        #   p = (33 + 1)/364 = 17/182
        result = fisher_exact(2, 1, 1, 10)
        assert result["table"] == [[2, 1], [1, 10]]
        assert abs(result["p_value"] - 17 / 182) < 1e-9
        assert result["odds_ratio"] == 20.0  # 2*10/(1*1)

    def test_fisher_exact_zero_cell_infinite_odds(self):
        # Table [[1,0],[1,10]]: a zero cell -> infinite odds ratio; the
        # p-value stays finite and strictly inside (0, 1).
        result = fisher_exact(1, 0, 1, 10)
        assert result["odds_ratio"] == math.inf
        assert math.isfinite(result["p_value"])
        assert 0.0 < result["p_value"] < 1.0

    def test_fisher_exact_rejects_degenerate_margins(self):
        # A zero column margin (a + c = 0) makes the test undefined.
        with pytest.raises(ValueError, match="row sums and both column sums"):
            fisher_exact(0, 3, 0, 7)
        # A zero row margin (a + b = 0) makes the test undefined.
        with pytest.raises(ValueError, match="row sums and both column sums"):
            fisher_exact(0, 0, 4, 6)
        # A negative cell is rejected before the margin check.
        with pytest.raises(ValueError, match="c must be a non-negative int"):
            fisher_exact(2, 1, -1, 10)

    # --- mann_whitney_u ----------------------------------------------------

    def test_mann_whitney_u_no_ties(self):
        # sample_a = [1,2,3], sample_b = [4,5,6]; no ties. n1 = n2 = 3,
        # n = 6; ranks 1..6. R_a = 1+2+3 = 6, U_a = 6 - 3*4/2 = 0.
        # R_b = 4+5+6 = 15, U_b = 15 - 3*4/2 = 9. U = min(0, 9) = 0.
        # mu = 3*3/2 = 4.5; T = 0; sigma = sqrt(3*3/12 * (7 - 0))
        #           = sqrt(21/4) = sqrt(21)/2 = sqrt(5.25).
        # z = (0 - 4.5 + 0.5)/sigma = -4/sigma = -8/sqrt(21).
        # p = 2*(1 - Phi(|z|)) = 1 - erf(8/sqrt(42)).
        # r = 1 - 2*0/(3*3) = 1.0.
        # (The spec's illustrative -1.7457430111 / 0.0808077168 are
        # hand-rounded and inconsistent with the formula at 1e-9; the
        # exact pins below are what the locked formula produces.)
        result = mann_whitney_u([1.0, 2.0, 3.0], [4.0, 5.0, 6.0])
        assert result["n_a"] == 3 and result["n_b"] == 3
        assert result["u"] == 0.0
        assert abs(result["z"] - (-8.0 / math.sqrt(21.0))) < 1e-9
        assert abs(result["p_value"]
                   - (1.0 - math.erf(8.0 / math.sqrt(42.0)))) < 1e-9
        assert result["rank_biserial_r"] == 1.0

    def test_mann_whitney_u_ties(self):
        # sample_a = [1,2,2,3], sample_b = [2,2,4]; n1 = 4, n2 = 3, n = 7.
        # Pooled: 1,2,2,2,2,3,4. The four 2's occupy positions 2-5, so
        # their average rank is (2+3+4+5)/4 = 3.5.
        #   R_a = 1 + 3.5 + 3.5 + 6 = 14  (sample_a = [1,2,2,3])
        #   U_a = 14 - 4*5/2 = 4;  R_b = 3.5 + 3.5 + 7 = 14
        #   U_b = 14 - 3*4/2 = 8;  U = min(4, 8) = 4.0
        # Tie groups: value 2 (t = 4) -> 4^3 - 4 = 60; others t = 1 -> 0.
        #   sigma = sqrt(4*3/12 * (8 - 60/(7*6))) = sqrt(8 - 10/7)
        #           = sqrt(46/7)
        #   mu = 4*3/2 = 6.0
        #   z = (4 - 6 + 0.5)/sigma = -1.5/sqrt(46/7)
        #   p = 2*(1 - Phi(|z|))
        #   r = 1 - 2*4/(4*3) = 1 - 8/12 = 1/3
        result = mann_whitney_u([1.0, 2.0, 2.0, 3.0], [2.0, 2.0, 4.0])
        assert result["n_a"] == 4 and result["n_b"] == 3
        assert result["u"] == 4.0
        assert abs(result["z"] - (-1.5 / math.sqrt(46.0 / 7.0))) < 1e-9
        z_exact = -1.5 / math.sqrt(46.0 / 7.0)
        assert abs(result["p_value"]
                   - 2.0 * (1.0 - 0.5 * (1.0 + math.erf(abs(z_exact) / math.sqrt(2.0))))) < 1e-9
        assert abs(result["rank_biserial_r"] - 1.0 / 3.0) < 1e-9

    def test_mann_whitney_u_empty_sample_raises(self):
        with pytest.raises(ValueError, match="sample_a must be non-empty"):
            mann_whitney_u([], [1.0, 2.0])
        with pytest.raises(ValueError, match="sample_b must be non-empty"):
            mann_whitney_u([1.0, 2.0], [])

    # --- holm_bonferroni ---------------------------------------------------

    def test_holm_bonferroni_adjusted_and_significant(self):
        # Sorted ascending: 0.001, 0.008, 0.039, 0.041, 0.9 (n = 5). The
        # multiplier for the (j+1)-th smallest is (n - j), and the running
        # maximum over the ordered list enforces monotonicity:
        #   j=0: (5)*0.001 = 0.005  running = 0.005
        #   j=1: (4)*0.008 = 0.032  running = 0.032
        #   j=2: (3)*0.039 = 0.117  running = 0.117
        #   j=3: (2)*0.041 = 0.082  running = max(0.117, 0.082) = 0.117
        #   j=4: (1)*0.9   = 0.9    running = max(0.117, 0.9) = 0.9
        # Adjusted (back in the original order, already ascending):
        #   [0.005, 0.032, 0.117, 0.117, 0.9]
        # significant (<= 0.05): [True, True, False, False, False]
        labels = ["a", "b", "c", "d", "e"]
        result = holm_bonferroni([0.001, 0.008, 0.039, 0.041, 0.9], labels)
        adjusted = [entry["p_adjusted"] for entry in result]
        expected = [0.005, 0.032, 0.117, 0.117, 0.9]
        for got, want in zip(adjusted, expected):
            assert abs(got - want) < 1e-12
        assert [entry["significant"] for entry in result] == [
            True, True, False, False, False
        ]
        assert [entry["label"] for entry in result] == labels
        assert [entry["p_raw"] for entry in result] == [
            0.001, 0.008, 0.039, 0.041, 0.9
        ]

    def test_holm_bonferroni_monotone_non_decreasing(self):
        # Elementwise monotonicity: extending the list with a larger
        # p-value must not decrease any earlier adjusted p (the running
        # maximum only moves up when the tail grows, never down).
        short = holm_bonferroni([0.001, 0.008, 0.039, 0.041])
        long = holm_bonferroni([0.001, 0.008, 0.039, 0.041, 0.9])
        short_adj = [e["p_adjusted"] for e in short]
        long_adj = [e["p_adjusted"] for e in long]
        for i in range(len(short_adj)):
            assert long_adj[i] >= short_adj[i] - 1e-12
        # Within one call the adjusted values are non-decreasing in the
        # ascending-p order.
        ordered = sorted(e["p_adjusted"] for e in long)
        for lower, higher in zip(ordered, ordered[1:]):
            assert higher >= lower - 1e-12

    def test_holm_bonferroni_defaults_to_index_labels(self):
        result = holm_bonferroni([0.03, 0.04])
        assert [entry["label"] for entry in result] == ["0", "1"]
        # n = 2: 2*0.03 = 0.06, then max(0.06, 1*0.04 = 0.04) = 0.06.
        assert abs(result[0]["p_adjusted"] - 0.06) < 1e-12
        assert abs(result[1]["p_adjusted"] - 0.06) < 1e-12

    def test_holm_bonferroni_rejects_mismatched_labels(self):
        with pytest.raises(ValueError, match="same length as p_values"):
            holm_bonferroni([0.01, 0.02], ["a"])

    # --- shannon_entropy ---------------------------------------------------

    def test_shannon_entropy_uniform_three_categories(self):
        # 3 equally-populated categories -> log2(3) bits.
        counts = {"in-scope": 1, "out-of-scope": 1, "hybrid": 1}
        assert abs(shannon_entropy(counts) - math.log2(3)) < 1e-12

    def test_shannon_entropy_single_category_is_zero(self):
        assert shannon_entropy({"a": 5}) == 0.0

    def test_shannon_entropy_zero_count_categories_ignored(self):
        # A zero-count category contributes nothing (0 * log(0) = 0).
        # {'a': 3, 'b': 0, 'c': 1} has N = 4 ->
        #   -3/4*log2(3/4) - 1/4*log2(1/4) = 3/4*log2(4/3) + 1/2
        expected = 0.75 * math.log2(4.0 / 3.0) + 0.5
        assert abs(shannon_entropy({"a": 3, "b": 0, "c": 1}) - expected) < 1e-12

    def test_shannon_entropy_rejects_empty_and_zero_total(self):
        with pytest.raises(ValueError, match="counts must be a non-empty dict"):
            shannon_entropy({})
        with pytest.raises(ValueError, match="positive total"):
            shannon_entropy({"a": 0, "b": 0})


# ---------------------------------------------------------------------------
# Clopper-Pearson exact binomial CI + Cohen's kappa + screening errors
# ---------------------------------------------------------------------------

def test_exact_binomial_ci_published_reference():
    # binom.test(10, 100) 95% CI. The task brief cites (0.052276,
    # 0.162306) as the R reference, but that pair is NOT the
    # Clopper-Pearson interval: at p = 0.052276 the lower-bound equation
    # P(X >= 10 | n=100, p) = 0.036558 (not 0.025), and at p = 0.162306
    # the upper-bound equation P(X <= 10 | n=100, p) = 0.053860 (not
    # 0.025). The defining tail equations are instead satisfied (to <
    # 1e-12) by the values below, which two independent algorithms
    # (log-space binomial-tail bisection and the regularized incomplete
    # beta continued fraction) agree on to ~5e-16:
    #   L: P(X >= 10 | n=100, p=L) = 0.025  ->  L = 0.0490046892214866
    #   U: P(X <= 10 | n=100, p=U) = 0.025  ->  U = 0.1762225977400216
    lower, upper = exact_binomial_ci(10, 100)
    assert lower == pytest.approx(0.0490046892214866, abs=1e-9)
    assert upper == pytest.approx(0.1762225977400216, abs=1e-9)
    # The endpoints satisfy the defining two-tail equations exactly.
    from math import comb
    pmf = lambda p: comb(100, 10) * p ** 10 * (1 - p) ** 90
    survival = sum(comb(100, i) * lower ** i * (1 - lower) ** (100 - i)
                   for i in range(10, 101))
    cdf = sum(comb(100, i) * upper ** i * (1 - upper) ** (100 - i)
              for i in range(0, 11))
    assert survival == pytest.approx(0.025, abs=1e-12)
    assert cdf == pytest.approx(0.025, abs=1e-12)


def test_exact_binomial_ci_closed_forms():
    # k = 0: L = 0.0, U = 1 - (alpha/2) ** (1/n); alpha/2 = 0.025, n = 10.
    lower, upper = exact_binomial_ci(0, 10)
    assert lower == 0.0
    assert upper == pytest.approx(1.0 - 0.025 ** 0.1, abs=1e-12)
    # k = n: L = (alpha/2) ** (1/n), U = 1.0.
    lower, upper = exact_binomial_ci(10, 10)
    assert lower == pytest.approx(0.025 ** 0.1, abs=1e-12)
    assert upper == 1.0


def test_exact_binomial_ci_complement_symmetry():
    # ci(k, n) = (L, U)  <=>  ci(n - k, n) = (L', U') with
    #   L = 1 - U'   and   U = 1 - L'
    # (reflecting p -> 1 - p and counting successes -> failures).
    for k in range(0, 31):
        l1, u1 = exact_binomial_ci(k, 30)
        l2, u2 = exact_binomial_ci(30 - k, 30)
        assert l1 == pytest.approx(1.0 - u2, abs=1e-9)
        assert u1 == pytest.approx(1.0 - l2, abs=1e-9)


def test_exact_binomial_ci_monotone_in_k():
    # For fixed n, L(k) and U(k) are each non-decreasing in k.
    n = 50
    lowers, uppers = [], []
    for k in range(0, n + 1):
        lower, upper = exact_binomial_ci(k, n)
        lowers.append(lower)
        uppers.append(upper)
    for a, b in zip(lowers, lowers[1:]):
        assert b >= a - 1e-12
    for a, b in zip(uppers, uppers[1:]):
        assert b >= a - 1e-12


def test_exact_binomial_ci_validation():
    with pytest.raises(ValueError, match="k must be a non-negative int"):
        exact_binomial_ci(-1, 10)
    with pytest.raises(ValueError, match="k must be <= n"):
        exact_binomial_ci(11, 10)
    with pytest.raises(ValueError, match="confidence must be in"):
        exact_binomial_ci(5, 10, confidence=0.0)
    with pytest.raises(ValueError, match="confidence must be in"):
        exact_binomial_ci(5, 10, confidence=1.0)
    with pytest.raises(ValueError, match="confidence must be in"):
        exact_binomial_ci(5, 10, confidence=1.5)
    with pytest.raises(ValueError, match="k must be a non-negative int"):
        exact_binomial_ci(True, 10)  # bool rejected
    with pytest.raises(ValueError, match="n must be a non-negative int"):
        exact_binomial_ci(5, True)  # bool rejected


def test_cohens_kappa_hand_computed():
    # 2-class, 20 units.
    # A = ['1']*15 + ['2']*5  (positions 1-15 are '1', 16-20 are '2')
    # B = ['1']*13 + ['2']*7  (positions 1-13 are '1', 14-20 are '2')
    # Agreement: positions 1-13 (both '1') = 13, positions 16-20 (both '2')
    # = 5, positions 14-15 (A='1', B='2') mismatch -> 13 + 5 = 18.
    # p_o = 18/20 = 9/10.
    # p_e = (15*13 + 5*7) / 20^2 = (195 + 35)/400 = 230/400 = 23/40.
    # kappa = (9/10 - 23/40) / (1 - 23/40) = (36/40 - 23/40)/(17/40)
    #       = (13/40)/(17/40) = 13/17.
    a = ["1"] * 15 + ["2"] * 5
    b = ["1"] * 13 + ["2"] * 7
    assert a.count("1") == 15 and b.count("1") == 13
    assert sum(x == y for x, y in zip(a, b)) == 18  # 13 leading 1s + 5 trailing 2s
    assert cohens_kappa(a, b) == pytest.approx(float(F(13, 17)), abs=1e-12)

    # 3-class, 15 units. A = [1,1,1,1, 2,2,2,2, 3,3,3,3, 1,2,3]
    # B = [1,1,1,2, 1,2,2,2, 3,3,3,3, 2,3,1]
    # Agreement: 10 of 15 agree (positions 1-3, 6-12) -> p_o = 10/15 = 2/3.
    # marginals A: {1:5, 2:5, 3:5}; B: {1:5, 2:5, 3:5}.
    # p_e = (5*5 + 5*5 + 5*5) / 15^2 = 75/225 = 1/3.
    # kappa = (2/3 - 1/3) / (1 - 1/3) = (1/3)/(2/3) = 1/2.
    a3 = ["1", "1", "1", "1", "2", "2", "2", "2", "3", "3", "3", "3", "1", "2", "3"]
    b3 = ["1", "1", "1", "2", "1", "2", "2", "2", "3", "3", "3", "3", "2", "3", "1"]
    assert sum(x == y for x, y in zip(a3, b3)) == 10
    assert cohens_kappa(a3, b3) == pytest.approx(float(F(1, 2)), abs=1e-12)

    # Perfect agreement everywhere -> p_o = p_e = 1.0 (the 0/0 limit) -> 1.0.
    same = ["in-scope", "hybrid", "out-of-scope"] * 2
    assert cohens_kappa(same, same) == 1.0


def test_cohens_kappa_validation():
    with pytest.raises(ValueError, match="labels_a must be non-empty"):
        cohens_kappa([], ["a"])
    with pytest.raises(ValueError, match="labels_b must be non-empty"):
        cohens_kappa(["a"], [])
    with pytest.raises(ValueError, match="equal lengths"):
        cohens_kappa(["a", "b"], ["a"])


def test_screening_errors_hand_computed():
    # 10 decisions/labels -> confusion (tp=3, fp=2, fn=1, tn=4).
    # kept = {in-scope, hybrid}; out = {out-of-scope}.
    #  tp x3: (IN,IN) (HY,IN) (IN,HY)
    #  fp x2: (IN,OUT) (HY,OUT)   [actor kept, ref out]
    #  fn x1: (OUT,IN)             [actor out,  ref kept]
    #  tn x4: (OUT,OUT) x4
    decisions = [IN, HY, IN, IN, HY, OUT, OUT, OUT, OUT, OUT]
    labels    = [IN, IN, HY, OUT, OUT, IN, OUT, OUT, OUT, OUT]
    result = screening_errors(decisions, labels)
    assert result["n"] == 10
    assert result["tp"] == 3
    assert result["fp"] == 2
    assert result["fn"] == 1
    assert result["tn"] == 4
    assert result["n_false_inclusion"] == 2   # = fp
    assert result["n_false_exclusion"] == 1   # = fn
    # error_rate = (fp + fn) / n = 3/10 = 0.3
    assert result["error_rate"] == pytest.approx(0.3, abs=1e-12)
    # recall = tp/(tp+fn) = 3/4; precision = tp/(tp+fp) = 3/5
    # specificity = tn/(tn+fp) = 4/6 = 2/3; npv = tn/(tn+fn) = 4/5
    assert result["recall"] == pytest.approx(float(F(3, 4)), abs=1e-12)
    assert result["precision"] == pytest.approx(float(F(3, 5)), abs=1e-12)
    assert result["specificity"] == pytest.approx(float(F(2, 3)), abs=1e-12)
    assert result["npv"] == pytest.approx(float(F(4, 5)), abs=1e-12)
    # error_rate_ci = exact_binomial_ci(fp+fn, n) = exact_binomial_ci(3, 10).
    ci = result["error_rate_ci"]
    assert ci == exact_binomial_ci(3, 10)
    assert ci[0] == pytest.approx(0.0667395111777, abs=1e-9)
    assert ci[1] == pytest.approx(0.6524528500600, abs=1e-9)

    # Zero-denominator convention (eval_store.py:423-424, 469-470): an
    # actor that keeps nothing -> tp = fp = 0 -> precision = 0/0 -> 0.0
    # (no crash).
    keep_nothing = [OUT] * 10
    refs = [IN, IN, IN, IN, IN, IN, IN, IN, IN, IN]
    z = screening_errors(keep_nothing, refs)
    assert z["tp"] == 0 and z["fp"] == 0 and z["fn"] == 10 and z["tn"] == 0
    assert z["precision"] == 0.0
    assert z["recall"] == 0.0


def test_screening_errors_validation():
    with pytest.raises(ValueError, match="decisions must be non-empty"):
        screening_errors([], [IN])
    with pytest.raises(ValueError, match="labels must be non-empty"):
        screening_errors([IN], [])
    with pytest.raises(ValueError, match="equal lengths"):
        screening_errors([IN, IN], [IN])
    with pytest.raises(ValueError, match="invalid decision"):
        screening_errors(["bogus"], [IN])
    with pytest.raises(ValueError, match="invalid label"):
        screening_errors([IN], ["bogus"])

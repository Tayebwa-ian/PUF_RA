"""Tests for scripts/draw_review_sample (RQ0 stratified draw, TASK-035 S9b2).

Builds small synthetic in-memory databases (papers, eval_runs + evals for
the 5 raters at p1, llm_consensus rows at p1 with the locked amended k-tally,
ground_truth_consensus with a controlled gold subset) and exercises the pure
functions: stratum membership under the AMENDED k-rule (kept <=> k >= 2,
boundary_k1 <=> k = 1, out_of_scope <=> k = 0), gold disjointness,
determinism, nestability, and the hard-fail invariants. No network, no
results.db.
"""

from __future__ import annotations

import csv
import io
import sqlite3
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.draw_review_sample import (  # noqa: E402
    GOLD_CLASS_COUNTS,
    GOLD_SIZE_EXPECTED,
    P1_EXPECTED_COMPLETE,
    P1_EXPECTED_K_TALLY,
    POOL_TOTAL_EXPECTED,
    STRATUM_BOUNDARY,
    STRATUM_KEPT,
    STRATUM_OUT,
    build_manifest,
    compute_pools,
    render_blinded_csv,
    verify_gold_in_corpus,
    verify_gold_integrity,
    verify_p1_consensus,
)
from src.consensus import CONSENSUS_RATERS  # noqa: E402
from src.db_schema import (  # noqa: E402
    CREATE_LLM_CONSENSUS,
    CREATE_LLM_CONSENSUS_VOTES,
    apply_migrations,
    create_schema,
)


# ---------------------------------------------------------------------------
# Synthetic DB builders
# ---------------------------------------------------------------------------

def _k_rule(votes: list[str]) -> tuple[int, int, int, int, str]:
    """(n_in, n_hybrid, n_out, n_total, (k, label)) for 5 or fewer votes.

    The label follows the AMENDED k-rule (kept <=> k >= 2); the draw logic
    reads k directly and never the label, but the stored label must satisfy
    the ``llm_consensus`` CHECK.
    """
    n_in = votes.count("in-scope")
    n_hybrid = votes.count("hybrid")
    n_out = votes.count("out-of-scope")
    n_total = len(votes)
    k = n_in + n_hybrid
    if n_total != 5:
        return n_in, n_hybrid, n_out, n_total, "incomplete"
    label = "kept" if k >= 2 else "out-of-scope"
    return n_in, n_hybrid, n_out, n_total, label


def _votes_for_split(n_in: int, n_hybrid: int) -> list[str]:
    return (
        ["in-scope"] * n_in
        + ["hybrid"] * n_hybrid
        + ["out-of-scope"] * (5 - n_in - n_hybrid)
    )


def _insert_paper(
    conn: sqlite3.Connection,
    pid: int,
    title: str | None = None,
    abstract: str | None = None,
) -> None:
    conn.execute(
        "INSERT INTO papers (id, title, authors, year, abstract, "
        "publication_title) VALUES (?, ?, ?, ?, ?, ?)",
        (
            pid,
            title if title is not None else f"Paper {pid}",
            "A. Author",
            2020,
            abstract if abstract is not None else f"Abstract {pid}",
            "J. PUF",
        ),
    )


def _insert_rater_run(conn: sqlite3.Connection, model: str) -> int:
    conn.execute(
        "INSERT INTO eval_runs (method, model, model_version, prompt_id, "
        "temperature, run_index) VALUES (?, ?, ?, ?, ?, ?)",
        ("llm", model, "test", "p1", 0.0, 1),
    )
    return conn.execute("SELECT id FROM eval_runs ORDER BY id DESC").fetchone()[0]


def _add_consensus(
    conn: sqlite3.Connection,
    pid: int,
    votes: list[str],
    prompt_id: str = "p1",
    run_ids: dict[str, int] | None = None,
) -> None:
    """Insert the llm_consensus row (and vote rows) for one paper's split."""
    n_in, n_hybrid, n_out, n_total, label = _k_rule(votes)
    k = n_in + n_hybrid if n_total == 5 else None
    conn.execute(
        "INSERT INTO llm_consensus (paper_id, prompt_id, n_in, n_hybrid, "
        "n_out, n_total, k, consensus_label) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (pid, prompt_id, n_in, n_hybrid, n_out, n_total, k, label),
    )
    if run_ids is not None:
        for model, vote in zip(CONSENSUS_RATERS, votes):
            conn.execute(
                "INSERT INTO llm_consensus_votes (paper_id, prompt_id, model, "
                "run_id, vote) VALUES (?, ?, ?, ?, ?)",
                (pid, prompt_id, model, run_ids[model], vote),
            )


def _consensus_db() -> sqlite3.Connection:
    """Fully-migrated in-memory DB with empty v9 consensus tables."""
    conn = sqlite3.connect(":memory:")
    create_schema(conn)
    apply_migrations(conn)
    # v11 tables already created by create_schema; the v9 statements are a
    # no-op guard so the builder documents which tables it depends on.
    conn.execute(CREATE_LLM_CONSENSUS_VOTES)
    conn.execute(CREATE_LLM_CONSENSUS)
    return conn


def _fill_consensus_tables(
    conn: sqlite3.Connection, splits: list[tuple[int, int, int]]
) -> dict[str, int]:
    """Seed papers + 5 rater runs + p1 votes/consensus for (pid, n_in, n_hybrid)."""
    run_ids = {model: _insert_rater_run(conn, model) for model in CONSENSUS_RATERS}
    for pid, n_in, n_hybrid in splits:
        _insert_paper(conn, pid)
        _add_consensus(
            conn, pid, _votes_for_split(n_in, n_hybrid),
            prompt_id="p1", run_ids=run_ids,
        )
    conn.commit()
    return run_ids


def _fill_gold(conn: sqlite3.Connection, gold_specs: dict[int, str]) -> None:
    for pid, label in gold_specs.items():
        # The paper may already exist (corpus fill ran first); insert only
        # when missing so gold can be layered over the locked-tally corpus.
        exists = conn.execute(
            "SELECT 1 FROM papers WHERE id = ?", (pid,)
        ).fetchone()
        if exists is None:
            _insert_paper(conn, pid)
        conn.execute(
            "INSERT INTO ground_truth_consensus (paper_id, consensus_label, "
            "n_annotators, n_agree) VALUES (?, ?, 2, 2)",
            (pid, label),
        )
    conn.commit()


def _splits_for_locked_tally() -> list[tuple[int, int, int]]:
    """Corpus splits (pid, n_in, n_hybrid) reproducing the locked p1 tally.

    k = 0: 4808, k = 1: 116, k = 2: 17, k = 3: 6, k = 4: 7, k = 5: 38
    (4992 complete rows; k = n_in + n_hybrid with n_in = 0).
    """
    splits: list[tuple[int, int, int]] = []
    pid = 1
    for k in range(0, 6):
        for _ in range(P1_EXPECTED_K_TALLY[f"k{k}"]):
            splits.append((pid, 0, k))
            pid += 1
    assert pid - 1 == P1_EXPECTED_COMPLETE
    return splits


def _locked_tally_db(gold_specs: dict[int, str] | None = None) -> sqlite3.Connection:
    """In-memory DB with the full locked p1 tally and an optional gold subset.

    Gold papers are a subset of the corpus (their consensus rows count toward
    the locked tally); the default places gold across all three amended strata,
    mirroring the real DB's gold overlap: 27 kept (k >= 2), 1 boundary_k1
    (k = 1), 22 out_of_scope (k = 0) = 50.
    """
    conn = _consensus_db()
    if gold_specs is None:
        # pid ranges (see _splits_for_locked_tally): k=0 pids 1..4808,
        # k=1 pids 4809..4924, k>=2 pids 4925..4992 (kept under the amended
        # rule). Gold: 27 kept (last 27 kept pids 4966..4992), 1 boundary_k1
        # (pid 4809), 22 out_of_scope (first 22 out pids 1..22).
        gold_specs = {}
        for i in range(27):
            pid = 4966 + i  # 27 gold in the kept stratum (k >= 2)
            gold_specs[pid] = "in-scope" if i < 16 else "hybrid"
        gold_specs[4809] = "hybrid"  # 1 gold in the boundary_k1 stratum (k = 1)
        for i in range(22):
            pid = 1 + i  # first 22 out pids (k = 0)
            gold_specs[pid] = "out-of-scope" if i < 19 else "hybrid"
        assert len(gold_specs) == GOLD_SIZE_EXPECTED
        assert sum(1 for v in gold_specs.values() if v == "in-scope") == 16
        assert sum(1 for v in gold_specs.values() if v == "hybrid") == 15
        assert sum(1 for v in gold_specs.values() if v == "out-of-scope") == 19
    _fill_consensus_tables(conn, _splits_for_locked_tally())
    _fill_gold(conn, gold_specs)
    return conn


# ---------------------------------------------------------------------------
# Invariant verification functions
# ---------------------------------------------------------------------------

def test_verify_gold_integrity_passes_on_valid_gold():
    conn = _locked_tally_db()
    dist = verify_gold_integrity(conn)
    assert dist == GOLD_CLASS_COUNTS
    conn.close()


def test_verify_gold_integrity_fails_on_wrong_class_counts():
    conn = _consensus_db()
    gold_specs = {
        # 50 rows but wrong distribution: 17 in-scope / 15 hybrid / 18 out
        **{pid: "in-scope" for pid in range(1, 18)},
        **{pid: "hybrid" for pid in range(18, 33)},
        **{pid: "out-of-scope" for pid in range(33, 51)},
    }
    _fill_gold(conn, gold_specs)
    with pytest.raises(RuntimeError, match="in-scope"):
        verify_gold_integrity(conn)
    conn.close()


def test_verify_gold_integrity_fails_on_disagree_row():
    conn = _consensus_db()
    gold_specs = {
        **{pid: "in-scope" for pid in range(1, 17)},
        **{pid: "hybrid" for pid in range(17, 32)},
        **{pid: "out-of-scope" for pid in range(32, 50)},
        50: "disagree",
    }
    _fill_gold(conn, gold_specs)
    with pytest.raises(RuntimeError, match="disagree"):
        verify_gold_integrity(conn)
    conn.close()


def test_verify_p1_consensus_passes_on_locked_tally():
    conn = _locked_tally_db()
    verify_p1_consensus(conn, "p1")  # must not raise
    conn.close()


def test_verify_p1_consensus_fails_on_incomplete_row():
    conn = _consensus_db()
    splits = _splits_for_locked_tally()
    # Force one k=0 paper to be incomplete (only 4 votes): n_total=4, k NULL.
    _fill_consensus_tables(conn, splits)
    conn.execute(
        "UPDATE llm_consensus SET n_total = 4, k = NULL, "
        "consensus_label = 'incomplete' WHERE paper_id = 1 AND prompt_id = 'p1'"
    )
    conn.commit()
    with pytest.raises(RuntimeError, match="incomplete"):
        verify_p1_consensus(conn, "p1")
    conn.close()


def test_verify_gold_in_corpus_fails_when_gold_missing_from_corpus():
    conn = _consensus_db()
    _fill_consensus_tables(conn, _splits_for_locked_tally())
    # Gold paper 9999 is not in the corpus (no llm_consensus row for it).
    _fill_gold(
        conn,
        {
            **{pid: "in-scope" for pid in range(1, 17)},
            **{pid: "hybrid" for pid in range(17, 32)},
            **{pid: "out-of-scope" for pid in range(32, 49)},
            9999: "out-of-scope",
        },
    )
    with pytest.raises(RuntimeError, match="gold papers present"):
        verify_gold_in_corpus(conn, "p1")
    conn.close()


# ---------------------------------------------------------------------------
# Pools, strata, disjointness
# ---------------------------------------------------------------------------

def test_compute_pools_split_matches_gold_overlap():
    conn = _locked_tally_db()
    gold_ids = verify_gold_in_corpus(conn, "p1")
    pools = compute_pools(conn, "p1", gold_ids)
    # Gold overlap: 27 kept (k>=2), 1 boundary_k1 (k=1), 22 out_of_scope (k=0).
    assert len(pools["K2"]) == P1_EXPECTED_K_TALLY["k2"] + P1_EXPECTED_K_TALLY[
        "k3"] + P1_EXPECTED_K_TALLY["k4"] + P1_EXPECTED_K_TALLY["k5"] - 27
    assert len(pools["B1"]) == P1_EXPECTED_K_TALLY["k1"] - 1
    assert len(pools["O"]) == P1_EXPECTED_K_TALLY["k0"] - 22
    assert sum(len(p) for p in pools.values()) == POOL_TOTAL_EXPECTED
    # Pools are ascending and mutually disjoint.
    for pool in pools.values():
        assert pool == sorted(pool)
        assert len(set(pool)) == len(pool)
    conn.close()


def test_stratum_membership_correct():
    conn = _locked_tally_db()
    manifest = build_manifest(conn, n_o=5, seed=42, drawn_at="2026-12-16T00:00:00Z")
    pools = compute_pools(
        conn, "p1", verify_gold_in_corpus(conn, "p1")
    )
    by_pid = {e["paper_id"]: e for e in manifest["entries"]}
    for pid in pools["K2"]:
        assert by_pid[pid]["stratum"] == STRATUM_KEPT
        assert by_pid[pid]["k"] >= 2
        assert by_pid[pid]["ensemble_label"] == "kept"
    for pid in pools["B1"]:
        assert by_pid[pid]["stratum"] == STRATUM_BOUNDARY
        assert by_pid[pid]["k"] == 1
        assert by_pid[pid]["ensemble_label"] == "out-of-scope"
    # O stratum: exactly n_o papers, all k == 0 (the amended out stratum).
    o_entries = [e for e in manifest["entries"] if e["stratum"] == STRATUM_OUT]
    assert len(o_entries) == 5
    assert all(e["k"] == 0 for e in o_entries)
    assert all(e["ensemble_label"] == "out-of-scope" for e in o_entries)
    assert set(by_pid) == (
        set(pools["K2"]) | set(pools["B1"]) | {e["paper_id"] for e in o_entries}
    )
    conn.close()


def test_sample_disjoint_from_gold():
    conn = _locked_tally_db()
    manifest = build_manifest(conn, n_o=20, seed=42, drawn_at="2026-12-16T00:00:00Z")
    gold_ids = verify_gold_in_corpus(conn, "p1")
    drawn = {e["paper_id"] for e in manifest["entries"]}
    assert drawn & gold_ids == set()
    k2_corpus = (
        P1_EXPECTED_K_TALLY["k2"] + P1_EXPECTED_K_TALLY["k3"]
        + P1_EXPECTED_K_TALLY["k4"] + P1_EXPECTED_K_TALLY["k5"]
    )
    assert manifest["sample_size"] == len(drawn) == (
        k2_corpus - 27  # kept pool
        + P1_EXPECTED_K_TALLY["k1"] - 1  # boundary_k1 pool
        + 20  # SRS of out_of_scope
    )
    conn.close()


# ---------------------------------------------------------------------------
# Determinism and nestability
# ---------------------------------------------------------------------------

def _strip_drawn_at(manifest: dict) -> dict:
    manifest = {k: v for k, v in manifest.items() if k != "drawn_at"}
    return manifest


def test_determinism_two_calls_identical_excluding_drawn_at():
    # Two fresh in-memory DBs built identically must give byte-identical
    # manifests (excluding drawn_at) and blinded CSVs for the same params.
    conn_a = _locked_tally_db()
    manifest_a = build_manifest(conn_a, n_o=10, seed=42,
                                drawn_at="2026-12-16T00:00:00Z")
    csv_a = render_blinded_csv(manifest_a, conn_a)
    conn_a.close()

    conn_b = _locked_tally_db()
    manifest_b = build_manifest(conn_b, n_o=10, seed=42,
                                drawn_at="2026-12-16T00:00:00Z")
    csv_b = render_blinded_csv(manifest_b, conn_b)
    conn_b.close()

    assert _strip_drawn_at(manifest_a) == _strip_drawn_at(manifest_b)
    assert csv_a == csv_b
    # The drawn_at default is a real timestamp on the live call.
    live = build_manifest(_locked_tally_db(), n_o=10, seed=42)
    assert live["drawn_at"].endswith("Z")
    assert len(live["drawn_at"]) == 20  # ISO-8601, second resolution, UTC


def test_nestability_permutation_first_n_is_prefix_of_first_m():
    # Nestability is required: a later up-tier (larger n_o) must be a simple
    # extension of the same seeded permutation, never a re-draw.
    conn = _locked_tally_db()
    manifest_10 = build_manifest(conn, n_o=10, seed=42,
                                 drawn_at="2026-12-16T00:00:00Z")
    manifest_20 = build_manifest(conn, n_o=20, seed=42,
                                 drawn_at="2026-12-16T00:00:00Z")
    o10 = {e["paper_id"] for e in manifest_10["entries"]
           if e["stratum"] == STRATUM_OUT}
    o20 = {e["paper_id"] for e in manifest_20["entries"]
           if e["stratum"] == STRATUM_OUT}
    assert len(o10) == 10 and len(o20) == 20
    # The manifest lists O entries in blinded-shuffle order, not permutation
    # order, so re-derive the permutation prefixes directly: the 10-draw must
    # be the prefix of the 20-draw (same seed, same permutation).
    from scripts.draw_review_sample import _draw_o_stratum
    pools = compute_pools(conn, "p1", verify_gold_in_corpus(conn, "p1"))
    first10, _ = _draw_o_stratum(pools["O"], 10, 42)
    first20, _ = _draw_o_stratum(pools["O"], 20, 42)
    assert first10 == first20[:10]
    assert o10 == set(first10)
    assert o20 == set(first20)
    conn.close()


def test_different_seed_changes_o_draw():
    conn = _locked_tally_db()
    m42 = build_manifest(conn, n_o=10, seed=42,
                         drawn_at="2026-12-16T00:00:00Z")
    m7 = build_manifest(conn, n_o=10, seed=7,
                        drawn_at="2026-12-16T00:00:00Z")
    o42 = {e["paper_id"] for e in m42["entries"] if e["stratum"] == STRATUM_OUT}
    o7 = {e["paper_id"] for e in m7["entries"] if e["stratum"] == STRATUM_OUT}
    assert o42 != o7
    conn.close()


# ---------------------------------------------------------------------------
# Hard-fail guards on the full manifest path
# ---------------------------------------------------------------------------

def test_n_o_larger_than_o_pool_raises():
    conn = _locked_tally_db()
    o_pool_size = P1_EXPECTED_K_TALLY["k0"] - 22  # gold overlap in O
    with pytest.raises(RuntimeError, match="outside the O pool"):
        build_manifest(conn, n_o=o_pool_size + 1, seed=42,
                       drawn_at="2026-12-16T00:00:00Z")
    conn.close()


def test_full_path_raises_before_write_on_bad_gold():
    # The full build_manifest path must hard-fail (no manifest) when gold
    # integrity is violated, mirroring the no-write guarantee.
    conn = _consensus_db()
    _fill_consensus_tables(conn, _splits_for_locked_tally())
    gold_specs = {
        **{pid: "in-scope" for pid in range(1, 18)},
        **{pid: "hybrid" for pid in range(18, 33)},
        **{pid: "out-of-scope" for pid in range(33, 51)},
    }
    _fill_gold(conn, gold_specs)
    with pytest.raises(RuntimeError, match="invariant violated"):
        build_manifest(conn, n_o=5, seed=42, drawn_at="2026-12-16T00:00:00Z")
    conn.close()


# ---------------------------------------------------------------------------
# Blinded CSV shape
# ---------------------------------------------------------------------------

def test_blinded_csv_has_exactly_three_columns_and_sample_rows():
    conn = _locked_tally_db()
    manifest = build_manifest(conn, n_o=12, seed=42,
                              drawn_at="2026-12-16T00:00:00Z")
    csv_text = render_blinded_csv(manifest, conn)
    lines = csv_text.splitlines()
    assert lines[0] == "row_index,title,abstract"
    assert len(lines) == 1 + manifest["sample_size"]
    # Every row has exactly three comma-delimited fields (the csv writer
    # quotes title/abstract when they contain commas).
    rows = list(csv.reader(io.StringIO(csv_text)))
    assert all(len(r) == 3 for r in rows)
    conn.close()

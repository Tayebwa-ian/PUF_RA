"""Tests for the relevance engine."""

import json
import sqlite3

from pathlib import Path
from unittest import mock

import pytest

from src.db_schema import create_schema
from src.relevance import (
    BM25,
    _preprocess,
    _classify,
    _scores_for_corpus,
    derive_threshold,
    evaluate_corpus,
    evaluate_paper,
    keyword_score,
    TOPIC_KEYWORDS,
)
from src import baselines
from src import eval_store


def _make_db_with_papers(papers: list[dict]) -> sqlite3.Connection:
    """Create an in-memory SQLite DB with papers table populated."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    create_schema(conn)
    for p in papers:
        conn.execute(
            """
            INSERT INTO papers (title, authors, year, abstract, publication_title, doi, keywords)
            VALUES (:title, :authors, :year, :abstract, :publication_title, :doi, :keywords)
            """,
            p,
        )
    conn.commit()
    return conn


SAMPLE_PAPERS = [
    {
        "title": "Power Analysis of SRAM PUFs",
        "authors": "Smith, John",
        "year": 2023,
        "abstract": (
            "This paper presents a comprehensive power analysis attack on SRAM-based "
            "physical unclonable functions. We demonstrate that side-channel leakage "
            "can be exploited to clone PUF responses."
        ),
        "publication_title": "IEEE TIFS",
        "doi": "10.1/p1",
        "keywords": "PUF, power analysis",
    },
    {
        "title": "Machine Learning for IoT",
        "authors": "Doe, Jane",
        "year": 2024,
        "abstract": (
            "We propose a machine learning attack to model PUF "
            "challenge-response behavior for authentication; no hardware "
            "access is required."
        ),
        "publication_title": "ACM IoT",
        "doi": "10.1/p2",
        "keywords": "IoT, ML",
    },
    {
        "title": "Delayering Attacks on Ring Oscillator PUFs",
        "authors": "Lee, Kevin",
        "year": 2022,
        "abstract": (
            "An invasive delayering attack on ring oscillator PUFs is presented. "
            "We use focused ion beam (FIB) techniques to extract secret keys."
        ),
        "publication_title": "CHES 2022",
        "doi": "10.1/p3",
        "keywords": "RO PUF, invasive attack",
    },
]


def test_keyword_score_relevant_paper():
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    row = conn.execute("SELECT id FROM papers WHERE doi = ?", ("10.1/p1",)).fetchone()
    score, is_rel, rel_class, _ = evaluate_paper(conn, row["id"], threshold=0.1)
    assert score > 0
    assert is_rel == 1
    assert rel_class == "in-scope"


def test_keyword_score_irrelevant_paper():
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    row = conn.execute("SELECT id FROM papers WHERE doi = ?", ("10.1/p2",)).fetchone()
    score, is_rel, rel_class, _ = evaluate_paper(conn, row["id"], threshold=0.1)
    # ML/modeling paper should have low relevance
    assert score < 0.5
    assert rel_class == "out-of-scope"


def test_keyword_score_empty_abstract():
    conn = _make_db_with_papers([
        {
            "title": "Empty",
            "authors": "X",
            "year": 2024,
            "abstract": "",
            "publication_title": "X",
            "doi": "10.1/empty",
            "keywords": None,
        }
    ])
    row = conn.execute("SELECT id FROM papers WHERE doi = ?", ("10.1/empty",)).fetchone()
    score, _, _, _ = evaluate_paper(conn, row["id"], threshold=0.0)
    assert score == 0.0


def test_classify_three_classes():
    # both physical + ML signals -> hybrid
    assert _classify(
        "A power analysis side-channel attack combined with a neural network "
        "modeling attack to clone the PUF.",
        0.0, 0.5,
    ) == "hybrid"
    # physical only -> in-scope
    assert _classify(
        "A side-channel power analysis attack on SRAM PUFs.",
        0.9, 0.5,
    ) == "in-scope"
    # ML only (no physical) -> out-of-scope
    assert _classify(
        "We propose a machine learning modeling attack to predict PUF responses; "
        "no physical access required.",
        0.9, 0.5,
    ) == "out-of-scope"
    # neither, below threshold -> out-of-scope
    assert _classify("A paper about cooking recipes.", 0.1, 0.5) == "out-of-scope"
    # neither, above threshold -> in-scope
    assert _classify("A paper about cooking recipes.", 0.9, 0.5) == "in-scope"


def test_bm25_scoring():
    corpus = [
        ["puf", "power", "analysis", "attack"],
        ["machine", "learning", "iot", "authentication"],
        ["delayering", "invasive", "attack", "ro", "puf"],
    ]
    bm25 = BM25(corpus)
    query = ["puf", "attack"]
    scores = bm25.score_all(query)
    assert len(scores) == 3
    # First doc has both terms
    assert scores[0] > 0
    # Second doc has neither
    assert scores[1] == 0.0


def test_bm25_empty_corpus():
    bm25 = BM25([])
    assert bm25.score_all(["test"]) == []


def test_evaluate_corpus_stores_results_and_evals():
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    results = evaluate_corpus(conn, threshold=0.1, store=True, run=1)
    assert len(results) == 3
    # 5-tuple now carries the 3-class relevance_class
    for r in results:
        assert len(r) == 5
        paper_id, score, is_rel, rel_class, details = r
        assert rel_class in ("in-scope", "out-of-scope", "hybrid")
    # backwards-compat raw-score table still written
    stored = conn.execute("SELECT COUNT(*) FROM relevance_evals").fetchone()[0]
    assert stored == 3
    # papers table updated incl. relevance_class
    evaluated = conn.execute(
        "SELECT COUNT(*) FROM papers WHERE is_relevant IS NOT NULL"
    ).fetchone()[0]
    assert evaluated == 3
    classed = conn.execute(
        "SELECT COUNT(*) FROM papers WHERE relevance_class IS NOT NULL"
    ).fetchone()[0]
    assert classed == 3
    # canonical ingestion into eval_runs/evals (single source of truth)
    runs = eval_store.list_runs(conn)
    assert len(runs) == 1
    run = runs[0]
    assert run["method"] == "baseline_hybrid"
    assert run["model"] == "deterministic"
    assert run["temperature"] == 0.0
    evals = conn.execute(
        "SELECT decision FROM evals WHERE run_id=?", (run["id"],)
    ).fetchall()
    assert len(evals) == 3
    assert {e["decision"] for e in evals} <= {"in-scope", "out-of-scope", "hybrid"}


def test_export_baseline_jsonl_three_class(tmp_path):
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    out = tmp_path / "baseline.jsonl"
    n = baselines.export_baseline_jsonl(conn, out, method="hybrid", threshold=0.1, run=1)
    assert n == 3
    lines = [json.loads(l) for l in out.read_text().splitlines() if l.strip()]
    assert len(lines) == 3
    for rec in lines:
        assert rec["decision"] in ("in-scope", "out-of-scope", "hybrid")
        assert rec["model"] == "deterministic"
        assert rec["temperature"] == 0.0
        assert rec["method"] == "baseline_hybrid"
    # ML-only paper must be out-of-scope (3-class rule, not raw score)
    ml = next(r for r in lines if r["paper_id"] == 2)
    assert ml["decision"] == "out-of-scope"


def test_preprocess():
    assert _preprocess("Hello World!") == "hello world"
    assert _preprocess("POWER ANALYSIS") == "power analysis"
    assert _preprocess("  multiple   spaces  ") == "multiple spaces"


# ---------------------------------------------------------------------------
# Word-boundary keyword matching (regression: `fib` vs fiber/fibrosis/Fibonacci)
# ---------------------------------------------------------------------------

FIBER_PAPER = {
    "title": "Fiber-level Woven Fabric Capture",
    "authors": "Nguyen, T.",
    "year": 2021,
    "abstract": (
        "We present a fiber-level woven fabric capture pipeline for textile "
        "rendering. A companion clinical cohort with cystic fibrosis is "
        "discussed, and Fibonacci lattices provide the sampling grid."
    ),
    "publication_title": "SIGGRAPH",
    "doi": "10.1/fiber",
    "keywords": "fabric, fiber",
}


def test_fib_signal_requires_word_boundary():
    """`fib` must not match fiber / fibrosis / Fibonacci (12 corpus papers)."""
    score, details = keyword_score(FIBER_PAPER["abstract"])
    assert "fib" not in details["matched"]
    assert details["matched"] == {}
    assert score == 0.0
    # ...and therefore no physical-attack signal is inferred
    assert _classify(FIBER_PAPER["abstract"], 0.0, 0.15) == "out-of-scope"


def test_real_focused_ion_beam_paper_still_matches():
    abstract = (
        "A focused ion beam (FIB) circuit edit is combined with delayering to "
        "probe an SRAM PUF and extract the secret key."
    )
    _score, details = keyword_score(abstract)
    assert "focused ion beam" in details["matched"]
    assert "fib" in details["matched"]  # the parenthesised acronym
    assert "delayering" in details["matched"]
    assert _classify(abstract, 0.0, 0.15) == "in-scope"


def test_fiber_paper_not_in_scope_via_fib():
    """End-to-end: the fiber/fibrosis paper is never in-scope because of `fib`."""
    conn = _make_db_with_papers(SAMPLE_PAPERS + [FIBER_PAPER])
    row = conn.execute("SELECT id FROM papers WHERE doi = ?", ("10.1/fiber",)).fetchone()
    score, is_rel, rel_class, details = evaluate_paper(conn, row["id"], threshold=0.15)
    assert "fib" not in details["keyword_details"]["matched"]
    assert rel_class == "out-of-scope"
    assert is_rel == 0
    assert score < 0.15
    # the genuine FIB/delayering paper stays in-scope
    p3 = conn.execute("SELECT id FROM papers WHERE doi = ?", ("10.1/p3",)).fetchone()
    _s, _r, p3_class, p3_details = evaluate_paper(conn, p3["id"], threshold=0.15)
    assert "fib" in p3_details["keyword_details"]["matched"]
    assert p3_class == "in-scope"


def test_word_boundary_keeps_plural_inflections():
    """Word boundaries must not lose the common plurals (`physical attacks`)."""
    _score, details = keyword_score(
        "A survey of physical attacks and side-channels on SRAM PUFs is given "
        "for hardware security engineers."
    )
    assert "physical attack" in details["matched"]
    assert "side-channel" in details["matched"]
    # "SRAM PUFs" is claimed by the longer keyword (longest-first, no overlap)
    assert "sram puf" in details["matched"]
    assert "puf" not in details["matched"]
    # the bare plural still matches the core keyword on its own
    _score2, details2 = keyword_score(
        "PUFs are lightweight hardware primitives evaluated in this survey paper."
    )
    assert "puf" in details2["matched"]


# ---------------------------------------------------------------------------
# is_relevant is the KEPT flag (in-scope union hybrid), not the raw cutoff
# ---------------------------------------------------------------------------


def test_is_relevant_is_kept_flag_physical_below_threshold():
    """A physical-attack paper is KEPT (is_relevant=1, in-scope) even when
    its score is below the threshold: _classify is signal-driven, so the
    2-class flag must follow the 3-class decision, not ``score >= threshold``."""
    conn = _make_db_with_papers([
        {
            "title": "FIB Circuit Edit",
            "authors": "A",
            "year": 2023,
            "abstract": (
                "FIB milling is used to modify a chip surface for a physical "
                "security evaluation of a test device."
            ),
            "publication_title": "V",
            "doi": "10.1/phys-low",
            "keywords": "fib",
        }
    ])
    pid = conn.execute(
        "SELECT id FROM papers WHERE doi = ?", ("10.1/phys-low",)
    ).fetchone()["id"]
    threshold = 0.15
    score, is_relevant, rel_class, _ = evaluate_paper(
        conn, pid, method="keyword", threshold=threshold
    )
    # precondition that makes this the "kept despite below threshold" case
    assert score < threshold
    assert rel_class == "in-scope"
    assert is_relevant == 1


def test_is_relevant_is_kept_flag_ml_above_threshold():
    """An ML-only paper is EXCLUDED (is_relevant=0, out-of-scope) even when
    its score is above the threshold: the 3-class decision governs the flag."""
    conn = _make_db_with_papers([
        {
            "title": "ML Attack on PUFs",
            "authors": "B",
            "year": 2022,
            "abstract": (
                "Machine learning attack and modeling attack on an arbiter puf, "
                "ring oscillator puf, sram puf, and ro puf. A dnn predicts the "
                "physical unclonable function responses."
            ),
            "publication_title": "V",
            "doi": "10.1/ml-high",
            "keywords": "ml",
        }
    ])
    pid = conn.execute(
        "SELECT id FROM papers WHERE doi = ?", ("10.1/ml-high",)
    ).fetchone()["id"]
    threshold = 0.05
    score, is_relevant, rel_class, _ = evaluate_paper(
        conn, pid, method="keyword", threshold=threshold
    )
    # precondition that makes this the "excluded despite above threshold" case
    assert score > threshold
    assert rel_class == "out-of-scope"
    assert is_relevant == 0


def test_is_relevant_neither_case_follows_score():
    """A signal-free abstract (no physical, no ML signal) still uses the score
    cutoff, so its kept flag tracks the threshold in both directions."""
    conn = _make_db_with_papers([
        {
            "title": "PUF Type Survey",
            "authors": "C",
            "year": 2021,
            "abstract": (
                "A survey of ring oscillator, sram puf, and arbiter puf designs "
                "in embedded hardware."
            ),
            "publication_title": "V",
            "doi": "10.1/neither",
            "keywords": "puf",
        }
    ])
    pid = conn.execute(
        "SELECT id FROM papers WHERE doi = ?", ("10.1/neither",)
    ).fetchone()["id"]
    # below threshold -> out-of-scope, not kept
    score_lo, is_rel_lo, class_lo, _ = evaluate_paper(
        conn, pid, method="keyword", threshold=0.15
    )
    assert score_lo < 0.15
    assert class_lo == "out-of-scope"
    assert is_rel_lo == 0
    # above threshold -> in-scope, kept
    score_hi, is_rel_hi, class_hi, _ = evaluate_paper(
        conn, pid, method="keyword", threshold=0.05
    )
    assert score_hi > 0.05
    assert class_hi == "in-scope"
    assert is_rel_hi == 1


# ---------------------------------------------------------------------------
# Ground-truth-derived threshold
# ---------------------------------------------------------------------------


def _seed_consensus(conn, labels: dict[str, str]) -> None:
    """Insert ground_truth_consensus rows keyed by DOI -> consensus label."""
    for doi, label in labels.items():
        pid = conn.execute("SELECT id FROM papers WHERE doi = ?", (doi,)).fetchone()["id"]
        conn.execute(
            "INSERT INTO ground_truth_consensus "
            "(paper_id, consensus_label, n_annotators, n_agree, method) "
            "VALUES (?, ?, 2, 2, 'unanimous')",
            (pid, label),
        )
    conn.commit()


def test_derive_threshold_max_f1_separates_classes():
    conn = _make_db_with_papers(SAMPLE_PAPERS + [FIBER_PAPER])
    _seed_consensus(
        conn,
        {
            "10.1/p1": "in-scope",       # power analysis / side-channel
            "10.1/p3": "in-scope",       # delayering / FIB
            "10.1/p2": "out-of-scope",   # pure ML modeling attack
            "10.1/fiber": "out-of-scope",
        },
    )
    threshold = derive_threshold(conn, method="keyword", criterion="f1")
    assert threshold is not None
    assert 0.0 <= threshold <= 1.0

    scores = dict(_scores_for_corpus(conn, method="keyword"))
    ids = {
        doi: conn.execute("SELECT id FROM papers WHERE doi = ?", (doi,)).fetchone()["id"]
        for doi in ("10.1/p1", "10.1/p2", "10.1/p3", "10.1/fiber")
    }
    # the derived cut-off keeps both positives and drops the fiber negative
    assert scores[ids["10.1/p1"]] >= threshold
    assert scores[ids["10.1/p3"]] >= threshold
    assert scores[ids["10.1/fiber"]] < threshold
    # derivation must not write anything
    assert conn.execute(
        "SELECT COUNT(*) FROM papers WHERE relevance_class IS NOT NULL"
    ).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM relevance_evals").fetchone()[0] == 0


def test_derive_threshold_youden_and_missing_ground_truth():
    conn = _make_db_with_papers(SAMPLE_PAPERS + [FIBER_PAPER])
    # no consensus rows at all -> None (caller falls back to its default)
    assert derive_threshold(conn) is None
    # only one class -> still None (a sweep needs positives and negatives)
    _seed_consensus(conn, {"10.1/p1": "in-scope", "10.1/p3": "in-scope"})
    assert derive_threshold(conn, method="keyword") is None
    # 'disagree' rows are skipped, hybrid counts as positive
    _seed_consensus(conn, {"10.1/p2": "disagree", "10.1/fiber": "out-of-scope"})
    youden = derive_threshold(conn, method="keyword", criterion="youden")
    assert youden is not None and 0.0 <= youden <= 1.0
    with pytest.raises(ValueError):
        derive_threshold(conn, criterion="nonsense")


def test_evaluate_corpus_no_store_does_not_write_papers():
    """store=False must leave papers/relevance_evals untouched."""
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    results = evaluate_corpus(conn, threshold=0.1, store=False)
    assert len(results) == 3
    assert conn.execute(
        "SELECT COUNT(*) FROM papers WHERE relevance_class IS NOT NULL"
    ).fetchone()[0] == 0
    assert conn.execute(
        "SELECT COUNT(*) FROM papers WHERE is_relevant IS NOT NULL"
    ).fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM relevance_evals").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM evals").fetchone()[0] == 0


# ---------------------------------------------------------------------------
# Phase B: auto-derived, method-specific relevance threshold
# ---------------------------------------------------------------------------

def test_derive_threshold_returns_sensible_cutoff():
    """A synthetic ground_truth_consensus yields a sane cutoff in [0, 1]."""
    conn = _make_db_with_papers(SAMPLE_PAPERS + [FIBER_PAPER])
    _seed_consensus(
        conn,
        {
            "10.1/p1": "in-scope",
            "10.1/p3": "in-scope",
            "10.1/p2": "out-of-scope",
            "10.1/fiber": "out-of-scope",
        },
    )
    threshold = derive_threshold(conn, method="hybrid", criterion="f1")
    assert threshold is not None
    assert 0.0 <= threshold <= 1.0


def test_evaluate_corpus_uses_derived_threshold():
    """With ground truth present, evaluate_corpus applies the derived cutoff
    (not the 0.15 default) for the keyword baseline method."""
    pos1 = {
        "title": "Power Analysis and Side-Channel Probing of PUFs",
        "authors": "A. Author",
        "year": 2023,
        "abstract": (
            "We present a power analysis and side-channel probing attack on SRAM "
            "physical unclonable function. Fault injection and laser techniques are "
            "used; electromagnetic analysis confirms the leakage."
        ),
        "publication_title": "IEEE",
        "doi": "10.1/pos1",
        "keywords": "puf, side-channel",
    }
    pos2 = {
        "title": "Invasive Delayering Attack on Ring Oscillator PUFs",
        "authors": "B. Author",
        "year": 2022,
        "abstract": (
            "An invasive delayering attack on ring oscillator physical unclonable "
            "function is described. Focused ion beam (FIB) is used to extract keys; "
            "probing completes the attack. We further demonstrate power analysis, "
            "side-channel fault injection, laser and electromagnetic analysis on the "
            "same PUF hardware."
        ),
        "publication_title": "ACM",
        "doi": "10.1/pos2",
        "keywords": "puf, fib",
    }
    neg1 = {
        "title": "A Survey of PUF Types",
        "authors": "C. Author",
        "year": 2021,
        "abstract": (
            "physical unclonable function arbiter puf ring oscillator ro puf sram "
            "puf bistable ring puf based memory puf butterfly puf and puf"
        ),
        "publication_title": "MDPI",
        "doi": "10.1/neg1",
        "keywords": "puf",
    }
    neg2 = {
        "title": "Another PUF Taxonomy",
        "authors": "D. Author",
        "year": 2020,
        "abstract": (
            "physical unclonable function arbiter puf ring oscillator ro puf sram "
            "puf bistable ring puf based memory puf butterfly puf and puf"
        ),
        "publication_title": "MDPI",
        "doi": "10.1/neg2",
        "keywords": "puf",
    }
    conn = _make_db_with_papers([pos1, pos2, neg1, neg2])
    _seed_consensus(
        conn,
        {
            "10.1/pos1": "in-scope",
            "10.1/pos2": "in-scope",
            "10.1/neg1": "out-of-scope",
            "10.1/neg2": "out-of-scope",
        },
    )

    derived = derive_threshold(conn, method="keyword")
    assert derived is not None
    assert derived != 0.15  # ground truth must move the cutoff off the default

    results = evaluate_corpus(conn, method="keyword", threshold=None, store=False)
    abstracts = {
        r["id"]: r["abstract"]
        for r in conn.execute("SELECT id, abstract FROM papers")
    }
    flipped = False
    for paper_id, score, _is_rel, rel_class, details in results:
        assert details["threshold"] == derived
        expected = _classify(abstracts[paper_id], score, derived)
        assert rel_class == expected
        if _classify(abstracts[paper_id], score, 0.15) != expected:
            flipped = True
    # at least one paper's decision differs from what the 0.15 default would give
    assert flipped


def test_evaluate_corpus_falls_back_to_default_without_ground_truth():
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    # no consensus rows -> effective threshold is the 0.15 fallback
    results = evaluate_corpus(conn, method="keyword", threshold=None, store=False)
    assert all(details["threshold"] == 0.15 for _, _, _, _, details in results)


def _seed_consensus_labels(conn, labels: dict[int, str]) -> None:
    """Insert ground_truth_consensus rows keyed by paper id -> consensus label."""
    for paper_id, label in labels.items():
        conn.execute(
            "INSERT INTO ground_truth_consensus "
            "(paper_id, consensus_label, n_annotators, n_agree, method) "
            "VALUES (?, ?, 2, 2, 'unanimous')",
            (paper_id, label),
        )
    conn.commit()


def _minimal_paper(doi: str) -> dict:
    return {
        "title": "Paper",
        "authors": "A",
        "year": 2020,
        "abstract": "placeholder abstract for score injection",
        "publication_title": "V",
        "doi": doi,
        "keywords": None,
    }


def test_derive_threshold_recall_beta_beta1_equals_f1():
    """recall_beta with beta=1.0 is F1; both sweeps must pick the same threshold
    on a dataset that exercises the kept mapping (in-scope + hybrid positives)."""
    conn = _make_db_with_papers(SAMPLE_PAPERS + [FIBER_PAPER])
    _seed_consensus(
        conn,
        {
            "10.1/p1": "in-scope",
            "10.1/p3": "hybrid",       # hybrid must count as kept/positive
            "10.1/p2": "out-of-scope",
            "10.1/fiber": "out-of-scope",
        },
    )
    rb = derive_threshold(conn, method="keyword", criterion="recall_beta", beta=1.0)
    f1 = derive_threshold(conn, method="keyword", criterion="f1")
    assert rb is not None
    assert f1 == rb


def test_derive_threshold_kept_mapping_counts_hybrid_positive():
    """A kept (hybrid) paper scoring above all out-of-scope papers must not be
    treated as negative: a separable threshold keeps the hybrid and drops the
    out-of-scope papers."""
    hybrid_paper = {
        "title": "Side-Channel Meets ML",
        "authors": "A. Author",
        "year": 2023,
        "abstract": (
            "We combine a power analysis side-channel attack with a machine "
            "learning attack on an SRAM physical unclonable function."
        ),
        "publication_title": "IEEE",
        "doi": "10.1/hybrid-high",
        "keywords": "puf, side-channel",
    }
    ml_paper = {
        "title": "ML Modelling of PUFs",
        "authors": "B. Author",
        "year": 2022,
        "abstract": (
            "We propose a machine learning attack to model the challenge "
            "response behavior of a puf without hardware access."
        ),
        "publication_title": "ACM",
        "doi": "10.1/ml-only",
        "keywords": "ml",
    }
    conn = _make_db_with_papers([hybrid_paper, ml_paper, FIBER_PAPER])
    ids = {
        doi: conn.execute("SELECT id FROM papers WHERE doi = ?", (doi,)).fetchone()["id"]
        for doi in ("10.1/hybrid-high", "10.1/ml-only", "10.1/fiber")
    }
    _seed_consensus_labels(conn, {
        ids["10.1/hybrid-high"]: "hybrid",
        ids["10.1/ml-only"]: "out-of-scope",
        ids["10.1/fiber"]: "out-of-scope",
    })
    scores = dict(_scores_for_corpus(conn, method="keyword"))
    # premise: the hybrid paper scores higher than both out-of-scope papers
    assert scores[ids["10.1/hybrid-high"]] > scores[ids["10.1/ml-only"]]
    assert scores[ids["10.1/hybrid-high"]] > scores[ids["10.1/fiber"]]
    threshold = derive_threshold(conn, method="keyword", criterion="f1")
    assert threshold is not None
    # the hybrid is kept (not treated as negative): a separable cut-off exists
    assert scores[ids["10.1/hybrid-high"]] >= threshold
    assert scores[ids["10.1/ml-only"]] < threshold
    assert scores[ids["10.1/fiber"]] < threshold


def test_derive_threshold_precision_floor():
    """precision_floor selects the max-recall candidate among those whose
    precision meets the floor."""
    conn = _make_db_with_papers([
        _minimal_paper("10.1/fp1"), _minimal_paper("10.1/fp2"), _minimal_paper("10.1/fp3"),
    ])
    _seed_consensus_labels(conn, {1: "in-scope", 2: "hybrid", 3: "out-of-scope"})
    with mock.patch(
        "src.relevance._scores_for_corpus",
        return_value=[(1, 0.9), (2, 0.5), (3, 0.7)],
    ):
        floored = derive_threshold(
            conn, method="keyword", criterion="recall_beta", precision_floor=0.9
        )
        unrestricted = derive_threshold(
            conn, method="keyword", criterion="recall_beta"
        )
    # The max-recall candidates (t <= 0.5) have precision 2/3 (< the 0.9
    # floor); every floor-meeting candidate (t in [0.71, 0.9]) keeps exactly
    # the 0.9-scored paper -> identical key (recall 1/2, precision 1.0). Under
    # the most-selective tie-break the floor path returns the LARGEST t of
    # that plateau, 0.9 (previously the plateau low 0.71 under strict >).
    assert floored is not None
    assert floored == 0.9           # plateau top of the precision >= 0.9 region
    assert floored > unrestricted   # unrestricted picks the max-recall plateau top t = 0.5


def test_derive_threshold_beta_none_raises_value_error():
    """beta=None must raise the documented ValueError (not a TypeError): the
    guard must check for None explicitly before the ``beta <= 0`` comparison."""
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    with pytest.raises(ValueError):
        derive_threshold(conn, method="keyword", beta=None)
    with pytest.raises(ValueError):
        derive_threshold(conn, method="keyword", criterion="recall_beta", beta=None)


def test_derive_threshold_default_is_recall_beta():
    """On a dataset where f1 and recall_beta disagree, the default criterion is
    recall_beta."""
    conn = _make_db_with_papers([
        _minimal_paper(f"10.1/d{i}") for i in range(1, 9)
    ])
    _seed_consensus_labels(conn, {
        1: "in-scope", 2: "in-scope", 3: "hybrid",
        4: "out-of-scope", 5: "out-of-scope", 6: "out-of-scope", 7: "out-of-scope",
    })
    with mock.patch(
        "src.relevance._scores_for_corpus",
        return_value=[(1, 0.3), (2, 0.78), (3, 0.96), (4, 0.36),
                      (5, 0.37), (6, 0.93), (7, 0.7), (8, 0.13)],
    ):
        default = derive_threshold(conn, method="keyword")
        recall_beta = derive_threshold(conn, method="keyword", criterion="recall_beta")
        f1 = derive_threshold(conn, method="keyword", criterion="f1")
    assert recall_beta is not None and f1 is not None
    assert recall_beta != f1        # the criteria genuinely disagree here
    assert default == recall_beta
    assert default != f1


def test_evaluate_corpus_rationale_stores_effective_threshold():
    """With threshold=None the auto-derived threshold must reach the stored
    evals rationale (effective_threshold fix, no literal 'None')."""
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    _seed_consensus(
        conn,
        {"10.1/p1": "in-scope", "10.1/p2": "out-of-scope", "10.1/p3": "in-scope"},
    )
    evaluate_corpus(conn, method="hybrid", threshold=None, store=True)
    derived = derive_threshold(conn, method="hybrid")
    assert derived is not None
    run_id = eval_store.list_runs(conn)[0]["id"]
    rows = conn.execute(
        "SELECT rationale FROM evals WHERE run_id=?", (run_id,)
    ).fetchall()
    assert len(rows) == 3
    for row in rows:
        assert row["rationale"] is not None
        assert "None" not in row["rationale"]
        assert f"{derived}" in row["rationale"]


def test_evaluate_corpus_explicit_threshold_overrides_derivation():
    conn = _make_db_with_papers(SAMPLE_PAPERS)
    _seed_consensus(
        conn,
        {
            "10.1/p1": "in-scope",
            "10.1/p3": "in-scope",
            "10.1/p2": "out-of-scope",
        },
    )
    # explicit threshold must win over the derived cutoff
    results = evaluate_corpus(conn, method="keyword", threshold=0.05, store=False)
    assert all(details["threshold"] == 0.05 for _, _, _, _, details in results)


# ---------------------------------------------------------------------------
# Tie-break policy: most selective (largest) threshold wins among ties
# ---------------------------------------------------------------------------


def test_derive_threshold_most_selective_tie_break_f1():
    """On a flat F1 plateau the LARGEST t must win (most selective), not the
    first (lowest) grid point. One kept-positive at 0.4, one out-of-scope at
    0.6: F1 is flat 2/3 * 1 / (2/3 + 1) = 0.6667 over t in [0, 0.4] and 0
    above, so the old ascending strict-greater sweep returned the plateau low
    0.0; the new last-wins-on-tie policy must return the plateau top 0.4."""
    conn = _make_db_with_papers([_minimal_paper("10.1/t1"), _minimal_paper("10.1/t2")])
    _seed_consensus_labels(conn, {1: "in-scope", 2: "out-of-scope"})
    with mock.patch(
        "src.relevance._scores_for_corpus",
        return_value=[(1, 0.4), (2, 0.6)],
    ):
        derived = derive_threshold(conn, method="keyword", criterion="f1")
    assert derived == 0.4  # plateau top, not 0.0


def test_derive_threshold_most_selective_tie_break_recall_beta():
    """Same plateau shape under the default recall_beta (beta=2) criterion:
    one kept at 0.3, one out-of-scope at 0.7 -> F2 is flat over [0, 0.3], so
    the most selective tied optimum 0.3 must be returned."""
    conn = _make_db_with_papers([_minimal_paper("10.1/t3"), _minimal_paper("10.1/t4")])
    _seed_consensus_labels(conn, {1: "in-scope", 2: "out-of-scope"})
    with mock.patch(
        "src.relevance._scores_for_corpus",
        return_value=[(1, 0.3), (2, 0.7)],
    ):
        derived = derive_threshold(conn, method="keyword", criterion="recall_beta")
    assert derived == 0.3  # plateau top, not 0.0


def test_derive_threshold_most_selective_unique_optimum_unchanged():
    """A genuinely UNIQUE optimum (a single-point argmax, no plateau) must be
    unaffected by the >= tie-break: the result is the unique argmax. Kept
    positives at 0.405 and 0.10, out-of-scope at 0.395 / 0.11 / 0.12 / 0.13.
    The two kept papers straddle the grid point 0.4 (0.405 >= 0.4 > 0.395), so
    F1 is 0.6667 (precision 1.0, recall 1/2) ONLY at t = 0.4 and strictly lower
    on every other grid point — a single-point argmax. The recall_beta sweep on
    the same data sanity-checks the recall-primary branch (max recall 1.0 over
    [0, 0.1], most-selective top 0.1)."""
    conn = _make_db_with_papers([
        _minimal_paper(f"10.1/u{i}") for i in range(1, 7)
    ])
    _seed_consensus_labels(conn, {
        1: "in-scope", 2: "in-scope",
        3: "out-of-scope", 4: "out-of-scope", 5: "out-of-scope", 6: "out-of-scope",
    })
    with mock.patch(
        "src.relevance._scores_for_corpus",
        return_value=[(1, 0.405), (2, 0.1), (3, 0.395), (4, 0.11), (5, 0.12), (6, 0.13)],
    ):
        derived = derive_threshold(conn, method="keyword", criterion="f1")
        recall_beta = derive_threshold(conn, method="keyword", criterion="recall_beta")
    assert derived == 0.4        # the unique (single-point) argmax of F1
    assert recall_beta == 0.1    # plateau top of max-recall on the same data

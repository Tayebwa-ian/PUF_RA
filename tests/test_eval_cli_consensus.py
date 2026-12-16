"""Tests for the `puf eval consensus` subcommand (cli/eval.py).

Decision 15 consensus CLI: one designated prompt per invocation, raw rater
votes collected per panel model, k-rule consensus labels, and inter-rater
agreement statistics (Fleiss' kappa, Krippendorff' alpha, pairwise
3x3 confusion). Hermetic: temp-file DBs built via ``create_schema`` +
``apply_migrations`` (the v9 consensus tables); 7 papers, 5 fake raters
m1-m5. No network, no real results.db.

Hand-built vote pattern (paper -> votes in m1..m5 order), resolved under
the amended k-rule (2026-12-16: kept <=> k >= 2):
    paper 1:  in-scope x5                  -> kept, k=5
    paper 2:  in-scope, hybrid, in-scope,
              out-of-scope, out-of-scope   -> kept, k=3
    paper 3:  in-scope, in-scope, out-of-scope,
              out-of-scope, out-of-scope   -> kept, k=2 (amended keep
              boundary; out-of-scope under the historical k >= 3 rule)
    paper 4:  hybrid, in-scope, out-of-scope (m4, m5 missing)
              -> incomplete, n_total=3, k=NULL
    paper 5:  in-scope x5                  -> kept, k=5 (changed to out-of-scope
              on m1 in the upsert test)
    paper 6:  in-scope x4 (m2 missing)     -> incomplete, n_total=4, k=NULL
    paper 7:  in-scope, out-of-scope x4    -> out-of-scope, k=1 (amended
              out-of-scope boundary)

So: distribution kept 4 / out-of-scope 1 / incomplete 2; complete papers
1, 2, 3, 5, 7 (all five raters); 32 raw votes total; per-model missing:
m1 [], m2 [6], m3 [], m4 [4], m5 [4].
"""

from __future__ import annotations

from cli.eval import _build_parser, main as eval_main
from src.consensus import CONSENSUS_RATERS
from src.db import get_connection
from src.db_schema import apply_migrations, create_schema
import pytest

IN = "in-scope"
HY = "hybrid"
OUT = "out-of-scope"

#: Vote pattern per paper, keyed by model; a model absent from a paper's
#: dict has no eval row for it (mirrors the real llama p3 paper-4973 gap).
FIXTURE_VOTES: dict[int, dict[str, str]] = {
    1: {m: IN for m in ("m1", "m2", "m3", "m4", "m5")},
    2: {"m1": IN, "m2": HY, "m3": IN, "m4": OUT, "m5": OUT},  # k=3
    3: {"m1": IN, "m2": IN, "m3": OUT, "m4": OUT, "m5": OUT},  # k=2
    4: {"m1": HY, "m2": IN, "m3": OUT},  # m4, m5 missing
    5: {m: IN for m in ("m1", "m2", "m3", "m4", "m5")},
    6: {m: IN for m in ("m1", "m3", "m4", "m5")},  # m2 missing
    7: {"m1": IN, "m2": OUT, "m3": OUT, "m4": OUT, "m5": OUT},  # k=1
}
RUN_IDS = {"m1": 11, "m2": 12, "m3": 13, "m4": 14, "m5": 15}


def _seed_db(db_path, prompt: str = "p1",
             models: tuple[str, ...] = ("m1", "m2", "m3", "m4", "m5")) -> None:
    """7 papers + one LLM rater run per model at ``prompt`` + fixture votes."""
    with get_connection(db_path) as conn:
        create_schema(conn)
        apply_migrations(conn)
        for i in range(1, 8):
            conn.execute(
                "INSERT INTO papers (id, title, authors, year, abstract, "
                "publication_title) VALUES (?, ?, ?, ?, ?, ?)",
                (i, f"Paper {i}", "Author", 2020, f"Abstract {i}", "Venue"),
            )
        for model in models:
            conn.execute(
                "INSERT INTO eval_runs (id, method, model, prompt_id, "
                "temperature, run_index) VALUES (?, 'llm', ?, ?, 0.0, 1)",
                (RUN_IDS[model], model, prompt),
            )
            for paper_id, by_model in FIXTURE_VOTES.items():
                if model in by_model:
                    conn.execute(
                        "INSERT INTO evals (run_id, paper_id, decision) "
                        "VALUES (?, ?, ?)",
                        (RUN_IDS[model], paper_id, by_model[model]),
                    )
        conn.commit()


# ---------------------------------------------------------------------------
# argparse-level configuration
# ---------------------------------------------------------------------------

def test_consensus_prompt_id_required_and_choices_enforced():
    """--prompt-id is required; anything outside p1-p5 is rejected by argparse."""
    parser = _build_parser()
    with pytest.raises(SystemExit) as missing:
        parser.parse_args(["consensus"])
    assert missing.value.code == 2
    with pytest.raises(SystemExit) as bad:
        parser.parse_args(["consensus", "--prompt-id", "p6"])
    assert bad.value.code == 2
    with pytest.raises(SystemExit) as bad:
        parser.parse_args(["consensus", "--prompt-id", "P1"])
    assert bad.value.code == 2
    for prompt in ("p1", "p2", "p3", "p4", "p5"):
        args = parser.parse_args(["consensus", "--prompt-id", prompt])
        assert args.prompt_id == prompt


def test_consensus_default_models_is_consensus_raters():
    """The parser default resolves to the Decision-15 rater panel (5 models)."""
    args = _build_parser().parse_args(["consensus", "--prompt-id", "p1"])
    assert list(args.models) == list(CONSENSUS_RATERS)
    assert list(CONSENSUS_RATERS) == [
        "qwen38-27b", "gemma4-31b-it", "gpt-oss-120b",
        "mistral-small-4", "llama-4-scout",
    ]


def test_consensus_default_panel_end_to_end(tmp_path, capsys):
    """A fixture DB built for exactly the CONSENSUS_RATERS panel: the
    default ``--models`` run works without naming any model and the
    coverage block lists all five raters in panel order."""
    db = tmp_path / "t.db"
    panel_runs = {
        "qwen38-27b": 11, "gemma4-31b-it": 12, "gpt-oss-120b": 13,
        "mistral-small-4": 14, "llama-4-scout": 15,
    }
    votes = {
        1: {m: IN for m in panel_runs},
        2: {
            "qwen38-27b": IN, "gemma4-31b-it": HY, "gpt-oss-120b": IN,
            "mistral-small-4": OUT, "llama-4-scout": HY,
        },
        3: {
            "qwen38-27b": IN, "gemma4-31b-it": IN, "gpt-oss-120b": OUT,
            "mistral-small-4": OUT, "llama-4-scout": OUT,
        },
        4: {
            "qwen38-27b": HY, "gemma4-31b-it": IN, "gpt-oss-120b": OUT,
            "mistral-small-4": OUT,
        },  # llama-4-scout missing (like the real llama p3 paper 4973 gap)
        5: {m: IN for m in panel_runs},
        6: {m: IN for m in panel_runs if m != "gemma4-31b-it"},
    }
    with get_connection(db) as conn:
        create_schema(conn)
        apply_migrations(conn)
        for i in range(1, 7):
            conn.execute(
                "INSERT INTO papers (id, title, authors, year, abstract, "
                "publication_title) VALUES (?, ?, ?, ?, ?, ?)",
                (i, f"Paper {i}", "Author", 2020, f"Abstract {i}", "Venue"),
            )
        for model, run_id in panel_runs.items():
            conn.execute(
                "INSERT INTO eval_runs (id, method, model, prompt_id, "
                "temperature, run_index) VALUES (?, 'llm', ?, 'p1', 0.0, 1)",
                (run_id, model),
            )
            for paper_id, by_model in votes.items():
                if model in by_model:
                    conn.execute(
                        "INSERT INTO evals (run_id, paper_id, decision) "
                        "VALUES (?, ?, ?)",
                        (run_id, paper_id, by_model[model]),
                    )
        conn.commit()

    # No --models: the parser default must resolve to CONSENSUS_RATERS.
    rc = eval_main(["consensus", "--prompt-id", "p1", "--db", str(db)])

    assert rc == 0
    printed = capsys.readouterr().out
    # All five raters listed, in panel order (order of appearance in output).
    model_lines = [line for line in printed.splitlines() if ": run " in line]
    listed_models = [line.split(":")[0].strip() for line in model_lines]
    assert listed_models == list(CONSENSUS_RATERS)
    assert "  llama-4-scout: run 15, 5 eval row(s), missing: 4" in printed
    assert "  corpus size: 6 paper(s)" in printed
    assert "Stored" not in printed


# ---------------------------------------------------------------------------
# Happy path (print-only)
# ---------------------------------------------------------------------------

def test_consensus_print_only_happy_path(tmp_path, capsys):
    """Print-only run: coverage, distribution, k-tally with boundary marks,
    statistics, and the pairwise table are printed; nothing is written."""
    db = tmp_path / "t.db"
    _seed_db(db)

    rc = eval_main(
        ["consensus", "--prompt-id", "p1",
         "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db)]
    )

    assert rc == 0
    printed = capsys.readouterr().out

    # COVERAGE block: per-model run ids + the deliberately missing papers.
    assert "COVERAGE" in printed
    assert "  m1: run 11, 7 eval row(s), complete" in printed
    assert "  m2: run 12, 6 eval row(s), missing: 6" in printed
    assert "  m4: run 14, 6 eval row(s), missing: 4" in printed
    assert "  m5: run 15, 6 eval row(s), missing: 4" in printed
    assert "  corpus size: 7 paper(s)" in printed

    # DISTRIBUTION block (amended rule, default --min-kept 2): label
    # counts + k-tally with boundary marks at k = min_kept - 1 / k =
    # min_kept. Paper 3 (k = 2) is kept; paper 7 (k = 1) is out-of-scope.
    assert "DISTRIBUTION (k-rule: kept <=> k >= 2, out-of-scope <=> k <= 1)" in printed
    assert "  kept: 4" in printed
    assert "  out-of-scope: 1" in printed
    assert "  incomplete: 2" in printed
    assert "  k=1: 1  [out-of-scope boundary: k <= 1]" in printed
    assert "  k=2: 1  [kept boundary: k >= 2]" in printed
    assert "  k=3: 1" in printed
    assert "  k=5: 2" in printed
    assert "  k=0: 0" in printed
    assert "  k=4: 0" in printed

    # STATISTICS block: Fleiss (overall + all three classes), Krippendorff.
    assert "STATISTICS" in printed
    assert "5 paper(s)" in printed
    assert "2 incomplete excluded" in printed
    assert "  Fleiss' kappa overall: " in printed
    assert "  Fleiss' kappa per class in-scope: " in printed
    assert "  Fleiss' kappa per class hybrid: " in printed
    assert "  Fleiss' kappa per class out-of-scope: " in printed
    assert "  Krippendorff' alpha: " in printed

    # PAIRWISE block: 10 unordered pairs, one line each + non-zero cells.
    assert "PAIRWISE" in printed
    for a in ("m1", "m2", "m3", "m4", "m5"):
        for b in ("m1", "m2", "m3", "m4", "m5"):
            if a < b:
                assert f"  {a} <-> {b}: agreement " in printed
    assert "    m1=in-scope m2=hybrid: 1" in printed
    # m4/m5 are out-of-scope on papers 2, 3, 7 (all complete).
    assert "    m4=out-of-scope m5=out-of-scope: 3" in printed

    # Print-only: no writes at all.
    with get_connection(db) as conn:
        assert conn.execute("SELECT COUNT(*) FROM llm_consensus_votes").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM llm_consensus").fetchone()[0] == 0
    assert "Stored" not in printed


# ---------------------------------------------------------------------------
# --store path
# ---------------------------------------------------------------------------

def _table_counts(db_path) -> tuple[int, int]:
    with get_connection(db_path) as conn:
        n_votes = conn.execute("SELECT COUNT(*) FROM llm_consensus_votes").fetchone()[0]
        n_consensus = conn.execute("SELECT COUNT(*) FROM llm_consensus").fetchone()[0]
    return n_votes, n_consensus


def test_consensus_store_populates_tables(tmp_path, capsys):
    """--store persists every raw vote row and one consensus row per paper."""
    db = tmp_path / "t.db"
    _seed_db(db)

    rc = eval_main(
        [
            "consensus", "--prompt-id", "p1", "--store",
            "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db),
        ]
    )

    assert rc == 0
    printed = capsys.readouterr().out
    assert "Stored 32 vote row(s) + 7 consensus row(s) for prompt p1." in printed

    n_votes, n_consensus = _table_counts(db)
    assert (n_votes, n_consensus) == (32, 7)

    with get_connection(db) as conn:
        by_paper = {
            row["paper_id"]: (row["n_total"], row["k"], row["consensus_label"])
            for row in conn.execute(
                "SELECT paper_id, n_total, k, consensus_label FROM llm_consensus "
                "WHERE prompt_id = 'p1' ORDER BY paper_id"
            )
        }
    assert by_paper[1] == (5, 5, "kept")
    assert by_paper[2] == (5, 3, "kept")
    assert by_paper[3] == (5, 2, "kept")  # amended rule: k = 2 is kept
    assert by_paper[4] == (3, None, "incomplete")
    assert by_paper[5] == (5, 5, "kept")
    assert by_paper[6] == (4, None, "incomplete")
    assert by_paper[7] == (5, 1, "out-of-scope")

    with get_connection(db) as conn:
        rows = conn.execute(
            "SELECT paper_id, model, run_id, vote FROM llm_consensus_votes "
            "WHERE prompt_id = 'p1' AND paper_id = 2 ORDER BY model"
        ).fetchall()
    assert [(r["model"], r["run_id"], r["vote"]) for r in rows] == [
        ("m1", 11, IN), ("m2", 12, HY), ("m3", 13, IN),
        ("m4", 14, OUT), ("m5", 15, OUT),
    ]


def test_consensus_store_is_idempotent(tmp_path):
    """A second --store run over unchanged data leaves the tables exactly as
    they are (upsert, no duplicate rows)."""
    db = tmp_path / "t.db"
    _seed_db(db)
    for _ in range(2):
        rc = eval_main(
            [
                "consensus", "--prompt-id", "p1", "--store",
                "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db),
            ]
        )
        assert rc == 0

    assert _table_counts(db) == (32, 7)


def test_consensus_store_upsert_updates_changed_votes_in_place(tmp_path):
    """A changed rater vote on re-run updates the vote row AND the resolved
    row in place (no duplicate rows, k and label move with the vote)."""
    db = tmp_path / "t.db"
    _seed_db(db)
    assert eval_main(
        [
            "consensus", "--prompt-id", "p1", "--store",
            "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db),
        ]
    ) == 0

    # m1 flips paper 5 from in-scope to out-of-scope -> k 5 -> 4, still kept
    # (kept at any threshold 1..4).
    with get_connection(db) as conn:
        conn.execute(
            "UPDATE evals SET decision = ? "
            "WHERE run_id = ? AND paper_id = 5",
            (OUT, RUN_IDS["m1"]),
        )
        conn.commit()
    assert eval_main(
        [
            "consensus", "--prompt-id", "p1", "--store",
            "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db),
        ]
    ) == 0

    assert _table_counts(db) == (32, 7)
    with get_connection(db) as conn:
        vote = conn.execute(
            "SELECT vote FROM llm_consensus_votes "
            "WHERE prompt_id = 'p1' AND paper_id = 5 AND model = 'm1'"
        ).fetchone()[0]
        n_in, k, label = conn.execute(
            "SELECT n_in, k, consensus_label FROM llm_consensus "
            "WHERE prompt_id = 'p1' AND paper_id = 5"
        ).fetchone()
    assert vote == OUT
    assert (n_in, k, label) == (4, 4, "kept")


# ---------------------------------------------------------------------------
# Error path: missing rater run
# ---------------------------------------------------------------------------

def test_consensus_missing_rater_run_errors_with_model_name(tmp_path, capsys):
    """A panel model with no eval_runs row: exit 2, one-line stderr naming the
    model, no traceback."""
    db = tmp_path / "t.db"
    _seed_db(db, models=("m1", "m2", "m3", "m4"))  # m5 has no run

    rc = eval_main(
        [
            "consensus", "--prompt-id", "p1",
            "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db),
        ]
    )

    assert rc == 2
    out, err = capsys.readouterr()
    assert "m5" in err
    assert "Traceback" not in err
    assert "Traceback" not in out
    assert _table_counts(db) == (0, 0)


# ---------------------------------------------------------------------------
# --min-kept (Decision 15 k-rule amended 2026-12-16)
# ---------------------------------------------------------------------------

def test_consensus_min_kept_default_is_2():
    """The parser default is the amended MIN_KEPT = 2 (single source of
    truth in src.consensus)."""
    from src.consensus import MIN_KEPT

    assert MIN_KEPT == 2
    args = _build_parser().parse_args(["consensus", "--prompt-id", "p1"])
    assert args.min_kept == 2


def test_consensus_min_kept_flag_accepted_and_out_of_range_rejected():
    """--min-kept is accepted for every valid int in 1..5; out-of-range
    values and non-ints exit 2 with a one-line argparse error."""
    parser = _build_parser()
    for value in ("1", "2", "3", "4", "5"):
        args = parser.parse_args(
            ["consensus", "--prompt-id", "p1", "--min-kept", value]
        )
        assert args.min_kept == int(value)
    for bad in ("0", "6", "99", "-1", "abc"):
        with pytest.raises(SystemExit) as exc:
            parser.parse_args(
                ["consensus", "--prompt-id", "p1", "--min-kept", bad]
            )
        assert exc.value.code == 2


def test_consensus_default_resolves_k2_as_kept(tmp_path, capsys):
    """Amended rule (default): paper 3 (k = 2) resolves 'kept' and paper 7
    (k = 1) resolves 'out-of-scope' — the 2026-12-16 flip of the k = 2
    stratum out -> kept."""
    db = tmp_path / "t.db"
    _seed_db(db)

    rc = eval_main(
        ["consensus", "--prompt-id", "p1", "--store",
         "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db)]
    )

    assert rc == 0
    printed = capsys.readouterr().out
    assert "DISTRIBUTION (k-rule: kept <=> k >= 2, out-of-scope <=> k <= 1)" in printed
    assert "  kept: 4" in printed
    assert "  out-of-scope: 1" in printed
    # Paper 3's k = 2 stratum is auto-kept (17/21/15/12/12-flip analogue in
    # the real corpus); paper 7's k = 1 is the out-of-scope boundary.
    assert "  k=1: 1  [out-of-scope boundary: k <= 1]" in printed
    assert "  k=2: 1  [kept boundary: k >= 2]" in printed
    with get_connection(db) as conn:
        labels = {
            row["paper_id"]: row["consensus_label"]
            for row in conn.execute(
                "SELECT paper_id, consensus_label FROM llm_consensus "
                "WHERE prompt_id = 'p1'"
            )
        }
    assert labels[3] == "kept"
    assert labels[7] == "out-of-scope"


def test_consensus_min_kept_3_reproduces_historical_rule(tmp_path, capsys):
    """An explicit --min-kept 3 reproduces the historical k >= 3 rule:
    paper 3 (k = 2) is out-of-scope again (the pre-2026-12-16 resolution),
    the distribution is kept 3 / out-of-scope 2, and the boundary marks
    move to k = 2 / k = 3."""
    db = tmp_path / "t.db"
    _seed_db(db)

    rc = eval_main(
        ["consensus", "--prompt-id", "p1", "--store", "--min-kept", "3",
         "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db)]
    )

    assert rc == 0
    printed = capsys.readouterr().out
    assert (
        "DISTRIBUTION (k-rule: kept <=> k >= 3, out-of-scope <=> k <= 2)"
        in printed
    )
    assert "  kept: 3" in printed
    assert "  out-of-scope: 2" in printed
    assert "  k=2: 1  [out-of-scope boundary: k <= 2]" in printed
    assert "  k=3: 1  [kept boundary: k >= 3]" in printed
    with get_connection(db) as conn:
        labels = {
            row["paper_id"]: row["consensus_label"]
            for row in conn.execute(
                "SELECT paper_id, consensus_label FROM llm_consensus "
                "WHERE prompt_id = 'p1'"
            )
        }
    assert labels[3] == "out-of-scope"  # historical: k = 2 is out
    assert labels[7] == "out-of-scope"
    assert labels[1] == "kept" and labels[2] == "kept" and labels[5] == "kept"
    # Incomplete handling is identical under both thresholds.
    assert labels[4] == "incomplete" and labels[6] == "incomplete"


def test_consensus_min_kept_store_persists_amended_and_historical(tmp_path):
    """--store under the amended default persists k = 2 as kept; a second
    run with --min-kept 3 re-resolves the same rows in place to the
    historical labels (upsert, no duplicates)."""
    db = tmp_path / "t.db"
    _seed_db(db)

    assert eval_main(
        ["consensus", "--prompt-id", "p1", "--store",
         "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db)]
    ) == 0
    with get_connection(db) as conn:
        k2_label = conn.execute(
            "SELECT consensus_label FROM llm_consensus "
            "WHERE prompt_id = 'p1' AND paper_id = 3"
        ).fetchone()[0]
    assert k2_label == "kept"

    assert eval_main(
        ["consensus", "--prompt-id", "p1", "--store", "--min-kept", "3",
         "--models", "m1", "m2", "m3", "m4", "m5", "--db", str(db)]
    ) == 0
    assert _table_counts(db) == (32, 7)  # upsert: no duplicate rows
    with get_connection(db) as conn:
        k2_label = conn.execute(
            "SELECT consensus_label FROM llm_consensus "
            "WHERE prompt_id = 'p1' AND paper_id = 3"
        ).fetchone()[0]
        incomplete = conn.execute(
            "SELECT paper_id FROM llm_consensus "
            "WHERE prompt_id = 'p1' AND consensus_label = 'incomplete' "
            "ORDER BY paper_id"
        ).fetchall()
    assert k2_label == "out-of-scope"
    assert [row["paper_id"] for row in incomplete] == [4, 6]

"""Decision 15: LLM-consensus computation and agreement statistics.

Implements the consensus design locked in ``docs/design_decisions.md``
(Decision 15): 5 family-distinct LLM raters (``qwen38-27b``,
``gemma4-31b-it``, ``gpt-oss-120b``, ``mistral-small-4``,
``llama-4-scout``) each vote on every paper of the corpus using one
designated screening prompt; ``nemotron-3-super`` is excluded from the
rater panel per Decision 18. The per-paper consensus is resolved by the
**k-rule**:

- ``k = n_in + n_hybrid`` (the number of "physical" votes;
  out-of-scope votes = 5 - k),
- ``kept``         <=> n_total = 5 and k >= ``MIN_KEPT`` (amended
  2026-12-16: ``MIN_KEPT`` = 2; the pre-amendment rule was k >= 3),
- ``out-of-scope`` <=> n_total = 5 and k < ``MIN_KEPT`` (amended:
  k <= 1; the pre-amendment rule was k <= 2),
- ``incomplete``   <=> n_total < 5 (a rater run is missing the paper,
  e.g. the known llama-4-scout p3 gap at paper 4973). The k-rule is
  defined for exactly 5 raters, so an incomplete paper is never
  silently resolved and ``k`` stays NULL.

The rule is *total* for any keep threshold: it resolves all 21 distinct
order-insensitive vote splits of 5 votes, including ``2-2-1`` (no
majority), where n_in = 2, n_hybrid = 2, n_out = 1 gives k = 4 -> kept.

Per the user's 2026-12-14 direction the consensus is computed for all 5
prompts (p1-p5) for comparison; **p1** is the recommended designated
prompt (``DESIGNATED_PROMPT``) to record.

The agreement diagnostics required by Decision 15 item 5 -- Fleiss'
kappa (overall and per class), the pairwise 3x3 rater confusion
matrices, and Krippendorff's alpha as a robustness check -- are
computed on the **raw votes, never on the resolved labels**, and only
over papers carrying a vote from *every* rater; papers with a missing
rater are excluded from the statistics and reported as
``n_excluded_incomplete``.

Persistence targets the v9 tables (``llm_consensus_votes``,
``llm_consensus``) created by ``src/db_schema.py`` migration 9. All
statistics are hand-implemented with the standard library (no
numpy/scipy). No CLI in this module; the ``puf`` entry point is added
in a later step.

Usage:
    from src.consensus import (
        collect_votes,
        find_rater_run,
        fleiss_kappa,
        krippendorff_alpha,
        pairwise_confusion,
        resolve_corpus,
        store_consensus,
    )
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass, field
from itertools import combinations

__all__ = [
    "ALLOWED_VOTES",
    "CONSENSUS_RATERS",
    "DESIGNATED_PROMPT",
    "DESIGNATED_PROMPTS",
    "CoverageReport",
    "MIN_KEPT",
    "ModelCoverage",
    "apply_k_rule",
    "collect_votes",
    "fisher_exact",
    "find_rater_run",
    "fleiss_kappa",
    "holm_bonferroni",
    "krippendorff_alpha",
    "mann_whitney_u",
    "mcnemar",
    "pairwise_confusion",
    "resolve_corpus",
    "shannon_entropy",
    "store_consensus",
]

#: The three raw vote labels (matches the CHECK constraints in the schema).
ALLOWED_VOTES: tuple[str, ...] = ("in-scope", "out-of-scope", "hybrid")

#: Designated prompts p1-p5; all five are computed for comparison.
DESIGNATED_PROMPTS: tuple[str, ...] = ("p1", "p2", "p3", "p4", "p5")

#: User-directed (2026-12-14) recommended designated prompt.
DESIGNATED_PROMPT: str = "p1"

#: The Decision-15 LLM-consensus rater panel (Decision 15 item 1: 5 models
#: from 5 distinct families; Decision 18: ``nemotron-3-super`` excluded and
#: replaced by ``llama-4-scout``). Single source of truth for the panel —
#: the ``puf eval consensus`` CLI defaults to this tuple and never
#: hardcodes a second copy.
CONSENSUS_RATERS: tuple[str, ...] = (
    "qwen38-27b",
    "gemma4-31b-it",
    "gpt-oss-120b",
    "mistral-small-4",
    "llama-4-scout",
)

#: Decision-15 k-rule keep threshold as amended 2026-12-16 (user-directed
#: recall maximization); the pre-amendment rule was 3. Valid range 1..5
#: for the 5-rater panel.
MIN_KEPT: int = 2


@dataclass(frozen=True)
class ModelCoverage:
    """Per-rater coverage for one prompt.

    ``run_id`` is the ``eval_runs`` row the votes were read from and
    ``n_rows`` the number of eval rows in that run. ``missing_paper_ids``
    lists the corpus papers with no eval row in that run (ascending), so
    gaps (e.g. llama-4-scout p3 missing paper 4973) are explicit, never
    silent.
    """

    model: str
    run_id: int
    n_rows: int
    missing_paper_ids: list[int] = field(default_factory=list)


@dataclass(frozen=True)
class CoverageReport:
    """Coverage of the rater runs over the full corpus for one prompt."""

    prompt_id: str
    n_corpus_papers: int
    models: dict[str, ModelCoverage]


def _validate_prompt_id(prompt_id: str) -> str:
    if not isinstance(prompt_id, str) or prompt_id not in DESIGNATED_PROMPTS:
        raise ValueError(
            f"prompt_id must be one of {', '.join(DESIGNATED_PROMPTS)}, "
            f"got {prompt_id!r}"
        )
    return prompt_id


def find_rater_run(conn: sqlite3.Connection, model: str, prompt_id: str) -> int:
    """Locate the consensus rater run in ``eval_runs``.

    Matches ``method='llm'``, ``model``, ``prompt_id``,
    ``temperature=0.0``, ``run_index=1`` -- the unique run key of the
    screening grid.

    Args:
        conn: Database connection with an ``eval_runs`` table.
        model: Rater model name.
        prompt_id: Designated prompt, one of p1-p5.

    Returns:
        The ``eval_runs.id`` of the matching run.

    Raises:
        ValueError: if the run is not found, if ``prompt_id`` is not a
            designated prompt, or if more than one run matches
            (ambiguous key).
    """
    _validate_prompt_id(prompt_id)
    rows = conn.execute(
        """
        SELECT id FROM eval_runs
        WHERE method = 'llm'
          AND model = ?
          AND prompt_id = ?
          AND temperature = 0.0
          AND run_index = 1
        ORDER BY id
        """,
        (model, prompt_id),
    ).fetchall()
    if len(rows) == 0:
        raise ValueError(
            f"no screening run for model {model!r} at prompt_id "
            f"{prompt_id!r} (method='llm', temperature=0.0, run_index=1)"
        )
    if len(rows) > 1:
        raise ValueError(
            f"ambiguous: {len(rows)} screening runs match model {model!r} "
            f"at prompt_id {prompt_id!r} (ids: {[row[0] for row in rows]})"
        )
    return rows[0][0]


def collect_votes(
    conn: sqlite3.Connection, models: list[str], prompt_id: str
) -> tuple[dict[int, dict[str, str]], CoverageReport]:
    """Collect the raw rater votes for one designated prompt.

    Issues exactly one SQL query per rater run (5 total for the full
    panel; the panel covers ~25k rows, so no per-row queries) plus one
    corpus-id query.

    Args:
        conn: Database connection (migrated schema, v9 consensus tables).
        models: The rater models, in any order, without duplicates.
        prompt_id: Designated prompt, one of p1-p5.

    Returns:
        ``(votes, coverage_report)`` where ``votes`` maps
        ``paper_id -> {model: vote_label}`` for every corpus paper with
        at least one vote (papers missing from a rater run simply lack
        that model's key) and ``coverage_report`` reports per-model run
        id and row count plus the explicit list of missing paper_ids per
        model.

    Raises:
        ValueError: if ``models`` is empty or contains duplicates, if
            ``prompt_id`` is not a designated prompt, if a model has no
            matching rater run, or if an eval row carries a vote label
            outside the three raw vote labels.
    """
    _validate_prompt_id(prompt_id)
    if not models:
        raise ValueError("models must be a non-empty list")
    if len(set(models)) != len(models):
        raise ValueError(f"duplicate model names in {models!r}")

    corpus_ids = [
        row[0] for row in conn.execute("SELECT id FROM papers ORDER BY id")
    ]
    coverage: dict[str, ModelCoverage] = {}
    votes_by_paper: dict[int, dict[str, str]] = {}
    for model in models:
        run_id = find_rater_run(conn, model, prompt_id)
        rows = conn.execute(
            """
            SELECT paper_id, decision FROM evals
            WHERE run_id = ? ORDER BY paper_id
            """,
            (run_id,),
        ).fetchall()
        votes: dict[int, str] = {}
        for paper_id, decision in rows:
            if decision not in ALLOWED_VOTES:
                raise ValueError(
                    f"vote {decision!r} from run {run_id} is not one of "
                    f"{', '.join(ALLOWED_VOTES)}"
                )
            votes[paper_id] = decision
            votes_by_paper.setdefault(paper_id, {})[model] = decision
        present = set(votes)
        coverage[model] = ModelCoverage(
            model=model,
            run_id=run_id,
            n_rows=len(rows),
            missing_paper_ids=[pid for pid in corpus_ids if pid not in present],
        )
    report = CoverageReport(
        prompt_id=prompt_id, n_corpus_papers=len(corpus_ids), models=coverage
    )
    return votes_by_paper, report


def apply_k_rule(
    votes_per_paper: dict[str, str], min_kept: int = MIN_KEPT
) -> dict[str, object]:
    """Apply the Decision 15 k-rule to one paper's votes.

    Pure function: ``{model: vote_label}`` -> ``{'n_in', 'n_hybrid',
    'n_out', 'n_total', 'k', 'consensus_label'}`` per the schema
    semantics:

    - ``k = n_in + n_hybrid``, or ``None`` when ``n_total != 5``;
    - ``kept``         <=> n_total = 5 and k >= ``min_kept``;
    - ``out-of-scope`` <=> n_total = 5 and k < ``min_kept``;
    - ``incomplete``   <=> n_total < 5 (never an exception, never a
      silent resolution).

    The default ``min_kept`` is :data:`MIN_KEPT` = 2 (the k-rule as
    amended 2026-12-16; the pre-amendment rule was k >= 3). The rule is
    total over all 21 order-insensitive vote splits for any threshold;
    e.g. ``2-2-1`` (n_in=2, n_hybrid=2, n_out=1) gives k = 4 -> kept.

    Args:
        votes_per_paper: One paper's raw votes, ``model -> vote_label``.
        min_kept: Keep threshold for k; an int in 1..5.

    Returns:
        The six k-rule fields plus the consensus label.

    Raises:
        ValueError: if ``votes_per_paper`` is not a dict or contains a
            vote label other than the three raw vote labels, or if
            ``min_kept`` is not an int in 1..5.
    """
    if (
        isinstance(min_kept, bool)
        or not isinstance(min_kept, int)
        or not 1 <= min_kept <= 5
    ):
        raise ValueError(
            "min_kept must be an int in 1..5 (keep threshold for the "
            f"5-rater k-rule), got {min_kept!r}"
        )
    if not isinstance(votes_per_paper, dict):
        raise ValueError(
            "votes_per_paper must be a {model: vote_label} dict, "
            f"got {type(votes_per_paper).__name__}"
        )
    n_in = n_hybrid = n_out = 0
    for model, vote in votes_per_paper.items():
        if vote not in ALLOWED_VOTES:
            raise ValueError(
                f"unknown vote label {vote!r} for model {model!r}; "
                f"expected one of {', '.join(ALLOWED_VOTES)}"
            )
        if vote == "in-scope":
            n_in += 1
        elif vote == "hybrid":
            n_hybrid += 1
        else:  # 'out-of-scope'
            n_out += 1
    n_total = n_in + n_hybrid + n_out
    if n_total != 5:
        return {
            "n_in": n_in,
            "n_hybrid": n_hybrid,
            "n_out": n_out,
            "n_total": n_total,
            "k": None,
            "consensus_label": "incomplete",
        }
    k = n_in + n_hybrid
    return {
        "n_in": n_in,
        "n_hybrid": n_hybrid,
        "n_out": n_out,
        "n_total": n_total,
        "k": k,
        "consensus_label": "kept" if k >= min_kept else "out-of-scope",
    }


def resolve_corpus(
    votes: dict[int, dict[str, str]], min_kept: int = MIN_KEPT
) -> list[dict[str, object]]:
    """Resolve the consensus for every paper in ``votes``.

    Args:
        votes: ``paper_id -> {model: vote_label}`` as returned by
            :func:`collect_votes` (papers with fewer than all 5 votes
            are resolved as ``incomplete``).
        min_kept: Keep threshold for the k-rule (see
            :func:`apply_k_rule`); defaults to :data:`MIN_KEPT` = 2.

    Returns:
        Row dicts for ``llm_consensus`` (``paper_id`` plus the six
        computed fields), sorted by ``paper_id`` ascending.
    """
    rows = [
        {"paper_id": paper_id, **apply_k_rule(votes_by_model, min_kept)}
        for paper_id, votes_by_model in votes.items()
    ]
    rows.sort(key=lambda row: row["paper_id"])
    return rows


def store_consensus(
    conn: sqlite3.Connection,
    prompt_id: str,
    votes: dict[int, dict[str, str]],
    resolved: list[dict[str, object]],
    run_ids: dict[str, int],
) -> None:
    """Upsert raw votes and resolved consensus rows in ONE transaction.

    Idempotent: votes upsert on ``UNIQUE(paper_id, prompt_id, model)``
    (``DO UPDATE SET vote, run_id``) and resolved rows upsert on
    ``UNIQUE(paper_id, prompt_id)``
    (``DO UPDATE SET n_in, n_hybrid, n_out, n_total, k,
    consensus_label``), so re-running over the same data leaves the
    tables unchanged (no duplicate rows) and a changed vote or
    re-resolution updates the rows in place. The whole write is a single
    transaction: it either fully commits or fully rolls back.

    Args:
        conn: Database connection (v9 consensus tables).
        prompt_id: Designated prompt, one of p1-p5.
        votes: ``paper_id -> {model: vote_label}`` (raw votes to persist).
        resolved: Row dicts from :func:`resolve_corpus` covering the
            same papers as ``votes``.
        run_ids: ``model -> eval_runs.id`` provenance for each model
            appearing in ``votes``.

    Raises:
        ValueError: if ``prompt_id`` is invalid, ``run_ids`` lacks a
            model present in ``votes``, or ``resolved`` does not cover
            the same papers as ``votes``.
    """
    _validate_prompt_id(prompt_id)
    models_seen = {model for by_model in votes.values() for model in by_model}
    missing_run_ids = models_seen - set(run_ids)
    if missing_run_ids:
        raise ValueError(
            f"run_ids missing provenance for model(s): {sorted(missing_run_ids)}"
        )
    if len(resolved) != len(votes):
        raise ValueError(
            f"resolved has {len(resolved)} rows but votes has "
            f"{len(votes)} papers"
        )

    vote_rows = [
        (paper_id, prompt_id, model, run_ids[model], decision)
        for paper_id, by_model in votes.items()
        for model, decision in by_model.items()
    ]
    consensus_rows = [
        (
            int(row["paper_id"]),
            prompt_id,
            int(row["n_in"]),
            int(row["n_hybrid"]),
            int(row["n_out"]),
            int(row["n_total"]),
            None if row["k"] is None else int(row["k"]),
            str(row["consensus_label"]),
        )
        for row in resolved
    ]
    with conn:
        conn.executemany(
            """
            INSERT INTO llm_consensus_votes
                (paper_id, prompt_id, model, run_id, vote)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (paper_id, prompt_id, model)
            DO UPDATE SET vote = excluded.vote, run_id = excluded.run_id
            """,
            vote_rows,
        )
        conn.executemany(
            """
            INSERT INTO llm_consensus
                (paper_id, prompt_id, n_in, n_hybrid, n_out, n_total, k,
                 consensus_label)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT (paper_id, prompt_id)
            DO UPDATE SET
                n_in = excluded.n_in,
                n_hybrid = excluded.n_hybrid,
                n_out = excluded.n_out,
                n_total = excluded.n_total,
                k = excluded.k,
                consensus_label = excluded.consensus_label
            """,
            consensus_rows,
        )


def _complete_vote_sets(
    votes: dict[int, dict[str, str]], models: list[str]
) -> tuple[list[list[str]], int]:
    """Split ``votes`` into complete papers and an incomplete count.

    A paper is *complete* only if it carries a vote from every model in
    ``models``; anything else (including papers with no votes at all)
    is excluded from the statistics and counted in
    ``n_excluded_incomplete``.

    Args:
        votes: ``paper_id -> {model: vote_label}``.
        models: The raters a paper must have voted on to count.

    Returns:
        ``(vote_lists, n_excluded)`` where ``vote_lists`` holds one list
        of rater votes (in ``models`` order) per complete paper.

    Raises:
        ValueError: if ``models`` is empty or contains duplicates.
    """
    if not models:
        raise ValueError("models must be a non-empty list")
    if len(set(models)) != len(models):
        raise ValueError(f"duplicate model names in {models!r}")
    vote_lists: list[list[str]] = []
    n_excluded = 0
    for by_model in votes.values():
        try:
            vote_lists.append([by_model[model] for model in models])
        except KeyError:
            n_excluded += 1
    return vote_lists, n_excluded


def _fleiss_counts(vote_lists: list[list[str]]) -> tuple[int, int, float]:
    """Core of the Fleiss kappa formula, given per-paper vote lists.

    With ``m`` raters and ``n`` papers:
    ``p = mean_i [ sum_c n_ic^2 - m ] / [ m (m - 1) ]`` and
    ``p_e = mean_c [ (sum_i n_ic) / N ]^2`` with ``N = m * n``;
    ``kappa = (p - p_e) / (1 - p_e)``.

    Args:
        vote_lists: One list of rater votes per paper (raters aligned).

    Returns:
        ``(n_papers, n_raters, kappa)``. Kappa is 1.0 by convention when
        ``p == p_e == 1.0`` (perfect agreement on a single category
        everywhere makes the kappa fraction 0/0; 1.0 is the limit).

    Raises:
        ValueError: if there are fewer than 2 raters.
    """
    n_papers = len(vote_lists)
    n_raters = len(vote_lists[0])
    if n_raters < 2:
        raise ValueError("Fleiss kappa requires at least 2 raters")
    N = n_papers * n_raters
    per_paper_term = 0
    marginal: dict[str, int] = {}
    for vote_list in vote_lists:
        counts: dict[str, int] = {}
        for vote in vote_list:
            counts[vote] = counts.get(vote, 0) + 1
            marginal[vote] = marginal.get(vote, 0) + 1
        per_paper_term += sum(c * c for c in counts.values()) - n_raters
    p = per_paper_term / (n_papers * n_raters * (n_raters - 1))
    p_e = sum(total * total for total in marginal.values()) / (N * N)
    if p == 1.0 and p_e == 1.0:
        kappa = 1.0
    else:
        kappa = (p - p_e) / (1.0 - p_e)
    return n_papers, n_raters, kappa


def fleiss_kappa(
    votes: dict[int, dict[str, str]], models: list[str]
) -> dict[str, object]:
    """Overall and per-class Fleiss' kappa over the raw rater votes.

    Computed on the raw votes (never on resolved labels), over papers
    that carry a vote from every model in ``models``; papers missing any
    rater's vote are excluded from the statistics and counted in
    ``n_excluded_incomplete``.

    - **Overall** (3 classes): standard nominal Fleiss kappa
      ``p = mean_i [ sum_c n_ic^2 - n ] / [ n (n - 1) ]`` and
      ``p_e = mean_c [ (sum_i n_ic) / N ]^2``,
      ``kappa = (p - p_e) / (1 - p_e)``.
    - **Per class** (one binary kappa per class c): each rater's vote is
      mapped to ``{c, not-c}`` and the same Fleiss formula is applied
      with 2 categories (the standard binary form of Fleiss' kappa).

    Kappa is reported as 1.0 (the limit) when every paper shows perfect
    agreement (``p == p_e == 1.0`` makes the fraction 0/0).

    Args:
        votes: ``paper_id -> {model: vote_label}`` (raw votes).
        models: The raters a paper must have voted on to count.

    Returns:
        ``{'n_papers', 'kappa_overall', 'kappa_per_class', 'n_raters',
        'n_excluded_incomplete'}`` where ``kappa_per_class`` is keyed by
        the three raw vote labels.

    Raises:
        ValueError: if ``models`` is empty or contains duplicates, or if
            no paper is complete.
    """
    vote_lists, n_excluded = _complete_vote_sets(votes, models)
    if not vote_lists:
        raise ValueError("no complete papers (every paper is missing a vote)")
    n_papers, n_raters, kappa_overall = _fleiss_counts(vote_lists)
    kappa_per_class: dict[str, float] = {}
    for cls in ALLOWED_VOTES:
        binary = [
            [cls if vote == cls else "not-c" for vote in vote_list]
            for vote_list in vote_lists
        ]
        _, _, kappa_cls = _fleiss_counts(binary)
        kappa_per_class[cls] = float(kappa_cls)
    return {
        "n_papers": n_papers,
        "kappa_overall": float(kappa_overall),
        "kappa_per_class": kappa_per_class,
        "n_raters": n_raters,
        "n_excluded_incomplete": n_excluded,
    }


def krippendorff_alpha(
    votes: dict[int, dict[str, str]], models: list[str]
) -> float:
    """Krippendorff's alpha (nominal level) over the raw rater votes.

    Hand-implemented via the coincidence matrix (Krippendorff 2013): each
    paper is a *unit* with ``m_u`` raters. For every ordered pair of
    distinct raters ``(i, i')`` in unit ``u`` the coincidence matrix
    accumulates ``o_{v_i, v_i'} += 1 / (m_u - 1)`` where ``v_i`` is
    rater ``i``'s raw vote. Let ``n = sum_{v,v'} o_{vv'}`` (the total
    number of pairable values; ``n = sum_u m_u``) and ``n_v = sum_{v'}
    o_{vv'}`` the marginal of value ``v``. Then, with the nominal
    difference function ``delta(v, v') = 1`` iff ``v != v'``:

    - ``D_o = sum_{v != v'} o_{vv'}`` (observed disagreement, the
      off-diagonal mass),
    - ``D_e = (n^2 - sum_v n_v^2) / (n - 1)`` (expected disagreement
      from the total coincidence counts),
    - ``alpha = 1 - D_o / D_e``.

    Computed on the raw votes, over papers with a vote from every model;
    papers with any missing rater are excluded. Returns 1.0 when there
    is no observed disagreement (perfect agreement).

    Args:
        votes: ``paper_id -> {model: vote_label}`` (raw votes).
        models: The raters a paper must have voted on to count.

    Returns:
        The nominal Krippendorff alpha (a float in ``[-inf, 1]``).

    Raises:
        ValueError: if ``models`` is empty or contains duplicates, if
            fewer than 2 values are pairable in total (``n < 2``, making
            ``D_e`` undefined), or if no paper is complete.
    """
    vote_lists, _ = _complete_vote_sets(votes, models)
    if not vote_lists:
        raise ValueError("no complete papers (every paper is missing a vote)")
    coincidence: dict[tuple[str, str], float] = {}
    for vote_list in vote_lists:
        m_u = len(vote_list)
        if m_u < 2:
            raise ValueError("each paper needs at least 2 raters for alpha")
        unit_weight = 1.0 / (m_u - 1)
        for value_a, value_b in _ordered_pairs(vote_list):
            coincidence[(value_a, value_b)] = (
                coincidence.get((value_a, value_b), 0.0) + unit_weight
            )
    n_total = sum(coincidence.values())
    if n_total < 2:
        raise ValueError("fewer than 2 pairable values; alpha is undefined")
    d_o = sum(mass for (a, b), mass in coincidence.items() if a != b)
    marginal: dict[str, float] = {}
    for (a, _b), mass in coincidence.items():
        marginal[a] = marginal.get(a, 0.0) + mass
    sum_marginal_sq = sum(count * count for count in marginal.values())
    d_e = (n_total * n_total - sum_marginal_sq) / (n_total - 1)
    if d_o == 0.0:
        return 1.0
    return 1.0 - d_o / d_e


def _ordered_pairs(values: list[str]) -> list[tuple[str, str]]:
    """All ordered pairs ``(values[i], values[j])`` with ``i != j``."""
    return [
        (values[i], values[j])
        for i in range(len(values))
        for j in range(len(values))
        if i != j
    ]


def pairwise_confusion(
    votes: dict[int, dict[str, str]], models: list[str]
) -> dict[str, object]:
    """Pairwise 3x3 rater confusion matrices over the raw votes.

    For every unordered rater pair (10 pairs for the 5-rater panel): the
    3x3 cell counts keyed by ``(vote_a, vote_b)`` (only non-zero cells)
    and the per-pair agreement fraction (fraction of papers where the
    two raw votes are equal). Computed on the raw votes, over papers
    with a vote from every model; papers with any missing rater are
    excluded.

    Args:
        votes: ``paper_id -> {model: vote_label}`` (raw votes).
        models: The raters a paper must have voted on to count.

    Returns:
        ``{'matrix': {(a, b): {(vote_a, vote_b): count}}, 'agreement':
        {(a, b): float}, 'n_pairs', 'n_papers'}`` with ``a < b`` (in the
        given ``models`` order) as the pair keys.

    Raises:
        ValueError: if ``models`` is empty or contains duplicates, or if
            no paper is complete.
    """
    vote_lists, _ = _complete_vote_sets(votes, models)
    if not vote_lists:
        raise ValueError("no complete papers (every paper is missing a vote)")
    index = {model: position for position, model in enumerate(models)}
    matrix: dict[tuple[str, str], dict[tuple[str, str], int]] = {}
    agreement: dict[tuple[str, str], float] = {}
    n_papers = len(vote_lists)
    for model_a, model_b in combinations(models, 2):
        ia, ib = index[model_a], index[model_b]
        cells: dict[tuple[str, str], int] = {}
        n_match = 0
        for vote_list in vote_lists:
            vote_a, vote_b = vote_list[ia], vote_list[ib]
            cells[(vote_a, vote_b)] = cells.get((vote_a, vote_b), 0) + 1
            if vote_a == vote_b:
                n_match += 1
        matrix[(model_a, model_b)] = cells
        agreement[(model_a, model_b)] = n_match / n_papers
    return {
        "matrix": matrix,
        "agreement": agreement,
        "n_pairs": len(matrix),
        "n_papers": n_papers,
    }


def _non_negative_int(value: int, name: str) -> int:
    """Validate and return ``value`` as a non-negative ``int``.

    Args:
        value: The value to validate.
        name: A label for the error message (the parameter name).

    Raises:
        ValueError: if ``value`` is a bool, not an ``int``, or negative.
    """
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"{name} must be a non-negative int, got {value!r}")
    return value


def mcnemar(n00: int, n10: int, n01: int, n11: int) -> dict:
    """Two-sided exact McNemar test on a paired 2x2 table of binary decisions.

    ``n10`` = rater A kept & rater B out-of-scope and ``n01`` = rater A
    out-of-scope & rater B kept (the two discordant cells); ``n00`` /
    ``n11`` are the concordant cells and enter only the table, never the
    statistic, since McNemar conditions on the ``m = n10 + n01``
    discordant pairs.

    Formulas (the exact test is the primary statistic):

    - ``p_exact = min(1.0, 2 * sum_{i=0}^{min(n10,n01)} C(m, i) / 2^m)``,
      ``m = n10 + n01``; ``p_exact = 1.0`` when ``m == 0``.
    - ``p_chi2_cc = (|n10 - n01| - 1)^2 / m`` when ``m > 0`` (continuity
      correction), else ``1.0``; reported for cross-check only.

    Args:
        n00: Concordant cell (A kept, B kept).
        n10: Discordant cell (A kept, B out-of-scope).
        n01: Discordant cell (A out-of-scope, B kept).
        n11: Concordant cell (A out-of-scope, B out-of-scope).

    Returns:
        ``{'n10', 'n01', 'n_discordant' (= n10 + n01), 'p_exact',
        'p_chi2_cc', 'method': 'exact'}``.

    Raises:
        ValueError: if any cell is not a non-negative int.
    """
    n00 = _non_negative_int(n00, "n00")
    n10 = _non_negative_int(n10, "n10")
    n01 = _non_negative_int(n01, "n01")
    n11 = _non_negative_int(n11, "n11")
    m = n10 + n01
    if m == 0:
        p_exact = 1.0
        p_chi2_cc = 1.0
    else:
        tail = sum(math.comb(m, i) for i in range(min(n10, n01) + 1))
        p_exact = min(1.0, 2 * tail / (2 ** m))
        p_chi2_cc = (abs(n10 - n01) - 1) ** 2 / m
    return {
        "n10": n10,
        "n01": n01,
        "n_discordant": m,
        "p_exact": p_exact,
        "p_chi2_cc": p_chi2_cc,
        "method": "exact",
    }


def fisher_exact(a: int, b: int, c: int, d: int) -> dict:
    """Two-sided Fisher exact test on the 2x2 table ``[[a, b], [c, d]]``.

    Rows are the two groups and columns the two outcomes. With margins
    ``n1 = a + b`` and ``n2 = c + d`` (row totals), ``K1 = a + c`` and
    ``K2 = b + d`` (column totals), ``N = n1 + n2`` and the observed
    cell ``x = a``:

    - ``P(x) = C(K1, x) * C(K2, n1 - x) / C(N, n1)`` (hypergeometric),
      evaluated in log-space via ``math.lgamma``.
    - Two-sided ``p_value`` = the sum of ``P(x')`` over every feasible
      ``x'`` in ``[max(0, n1 - K2), min(n1, K1)]`` satisfying
      ``P(x') <= P(x_observed) * (1 + 1e-12)``.
    - ``odds_ratio = a*d / (b*c)``; ``math.inf`` when ``b*c == 0`` and
      ``a*d > 0``, and ``0.0`` when ``a*d == 0``.

    Args:
        a, b, c, d: The four non-negative table cells.

    Returns:
        ``{'table': [[a, b], [c, d]], 'p_value': float,
        'odds_ratio': float}``.

    Raises:
        ValueError: if any cell is not a non-negative int, or if a row
            sum or a column sum is 0 (degenerate table).
    """
    a = _non_negative_int(a, "a")
    b = _non_negative_int(b, "b")
    c = _non_negative_int(c, "c")
    d = _non_negative_int(d, "d")
    n1 = a + b
    n2 = c + d
    k1 = a + c
    k2 = b + d
    if n1 == 0 or n2 == 0 or k1 == 0 or k2 == 0:
        raise ValueError(
            "fisher_exact requires both row sums and both column sums > 0, "
            f"got table [[{a}, {b}], [{c}, {d}]]"
        )
    n = n1 + n2
    log_denom = (
        math.lgamma(n + 1) - math.lgamma(n1 + 1) - math.lgamma(n - n1 + 1)
    )

    def log_prob(x: int) -> float:
        return (
            math.lgamma(k1 + 1) - math.lgamma(x + 1) - math.lgamma(k1 - x + 1)
            + math.lgamma(k2 + 1) - math.lgamma(n1 - x + 1)
            - math.lgamma(k2 - n1 + x + 1)
            - log_denom
        )

    log_observed = log_prob(a)
    threshold = log_observed + math.log(1.0 + 1e-12)
    p_value = 0.0
    for x in range(max(0, n1 - k2), min(n1, k1) + 1):
        if log_prob(x) <= threshold:
            p_value += math.exp(log_prob(x))
    a_d = a * d
    b_c = b * c
    if b_c == 0 and a_d > 0:
        odds_ratio = math.inf
    elif a_d == 0:
        odds_ratio = 0.0
    else:
        odds_ratio = a_d / b_c
    return {
        "table": [[a, b], [c, d]],
        "p_value": p_value,
        "odds_ratio": odds_ratio,
    }


def mann_whitney_u(sample_a: list[float], sample_b: list[float]) -> dict:
    """Mann-Whitney U with the normal approximation and tie correction.

    Both samples are pooled and ranked with average ranks for ties. Let
    ``n1 = len(sample_a)``, ``n2 = len(sample_b)``, ``n = n1 + n2``:

    - ``U_a = R_a - n1(n1 + 1)/2`` where ``R_a`` is the sum of the ranks
      of the ``sample_a`` values; ``U_b`` analogously; ``U = min(U_a,
      U_b)``.
    - ``mu = n1*n2/2``.
    - ``sigma = sqrt(n1*n2/12 * (n + 1 - T/(n*(n-1))))`` where
      ``T = sum over tie groups (t^3 - t)`` (the tie correction).
    - ``z = (U - mu + 0.5*sign(mu - U)) / sigma`` (continuity
      correction); when ``sigma == 0`` report ``z = 0.0`` and
      ``p_value = 1.0``.
    - Two-sided ``p_value = 2 * (1 - Phi(|z|))`` with
      ``Phi(z) = 0.5 * (1 + erf(z / sqrt(2)))``.
    - ``rank_biserial_r = 1 - 2*U / (n1*n2)`` (effect size).

    Args:
        sample_a: First sample (non-empty).
        sample_b: Second sample (non-empty).

    Returns:
        ``{'n_a', 'n_b', 'u', 'z', 'p_value', 'rank_biserial_r'}``.

    Raises:
        ValueError: if either sample is empty.
    """
    if not sample_a:
        raise ValueError("sample_a must be non-empty")
    if not sample_b:
        raise ValueError("sample_b must be non-empty")
    n1 = len(sample_a)
    n2 = len(sample_b)
    n = n1 + n2
    tagged = [(value, 0) for value in sample_a] + [
        (value, 1) for value in sample_b
    ]
    tagged.sort(key=lambda pair: pair[0])
    rank_sums = [0.0, 0.0]
    i = 0
    while i < n:
        j = i
        while j + 1 < n and tagged[j + 1][0] == tagged[i][0]:
            j += 1
        average_rank = (i + 1 + j + 1) / 2.0
        for k in range(i, j + 1):
            rank_sums[tagged[k][1]] += average_rank
        i = j + 1
    u_a = rank_sums[0] - n1 * (n1 + 1) / 2.0
    u_b = rank_sums[1] - n2 * (n2 + 1) / 2.0
    u = min(u_a, u_b)
    frequency: dict[float, int] = {}
    for value, _group in tagged:
        frequency[value] = frequency.get(value, 0) + 1
    tie_term = sum(t ** 3 - t for t in frequency.values())
    mu = n1 * n2 / 2.0
    sigma = math.sqrt(n1 * n2 / 12.0 * (n + 1 - tie_term / (n * (n - 1))))
    if sigma == 0.0:
        z = 0.0
        p_value = 1.0
    else:
        if mu > u:
            sign = 1.0
        elif mu < u:
            sign = -1.0
        else:
            sign = 0.0
        z = (u - mu + 0.5 * sign) / sigma
        p_value = 2.0 * (1.0 - 0.5 * (1.0 + math.erf(abs(z) / math.sqrt(2.0))))
    return {
        "n_a": n1,
        "n_b": n2,
        "u": u,
        "z": z,
        "p_value": p_value,
        "rank_biserial_r": 1.0 - 2.0 * u / (n1 * n2),
    }


def holm_bonferroni(
    p_values: list[float], labels: list[str] | None = None, alpha: float = 0.05
) -> list[dict]:
    """Holm-Bonferroni step-down multiple-comparison adjustment.

    The ``p``-values are sorted ascending and the ``j``-th smallest
    (``0``-based) receives ``p_adjusted = min(1.0, (n - j) * p_j)``; a
    running maximum over the ordered list enforces monotonicity (each
    adjusted ``p`` is >= the one before it). Results are returned in the
    original input order. ``significant`` is ``p_adjusted <= alpha``.

    Args:
        p_values: The raw ``p``-values (any order).
        labels: Optional labels, one per ``p_value`` (same order); when
            ``None`` the index strings ``"0".."n-1"`` are used.
        alpha: Significance level (default ``0.05``).

    Returns:
        A list (input order) of ``{'label', 'p_raw', 'p_adjusted',
        'significant'}``.

    Raises:
        ValueError: if ``labels`` is provided but its length differs
            from ``p_values``.
    """
    n = len(p_values)
    if labels is None:
        label_list = [str(index) for index in range(n)]
    else:
        if len(labels) != n:
            raise ValueError(
                "labels must have the same length as p_values "
                f"({n}), got {len(labels)}"
            )
        label_list = list(labels)
    adjusted = [0.0] * n
    running_max = 0.0
    for j, index in enumerate(sorted(range(n), key=lambda i: p_values[i])):
        running_max = max(running_max, (n - j) * p_values[index])
        adjusted[index] = min(1.0, running_max)
    return [
        {
            "label": label_list[i],
            "p_raw": p_values[i],
            "p_adjusted": adjusted[i],
            "significant": adjusted[i] <= alpha,
        }
        for i in range(n)
    ]


def shannon_entropy(counts: dict[str, int]) -> float:
    """Shannon entropy of a category count vector, in bits.

    ``H = -sum_c (n_c / N) * log2(n_c / N)`` with ``N = sum of counts``;
    categories with zero count contribute nothing (``0 * log(0) = 0``).

    Args:
        counts: ``label -> count``; every count a non-negative int.

    Returns:
        The entropy in bits.

    Raises:
        ValueError: if ``counts`` is empty, ``N == 0``, or any count is
            negative or not an int.
    """
    if not counts:
        raise ValueError("counts must be a non-empty dict")
    for value in counts.values():
        _non_negative_int(value, "count")
    total = sum(counts.values())
    if total == 0:
        raise ValueError("counts must sum to a positive total (got 0)")
    entropy = 0.0
    for count in counts.values():
        if count > 0:
            probability = count / total
            entropy -= probability * math.log2(probability)
    return entropy

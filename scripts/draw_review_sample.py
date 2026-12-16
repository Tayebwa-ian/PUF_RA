"""Draw the stratified human-review sample (RQ0 reference standard, TASK-035).

Implements the pre-registered RQ0 protocol in ``docs/review_sample_protocol.md``
(locked design 2026-12-15; strata re-baselined under the amended k-rule
2026-12-16, TASK-035 S9b2):

- Strata are defined by the p1 ensemble k-value (``llm_consensus``,
  ``prompt_id='p1'``) under the AMENDED k-rule (kept <=> k >= 2):
  ``kept`` (k >= 2, fully sampled), ``boundary_k1`` (k = 1, fully sampled),
  ``out_of_scope`` (k = 0, SRS of ``n_o``).
- The 50-paper gold (``ground_truth_consensus``) is FROZEN to baseline
  threshold tuning and EXCLUDED from the pool (Decision 21); gold integrity is
  hard-verified before any write.
- The O-stratum draw is a SEEDED PERMUTATION (``random.Random(seed)``
  shuffle of the sorted O pool, first ``n_o`` taken) so a later up-tier
  (larger ``n_o``) is a simple extension of the same draw, never a re-draw.
- Reviewer blinding: the instrument CSV carries only the anonymized row
  index (S001... in a SEEDED-SHUFFLED order over the whole sample, drawn on
  the same seed stream), the paper title, and the abstract — exactly as
  stored. The key (index -> paper_id, stratum, k, the 5 raters' p1 votes,
  ensemble label) lives in the committed manifest JSON, held by the analyst
  only.

Re-baselining (deliberate FULL REPLACEMENT): under the amended k-rule the
strata moved, so this draw REPLACES the drawn prompt's ``review_sample`` rows
wholesale rather than upserting. No human labels have been ingested yet, so
the replacement loses nothing; the old rows' provenance lives in git history.

Read discipline: ALL database reads go through a read-only connection
(``sqlite3.connect("file:<db>?mode=ro", uri=True)``). The single write is the
``review_sample`` full replacement, performed on a normal read-write connection
ONLY after every invariant passes, following the repo's normal migration path
(``src.db_schema.ensure_schema``). ``--dry-run`` runs the full check + draw +
artifact write but performs no database write.

Determinism: two runs against the same database with the same parameters
produce byte-identical manifest JSON and blinded CSV except for the
``drawn_at`` timestamp (UTC, second resolution); tests compare the manifests
with ``drawn_at`` excluded.

Usage:
    python scripts/draw_review_sample.py --db results.db --out-dir data/analysis
        [--n-o 131] [--seed 42] [--dry-run]
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import random
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.consensus import CONSENSUS_RATERS  # noqa: E402
from src.db import get_connection  # noqa: E402
from src.db_schema import ensure_schema, table_exists  # noqa: E402

#: Gold integrity expectation (mirrors ``GOLD_EXPECTED`` and the 50-row size
#: check in ``scripts/consensus_analysis.py::load_gold`` — that function sits
#: behind a module that imports the full analysis toolchain, so the four-query
#: check is duplicated here rather than imported).
GOLD_SIZE_EXPECTED = 50
GOLD_CLASS_COUNTS: dict[str, int] = {
    "in-scope": 16,
    "hybrid": 15,
    "out-of-scope": 19,
    "disagree": 0,
}

#: Locked p1 consensus expectation (verified corpus-wide before any draw).
P1_EXPECTED_COMPLETE = 4992
P1_EXPECTED_K_TALLY: dict[str, int] = {
    "k0": 4808,
    "k1": 116,
    "k2": 17,
    "k3": 6,
    "k4": 7,
    "k5": 38,
}

#: Locked pool total after gold exclusion (K2_pool + B1_pool + O_pool).
POOL_TOTAL_EXPECTED = 4942

#: Locked corpus stratum counts under the amended k-rule (derived from the
#: locked p1 k-tally): K2 = k >= 2, B1 = k == 1, O = k == 0.
K2_CORPUS = sum(P1_EXPECTED_K_TALLY[k] for k in ("k2", "k3", "k4", "k5"))
B1_CORPUS = P1_EXPECTED_K_TALLY["k1"]
O_CORPUS = P1_EXPECTED_K_TALLY["k0"]

#: Reviewer-visible stratum names (``review_sample.stratum`` CHECK values, v11).
STRATUM_KEPT = "kept"
STRATUM_BOUNDARY = "boundary_k1"
STRATUM_OUT = "out_of_scope"


def open_readonly(db_path: Path) -> sqlite3.Connection:
    """Open ``db_path`` read-only (hard error if the file is missing)."""
    if not db_path.is_file():
        raise FileNotFoundError(f"database not found: {db_path}")
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def _fail(message: str) -> None:
    raise RuntimeError(f"review-sample draw invariant violated: {message}")


def _stratum_for_k(k: int) -> str:
    """Internal pool key for a p1 k-value under the amended rule."""
    if k >= 2:
        return "K2"
    if k == 1:
        return "B1"
    return "O"


def verify_gold_integrity(conn: sqlite3.Connection) -> dict[str, int]:
    """Hard-fail unless the gold matches the frozen 16/15/19/50 contract.

    Mirrors the canonical four-query check in
    ``scripts/consensus_analysis.py::load_gold`` (size + per-class counts +
    zero disagree). Returns the verified class distribution.
    """
    dist: dict[str, int] = {
        cls: conn.execute(
            "SELECT COUNT(*) FROM ground_truth_consensus WHERE consensus_label = ?",
            (cls,),
        ).fetchone()[0]
        for cls in GOLD_CLASS_COUNTS
    }
    if sum(dist.values()) != GOLD_SIZE_EXPECTED:
        _fail(
            f"gold set size {sum(dist.values())} != expected "
            f"{GOLD_SIZE_EXPECTED} (class counts: {dist})"
        )
    for cls, expected in GOLD_CLASS_COUNTS.items():
        if dist[cls] != expected:
            _fail(
                f"gold class {cls!r} count {dist[cls]} != expected "
                f"{expected} (class counts: {dist})"
            )
    return dist


def verify_p1_consensus(conn: sqlite3.Connection, prompt_id: str) -> None:
    """Hard-fail unless the p1 consensus is complete with the locked k-tally.

    The per-k tally is a rule-independent assertion (it counts k = 0..5
    directly, never the resolved label), so it holds regardless of which
    k-rule the ``consensus_label`` column was stored under.
    """
    row = conn.execute(
        """
        SELECT COUNT(*),
               SUM(n_total = 5),
               SUM(consensus_label = 'incomplete')
        FROM llm_consensus WHERE prompt_id = ?
        """,
        (prompt_id,),
    ).fetchone()
    total, complete, incomplete = (int(x or 0) for x in row)
    if total != P1_EXPECTED_COMPLETE:
        _fail(
            f"{prompt_id} consensus rows {total} != expected "
            f"{P1_EXPECTED_COMPLETE}"
        )
    if complete != total or incomplete != 0:
        _fail(
            f"{prompt_id} consensus has {total - complete} incomplete row(s); "
            f"expected 0 of {total}"
        )
    tally = {
        f"k{k}": count
        for k, count in conn.execute(
            "SELECT k, COUNT(*) FROM llm_consensus "
            "WHERE prompt_id = ? AND k IS NOT NULL GROUP BY k",
            (prompt_id,),
        )
    }
    for key, expected in P1_EXPECTED_K_TALLY.items():
        if tally.get(key, 0) != expected:
            _fail(
                f"{prompt_id} k-tally {key} = {tally.get(key, 0)} != expected "
                f"{expected} (tally: {tally})"
            )


def verify_gold_in_corpus(
    conn: sqlite3.Connection, prompt_id: str
) -> set[int]:
    """Return the gold paper ids; hard-fail unless all 50 are in the prompt corpus."""
    gold_ids = {
        row[0]
        for row in conn.execute(
            "SELECT paper_id FROM ground_truth_consensus"
        )
    }
    joined = conn.execute(
        """
        SELECT COUNT(*)
        FROM llm_consensus c
        JOIN ground_truth_consensus g ON g.paper_id = c.paper_id
        WHERE c.prompt_id = ?
        """,
        (prompt_id,),
    ).fetchone()[0]
    if joined != len(gold_ids):
        _fail(
            f"only {joined} of {len(gold_ids)} gold papers present in the "
            f"{prompt_id} consensus corpus"
        )
    return gold_ids


def compute_pools(
    conn: sqlite3.Connection,
    prompt_id: str,
    gold_ids: set[int],
) -> dict[str, list[int]]:
    """Partition the post-gold-exclusion pool into the three amended strata.

    Returns ``{'K2': [...], 'B1': [...], 'O': [...]}`` with paper id lists in
    ascending order: K2 = k >= 2 (amended 'kept'), B1 = k == 1 (the new
    boundary), O = k == 0. Hard-fails if the corpus stratum counts deviate
    from the locked tally, if any pool size deviates from the
    corpus-minus-gold arithmetic, or if the pool total is not 4942.
    """
    pools: dict[str, list[int]] = {"K2": [], "B1": [], "O": []}
    corpus = {"K2": 0, "B1": 0, "O": 0}
    gold = {"K2": 0, "B1": 0, "O": 0}
    for pid, k in conn.execute(
        """
        SELECT paper_id, k
        FROM llm_consensus
        WHERE prompt_id = ? AND k IS NOT NULL
        ORDER BY paper_id
        """,
        (prompt_id,),
    ):
        s = _stratum_for_k(k)
        corpus[s] += 1
        if pid in gold_ids:
            gold[s] += 1
        else:
            pools[s].append(pid)

    locked_corpus = {"K2": K2_CORPUS, "B1": B1_CORPUS, "O": O_CORPUS}
    for key in ("K2", "B1", "O"):
        if corpus[key] != locked_corpus[key]:
            _fail(
                f"{prompt_id} corpus {key} count {corpus[key]} != locked "
                f"{locked_corpus[key]}"
            )
        expected_pool = locked_corpus[key] - gold[key]
        if len(pools[key]) != expected_pool:
            _fail(
                f"pool {key} has {len(pools[key])} rows, expected "
                f"{expected_pool} (corpus {locked_corpus[key]} - gold {gold[key]})"
            )
    if sum(len(p) for p in pools.values()) != POOL_TOTAL_EXPECTED:
        _fail(
            f"pool total {sum(len(p) for p in pools.values())} != expected "
            f"{POOL_TOTAL_EXPECTED}"
        )
    return pools


def _draw_o_stratum(
    o_pool: list[int], n_o: int, seed: int
) -> tuple[list[int], random.Random]:
    """Seeded-permutation SRS: shuffle sorted pool, take the first ``n_o``.

    Returns the drawn paper ids and the RNG advanced past the permutation
    shuffle, so the caller continues on the same seeded stream for the
    blinding shuffle. Nestability: the permutation is a fixed bijection on
    the pool (independent of ``n_o``), so a later up-tier takes further
    papers from the same permutation, never a re-draw.
    """
    if not 0 <= n_o <= len(o_pool):
        _fail(
            f"requested n_o = {n_o} is outside the O pool "
            f"(size {len(o_pool)}); 0 <= n_o <= {len(o_pool)}"
        )
    rng = random.Random(seed)
    ordered = sorted(o_pool)
    rng.shuffle(ordered)
    return ordered[:n_o], rng


def _load_p1_votes(
    conn: sqlite3.Connection, paper_ids: set[int], prompt_id: str
) -> dict[int, dict[str, str]]:
    """The 5 raters' raw p1 votes per paper (CONSENSUS_RATERS order)."""
    votes: dict[int, dict[str, str]] = {pid: {} for pid in paper_ids}
    if not paper_ids:
        return votes
    placeholders = ",".join("?" for _ in paper_ids)
    for model in CONSENSUS_RATERS:
        for pid, vote in conn.execute(
            f"""
            SELECT paper_id, vote FROM llm_consensus_votes
            WHERE prompt_id = ? AND model = ? AND paper_id IN ({placeholders})
            """,
            (prompt_id, model, *sorted(paper_ids)),
        ):
            votes[pid][model] = vote
    return votes


def build_manifest(
    conn: sqlite3.Connection,
    n_o: int,
    seed: int,
    prompt_id: str = "p1",
    *,
    drawn_at: str | None = None,
) -> dict:
    """Verify every invariant, draw the sample, and return the manifest dict.

    Pure with respect to ``conn`` (read-only): no schema change, no row
    write. Raises ``RuntimeError`` on any invariant violation, before any
    downstream write can happen.

    Args:
        conn: Read-only database connection (migrated schema, v11).
        n_o: Number of papers to SRS-draw from the O stratum.
        seed: RNG seed for both the O-stratum permutation and the
            blinded row-index shuffle (one seeded stream).
        prompt_id: Consensus prompt defining the strata (default ``p1``,
            the designated consensus prompt).
        drawn_at: ISO-8601 draw timestamp; defaults to now (UTC, seconds).
            Explicit in tests to keep two calls byte-comparable.
    """
    gold_class_counts = verify_gold_integrity(conn)
    verify_p1_consensus(conn, prompt_id)
    gold_ids = verify_gold_in_corpus(conn, prompt_id)
    pools = compute_pools(conn, prompt_id, gold_ids)

    drawn_o, rng = _draw_o_stratum(pools["O"], n_o, seed)
    drawn = (
        [(pid, STRATUM_KEPT) for pid in pools["K2"]]
        + [(pid, STRATUM_BOUNDARY) for pid in pools["B1"]]
        + [(pid, STRATUM_OUT) for pid in drawn_o]
    )
    if len(drawn) != len(pools["K2"]) + len(pools["B1"]) + n_o:
        _fail("post-draw sample size mismatch")
    if set(pid for pid, _ in drawn) & gold_ids:
        _fail("drawn sample is not disjoint from the gold set")

    k_of = {
        pid: k
        for pid, k in conn.execute(
            "SELECT paper_id, k FROM llm_consensus WHERE prompt_id = ?",
            (prompt_id,),
        )
    }
    # Post-draw strata membership invariant: each drawn paper's stratum must
    # match its p1 k-value under the amended rule (kept <=> k >= 2).
    for pid, stratum in drawn:
        k = k_of.get(pid)
        expected = (
            STRATUM_KEPT if (k is not None and k >= 2)
            else STRATUM_BOUNDARY if k == 1
            else STRATUM_OUT
        )
        if stratum != expected:
            _fail(
                f"stratum {stratum!r} for paper {pid} does not match "
                f"amended-rule k={k}"
            )

    votes = _load_p1_votes(conn, {pid for pid, _ in drawn}, prompt_id)

    # Same seeded stream as the O-permutation: the row-index shuffle is the
    # next draw, so the blinded order is deterministic and reveals no
    # stratum.
    indices = [f"S{i:03d}" for i in range(1, len(drawn) + 1)]
    rng.shuffle(indices)
    index_of = {pid: idx for (pid, _), idx in zip(drawn, indices)}

    entries = [
        {
            "index": index_of[pid],
            "paper_id": pid,
            "stratum": stratum,
            "k": k_of.get(pid),
            "votes": {m: votes[pid].get(m) for m in CONSENSUS_RATERS},
            "ensemble_label": (
                "kept" if stratum == STRATUM_KEPT else "out-of-scope"
            ),
        }
        for pid, stratum in sorted(drawn, key=lambda item: index_of[item[0]])
    ]

    return {
        "generated_by": "scripts/draw_review_sample.py",
        "prompt_id": prompt_id,
        "seed": seed,
        "n_o": n_o,
        "tier_target_halfwidth": 0.05,
        "planning_error_rate": 0.10,
        "z": 1.96,
        "w_o": O_CORPUS / P1_EXPECTED_COMPLETE,
        "corpus_strata": {
            "kept_k_ge_2": K2_CORPUS,
            "k1": B1_CORPUS,
            "k0": O_CORPUS,
            "complete": P1_EXPECTED_COMPLETE,
        },
        "strata": {
            STRATUM_KEPT: len(pools["K2"]),
            STRATUM_BOUNDARY: len(pools["B1"]),
            STRATUM_OUT: len(pools["O"]),
        },
        "sample_size": len(entries),
        "gold_excluded": GOLD_SIZE_EXPECTED,
        "gold_class_counts": gold_class_counts,
        "drawn_at": drawn_at
        or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "entries": entries,
    }


def render_blinded_csv(manifest: dict, conn: sqlite3.Connection) -> str:
    """Render the reviewer instrument CSV (row_index,title,abstract).

    Rows follow the manifest entry order (the seeded-shuffled S-index order).
    Titles and abstracts are written EXACTLY as stored — no stripping of
    LaTeX braces or whitespace.
    """
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\n")
    writer.writerow(["row_index", "title", "abstract"])
    for entry in manifest["entries"]:
        row = conn.execute(
            "SELECT title, abstract FROM papers WHERE id = ?",
            (entry["paper_id"],),
        ).fetchone()
        if row is None:
            _fail(f"paper {entry['paper_id']} missing from papers table")
        writer.writerow([entry["index"], row[0], row[1]])
    return buffer.getvalue()


def replace_review_sample(conn: sqlite3.Connection, manifest: dict) -> int:
    """FULL REPLACEMENT of the drawn prompt's ``review_sample`` rows.

    This is a deliberate re-baselining (TASK-035 S9b2): under the amended
    k-rule (kept <=> k >= 2) the strata moved, so the prior sample is
    superseded wholesale rather than upserted. Within this single write the
    existing rows for the manifest's ``prompt_id`` are deleted and the newly
    drawn set is inserted. No human labels have been ingested yet, so the
    replacement loses nothing; the old rows' provenance lives in git history
    (the prior manifest/CSV are the superseded artifacts).

    Must run on a read-write connection whose schema is at least v11.
    Returns the number of rows inserted.
    """
    if not table_exists(conn, "review_sample"):
        raise RuntimeError(
            "review_sample table missing; ensure_schema (v11) must be "
            "applied before the replacement"
        )
    prompt_id = manifest["prompt_id"]
    drawn_at = manifest["drawn_at"]
    rows = [
        (
            entry["paper_id"],
            entry["stratum"],
            entry["k"],
            prompt_id,
            manifest["seed"],
            drawn_at,
        )
        for entry in manifest["entries"]
    ]
    conn.execute("DELETE FROM review_sample WHERE prompt_id = ?", (prompt_id,))
    conn.executemany(
        """
        INSERT INTO review_sample
            (paper_id, stratum, k, prompt_id, draw_seed, drawn_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    return len(rows)


def write_artifacts(
    manifest: dict, blinded_csv: str, out_dir: Path
) -> tuple[Path, Path]:
    """Write the manifest JSON and blinded CSV; return their paths."""
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / "review_sample.json"
    csv_path = out_dir / "review_sample_blinded.csv"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    csv_path.write_text(blinded_csv, encoding="utf-8")
    return manifest_path, csv_path


def _print_summary(manifest: dict, dry_run: bool) -> None:
    strata = {STRATUM_KEPT: 0, STRATUM_BOUNDARY: 0, STRATUM_OUT: 0}
    for entry in manifest["entries"]:
        strata[entry["stratum"]] += 1
    print(
        "[review-sample] gold verified: "
        f"{manifest['gold_class_counts']} (excluded: "
        f"{manifest['gold_excluded']})"
    )
    print(
        "[review-sample] pools (post-gold): kept={} boundary_k1={} "
        "out_of_scope={} (total {})"
        .format(
            manifest["strata"][STRATUM_KEPT],
            manifest["strata"][STRATUM_BOUNDARY],
            manifest["strata"][STRATUM_OUT],
            sum(manifest["strata"].values()),
        )
    )
    print(
        "[review-sample] drawn n_o={} from out_of_scope; sample size {} = "
        "kept {} + boundary_k1 {} + out_of_scope {}; seed {}"
        .format(
            manifest["n_o"], manifest["sample_size"],
            strata[STRATUM_KEPT], strata[STRATUM_BOUNDARY],
            strata[STRATUM_OUT], manifest["seed"],
        )
    )
    if dry_run:
        print("[review-sample] DRY RUN: no database write performed")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Draw the stratified RQ0 human-review sample "
        "(pre-registered protocol: docs/review_sample_protocol.md)."
    )
    parser.add_argument("--db", default="results.db",
                        help="results database (default: results.db)")
    parser.add_argument("--out-dir", default="data/analysis",
                        help="artifact output directory (default: data/analysis)")
    parser.add_argument("--n-o", type=int, default=131,
                        help="SRS size of the O stratum (default: 131)")
    parser.add_argument("--seed", type=int, default=42,
                        help="RNG seed for the draw and the blinding shuffle "
                        "(default: 42)")
    parser.add_argument("--dry-run", action="store_true",
                        help="run all checks, draw, and artifact writes, but "
                        "skip the review_sample replacement")
    args = parser.parse_args(argv)

    db_path = Path(args.db)
    out_dir = Path(args.out_dir)

    # 1. Read-only verification + draw (no write yet).
    ro_conn = open_readonly(db_path)
    try:
        manifest = build_manifest(ro_conn, args.n_o, args.seed)
        blinded_csv = render_blinded_csv(manifest, ro_conn)
    finally:
        ro_conn.close()

    _print_summary(manifest, args.dry_run)

    # 2. The single database write: v11-migrated rw connection, then the
    #    full replacement. Runs BEFORE the artifacts so a failed write leaves
    #    nothing behind.
    if not args.dry_run:
        try:
            with get_connection(db_path) as rw_conn:
                ensure_schema(rw_conn)
                written = replace_review_sample(rw_conn, manifest)
        except Exception as exc:
            print(
                f"[error] review_sample replacement failed: {exc}",
                file=sys.stderr,
            )
            return 1
        print(
            f"[written] {db_path}: review_sample replaced ({written} rows)"
        )

    # 3. Artifacts (manifest JSON, then blinded CSV).
    manifest_path, csv_path = write_artifacts(manifest, blinded_csv, out_dir)
    print(f"[written] {manifest_path}")
    print(f"[written] {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

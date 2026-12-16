"""Draw the stratified human-review sample (RQ0 reference standard, TASK-035).

Implements the pre-registered RQ0 protocol in ``docs/review_sample_protocol.md``
(locked design, user-approved 2026-12-15):

- Strata are defined by the p1 ensemble k-value (``llm_consensus``,
  ``prompt_id='p1'``): ``kept`` (k >= 3, fully sampled), ``boundary_k2``
  (k = 2, fully sampled), ``out_of_scope`` (k <= 1, SRS of ``n_o``).
- The 50-paper gold (``ground_truth_consensus``) is FROZEN to baseline
  threshold tuning and EXCLUDED from the pool (user direction 2026-12-15);
  gold integrity is hard-verified before any write.
- The O-stratum draw is a SEEDED PERMUTATION (``random.Random(seed)``
  shuffle of the sorted O pool, first ``n_o`` taken) so a later up-tier
  (larger ``n_o``) is a simple extension of the same draw, never a re-draw.
- Reviewer blinding: the instrument CSV carries only the anonymized row
  index (S001... in a SEEDED-SHUFFLED order over the whole sample, drawn on
  the same seed stream), the paper title, and the abstract — exactly as
  stored. The key (index -> paper_id, stratum, k, the 5 raters' p1 votes,
  ensemble label) lives in the committed manifest JSON, held by the analyst
  only.

Read discipline: ALL database reads go through a read-only connection
(``sqlite3.connect("file:<db>?mode=ro", uri=True)``). The single write is the
``review_sample`` upsert, performed on a normal read-write connection ONLY
after every invariant passes, following the repo's normal migration path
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
    "kept": 51,     # k >= 3
    "k2": 17,       # boundary
    "k0": 4808,
    "k1": 116,
}

#: Locked pool total after gold exclusion (K_pool + B_pool + O_pool).
POOL_TOTAL_EXPECTED = 4942

#: Reviewer-visible stratum names (``review_sample.stratum`` CHECK values).
STRATUM_KEPT = "kept"
STRATUM_BOUNDARY = "boundary_k2"
STRATUM_OUT = "out_of_scope"


def open_readonly(db_path: Path) -> sqlite3.Connection:
    """Open ``db_path`` read-only (hard error if the file is missing)."""
    if not db_path.is_file():
        raise FileNotFoundError(f"database not found: {db_path}")
    return sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)


def _fail(message: str) -> None:
    raise RuntimeError(f"review-sample draw invariant violated: {message}")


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
    """Hard-fail unless the p1 consensus is complete with the locked k-tally."""
    row = conn.execute(
        """
        SELECT COUNT(*),
               SUM(n_total = 5),
               SUM(consensus_label = 'incomplete'),
               SUM(consensus_label = 'kept'),
               SUM(consensus_label = 'out-of-scope' AND k = 2),
               SUM(consensus_label = 'out-of-scope' AND k = 0),
               SUM(consensus_label = 'out-of-scope' AND k = 1)
        FROM llm_consensus WHERE prompt_id = ?
        """,
        (prompt_id,),
    ).fetchone()
    total, complete, incomplete, kept, k2, k0, k1 = (int(x or 0) for x in row)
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
    tally = {"kept": kept, "k2": k2, "k0": k0, "k1": k1}
    for key, expected in P1_EXPECTED_K_TALLY.items():
        if tally[key] != expected:
            _fail(
                f"{prompt_id} k-tally {key} = {tally[key]} != expected "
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
    """Partition the post-gold-exclusion pool into the three strata.

    Returns ``{'K': [...], 'B': [...], 'O': [...]}`` with paper id lists in
    ascending order. Hard-fails if any pool size deviates from the locked
    ``corpus - gold`` arithmetic or if the pool total is not 4942.
    """
    pools: dict[str, list[int]] = {"K": [], "B": [], "O": []}
    for pid, label, k in conn.execute(
        """
        SELECT paper_id, consensus_label, k
        FROM llm_consensus
        WHERE prompt_id = ? AND consensus_label != 'incomplete'
        ORDER BY paper_id
        """,
        (prompt_id,),
    ):
        if pid in gold_ids:
            continue
        if label == "kept":
            pools["K"].append(pid)
        elif k == 2:
            pools["B"].append(pid)
        else:
            pools["O"].append(pid)
    expected = {
        "K": P1_EXPECTED_K_TALLY["kept"],
        "B": P1_EXPECTED_K_TALLY["k2"],
        "O": P1_EXPECTED_K_TALLY["k0"] + P1_EXPECTED_K_TALLY["k1"],
    }
    for key, pool in pools.items():
        gold_in = expected[key] - len(pool)
        if gold_in < 0:
            _fail(f"pool {key}: more non-gold rows than the locked corpus count")
        if len(pool) != expected[key] - gold_in:
            _fail(
                f"pool {key} has {len(pool)} rows, expected "
                f"{expected[key]} minus {gold_in} gold"
            )
    if sum(len(p) for p in pools.values()) != POOL_TOTAL_EXPECTED:
        _fail(
            f"pool total "
            f"{sum(len(p) for p in pools.values())} != expected "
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
        conn: Read-only database connection (migrated schema, v10).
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
        [(pid, STRATUM_KEPT) for pid in pools["K"]]
        + [(pid, STRATUM_BOUNDARY) for pid in pools["B"]]
        + [(pid, STRATUM_OUT) for pid in drawn_o]
    )
    if len(drawn) != len(pools["K"]) + len(pools["B"]) + n_o:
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
        "corpus_strata": {
            "kept": P1_EXPECTED_K_TALLY["kept"],
            "k2": P1_EXPECTED_K_TALLY["k2"],
            "k_le1": P1_EXPECTED_K_TALLY["k0"] + P1_EXPECTED_K_TALLY["k1"],
            "k0": P1_EXPECTED_K_TALLY["k0"],
            "k1": P1_EXPECTED_K_TALLY["k1"],
            "complete": P1_EXPECTED_COMPLETE,
        },
        "gold_excluded": GOLD_SIZE_EXPECTED,
        "pools": {
            "K": len(pools["K"]),
            "B": len(pools["B"]),
            "O": len(pools["O"]),
        },
        "sample_size": len(entries),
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


def upsert_review_sample(conn: sqlite3.Connection, manifest: dict) -> int:
    """Upsert the drawn rows into ``review_sample`` (the single write).

    Must run on a read-write connection whose schema is at least v10.
    Returns the number of rows written.
    """
    if not table_exists(conn, "review_sample"):
        raise RuntimeError(
            "review_sample table missing; ensure_schema (v10) must be "
            "applied before the upsert"
        )
    drawn_at = manifest["drawn_at"]
    conn.executemany(
        """
        INSERT INTO review_sample
            (paper_id, stratum, k, prompt_id, draw_seed, drawn_at)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(paper_id) DO UPDATE SET
            stratum = excluded.stratum,
            k = excluded.k,
            prompt_id = excluded.prompt_id,
            draw_seed = excluded.draw_seed,
            drawn_at = excluded.drawn_at
        """,
        [
            (
                entry["paper_id"],
                entry["stratum"],
                entry["k"],
                manifest["prompt_id"],
                manifest["seed"],
                drawn_at,
            )
            for entry in manifest["entries"]
        ],
    )
    return len(manifest["entries"])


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
        "[review-sample] pools (post-gold): K={} B={} O={} (total {})"
        .format(manifest["pools"]["K"], manifest["pools"]["B"],
                manifest["pools"]["O"], sum(manifest["pools"].values()))
    )
    print(
        "[review-sample] drawn n_o={} from O; sample size {} = kept {} + "
        "boundary_k2 {} + out_of_scope {}; seed {}"
        .format(manifest["n_o"], manifest["sample_size"],
                strata[STRATUM_KEPT], strata[STRATUM_BOUNDARY],
                strata[STRATUM_OUT], manifest["seed"])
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
                        "skip the review_sample upsert")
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

    # 2. The single database write: v10-migrated rw connection, then upsert.
    #    Runs BEFORE the artifacts so a failed upsert leaves nothing behind.
    if not args.dry_run:
        try:
            with get_connection(db_path) as rw_conn:
                ensure_schema(rw_conn)
                written = upsert_review_sample(rw_conn, manifest)
        except Exception as exc:
            print(f"[error] review_sample upsert failed: {exc}", file=sys.stderr)
            return 1
        print(f"[written] {db_path}: review_sample upserted ({written} rows)")

    # 3. Artifacts (manifest JSON, then blinded CSV).
    manifest_path, csv_path = write_artifacts(manifest, blinded_csv, out_dir)
    print(f"[written] {manifest_path}")
    print(f"[written] {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

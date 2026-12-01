"""CLI: evaluate paper relevance."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from src.bootstrap_thresholds import bootstrap_threshold_stability
from src.db import get_connection
from src.relevance import (
    derive_threshold,
    evaluate_corpus,
    evaluate_paper,
    get_relevance_stats,
)

_STABILITY_CRITERIA = ("recall_beta", "f1", "youden")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="puf relevance",
        description="Evaluate paper relevance against PUF attack topic.",
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # Evaluate all papers
    eval_parser = subparsers.add_parser("evaluate", help="Evaluate all papers")
    eval_parser.add_argument("--db", default="results.db", help="SQLite database path")
    eval_parser.add_argument("--method", choices=["keyword", "bm25", "hybrid"], default="hybrid")
    eval_parser.add_argument("--threshold", type=float, default=None, help="Relevance threshold (None=auto-derive from ground truth)")
    eval_parser.add_argument("--keyword-weight", type=float, default=0.4)
    eval_parser.add_argument("--bm25-weight", type=float, default=0.6)
    eval_parser.add_argument("--no-store", action="store_true", help="Do not persist results")
    eval_parser.add_argument(
        "--beta", type=float, default=2.0,
        help="F-beta weighting for the auto-derived recall_beta threshold (default: 2.0)",
    )
    eval_parser.add_argument(
        "--precision-floor", type=float, default=None,
        help="Optional minimum precision for the auto-derived recall_beta threshold",
    )

    # Evaluate single paper
    paper_parser = subparsers.add_parser("paper", help="Evaluate a single paper")
    paper_parser.add_argument("paper_id", type=int, help="Paper ID")
    paper_parser.add_argument("--db", default="results.db", help="SQLite database path")
    paper_parser.add_argument("--method", choices=["keyword", "bm25", "hybrid"], default="hybrid")
    paper_parser.add_argument("--threshold", type=float, default=0.15)

    # Statistics
    stats_parser = subparsers.add_parser("stats", help="Show relevance statistics")
    stats_parser.add_argument("--db", default="results.db", help="SQLite database path")

    # Export a deterministic baseline and ingest it as canonical evals
    baseline_parser = subparsers.add_parser(
        "baseline", help="Export deterministic baseline -> eval JSONL -> evals"
    )
    baseline_parser.add_argument("--method", choices=["keyword", "bm25", "hybrid"], default="hybrid")
    baseline_parser.add_argument("--threshold", type=float, default=None, help="Relevance threshold (None=auto-derive)")
    baseline_parser.add_argument("--out", type=Path, default=None, help="Output JSONL (default data/evals/baseline_<method>_<run>.jsonl)")
    baseline_parser.add_argument("--run", type=int, default=1)
    baseline_parser.add_argument("--db", default="results.db", help="SQLite database path")
    baseline_parser.add_argument(
        "--derive-threshold",
        action="store_true",
        help=(
            "Derive the decision threshold from ground_truth_consensus instead of "
            "using --threshold (falls back to --threshold when there is no usable "
            "ground truth)"
        ),
    )
    baseline_parser.add_argument(
        "--criterion",
        choices=["f1", "youden", "recall_beta"],
        default="recall_beta",
        help="Criterion optimised by --derive-threshold (default: recall_beta, F-beta)",
    )
    baseline_parser.add_argument(
        "--beta",
        type=float,
        default=2.0,
        help="F-beta weighting for the recall_beta criterion (default: 2.0)",
    )
    baseline_parser.add_argument(
        "--precision-floor",
        type=float,
        default=None,
        help="Optional minimum precision for the recall_beta criterion (default: none)",
    )

    derive_parser = subparsers.add_parser(
        "derive-threshold", help="Print the ground-truth-derived threshold per method",
    )
    derive_parser.add_argument(
        "--method", choices=["keyword", "bm25", "hybrid", "all"], default="all",
        help="Which deterministic baseline method(s) to derive for",
    )
    derive_parser.add_argument(
        "--criterion",
        choices=["f1", "youden", "recall_beta"],
        default="recall_beta",
        help="Criterion optimised by the sweep (default: recall_beta, F-beta)",
    )
    derive_parser.add_argument(
        "--beta",
        type=float,
        default=2.0,
        help="F-beta weighting for the recall_beta criterion (default: 2.0)",
    )
    derive_parser.add_argument(
        "--precision-floor",
        type=float,
        default=None,
        help="Optional minimum precision for the recall_beta criterion (default: none)",
    )
    derive_parser.add_argument(
        "--apply", action="store_true",
        help="No-op: thresholds are auto-derived from ground_truth_consensus at "
             "evaluation time; documents that behaviour (nothing to persist).",
    )
    derive_parser.add_argument("--db", default="results.db", help="SQLite database path")

    stability_parser = subparsers.add_parser(
        "stability",
        help="Bootstrap threshold stability analysis (stability diagnostic only — the threshold itself comes from a single derive_threshold sweep)",
    )
    stability_parser.add_argument(
        "--method", choices=["keyword", "bm25", "hybrid", "embedding", "all"], default="all",
        help="Baseline method(s) to bootstrap (embedding is offline: scores come from the paper_embeddings + topic_embeddings caches).",
    )
    stability_parser.add_argument(
        "--criterion",
        choices=["f1", "youden", "recall_beta"],
        default="recall_beta",
        help="Criterion passed to bootstrap_threshold_stability (all three criteria are computed per sample regardless).",
    )
    stability_parser.add_argument(
        "--n", type=int, default=1000, help="bootstrap resamples (default 1000)"
    )
    stability_parser.add_argument(
        "--json", action="store_true", help="Emit the full result dict as JSON instead of a table"
    )
    stability_parser.add_argument("--db", default="results.db", help="SQLite database path")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    if args.command == "evaluate":
        with get_connection(args.db) as conn:
            results = evaluate_corpus(
                conn,
                method=args.method,
                keyword_weight=args.keyword_weight,
                bm25_weight=args.bm25_weight,
                threshold=args.threshold,
                store=not args.no_store,
                beta=args.beta,
                precision_floor=args.precision_floor,
            )
        relevant = sum(1 for _, _, is_rel, _rel_class, _ in results if is_rel)
        print(f"Evaluated {len(results)} papers. Relevant: {relevant}, Irrelevant: {len(results) - relevant}")
        if results:
            print(f"  effective threshold: {results[0][4]['threshold']:.4f}")

    elif args.command == "paper":
        with get_connection(args.db) as conn:
            score, is_relevant, relevance_class, details = evaluate_paper(
                conn, args.paper_id, method=args.method, threshold=args.threshold
            )
        print(f"Paper {args.paper_id}: score={score:.4f}, relevant={is_relevant}, class={relevance_class}")
        print(f"  Details: {details}")

    elif args.command == "stats":
        with get_connection(args.db) as conn:
            stats = get_relevance_stats(conn)
        for k, v in stats.items():
            print(f"  {k}: {v}")

    elif args.command == "baseline":
        from src import baselines
        from src import eval_store

        out = args.out or (Path("data/evals") / f"baseline_{args.method}_{args.run}.jsonl")
        out.parent.mkdir(parents=True, exist_ok=True)
        threshold = args.threshold
        with get_connection(args.db) as conn:
            if args.derive_threshold or threshold is None:
                derived = derive_threshold(
                    conn,
                    method=args.method,
                    criterion=args.criterion,
                    beta=args.beta,
                    precision_floor=args.precision_floor,
                )
                if derived is not None:
                    threshold = derived
                    print(
                        f"Derived threshold ({args.criterion}) from ground truth: "
                        f"{threshold:.4f}"
                    )
                else:
                    threshold = threshold if threshold is not None else 0.15
                    print(
                        "No usable ground truth (ground_truth_consensus): using "
                        f"fallback threshold {threshold}."
                    )
            n = baselines.export_baseline_jsonl(
                conn, out, method=args.method, threshold=threshold, run=args.run
            )
            res = eval_store.ingest_eval_file(conn, out)
        print(f"Baseline {args.method}: wrote {n} record(s) to {out}; ingested {res['evals']} eval(s) into run(s)={res['runs']} (threshold={threshold}).")

    elif args.command == "derive-threshold":
        methods = (
            ["keyword", "bm25", "hybrid"]
            if args.method == "all" else [args.method]
        )
        with get_connection(args.db) as conn:
            for method in methods:
                try:
                    thr = derive_threshold(
                        conn,
                        method=method,
                        criterion=args.criterion,
                        beta=args.beta,
                        precision_floor=args.precision_floor,
                    )
                except Exception as exc:
                    print(f"  {method}: unavailable ({exc})")
                    continue
                if thr is None:
                    print(
                        f"  {method}: no usable ground truth "
                        "(fallback default 0.15 applies)"
                    )
                else:
                    print(f"  {method}: {thr:.4f}")
            if args.apply:
                print(
                    "  --apply: thresholds are auto-derived from "
                    "ground_truth_consensus at evaluation time; evaluate_corpus / "
                    "baseline read them directly, so there is nothing to "
                    "persist."
                )

    elif args.command == "stability":
        methods = (
            ["keyword", "bm25", "hybrid", "embedding"]
            if args.method == "all" else [args.method]
        )
        with get_connection(args.db) as conn:
            results = {}
            for method in methods:
                try:
                    results[method] = bootstrap_threshold_stability(
                        conn,
                        method=method,
                        criterion=args.criterion,
                        n_bootstraps=args.n,
                    )
                except Exception as exc:
                    if args.json:
                        results[method] = {"error": str(exc)}
                    else:
                        print(f"  {method}: unavailable ({exc})")

        if args.json:
            payload = {}
            for method, res in results.items():
                if "error" in res:
                    payload[method] = res
                else:
                    payload[method] = {
                        "threshold_f1_distribution": res["threshold_f1_distribution"],
                        "threshold_youden_distribution": res["threshold_youden_distribution"],
                        "threshold_recall_beta_distribution": res["threshold_recall_beta_distribution"],
                        "f1_threshold_ci_95": res["f1_threshold_ci_95"],
                        "youden_threshold_ci_95": res["youden_threshold_ci_95"],
                        "recall_beta_threshold_ci_95": res["recall_beta_threshold_ci_95"],
                    }
            print(json.dumps(payload, indent=2))
            return 0

        for method in methods:
            res = results.get(method)
            if not isinstance(res, dict) or "error" in res:
                continue
            print(f"{method}:")
            for criterion in _STABILITY_CRITERIA:
                dist = res.get(f"threshold_{criterion}_distribution", [])
                ci = res.get(f"{criterion}_threshold_ci_95")
                if not dist:
                    print(f"  {criterion}: no samples")
                    continue
                ordered = sorted(dist)
                median = ordered[len(ordered) // 2]
                lo, hi = ci if ci else (None, None)
                ci_txt = f"CI95=[{lo:.2f}, {hi:.2f}]" if ci else "CI95=n/a"
                mnm = f"{min(dist):.2f}/{median:.2f}/{max(dist):.2f}"
                print(
                    f"  {criterion:<13} t={median:.2f}  {ci_txt}  "
                    f"n={len(dist)}  min/median/max={mnm}"
                )

    return 0


if __name__ == "__main__":
    sys.exit(main())

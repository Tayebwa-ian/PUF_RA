"""CLI: evaluation harness — ingest evals, ground truth, metrics, baselines.

Subcommands:
  ingest        Ingest eval JSONL files into the database.
  groundtruth   Ingest the human ground-truth CSV and compute agreement (κ).
  metrics       Compute per-method metrics vs the consensus gold standard.
  runs          List eval runs.
  export-papers Write a fill-in sheet (paper_id, doi, title, ...) for annotators.
  baseline      Export a deterministic / embedding baseline as eval JSONL.
  screen        Run LLM screening and write eval JSONL (requires API access).
  judge         Run LLM-as-judge evaluation on an eval run.
  consensus     Compute the Decision-15 LLM-consensus labels + inter-rater agreement.
  review-ingest Ingest RQ0 human-review labels (2 raters) and resolve disagreements.
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
from pathlib import Path

from src.db import get_connection
from src import consensus
from src import eval_store
from src import llm_judge
from src.relevance import derive_threshold

#: config/eval_models.json — the single source of truth for the evaluation
#: grid models and the env vars carrying their endpoint (base URL, API key).
_EVAL_MODELS_CONFIG = Path(__file__).resolve().parent.parent / "config" / "eval_models.json"


def list_configured_models(config_path: Path = _EVAL_MODELS_CONFIG) -> list[str]:
    """Return the model ids registered in config/eval_models.json."""
    config = json.loads(config_path.read_text(encoding="utf-8"))
    return [str(model["id"]) for model in config["models"]]


def resolve_model_endpoint(
    model: str,
    base_url: str | None = None,
    api_key: str | None = None,
    config_path: Path = _EVAL_MODELS_CONFIG,
) -> tuple[str, str]:
    """Resolve (base_url, api_key) for a model id.

    When *both* ``base_url`` and ``api_key`` are given explicitly, they are
    used as-is without consulting config/eval_models.json — the model id
    need not be configured (this is how model-agnostic endpoints such as a
    local vLLM service are addressed). Otherwise the model must be registered
    in config/eval_models.json, and any missing value is read from the
    environment variables named in that entry. Only env var *names* are ever
    mentioned in errors — never their values.
    """
    if base_url is not None and api_key is not None:
        return base_url, api_key
    config = json.loads(config_path.read_text(encoding="utf-8"))
    entry = next((m for m in config["models"] if m["id"] == model), None)
    if entry is None:
        configured = ", ".join(str(m["id"]) for m in config["models"])
        raise ValueError(f"Unknown model id: {model!r}. Configured: {configured}")
    if base_url is None:
        base_url = os.environ.get(str(entry["base_url_env"]))
        if not base_url:
            raise ValueError(
                f"Environment variable {entry['base_url_env']!r} is not set; "
                f"required for model {model!r}. Pass --base-url explicitly or set the variable."
            )
    if api_key is None:
        api_key = os.environ.get(str(entry["api_key_env"]))
        if not api_key:
            raise ValueError(
                f"Environment variable {entry['api_key_env']!r} is not set; "
                f"required for model {model!r}. Pass --api-key explicitly or set the variable."
            )
    return base_url, api_key


def _min_kept_type(value: str) -> int:
    """Argparse type for ``--min-kept``: an int in 1..5.

    Out-of-range values (and non-ints) raise ``ArgumentTypeError``, which
    argparse turns into a one-line error with exit code 2 — never a
    traceback.
    """
    try:
        min_kept = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid int value: {value!r}") from exc
    if not 1 <= min_kept <= 5:
        raise argparse.ArgumentTypeError(
            "keep threshold must be an int in 1..5 (5-rater k-rule)"
        )
    return min_kept


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="puf eval",
        description="Evaluation harness for the PUF screening study.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    ingest_p = sub.add_parser("ingest", help="Ingest eval JSONL files")
    ingest_p.add_argument("files", nargs="+", type=Path, help="Eval JSONL files")
    ingest_p.add_argument("--db", default="results.db", help="SQLite database path")

    gt_p = sub.add_parser("groundtruth", help="Ingest ground-truth CSV")
    gt_p.add_argument("csv", type=Path, help="Ground-truth CSV")
    gt_p.add_argument("--db", default="results.db", help="SQLite database path")

    met_p = sub.add_parser("metrics", help="Metrics for a run vs consensus")
    met_p.add_argument("run_id", type=int, help="Eval run id")
    met_p.add_argument("--db", default="results.db", help="SQLite database path")

    runs_p = sub.add_parser("runs", help="List eval runs")
    runs_p.add_argument("--db", default="results.db", help="SQLite database path")

    exp_p = sub.add_parser("export-papers", help="Write annotator fill-in sheet")
    exp_p.add_argument("out", type=Path, help="Output CSV path")
    exp_p.add_argument("--db", default="results.db", help="SQLite database path")

    base_p = sub.add_parser("baseline", help="Export a baseline as eval JSONL")
    base_p.add_argument("--method", choices=["keyword", "bm25", "hybrid", "embedding"], required=True)
    base_p.add_argument("--out", type=Path, required=True, help="Output JSONL path")
    base_p.add_argument("--threshold", type=float, default=None,
                        help="Relevance threshold (default 0.15); an explicit value wins over --derive-threshold")
    base_p.add_argument("--api-key", help="API key for the embedding baseline (octen-embedding-8b)")
    base_p.add_argument("--run", type=int, default=1)
    base_p.add_argument(
        "--derive-threshold",
        action="store_true",
        help=(
            "Derive the decision threshold from ground_truth_consensus instead of "
            "using --threshold (falls back to the 0.15 default when there is no "
            "usable ground truth)"
        ),
    )
    base_p.add_argument(
        "--criterion",
        choices=["f1", "youden", "recall_beta"],
        default="recall_beta",
        help="Criterion optimised by --derive-threshold (default: recall_beta, F-beta)",
    )
    base_p.add_argument(
        "--beta",
        type=float,
        default=2.0,
        help="F-beta weighting for the recall_beta criterion (default: 2.0)",
    )
    base_p.add_argument(
        "--precision-floor",
        type=float,
        default=None,
        help="Optional minimum precision for the recall_beta criterion (default: none)",
    )
    base_p.add_argument("--db", default="results.db", help="SQLite database path")

    screen_p = sub.add_parser("screen", help="Run LLM screening -> eval JSONL")
    screen_p.add_argument("--model", required=True,
                          help="Model id as registered in config/eval_models.json")
    screen_p.add_argument("--api-key",
                          help="API key (defaults to the env var named in config/eval_models.json; for models addressed via explicit --base-url it also falls back to the LLM_API_KEY env var)")
    screen_p.add_argument("--base-url",
                          help="OpenAI-compatible base URL (defaults to the env var named in config/eval_models.json)")
    screen_p.add_argument("--query-ids", type=int, nargs="*", default=None,
                          help="Paper ids to screen (default: full corpus)")
    screen_p.add_argument("--out", type=Path, required=True, help="Output JSONL path")
    screen_p.add_argument("--prompt-id", default="P1",
                          help="Prompt id p1-p5 (see config/prompts.py); default P1")
    screen_p.add_argument("--model-version", default="")
    screen_p.add_argument("--temperature", type=float, default=0.0)
    screen_p.add_argument("--run", type=int, default=1)
    screen_p.add_argument("--db", default="results.db", help="SQLite database path")
    screen_p.add_argument("--dry-run", action="store_true")
    screen_p.add_argument("--limit", type=int, default=None,
                          help="screen only the first N papers (by id); default: all")
    screen_p.add_argument("--concurrency", type=int, default=5,
                          help="concurrent LLM requests (server-side continuous batching); default 5")
    screen_p.add_argument("--timeout", type=float, default=60.0,
                          help="per-request LLM client timeout in seconds (default 60; raise for slow endpoints under load, e.g. 300)")
    screen_p.add_argument("--reasoning-effort", choices=["low", "medium", "high"], default=None,
                          help="vLLM reasoning effort; sent as extra_body for reasoning models, omitted otherwise")
    screen_p.add_argument("--max-tokens", type=int, default=None,
                          help="max completion tokens; omitted when unset")
    screen_p.add_argument("--response-format", choices=["auto", "json_object", "none"], default="auto",
                          help="auto = per-prompt default (p1/p2/p4 json_object, p3/p5 none); forces the mode for models that reject json_object")

    judge_p = sub.add_parser("judge", help="Run LLM-as-judge evaluation on an eval run")
    judge_p.add_argument("--run-id", type=int, required=True, help="Eval run id to judge")
    judge_p.add_argument("--judge-model", required=True, help="Judge model identifier")
    judge_p.add_argument("--judge-prompt", required=True, help="Judge prompt ID")
    judge_p.add_argument("--api-key", required=True, help="API key for the judge model")
    judge_p.add_argument("--base-url", required=True, help="OpenAI-compatible base URL for the judge model")
    judge_p.add_argument("--db", default="results.db", help="SQLite database path")

    cons_p = sub.add_parser("consensus", help="Decision-15 LLM consensus + inter-rater agreement")
    cons_p.add_argument("--prompt-id", required=True, choices=list(consensus.DESIGNATED_PROMPTS),
                        help="Designated prompt, one of p1-p5 (one prompt per invocation)")
    cons_p.add_argument("--models", nargs="+", default=list(consensus.CONSENSUS_RATERS),
                        metavar="MODEL",
                        help="Rater models (default: the Decision-15 rater panel, src.consensus.CONSENSUS_RATERS)")
    cons_p.add_argument("--min-kept", type=_min_kept_type,
                        default=consensus.MIN_KEPT,
                        help="keep threshold for the k-rule (Decision 15, amended 2026-12-16; default 2; the historical rule is 3)")
    cons_p.add_argument("--store", action="store_true",
                        help="Persist votes + resolved rows (idempotent upsert); without this flag nothing is written")
    cons_p.add_argument("--db", default="results.db", help="SQLite database path")

    rev_p = sub.add_parser(
        "review-ingest",
        help="RQ0 human-review ingest (2 raters: independent labels, then resolution)",
    )
    rev_sub = rev_p.add_subparsers(dest="review_command", required=True)

    rev_labels_p = rev_sub.add_parser(
        "labels", help="Ingest one rater's independent labels from a CSV"
    )
    rev_labels_p.add_argument("csv", type=Path, help="Label CSV (row_index,label[,rationale])")
    rev_labels_p.add_argument("--annotator-id", required=True, help="Rater id (non-empty)")
    rev_labels_p.add_argument(
        "--manifest", type=Path, default=Path("data/analysis/review_sample.json"),
        help="Committed manifest mapping row_index -> paper_id",
    )
    rev_labels_p.add_argument("--db", default="results.db", help="SQLite database path")

    rev_resolve_p = rev_sub.add_parser(
        "resolve", help="Recompute review_sample_consensus from the independent labels",
    )
    rev_resolve_p.add_argument(
        "--file", type=Path, default=None,
        help="Optional resolution CSV (row_index,resolved_label,resolution_note); "
             "absent means no resolutions",
    )
    rev_resolve_p.add_argument(
        "--manifest", type=Path, default=Path("data/analysis/review_sample.json"),
        help="Committed manifest mapping row_index -> paper_id",
    )
    rev_resolve_p.add_argument("--db", default="results.db", help="SQLite database path")

    return parser


def _consensus_command(args: argparse.Namespace) -> int:
    """Decision 15: one prompt per invocation — collect the raw rater
    votes, resolve the k-rule consensus (keep threshold ``--min-kept``,
    default ``MIN_KEPT`` = 2 as amended 2026-12-16), print coverage +
    distribution + agreement statistics, and (with ``--store``) persist
    both.

    Order: compute -> print -> store. A missing rater run (no matching
    ``eval_runs`` row) or an out-of-range ``--min-kept`` is a one-line
    stderr error with exit code 2, never a traceback.
    """
    try:
        with get_connection(args.db) as conn:
            votes, report = consensus.collect_votes(conn, args.models, args.prompt_id)
            resolved = consensus.resolve_corpus(votes, args.min_kept)
            run_ids = {m: c.run_id for m, c in report.models.items()}
            kappa = consensus.fleiss_kappa(votes, args.models)
            alpha = consensus.krippendorff_alpha(votes, args.models)
            pair_conf = consensus.pairwise_confusion(votes, args.models)

            print(f"consensus: prompt {args.prompt_id} (panel: {', '.join(args.models)})")
            print()
            print("COVERAGE (per rater, corpus order of models as given)")
            for model in args.models:
                cov = report.models[model]
                missing = (
                    f"missing: {', '.join(str(pid) for pid in cov.missing_paper_ids)}"
                    if cov.missing_paper_ids else "complete"
                )
                print(f"  {model}: run {cov.run_id}, {cov.n_rows} eval row(s), {missing}")
            print(f"  corpus size: {report.n_corpus_papers} paper(s)")
            print()
            print(f"DISTRIBUTION (k-rule: kept <=> k >= {args.min_kept}, "
                  f"out-of-scope <=> k <= {args.min_kept - 1})")
            label_counts: dict[str, int] = {}
            k_tally: dict[int, int] = {}
            for row in resolved:
                label_counts[str(row["consensus_label"])] = (
                    label_counts.get(str(row["consensus_label"]), 0) + 1
                )
                if row["k"] is not None:
                    k_tally[int(row["k"])] = k_tally.get(int(row["k"]), 0) + 1
            for label in ("kept", "out-of-scope", "incomplete"):
                print(f"  {label}: {label_counts.get(label, 0)}")
            for k in range(6):
                boundary = ""
                if k == args.min_kept:
                    boundary = f"  [kept boundary: k >= {args.min_kept}]"
                elif k == args.min_kept - 1:
                    boundary = f"  [out-of-scope boundary: k <= {args.min_kept - 1}]"
                print(f"  k={k}: {k_tally.get(k, 0)}{boundary}")
            print()
            print(f"STATISTICS (complete papers only: {kappa['n_papers']} paper(s), "
                  f"{kappa['n_excluded_incomplete']} incomplete excluded)")
            print(f"  Fleiss' kappa overall: {kappa['kappa_overall']:.4f}")
            for cls in consensus.ALLOWED_VOTES:
                print(f"  Fleiss' kappa per class {cls}: "
                      f"{kappa['kappa_per_class'][cls]:.4f}")
            print(f"  Krippendorff' alpha: {alpha:.4f}")
            print()
            print(f"PAIRWISE (unordered rater pairs, n={pair_conf['n_papers']} complete papers)")
            for (model_a, model_b), cells in pair_conf["matrix"].items():
                agreement = pair_conf["agreement"][(model_a, model_b)]
                print(f"  {model_a} <-> {model_b}: agreement {agreement * 100.0:.2f}%")
                for (vote_a, vote_b), count in sorted(cells.items()):
                    print(f"    {model_a}={vote_a} {model_b}={vote_b}: {count}")
            if args.store:
                consensus.store_consensus(conn, args.prompt_id, votes, resolved, run_ids)
                print(f"Stored {sum(len(by_model) for by_model in votes.values())} "
                      f"vote row(s) + {len(resolved)} consensus row(s) for prompt {args.prompt_id}.")
    except ValueError as exc:
        print(f"consensus: {exc}", file=sys.stderr)
        return 2
    return 0


def _review_ingest_labels_command(args: argparse.Namespace) -> int:
    """RQ0 stage 1: ingest one rater's independent labels.

    The CSV uses the blinded row indices from the review instrument; the
    committed manifest maps them to paper_ids and is cross-checked against
    ``review_sample`` before any row is written. Order: parse -> validate ->
    ingest -> print. Errors are a one-line stderr message with exit code 2,
    never a traceback.
    """
    try:
        with args.csv.open(encoding="utf-8", newline="") as fh:
            reader = csv.reader(fh)
            try:
                header = next(reader)
            except StopIteration:
                raise ValueError(f"label CSV {args.csv} is empty (no header)") from None
            header = [h.strip() for h in header]
            if header[:2] != ["row_index", "label"] or len(header) > 3:
                raise ValueError(
                    "label CSV header must be 'row_index,label' with an optional "
                    f"third column 'rationale' (got: {','.join(header)!r})"
                )
            has_rationale = len(header) == 3
            raw_rows: list[tuple[str, str, str | None]] = []
            for line_no, cells in enumerate(reader, start=2):
                if not cells or (len(cells) == 1 and not cells[0].strip()):
                    continue
                max_cols = 3 if has_rationale else 2
                if len(cells) < 2 or len(cells) > max_cols:
                    raise ValueError(
                        f"label CSV line {line_no}: expected 2 columns"
                        + (" or 3" if has_rationale else "")
                        + f", got {len(cells)}"
                    )
                if len(cells) >= 3:
                    rationale: str | None = cells[2].strip() or None
                else:
                    rationale = None
                raw_rows.append((cells[0].strip(), cells[1].strip(), rationale))
        if not raw_rows:
            raise ValueError(f"label CSV {args.csv} is empty (header only)")
        manifest_entries = eval_store.load_manifest_entries(args.manifest)
        manifest = {entry["index"]: entry["paper_id"] for entry in manifest_entries}
        with get_connection(args.db) as conn:
            eval_store.validate_manifest_against_db(conn, manifest_entries)
            n = eval_store.ingest_review_labels(
                conn, raw_rows, args.annotator_id, manifest
            )
            per_label = {label: 0 for label in eval_store.LABELS}
            for _row_index, label, _rationale in raw_rows:
                per_label[label] += 1
        print(
            f"review-ingest: annotator {args.annotator_id} "
            f"({n} row(s) ingested, sample size {len(manifest)})"
        )
        for label in eval_store.LABELS:
            print(f"  {label}: {per_label[label]}")
    except ValueError as exc:
        print(f"review-ingest: {exc}", file=sys.stderr)
        return 2
    return 0


def _review_ingest_resolve_command(args: argparse.Namespace) -> int:
    """RQ0 stage 2: resolve disagreements and recompute the consensus.

    ``--file`` is the optional resolution CSV
    (row_index,resolved_label,resolution_note); row indices are mapped to
    paper_ids via the committed manifest, which is also cross-checked against
    ``review_sample``. Recomputes ``review_sample_consensus`` for every
    ``review_sample`` row. Errors are a one-line stderr message with exit
    code 2, never a traceback.
    """
    try:
        manifest_entries = eval_store.load_manifest_entries(args.manifest)
        manifest = {entry["index"]: entry["paper_id"] for entry in manifest_entries}
        resolutions: dict[int, tuple[str, str]] = {}
        if args.file is not None:
            seen_indices: set[str] = set()
            with args.file.open(encoding="utf-8", newline="") as fh:
                reader = csv.reader(fh)
                try:
                    header = next(reader)
                except StopIteration:
                    raise ValueError(
                        f"resolution CSV {args.file} is empty (no header)"
                    ) from None
                if [h.strip() for h in header] != [
                    "row_index", "resolved_label", "resolution_note",
                ]:
                    raise ValueError(
                        "resolution CSV header must be "
                        "'row_index,resolved_label,resolution_note' "
                        f"(got: {','.join(h.strip() for h in header)!r})"
                    )
                for line_no, cells in enumerate(reader, start=2):
                    if not cells or (len(cells) == 1 and not cells[0].strip()):
                        continue
                    if len(cells) != 3:
                        raise ValueError(
                            f"resolution CSV line {line_no}: expected 3 columns, "
                            f"got {len(cells)}"
                        )
                    row_index = cells[0].strip()
                    resolved_label = cells[1].strip()
                    if row_index in seen_indices:
                        raise ValueError(
                            f"resolution CSV line {line_no}: duplicate row_index "
                            f"{row_index!r}"
                        )
                    seen_indices.add(row_index)
                    if row_index not in manifest:
                        raise ValueError(
                            f"resolution CSV line {line_no}: row_index {row_index!r} "
                            "is not in the manifest"
                        )
                    if resolved_label not in eval_store.LABELS:
                        raise ValueError(
                            f"resolution CSV line {line_no}: resolved_label "
                            f"{resolved_label!r} is not one of {eval_store.LABELS}"
                        )
                    resolutions[manifest[row_index]] = (resolved_label, cells[2].strip())
        with get_connection(args.db) as conn:
            eval_store.validate_manifest_against_db(conn, manifest_entries)
            status = eval_store.resolve_review_sample(conn, resolutions)
            disagree_ids = [
                row[0]
                for row in conn.execute(
                    "SELECT paper_id FROM review_sample_consensus "
                    "WHERE consensus_label = 'disagree' ORDER BY paper_id"
                )
            ]
        print(
            f"review-ingest: resolved {len(manifest)} sample row(s): "
            f"agreed {status['n_agreed']}, consensus-resolved "
            f"{status['n_resolved']}, disagree {status['n_disagree']}, "
            f"pending (0-1 labels) {len(status['n_pending_labels'])}"
        )
        if disagree_ids:
            print(f"  disagree paper ids: {', '.join(str(pid) for pid in disagree_ids)}")
    except ValueError as exc:
        print(f"review-ingest: {exc}", file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    if args.command == "ingest":
        with get_connection(args.db) as conn:
            res = eval_store.ingest_eval_files(conn, args.files)
        print(f"Ingested {res['files']} file(s): {res['runs']} run(s), {res['evals']} eval(s).")

    elif args.command == "groundtruth":
        with get_connection(args.db) as conn:
            res = eval_store.ingest_ground_truth(conn, args.csv)
        print(f"Ground truth: {res['rows']} row(s), {res['papers']} paper(s).")
        kappa = res["kappa"]
        print(f"Inter-rater agreement (κ): {kappa if kappa is None else round(kappa, 4)}")

    elif args.command == "metrics":
        with get_connection(args.db) as conn:
            m = eval_store.compute_metrics(conn, args.run_id)
        print(json.dumps(m, indent=2, default=str))

    elif args.command == "runs":
        with get_connection(args.db) as conn:
            rows = eval_store.list_runs(conn)
        for r in rows:
            print(f"run {r['id']}: {r['method']}/{r['model']} "
                  f"prompt={r['prompt_id']} temp={r['temperature']} n={r['n_evals']}")

    elif args.command == "export-papers":
        with get_connection(args.db) as conn:
            n = eval_store.export_paper_sheet(conn, args.out)
        print(f"Wrote {n} paper row(s) to {args.out}")

    elif args.command == "baseline":
        from src import baselines

        threshold = args.threshold if args.threshold is not None else 0.15
        with get_connection(args.db) as conn:
            if args.derive_threshold and args.threshold is None:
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
                    print(
                        "No usable ground truth (ground_truth_consensus): using "
                        f"fallback threshold {threshold}."
                    )
            if args.method == "embedding":
                n = baselines.export_embedding_jsonl(
                    conn, args.out, model_name="octen-embedding-8b",
                    threshold=threshold, run=args.run, api_key=args.api_key,
                )
            else:
                n = baselines.export_baseline_jsonl(
                    conn, args.out, method=args.method, threshold=threshold,
                    run=args.run,
                )
        print(f"Wrote {n} baseline eval record(s) to {args.out} (threshold={threshold:.4f})")

    elif args.command == "screen":
        import openai
        from src import screening

        try:
            api_key = args.api_key if args.api_key is not None else os.environ.get("LLM_API_KEY")
            base_url, api_key = resolve_model_endpoint(
                args.model, base_url=args.base_url, api_key=api_key
            )
        except (OSError, json.JSONDecodeError) as exc:
            print(f"error: could not read model config (config/eval_models.json): {exc}",
                  file=sys.stderr)
            return 2
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2
        client = openai.OpenAI(api_key=api_key, base_url=base_url)
        from config.prompts import get_prompt
        system_prompt = get_prompt(args.prompt_id)
        with get_connection(args.db) as conn:
            n = screening.screen_to_jsonl(
                conn, client, args.model, system_prompt, args.out,
                query_ids=args.query_ids, prompt_id=args.prompt_id,
                model_version=args.model_version, temperature=args.temperature,
                run=args.run, dry_run=args.dry_run,
                limit=args.limit, concurrency=args.concurrency,
                timeout=args.timeout, max_tokens=args.max_tokens,
                reasoning_effort=args.reasoning_effort,
                response_format_override=args.response_format,
            )
        print(f"Wrote {n} eval record(s) to {args.out}")

    elif args.command == "judge":
        with get_connection(args.db) as conn:
            n = llm_judge.judge_run_evals(
                conn, args.run_id, args.judge_model, args.judge_prompt,
                args.api_key, args.base_url
            )
        print(f"Judge evaluations completed: {n} records inserted.")

    elif args.command == "consensus":
        return _consensus_command(args)

    elif args.command == "review-ingest":
        if args.review_command == "labels":
            return _review_ingest_labels_command(args)
        return _review_ingest_resolve_command(args)

    return 0


if __name__ == "__main__":
    sys.exit(main())

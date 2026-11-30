"""Tests for the evaluation store, ground-truth agreement, and metrics."""

from __future__ import annotations

import json
from pathlib import Path

from src.db import get_connection
from src.db_schema import create_schema, table_exists
from src import eval_store


def _seed(conn, n_papers: int = 4):
    create_schema(conn)
    for i in range(1, n_papers + 1):
        conn.execute(
            """INSERT INTO papers
               (id, title, authors, year, abstract, publication_title, doi)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (i, f"Paper {i}", "A", 2020, f"abstract {i}", "Venue", f"10.0/{i}"),
        )
    conn.commit()


def _write_jsonl(path: Path, records: list[dict]):
    path.write_text("\n".join(json.dumps(r) for r in records), encoding="utf-8")


def test_create_schema_includes_eval_tables(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        create_schema(conn)
        for t in ("ground_truth", "ground_truth_consensus", "eval_runs", "evals", "llm_judge"):
            assert table_exists(conn, t), t


def test_ingest_eval_file_and_idempotent(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn)
    jsonl = tmp_path / "evals.jsonl"
    _write_jsonl(jsonl, [
        {"eval_id": "e1", "paper_id": 1, "method": "baseline_hybrid",
         "model": "deterministic", "prompt_id": "n/a", "decision": "in-scope",
         "score": 0.5, "matched_keywords": ["power analysis"], "temperature": 0.0, "run": 1},
        {"eval_id": "e2", "paper_id": 2, "method": "baseline_hybrid",
         "model": "deterministic", "prompt_id": "n/a", "decision": "out-of-scope",
         "score": 0.1, "matched_keywords": [], "temperature": 0.0, "run": 1},
    ])
    with get_connection(db) as conn:
        res = eval_store.ingest_eval_file(conn, jsonl)
        assert res == {"files": 1, "runs": 1, "evals": 2}
        res2 = eval_store.ingest_eval_file(conn, jsonl)  # idempotent upsert
        assert res2["evals"] == 2  # not 4
        runs = eval_store.list_runs(conn)
        assert len(runs) == 1
        assert runs[0]["n_evals"] == 2


def test_ground_truth_agreement_and_consensus(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 4)
    csv = tmp_path / "gt.csv"
    csv.write_text(
        "paper_id,annotator_id,label,confidence,rationale\n"
        "1,A,in-scope,0.9,side-channel\n"
        "2,A,out-of-scope,0.9,modeling\n"
        "3,A,hybrid,0.8,side+ml\n"
        "4,A,in-scope,0.9,side-channel\n"
        "1,B,in-scope,0.9,side-channel\n"
        "2,B,out-of-scope,0.9,modeling\n"
        "3,B,hybrid,0.8,side+ml\n"
        "4,B,out-of-scope,0.9,modeling\n",
        encoding="utf-8",
    )
    with get_connection(db) as conn:
        res = eval_store.ingest_ground_truth(conn, csv)
        # po=0.75, pe=0.3125 -> kappa=0.63636...
        assert res["kappa"] is not None
        assert abs(res["kappa"] - 0.6363636) < 1e-3
        consensus = {c["paper_id"]: c["consensus_label"] for c in res["consensus"]}
        assert consensus[4] == "disagree"   # annotators disagreed
        assert consensus[1] == "in-scope"   # unanimous


def test_compute_metrics_perfect_on_consensus(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 4)
    # ground truth: p1 in-scope, p2 out-of-scope, p3 hybrid, p4 disagree
    csv = tmp_path / "gt.csv"
    csv.write_text(
        "paper_id,annotator_id,label,confidence,rationale\n"
        "1,A,in-scope,0.9,x\n2,A,out-of-scope,0.9,x\n3,A,hybrid,0.8,x\n"
        "1,B,in-scope,0.9,x\n2,B,out-of-scope,0.9,x\n3,B,hybrid,0.8,x\n",
        encoding="utf-8",
    )
    jsonl = tmp_path / "evals.jsonl"
    _write_jsonl(jsonl, [
        {"eval_id": "e1", "paper_id": 1, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "in-scope", "score": 0.9, "temperature": 0.0, "run": 1},
        {"eval_id": "e2", "paper_id": 2, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "out-of-scope", "score": 0.1, "temperature": 0.0, "run": 1},
        {"eval_id": "e3", "paper_id": 3, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "hybrid", "score": 0.7, "temperature": 0.0, "run": 1},
        {"eval_id": "e4", "paper_id": 4, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "out-of-scope", "score": 0.2, "temperature": 0.0, "run": 1},
    ])
    with get_connection(db) as conn:
        eval_store.ingest_ground_truth(conn, csv)
        eval_store.ingest_eval_file(conn, jsonl)
        run_id = eval_store.list_runs(conn)[0]["id"]
        m = eval_store.compute_metrics(conn, run_id)
        assert m["n"] == 3  # p4 excluded (disagree)
        assert m["accuracy"] == 1.0
        assert m["kappa"] == 1.0
        assert m["per_class"]["hybrid"]["f1"] == 1.0


def test_roc_auc_separable():
    assert eval_store._roc_auc([1, 0, 1, 0], [0.9, 0.2, 0.8, 0.1]) == 1.0
    assert eval_store._roc_auc([1, 0, 1, 0], [0.1, 0.9, 0.2, 0.8]) == 0.0
    assert eval_store._roc_auc([1, 0], [0.5, 0.5]) == 0.5  # degenerate tie -> undefined
    assert eval_store._roc_auc([1, 1], [0.9, 0.8]) is None  # no negatives
    assert eval_store._roc_auc([0, 0], [0.9, 0.8]) is None  # no positives


def test_export_paper_sheet(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 3)
        out = tmp_path / "sheet.csv"
        n = eval_store.export_paper_sheet(conn, out)
    assert n == 3
    text = out.read_text(encoding="utf-8")
    assert "paper_id,doi,title" in text
    assert "1,10.0/1," in text

PROVENANCE_FIELDS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "reasoning_tokens",
    "cached_prompt_tokens",
    "system_fingerprint",
)


def _llm_record(paper_id: int, **overrides) -> dict:
    record = {
        "eval_id": f"e-{paper_id}",
        "paper_id": paper_id,
        "method": "llm",
        "model": "m",
        "prompt_id": "P2",
        "decision": "in-scope",
        "score": 0.9,
        "confidence": 0.9,
        "rationale": "r",
        "temperature": 0.0,
        "run": 1,
        "base_url": "https://api.example/v1",
        "models_snapshot": '[{"id": "m"}]',
        "prompt_tokens": 1234,
        "completion_tokens": 56,
        "total_tokens": 1290,
        "reasoning_tokens": 12,
        "cached_prompt_tokens": 1024,
        "system_fingerprint": "fp-1",
        "latency_ms": 842,
    }
    record.update(overrides)
    return record


def _evals_provenance_row(conn, run_id: int, paper_id: int) -> dict:
    row = conn.execute(
        """SELECT prompt_tokens, completion_tokens, total_tokens,
                  reasoning_tokens, cached_prompt_tokens, system_fingerprint,
                  latency_ms
           FROM evals WHERE run_id=? AND paper_id=?""",
        (run_id, paper_id),
    ).fetchone()
    return {c: row[c] for c in (*PROVENANCE_FIELDS, "latency_ms")}


def _run_provenance_row(conn, run_id: int) -> dict:
    row = conn.execute(
        "SELECT base_url, models_snapshot FROM eval_runs WHERE id=?", (run_id,)
    ).fetchone()
    return {"base_url": row["base_url"], "models_snapshot": row["models_snapshot"]}


def test_ingest_eval_file_persists_provenance(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 2)
    jsonl = tmp_path / "evals.jsonl"
    _write_jsonl(jsonl, [_llm_record(1), _llm_record(2, decision="out-of-scope")])
    with get_connection(db) as conn:
        res = eval_store.ingest_eval_file(conn, jsonl)
        assert res == {"files": 1, "runs": 1, "evals": 2}
        run_id = eval_store.list_runs(conn)[0]["id"]
        for paper_id in (1, 2):
            assert _evals_provenance_row(conn, run_id, paper_id) == {
                "prompt_tokens": 1234,
                "completion_tokens": 56,
                "total_tokens": 1290,
                "reasoning_tokens": 12,
                "cached_prompt_tokens": 1024,
                "system_fingerprint": "fp-1",
                "latency_ms": 842,
            }
        assert _run_provenance_row(conn, run_id) == {
            "base_url": "https://api.example/v1",
            "models_snapshot": '[{"id": "m"}]',
        }


def test_ingest_reingest_updates_evals_provenance_run_first_writer_wins(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 2)
    first = tmp_path / "first.jsonl"
    second = tmp_path / "second.jsonl"
    _write_jsonl(first, [_llm_record(1)])
    _write_jsonl(second, [
        _llm_record(
            1,
            decision="out-of-scope",
            base_url="https://changed.example/v1",
            models_snapshot='[{"id": "changed"}]',
            prompt_tokens=999,
            completion_tokens=1,
            total_tokens=1000,
            reasoning_tokens=None,
            cached_prompt_tokens=None,
            system_fingerprint="fp-2",
            latency_ms=42,
        )
    ])
    with get_connection(db) as conn:
        eval_store.ingest_eval_file(conn, first)
        eval_store.ingest_eval_file(conn, second)
        run_id = eval_store.list_runs(conn)[0]["id"]
        assert _evals_provenance_row(conn, run_id, 1) == {
            "prompt_tokens": 999,
            "completion_tokens": 1,
            "total_tokens": 1000,
            "reasoning_tokens": None,
            "cached_prompt_tokens": None,
            "system_fingerprint": "fp-2",
            "latency_ms": 42,
        }
        assert _run_provenance_row(conn, run_id) == {
            "base_url": "https://api.example/v1",
            "models_snapshot": '[{"id": "m"}]',
        }


def test_ingest_legacy_eval_file_without_provenance_fields(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 2)
    jsonl = tmp_path / "legacy.jsonl"
    _write_jsonl(jsonl, [
        {"eval_id": "e1", "paper_id": 1, "method": "baseline_hybrid",
         "model": "deterministic", "prompt_id": "n/a", "decision": "in-scope",
         "score": 0.5, "matched_keywords": ["power analysis"],
         "temperature": 0.0, "run": 1},
        {"eval_id": "e2", "paper_id": 2, "method": "baseline_hybrid",
         "model": "deterministic", "prompt_id": "n/a", "decision": "out-of-scope",
         "score": 0.1, "matched_keywords": [], "temperature": 0.0, "run": 1},
    ])
    with get_connection(db) as conn:
        res = eval_store.ingest_eval_file(conn, jsonl)
        assert res == {"files": 1, "runs": 1, "evals": 2}
        run_id = eval_store.list_runs(conn)[0]["id"]
        for paper_id in (1, 2):
            assert _evals_provenance_row(conn, run_id, paper_id) == {
                "prompt_tokens": None,
                "completion_tokens": None,
                "total_tokens": None,
                "reasoning_tokens": None,
                "cached_prompt_tokens": None,
                "system_fingerprint": None,
                "latency_ms": None,
            }
        assert _run_provenance_row(conn, run_id) == {
            "base_url": None,
            "models_snapshot": None,
        }


def test_ingest_eval_records_with_provenance_fields(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 1)
        res = eval_store.ingest_eval_records(conn, [_llm_record(1)])
        assert res == {"runs": 1, "evals": 1}
        run_id = eval_store.list_runs(conn)[0]["id"]
        assert _evals_provenance_row(conn, run_id, 1) == {
            "prompt_tokens": 1234,
            "completion_tokens": 56,
            "total_tokens": 1290,
            "reasoning_tokens": 12,
            "cached_prompt_tokens": 1024,
            "system_fingerprint": "fp-1",
            "latency_ms": 842,
        }
        assert _run_provenance_row(conn, run_id) == {
            "base_url": "https://api.example/v1",
            "models_snapshot": '[{"id": "m"}]',
        }


def test_ingest_eval_records_without_provenance_fields(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 1)
        res = eval_store.ingest_eval_records(conn, [
            {"eval_id": "e1", "paper_id": 1, "method": "baseline_hybrid",
             "model": "deterministic", "prompt_id": "n/a", "decision": "in-scope",
             "score": 0.5, "matched_keywords": [], "temperature": 0.0, "run": 1},
        ])
        assert res == {"runs": 1, "evals": 1}
        run_id = eval_store.list_runs(conn)[0]["id"]
        for field in PROVENANCE_FIELDS:
            assert conn.execute(
                f"SELECT {field} AS v FROM evals WHERE run_id=? AND paper_id=1",
                (run_id,),
            ).fetchone()["v"] is None
        assert _run_provenance_row(conn, run_id) == {
            "base_url": None,
            "models_snapshot": None,
        }


def test_ingest_coerces_string_token_values(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 2)
    jsonl = tmp_path / "evals.jsonl"
    _write_jsonl(jsonl, [
        _llm_record(1, prompt_tokens="123", completion_tokens=7,
                    total_tokens=130, reasoning_tokens=None,
                    cached_prompt_tokens="42"),
        _llm_record(2, prompt_tokens="garbage", completion_tokens="",
                    total_tokens="3.5", reasoning_tokens="abc",
                    cached_prompt_tokens=None),
    ])
    with get_connection(db) as conn:
        eval_store.ingest_eval_file(conn, jsonl)
        run_id = eval_store.list_runs(conn)[0]["id"]
        assert _evals_provenance_row(conn, run_id, 1) == {
            "prompt_tokens": 123,
            "completion_tokens": 7,
            "total_tokens": 130,
            "reasoning_tokens": None,
            "cached_prompt_tokens": 42,
            "system_fingerprint": "fp-1",
            "latency_ms": 842,
        }
        assert _evals_provenance_row(conn, run_id, 2) == {
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "reasoning_tokens": None,
            "cached_prompt_tokens": None,
            "system_fingerprint": "fp-1",
            "latency_ms": 842,
        }


def test_list_runs_returns_base_url(tmp_path):
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 1)
    with get_connection(db) as conn:
        eval_store.ingest_eval_records(conn, [_llm_record(1)])
        runs = eval_store.list_runs(conn)
        assert runs[0]["base_url"] == "https://api.example/v1"
    with get_connection(db) as conn:
        eval_store.ingest_eval_records(conn, [
            {"eval_id": "e2", "paper_id": 1, "method": "baseline_keyword",
             "model": "deterministic", "prompt_id": "n/a", "decision": "in-scope",
             "score": 0.5, "temperature": 0.0, "run": 1},
        ])
        runs = eval_store.list_runs(conn)
        by_method = {r["method"]: r for r in runs}
        assert by_method["llm"]["base_url"] == "https://api.example/v1"
        assert by_method["baseline_keyword"]["base_url"] is None



# ---------------------------------------------------------------------------
# _coerce_int (stage-3 review carry-over)
# ---------------------------------------------------------------------------

def test_coerce_int_rejects_bool():
    """bool subclasses int; True/False are not token counts -> None."""
    assert eval_store._coerce_int(True) is None
    assert eval_store._coerce_int(False) is None


def test_coerce_int_strips_whitespace_string():
    assert eval_store._coerce_int(" 123 ") == 123


def test_compute_metrics_score_none_hybrid_is_positive(tmp_path):
    """The score-None fallback (eval_store.py compute_metrics) must use the kept
    mapping: a hybrid decision with no numeric score is the positive class (1.0),
    consistent with the binary block that maps in-scope+hybrid -> include. Under
    the old in-scope-only fallback this hybrid row would score 0.0 and the
    kept-AUC would drop to 0.5."""
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 2)
    csv = tmp_path / "gt.csv"
    csv.write_text(
        "paper_id,annotator_id,label,confidence,rationale\n"
        "1,A,hybrid,0.9,x\n2,A,out-of-scope,0.9,x\n"
        "1,B,hybrid,0.9,x\n2,B,out-of-scope,0.9,x\n",
        encoding="utf-8",
    )
    jsonl = tmp_path / "evals.jsonl"
    _write_jsonl(jsonl, [
        # hybrid gold, hybrid decision, NO numeric score -> kept positive (1.0)
        {"eval_id": "e1", "paper_id": 1, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "hybrid", "score": None, "temperature": 0.0, "run": 1},
        # out-of-scope gold, out-of-scope decision, NO numeric score -> negative (0.0)
        {"eval_id": "e2", "paper_id": 2, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "out-of-scope", "score": None, "temperature": 0.0, "run": 1},
    ])
    with get_connection(db) as conn:
        eval_store.ingest_ground_truth(conn, csv)
        eval_store.ingest_eval_file(conn, jsonl)
        run_id = eval_store.list_runs(conn)[0]["id"]
        m = eval_store.compute_metrics(conn, run_id)
    assert m["n"] == 2
    # kept mapping: hybrid -> 1.0 (positive) ranks above out-of-scope -> 0.0
    assert m["auc_kept"] == 1.0


def test_compute_metrics_binary_kept_mapping(tmp_path):
    """The binary block treats kept (in-scope + hybrid) as the positive class:
    a hybrid decision on hybrid gold is a true include, a missed hybrid gold is
    a false negative; 3-class outputs are unchanged."""
    db = tmp_path / "t.db"
    with get_connection(db) as conn:
        _seed(conn, 4)
    csv = tmp_path / "gt.csv"
    csv.write_text(
        "paper_id,annotator_id,label,confidence,rationale\n"
        "1,A,hybrid,0.9,x\n2,A,in-scope,0.9,x\n3,A,out-of-scope,0.9,x\n"
        "1,B,hybrid,0.9,x\n2,B,in-scope,0.9,x\n3,B,out-of-scope,0.9,x\n",
        encoding="utf-8",
    )
    jsonl = tmp_path / "evals.jsonl"
    _write_jsonl(jsonl, [
        # hybrid gold, hybrid decision -> binary include/include (true positive;
        # the kept mapping must count hybrid as a positive class)
        {"eval_id": "e1", "paper_id": 1, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "hybrid", "score": 0.9, "temperature": 0.0, "run": 1},
        # in-scope gold, out-of-scope decision -> binary include/exclude
        # (false negative: a kept paper the screen missed)
        {"eval_id": "e2", "paper_id": 2, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "out-of-scope", "score": 0.7, "temperature": 0.0, "run": 1},
        # out-of-scope gold, out-of-scope decision -> binary exclude/exclude
        {"eval_id": "e3", "paper_id": 3, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "out-of-scope", "score": 0.1, "temperature": 0.0, "run": 1},
        # p4 is consensus 'disagree' and must be excluded from all metrics
        {"eval_id": "e4", "paper_id": 4, "method": "llm", "model": "m",
         "prompt_id": "P2", "decision": "out-of-scope", "score": 0.2, "temperature": 0.0, "run": 1},
    ])
    with get_connection(db) as conn:
        eval_store.ingest_ground_truth(conn, csv)
        eval_store.ingest_eval_file(conn, jsonl)
        run_id = eval_store.list_runs(conn)[0]["id"]
        m = eval_store.compute_metrics(conn, run_id)
    assert m["n"] == 3  # p4 excluded (disagree)
    assert "auc_kept" in m
    assert "auc_in_scope" not in m
    assert m["auc_kept"] == 1.0  # kept scores 0.9/0.2 above out-of-scope 0.1
    assert m["binary_confusion"]["include"]["include"] >= 1   # hybrid/hybrid
    assert m["binary_confusion"]["include"]["exclude"] >= 1   # missed kept paper
    assert m["binary_confusion"]["exclude"]["include"] == 0
    assert m["binary_confusion"]["exclude"]["exclude"] == 1
    # 3-class block is unchanged: hybrid class is perfect (1/1)
    assert m["per_class"]["hybrid"]["precision"] == 1.0
    assert m["per_class"]["hybrid"]["recall"] == 1.0
    assert m["per_class"]["hybrid"]["f1"] == 1.0

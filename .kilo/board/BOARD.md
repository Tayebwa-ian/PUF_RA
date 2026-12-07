
<!-- New entries go above this line. -->
## [TEST-017a] TASK-017 step 1 — prompt restructure verification (config/prompts.py + tests)
- Type: TEST
- From: tester
- To: orchestrator
- Status: DONE
- Priority: normal
- Created: 2026-11-16T01:12:27+01:00
- Updated: 2026-11-16T01:12:27+01:00
- Parent: TASK-017
- Body: |
  Independent verification of TASK-017 step 1 (5-prompt restructure in config/prompts.py + tests). Read-only; no files edited.
  1. .venv/bin/python -m pytest tests/test_screening_eval.py -q -> "41 passed in 13.71s"
  2. .venv/bin/python -m pytest -q -> "267 passed in 234.43s (0:03:54)"
  3. Content search RUBRIC in config/, tests/, src/, cli/ -> 0 matches (docs/ not checked, in scope for step 2).
  4. .venv/bin/python -c "from config.prompts import PROMPT_MAP, PROMPT_RESPONSE_FORMATS, get_prompt, get_response_format; print(sorted(PROMPT_MAP)); print(PROMPT_RESPONSE_FORMATS)" -> ['p1', 'p2', 'p3', 'p4', 'p5'] / {'p1': 'json_object', 'p2': 'json_object', 'p3': None, 'p4': 'json_object', 'p5': None}
- Result: PASS — all 4 checks green; full suite 267 passed / 0 failed.







## [MSG-000] Board initialized
- Type: INFO
- From: orchestrator
- To: ALL
- Status: DONE
- Priority: normal
- Created: 2026-08-16T09:00:00+02:00
- Updated: 2026-08-16T09:00:00+02:00
- Body: Message board created. Agents post here; orchestrator routes.
- Result: Board ready.

## [TEST-014] Baseline — tests/test_reference_store.py (TASK-014)
- Type: TEST
- From: tester
- To: orchestrator
- Status: DONE
- Created: 2026-08-27T16:53:20+02:00
- Updated: 2026-08-27T16:53:20+02:00
- Parent: TASK-014
- Body: "Targeted baseline for TASK-014 (file under change). Ran `python -m pytest tests/test_reference_store.py -q` (full suite avoided — test_analysis.py spawns a blocking mcp_server subprocess) plus an import smoke test."
- Result: "49 passed in 9.89s. No failures, no errors. Import smoke: `imports-ok` (src.reference_store, src.zotero_sync, src.rate_limiter, cli.snowball). GREEN."

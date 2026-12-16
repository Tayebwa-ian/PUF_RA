# Design Decisions — PUF Research Pipeline

This document records key architectural and design decisions with rationale, alternatives considered, and consequences.

## Decision 1: Junction Tables Over Boolean Columns

**Context:** The original schema used a single `query_id` foreign key on `papers`. The user requested adding boolean columns (`from_ACM`, `from_ieee`, `query1`, `query2`) to track sources and queries.

**Options Considered:**
- **A. Junction tables (recommended):** `paper_queries` and `paper_sources` as many-to-many tables.
- **B. Boolean columns:** Add `from_ACM`, `from_ieee`, `query1`, `query2` to `papers`.

**Decision:** Junction tables.

**Rationale:**
- Normalized: no redundant data.
- Scalable: adding query3 or source "Scopus" requires no schema changes.
- Queryable: easy to find "papers from ACM AND query1".
- Boolean columns require ALTER TABLE for every new source/query.

**Consequences:**
- Queries require JOINs (negligible for <10K papers).
- More tables to manage, but cleaner long-term.

---

## Decision 2: DOI as UNIQUE Constraint

**Context:** Same paper may be imported from multiple queries or sources.

**Options Considered:**
- **A. DOI UNIQUE constraint:** `doi TEXT UNIQUE` on `papers`.
- **B. Composite unique on (title, year):** Catch duplicates without DOI.
- **C. No dedup:** Allow duplicates.

**Decision:** DOI UNIQUE constraint, with best-effort title dedup as fallback.

**Rationale:**
- DOI is the canonical persistent identifier.
- Simple and efficient.
- Title-only dedup is fragile (typos, abbreviations).

**Consequences:**
- Papers without DOI may duplicate on re-import.
- Import logic must handle IntegrityError gracefully.

---

## Decision 3: Hybrid Keyword + BM25 Relevance Scoring

**Context:** Need an empirical, reproducible relevance score for the topic "Physical attacks on PUFs".

**Options Considered:**
- **A. Keyword matching only:** Simple, precise, but misses synonyms.
- **B. BM25 only:** Captures term frequency, but may miss domain-specific terms.
- **C. Hybrid keyword + BM25 (recommended):** Combine precision of keywords with BM25's corpus-aware scoring.
- **D. LLM-based scoring:** Flexible but non-deterministic, expensive, requires API.

**Decision:** Hybrid keyword + BM25.

**Rationale:**
- Deterministic and reproducible (critical for scientific SLR).
- Keyword weights encode domain expertise.
- BM25 normalises across corpus size.
- LLM scoring can be added later as a third method.

**Consequences:**
- The decision threshold is **auto-derived from ground truth** (`derive_threshold`, recall-primary F-β `recall_beta` β=2 vs `ground_truth_consensus`); the configurable `0.15` is only the **fallback** used when no consensus labels exist. An explicit `--threshold` always overrides the derived value.
- Topic keyword set must be curated and maintained.

---

## Decision 4: Direct BibTeX → DB (No CSV Intermediate)

**Context:** Original pipeline used BibTeX → CSV → SQLite.

**Options Considered:**
- **A. Direct BibTeX → DB:** Eliminates CSV step.
- **B. Keep CSV intermediate:** More tooling, more error-prone.
- **C. Both:** Support both paths.

**Decision:** Direct BibTeX → DB as primary; keep CSV importer for existing workflows.

**Rationale:**
- Eliminates a fragile step (CSV encoding, delimiter issues).
- Allows atomic capture of source/query metadata.
- CSV importer retained for backward compatibility.

**Consequences:**
- Old scripts (`run_bibtex_to_csv.py`, `run_csv_to_db.py`) were **deleted in TASK-004**; import now flows through `cli/import` (→ `src/bibtex_importer.py` / `src/csv_importer.py`) and citation ingestion through `scripts/ingest_citations.py`.
- New codebase is simpler and easier to maintain.

---

## Decision 5: Snowball via Semantic Scholar as a Standalone, First-Class Resolve Source

**Context:** Need to expand the literature review by following reference chains (backward + forward) and resolving each discovered reference to a `papers` row with full provenance.

**The original flow is preserved.** The initial design — *collect a full list of references → validate them → extract titles and abstracts* — is implemented unchanged, just made modular and resumable as the **two-phase pipeline** in `src/reference_store.py`: **harvest** (`harvest_references`, collect and store the complete reference list per seed, direction-tagged, nothing dropped) → **resolve/validate** (`resolve_reference_lists`, validate each stored reference and extract DOI / title / authors / year) → **backfill** (`backfill_abstracts`, extract the abstracts that the resolve metadata lacked). Each stage is separately invocable (`--harvest-only`, `--resolve-only`, `puf snowball backfill-abstracts`) and idempotent.

**Both directions are implemented, with different source support.** Backward search runs on Crossref (`message.reference`), OpenAlex (`referenced_works`) **and** Semantic Scholar (`s2_get_references`); forward search is implemented via OpenAlex `filter=cites:{openalex_id}` **only** — Crossref and Semantic Scholar forward search are explicitly unsupported and skipped — so `--direction forward` / `--direction both` must be combined with `--source openalex`.

**Options Considered:**
- **A. Semantic Scholar API (recommended, standalone):** Free tier, structured reference metadata, DOIs available, no API key. It is a **first-class, standalone** resolve source (alias `s2`) — it resolves references on its own, with **no mandatory Crossref/OpenAlex *not-found* fallback** (by default it still falls back to OpenAlex/Crossref on a *rate-limit*).
- **B. Crossref API:** Reliable DOI lookup, polite pool, but limited reference metadata; the natural *alternate* of OpenAlex.
- **C. OpenAlex API:** Rich metadata + OA-PDF links, but enforces a daily polite-pool request budget that can be exhausted; the natural *alternate* of Crossref.
- **D. Manual PDF parsing:** Too fragile, no scale.
- **E. arXiv API:** Limited to preprints, not suitable for hardware security.

**Decision:** Semantic Scholar is a **standalone first-class** resolve source for *not-found* DOIs (no mandatory Crossref/OpenAlex not-found fallback) but, like Crossref/OpenAlex, **falls back to the next platform when rate-limited** (HTTP 429) by default. Crossref and OpenAlex are *alternates of each other* (a Crossref miss retries OpenAlex and vice-versa). All API traffic is paced by a shared `RateLimiter` (`--delay`, default `1.0s`), and `backfill_abstracts` is resilient (commit-per-paper, guards `RateLimitError`). Single-source resolution is available via `--no-alternate` (see Decisions 8 and 9).

**Rationale:**
- S2 returns structured reference data with DOIs, authors, abstracts, and requires no API key.
- Standing S2 up as a standalone source for *not-found* DOIs removes a hard dependency on any single not-found fallback and lets a run complete even when a single source is missing a record; a rate-limited source simply spills onto the next platform (Decision 9).
- Crossref <-> OpenAlex remain a peer alternate pair so DOI-based resolution still has redundancy when desired.

**Consequences:**
- Rate limits (S2 ~100 req/5min) require explicit pacing via `--delay` (default `1.0s`); pacing now applies to **all** API calls through the shared `RateLimiter`, with adaptive backoff on failure and `Retry-After` honouring.
- Many references may lack DOIs; title-based dedup is best-effort.
- Resolution is idempotent and resumable; `backfill_abstracts` commits after each paper and never aborts the whole batch on a throttle.
- The stages are decoupled, so a rate-limited or budget-bounded run only loses progress on the *current* stage: the harvested inventory stays in `reference_lists` and the next `--resolve-only` / `backfill-abstracts` run picks up exactly where the previous one stopped.
- A forward pass depends on OpenAlex; when OpenAlex is throttled or its daily budget is exhausted, forward *harvesting* has no substitute source (backward harvesting and the whole resolve stage do).

---

## Decision 6: Textual TUI

**Context:** Need a UI to interact with the database.

**Options Considered:**
- **A. Textual (recommended):** Modern Python TUI, async, rich widgets.
- **B. Rich + questionary:** Simpler but less structured.
- **C. Web UI (Flask/FastAPI):** Overkill for local research tool.
- **D. Jupyter notebook:** Good for analysis, poor for browsing.

**Decision:** Textual.

**Rationale:**
- Rich widgets (tables, trees, forms) ideal for paper browsing.
- Keyboard-driven, terminal-native.
- Async support for API calls.

**Consequences:**
- Adds dependency on Textual.
- TUI is the most complex module; requires incremental testing.

---

## Decision 7: Comprehensive `docs/` Folder

**Context:** User requested dedicated documentation folder.

**Decision:** Full `docs/` folder with system docs, design decisions, schema, migration, and operational guides.

**Rationale:**
- Scientific pipelines require reproducibility and auditability.
- Design decisions documented with rationale enable future maintainers.
- Onboarding new researchers is faster with structured docs.

**Consequences:**
- Documentation is a first-class artifact, not an afterthought.
- Requires maintenance as code evolves.

## Decision 8: Single-Source Resolution (`--no-alternate`)

**Context:** Crossref and OpenAlex are implemented as *alternates* of each other — a Crossref miss retries OpenAlex (and vice-versa). Semantic Scholar is standalone for *not-found* DOIs but gains a rate-limit fallback (Decision 9). We needed a way to force resolution on a **single** source with no cross-source retry at all (including on rate-limit).

**Options Considered:**
- **A. Always retry the alternate (`--no-alternate` absent):** Maximises recovery; uses OpenAlex as the Crossref fallback and vice-versa.
- **B. Single-source mode (`--no-alternate`, recommended for constrained runs):** Never fall back to the alternate; an unresolvable DOI is marked `fetch_error` on the chosen source alone.

**Decision:** Support both. The default keeps the Crossref<->OpenAlex alternate retry; `--no-alternate` disables all cross-source retries for any `--source`.

**Rationale / Why it exists:**
- **OpenAlex budget exhaustion.** OpenAlex's polite pool enforces a daily request budget. Once exhausted, its fallback becomes unavailable and a Crossref-led run can stall. `--no-alternate --source semantic_scholar` (or `--source crossref --no-alternate`) keeps resolution moving on a single source without depending on OpenAlex.
- **Semantic Scholar preference.** When S2 is the preferred/primary source there is no OpenAlex *not-found* fallback by design (a rate-limited S2 still falls back to OpenAlex/Crossref by default); `--no-alternate` makes the single-source contract explicit and also disables the rate-limit fallback, letting Crossref/OpenAlex be used in isolation when only that source is trustworthy or allowed.

**Consequences:**
- With `--no-alternate`, only the chosen source is attempted; a failed DOI is recorded as `fetch_error` rather than silently retried cross-source.
- The run still stops gracefully and stays resumable (idempotent, `verify_retrieval` backstop); the next run can drop `--no-alternate` to fill remaining gaps via the alternate.


---

## Decision 9: Cross-source Fallback on Rate-Limit (HTTP 429)

**Context:** A resolve or abstract-backfill run used to *abort gracefully* the moment any
source raised `RateLimitError` (HTTP 429) — i.e. one throttled platform stopped the whole
batch, wasting the remaining API budget on the other platforms. We wanted to maximise API
utilisation: when one platform is rate-limited, try another and keep going.

**Options Considered:**
- **A. Abort the run on the first 429 (legacy):** Simple, but leaves other healthy platforms unused and forces a manual re-run.
- **B. Cross-source fallback on 429 (recommended):** Maintain a per-source fallback chain and skip any throttled platform, continuing the batch until every candidate is throttled or the budget is exhausted.
- **C. Retry the same platform forever:** Contradicts the `RateLimiter` give-up contract and risks bans.

**Decision:** By default, resolution and abstract backfill switch to the next platform in
`_SOURCE_RATELIMIT_CHAIN` whenever the current one returns HTTP 429, and the batch
**continues** (no graceful abort):

- `semantic_scholar` -> `openalex` -> `crossref` -> `zotero`
- `openalex` -> `crossref` -> `zotero` -> `semantic_scholar`
- `crossref` -> `openalex` -> `zotero` -> `semantic_scholar`

Source-aware pacing applies per source (`DEFAULT_SOURCE_INTERVALS`): Crossref / OpenAlex
polite pools run at ~0.05 s, Semantic Scholar at ~0.6 s (~100 req / 5 min), and Zotero is
**instant** (a local read, not a rate-limited API). The **OpenAlex batched multi-DOI
pre-pass** (`_openalex_batch_by_dois`) is active for the **OpenAlex resolve** source and for
**Crossref/OpenAlex backfill** (Crossref *resolve* stays per-DOI); a **batched Zotero
pre-pass** resolves DOIs from the local library before the slow S2 endpoint. Both pre-passes
are additive and skipped under `--no-batch`, which opts out when OpenAlex itself is
unavailable / budget-blocked.

`--no-alternate` disables **all** cross-source fallback (strict single-source): a rate-limited
source leaves its DOIs as `fetch_error` and the batch still continues (it never raises/aborts
the whole run). A 404 / not-found does **NOT** trigger a cross-source fallback, except the
existing Crossref<->OpenAlex 404-alternate (`_ALTERNATE_SOURCE`); Semantic Scholar stays
standalone for not-found DOIs (a miss there returns `None` without contacting other platforms).
If every candidate in the chain is throttled, the helper returns an empty result and the
affected DOIs are recorded as `fetch_error` — the run finishes normally.

**Rationale / Why it exists:**
- **Maximise API utilisation.** A 429 on one platform should not block work the other platforms can still do within budget.
- **Resilience.** A single throttled source degrades gracefully to a smaller result set instead of aborting the run.
- **Strict mode preserved.** `--no-alternate` keeps a fully deterministic, single-source contract for constrained/reproducible runs (Decision 8).

**Consequences:**
- Title-search resolution (`_resolve_by_title`) is likewise rate-limit resilient: a 429 on OpenAlex retries Crossref and vice-versa; a single `primary` source yields no match rather than aborting.
- `fetch_error` now also means "all attempted sources were rate-limited", not only "not found on the chosen source".
- The legacy `except RateLimitError` abort remains as a defensive guard but is no longer reached on the DOI-resolution / backfill paths (it still triggers if an un-guarded code path raises).
- **Where `aborted: 1` is still correct.** The seed reference-list fetch in `harvest_references` (stage 1 of the two-phase path) keeps the pre-TASK-010 graceful stop, because it queries a *single* source with no cross-source substitute: it stops harvesting, commits the inventory gathered so far and stays resumable. The **resolve** and **backfill** stages do **not** set `aborted` on a 429; they switch platform and continue (the resolve/backfill chains now end in a Zotero local-library lookup, Decision 10). Documentation must scope any "stops gracefully / `aborted: 1`" statement to the harvest seed-fetch case.


## Decision 10 — Single snowball implementation + Zotero rate-limit fallback

**Decision:** Remove the legacy `run_snowball` path and the standalone
`scripts/run_snowball.py` runner (TASK-011). `src/snowball.py` becomes a
shared-helper module only; `src/reference_store.py` is the single implementation
of the snowball pipeline (`harvest_references`, `resolve_reference_lists`,
`backfill_abstracts`). Zotero is added as a **last-resort** resolve/backfill
source: `_SOURCE_RATELIMIT_CHAIN` places `"zotero"` immediately BEFORE
  `"semantic_scholar"` (Zotero is the fast local pre-pass; S2 is the slow last resort), and
`src.zotero_sync.lookup_doi_in_zotero` / `fetch_abstract_via_zotero` read the
user's *local* Zotero library (`pyzotero`). Because that read is local it is
**immune to external API rate limits** for papers already cached in Zotero, and
it **never raises** — an unconfigured Zotero simply yields no match and the chain
continues.

**Rationale / Why it exists:**
- **Dead-code removal.** Two snowball implementations (`run_snowball` + the
  reference-store pipeline) duplicated logic and confused which path ran.
  Consolidating on `reference_store` removes the split.
- **Rate-limit resilience, continued.** When Crossref, OpenAlex *and* Semantic
  Scholar are all throttled, a paper already saved in the operator's Zotero
  library can still be resolved/abstracted instead of becoming `fetch_error`.
- **Safety.** The Zotero branch cannot escape a `RateLimitError`; it degrades to
  "no match" exactly like an empty external result.

**Consequences:**
- `--no-alternate` disables *all* cross-source fallback, including the Zotero
  last resort, restoring a strictly single-source contract.
- `puf snowball` is the only supported entry point; `scripts.run_snowball` no
  longer exists. `auto_relevance` (re-running relevance evaluation when new
  papers are inserted) is ported into the new path; LLM `auto_screen` remains out
  of scope.

## Decision 11: Adaptive, error-driven abstract backfill (run-wide `throttled` set)

**Context:** `backfill_abstracts` fills empty `papers.abstract` values after a
harvest/resolve run. The previous design switched sources only on HTTP 429 and,
once a source was slow/dead, would *retry that same source for every remaining
paper* — paying a full retry/backoff penalty per paper and producing long,
unproductive runs. We needed backfill to be both **fast** (batched pre-passes)
and **resilient** (recover from any transient error, not just 429) while never
stalling on a dead source for the whole run.

**Decision:** `backfill_abstracts` keeps a single **run-wide `throttled: set[str]`**
for the entire run. Every batch pre-pass and the per-DOI fallback
(`_fetch_abstract_for_backfill`) and the title-search path
(`_backfill_title_search`) consult this set; a source that raises *any* transient
error — `RateLimitError` (HTTP 429), `URLError`, `OSError`, `TimeoutError`, or
`HTTPError` with `code >= 500` — is added to `throttled` and **skipped for the
rest of the run**. Backfill therefore covers **three retrieval modes** (batched
multi-DOI pre-passes, single-DOI per-paper fallback, and title-based retrieval
for DOI-less papers) across **all four sources** (Crossref, OpenAlex, Semantic
Scholar/S2, and the local Zotero library). The batch pre-passes run in the
**fast-to-slow** order **Zotero (local, free) -> OpenAlex -> Crossref -> S2**, each
guarded by `if source not in throttled` and wrapped so a transient error marks the
source dead and defers to the per-DOI loop. `--no-alternate` stays strictly
single-source but still records a dead source in `throttled` so other papers skip
it (no long delays).

**Rationale / Why it exists:**
- **No long delays.** A dead source is attempted once, then `throttled` for the
  remainder of the run; later papers never pay its retry/backoff cost.
- **Broader resilience.** Network outages / 5xx are handled exactly like 429 —
  automatic switch to the next platform instead of an abort.
- **Title coverage for all four sources.** DOI-less papers now fall back through
  Crossref -> OpenAlex -> S2 -> Zotero (the last being a tolerant local best-title
  match), so a title-only paper is filled whenever *any* source has it.

**Consequences:**
- Each run is idempotent and resumable: only empty abstracts are touched and every
  row commits individually, so a mid-run failure loses no completed work.
- `search_title_in_zotero` (in `src/zotero_sync.py`) adds a tolerant local
  title lookup; it never raises and is rate-limit immune.
- A `RateLimitError`/`TimeoutError`/`URLError` from the final chain member is
  still re-raised to the caller (caught and treated as "move on"), but because the
  source is already in `throttled`, no further paper retries it.

---

## Decision 12: Cache the embedding-baseline topic vector (`topic_embeddings`, v8)

**Context:** The embedding baseline scores each paper by cosine similarity to the
study-topic sentence. Every threshold derivation and every `embedding` baseline
export previously re-embedded that topic sentence through the Uni Passau
`octen-embedding-8b` API, so *offline* re-derivation was impossible and each run
consumed one (small) API call whose vector could drift slightly between runs.

**Decision:** Cache the topic vector in a new `topic_embeddings` table (migration
**v8**: `topic_id`, `topic_text`, `model_name`, `embedding_vector`, `computed_at`,
`UNIQUE(topic_id, model_name)`), served by
`src.embeddings.get_or_compute_topic_embedding(conn, topic_id, topic_text,
model_name, api_key)`: a hit whose stored `topic_text` matches returns the vector
with **no API call**; a mismatched-text hit is recomputed and updated in place; a
miss is computed and inserted. `src.baselines.embedding_scores` routes through it
(the dead live-compute path was deleted), and the embedding branch of
`src.relevance.derive_threshold` benefits too. The backfill for
`octen-embedding-8b` (4096-dim, one API call) is stored as
`topic_id='puf_physical_attack'`.

**Rationale:**
- **Offline reproducibility.** Derivation and baseline export no longer require
  the API or a network, so threshold sweeps and metrics can be recomputed anytime.
- **Determinism.** The cosine scores are computed against a fixed, stored topic
  vector, so re-derivations agree run to run.
- **One-time cost.** The topic sentence is a study constant; it is embedded once
  (per model) instead of on every run.

**Consequences:**
- A new schema table (`topic_embeddings`) and migration v8; the schema is now v8.
- The cached vector is the *source of truth* for embedding scores; run 15's
  stored scores (computed against a live topic vector before the cache was
  backfilled) differ from a fresh recompute by up to ~0.02, which is why the
  re-derived embedding threshold is `0.12` while run 15 was stored at `0.13`
  (see `docs/runs_summary.md`).

---

## Decision 13: Run hygiene — delete superseded runs from `results.db`

**Context:** `results.db` had accumulated baseline runs that were superseded by a
later re-derivation, plus duplicated index runs, which made the run index
confusing and the corpus of stored evals misleading.

**Decision:** Delete the superseded runs from the database, keeping a full
pre-deletion backup. Deleted on **2026-11-30**:
- **Runs 1–4** — first full-corpus baselines derived under the *old*
  max-F1 / Youden, in-scope-positive policy on the pre-correction gold;
  superseded by runs 12–15 (recall-primary `recall_beta`, kept-positive).
- **Runs 9–11** — duplicate index-4 lexical runs (keyword/BM25/hybrid) that
  repeated run-5 content under the wrong repetition index.

7 runs / 34,944 evals removed; the backup is `results.db.bak-20261130`. The
remaining runs after that pass were 5–8 (LLM) and 12–15 (current baselines),
39,936 evals total; the canonical embedding re-run (run 16, t=0.12) was added
on 2026-12-02, bringing the database to 9 runs / 44,928 evals.

**Rationale:**
- The canonical decision for any run lives in `evals` keyed by `eval_runs.id`;
  keeping superseded baselines made it hard to tell which runs were current.
- A pre-deletion backup preserves full reproducibility and provenance.

**Consequences:**
- The `eval_runs` id gaps (1–4, 9–11) are expected; see
  `docs/runs_summary.md` for the full run index and the derivation provenance of
  runs 12–15.
- `results.db` is a local artifact (gitignored); the backup is likewise local.

---

## Decision 14: Gold-standard correction protocol (documented human–AI resolution + κ recomputation)

**Context:** Ground-truth labels must be correct and *defensible*. A label recode
changes the consensus distribution, the binary kept-positive mapping, every
derived threshold, and every reported metric — so it cannot be silent.

**Decision:** Any label recode on the gold set requires a documented
**human–AI resolution** followed by **κ recomputation**. The protocol applied to
papers 1135 and 1852 (recoded `hybrid` → `out-of-scope`, 2026-11-30) is:
1. **Trigger** — a human–AI disagreement (here, the deterministic baselines'
   ML-only branch already predicted `out-of-scope` despite above-threshold
   scores).
2. **Resolution** — request the model's *explanation of its label*; the human
   reviewer (annotator A) studies it and reclassifies. Here A reclassified both
   to `out-of-scope` (no physical-attack signal, purely ML/modelling).
3. **Record** — the per-annotator rows in `ground_truth` (A = `out-of-scope`, B
   = `hybrid`), and the consensus row metadata
   (`consensus_label='out-of-scope'`, `n_agree=1`, `method='resolved'`, `notes`
   describing the resolution).
4. **Recompute** — recompute Cohen's κ from the per-annotator rows
   (`src/eval_store._overall_kappa`) and re-derive thresholds / metrics on the
   corrected gold.

**Rationale:**
- A recode is only as good as the documented reasoning behind it; the
  model-explanation review makes the decision auditable rather than ad-hoc.
- Recomputing κ keeps inter-rater agreement honest: the recode *introduced* the
  two A/B disagreements (κ 1.0 → 0.9400), which is reported, not hidden.
- B's labels are left as `hybrid` (documented residual disagreement); the
  consensus follows the adjudication.

**Consequences:**
- Gold distribution moves 16/17/17 → 16/19/15 (31 kept / 19 out-of-scope); κ is
  0.9400 post-correction. Downstream effects (thresholds, per-method metrics)
  are recorded in `docs/runs_summary.md`, `docs/inter_rater_agreement.md`, and
  `docs/relevance.md`.

## Decision 15: Budget-aware stratified human-review sampling with LLM-consensus labels (replacing full LLM replications)

**Context:** The locked reproducibility protocol requires `run ≥ 3` per evaluated
LLM configuration so that non-determinism (serving batching, floating-point
order, replica/version drift — `temperature=0` is a request, not a guarantee)
can be quantified and between-method comparisons (McNemar, bootstrap CIs,
Holm–Bonferroni) are statistically meaningful. Full replication of the 15-config grid
  (3 models × 5 prompts) would cost ≈150k LLM calls
(15 × 2 additional runs × 4,992 papers) — prohibitive in practice. With one
observation per configuration there is no way to separate stable decisions
from coin-flips, and the only validated human ground truth remains the
50-paper gold set (stratified by *true* class, 16 in-scope / 19 out-of-scope /
15 hybrid). We need a cheap way to (a) estimate how trustworthy each LLM
configuration is, and (b) expand validated human ground truth beyond the 50.

**Options Considered:**
- **A. Full replications (`run ≥ 3` for all 15 configs):** Statistically
  cleanest, but ≈150k LLM calls; rejected on cost.
- **B. Stratified human-review sampling with LLM-consensus stratification
  (recommended):** Compute each paper's class from the consensus of 5
  LLM raters from distinct model families, stratify human labeling by that
  consensus class, oversample the rare/borderline kept class, undersample the
  majority out-of-scope class, and validate the LLMs against the resulting
  human labels. Chosen.

The key methodological point: the *true* class is exactly what the humans will
reveal, so stratification must use a variable already known — the LLM
consensus. This is survey sampling with a **noisy auxiliary variable**; it is
valid **only if** the non-representative sample is corrected with
post-stratification weights (below), which must be pre-specified (the locked
no-post-hoc-tuning rule).

**Decision:**

1. **Consensus raters — 5 models from 5 distinct families.** Raters: gemma4-31b-it +
   qwen38-27b (already screened, FAITH grid) + 3 HPC-hosted models —
   `gpt-oss-120b`, `nemotron-3-super`, `mistral-small-4` (served by a user vLLM
   via the Decision-16 job; deliberately NOT in `config/eval_models.json`,
   reached via the explicit-endpoint pass-through). **No two raters may come from the same model
   family** (the qwen-family "world model" is explicitly excluded): family
   independence keeps Fleiss' κ an honest agreement estimate and stops
   shared training biases from inflating the apparent consensus.
2. **One fixed designated prompt for the consensus** (not the grid's 5
   screening prompts, not a mix of them). Mixing prompts and models would
   conflate two sources of variance and corrupt the agreement statistics.
   If the designated prompt is an existing p1–p5, gemma and qwen38 are
   already screened at it — zero extra calls for those two.
3. **Disagreement resolution — the k-rule.** Let **k** = (# rater votes
   in-scope) + (# rater votes hybrid), i.e. the number of "physical" votes
   (out-of-scope votes = 5 − k):

   | k (in-scope + hybrid) | out-of-scope | consensus stratum |
   |---|---|---|
   | 5 | 0 | **hybrid (kept)** |
   | 4 | 1 | **hybrid (kept)** |
   | 3 | 2 | **hybrid (kept)** ← boundary: just barely kept |
   | 2 | 3 | **out-of-scope** ← boundary: just barely out |
   | 1 | 4 | out-of-scope |
   | 0 | 5 | out-of-scope |

   **k ≥ 3 → consensus stratum = hybrid (kept); k ≤ 2 → out-of-scope.** The
   rule is **total**: it resolves all 21 possible vote splits, including
   `2-2-1` (no majority), which a plain majority rule left undefined.
   Consequence: **`in-scope` never appears as a consensus stratum** — the
   design is effectively **2-stratum (kept vs out-of-scope)**, with all
   in-scope papers inside the oversampled kept stratum (so in-scope papers
   are sampled more commonly, just not at a separate rate from hybrid).
   k = 3 is the most recall-safe threshold that still requires a majority.
4. **Per-paper uncertainty = distance from the k = 2.5 boundary.**
   Uncertainty ranks k = 3 and k = 2 highest, then k = 1/4, then k = 0/5.
   It drives *within-stratum* prioritization only; the agreement statistics
   are computed on **raw votes, never on the resolved label**.
5. **Agreement diagnostics:** Fleiss' κ overall **and per class**, the 3×3
   rater confusion matrix, and Krippendorff's α as a robustness check.
   Report where disagreement concentrates (expected: the hybrid class).
6. **Allocation:** oversample the **kept** stratum, undersample
   **out-of-scope**; near-equal per-stratum targets capped at actual stratum
   size, leftover budget to kept first. **Within kept:** prioritize k = 3
   boundary papers, then highest-uncertainty. **Within out-of-scope:**
   prioritize k = 2 boundary papers.
7. **Post-stratification weights** `w = population_stratum_size /
   sample_stratum_size` (population stratum sizes = LLM-consensus class
   distribution over all 4,992 corpus papers). Weights are **pre-specified
   and applied to every per-stratum and overall estimate** (precision,
   recall, F1, κ). Without them the oversampled, non-representative sample
   would yield invalid corpus-level estimates.
8. **Human protocol:** ≥2 independent human reviewers per sampled paper,
   Cohen's κ on the sample, adjudicated consensus as the human ground truth —
   mirroring the existing 50-gold protocol (Decision 14), so the LLMs are
   validated against a *validated* label, not one noisy human.
9. **Relationship to the 50-gold:** the 50-paper gold remains the **anchor
   set** (already human-labeled, zero new cost, contains the known hard
   cases). It was stratified by *true* class; the new sample is stratified
   by *LLM consensus* — different bases, so the two sets are not directly
   comparable without care.
10. **Known caveat + mitigation:** LLM-consensus stratification inherits
    collective LLM blind spots — a truly in-scope paper that all 5 raters
    call non-physical (k ≤ 2) lands in the *undersampled* out-stratum,
    exactly the papers most worth a human label (the 7 missed gold-kept
    papers prove these blind spots exist). Mitigations: (a) k = 2 boundary
    priority inside the out-stratum; (b) the untouched 50-gold anchor; (c) a
    small **random "confident-out" validation slice** (papers with k = 0/1)
    to *measure/bound* the missed-in-scope rate rather than assume it is
    zero (recommended; see Open parameter ⑤).

**Rationale:**
- **Cost.** Only the 3 incoming models × 1 designated prompt × 4,992 papers
  ≈ **15k LLM calls** build the consensus (gemma + qwen38 already screened at
  an existing p-prompt → no extra calls for them); the dominant cost moves to
  human labeling of N papers — work that is needed regardless. This replaces
  the ≈150k-call replication program.
- **Statistical power where it matters.** Stratification + oversampling the
  kept class guarantees enough hybrid/in-scope labels to estimate per-class
  precision/recall, which a random draw of a heavily imbalanced 3-class
  corpus would not.
- **Trustworthiness becomes a result.** The thesis evaluates *screening
  tools*; Fleiss' κ (rater agreement) + per-class LLM-vs-human precision/
  recall on the weighted sample quantifies *how reliable each LLM is as a
  screen*, which one-off replication could not establish under this budget.
- **The k-rule is total and recall-safe.** It defines a bucket for every
  vote split, never excludes a paper a majority (3/5) calls physical, and its
  2.5 boundary gives a natural per-paper uncertainty signal for free.
- **Weights are mandatory, not optional.** Any oversampling makes the sample
  non-representative; post-stratification weighting is what makes the
  estimates valid, and pre-specifying them respects the locked no-post-hoc-
  tuning rule.

**Consequences:**
- A pre-specified `docs/` protocol section (sampling design: raters, prompt,
  k-rule, weights, N, reviewer count) must be written **before** the human
  labeling starts, per the locked documentation-up-front rule.
- Once the 3 HPC models (`gpt-oss-120b`, `nemotron-3-super`,
  `mistral-small-4`) have their screening runs in `results.db` (Decision 16),
  an analyst pass
  (read-only, via MCP) over all 4,992 papers computes the real consensus
  class distribution and the k-boundary structure, which fixes the actual
  stratum sizes, allocation caps, and weights.
- The weighted human sample becomes the **expanded gold** for subsequent
  evaluation of all 15 grid configurations (threshold re-derivation may be
  required; that is a follow-on decision, not part of this one).
- The LLMs remain screened at `temperature=0`, run 1; cross-run stability of
  individual configs is no longer claimed — the sampling design is the
  documented, budget-driven replacement for the `run ≥ 3` replication
  requirement (recorded here as a deviation from the locked protocol,
  superseding it for the LLM methods).

**Open parameters (unconfirmed — to be locked before the protocol is
written):**
- ① **Designated consensus prompt** — an existing p1–p5 (which one) or a new
  purpose-built prompt.
- ② **Final 5-model rater set** — now named: `gpt-oss-120b`, `nemotron-3-super`,
  `mistral-small-4` (pending their HPC screening runs — Decision 16).
- ③ **Human sample size N** (the real cost knob; set from reviewer capacity,
  desired per-class estimation precision, and actual stratum sizes).
- ④ **Reviewer count per paper** — ≥2 assumed.
- ⑤ **Random "confident-out" validation slice** — recommended (yes), size TBD.

**Addendum (2026-12-14): open parameters closed.**

- **① Designated consensus prompt — CLOSED.** **p1** is the recommended designated prompt. The consensus was computed for **all 5 prompts (p1–p5)** for comparison per user direction 2026-12-14. Reasons: (a) p1 is the **only fully complete 5/5 rater panel** — the sole grid gap is `llama-4-scout` at p3 (paper 4973, 3-retry budget exhausted, correctly left incomplete by the k-rule); (b) kept prevalence **51** is mid-range and prompt-stable (49–54, ~1.0% of the corpus), so the designated-prompt choice does not materially move the stratified-sampling population; (c) Fleiss' overall κ **0.5744** is within the 0.5402–0.7092 range across prompts; (d) p1 is the **zero-shot baseline variant**, making p2–p5 a clean sensitivity analysis. Full results: `docs/llm_consensus.md`.
- **② Final 5-model rater set — CLOSED.** The panel is confirmed as the **5 family-distinct raters** `qwen38-27b`, `gemma4-31b-it`, `gpt-oss-120b`, `mistral-small-4`, `llama-4-scout` (nemotron-3-super excluded per Decision 18). `llama-4-scout`'s leniency-outlier status (kept-rate **2.96%** vs panel mean **1.47%**; all 4 of its pairwise kept-vs-out contrasts significant after Holm) is documented in `docs/llm_consensus.md` as a **rater-level finding, not a ground for exclusion**. `deepseek-v4.1-flash` remains the 6th candidate pending its full run + ingest, at which point the 5-vs-6 rater question is revisited (no family-drop rule change now).

**Addendum (2026-12-16): k-rule amended for recall maximization.** kept ⇔ k ≥ 2 (min_kept = 2), out-of-scope ⇔ k ≤ 1; incomplete handling unchanged (n_total < 5, k NULL). User-directed 2026-12-15/16: maximizing recall takes priority (recall-primary principle, AGENTS.md); the k=2 stratum (a 2-of-5 minority of physical votes) is therefore auto-kept instead of routed as the out-stratum priority. Consequences: the auto-keep set grows per prompt (p1-p5: 51/51/54/49/49 → 68/72/69/61/61, i.e. the k=2 strata 17/21/15/12/12 flip out→kept); the RQ0 comparison actor is the k≥2 ensemble (docs/review_sample_protocol.md); the pre-amendment k≥3 rule remains available for audit re-runs via `puf eval consensus --min-kept 3`. The 2026-12-14 addendum's k=3/k=2 sample-design priorities are superseded for the auto-keep rule; the review-sample strata are re-baselined under the amended rule in a subsequent addendum.

## Decision 16: Model-agnostic screening client + co-located HPC vLLM job for non-grid models (TASK-018)

**Context:** The locked 15-configuration grid (5 prompts x 3 LLMs) and the
5 family-distinct consensus raters (Decision 15) need models the shared Uni
Passau FAITH LLM API does **not** host: the grid API rotates its model list
quarterly and currently serves the three models in
`config/eval_models.json` (`qwen38-27b`, `gemma4-31b-it`,
`qwen-agentworld-35b-a3b` — of which only two have screening runs so far). The three incoming
raters — `gpt-oss-120b`, `nemotron-3-super`, `mistral-small-4` — are not on
that endpoint, and screening them through a local SSH tunnel to an HPC vLLM
proved fragile (endpoint flapping: the tunnel target changes on every job
start, so the client could not be pointed at a stable per-run port without a
config edit per run).

**Decision:**
1. **Model-agnostic client.** `puf eval screen` accepts **any**
   OpenAI-compatible model id when **both** `--base-url` and `--api-key` are
   given explicitly — no `config/eval_models.json` entry is required. An
   explicit `--base-url` with no `--api-key` falls the key back to the
   `LLM_API_KEY` env var; registered models keep the existing
   config-file + env-var resolution.
2. **Reasoning-model flags.** Three optional flags extend the call and are
   sent/set **only when non-default** (omitted otherwise):
   `--reasoning-effort {low,medium,high}`, `--max-tokens N`, and
   `--response-format {auto,json_object,none}` (auto keeps the per-prompt
   default). A truncated response (`finish_reason=length`) is a **retryable
   per-paper** error — raise `--max-tokens`.
3. **Co-located HPC job for non-grid models.** Models outside the FAITH grid
   are served by a **user vLLM** on the FAITH Slurm `gpu` partition inside ONE
   co-located Apptainer job (`cluster/screen_model.sbatch`) that both starts
   the vLLM image and runs the screening client against
   `http://localhost:PORT/v1`. **No SSH tunnel** — Apptainer shares the host
   network namespace, so the per-run port is stable inside the job and the
   client needs only an explicit `--base-url`.
4. **Data design.** The corpus + checkpoint DB is a **committed** slim artifact —
   `data/corpus/screening.db` (schema + papers only, ~8.8 MB, 4992 papers;
   regenerated by `scripts/export_screening_db.py` and committed, so a clone
   of the repo contains everything the job needs). Every successful
   call is checkpointed into the clone's copy on the shared FS (`/shared`) (crash-resume; zero re-calls
   on resubmit). The **JSONL files are the transfer vehicle**: after each model
   finishes they are rsynced back and ingested into `results.db` (idempotent
   upsert); there is **no second DB-merge path**.

**Rationale:**
- The FAITH shared LLM API rotates models quarterly and does not host these
  three, so serving them on a user vLLM is the documented path for
  non-grid models (Slurm + Apptainer, per FAITH guidance).
- **Co-location removes the fragile local-tunnel path.** The tunnel was the
  source of endpoint flapping; a single job that owns both vLLM and the
  client makes the endpoint a stable `localhost:PORT`.
- **Apptainer keeps dependencies reproducible** per FAITH guidance: a slim
  `python`+`openai` client image plus the user's proven `vllm.sif`; the repo
  is bind-mounted at runtime, so code changes never require an image rebuild.
- **JSONL as the sole transfer vehicle** keeps one auditable, id-ordered
  artifact and one idempotent ingest path into `results.db` — no second
  DB-merge path to keep in sync.

**Consequences:**
- With `gpt-oss-120b` + `nemotron-3-super` + `mistral-small-4` added to the
  two FAITH-grid models, the study has the **5 family-distinct raters**
  required by Decision 15 (Qwen, Gemma, OpenAI, NVIDIA, Mistral).
- Runbook: `docs/slurm_client.md` (exact commands, per-model env table, data
  transfer). The client/endpoint semantics live in `docs/llm_screening.md`
  (section "Model, endpoint, and secrets") and `docs/evaluation.md` (section
  "LLM screening: model-agnostic endpoint & reasoning models").

## Decision 17: Remove qwen-agentworld-35b-a3b from the grid; document per-model thinking levels

**Context:** The original grid was 15 configurations (5 prompts × 3 FAITH-shared-API
models: `qwen38-27b`, `gemma4-31b-it`, `qwen-agentworld-35b-a3b`). On 2026-12-12 the
user decided to remove `qwen-agentworld-35b-a3b` permanently: it is from the same
Qwen model family as `qwen38-27b`, so it duplicated a family instead of adding one,
while the 3 HPC models (Decision 16) bring 3 further distinct families. This is
consistent with Decision 15, which already excluded the qwen-family world model as a
consensus rater. The world model had **zero** screening runs in `results.db` (only
deferred doc rows), so no data changes follow.

**Decision:**

1. `qwen-agentworld-35b-a3b` is removed from `config/eval_models.json` and from all
   docs; it is never to be screened.
2. The LLM comparison set is **25 configurations = 5 prompts × 5 LLMs**:
   `qwen38-27b` + `gemma4-31b-it` (FAITH shared API, `config/eval_models.json`) and
   `gpt-oss-120b`, `nemotron-3-super`, `mistral-small-4` (FAITH-HPC vLLM job,
   Decision 16; deliberately not in `eval_models.json`). The 5 models are 5 distinct
   families (Qwen, Gemma, OpenAI, NVIDIA, Mistral) — identical to Decision 15's
   rater set.
3. Per-model thinking/reasoning levels are documented in
   `docs/llm_screening.md` §"Thinking / reasoning level per model":
   `qwen38-27b` has server-side thinking active on every call (measured: 24,960/24,960
   records with `reasoning_tokens > 0`); `gemma4-31b-it` has no recorded thinking
   (24,960/24,960 = 0); `gpt-oss-120b` runs at the model default (medium) with
   `REASONING_EFFORT` deliberately omitted; `nemotron-3-super` / `mistral-small-4`
   are non-thinking models (flag omitted).
4. No `results.db` data is affected.

**Consequences:**
- AGENTS.md "Methods compared" line updated 15 → 25 configurations (this decision is
  the sign-off record for that locked-text change).
- Grid tracking in `docs/runs_summary.md` moves to the 5×5 framing.

## Decision 18: nemotron-3-super excluded from analysis; replaced by llama-4-scout (2026-12-13)

**Context:** On 2026-12-13 the nemotron-3-super HPC screening (5 runs, prompts
p1–p5) completed with **127 / 24,960 (0.51%) papers unanswered** — 6 on p3 and
121 on p5. The full investigation is in `docs/failure_findings.md`; the short
version: nemotron-3-super is a **reasoning model** whose unconstrained
chain-of-thought generation degenerated on the two prompts that drop
`response_format=json_object` (p3 / p5) — it emitted a prose scratchpad plus an
unclosed `<thinking>` block and terminated mid-thinking
(`finish_reason=stop`, ~355–387 completion tokens, no JSON object anywhere in the
full response). Its vLLM serving does **not** separate the reasoning tokens
(`reasoning_tokens=None`, `reasoning` field absent), unlike gpt-oss-120b (the
other reasoning-capable model), where vLLM separates the reasoning and the model
closes its thinking. The other four models — both reasoning-capable
(gpt-oss-120b) and non-reasoning (gemma4-31b-it, mistral-small-4) — are
**complete** on p3 / p5 (24,960/24,960 each), so the failures are
**nemotron-specific**: not a client bug, not a configuration error, not
content-triggered, and not load-related. The omissions are a *format* failure,
not a *comprehension* failure — the prose often states the correct decision. The
earlier "non-thinking" label for nemotron in the docs was wrong; the
raw-response diagnostic (commit `39ef245`) corrected it.

**Decision (2026-12-13, user):**

1. **Omissions accepted — no re-run.** A `json_object`-only re-run of just the
   127 missing papers was considered and rejected: it would make the p3 / p5
   treatment non-uniform (two response formats in one prompt's data) and create a
   mixed run that is not comparable with the rest of the grid.
2. **nemotron-3-super's 5 runs (24,833 evals) are ingested into `results.db` and
   RETAINED for provenance, but EXCLUDED from all analysis.** Every analysis must
   filter them out — grid comparisons, the Decision-15 consensus k-rule, and
   agreement statistics alike.
3. **The HPC 5th-family slot is filled by `llama-4-scout`** (Meta Llama 4 Scout,
   109.4B MoE / 17B active, native BF16, non-reasoning) (2026-12-14 factual correction: the official Llama 4 Scout release is native BF16, ~217 GB — not the community FP8 variant; the model card was re-verified that day. See docs/slurm_client.md.) — config + runbook in
   `docs/slurm_client.md`.
4. **The Decision-15 consensus rater set (open parameter ②) is now**
   `qwen38-27b`, `gemma4-31b-it`, `gpt-oss-120b`, `mistral-small-4`,
   `llama-4-scout` — 5 distinct families (Qwen, Gemma, OpenAI, Mistral, Meta).
   Meta replaces NVIDIA. The k-rule (k ≥ 3 of 5 → kept) is **unchanged**;
   nemotron's votes are **never used**.

**Consequences:**
- `docs/runs_summary.md` grid tracking: nemotron-3-super's 5 runs (24,833 evals)
  are retained in the DB for provenance and **excluded from all analysis**; the
  5th HPC family is now `llama-4-scout` (pending).
- AGENTS.md "Methods compared" bullet updated (this decision is the sign-off
  record for that locked-text change): the HPC-model list is now
  `gpt-oss-120b`, `mistral-small-4`, `llama-4-scout`, with a note that
  nemotron-3-super was screened but is excluded from analysis (Decisions
  16/17/18; `docs/failure_findings.md`).
- The 25-configuration analysis set is **5 models × 5 prompts** with
  `llama-4-scout` pending. After the nemotron-3-super ingest, `results.db` holds
  **30 LLM runs + 5 baselines** (25 in the analysis set + 5 nemotron, the latter
  excluded).

## Decision 19: Grid expands to 6 LLMs (30 configurations); DeepSeek-V4.1-Flash on FAITH Kuat2 8×H200 (2026-12-13)

**Context:** The 5-LLM set (Decisions 16/17/18) is complete except
`llama-4-scout` (pending). The user added **DeepSeek-V4.1-Flash** as a 6th,
more powerful model class, with the instruction to "just run the version that
gets the work done". Verified specs (official HF repos, 2026-12-13):
`deepseek-ai/DeepSeek-V4.1-Flash-1017` — MIT license, **763B parameters**,
**native mixed BF16+FP8 (~763 GB)**, 1M context, multimodal
(Image-Text-to-Text; served text-only via the job's `--language-model-only`),
**reasoning model** (thinking mode + numeric reasoning effort in its encoding
reference); vendor-suggested sampling temperature=1.0 / top_p=1.0 /
max_tokens≥256K. FAITH hardware (cluster hardware page): **Kuat2 (gpu
partition) = 8×H200 SXM 141 GiB (1.13 TB)** — the native checkpoint fits
WITHOUT quantization (8×A100-80G = 640 GB does not fit), so the official
native release is used (no quantized artifact).

**Decision (2026-12-13, user):**

1. **Grid = 6 models × 5 prompts = 30 LLM configurations + 5 baselines.** The
   model list: `qwen38-27b`, `gemma4-31b-it` (FAITH shared API) +
   `gpt-oss-120b`, `mistral-small-4`, `llama-4-scout`, `deepseek-v4.1-flash`
   (FAITH HPC). `nemotron-3-super` remains excluded from analysis (Decision
   18); its 5 runs (24,833 evals) are retained in `results.db` for
   provenance (p3: 6 omissions, p5: 121).
2. **DeepSeek is served natively on Kuat2 8×H200**: TP=8, single node,
   `--language-model-only` (text-only; multimodal off),
   `MAX_MODEL_LEN=131072` (default), `MAX_NUM_SEQS=64` (default). The submit
   line, sizing, and the vLLM architecture fallback order are documented in
   `docs/slurm_client.md` (Per-model configuration matrix).
3. **temperature=0 for DeepSeek** (locked protocol). The vendor's
   1.0/1.0/≥256K recommendation is recorded as a deviation note, not adopted.
4. **REASONING_EFFORT is omitted for DeepSeek** (model default) until the
   smoke run measures `reasoning_tokens` — never assume a model's reasoning
   behavior (the nemotron mislabel lesson, `docs/failure_findings.md`).

**Consequences:**
- AGENTS.md "Methods compared" bullet updated 25 → 30 configurations (this
  decision is the sign-off record for that locked-text change); the HPC-model
  list is now `gpt-oss-120b`, `mistral-small-4`, `llama-4-scout`,
  `deepseek-v4.1-flash` (Decisions 16/17/18/19; `docs/failure_findings.md`).
- `docs/runs_summary.md` grid tracking moves to the 30-configuration
  framing (5 `deepseek-v4.1-flash` pending rows added).
- The Decision-15 consensus rater set (open parameter ②) now has **6
  candidate families** (Qwen, Gemma, OpenAI, Mistral, Meta, DeepSeek); one
  family will be dropped from the 5-rater consensus when human validation
  starts. That choice is **deferred** (documented as open), not decided here.

## Decision 20: RQ0 stratified human-review reference sample — design locked (2026-12-15)

**Context:** RQ0 ("How does LLM-based title/abstract screening error compare
to human expert screening error?") is the thesis justification for LLM use in
SoK screening. It needs a reference standard (human-adjudicated labels)
independent of the 50-paper gold, sized so the prevalence-weighted population
error rate is estimable at the precision needed to speak to the Wang 2020
human-error benchmark (10.76%, 95% CI 7.43–14.09%).

**Decision (user-approved 2026-12-15, locked before any human screens):**

1. **Strata** are defined by the p1 ensemble k-value (`llm_consensus`,
   `prompt_id='p1'`, the designated consensus prompt): **K** = kept (k ≥ 3),
   **B** = boundary (k = 2), **O** = confident-out (k ≤ 1). Corpus-wide p1
   k-tally: kept 51, k = 2: 17, k ≤ 1: 4,924 (k = 0: 4,808, k = 1: 116),
   complete rows 4,992.
2. **Full sampling of K and B** (sampling fraction 1.0): borderline papers
   carry the consequential in/out decisions, so their stratum error rates are
   exact and the population CI is dominated by O alone.
3. **O stratum: SRS of n_O = 131** via a **SEEDED PERMUTATION (seed 42)** of
   the sorted O pool (first 131 taken) — nestable: a later up-tier extends the
   same permutation, never a re-draw. Sample size from
   `n_O = [H²/(z²·W_O²·p(1−p)) + 1/N_O]^(−1)` with H = 0.05 (target 95%
   half-width on the prevalence-weighted population rate), z = 1.96,
   W_O = 4,924/4,992, p = 0.10 (midpoint of Wang's 10.76% and the ensemble's
   12% = 6/50 on the tuning sample), N_O = 4,924 → 130.98 → 131.
4. **Post-gold-exclusion pools (the actual draw):** K = 24, B = 17, O = 4,901
   (total 4,942); **sample size 172 = 24 kept + 17 boundary_k2 + 131
   out_of_scope**, drawn 2026-12-16 (seed 42).
5. **Blinding:** the reviewer instrument (`review_sample_blinded.csv`)
   contains ONLY `row_index,title,abstract` — row indices S001–S172 in a
   seeded-shuffled order (same seed-42 stream), no paper_id/model/label/k/
   stratum; no full-text lookup during the initial pass (mirrors Wang's
   abstract screening and the LLM's title+abstract input). The key
   (index → paper_id, stratum, k, the 5 raters' p1 votes, ensemble label)
   lives in `review_sample.json`, held by the analyst only.
6. **Dual independent screening by exactly 2 expert reviewers** (rater team
   fixed at 2; no third reviewer is available). Disagreements (the two
   independent 3-class labels differ) are resolved by **consensus discussion
   between the two raters**, recorded as a separate resolution step (the
   resolution outcome + a short note of the resolution path, stored separately
   from the independent labels); if consensus is still unattainable the paper
   is labeled `disagree`, excluded from the RQ0 error analysis, and reported
   (count + row list). This is the consensus branch of Wang's own protocol,
   which allowed "consensus or arbitration by a third reviewer"; with a fixed
   2-rater team the consensus branch is the applicable one, and Cohen's κ is
   computed on the independent pre-resolution labels (not the resolved ones) so
   the agreement estimate is not inflated. Labels: the 3-class contract of
   `docs/ground_truth_guidelines.md` (comparable to the gold), binary collapse
   in-scope+hybrid = kept for error rates.
7. **Pre-registered interpretation criterion (locked):** the claim "the LLM
   ensemble (p1, k-rule k ≥ 3) screens at least as reliably as a single human
   expert on this corpus" HOLDS iff the ensemble's prevalence-weighted error
   rate is within the 95% CI range spanned by the two human reviewers'
   weighted error rates, or at or below the worse human reviewer's point
   estimate; otherwise the LLM's defensible role is triage assistance rather
   than substitution.

**Consequences:**
- `scripts/draw_review_sample.py` (new) draws the sample with hard-fail
  invariants (gold integrity 50 = 16/15/19/0 disagree, p1 completeness
  4,992 + locked k-tally, gold ⊂ p1 corpus, pool arithmetic, disjointness);
  committed artifacts `data/analysis/review_sample.json` +
  `data/analysis/review_sample_blinded.csv`; schema v10 table `review_sample`
  holds the canonical rows.
- Pre-registered protocol: `docs/review_sample_protocol.md` (the contract —
  no post-hoc revision).
- Step 3 (planned): `puf eval review-ingest` ingests the reviewers' labels
  into `review_sample_labels` / `review_sample_consensus`.

## Decision 21: Gold policy — the 50-paper gold is frozen to baseline threshold tuning (2026-12-15)

**Context:** The 50-paper gold (`ground_truth_consensus`) had been used both
for deterministic baseline threshold tuning AND as the LLM validation set
(2026-12-14 consensus cross-check, `docs/llm_consensus.md` §6). RQ0 now
requires a reference standard independent of the gold, and the gold was
labeled by the same experts who will screen the review sample.

**Decision (user direction 2026-12-15, locked):**

1. The 50-paper gold is **FROZEN to baseline threshold tuning only**.
2. It is **excluded from the review-sample pool** (K/B/O pools = corpus
   stratum − gold in that stratum) and **must not be used for any LLM
   validation**.
3. The RQ0 review sample (Decision 20) is the **reference standard for RQ0
   and the error terms for RQ1–RQ3**. This **supersedes** the 2026-12-14 gold
   cross-check usage, which remains in the historical record
   (`docs/llm_consensus.md` §6) but is not a validation result for the paper.

**Consequences:**
- Any future analysis that measures LLM error against human labels uses the
  `review_sample_consensus` resolved labels, never `ground_truth_consensus`.
- Baseline thresholds (keyword 0.15 / bm25 0.21 / hybrid 0.19 / embedding
  0.12) remain gold-derived and unchanged — tuning usage is unaffected.

# Ground-Truth Guidelines — Physical Attacks on PUFs Screening Study

This document defines how the **human-curated ground truth** must look so it
integrates *smoothly* with the evaluation pipeline. The dataset itself is built
by you and a second annotator (a human task) — this file only specifies the
**contract**: labels, format, and the exact file the ingest script expects.

> **Thesis framing:** we are *evaluating the tools* (LLM prompts / screening
> methods) used to build a Systematication-of-Knowledge (SoK) paper on physical
> attacks on PUFs. The ground truth is the gold standard those tools are
> measured against. The LLMs are screening aids under evaluation, not authors.

---

## 1. The three labels (locked)

Every paper is assigned exactly one of three classes:

| Label | Meaning | Inclusions | Exclusions |
|---|---|---|---|
| `in-scope` | A **physical attack** on a PUF | Side-channel analysis (power/DPA/SPA, EM, timing), fault injection (laser, voltage/clock glitch), invasive/semi-invasive (probing, FIB, depackaging, delayering), and papers whose **core contribution** is such an attack on a PUF. | Pure ML/modeling attacks (see below). |
| `out-of-scope` | **Not** a physical attack on a PUF | ML/modeling attacks (logistic regression, SVM, neural nets trained on CRPs), pure cryptography, non-PUF hardware, survey/position papers with no attack contribution. | Anything that *is* a physical attack. |
| `hybrid` | Combines a **physical side-channel** with **ML/modeling** | Works that use side-channel leakage **and** modeling (e.g. power/EM traces fed to an ML model to attack a PUF). Borderline by definition. | Pure physical-only or pure ML-only. |

**Critical scope rule:** *machine-learning / modeling attacks on PUFs are
explicitly OUT OF SCOPE*. They are logical, non-invasive CRP-based attacks, not
physical. A paper that only models a PUF from CRPs is `out-of-scope`, even if it
"breaks" the PUF. Only when side-channel measurement is involved does it become
`in-scope` or `hybrid`.

---

## 2. Stratification

Aim for **30–50 papers** covering all three classes, with deliberate
stratification:

- ~40% `in-scope` (clear physical attacks)
- ~40% `out-of-scope` (clear ML/modeling or unrelated)
- ~20% `hybrid` (the hard, borderline cases — these stress-test the tools)

Include a **second annotator** (you + one other person). Each annotator labels
the *same* set independently. The pipeline computes inter-rater agreement
(**Cohen's κ** for 2 annotators, **Fleiss' κ** for >2) and a consensus label.

---

## 3. Exact file format (the integration contract)

The ingest script reads a single CSV at
`data/ground_truth/ground_truth.csv` with **this exact header**:

```csv
paper_id,annotator_id,label,confidence,rationale
```

| Column | Type | Notes |
|---|---|---|
| `paper_id` | integer | The `id` of the paper **already in the database** after import. (See §5 for how to get these.) |
| `annotator_id` | string | A stable id per human, e.g. `A` and `B`. |
| `label` | enum | One of `in-scope`, `out-of-scope`, `hybrid` (case-sensitive, lowercase). |
| `confidence` | float 0–1 | Annotator's confidence in the label. |
| `rationale` | string | One-line justification (helps the second annotator and future review). |

One row = one annotator's label for one paper. The same `paper_id` appears once
per `annotator_id`. Example:

```csv
paper_id,annotator_id,label,confidence,rationale
12,A,in-scope,0.95,"Power-analysis attack on arbiter PUF via EM traces."
13,A,out-of-scope,0.9,"LR model trained on 10k CRPs; no physical measurement."
14,A,hybrid,0.8,"EM leakage features fed to an MLP to recover PUF responses."
12,B,in-scope,0.9,"Clear side-channel attack."
13,B,out-of-scope,0.85,"Pure modeling attack, CRP-based."
14,B,hybrid,0.75,"Side-channel + ML combination."
```

Optional columns (ignored if absent): `notes`.

**Validation the script enforces:** `paper_id` must exist; `label` must be one
of the three enums; `confidence` in [0,1]; duplicate `(paper_id, annotator_id)`
is upserted (last write wins).

---

## 4. Where the file lives

```
data/ground_truth/
├── ground_truth.csv        # <-- the file you fill in (this contract)
└── ground_truth_template.csv  # starter with header + examples
```

Ingest with:

```bash
puf eval groundtruth data/ground_truth/ground_truth.csv
```

This writes `ground_truth` (per-annotator rows) and `ground_truth_consensus`
(agreed labels + agreement statistics) into the database.

---

## 5. Getting the `paper_id`s to label

The papers must first be imported (see README quick start). To produce a
fill-in sheet with the right IDs and titles, run:

```bash
puf eval export-papers data/ground_truth/ground_truth_template.csv
```

The `export-papers` command writes a fresh EMPTY 7-column fill-in skeleton
(`paper_id,doi,title,annotator_id,label,confidence,rationale`, one row per paper)
for a new labeling pass; the `ground_truth_template.csv` currently in the repo is
instead the pre-filled 2-annotator working set (see sec. 5b).

---

## 5b. The curated working set (`ground_truth_template.csv`)

`data/ground_truth/ground_truth_template.csv` is the **2-annotator labeling working
set** used for human labeling. It is **not** the ingest contract file
`ground_truth.csv` (sec. 3: `paper_id,annotator_id,label,confidence,rationale`); it
carries the human-friendly columns

```csv
paper_id,DOI,Title,Abstract,annotator_id,label
```

— six columns, no `confidence`/`rationale`. The `DOI`/`Title`/`Abstract` columns
exist so a second rater can read each paper's DOI, Title and full Abstract inline
while labeling; only `paper_id`/`annotator_id`/`label` carry meaning to the pipeline.
It holds **50 papers**, each appearing twice -- once per annotator
(100 rows total), and both annotators' `label` columns are **fully filled** (no
blank labels). The per-annotator distribution of the `label` column in the file is:

* **Annotator A**: 16 `in-scope` / 17 `out-of-scope` / 17 `hybrid`
* **Annotator B**: 16 `in-scope` / 17 `out-of-scope` / 17 `hybrid`

The file captures the pre-correction labeling: the two annotators agree on all 50
papers here (pre-correction κ = 1.0). The **post-correction consensus** (DB
`ground_truth_consensus`) is **16 `in-scope` / 19 `out-of-scope` / 15 `hybrid`**
(31 kept / 19 out-of-scope) after papers **1135** and **1852** were recoded
`hybrid` → `out-of-scope` on 2026-11-30 (post-correction κ = 0.9400); see
[`docs/inter_rater_agreement.md`](inter_rater_agreement.md) for the recode, the
residual A/B disagreement, and the κ table. To ingest, collapse each annotator's rows
to the sec. 3 contract (`paper_id,annotator_id,label,confidence,rationale`): the
`DOI`/`Title`/`Abstract` columns are dropped, as the ingest script reads only the sec.
3 columns.

---

## 6. Do NOT

- Do not change the three label names.
- Do not label on title alone when the abstract is available — read the abstract.
- Do not discuss labels with the co-annotator before both have submitted
  (to keep inter-rater agreement meaningful).
- Do not include papers you cannot access the abstract for.

---
name: intro-related-work
description: >
  Draft a publication-ready Introduction and Related Work section from a research paper
  (PDF) plus the case's output_contract, with every claim bound to a verbatim page anchor
  and every in-text citation resolved to a parsed bibliography entry. Use this Skill when
  asked to write, revise, or check an introduction, background, related-work review,
  research gap, or contribution list for a paper — "写引言", "整理相关工作", "补引用",
  "核对贡献", "derive the research gap", "group the related work by method route",
  "which citation supports this claim". It groups prior work by comparison dimension
  instead of listing papers chronologically, derives the research gap from the cited
  works' own stated limitations, and maps each contribution to the figure, table, section
  or result that evidences it. Outputs an editable draft plus a machine-checkable
  result.json. Do not use it for free-form essays, for summarising a paper without
  writing an introduction, or for reproducing a paper's figures and numbers.
---

# Introduction & Related Work writer

## What this Skill is for

Turn **one research paper** into a **four-part Introduction + Related Work** package that a
reviewer can check line by line:

| Part | Must satisfy |
|---|---|
| 研究背景 Background | Points at a real research thread and a specific unsolved problem — not "has attracted wide attention lately". |
| 相关工作 Related Work | Grouped by **comparison dimension** (problem setting / method route / data & evaluation), comparing trade-offs on the same axis — not a paper-by-paper abstract chain, and not a chronology. |
| 研究空白 Research gap | **Derived** from the cited works' own limitations, conflicts or uncovered settings, stating how this paper fills it. If it cannot be derived, it must be labelled as the authors' judgement. |
| 贡献 Contributions | Each item maps to a concrete figure, table, section or result in the paper; scope is not exaggerated. |

Every one of those statements is stored as a **claim** with a **verbatim page anchor**, and
every in-text citation is stored as a **citation occurrence** that resolves to a **parsed
bibliography entry**. That is what makes the draft independently re-checkable, and it is the
part a chat model alone does not give you.

## When to use it

Trigger on real authoring instructions such as:

- "帮我写这篇论文的引言和相关工作"
- "把相关工作按方法路线重新组织一下"
- "这段论断的引用对不对 / 补上引用"
- "研究空白是从哪些工作推出来的？"
- "核对一下贡献条目和图表是否对得上"
- "write the introduction and related work for this paper"

Also use it for the **checking** half of the job: `verify` re-derives every anchor and
citation from the extracted text and refuses to pass a draft that invents a quote or cites a
reference that is not in the bibliography.

## When **not** to use it

- Free-form essays, blog posts, marketing or non-academic writing.
- Summarising / note-taking over a paper without writing an introduction (use a reading-notes
  Skill instead).
- Reproducing a paper's figures, tables or numerical results.
- Writing an entire paper. This Skill covers the introduction-side sections only.

## Inputs and outputs

**Inputs**

- `/input/case.json` — carries `case_id`, `language`, `materials` and the **`output_contract`**
  (a JSON-Schema-like object). The contract is authoritative: whatever field names it declares
  are the field names that must appear in the result.
- `/input/task.md` — genre, audience, length and formatting constraints.
- The paper itself (PDF), or a Host parser JSONL for it.

**Outputs** (default `/app/output`)

| File | What it is |
|---|---|
| `result.json` | The contract-complete structured result: every `output_contract` field, plus `case_id`, `status`, `sources`, `uncertainty`, `change_records`, `verification`, `limits`. |
| `draft.md` | The editable four-part manuscript. |
| `related_work_matrix.md` / `.csv` | The grouping × comparison matrix, one row per cited work. |
| `citation_check.csv` | One row per in-text citation: style, page, resolution, resolved reference, metadata status. |
| `LIMITS.md` | Present only when the result is partial; lists exactly what is missing. |

Working artefacts live under `/app/work` (`pages.jsonl`, `blocks.jsonl`, `sections.json`,
`references.jsonl`, `citations.jsonl`, `claims.jsonl`, `matrix.json`, `gap.json`,
`contributions.json`, `validation_report.json`). Full field reference:
[`references/work-schema.md`](references/work-schema.md).

## The run, step by step

Run everything from the Skill directory. `SKILL_DIR` is wherever the Skill is installed; the
platform installs it at `/skills/weekly-skill`.

```bash
SKILL_DIR=${SKILL_DIR:-/skills/weekly-skill}
W=/app/work
O=/app/output
PY=python3

# 0. What can this machine actually do? (never guesses)
$PY $SKILL_DIR/scripts/irw.py doctor --work $W

# 1. Read the contract, find the real PDF, start the budget clock.
#    Do NOT copy a PDF path out of the statement — discover it.
ls /input
$PY $SKILL_DIR/scripts/irw.py init --case /input/case.json --task /input/task.md \
    --input-dir /input --work $W --output $O

# 2. Extract pages / blocks / sections (auto-discovers the backend).
$PY $SKILL_DIR/scripts/irw.py extract --work $W

# 3. Parse the bibliography and every in-text citation.
$PY $SKILL_DIR/scripts/irw.py refs --work $W

# 4. << the model's work >>  fill claims.jsonl, background.json, matrix.json,
#    gap.json, contributions.json, uncertainty.json, answer.json  (see below)

# 5. Render the draft and the checklists.
$PY $SKILL_DIR/scripts/irw.py draft --work $W --output $O

# 6. Check, then assemble against the contract.
$PY $SKILL_DIR/scripts/irw.py verify --work $W --case /input/case.json
$PY $SKILL_DIR/scripts/irw.py assemble --work $W --output $O --case /input/case.json --request-success

# at any point
$PY $SKILL_DIR/scripts/irw.py status --work $W
```

### Step 4 in detail — what the model actually writes

The scripts do the deterministic half. The model does the **editorial** half, and writes it as
**structured evidence**, not as loose prose. That is the whole point: prose that comes out of a
structure has citations attached mechanically.

1. **`work/claims.jsonl`** — the atomic units. One JSON object per line:

   ```json
   {"claim_id": "K01", "kind": "background", "text": "循环模型是序列建模的长期标准。",
    "subject_ref_id": null, "citations": [], "support": "direct",
    "anchors": [{"page": 1, "block_id": "p0001-b004",
                 "quote": "Recurrent models have long been the standard."}],
    "status": "verified"}
   ```

   `kind` ∈ `background | cited_work | gap | contribution | limitation | method | result`.
   `anchors[].quote` **must be copied verbatim from `pages.jsonl`** — pick the text out of the
   extracted page, never re-type it from memory. `support` ∈ `direct | inferred | author_judgment`.

2. **`work/background.json`** — paragraphs, each pointing at claim ids:

   ```json
   {"paragraphs": [{"text": "……", "claim_ids": ["K01", "K02"]}]}
   ```

3. **`work/matrix.json`** — the grouping. Define the **comparison dimensions first**, then put
   each cited work into a group and fill the same dimensions for every member. The members of a
   group must share a route, so that comparing them is meaningful; record each member's
   `conclusion`, `applicability` and `limitation`, and the group's `common_limitation`.

4. **`work/gap.json`** — the gap plus its **derivation chain**. Each `derivation[]` entry names a
   `limitation_claim_id` that is a real claim of `kind == "limitation"`. Fewer than two distinct
   cited works ⇒ `strength` must be `"author_judgment"`.

5. **`work/contributions.json`** — one item per contribution, each with `body_evidence` pointing
   at a figure / table / section / result with a verbatim quote. A contribution with no evidence
   is a validation error, not a style preference.

6. **`work/answer.json`** — any `output_contract` field the model wants to write by hand. Fields
   it omits are auto-filled from the structures above (background / related_work / gap /
   contributions / references / sources), and each auto-fill is recorded in `change_records`.

7. **`work/uncertainty.json`** — `{"items": [{"description": "...", "origin": "model|pipeline"}]}`.
   Anything the materials do not settle goes here; it is never silently dropped.

Exact schemas, with worked examples: [`references/work-schema.md`](references/work-schema.md) and
[`references/evidence-and-citation-rules.md`](references/evidence-and-citation-rules.md).

## Status semantics — never over-claim

`result.json.status` is one of:

| Status | Means |
|---|---|
| `success` | Every `output_contract` **required** field is present and non-empty, validation has **zero** errors, no limit was recorded. Only reachable with `--request-success`. |
| `partial` | Something is genuinely missing or unconfirmed: incomplete contract, validation errors, unresolved citations, incomplete reference metadata, over budget. `limits[]` says what. |
| `failed` | Nothing usable could be produced (e.g. the PDF could not be read and no extraction was supplied). |

Rules that are enforced in code, because they were real defects in a sibling Skill:

- **Empty is not "present".** `""`, `[]` and `{}` fail a required field.
- **A missing quote never matches.** `contains(page, "")` is `False`.
- **Section boundaries are re-checkable.** Every section carries the exact heading quote it was
  derived from, and the validator re-derives it from the block.
- **Auto-filled values are labelled.** `change_records` marks them `auto_filled` so no reviewer
  mistakes machine rendering for the model's own wording.

## Failure and degradation

| Situation | What the Skill does |
|---|---|
| `case.json` missing / no `output_contract` | `init` warns; `assemble` can only emit `partial` and says so in `limits`. |
| No PDF found | `init` warns and tells you to `ls /input`; `extract` returns `unavailable` with remediation. It never invents pages. |
| No PDF text backend | Tries `host_parser → pdf-text-tool → pypdf → pymupdf → pypdfium2 → pdftotext`; if all fail, `unavailable` + remediation. Pass `--host-parser <file.jsonl>` or write a minimal `pages.jsonl` by hand and continue. |
| Scanned pages with no text layer | Those pages are reported in `extract_report.json.empty_pages`; the run is `partial`. Anchor claims only to pages that have text. |
| Bibliography not found | `references.jsonl` is empty, `refs_report.json` explains why; `draft` flags every citation as unresolved. Do **not** invent reference metadata. |
| Reference entry missing authors/year/venue | Kept with `metadata_status != "complete"` and listed in `limits`; the draft prints what exists and never fabricates the rest. |
| In-text citation resolves to nothing | Kept with `resolution="unresolved"`, listed in `citation_check.csv` and in the draft's "needs human confirmation" block. |
| Gap has fewer than two cited sources | Validator requires `strength="author_judgment"`; the draft prints that label. |
| Budget exhausted (64 model requests / 900 s) | `status` reports it; write the partial result immediately with `assemble` instead of starting new analysis. |
| Language is not Chinese | `draft --lang en` renders English section headings; claim text may stay in either language. |

## Budget

The platform budget is **64 model requests and 900 seconds per case**. The scripts make **zero**
model requests — everything in `scripts/` is standard-library Python. Spend the budget on
reading and writing, not on re-parsing. `status` shows elapsed time and remaining seconds;
the number of model requests is recorded by the platform and is **not** knowable from inside the
Skill, so the Skill reports it as `measured: false` rather than inventing a figure.

Recommended allocation: read the section tree and reference list (few calls) → extract claims
with anchors (the bulk) → group and write the four parts → `verify` → fix what it reports →
`assemble`.

## Dependencies and portability

- **Python 3.9+ standard library only.** No third-party import is required.
- Optional, auto-detected: `pypdf` / `PyPDF2`, `pymupdf` or `fitz`, `pypdfium2`, `pdftotext`,
  and the platform's `pdf-text-tool`. PyMuPDF is imported under **both** of its module names.
- No network access, no credentials, no personal paths. Everything is passed as an argument.
- Works on any discipline and any paper length; the grouping dimensions are chosen per paper.

## Self-check

```bash
$PY $SKILL_DIR/scripts/irw.py self-test      # every module self-test
$PY $SKILL_DIR/scripts/check_package.py $SKILL_DIR   # resource limits + frontmatter
```

`self-test` covers the normalizer, heading/role classification, section numbering, extraction
from a synthetic Host JSONL, bibliography parsing (numeric / author-year / LaTeX), and the whole
`init → assemble` path — including that an empty required field is rejected and that a fabricated
anchor is caught.

## Files

| Path | Purpose |
|---|---|
| `SKILL.md` | This file. |
| `USAGE.md` | Longer walkthrough, worked example, troubleshooting. |
| `README.md` | What it is, how to install it, what it is not. |
| `references/work-schema.md` | Every working-file field, with examples. |
| `references/evidence-and-citation-rules.md` | What counts as a valid anchor, citation and gap derivation. |
| `references/validation-and-limits.md` | Every validator code, and the known limits of the method. |
| `assets/answer.template.json` | Skeleton for `work/answer.json`. |
| `assets/claims.example.json` | One worked example claim per `kind`. At run time you write these objects to `work/claims.jsonl`, one per line. |
| `assets/matrix.template.json` | Skeleton for `work/matrix.json`. |
| `examples/minimal_example.md` | Smallest end-to-end call, with illustrative (non-official) output. |
| `scripts/irw.py` | Orchestrator. |
| `scripts/irw_extract.py` | PDF → pages / blocks / sections. |
| `scripts/irw_refs.py` | Bibliography + in-text citation parser. |
| `scripts/irw_validate.py` | Fail-closed validator. |
| `scripts/irw_text.py` | Shared normalizer (one rule for writer and checker). |
| `scripts/irw_parser.py` | Vendored, conservative heading/section heuristics. |
| `scripts/check_package.py` | Resource-limit and frontmatter self-check. |

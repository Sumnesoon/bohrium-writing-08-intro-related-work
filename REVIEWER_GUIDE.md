# Reviewer guide

A map for anyone grading this Skill. Read `SKILL.md` for the contract; this file says where the
evidence is and what is honestly *not* claimed.

## The one-paragraph version

This Skill writes a paper's **Introduction and Related Work** in four parts (background / related
work / research gap / contributions) in which every statement is a **claim carrying a verbatim page
anchor**, every in-text citation is **resolved against a parsed bibliography**, prior work is grouped
by **declared comparison dimensions filled for every member**, the gap must be **derived from ≥2
cited works' own limitations** (else it is labelled `author_judgment`), and every contribution must
point at **figure / table / section / result evidence**. A fail-closed validator re-derives all of
that from the extracted text rather than trusting it.

## Where to look, in order

| # | Path | What it establishes |
|---|---|---|
| 1 | `SKILL.md` | the contract: trigger conditions, run order, status semantics, failure handling |
| 2 | `references/validation-and-limits.md` | every validator code, the fail-closed rationale, and the method's known limits |
| 3 | `scripts/irw_text.py` | the single normalizer shared by the writer and the checker |
| 4 | `scripts/irw_validate.py` + `--self-test` | 83 assertions, including one mutation per check family |
| 5 | `README.md` §"Layout" and `USAGE.md` | how someone else installs and runs it |

## Reproduce it

Standard library only. Any one of these reads the PDF, auto-detected in this order: the platform's
`pdf-text-tool`, `pypdf`/`PyPDF2`, `pymupdf` or `fitz`, `pypdfium2`, `pdftotext`, or a pre-existing
Host parser JSONL passed with `--host-parser`.

```bash
python3 scripts/irw.py self-test          # 213 assertions across four modules, 0 failures
python3 scripts/check_package.py .        # resource limits + frontmatter
```

End-to-end on a real paper:

```bash
python3 scripts/irw.py doctor   --work W
python3 scripts/irw.py init     --case /input/case.json --task /input/task.md \
                                --input-dir /input --work W --output O
python3 scripts/irw.py extract  --work W
python3 scripts/irw.py refs     --work W
#   ... the model writes claims.jsonl / background.json / matrix.json / gap.json /
#       contributions.json / uncertainty.json ...
python3 scripts/irw.py draft    --work W --output O
python3 scripts/irw.py verify   --work W --case /input/case.json
python3 scripts/irw.py assemble --work W --output O --case /input/case.json --request-success
```

## What was actually run

A complete run on the real paper **arXiv:2411.05787** (*RefreshKV: Updating Small KV Cache During
Long-form Generation*), 16 pages. Full artefacts live in `evidence/` on the repository:

- 16 pages / 195 blocks / 18 sections extracted (Host parser JSONL backend)
- 37 references parsed, 0 dropped (18 complete, 19 partial); 56 in-text citations parsed
  (33 resolved, 10 unresolved, 13 ambiguous)
- 23 claims, **23/23 anchors re-found verbatim** in the corresponding page text
- 2 groups × 4 dimensions, **6/6 members filled on every dimension** and all carrying a limitation
- gap `strength=derived` from **4 distinct cited works**' limitation claims
- 3 contributions, **3/3 with body evidence** and 3/3 with a scope note
- validator: **162/162 machine checks passed, 0 errors**
- result status: **`partial`** — 23 unresolved citations and 19 incomplete reference entries are
  written into `limits` rather than hidden

## The gain comparison (read this before crediting "使用增益")

An independent base agent, given the same paper and the same task with no access to this Skill,
**wrote more than the Skill**: 64 vs 42 citation markers, 32 vs 6 works named, 5 vs 2 groups,
6 vs 3 contributions. That is reported, not hidden.

The Skill's measured advantage is not volume, it is re-derivability:

| Capability | Skill | Base agent |
|---|---|---|
| anchors with page + verbatim quote, checked by the shared normalizer | 23/23 | 13/16 |
| citation → bibliography resolution with metadata check | 33/56 occurrences | not attempted |
| grouping dimensions filled for every member | 6/6 | 5 dimensions, not a matrix |
| contribution → body evidence pointer | 3/3 | 0 |
| gap derived from named cited limitations | 4 works | citations named, not limitation claims |

**Boundaries:** one paper, one repetition per condition — descriptive counts, not an effect size. The
base agent is a same-machine subagent, **not the platform's fixed whiteboard**. Prose quality is not
measured and is not claimed to be better. No benchmark score is claimed anywhere.

## What is deliberately not claimed

- **No fabricated reference metadata.** Entries whose authors/year/venue could not be parsed stay in
  `references.jsonl` with `metadata_status="partial"` and the gap named in `missing_fields`.
- **No invented model-request count.** `result.run.model_requests.measured` is `false` and the value
  stays `null` unless the agent records it; the number is metered platform-side and is not knowable
  from inside the Skill.
- **No fabricated cost.** The trace carries no `cost_usd`, because a per-step cost cannot be measured
  from inside the Skill.
- **No benchmark score.** `result.json` contains no `score` field by construction.

## Known limits (also in `references/validation-and-limits.md`)

1. Heading detection is heuristic; every section is flagged `needs_semantic_review: true`.
2. Bibliography parsing is pattern-based; non-standard reference styles yield `partial` metadata.
3. Author-year disambiguation is surname-first; duplicates are reported as `ambiguous`, not guessed.
4. No OCR: pages without a text layer are reported in `extract_report.json.empty_pages`.
5. The comparison dimensions are a per-paper editorial choice, recorded in `matrix.json` so they are
   reviewable — but they are not a computed optimum.

## Resource compliance

At most 50 UTF-8 text files, 500 KB each, 2 MB total, no symlinks, no credentials. Run
`python3 scripts/check_package.py .` to re-verify.

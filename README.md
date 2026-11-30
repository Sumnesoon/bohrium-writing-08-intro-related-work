# intro-related-work

A Skill for writing a research paper's **Introduction and Related Work** where every statement is
traceable back to the paper.

## The problem it solves

Asked to "write the introduction and related work", a capable chat model produces fluent prose with
three recurring failures:

1. **The background drifts.** It says the area "has attracted wide attention" instead of naming the
   specific unsolved problem.
2. **Related work becomes an annotated bibliography.** One paragraph per paper, in publication
   order, with no axis along which the works are actually comparable — so no trade-off is ever
   visible.
3. **The gap and the citations float free.** The gap is asserted rather than derived from the cited
   works' own limitations, and in-text citations are attached by plausibility rather than by
   checking that the reference exists.

The prose is not the hard part. Keeping it *anchored* is.

## What this Skill does instead

- Reads the paper into a **page / block / section** structure with exact-quote section evidence.
- Parses the **bibliography and every in-text citation**, resolving numeric, author-year and LaTeX
  styles, and reports what it could not resolve instead of guessing.
- Requires every statement to be a **claim with a verbatim page anchor**. A claim that cannot be
  anchored is a validation error.
- Groups prior work by **declared comparison dimensions** and fills the same dimensions for every
  member, so the matrix expresses trade-offs.
- Derives the **research gap from at least two cited works' limitations**, or labels it
  `author_judgment` when that is not possible.
- Maps each **contribution to the figure, table, section or result** that evidences it.
- Renders the draft **from those structures**, so a citation marker cannot disagree with the
  evidence behind it.
- Runs a **fail-closed validator** that recomputes anchors, citation resolutions and reference
  metadata rather than trusting them.

## Install

Copy this directory into the agent's Skills location. For DeepSeek Harness the standard paths are
`~/.dsh/skills/<name>` (user) or `<project>/.dsh/skills/<name>`. The platform installs the submitted
Skill at `/skills/weekly-skill`.

The Skill is `SKILL.md` plus everything alongside it. No partial copy works: `scripts/` imports its
siblings by name.

```bash
# sanity check after installing
python3 scripts/check_package.py .
python3 scripts/irw.py self-test
```

## Quick start

```bash
SKILL_DIR=/path/to/intro-related-work
W=/app/work; O=/app/output

python3 $SKILL_DIR/scripts/irw.py doctor  --work $W
python3 $SKILL_DIR/scripts/irw.py init    --case /input/case.json --task /input/task.md \
                                          --input-dir /input --work $W --output $O
python3 $SKILL_DIR/scripts/irw.py extract --work $W
python3 $SKILL_DIR/scripts/irw.py refs    --work $W
#   ... write claims.jsonl / matrix.json / gap.json / contributions.json ...
python3 $SKILL_DIR/scripts/irw.py draft   --work $W --output $O
python3 $SKILL_DIR/scripts/irw.py verify  --work $W --case /input/case.json
python3 $SKILL_DIR/scripts/irw.py assemble --work $W --output $O --case /input/case.json --request-success
```

See [`USAGE.md`](USAGE.md) for the annotated version and [`examples/minimal_example.md`](examples/minimal_example.md)
for the smallest complete call.

## Outputs

`result.json` (contract-complete, with `case_id`, `status`, `sources`, `uncertainty`,
`change_records`, `verification`, `limits`), `draft.md`, `related_work_matrix.md` / `.csv`,
`citation_check.csv`, and `LIMITS.md` whenever the result is partial.

## Requirements

- **Python 3.9+**, standard library only. No third-party package is required or vendored.
- Any **one** of these to read the PDF, auto-detected: the platform's `pdf-text-tool` (first
  choice), `pypdf` / `PyPDF2`, `pymupdf` or `fitz`, `pypdfium2`, `pdftotext`; or a pre-existing
  Host parser JSONL passed with `--host-parser`.
- No network, no credentials, no personal files. Every path is an argument.

## Scope and honesty

**In scope:** introduction, background, related work, research gap, contribution list, and checking
any of those.

**Out of scope:** free-form essays; paper summarisation without an introduction; reproducing a
paper's figures or numbers; writing a whole paper.

**What it will never do:** invent a reference's authors, year or venue; invent a quote; report a
model-request count it cannot measure; or return `success` while a known limit is open. Where the
method cannot decide — a heuristic section boundary, a bibliography entry with no venue, an
ambiguous author-year citation — it says so in `verification.needs_semantic_review`,
`result.limits` and the draft's "needs human confirmation" block.

## Layout

```
SKILL.md                                     contract, run order, status semantics
USAGE.md                                     annotated walkthrough + troubleshooting
README.md                                    this file
references/work-schema.md                    every working-file field
references/evidence-and-citation-rules.md    anchor / citation / gap / contribution rules
references/validation-and-limits.md          validator codes, fail-closed rationale, known limits
assets/answer.template.json                  skeleton for work/answer.json
assets/claims.example.json                   one worked claim per kind (JSON; the run-time
                                              file is work/claims.jsonl)
assets/matrix.template.json                  skeleton for work/matrix.json
examples/minimal_example.md                  smallest end-to-end call
scripts/irw.py                               orchestrator
scripts/irw_extract.py                       PDF -> pages / blocks / sections
scripts/irw_refs.py                          bibliography + in-text citations
scripts/irw_validate.py                      fail-closed validator
scripts/irw_text.py                          shared normalizer
scripts/irw_parser.py                        vendored heading/section heuristics
scripts/check_package.py                     resource-limit and frontmatter self-check
```

## Maintenance

- `python3 scripts/irw.py self-test` must stay green; it is the regression gate. It covers the
  normalizer, heading/role classification, section numbering, synthetic extraction, bibliography
  parsing, the whole `init → assemble` path, and every fail-closed mutation.
- `scripts/irw_parser.py` is vendored and carries its own `--self-test`; treat it as upstream code
  and prefer adapting at the call site over editing it.
- When you add a validator check, add the matching mutation to `irw_validate.py self-test` in the
  same change. A check without a mutation test is a check that will silently rot.
- Version lives in `scripts/irw.py` (`VERSION`) and is mirrored into `result.verification.validator`.

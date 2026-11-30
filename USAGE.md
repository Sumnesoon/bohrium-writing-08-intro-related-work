# USAGE — a full run, end to end

This walks one case from an empty work directory to an assembled `result.json`, then shows what
to do when something goes wrong.

Throughout: `SKILL_DIR` is the directory this Skill is installed in (the platform installs it at
`/skills/weekly-skill`), `W=/app/work`, `O=/app/output`.

## 0. Check the machine before trusting it

```bash
python3 $SKILL_DIR/scripts/irw.py doctor --work $W
```

```json
{
  "skill": "intro-related-work",
  "version": "1.0.0",
  "extract_backends": {
    "host_parser": {"available": false, "detail": null},
    "pdf_text_tool": {"available": true, "detail": "/usr/local/bin/pdf-text-tool"},
    "pypdf": {"available": true, "detail": "pypdf"},
    "pymupdf": {"available": false, "detail": null},
    "pypdfium2": {"available": false, "detail": null},
    "pdftotext": {"available": true, "detail": "/usr/bin/pdftotext"}
  },
  "preferred_backend": "pdf_text_tool",
  "extract_self_test": true,
  "budget": {"model_requests": 64, "wall_seconds": 900}
}
```

If `preferred_backend` is `null`, nothing can read a PDF here — see *Troubleshooting* below before
you spend budget.

## 1. Start the run

```bash
ls /input                                  # find the real filenames first
python3 $SKILL_DIR/scripts/irw.py init \
    --case /input/case.json \
    --task /input/task.md \
    --input-dir /input \
    --work $W --output $O
```

```json
{
  "status": "ok",
  "case_id": "example-0001",
  "pdf": "/input/paper.pdf",
  "contract_fields": ["research_background", "related_work", "research_gap", "contributions", "evidence"],
  "contract_required": ["research_background", "related_work", "research_gap", "contributions", "evidence"],
  "warnings": []
}
```

`init` has already written a `partial` `$O/result.json`. That is intentional: an honest partial
deliverable exists from the first second, so running out of budget never leaves nothing behind.

Note `--input-dir /input` rather than a hard-coded PDF path. `init` discovers the PDF from
`case.json.materials`, then from any `*.pdf` under the input directory. A PDF path written into a
prompt is a placeholder and is frequently wrong.

## 2. Extract

```bash
python3 $SKILL_DIR/scripts/irw.py extract --work $W
```

```json
{
  "status": "ok",
  "backend": "pdf_text_tool",
  "page_count": 16,
  "block_count": 742,
  "section_count": 28,
  "empty_pages": [],
  "attempts": [
    {"backend": "host_parser", "ok": false, "reason": "no Host parser JSONL found"},
    {"backend": "pdf_text_tool", "ok": true}
  ],
  "warnings": ["Section titles, levels, and boundaries are heuristic; every section needs semantic review."]
}
```

Read `sections.json` yourself before writing. The heading heuristics are conservative but they do
not know your paper; fix a mis-detected boundary now rather than anchoring claims to the wrong
section later.

```bash
python3 -c "
import json;d=json.load(open('$W/sections.json'))
for s in d['sections']: print(s['section_id'], s['level'], s['role'], s['title'])
"
```

## 3. Parse the bibliography and citations

```bash
python3 $SKILL_DIR/scripts/irw.py refs --work $W
```

```json
{
  "status": "ok",
  "count": 47, "complete": 44, "partial": 3, "missing": 0,
  "citations": {"status": "ok", "count": 128, "resolved": 121, "unresolved": 7, "ambiguous": 0,
                "by_style": {"numeric": 128}}
}
```

Seven unresolved citations is a fact to report, not to hide. They will appear in
`citation_check.csv`, in the draft's confirmation block, and in `result.limits`.

## 4. Write the evidence — the model's half

Now produce `claims.jsonl`, `background.json`, `matrix.json`, `gap.json`,
`contributions.json`, `uncertainty.json` and (optionally) `answer.json`.
Field-by-field reference: [`../references/work-schema.md`](work-schema.md).

A workable order, which also keeps the budget small:

1. `sections.json` → read the introduction, related work, method and experiment sections **once**.
2. Write **limitation and cited_work claims first**. They are the raw material for the matrix and
   the gap, and they force you to read what each cited work actually claims.
3. Group them into `matrix.json`. Choose 3–4 dimensions that separate the works, not dimensions on
   which everything agrees.
4. Derive `gap.json` from the group `common_limitation` entries. Two distinct works, or label it
   `author_judgment`.
5. Write `contributions.json`, each item pointing at real evidence.
6. Only then write `background.json` — it is easier once you know where the argument lands.

Copy every `quote` out of `$W/pages.jsonl`. Do not retype it from memory; that is the single most
common cause of `ANCHOR_NOT_FOUND`.

## 5. Render the draft

```bash
python3 $SKILL_DIR/scripts/irw.py draft --work $W --output $O --lang zh
```

```json
{
  "status": "ok",
  "language": "zh",
  "draft_chars": 8431,
  "todos": ["matrix.json has no groups"],
  "unresolved_citations": 7,
  "outputs": ["draft.md", "related_work_matrix.md", "related_work_matrix.csv", "citation_check.csv"]
}
```

`draft.md` is rendered **from the structures**, with citation markers derived from
`references.jsonl` + `citations.jsonl`. That means a marker cannot disagree with the evidence —
if you want a different marker, change the evidence, not the prose.

## 6. Verify and fix

```bash
python3 $SKILL_DIR/scripts/irw.py verify --work $W --case /input/case.json
```

```json
{
  "ok": false,
  "errors": [
    {"code": "ANCHOR_NOT_FOUND", "message": "claim K12 anchor p5 not found under the shared normalizer", "where": "claims.jsonl:K12"},
    {"code": "GAP_DERIVATION_INVALID", "message": "gap strength is 'derived' but only 1 distinct cited source", "where": "gap.json"}
  ],
  "warnings": [{"code": "CITATION_UNRESOLVED", "message": "C0044 resolves to nothing", "where": "citations.jsonl:C0044"}],
  "needs_semantic_review": [{"code": "SECTION_BOUNDARY", "message": "S6 boundary is heuristic", "where": "sections.json:S6"}],
  "machine_checks": {"total": 24, "passed": 22}
}
```

Fix each error, re-run `verify`. Warnings you may accept if you record them — but record them.

## 7. Assemble

```bash
python3 $SKILL_DIR/scripts/irw.py assemble --work $W --output $O \
    --case /input/case.json --request-success
```

```json
{
  "status": "partial",
  "output": "/app/output/result.json",
  "missing_required": [],
  "limits": ["7 条正文引用未能解析到参考文献条目。"],
  "validation_ok": true
}
```

`--request-success` asks for `success`; it is granted only when `limits` is empty and validation is
green. Here seven unresolved citations keep the honest status at `partial`, and `LIMITS.md` says
exactly why. **Do not remove a limit to force `success`** — fix the underlying gap or report it.

## Troubleshooting

### "No PDF text backend is available"

`doctor` reports `preferred_backend: null`. In order of preference:

1. Put the platform's `pdf-text-tool` on `PATH`.
2. `pip install pypdf` (pure Python, no system deps).
3. Pass an existing Host parser JSONL:
   `irw.py extract --work $W --host-parser /input/.parser/paper.jsonl`
4. Last resort — write a minimal `pages.jsonl` by hand and continue:
   `{"page": 1, "text": "…", "char_count": 12, "source": "manual"}`
   then `irw.py refs --work $W && irw.py draft …`. Record in `uncertainty.json` that the text did
   not come from a real extraction backend, so no one mistakes it for one.

### "extract returns unavailable but the PDF exists"

Read `attempts[]` in the output — each backend's failure reason is recorded. Common causes:
encrypted PDF (`PDF is encrypted and could not be opened`), a scanned PDF with no text layer (all
pages land in `empty_pages`), or a truncated file.

### "pages.jsonl has the text but blocks.jsonl is empty"

`extract --force <backend>` to pin a specific one, and check `extract_report.json.attempts` to see
which backend actually succeeded. A backend that returns records with unusable `page`/`kind`/`text`
is skipped rather than trusted.

### "ANCHOR_NOT_FOUND for a quote I can see on the page"

Word-level re-typing is the usual cause. Copy the exact substring from `pages.jsonl`. Genuine
mismatches are usually hyphenation across a line break or a ligature — the shared normalizer
handles both, so if it still fails the quote really is different.

### "GAP_DERIVATION_INVALID"

You wrote `strength: "derived"` but named fewer than two distinct cited works. Either cite a second
work's limitation, or set `strength: "author_judgment"` — the draft will print that label.

### "I ran out of budget"

`irw.py status --work $W` shows elapsed and remaining seconds. Then:

```bash
python3 $SKILL_DIR/scripts/irw.py verify --work $W
python3 $SKILL_DIR/scripts/irw.py assemble --work $W --output $O --case /input/case.json
```

Use a partial you can stand behind rather than an over-claimed success. `assemble` without
`--request-success` always writes a `partial` result with `limits[]` populated.

### Reproducing a run

Pin the backend and reuse the same inputs:

```bash
python3 $SKILL_DIR/scripts/irw.py extract --work $W --force host_parser --host-parser /input/.parser/paper.jsonl
```

`run_state.json` and `budget.json` record timestamps and stage status; `changes.jsonl` is the
append-only change log that ends up in `result.change_records`.

# Validation codes and known limits

`irw.py verify` runs `scripts/irw_validate.py` over `/app/work` and writes
`work/validation_report.json` and `work/verification.json`.

```json
{"ok": false,
 "errors":   [{"code": "ANCHOR_NOT_FOUND", "message": "claim K07 anchor p4: quote not found", "where": "claims.jsonl:K07"}],
 "warnings": [{"code": "CITATION_UNRESOLVED", "message": "C0031 has no reference entry", "where": "citations.jsonl:C0031"}],
 "needs_semantic_review": [{"code": "SECTION_BOUNDARY", "message": "S4 boundary is heuristic", "where": "sections.json:S4"}],
 "machine_checks": {"total": 24, "passed": 21}}
```

`ok` is `true` **only** when `errors` is empty. Warnings and semantic-review items never block, but
they do reach `result.json` so a reviewer sees them.

## Errors (blocking)

| Code | Meaning | Fix |
|---|---|---|
| `CONTRACT_REQUIRED` | An `output_contract` required field is missing, of the wrong type, an empty string, or an empty array/object. | Fill it, or assemble without `--request-success` so the result is honestly `partial`. |
| `EMPTY_RESULT` | The assembled `result.json` has an empty contract-required field. | Same as above. |
| `ANCHOR_NOT_FOUND` | A claim anchor's `quote` is not in that page's text. | Re-copy the quote from `pages.jsonl`, or correct the page number. |
| `CLAIM_CITED_WORK_NO_SUBJECT` | A `kind == "cited_work"` claim has no `subject_ref_id`, or it names a reference that does not exist. | Point it at a real `ref_id`. |
| `CITATION_UNRESOLVED_REF` | A citation is marked `resolved` but has no `resolved_ref_id`, or the id does not exist. | Let `refs` re-resolve, or mark it `unresolved` and record the uncertainty. |
| `MATRIX_UNKNOWN_REF` | `matrix.json` cites a `ref_id` that is not in `references.jsonl`. | Correct the id or add the reference. |
| `MATRIX_EMPTY_GROUP` | A group has no members. | Give it members or remove it. |
| `MATRIX_MEMBER_NO_CLAIM` | A group member has no `claim_ids`. | Bind it to at least one anchored claim. |
| `SECTION_EVIDENCE_MISMATCH` | A section's `segmentation_evidence.quote` is not in its `heading_block_id` block. | Correct the boundary or the quote. |
| `GAP_DERIVATION_INVALID` | A derivation entry names a missing claim, or a claim that is not `kind == "limitation"`. | Point at a real limitation claim. |
| `CONTRIBUTION_NO_EVIDENCE` | A contribution has no `body_evidence`, or its quote is not on its page. | Add real evidence, or drop the contribution. |
| `REF_METADATA_LIE` | `metadata_status == "complete"` but the fields are incomplete. | Recompute via `refs`, or fix the fields. |
| `DUPLICATE_ID` | Duplicate `claim_id` / `ref_id` / `block_id` / `section_id`. | Renumber. |
| `VALIDATOR_UNAVAILABLE` | `irw_validate.py` could not be imported. | Re-install the Skill package. |

## Warnings (non-blocking, but visible)

| Code | Meaning |
|---|---|
| `REF_METADATA_INCOMPLETE` | Named reference entries lack authors/year/venue. Listed in `result.limits`. |
| `CITATION_UNRESOLVED` | In-text citations that resolved to nothing. Listed in `citation_check.csv`. |
| `CLAIM_NEEDS_REVIEW` | Claims with `status == "needs_review"`. |
| `UNCERTAINTY_PRESENT` | Uncertainty items were recorded (this is good, not a defect). |

## Why fail-closed

A sibling Skill in this series shipped a validator that treated only `None` as "unfilled", so
`answer=""`, `key_results=[]`, `evidence=""` and `limitations=""` all passed and the run assembled
itself as `success`. Its reviewer reproduced this in one command. The rules here are the fix:

- a required string must be non-empty after stripping;
- a required array must be non-empty;
- `bool` is **not** an `integer` (Python's subclassing would otherwise let `true` satisfy an `int`);
- an empty quote is never a match;
- section evidence is re-derived, not merely checked for presence;
- `metadata_status` is recomputed, not trusted.

`irw_validate.py self-test` asserts each of these by mutating a known-good fixture one field at a
time and requiring the matching error code — 83 assertions.

## Known limits of the method

Be aware of these; they are properties of the approach, not bugs to be papered over.

1. **Heading detection is heuristic.** It combines numbering shape, named-heading vocabulary
   (English and Chinese), host-parser `kind`, and a conservative letter-appendix chain. Papers with
   unusual numbering, multi-column layouts where a heading shares a line with body text, or
   unnumbered italic run-in headings will need a human pass over `sections.json`. Every section is
   flagged `needs_semantic_review: true`.
2. **Text-layer quality bounds anchor quality.** A PDF with a broken text layer (bad hyphenation,
   ligature corruption, scanned pages) yields fewer usable anchors. Pages with no text are reported
   rather than guessed at; OCR is **not** performed by this Skill.
3. **Bibliography parsing is pattern-based.** Reference styles that place the year last, use
   non-standard delimiters, or interleave entries across columns can produce `partial` or `missing`
   metadata. Those entries stay in the file with the gap named — check `refs_report.json`.
4. **Author-year disambiguation is surname-first.** Two different works by `Smith (2019)` are
   reported as `ambiguous` rather than guessed.
5. **The comparison dimensions are chosen per paper by the model.** They are recorded in
   `matrix.json` and therefore reviewable, but they are an editorial choice, not a computed
   optimum.
6. **The model-request count is not measurable from inside the Skill.** `result.run.model_requests`
   stays `null` with `measured: false` unless the agent records it explicitly. This is deliberate:
   an invented efficiency number is worse than an absent one.
7. **No claim of a benchmark score.** The Skill reports what it produced and what it could not;
   scoring is the platform's business.

## Auditing a result by hand

```bash
# every anchor must be a real page fragment
python3 - <<'PY'
import json, pathlib
work = pathlib.Path("/app/work")
pages = {p["page"]: p["text"] for p in map(json.loads, (work/"pages.jsonl").open(encoding="utf-8"))}
bad = []
for line in (work/"claims.jsonl").open(encoding="utf-8"):
    claim = json.loads(line)
    for anchor in claim.get("anchors", []):
        if anchor["quote"] not in pages.get(anchor["page"], ""):
            bad.append((claim["claim_id"], anchor["page"]))
print("unanchored claims:", bad or "none")
PY

# every citation must resolve
cut -d, -f1,6,7 /app/output/citation_check.csv | grep -v resolved || echo "all resolved"
```

Then `verify` again: if it is green and `limits` is empty, the result is as trustworthy as this
method gets — and the draft still needs the author's own reading.

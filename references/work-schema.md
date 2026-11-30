# Working-file schema reference

Everything under `/app/work`. Every file is UTF-8; `.jsonl` files hold one JSON object per line.
Field names here are frozen — `scripts/irw_validate.py` checks them.

| File | Producer | Consumed by |
|---|---|---|
| `case.json` | `init` (copied from `/input/case.json`) | `assemble`, `verify` |
| `task.md` | `init` | the model |
| `run_state.json` | `irw.py` | all |
| `budget.json` | `irw.py` | `status`, `assemble` |
| `capabilities.json` | `doctor` | the model |
| `pages.jsonl` | `extract` | all |
| `blocks.jsonl` | `extract` | all |
| `sections.json` | `extract` | `verify` |
| `extract_report.json` | `extract` | `verify`, `assemble` |
| `references.jsonl` | `refs` | `verify`, `assemble`, `draft` |
| `citations.jsonl` | `refs` | `verify`, `assemble`, `draft` |
| `refs_report.json` | `refs` | the model |
| `claims.jsonl` | **model** | `verify`, `draft`, `assemble` |
| `background.json` | **model** | `draft`, `assemble` |
| `matrix.json` | **model** | `verify`, `draft`, `assemble` |
| `gap.json` | **model** | `verify`, `draft`, `assemble` |
| `contributions.json` | **model** | `verify`, `draft`, `assemble` |
| `answer.json` | **model** | `assemble` |
| `uncertainty.json` | **model** | `assemble` |
| `changes.jsonl` | all (append-only) | `assemble` |
| `validation_report.json` | `verify` | `assemble` |

---

## `pages.jsonl`

```json
{"page": 1, "text": "full page text …", "char_count": 4231,
 "source": "host_parser", "render_path": null}
```

- `page` — 1-based PDF page number. Never 0.
- `text` — that page's text layer, lines joined with `\n`.
- `source` — which backend produced it: `host_parser | pdf_text_tool | pypdf | pymupdf | pypdfium2 | pdftotext`.
- `render_path` — `null`; a render is only produced if you ask for one.

A page whose `text` is empty is a scanned page. It is listed in
`extract_report.json.empty_pages`. **Never anchor a claim to a page that has no text.**

## `blocks.jsonl`

```json
{"block_id": "p0003-b002", "page": 3, "kind": "heading",
 "text": "3.2 Query Encoder", "level": 2, "section_id": "S3.2"}
```

- `block_id` — `p{page:04d}-b{index:03d}`, stable within a run and unique per page.
- `kind` — `heading | text | caption | figure | table | equation | reference | other`.
  `caption`/`figure`/`table`/`equation` are never treated as headings.
- `level` — 1..4 for headings, otherwise `null`.
- `section_id` — owning section, or `null` for blocks before the first detected heading.

## `sections.json`

```json
{"method": "host_parser with conservative exact-quote heading heuristics",
 "sections": [
   {"section_id": "S3", "title": "Related Work", "level": 1, "role": "related_work",
    "pdf_page_start": 2, "pdf_page_end": 3, "parent_id": null,
    "heading_block_id": "p0002-b001",
    "segmentation_evidence": {"block_id": "p0002-b001", "page": 2,
        "quote": "2 Related Work", "source": "numbered_heading",
        "combined_heading_and_body": false, "needs_semantic_review": true}}
 ]}
```

- `section_id` — `S<n>` / `S<n>.<m>` / `S<n>.<m>.<k>`.
- `role` — `abstract | introduction | related_work | method | experiments | conclusion | references | appendix | other`.
- `segmentation_evidence.quote` — an **exact substring** of the block named by
  `heading_block_id`. The validator re-derives it; a mismatch is an error.
- Headings are heuristic. `needs_semantic_review: true` means "check this boundary yourself".

## `references.jsonl`

```json
{"ref_id": "R07", "index": 7,
 "raw": "Vaswani, A., Shazeer, N., et al. (2017). Attention is all you need. NeurIPS.",
 "authors": ["Vaswani, A.", "Shazeer, N."], "year": 2017,
 "title": "Attention is all you need", "venue": "NeurIPS",
 "volume": null, "pages": null, "doi": null, "arxiv": null, "url": null,
 "metadata_status": "complete", "missing_fields": [],
 "page": 9, "block_id": "p0009-b014", "key": "vaswani2017attention"}
```

- `metadata_status` — `complete` iff authors, year, title and at least one of
  `venue|doi|arxiv|url` are all present. `partial` when at least two core fields are present.
  `missing` otherwise. The validator **recomputes** this and rejects a lie.
- `missing_fields` — the absent core fields, in key order.
- Unparseable entries are still emitted, as `missing`. Nothing is dropped silently.

## `citations.jsonl`

```json
{"citation_id": "C0012", "in_text": "[12]", "style": "numeric",
 "page": 3, "block_id": "p0003-b007", "section_id": "S3",
 "sentence": "Prior work [12] shows that …",
 "resolved_ref_id": "R12", "resolution": "resolved", "candidates": []}
```

- One record per **occurrence**; the same reference cited twice gives two records.
- `style` — `numeric | author-year | latex | other`.
- `resolution` — `resolved | unresolved | ambiguous`. `resolved` requires a `resolved_ref_id`.
- Reference-list blocks themselves are excluded, so a bibliography is not re-counted as citations.

## `claims.jsonl` — the core of the Skill

```json
{"claim_id": "K05", "kind": "limitation", "text": "既要长上下文又要低延迟，现有方法二者不可兼得。",
 "subject_ref_id": "R03", "citations": ["C0012"],
 "anchors": [{"page": 4, "block_id": "p0004-b011",
              "quote": "This comes at the cost of a larger KV cache."}],
 "support": "direct", "status": "verified"}
```

- `kind` — `background | cited_work | gap | contribution | limitation | method | result`.
- `subject_ref_id` — the work the claim is *about*. Required for `kind == "cited_work"`.
- `citations` — ids from `citations.jsonl` that support this claim.
- `anchors[]` — where the claim comes from. `quote` must appear verbatim in `pages.jsonl[page]`.
  Copy it out of the extracted text; do not retype it.
- `support` — `direct` (stated in the paper) | `inferred` (a reading of it) |
  `author_judgment` (yours).
- `status` — `verified | needs_review | unsupported`. `needs_review` items are surfaced in the
  draft's "needs human confirmation" block and in `verification.needs_semantic_review`.

## `background.json`

```json
{"paragraphs": [
  {"text": "长文本生成的成本主要来自 KV 缓存的线性增长。", "claim_ids": ["K01", "K02"]}]}
```

Paragraph text is rendered followed by the citation markers derived from `claim_ids`, so a
paragraph's citations cannot drift away from its evidence.

## `matrix.json` — related work grouped, not listed

```json
{"dimensions": [
   {"id": "D1", "name": "问题设定", "question": "把长文本生成定义成什么任务？"},
   {"id": "D2", "name": "方法路线", "question": "压缩、驱逐还是复用？"},
   {"id": "D3", "name": "数据与评价", "question": "在什么基准上、用什么指标衡量？"}],
 "groups": [
   {"group_id": "G1", "name": "KV 压缩", "dimension_id": "D2", "route": "离线压缩权重或缓存",
    "members": [
      {"ref_id": "R03", "dims": {"D1": "长文本问答", "D2": "缓存驱逐", "D3": "LongBench, F1"},
       "conclusion": "驱逐策略在短上下文几乎无损。",
       "applicability": "仅在检索式问答上验证。",
       "limitation": "长距离依赖任务上退化明显，未报告延迟收益。",
       "claim_ids": ["K07"], "citations": ["C0021"]}],
    "common_limitation": "均未在同一预算下同时报告质量与延迟。",
    "claim_ids": ["K08"]}]}
```

Rules the validator enforces:

- every `ref_id` exists in `references.jsonl`;
- every group has at least one member, every member has at least one `claim_id`;
- dimensions are declared once and filled for **every** member — comparing on the same axis is the
  point. Leave a cell empty only when the paper genuinely does not say, and say so in
  `uncertainty.json`.

## `gap.json`

```json
{"gap_statement": "现有工作分别优化质量或延迟，但没有任何工作在固定缓存预算下同时报告两者。",
 "derivation": [
   {"from_ref_id": "R03", "limitation_claim_id": "K07", "cited_here": true,
    "rationale": "R03 只报告质量，未报告延迟。"},
   {"from_ref_id": "R09", "limitation_claim_id": "K11", "cited_here": true,
    "rationale": "R09 只报告延迟，质量在长依赖任务上未测。"}],
 "covered_by_our_work": {"claim_ids": ["K20"], "how": "本文在同一预算下同时报告质量与延迟。"},
 "evidence_claim_ids": ["K07", "K11"],
 "strength": "derived",
 "conflicts": [{"ref_ids": ["R03", "R09"], "description": "对长依赖任务是否退化给出相反结论。"}]}
```

- Each `derivation[].limitation_claim_id` must exist and have `kind == "limitation"`.
- Fewer than **two distinct** `from_ref_id` values with `cited_here: true` ⇒ `strength` **must** be
  `"author_judgment"`; otherwise the validator errors. This is the mechanical expression of
  "研究空白必须由已引文献的缺口推出".
- `conflicts` records mutually contradictory cited results instead of silently picking one.

## `contributions.json`

```json
{"contributions": [
  {"id": "C1", "text": "提出在固定缓存预算下交替使用完整注意力与小缓存的机制。",
   "body_evidence": [
     {"kind": "section", "ref": "§3.2", "section_id": "S3.2", "page": 3,
      "quote": "we alternate between a full KV and a dynamic small KV", "claim_id": "K20"},
     {"kind": "figure", "ref": "Fig. 2", "section_id": "S3.2", "page": 4,
      "quote": "Figure 2: RefreshKV alternates …", "claim_id": "K21"}],
   "claim_ids": ["K20", "K21"],
   "scope_note": "仅在 ≤64K 上下文与三个长文本基准上验证。"}]}
```

- At least one `body_evidence` per contribution; its `quote` must be findable on its page.
- For `kind != "section"`, `ref` must be a checkable label (`Fig. 2`, `Table 3`, `Eq. (1)`).
- `scope_note` is where you refuse to over-claim.

## `answer.json`

Whatever `output_contract` fields you want to write by hand:

```json
{"research_gap": "……", "contributions": ["……", "……"]}
```

Field names must match the contract. Any required field you omit is auto-filled from the
structures above when the name matches a known alias, and the fill is recorded in
`change_records` with `"action": "auto_filled"`. Auto-filled values are **machine renderings**, not
your wording — the record says so.

## `uncertainty.json`

```json
{"items": [
  {"description": "R09 未报告长依赖任务结果，无法判断是否退化。", "origin": "model"},
  {"description": "2 条正文引用未能解析到文献条目。", "origin": "pipeline"}]}
```

`origin` is `model` or `pipeline`. If you write nothing, the pipeline fills in its own findings;
it never records an uncertainty as zero.

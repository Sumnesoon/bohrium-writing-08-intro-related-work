# Minimal example

> **Illustrative example, not an official case result.** The paper, references and claims below are
> synthetic and exist only to show the interface. Nothing here is real output from a graded case,
> and no score is claimed.

This is the smallest end-to-end call: one PDF, one contract, four contract fields.

## Inputs

`/input/case.json`

```json
{
  "case_id": "demo-0001",
  "language": "zh",
  "materials": {"paper": "paper.pdf"},
  "output_contract": {
    "type": "object",
    "properties": {
      "research_background": {"type": "string"},
      "related_work": {"type": "string"},
      "research_gap": {"type": "string"},
      "contributions": {"type": "array", "items": {"type": "string"}},
      "evidence": {"type": "array"}
    },
    "required": ["research_background", "related_work", "research_gap", "contributions", "evidence"]
  }
}
```

`/input/task.md` — "为这篇论文写引言与相关工作，中文，约 1200 字。"

## Calls

```bash
SKILL_DIR=/skills/weekly-skill
W=/app/work; O=/app/output; PY=python3

$PY $SKILL_DIR/scripts/irw.py doctor  --work $W
$PY $SKILL_DIR/scripts/irw.py init    --case /input/case.json --task /input/task.md \
                                      --input-dir /input --work $W --output $O
$PY $SKILL_DIR/scripts/irw.py extract --work $W
$PY $SKILL_DIR/scripts/irw.py refs    --work $W
# ... the model writes work/claims.jsonl, work/background.json, work/matrix.json,
#     work/gap.json, work/contributions.json, work/uncertainty.json ...
$PY $SKILL_DIR/scripts/irw.py draft   --work $W --output $O --lang zh
$PY $SKILL_DIR/scripts/irw.py verify  --work $W --case /input/case.json
$PY $SKILL_DIR/scripts/irw.py assemble --work $W --output $O --case /input/case.json --request-success
```

## Illustrative intermediate evidence

`work/claims.jsonl`

```json
{"claim_id": "K01", "kind": "background", "text": "循环网络曾是序列建模的标准做法。", "subject_ref_id": null, "citations": [], "anchors": [{"page": 1, "block_id": "p0001-b004", "quote": "Recurrent models have long been the standard."}], "support": "direct", "status": "verified"}
{"claim_id": "K05", "kind": "limitation", "text": "该工作只在检索式问答上验证。", "subject_ref_id": "R03", "citations": ["C0007"], "anchors": [{"page": 8, "block_id": "p0008-b003", "quote": "Our evaluation is limited to retrieval-based QA."}], "support": "direct", "status": "verified"}
{"claim_id": "K06", "kind": "limitation", "text": "该工作只报告质量，未报告延迟。", "subject_ref_id": "R09", "citations": ["C0014"], "anchors": [{"page": 4, "block_id": "p0004-b011", "quote": "This comes at the cost of a larger KV cache."}], "support": "inferred", "status": "needs_review"}
```

`work/gap.json`

```json
{"gap_statement": "已引工作分别优化质量或延迟，但没有任何工作在固定缓存预算下同时报告两者。",
 "derivation": [
   {"from_ref_id": "R03", "limitation_claim_id": "K05", "cited_here": true, "rationale": "只覆盖检索式问答。"},
   {"from_ref_id": "R09", "limitation_claim_id": "K06", "cited_here": true, "rationale": "只报告质量。"}],
 "covered_by_our_work": {"claim_ids": ["K08"], "how": "本文在同一预算下同时报告质量与延迟。"},
 "evidence_claim_ids": ["K05", "K06"], "strength": "derived", "conflicts": []}
```

## Illustrative output

`/app/output/draft.md` (excerpt)

```markdown
# 研究背景 / 相关工作

> 本稿由 `intro-related-work` Skill 从结构化证据渲染生成：每段绑定 claim_id，
> 每个引用标记由 `references.jsonl` 与 `citations.jsonl` 推导，不使用材料外的文献。

## 1. 研究背景

循环网络曾是序列建模的标准做法。(Vaswani, 2017)

<!-- claims: K01 -->

## 2. 相关工作

**比较维度**：
- `D1` 问题设定 — 把长文本生成定义成什么任务？
- `D2` 方法路线 — 压缩、驱逐还是复用？
- `D3` 数据与评价 — 在什么基准上、用什么指标衡量？

### KV 压缩

- (Zhang, 2024) 驱逐策略在短上下文几乎无损。
  - 问题设定: 长文本问答；方法路线: 缓存驱逐；数据与评价: LongBench, F1
  - 适用条件: 检索式问答
  - 局限: 长距离依赖任务上退化明显，未报告延迟收益
  <!-- claims: K05 -->

**本组共同局限**：均未在同一预算下同时报告质量与延迟。

## 3. 研究空白

已引工作分别优化质量或延迟，但没有任何工作在固定缓存预算下同时报告两者。

**推导链**：

- (Zhang, 2024) — claim `K05`：只覆盖检索式问答。
- (Li, 2023) — claim `K06`：只报告质量。

**本文如何填补**：本文在同一预算下同时报告质量与延迟。
<!-- claims: K08 -->
```

`/app/output/result.json` (abridged)

```json
{
  "case_id": "demo-0001",
  "status": "partial",
  "research_background": "## 1. 研究背景\n\n循环网络曾是序列建模的标准做法。(Vaswani, 2017)",
  "related_work": "## 2. 相关工作\n\n…",
  "research_gap": "## 3. 研究空白\n\n…",
  "contributions": ["提出在固定缓存预算下交替使用完整与小缓存的机制。"],
  "sources": [
    {"type": "paper_anchor", "claim_id": "K01", "claim_kind": "background", "page": 1,
     "block_id": "p0001-b004", "quote": "Recurrent models have long been the standard.",
     "support": "direct", "ref_id": null},
    {"type": "citation", "claim_id": "K05", "citation_id": "C0007", "in_text": "[7]",
     "page": 3, "resolution": "resolved", "ref_id": "R03", "ref_metadata_status": "complete"}
  ],
  "uncertainty": {"items": [
    {"description": "R09 只报告质量，未见延迟数据。", "origin": "model"},
    {"description": "1 条正文引用未能解析到参考文献条目。", "origin": "pipeline"}]},
  "change_records": [
    {"field": "research_background", "action": "auto_filled", "from": "work/*:background",
     "note": "值由结构化证据自动渲染，非模型逐字撰写，可被复核。"}
  ],
  "verification": {"ok": true, "errors": [], "machine_checks": {"total": 24, "passed": 24}},
  "limits": ["1 条正文引用未能解析到参考文献条目。"],
  "run": {"elapsed_seconds": 412.6, "wall_limit_seconds": 900,
          "model_requests": {"limit": 64, "self_reported": null, "measured": false,
                             "note": "脚本自身不产生模型请求；该值仅当 Agent 显式记录时存在，否则为 null。"},
          "backend": "pdf_text_tool"}
}
```

Note that `status` is `partial`, not `success`: one citation did not resolve. The Skill reports
that rather than removing the limit. `limits` and `LIMITS.md` name it, `citation_check.csv` locates
it, and the draft's confirmation block lists it — three places a reviewer can check.

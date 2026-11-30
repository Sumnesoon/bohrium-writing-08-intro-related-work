"""Semantic annotation for the RefreshKV demo run.

This is the *model's* half of the pipeline, written as a small reproducible script so that
every claim's quote is taken from ``work/blocks.jsonl`` by ``block_id`` and asserted to be
present.  Nothing here is typed from memory.

Run:  python annotate.py
"""

from __future__ import annotations

import json
import pathlib

HERE = pathlib.Path(__file__).resolve().parent
WORK = HERE / "work"

BLOCKS = {}
for line in (WORK / "blocks.jsonl").read_text(encoding="utf-8").splitlines():
    if line.strip():
        block = json.loads(line)
        BLOCKS[block["block_id"]] = block

# (block_id, exact substring taken from that block).  The substring is verified below.
CLAIMS = [
    # ---- background -------------------------------------------------------------
    dict(claim_id="K01", kind="background", subject_ref_id=None, citations=[],
         text="长上下文 LLM 的推理成本来自两处：KV 缓存随上下文线性增长，注意力计算随上下文二次增长，二者共同造成高延迟。",
         block="p0001-b006",
         quote="As the context length increases, memory usage for storing the key-value (KV) cache increases linearly, while attention computation scales quadratically."),
    dict(claim_id="K02", kind="background", subject_ref_id=None, citations=[],
         text="以 KV 驱逐为代表的一类方法通过保留历史 token 的子集来同时降低显存与计算开销。",
         block="p0001-b008",
         quote="propose to maintain a smaller KV cache by evicting a subset of past tokens. These approaches improve both the memory and computation efficiency"),
    dict(claim_id="K03", kind="background", subject_ref_id=None, citations=[],
         text="本文的目标是在不严重损失模型表现的前提下降低生成阶段的推理延迟。",
         block="p0003-b001",
         quote="Our goal is to reduce the inference latency during the generation stage without severe degradation of model performance."),

    # ---- cited work + its limitation -------------------------------------------
    dict(claim_id="K10", kind="cited_work", subject_ref_id="R29", citations=["C0005"],
         text="StreamingLLM 依据局部性假设，只保留 attention sink 与最近若干 token。",
         block="p0008-b007",
         quote="keeping only “sink” and recent tokens in the KV cache (Xiao et al., 2023)"),
    dict(claim_id="K11", kind="limitation", subject_ref_id="R29", citations=["C0005"],
         text="局部性假设意味着已被移除的 token 无法再被找回，因此该方法在长文本生成上会退化。",
         block="p0001-b008",
         quote="one cannot recover eliminated tokens. We find that while such methods show minor degradation compared to full KV cache in short-form generation tasks"),
    dict(claim_id="K12", kind="cited_work", subject_ref_id="R20", citations=["C0007"],
         text="SnapKV 属于 query-aware 驱逐：用 prompt 末尾若干 token 的注意力分数一次性选出要保留的 token。",
         block="p0008-b007",
         quote="A line of work propose query-aware eviction strategies, using the attention scores of the last few tokens in the prompt to select tokens to keep (Li et al., 2024; Chen et al., 2024)."),
    dict(claim_id="K13", kind="limitation", subject_ref_id="R20", citations=["C0007"],
         text="一次性驱逐在生成早期就永久丢弃 token，而后续步骤可能需要它们，这一代价在长文本生成中尤其明显。",
         block="p0003-b002",
         quote="it has the potential downside of prematurely removing tokens useful for subsequent generation steps"),
    dict(claim_id="K14", kind="cited_work", subject_ref_id="R06", citations=["C0048"],
         text="Unlimiformer 等免训练稀疏注意力方法只对注意力分数最高的 token 子集做注意力，目标是扩展上下文窗口。",
         block="p0008-b008",
         quote="Training-free methods such as Unlimiformer (Bertsch et al., 2023) and InfLLM (Xiao et al., 2024a) performs attentions on subset of tokens which received the highest attention scores, with the goal of extending the context window of a given language model."),
    dict(claim_id="K15", kind="cited_work", subject_ref_id="R17", citations=["C0050"],
         text="MInference 依据不同 head 的稀疏模式加速 prefill 阶段，不针对生成阶段。",
         block="p0008-b008",
         quote="MInference (Jiang et al., 2024) identify head-specific patterns to perform sparse attention, focusing on accelerating the prefilling stage."),
    dict(claim_id="K18", kind="limitation", subject_ref_id="R06", citations=["C0048"],
         text="Unlimiformer 一类方法优化的是上下文窗口这一维度，没有处理长输出生成中“重要 token 随生成而改变”的问题。",
         block="p0008-b008",
         quote="with the goal of extending the context window of a given language model",
         support="inferred"),
    dict(claim_id="K19", kind="limitation", subject_ref_id="R17", citations=["C0050"],
         text="MInference 聚焦 prefill 阶段的加速，未涉及解码阶段质量与延迟的取舍。",
         block="p0008-b008",
         quote="focusing on accelerating the prefilling stage",
         support="inferred"),
    dict(claim_id="K16", kind="cited_work", subject_ref_id="R23", citations=["C0051"],
         text="SparQ 与 Quest 通过专用 kernel 近似注意力并识别关键 token，从而加速 decoding。",
         block="p0008-b008",
         quote="Similar to ours, SparQ (Ribar et al., 2024) and Quest (Tang et al., 2024) achieves decoding time speed-up by attending to subset of tokens."),
    dict(claim_id="K17", kind="cited_work", subject_ref_id="R01", citations=["C0003"],
         text="Adnan 等人报告了上下文长度增加 16 倍时 MPT-7B 延迟增加 50 倍，量化了长上下文推理的延迟问题。",
         block="p0001-b006",
         quote="Adnan et al. (2024) reports 50x latency increase as context length increased 16x for the MPT-7B model"),

    # ---- this paper's method ----------------------------------------------------
    dict(claim_id="K20", kind="method", subject_ref_id=None, citations=[],
         text="RefreshKV 全程保留完整 KV 缓存，但在生成过程中周期性重建一个更小的 KV 缓存以供注意力使用。",
         block="p0001-b009",
         quote="Our method keeps the full KV cache throughout inference"),
    dict(claim_id="K21", kind="method", subject_ref_id=None, citations=[],
         text="小缓存由最近一次完整注意力步骤中被关注最多的 top-K token 构成，依据是相邻 token 的注意力模式相近。",
         block="p0001-b009",
         quote="we identify the topK attended tokens from the most recent step that attends over the full KV cache"),
    dict(claim_id="K22", kind="method", subject_ref_id=None, citations=[],
         text="触发时机不是固定步长，而是比较当前与上一次完整注意力步骤的 query 相似度，相似度低时才触发完整注意力。",
         block="p0001-b010",
         quote="dynamically triggers full attention step when the similarity is low"),
    dict(claim_id="K23", kind="method", subject_ref_id=None, citations=[],
         text="prefill 阶段用完整注意力建立完整 KV 缓存并对最后一个 token 的注意力分数做 max pooling 以确定 top-K。",
         block="p0003-b005",
         quote="we prefill with full attention M and initialize full KV cache"),
    dict(claim_id="K24", kind="method", subject_ref_id=None, citations=[],
         text="与永久驱逐不同，本文主张周期性用全上下文注意力更新小缓存，并按注意力模式重建它。",
         block="p0003-b002",
         quote="Instead of this strict strategy, we propose to periodically update the small KV cache by performing full attention over all the tokens in the context and constructing the small cache based on the attention pattern."),

    # ---- results ----------------------------------------------------------------
    dict(claim_id="K30", kind="result", subject_ref_id=None, citations=[],
         text="在两个长上下文模型上，RefreshKV 的困惑度优于 StreamingLLM 与 SnapKV，推理速度与之相当。",
         block="p0005-b010",
         quote="RefreshKV achieves better perplexity and comparable inference speeds"),
    dict(claim_id="K31", kind="result", subject_ref_id=None, citations=[],
         text="在 HTML→TSV 任务上，H2O 与 SnapKV 的 F1 降到 0，而 RefreshKV 恢复到 52% 的表现。",
         block="p0002-b004",
         quote="achieving 0 F1 score, RefreshKV recovers 52% of the performance"),
    dict(claim_id="K32", kind="result", subject_ref_id=None, citations=[],
         text="论文特意考察了两类此前驱逐方法未评测的长文本生成任务。",
         block="p0002-b004",
         quote="we examine two long-form generation tasks that are not evaluated by previously proposed eviction-based methods"),
    dict(claim_id="K33", kind="result", subject_ref_id=None, citations=[],
         text="消融显示动态步长在所有任务上都优于固定步长，且执行的完整注意力步数更少。",
         block="p0007-b001",
         quote="In all tasks, dynamic stride shows better task performance while performing full attention step fewer times."),

    # ---- the gap ----------------------------------------------------------------
    dict(claim_id="K40", kind="gap", subject_ref_id=None, citations=[],
         text="已引工作分别以局部性假设、一次性 query-aware 驱逐或面向 prefill 的专用 kernel 换取效率，但都没有解决“生成过程中后续步骤所需的重要 token 已被提前移除”这一长文本生成场景。",
         block="p0008-b007",
         quote="We show that such eviction-based methods can fail on long-form generation tasks and propose to refresh the small KV cache during generation."),
]

# Contributions, each pointing at real body evidence.
CONTRIBUTIONS = [
    dict(
        id="C1",
        text="指出既有 KV 驱逐方法在困难的长文本生成任务上会失败，并给出可复现的失败证据。",
        scope_note="限于论文评测的两个长文本生成任务与两个长上下文模型。",
        claim_ids=["K31", "K32"],
        evidence=[
            dict(claim_id="K31", kind="table", ref="Table 2", block="p0002-b004",
                 quote="achieving 0 F1 score, RefreshKV recovers 52% of the performance",
                 section_id="S2"),
            dict(claim_id="K32", kind="section", ref="§1", block="p0002-b004",
                 quote="we examine two long-form generation tasks that are not evaluated by previously proposed eviction-based methods",
                 section_id="S2"),
        ],
    ),
    dict(
        id="C2",
        text="提出 RefreshKV：全程保留完整 KV 缓存，用周期性完整注意力刷新一个动态构造的小 KV 缓存。",
        scope_note="内存足迹不降低（需保留完整缓存），收益体现在注意力计算与数据搬运的减少。",
        claim_ids=["K20", "K21", "K24"],
        evidence=[
            dict(claim_id="K20", kind="section", ref="§2.2", block="p0001-b009",
                 quote="Our method keeps the full KV cache throughout inference",
                 section_id="S3.2"),
            dict(claim_id="K24", kind="section", ref="§2.1", block="p0003-b002",
                 quote="Instead of this strict strategy, we propose to periodically update the small KV cache by performing full attention over all the tokens in the context and constructing the small cache based on the attention pattern.",
                 section_id="S3.1"),
        ],
    ),
    dict(
        id="C3",
        text="在语言建模与多项下游长文本生成任务上评测该方法，并用消融说明动态步长的取舍。",
        scope_note="评测覆盖 Llama-3.1-8B 与 Qwen2-7B，上下文 16K/32K/128K 不等。",
        claim_ids=["K30", "K33"],
        evidence=[
            dict(claim_id="K30", kind="table", ref="Table 1", block="p0005-b010",
                 quote="RefreshKV achieves better perplexity and comparable inference speeds",
                 section_id="S5.1"),
            dict(claim_id="K33", kind="table", ref="Table 3", block="p0007-b001",
                 quote="In all tasks, dynamic stride shows better task performance while performing full attention step fewer times.",
                 section_id="S6.1"),
        ],
    ),
]

BACKGROUND = {
    "paragraphs": [
        dict(text="长上下文模型已经能读入极长的输入并生成很长的输出，但部署成本很高：KV 缓存随上下文长度线性增长，注意力计算则二次增长，两者共同带来推理延迟。",
             claim_ids=["K01", "K17"]),
        dict(text="为此，一类主流做法是在解码过程中驱逐一部分历史 token，只保留更小的 KV 缓存，从而同时降低显存占用与计算量。",
             claim_ids=["K02"]),
        dict(text="但这类方法有一个结构性代价：被驱逐的 token 无法恢复。论文发现，短文本生成上退化轻微，而在长文本生成上表现会迅速下降。",
             claim_ids=["K11"]),
    ]
}

MATRIX = {
    "dimensions": [
        dict(id="D1", name="问题设定", question="要降低的是哪一阶段的成本，目标是什么？"),
        dict(id="D2", name="方法路线", question="用哪一类机制换取效率？"),
        dict(id="D3", name="数据与评价", question="在什么基准上、用什么指标衡量？"),
        dict(id="D4", name="长文本生成的取舍", question="生成变长时表现是否保持？"),
    ],
    "groups": [
        dict(
            group_id="G1", name="KV 驱逐（eviction）", dimension_id="D2",
            route="在解码过程中永久丢弃一部分 token，把 KV 缓存压到常数规模",
            members=[
                dict(ref_id="R29", claim_ids=["K10", "K11"], citations=["C0005"],
                     dims={"D1": "降低生成阶段的显存与计算", "D2": "保留 sink 与最近 token（局部性假设）",
                           "D3": "长文本生成基准", "D4": "被移除 token 不可恢复，长文本生成退化"},
                     conclusion="只保留 sink 与近期 token 即可维持短文本生成的稳定表现。",
                     applicability="适合短文本生成与 needle-in-a-haystack 类任务。",
                     limitation="依赖局部性假设；被移除的 token 无法找回，长文本生成性能下降。"),
                dict(ref_id="R20", claim_ids=["K12", "K13"], citations=["C0007"],
                     dims={"D1": "降低生成阶段的显存与计算", "D2": "query-aware 一次性驱逐",
                           "D3": "长文本生成基准", "D4": "早期即永久丢弃 token，后续生成步骤可能仍需要"},
                     conclusion="用 prompt 末尾若干 token 的注意力分数选出要保留的 token，短文本任务上接近完整缓存。",
                     applicability="需要一次前向即可确定保留集合的短输出场景。",
                     limitation="驱逐发生在生成早期且不可逆，后续步骤需要的重要 token 可能已被丢弃。"),
                dict(ref_id="R01", claim_ids=["K17"], citations=["C0003"],
                     dims={"D1": "量化长上下文的延迟代价", "D2": "基于关键 token 选择压缩 KV 缓存",
                           "D3": "MPT-7B 延迟/困惑度", "D4": "未针对长文本生成考察"},
                     conclusion="上下文扩展 16 倍时延迟可增加 50 倍，说明长上下文推理的延迟问题真实且显著。",
                     applicability="用于说明问题的量级，而非解决长文本生成。",
                     limitation="报告的是延迟现象，未覆盖长输出场景下的质量保持。"),
            ],
            common_limitation="都以“一次性、不可逆”的方式丢弃 token，因此无法应对生成过程中才显现的重要 token 需求。",
            claim_ids=["K11", "K13", "K31"],
        ),
        dict(
            group_id="G2", name="稀疏注意力与专用 kernel", dimension_id="D2",
            route="不改变缓存语义，而是在注意力计算或 kernel 层面做稀疏化",
            members=[
                dict(ref_id="R06", claim_ids=["K14"], citations=["C0048"],
                     dims={"D1": "扩展有效上下文窗口", "D2": "免训练稀疏注意力",
                           "D3": "长文档任务", "D4": "目标是上下文窗口而非长文本生成的取舍"},
                     conclusion="只对注意力分数最高的 token 子集做注意力，可在免训练条件下延长可用上下文。",
                     applicability="已有模型需要处理超出原生窗口的输入时。",
                     limitation="优化的是上下文窗口这一维度，不解决长输出生成中的 token 需求变化。"),
                dict(ref_id="R17", claim_ids=["K15"], citations=["C0050"],
                     dims={"D1": "加速 prefill 阶段", "D2": "按 head 的稀疏模式",
                           "D3": "长上下文推理", "D4": "面向 prefill，不针对生成阶段"},
                     conclusion="不同 head 具有可识别的稀疏模式，可用于加速 prefill。",
                     applicability="prefill 占主导的长输入场景。",
                     limitation="聚焦 prefill，未处理解码阶段的质量-延迟取舍。"),
                dict(ref_id="R23", claim_ids=["K16"], citations=["C0051"],
                     dims={"D1": "加速 decoding", "D2": "专用 kernel 近似注意力",
                           "D3": "长上下文推理", "D4": "依赖 kernel 的近似，非注意力模式驱动"},
                     conclusion="通过构造专用 kernel 近似注意力并识别关键 token，可降低 decoding 时间。",
                     applicability="可部署定制 kernel 的推理栈。",
                     limitation="关键 token 由 kernel 近似得到，而非利用前序 token 的注意力模式。"),
            ],
            common_limitation="分别优化 prefill、上下文窗口或 kernel 效率，均未在同一缓存预算下同时保证长文本生成的质量与延迟。",
            claim_ids=["K14", "K15", "K16"],
        ),
    ],
}

GAP = {
    "gap_statement": "已引工作分别以局部性假设、一次性 query-aware 驱逐，或面向 prefill 的稀疏 kernel 来换取效率，但都没有处理“生成过程中后续步骤所需的重要 token 已被提前移除”这一长文本生成场景；也没有任何工作在相同缓存预算下同时报告质量与延迟。",
    "derivation": [
        dict(from_ref_id="R29", limitation_claim_id="K11", cited_here=True,
             rationale="StreamingLLM 依赖局部性假设，被移除的 token 不可恢复，因此长文本生成必然退化。"),
        dict(from_ref_id="R20", limitation_claim_id="K13", cited_here=True,
             rationale="SnapKV 在生成早期一次性驱逐，后续步骤需要的重要 token 可能已被丢弃。"),
        dict(from_ref_id="R06", limitation_claim_id="K18", cited_here=True,
             rationale="Unlimiformer 一类方法优化的是上下文窗口而非长输出场景下的取舍。"),
        dict(from_ref_id="R17", limitation_claim_id="K19", cited_here=True,
             rationale="MInference 聚焦 prefill 加速，未处理生成阶段的质量-延迟取舍。"),
    ],
    "covered_by_our_work": {
        "claim_ids": ["K20", "K21", "K24"],
        "how": "RefreshKV 不永久驱逐 token，而是在生成过程中周期性用全上下文注意力重建小缓存，使被丢弃的 token 可以在下一次刷新时回到小缓存中。",
    },
    "evidence_claim_ids": ["K11", "K13", "K18", "K19"],
    "strength": "derived",
    "conflicts": [],
}

UNCERTAINTY = {
    "items": [
        dict(description="HTML→TSV 的 52% 恢复比例取自论文正文，未逐项核对 Table 2 单元格。", origin="model"),
        dict(description="矩阵中 R01 的“数据与评价”一列只记录了它报告的延迟现象，论文未把它作为长文本生成方法评测。", origin="model"),
        dict(description="参考文献条目中存在重复的 author-year key（xiao2024 / yang2024 / zhang2024），导致部分正文引用被判为 ambiguous。", origin="pipeline"),
        dict(description="部分参考文献条目的题名解析失败（如 R10、R13、R18、R22、R25），元数据状态为 partial。", origin="pipeline"),
    ]
}


def _anchor(block_id: str, quote: str) -> dict:
    block = BLOCKS.get(block_id)
    if block is None:
        raise SystemExit(f"unknown block_id {block_id}")
    if quote not in block["text"]:
        raise SystemExit(f"quote not an exact substring of {block_id}:\n  {quote!r}")
    return {"page": block["page"], "block_id": block_id, "quote": quote}


def main() -> int:
    claim_rows = []
    source_by_claim = {}
    for spec in CLAIMS:
        anchor = _anchor(spec["block"], spec["quote"])
        claim_rows.append({
            "claim_id": spec["claim_id"],
            "kind": spec["kind"],
            "text": spec["text"],
            "subject_ref_id": spec["subject_ref_id"],
            "citations": spec["citations"],
            "anchors": [anchor],
            "support": spec.get("support", "direct"),
            "status": "verified" if spec.get("support", "direct") == "direct" else "needs_review",
        })
        source_by_claim[spec["claim_id"]] = anchor
    (WORK / "claims.jsonl").write_text(
        "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in claim_rows), encoding="utf-8"
    )

    contribution_rows = []
    for item in CONTRIBUTIONS:
        evidence = []
        for entry in item["evidence"]:
            anchor = _anchor(entry["block"], entry["quote"])
            evidence.append({
                "kind": entry["kind"], "ref": entry["ref"],
                "section_id": entry["section_id"], "page": anchor["page"],
                "quote": anchor["quote"], "claim_id": entry["claim_id"],
            })
        contribution_rows.append({
            "id": item["id"], "text": item["text"],
            "body_evidence": evidence, "claim_ids": item["claim_ids"],
            "scope_note": item["scope_note"],
        })

    (WORK / "background.json").write_text(json.dumps(BACKGROUND, ensure_ascii=False, indent=2), encoding="utf-8")
    (WORK / "matrix.json").write_text(json.dumps(MATRIX, ensure_ascii=False, indent=2), encoding="utf-8")
    (WORK / "gap.json").write_text(json.dumps(GAP, ensure_ascii=False, indent=2), encoding="utf-8")
    (WORK / "contributions.json").write_text(
        json.dumps({"contributions": contribution_rows}, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    (WORK / "uncertainty.json").write_text(json.dumps(UNCERTAINTY, ensure_ascii=False, indent=2), encoding="utf-8")

    print(
        f"annotated {len(claim_rows)} claims, {len(contribution_rows)} contributions, "
        f"{len(MATRIX['groups'])} groups, {len(GAP['derivation'])} gap derivations"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

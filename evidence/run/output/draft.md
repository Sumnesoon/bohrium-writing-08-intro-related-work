# 研究背景 / 相关工作

> 本稿由 `intro-related-work` Skill 从结构化证据渲染生成：每段绑定 claim_id，每个引用标记由 `references.jsonl` 与 `citations.jsonl` 推导，不使用材料外的文献。

## 1. 研究背景

长上下文模型已经能读入极长的输入并生成很长的输出，但部署成本很高：KV 缓存随上下文长度线性增长，注意力计算则二次增长，两者共同带来推理延迟。 (Adnan, 2024)

<!-- claims: K01, K17 -->

为此，一类主流做法是在解码过程中驱逐一部分历史 token，只保留更小的 KV 缓存，从而同时降低显存占用与计算量。

<!-- claims: K02 -->

但这类方法有一个结构性代价：被驱逐的 token 无法恢复。论文发现，短文本生成上退化轻微，而在长文本生成上表现会迅速下降。 (Xiao, 2023)

<!-- claims: K11 -->

## 2. 相关工作

**比较维度**：
- `D1` 问题设定 — 要降低的是哪一阶段的成本，目标是什么？
- `D2` 方法路线 — 用哪一类机制换取效率？
- `D3` 数据与评价 — 在什么基准上、用什么指标衡量？
- `D4` 长文本生成的取舍 — 生成变长时表现是否保持？

### KV 驱逐（eviction）

（技术路线：在解码过程中永久丢弃一部分 token，把 KV 缓存压到常数规模）

- (Xiao, 2023) 只保留 sink 与近期 token 即可维持短文本生成的稳定表现。
  - 问题设定: 降低生成阶段的显存与计算；方法路线: 保留 sink 与最近 token（局部性假设）；数据与评价: 长文本生成基准；长文本生成的取舍: 被移除 token 不可恢复，长文本生成退化
  - 适用条件: 适合短文本生成与 needle-in-a-haystack 类任务。
  - 局限: 依赖局部性假设；被移除的 token 无法找回，长文本生成性能下降。
  <!-- claims: K10, K11 -->
- (Li, 2024) 用 prompt 末尾若干 token 的注意力分数选出要保留的 token，短文本任务上接近完整缓存。
  - 问题设定: 降低生成阶段的显存与计算；方法路线: query-aware 一次性驱逐；数据与评价: 长文本生成基准；长文本生成的取舍: 早期即永久丢弃 token，后续生成步骤可能仍需要
  - 适用条件: 需要一次前向即可确定保留集合的短输出场景。
  - 局限: 驱逐发生在生成早期且不可逆，后续步骤需要的重要 token 可能已被丢弃。
  <!-- claims: K12, K13 -->
- (Adnan, 2024) 上下文扩展 16 倍时延迟可增加 50 倍，说明长上下文推理的延迟问题真实且显著。
  - 问题设定: 量化长上下文的延迟代价；方法路线: 基于关键 token 选择压缩 KV 缓存；数据与评价: MPT-7B 延迟/困惑度；长文本生成的取舍: 未针对长文本生成考察
  - 适用条件: 用于说明问题的量级，而非解决长文本生成。
  - 局限: 报告的是延迟现象，未覆盖长输出场景下的质量保持。
  <!-- claims: K17 -->

**本组共同局限**：都以“一次性、不可逆”的方式丢弃 token，因此无法应对生成过程中才显现的重要 token 需求。

### 稀疏注意力与专用 kernel

（技术路线：不改变缓存语义，而是在注意力计算或 kernel 层面做稀疏化）

- (Bertsch, 2023) 只对注意力分数最高的 token 子集做注意力，可在免训练条件下延长可用上下文。
  - 问题设定: 扩展有效上下文窗口；方法路线: 免训练稀疏注意力；数据与评价: 长文档任务；长文本生成的取舍: 目标是上下文窗口而非长文本生成的取舍
  - 适用条件: 已有模型需要处理超出原生窗口的输入时。
  - 局限: 优化的是上下文窗口这一维度，不解决长输出生成中的 token 需求变化。
  <!-- claims: K14 -->
- (Jiang, 2024) 不同 head 具有可识别的稀疏模式，可用于加速 prefill。
  - 问题设定: 加速 prefill 阶段；方法路线: 按 head 的稀疏模式；数据与评价: 长上下文推理；长文本生成的取舍: 面向 prefill，不针对生成阶段
  - 适用条件: prefill 占主导的长输入场景。
  - 局限: 聚焦 prefill，未处理解码阶段的质量-延迟取舍。
  <!-- claims: K15 -->
- (Ribar, 2024) 通过构造专用 kernel 近似注意力并识别关键 token，可降低 decoding 时间。
  - 问题设定: 加速 decoding；方法路线: 专用 kernel 近似注意力；数据与评价: 长上下文推理；长文本生成的取舍: 依赖 kernel 的近似，非注意力模式驱动
  - 适用条件: 可部署定制 kernel 的推理栈。
  - 局限: 关键 token 由 kernel 近似得到，而非利用前序 token 的注意力模式。
  <!-- claims: K16 -->

**本组共同局限**：分别优化 prefill、上下文窗口或 kernel 效率，均未在同一缓存预算下同时保证长文本生成的质量与延迟。

## 3. 研究空白

已引工作分别以局部性假设、一次性 query-aware 驱逐，或面向 prefill 的稀疏 kernel 来换取效率，但都没有处理“生成过程中后续步骤所需的重要 token 已被提前移除”这一长文本生成场景；也没有任何工作在相同缓存预算下同时报告质量与延迟。

**推导链**：

- (Xiao, 2023) — claim `K11`：StreamingLLM 依赖局部性假设，被移除的 token 不可恢复，因此长文本生成必然退化。
- (Li, 2024) — claim `K13`：SnapKV 在生成早期一次性驱逐，后续步骤需要的重要 token 可能已被丢弃。
- (Bertsch, 2023) — claim `K18`：Unlimiformer 一类方法优化的是上下文窗口而非长输出场景下的取舍。
- (Jiang, 2024) — claim `K19`：MInference 聚焦 prefill 加速，未处理生成阶段的质量-延迟取舍。

**本文如何填补**：RefreshKV 不永久驱逐 token，而是在生成过程中周期性用全上下文注意力重建小缓存，使被丢弃的 token 可以在下一次刷新时回到小缓存中。
<!-- claims: K20, K21, K24 -->

## 4. 本文贡献

**C1.** 指出既有 KV 驱逐方法在困难的长文本生成任务上会失败，并给出可复现的失败证据。

  适用范围：限于论文评测的两个长文本生成任务与两个长上下文模型。
  - 对应证据 `table` Table 2 (p.2, §S2): "achieving 0 F1 score, RefreshKV recovers 52% of the performance"
  - 对应证据 `section` §1 (p.2, §S2): "we examine two long-form generation tasks that are not evaluated by previously proposed eviction-based methods"

**C2.** 提出 RefreshKV：全程保留完整 KV 缓存，用周期性完整注意力刷新一个动态构造的小 KV 缓存。

  适用范围：内存足迹不降低（需保留完整缓存），收益体现在注意力计算与数据搬运的减少。
  - 对应证据 `section` §2.2 (p.1, §S3.2): "Our method keeps the full KV cache throughout inference"
  - 对应证据 `section` §2.1 (p.3, §S3.1): "Instead of this strict strategy, we propose to periodically update the small KV cache by performing full attention over all the tokens in the context and constructing the small cache based on the attention pattern."

**C3.** 在语言建模与多项下游长文本生成任务上评测该方法，并用消融说明动态步长的取舍。

  适用范围：评测覆盖 Llama-3.1-8B 与 Qwen2-7B，上下文 16K/32K/128K 不等。
  - 对应证据 `table` Table 1 (p.5, §S5.1): "RefreshKV achieves better perplexity and comparable inference speeds"
  - 对应证据 `table` Table 3 (p.7, §S6.1): "In all tasks, dynamic stride shows better task performance while performing full attention step fewer times."

---

## 待人工确认 / Needs human confirmation

- [ ] 引用 `(Meta, 2024; Gemini, 2024)` (p.1, `C0001`) 未能解析到参考文献条目
- [ ] 引用 `(Meta, 2024; Gemini, 2024)` (p.1, `C0002`) 未能解析到参考文献条目
- [ ] 引用 `(MosaicML, 2023)` (p.1, `C0004`) 未能解析到参考文献条目
- [ ] 引用 `(Zhang et al., 2024b)` (p.1, `C0006`) 未能解析到参考文献条目
- [ ] 引用 `(Meta, 2024)` (p.2, `C0008`) 未能解析到参考文献条目
- [ ] 引用 `(Yang et al., 2024a)` (p.2, `C0009`) 未能解析到参考文献条目
- [ ] 引用 `(Zhang et al., 2024b)` (p.2, `C0011`) 未能解析到参考文献条目
- [ ] 引用 `(Bai et al., 2023; Zhang et al., 2024a; Ye et al., 2025)` (p.2, `C0014`) 未能解析到参考文献条目
- [ ] 引用 `(Zhang et al., 2024b)` (p.3, `C0017`) 未能解析到参考文献条目
- [ ] 引用 `(Kamradt, 2023)` (p.3, `C0019`) 未能解析到参考文献条目
- [ ] 引用 `(Meta, 2024)` (p.4, `C0022`) 未能解析到参考文献条目
- [ ] 引用 `(Yang et al., 2024a)` (p.4, `C0023`) 未能解析到参考文献条目
- [ ] 引用 `(Together, 2023)` (p.4, `C0024`) 未能解析到参考文献条目
- [ ] 引用 `(Zhong et al., 2021)` (p.4, `C0026`) 未能解析到参考文献条目
- [ ] 引用 `(Zhang et al., 2024a)` (p.4, `C0028`) 未能解析到参考文献条目
- [ ] 引用 `(Zhang et al., 2024b)` (p.5, `C0031`) 未能解析到参考文献条目
- [ ] 引用 `(Dao, 2024)` (p.5, `C0033`) 未能解析到参考文献条目
- [ ] 引用 `(Dao, 2024)` (p.8, `C0034`) 未能解析到参考文献条目
- [ ] 引用 `(Zhang et al., 2024b)` (p.8, `C0039`) 未能解析到参考文献条目
- [ ] 引用 `(Ge et al., 2024; Xiao et al., 2024b)` (p.8, `C0043`) 未能解析到参考文献条目
- [ ] 引用 `(Cai et al., 2024; Yang et al., 2024b)` (p.8, `C0045`) 未能解析到参考文献条目
- [ ] 引用 `(Xiao et al., 2024a)` (p.8, `C0049`) 未能解析到参考文献条目
- [ ] 引用 `(Yang et al., 2024b; Cai et al., 2024)` (p.9, `C0055`) 未能解析到参考文献条目
- [ ] HTML→TSV 的 52% 恢复比例取自论文正文，未逐项核对 Table 2 单元格。
- [ ] 矩阵中 R01 的“数据与评价”一列只记录了它报告的延迟现象，论文未把它作为长文本生成方法评测。
- [ ] 参考文献条目中存在重复的 author-year key（xiao2024 / yang2024 / zhang2024），导致部分正文引用被判为 ambiguous。
- [ ] 部分参考文献条目的题名解析失败（如 R10、R13、R18、R22、R25），元数据状态为 partial。


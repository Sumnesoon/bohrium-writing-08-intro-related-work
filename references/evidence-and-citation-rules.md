# Evidence, citation and gap rules

The value of this Skill is that its statements are **re-derivable**. These are the rules that
make that true, expressed so a human reviewer can apply them by hand.

## 1. What counts as a valid anchor

An anchor is a triple `(page, block_id, quote)`.

**Valid** when:

- `quote` appears **verbatim** in `pages.jsonl[page].text`, compared under the shared normalizer
  (`scripts/irw_text.py`): Unicode NFKC, ligature and typographic-dash folding, line-break
  hyphenation repaired, case folded, whitespace runs collapsed;
- the quote is long enough to be specific — in practice a full clause or sentence, not
  `"the model"`;
- the quote carries the *meaning* you are attributing, not merely a shared keyword.

**Invalid** — and rejected by the validator — when:

- the quote was paraphrased, translated, or retyped instead of copied;
- the quote is empty or whitespace only (`contains(page, "")` is deliberately `False`);
- the quote lives on a different page than the one recorded;
- the page has no text layer at all (a scanned page).

> Practical rule: copy the quote out of `work/pages.jsonl`, never out of your own memory of the
> abstract.

### Why the normalizer is shared

`irw_extract.py`, `irw.py` and `irw_validate.py` all import `normalize` from `irw_text.py`. If the
writer and the checker used different folding rules, a faithful quote could be rejected for a
cosmetic reason — or, worse, a fabricated one could pass. One rule, both sides.

## 2. What counts as a resolved citation

A citation occurrence (`citations.jsonl`) resolves when it maps to exactly one bibliography entry:

| Style | Written as | Resolves by |
|---|---|---|
| numeric | `[12]`, `[12,15]`, `[12–15]` (ranges expand) | reference index → `R12` |
| latex | `\cite{vaswani2017attention}` | reference `key` |
| author-year | `(Vaswani et al., 2017)` | first author surname + year |

Outcomes:

- `resolved` — exactly one candidate.
- `ambiguous` — more than one candidate; `candidates[]` lists them. Both the draft and
  `citation_check.csv` show it as needing a human.
- `unresolved` — no candidate. This is **not** an error to hide: it appears in `limits`, in the
  draft's "needs human confirmation" block, and in `citation_check.csv`.

### Reference metadata honesty

`metadata_status` is recomputed by the validator from the fields themselves. A reference whose
metadata is incomplete stays in `references.jsonl` with the gap named in `missing_fields`.
**Never invent an author, year or venue to make the bibliography look tidy.** The draft prints
what exists and marks the rest.

## 3. How a research gap is derived

The four focus areas of this task type are mechanical here:

```
limitation claim  ──►  cited work  ──►  gap derivation entry  ──►  gap statement  ──►  our contribution
   (anchored)          (ref_id)         (≥2 distinct refs)         (strength)          (body evidence)
```

A gap is **derived** when:

1. it has at least **two distinct** cited works in `derivation[]`, each with `cited_here: true`;
2. each derivation entry points at a real claim with `kind == "limitation"`;
3. each rationale explains how *that* limitation produces *this* gap — the mutual-limitation,
   uncovered-setting or contradictory-conclusion pattern;
4. `covered_by_our_work` states how this paper fills it, pointing at its own claims.

Otherwise `strength` must be `"author_judgment"`, and the draft prints:

> 标注：该空白为作者判断，依据不足，未由已引文献的缺口直接推出。

This is the fail-closed version of "说得实": a gap that cannot be derived is labelled, not
dressed up as derived.

### Recognised gap patterns

| Pattern | Shape | Example |
|---|---|---|
| Mutual limitation | A solves X but not Y; B solves Y but not X; nobody does both. | A reports quality only; B reports latency only. |
| Uncovered setting | All cited works are validated on setting S; the target setting is untested. | All on retrieval QA; long-dependency tasks untested. |
| Contradictory conclusions | A and B reach opposite conclusions, unresolved. | Whether long-dependency quality degrades. |
| Cost/benefit mismatch | The claimed benefit is not measured under the constraint that matters. | Gains claimed without a fixed memory budget. |

Record contradictions in `gap.conflicts[]` rather than silently preferring one source.

## 4. How a contribution stays honest

Each contribution item must carry `body_evidence[]` with:

- `kind` ∈ `section | figure | table | result | equation`;
- a checkable `ref` (`Fig. 2`, `Table 3`, `Eq. (1)`, `§4.1`) for everything except `section`;
- a verbatim `quote` findable on the recorded page;
- a `scope_note` bounding where the claim holds.

A contribution with no evidence is a **validation error** (`CONTRIBUTION_NO_EVIDENCE`), because a
contribution that cannot be pointed at in the paper is a claim about the future, not a result.

## 5. Grouping prior work, not listing it

Related work is grouped by **shared route** and compared on **shared dimensions**:

1. declare the dimensions once (`matrix.dimensions`), e.g. problem setting, method route,
   data & evaluation;
2. put each cited work in the group whose route it shares;
3. fill **every** dimension for **every** member of that group — that is what makes the comparison
   fair;
4. record each member's `conclusion`, `applicability` and `limitation`;
5. record the group's `common_limitation` — this is usually the raw material for the gap.

Chronological listing and one-paragraph-per-paper are explicitly out of scope: they cannot express
a trade-off, so they cannot support a gap.

## 6. What the Skill will not do

- It will not write a claim it cannot anchor, and it will not silently drop one either — an
  unanchorable claim is a validation error you must fix or delete.
- It will not fabricate reference metadata, benchmark scores, or a measured model-request count.
- It will not present an auto-filled contract field as the model's own wording; the fill is
  recorded in `change_records`.
- It will not claim `success` while any limit is open.

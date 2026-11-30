# Evidence

Everything here supports the claims in `../REVIEWER_GUIDE.md`. Nothing here is part of the Skill
package; it is the run that produced the numbers.

The paper itself is **not redistributed**. It is arXiv:2411.05787, *RefreshKV: Updating Small KV
Cache During Long-form Generation* — see <https://arxiv.org/abs/2411.05787>. The run used the
published PDF as the sole fact source.

## `run/` — a complete end-to-end run on the real paper

| Path | What it is |
|---|---|
| `case.json`, `task.md` | the contract and instruction used for the demonstration |
| `annotate.py` | the semantic-annotation step, written as a script so every quote is pulled from the extraction by `block_id` and asserted present |
| `work/sections.json` | the section tree, each section carrying the exact heading quote it was derived from |
| `work/references.jsonl` | 37 parsed bibliography entries with `metadata_status` and `missing_fields` |
| `work/citations.jsonl` | 56 in-text citation occurrences with resolution and page |
| `work/claims.jsonl` | 23 claims, each with a page + verbatim quote anchor |
| `work/matrix.json` | related work grouped on 4 declared comparison dimensions |
| `work/gap.json` | the gap and its derivation chain from 4 cited works' limitations |
| `work/contributions.json` | 3 contributions, each with body evidence and a scope note |
| `work/validation_report.json` | 162/162 machine checks passed, 0 errors |
| `output/result.json` | the assembled contract-complete result (`status: partial`) |
| `output/draft.md` | the four-part manuscript rendered from the bound evidence |
| `output/related_work_matrix.md/.csv` | the grouping × comparison matrix |
| `output/citation_check.csv` | every citation, its page, and whether it resolved |
| `output/LIMITS.md` | exactly what is open, and why the status is `partial` |

Reproduce it (Python standard library only; any PDF text backend):

```bash
python3 scripts/irw.py doctor   --work /tmp/w
python3 scripts/irw.py init     --case evidence/run/case.json --task evidence/run/task.md \
                                --input-dir <dir with the arXiv PDF> --work /tmp/w --output /tmp/o
python3 scripts/irw.py extract  --work /tmp/w
python3 scripts/irw.py refs     --work /tmp/w
#   then run evidence/run/annotate.py against /tmp/w (it re-asserts every quote)
python3 scripts/irw.py draft    --work /tmp/w --output /tmp/o
python3 scripts/irw.py verify   --work /tmp/w --case evidence/run/case.json
python3 scripts/irw.py assemble --work /tmp/w --output /tmp/o --case evidence/run/case.json --request-success
```

## `baseline/` and `comparison.json` — the gain comparison

`comparison.json` counts both conditions on the same paper with the same task. `baseline/` holds the
base agent's raw deliverable so the counts can be re-derived with `compare.py`.

**Read the `finding` block first.** The base agent wrote *more* than the Skill (64 vs 42 citation
markers, 32 vs 6 works named, 5 vs 2 groups, 6 vs 3 contributions). The Skill's advantage is not
volume — it is that every statement is re-derivable.

Boundaries, stated in the file itself: one paper, one repetition per condition, so these are
descriptive counts and **not** an effect size; the base agent is a same-machine subagent and **not**
the platform's fixed whiteboard; prose quality is not measured; no benchmark score is claimed.

## `bundle/` — the submitted ARM manifest and characterization

For reference; the graded artefact is the Skill at the repository root.

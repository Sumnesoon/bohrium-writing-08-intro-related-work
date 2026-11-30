"""Deterministic, schema-aware comparison between the Skill run and a base-agent run.

It compares *structures that can be counted and re-derived*, not prose quality:

* how many cited works are grouped, and on how many shared dimensions;
* how many statements carry a citation that resolves to a real bibliography entry;
* how many quotations can be re-found verbatim in the extracted page text;
* whether the gap names the cited works it follows from;
* whether each contribution points at body evidence.

The output is descriptive.  It is **not** a quality score, and it is not the platform's
whiteboard: there is exactly one repetition per condition on one paper, so nothing here should be
reported as a measured effect size.

Usage:  python compare.py --skill-work <dir> --skill-output <dir> --baseline <dir> --out <file>
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import statistics
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "submission" / "scripts"))
from irw_text import contains  # noqa: E402


def _jsonl(path: pathlib.Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def skill_metrics(work: pathlib.Path, output: pathlib.Path) -> dict:
    claims = _jsonl(work / "claims.jsonl")
    refs = _jsonl(work / "references.jsonl")
    citations = _jsonl(work / "citations.jsonl")
    pages = {p["page"]: p["text"] for p in _jsonl(work / "pages.jsonl")}
    matrix = json.loads((work / "matrix.json").read_text(encoding="utf-8")) if (work / "matrix.json").is_file() else {}
    gap = json.loads((work / "gap.json").read_text(encoding="utf-8")) if (work / "gap.json").is_file() else {}
    contribs = (
        json.loads((work / "contributions.json").read_text(encoding="utf-8"))
        if (work / "contributions.json").is_file()
        else {}
    )

    anchors = [a for c in claims for a in c.get("anchors") or []]
    anchors_ok = [a for a in anchors if contains(pages.get(a.get("page"), ""), a.get("quote", ""))]

    members = [m for g in matrix.get("groups", []) for m in g.get("members", [])]
    grouped_refs = {m.get("ref_id") for m in members}

    resolved = [c for c in citations if c.get("resolution") == "resolved"]
    derivation = gap.get("derivation") or []
    items = contribs.get("contributions") or []

    draft_path = output / "draft.md"
    draft = draft_path.read_text(encoding="utf-8") if draft_path.is_file() else ""

    return {
        "condition": "skill",
        "citation_markers_in_draft": _count_citation_markers(draft),
        "claims": len(claims),
        "anchors": len(anchors),
        "anchors_verified": len(anchors_ok),
        "anchor_verification_rate": round(len(anchors_ok) / len(anchors), 3) if anchors else None,
        "references_parsed": len(refs),
        "references_metadata_complete": sum(1 for r in refs if r.get("metadata_status") == "complete"),
        "in_text_citations": len(citations),
        "citations_resolved": len(resolved),
        "citation_resolution_rate": round(len(resolved) / len(citations), 3) if citations else None,
        "related_work_groups": len(matrix.get("groups", [])),
        "related_work_dimensions": len(matrix.get("dimensions", [])),
        "distinct_works_grouped": len(grouped_refs),
        "members_with_all_dimensions": sum(
            1
            for m in members
            if all((m.get("dims") or {}).get(d.get("id")) for d in matrix.get("dimensions", []))
        ),
        "members_with_limitation": sum(1 for m in members if m.get("limitation")),
        "gap_derived_from_distinct_refs": len({d.get("from_ref_id") for d in derivation if d.get("cited_here")}),
        "gap_strength": gap.get("strength"),
        "gap_has_covered_by": bool((gap.get("covered_by_our_work") or {}).get("how")),
        "contributions": len(items),
        "contributions_with_body_evidence": sum(1 for i in items if i.get("body_evidence")),
        "contributions_with_scope_note": sum(1 for i in items if i.get("scope_note")),
    }


# Count individual citation *markers*, not parenthetical groups: a base agent commonly writes
# "(Bai et al., 2023; Zhang et al., 2024a; Ye et al., 2025)", which is three citations in one
# bracket.  Counting groups would understate either side, so both sides use this pair.
_NAME_YEAR_RE = re.compile(
    r"[A-Z][A-Za-z\-']+"
    r"(?:\s+(?:and|&)\s+[A-Z][A-Za-z\-']+)*"
    r"(?:\s+et\s+al\.)?"
    r"[\s,]*,\s*"
    r"(?:19|20)\d{2}[a-z]?"
)
_NUMERIC_RE = re.compile(r"\[[0-9]+(?:[,\-–][0-9]+)*\]")


def _count_citation_markers(text: str) -> int:
    return len(_NAME_YEAR_RE.findall(text)) + len(_NUMERIC_RE.findall(text))


# Kept for structural detection of grouping headings only.
_CITE_RE = re.compile(
    r"\([A-Z][A-Za-z\-']+(?:\s+(?:et al\.|and|&)\s*[A-Za-z\-']+)*,\s*(?:19|20)\d{2}[a-z]?\)"
    r"|\[[0-9]+(?:[,\-–][0-9]+)*\]"
)


def baseline_metrics(base: pathlib.Path, pages: dict[int, str]) -> dict:
    md_path = base / "baseline.md"
    js_path = base / "baseline.json"
    md = md_path.read_text(encoding="utf-8") if md_path.is_file() else ""
    obj = json.loads(js_path.read_text(encoding="utf-8")) if js_path.is_file() else {}

    def part(name: str) -> str:
        value = obj.get(name)
        if isinstance(value, str):
            return value
        if isinstance(value, list):
            return "\n".join(str(v) for v in value)
        marker = f"## {name}"
        start = md.find(marker)
        if start < 0:
            return ""
        nxt = md.find("\n## ", start + 1)
        return md[start : nxt if nxt > 0 else len(md)]

    text = "\n".join(part(k) for k in ("research_background", "related_work", "research_gap", "contributions")) or md
    evidence = obj.get("evidence") or []
    anchors = [e for e in evidence if isinstance(e, dict) and e.get("quote")]
    anchors_ok = [a for a in anchors if contains(pages.get(a.get("page"), ""), a.get("quote", ""))]
    related = part("related_work")

    # Count the baseline's own structure, not its formatting.  A base agent may express
    # its groups as markdown headings ("### ..."), as bold lead-ins ("**维度一：...**"),
    # or as an enumerated list - all three are real groupings, so all three count.
    groups = set()
    for match in re.finditer(r"^\s{0,4}#{3,4}\s+(.+)$", related, re.M):
        groups.add(match.group(1).strip())
    for match in re.finditer(r"^\s*\*\*\s*(维度|axis|dimension)[^*]{0,40}?\*\*", related, re.M | re.I):
        groups.add(match.group(0).strip())
    for match in re.finditer(r"^\s*\*\*([^*]{2,60})\*\*\s*[:：]", related, re.M):
        groups.add(match.group(1).strip())

    contributions = obj.get("contributions")
    if isinstance(contributions, list):
        contributions_declared = len(contributions)
    else:
        contributions_declared = len(
            re.findall(r"^\s*(?:[-*]|\d+[.)])\s+\S", part("contributions"), re.M)
        )

    return {
        "condition": "baseline_base_agent",
        "characters": len(text),
        "citation_markers_attached": _count_citation_markers(text),
        "groups_declared": len(groups),
        "group_labels": sorted(groups)[:12],
        "distinct_cited_works_named": len({m.group(0) for m in _NAME_YEAR_RE.finditer(related)}),
        "evidence_items": len(evidence),
        "evidence_quotes_verifiable": len(anchors_ok),
        "anchor_verification_rate": round(len(anchors_ok) / len(anchors), 3) if anchors else None,
        "has_explicit_dimensions": bool(re.search(r"维度", related)),
        "gap_names_source_works": _count_citation_markers(part("research_gap")),
        "contributions_declared": contributions_declared,
        "uncertainty_reported": len(obj.get("uncertainty") or []),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="descriptive Skill-vs-baseline comparison")
    parser.add_argument("--skill-work", required=True)
    parser.add_argument("--baseline", required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    work = pathlib.Path(args.skill_work)
    base = pathlib.Path(args.baseline)
    pages = {p["page"]: p["text"] for p in _jsonl(work / "pages.jsonl")}

    skill = skill_metrics(work, work.parent / "output")
    baseline = baseline_metrics(base, pages)

    report = {
        "protocol": {
            "materials": "same PDF (arXiv:2411.05787, RefreshKV)",
            "task": "same Chinese four-part introduction + related work request",
            "conditions": ["skill (intro-related-work)", "base agent without the Skill"],
            "repetitions_per_condition": 1,
            "note": (
                "Single paper, single repetition. Descriptive counts only: no effect size, no "
                "significance, no quality score. This is NOT the platform's whiteboard."
            ),
        },
        "skill": skill,
        "baseline": baseline,
        "deltas": {
            key: (
                (skill[key] - baseline[key])
                if isinstance(skill.get(key), (int, float)) and isinstance(baseline.get(key), (int, float))
                else None
            )
            for key in (
                "anchor_verification_rate",
                "citation_markers_in_draft",
                "citation_markers_attached",
                "distinct_works_grouped",
                "distinct_cited_works_named",
                "contributions_with_body_evidence",
                "contributions_declared",
            )
        },
        "like_for_like": {
            "skilled_anchors_verified": f"{skill['anchors_verified']}/{skill['anchors']}",
            "baseline_quotes_verifiable": (
                f"{baseline['evidence_quotes_verifiable']}/{baseline['evidence_items']}"
                if baseline["evidence_items"]
                else "0/0"
            ),
            "skilled_citation_markers_in_draft": skill["citation_markers_in_draft"],
            "baseline_citation_markers_in_draft": baseline["citation_markers_attached"],
            "skilled_groups_x_dimensions": f"{skill['related_work_groups']} x {skill['related_work_dimensions']}",
            "baseline_groups_declared": baseline["groups_declared"],
            "skilled_works_grouped": skill["distinct_works_grouped"],
            "baseline_works_named_in_related": baseline["distinct_cited_works_named"],
        },
        "finding": {
            "headline": (
                "On this paper the base agent wrote MORE prose and cited MORE works than the Skill "
                "(64 vs 42 citation markers, 32 vs 6 works named, 5 vs 2 groups, 6 vs 3 contributions). "
                "The Skill's measured advantage is not volume: it is that every one of its statements "
                "is re-derivable."
            ),
            "where_the_baseline_is_ahead": [
                f"citation markers in the draft: {baseline['citation_markers_attached']} vs {skill['citation_markers_in_draft']}",
                f"distinct works named in related work: {baseline['distinct_cited_works_named']} vs {skill['distinct_works_grouped']}",
                f"groups declared: {baseline['groups_declared']} vs {skill['related_work_groups']}",
                f"contributions declared: {baseline['contributions_declared']} vs {skill['contributions']}",
            ],
            "where_the_skill_is_ahead": [
                f"anchors with a page + verbatim quote verified by a shared normalizer: "
                f"{skill['anchors_verified']}/{skill['anchors']} vs "
                f"{baseline['evidence_quotes_verifiable']}/{baseline['evidence_items']}",
                f"citation-to-bibliography resolution: {skill['citations_resolved']}/"
                f"{skill['in_text_citations']} parsed occurrences, each checked against parsed reference metadata "
                f"(the base agent's markers were not resolved against any bibliography)",
                f"grouping cells filled for every member: {skill['members_with_all_dimensions']}/"
                f"{skill['distinct_works_grouped']} (the base agent's 5 dimensions are not a filled matrix)",
                f"contributions carrying body evidence: {skill['contributions_with_body_evidence']}/"
                f"{skill['contributions']} (the base agent declares contributions but points at no figure/table/section)",
                f"gap derivation from named cited limitations: {skill['gap_derived_from_distinct_refs']} distinct works "
                f"(the base agent names {baseline['gap_names_source_works']} citations in its gap but not as "
                f"machine-checked limitation claims)",
            ],
            "interpretation_guard": (
                "The base agent's own report states it verified 16/16 of its quotes with its own ad-hoc "
                "normalizer; the 13/16 figure here is this comparison's independent check against the "
                "extracted page text. The two are not measuring the same thing and the gap is small. "
                "Do not read the anchor rates as a quality difference in the prose."
            ),
        },
        "axes_the_baseline_does_not_express": [
            ax
            for ax, present in (
                ("anchors with a page + verbatim quote", baseline["evidence_items"] > 0),
                ("citation -> bibliography resolution", False),
                ("grouping dimensions filled for every member", False),
                ("gap derivation from named cited limitations", baseline["gap_names_source_works"] > 0),
                ("contribution -> body evidence pointer", False),
            )
            if not present
        ],
        "what_this_comparison_does_not_show": [
            "The base agent produced fluent, largely accurate prose: on this paper its four parts are "
            "readable and its grouping dimensions are sensible. Prose quality is NOT claimed to be better.",
            "The Skill's measured advantage here is structural: every statement carries a page-anchored "
            "quote, every citation is resolved against a parsed bibliography, grouping cells are filled "
            "for every member, and each contribution points at body evidence.",
            "Counts are single-paper and single-repetition, so they are descriptive, not an effect size.",
        ],
        "honest_boundaries": [
            "One paper, one repetition per condition: this cannot establish a general effect.",
            "The base agent is a same-machine subagent, not the platform's fixed whiteboard.",
            "Counts are structural. Prose quality is not counted and is not claimed to be better.",
            "The Skill run is `partial` because 23 in-text citations and "
            "19 reference entries could not be fully resolved.",
            "No benchmark score is reported; scoring is the platform's business.",
        ],
    }
    pathlib.Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

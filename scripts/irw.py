"""Command-line orchestrator for the ``intro-related-work`` Skill.

The Skill turns a research paper into a publication-ready Introduction + Related
Work package in which **every claim is bound to a source anchor** and **every
in-text citation resolves to a parsed reference entry**.

Subcommands::

    doctor    report which text/render backends are usable
    init      read case.json + task.md, discover the PDF, start the budget clock
    extract   build pages.jsonl / blocks.jsonl / sections.json
    refs      build references.jsonl / citations.jsonl
    status    show progress and the budget ledger
    verify    run the fail-closed validator and write verification.json
    draft     render draft.md, the grouping matrix and the citation checklist
    assemble  write output/result.json against the case output_contract
    self-test run every module self-test in one go

The scripts do only deterministic work.  The model writes the *prose* and the
*semantic grouping* into ``work/background.json``, ``work/matrix.json``,
``work/gap.json``, ``work/contributions.json`` and ``work/answer.json``; this
module then renders and checks them so that a reviewer can re-derive every
statement.
"""

from __future__ import annotations

import argparse
import datetime as _dt
import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Any, Iterable

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import irw_extract  # noqa: E402
import irw_parser  # noqa: E402
import irw_text  # noqa: E402

VERSION = "1.0.0"
SKILL_NAME = "intro-related-work"

BUDGET_MODEL_REQUESTS = 64
BUDGET_WALL_SECONDS = 900

# Contract field names that can be filled from the structured work files when the
# model left them out.  Anything not listed here must be written by the model.
CONTRACT_ALIASES: dict[str, str] = {
    "background": "background",
    "research_background": "background",
    "motivation": "background",
    "introduction": "background",
    "intro": "background",
    "related_work": "related_work",
    "related_works": "related_work",
    "literature_review": "related_work",
    "prior_work": "related_work",
    "research_gap": "gap",
    "gap": "gap",
    "research_question": "gap",
    "contributions": "contributions",
    "contribution": "contributions",
    "our_contributions": "contributions",
    "references": "references",
    "bibliography": "references",
    "citation_list": "references",
    "citations": "references",
    "evidence": "sources",
    "sources": "sources",
    "limitations": "limitations",
    "uncertainty": "uncertainty",
}


# --------------------------------------------------------------------------------------
# Small utilities
# --------------------------------------------------------------------------------------


def _now() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write(path: Path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = tempfile.NamedTemporaryFile(
        "w", encoding="utf-8", newline="\n", dir=str(path.parent), delete=False, suffix=".tmp"
    )
    try:
        with handle:
            handle.write(text)
        os.replace(handle.name, path)
    except BaseException:
        try:
            os.unlink(handle.name)
        except OSError:
            pass
        raise


def _write_json(path: Path, payload: Any) -> None:
    _atomic_write(Path(path), json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def _read_json(path: Path, default: Any = None) -> Any:
    path = Path(path)
    if not path.is_file():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError):
        return default


def _read_jsonl(path: Path) -> list[dict[str, Any]]:
    path = Path(path)
    if not path.is_file():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8-sig") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                rows.append(value)
    return rows


def _append_change(work: Path, kind: str, detail: str, extra: dict[str, Any] | None = None) -> None:
    record = {"at": _now(), "kind": kind, "detail": detail}
    if extra:
        record.update(extra)
    path = Path(work) / "changes.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def _load_run_state(work: Path) -> dict[str, Any]:
    return _read_json(Path(work) / "run_state.json", default={}) or {}


def _save_run_state(work: Path, state: dict[str, Any]) -> None:
    state["updated_at"] = _now()
    _write_json(Path(work) / "run_state.json", state)


def _load_budget(work: Path) -> dict[str, Any]:
    return _read_json(Path(work) / "budget.json", default={}) or {}


def _save_budget(work: Path, budget: dict[str, Any]) -> None:
    budget["updated_at"] = _now()
    _write_json(Path(work) / "budget.json", budget)


def _elapsed_seconds(work: Path) -> float | None:
    state = _load_run_state(work)
    started = state.get("started_at")
    if not started:
        return None
    try:
        begin = _dt.datetime.fromisoformat(str(started).replace("Z", "+00:00"))
    except ValueError:
        return None
    return round((_dt.datetime.now(_dt.timezone.utc) - begin).total_seconds(), 1)


# --------------------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------------------


def command_doctor(work: Path, pdf: Path | None) -> dict[str, Any]:
    backends = irw_extract.discover_backends(pdf)
    report = {
        "skill": SKILL_NAME,
        "version": VERSION,
        "python": sys.version.split()[0],
        "platform": sys.platform,
        "extract_backends": backends["available"],
        "preferred_backend": backends["preferred"],
        "extract_self_test": irw_extract.self_test()["ok"],
        "normalizer_shared": True,
        "budget": {"model_requests": BUDGET_MODEL_REQUESTS, "wall_seconds": BUDGET_WALL_SECONDS},
    }
    try:
        import irw_refs  # type: ignore

        report["refs_module"] = True
        report["refs_self_test"] = irw_refs.self_test()["ok"]
    except Exception as exc:  # pragma: no cover - module may not be present yet
        report["refs_module"] = False
        report["refs_error"] = f"{type(exc).__name__}: {exc}"
    try:
        import irw_validate  # type: ignore

        report["validate_module"] = True
        report["validate_self_test"] = irw_validate.self_test()["ok"]
    except Exception as exc:  # pragma: no cover
        report["validate_module"] = False
        report["validate_error"] = f"{type(exc).__name__}: {exc}"

    if not backends["preferred"]:
        report["remediation"] = (
            "No PDF text backend is available. Provide the platform pdf-text-tool on PATH, "
            "install pypdf, or pass --host-parser <records.jsonl> to `extract`."
        )
    _write_json(Path(work) / "capabilities.json", report)
    return report


# --------------------------------------------------------------------------------------
# init
# --------------------------------------------------------------------------------------


def _discover_pdf(input_dir: Path, case: dict[str, Any]) -> Path | None:
    materials = case.get("materials") if isinstance(case.get("materials"), dict) else {}
    candidates: list[str] = []
    for value in list(materials.values()) + [case.get("paper"), case.get("pdf")]:
        if isinstance(value, str) and value.lower().endswith(".pdf"):
            candidates.append(value)
    for candidate in candidates:
        path = Path(candidate)
        for option in (path, input_dir / path, input_dir / path.name):
            if option.is_file():
                return option
    for pattern in ("*.pdf", "*/*.pdf"):
        for hit in sorted(input_dir.glob(pattern)):
            if hit.is_file():
                return hit
    return None


def command_init(
    case_path: Path | None,
    task_path: Path | None,
    input_dir: Path,
    work: Path,
    output: Path,
) -> dict[str, Any]:
    work = Path(work)
    output = Path(output)
    work.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)

    warnings: list[str] = []
    case: dict[str, Any] = {}
    if case_path and Path(case_path).is_file():
        case = _read_json(Path(case_path), default={}) or {}
        _write_json(work / "case.json", case)
    else:
        warnings.append(
            f"case.json not found at {case_path}; the output_contract is unknown, so "
            "`assemble` can only emit a partial result with an explicit limit."
        )

    task_md = ""
    if task_path and Path(task_path).is_file():
        task_md = Path(task_path).read_text(encoding="utf-8-sig", errors="replace")
        _atomic_write(work / "task.md", task_md)
    else:
        warnings.append(f"task.md not found at {task_path}; audience/style constraints are unknown.")

    pdf = _discover_pdf(Path(input_dir), case)
    if pdf is None:
        warnings.append(
            f"No PDF found under {input_dir}. List the directory, then re-run `extract --pdf <path>`."
        )

    contract = case.get("output_contract") if isinstance(case, dict) else None
    contract_fields = sorted((contract or {}).get("properties", {}).keys()) if isinstance(contract, dict) else []
    required_fields = list((contract or {}).get("required", [])) if isinstance(contract, dict) else []

    state = {
        "skill": SKILL_NAME,
        "version": VERSION,
        "case_id": case.get("case_id"),
        "title": case.get("title"),
        "language": case.get("language"),
        "started_at": _now(),
        "input_dir": str(Path(input_dir)),
        "work": str(work),
        "output": str(output),
        "pdf": str(pdf) if pdf else None,
        "contract_fields": contract_fields,
        "contract_required": required_fields,
        "status": "partial",
        "steps": [],
        "warnings": warnings,
    }
    _save_run_state(work, state)

    budget = {
        "limits": {"model_requests": BUDGET_MODEL_REQUESTS, "wall_seconds": BUDGET_WALL_SECONDS},
        "started_at": state["started_at"],
        "self_reported_model_requests": None,
        "self_reported_note": (
            "Scripts make zero model requests. The number of model requests the agent spent is "
            "recorded by the platform and is NOT knowable from inside the Skill; it stays null "
            "unless the agent records it with `status --requests N`. Do not report it as measured."
        ),
        "stages": [],
    }
    _save_budget(work, budget)
    _append_change(work, "init", "initialised run state", {"pdf": state["pdf"], "warnings": warnings})

    # An honest early partial deliverable: the contract skeleton, immediately editable.
    _write_json(
        output / "result.json",
        {
            "case_id": case.get("case_id"),
            "status": "partial",
            "limits": ["Run initialised; no extraction or writing has happened yet."],
        },
    )
    return {
        "status": "ok" if pdf and contract else "partial",
        "case_id": case.get("case_id"),
        "pdf": str(pdf) if pdf else None,
        "contract_fields": contract_fields,
        "contract_required": required_fields,
        "warnings": warnings,
    }


# --------------------------------------------------------------------------------------
# extract / refs
# --------------------------------------------------------------------------------------


def command_extract(work: Path, pdf: Path | None, host_parser: str | None, force: str) -> dict[str, Any]:
    work = Path(work)
    state = _load_run_state(work)
    target = pdf or (Path(state["pdf"]) if state.get("pdf") else None)
    if target is None:
        report = {
            "status": "unavailable",
            "remediation": "No PDF known. Run `init --input-dir DIR`, or pass `--pdf PATH`.",
        }
    else:
        report = irw_extract.extract(target, work, host_parser=host_parser, force=force)
    state.setdefault("steps", []).append({"step": "extract", "at": _now(), "status": report.get("status")})
    state["status"] = "partial" if report.get("status") != "ok" else state.get("status", "partial")
    _save_run_state(work, state)
    _append_change(
        work,
        "extract",
        f"backend={report.get('backend')} status={report.get('status')}",
        {"pages": report.get("page_count"), "blocks": report.get("block_count")},
    )
    return report


def command_refs(work: Path, ref_section_id: str | None) -> dict[str, Any]:
    work = Path(work)
    try:
        import irw_refs  # type: ignore
    except ImportError as exc:
        return {"status": "unavailable", "error": f"irw_refs is not importable: {exc}"}
    report = irw_refs.parse_references(work, ref_section_id=ref_section_id)
    citations = irw_refs.parse_citations(work)
    report["citations"] = citations
    state = _load_run_state(work)
    state.setdefault("steps", []).append({"step": "refs", "at": _now(), "status": report.get("status")})
    _save_run_state(work, state)
    _append_change(
        work,
        "refs",
        f"references={report.get('count')} citations={citations.get('count')}",
        {"unresolved": citations.get("unresolved")},
    )
    return report


# --------------------------------------------------------------------------------------
# status
# --------------------------------------------------------------------------------------


def command_status(work: Path, requests: int | None = None) -> dict[str, Any]:
    work = Path(work)
    budget = _load_budget(work)
    if requests is not None:
        budget["self_reported_model_requests"] = int(requests)
        _append_change(work, "status", f"agent self-reported {requests} model request(s)")
    elapsed = _elapsed_seconds(work)
    budget["elapsed_seconds"] = elapsed
    over_time = elapsed is not None and elapsed > BUDGET_WALL_SECONDS
    over_requests = (
        budget.get("self_reported_model_requests") is not None
        and budget["self_reported_model_requests"] > BUDGET_MODEL_REQUESTS
    )
    budget["over_budget"] = bool(over_time or over_requests)
    _save_budget(work, budget)

    stages: dict[str, Any] = {}
    for name, filename in (
        ("pages", "pages.jsonl"),
        ("blocks", "blocks.jsonl"),
        ("sections", "sections.json"),
        ("references", "references.jsonl"),
        ("citations", "citations.jsonl"),
        ("claims", "claims.jsonl"),
        ("matrix", "matrix.json"),
        ("gap", "gap.json"),
        ("contributions", "contributions.json"),
        ("answer", "answer.json"),
    ):
        path = work / filename
        if not path.is_file():
            stages[name] = None
        elif filename.endswith(".jsonl"):
            stages[name] = len(_read_jsonl(path))
        else:
            payload = _read_json(path, default={}) or {}
            stages[name] = (
                len(payload.get("sections", [])) if name == "sections" else "present"
            )

    validation = _read_json(work / "validation_report.json", default=None)
    result = {
        "case_id": _load_run_state(work).get("case_id"),
        "elapsed_seconds": elapsed,
        "wall_limit_seconds": BUDGET_WALL_SECONDS,
        "remaining_seconds": None if elapsed is None else round(BUDGET_WALL_SECONDS - elapsed, 1),
        "model_requests": {
            "limit": BUDGET_MODEL_REQUESTS,
            "self_reported": budget.get("self_reported_model_requests"),
            "measured": False,
        },
        "over_budget": budget["over_budget"],
        "advice": (
            "Budget exceeded: write the current partial result now with `assemble` and mark the "
            "limit explicitly, instead of starting new analysis."
            if budget["over_budget"]
            else "Within budget."
        ),
        "stages": stages,
        "validation": None if validation is None else {"ok": validation.get("ok"), "errors": len(validation.get("errors", []))},
    }
    return result


# --------------------------------------------------------------------------------------
# verify
# --------------------------------------------------------------------------------------


def command_verify(work: Path, case_path: Path | None, result_path: Path | None) -> dict[str, Any]:
    work = Path(work)
    try:
        import irw_validate  # type: ignore
    except ImportError as exc:
        return {"ok": False, "errors": [{"code": "VALIDATOR_UNAVAILABLE", "message": str(exc)}]}
    case = _read_json(Path(case_path), default=None) if case_path else _read_json(work / "case.json", default=None)
    if result_path is None:
        # `init` writes an early partial output/result.json on purpose, so a run that dies
        # still leaves a deliverable.  It must not be mistaken for an assembled result, or
        # verification would report the contract as unmet before anyone filled it in.
        # work/result.json is written only by `assemble`, so prefer it - and pass the path
        # even when it does not exist yet, so the placeholder is never picked up.
        assembled = work / "result.json"
        result_path = assembled if assembled.is_file() else (work / "result.assembled.json")
    result = _read_json(Path(result_path), default=None) if result_path else None
    kwargs: dict[str, Any] = {"case": case, "result_path": result_path}
    try:
        report = irw_validate.validate_work(work, **kwargs)
    except TypeError:
        # Older validator signatures take the parsed object instead of a path.
        try:
            report = irw_validate.validate_work(work, case=case, result=result)
        except TypeError:
            report = irw_validate.validate_work(work, case=case)
    state = _load_run_state(work)
    state["status"] = "partial" if not report.get("ok") else state.get("status", "partial")
    state.setdefault("steps", []).append({"step": "verify", "at": _now(), "ok": report.get("ok")})
    _save_run_state(work, state)
    _write_json(
        work / "verification.json",
        {
            "ok": report.get("ok"),
            "errors": report.get("errors", []),
            "warnings": report.get("warnings", []),
            "needs_semantic_review": report.get("needs_semantic_review", []),
            "machine_checks": report.get("machine_checks", {}),
            "checked_at": _now(),
            "validator": f"{SKILL_NAME} {VERSION} irw_validate",
        },
    )
    return report


# --------------------------------------------------------------------------------------
# draft rendering
# --------------------------------------------------------------------------------------


def _citation_marker(ref: dict[str, Any]) -> str:
    authors = ref.get("authors") or []
    surname = ""
    if authors and isinstance(authors[0], str):
        surname = authors[0].split(",")[0].strip().split(" ")[-1]
    year = ref.get("year")
    if surname and year:
        return f"({surname}, {year})"
    if year:
        return f"({ref.get('title', ref.get('ref_id'))}, {year})"
    return f"[{ref.get('ref_id')}]"


def _load_claims(work: Path) -> dict[str, dict[str, Any]]:
    return {c["claim_id"]: c for c in _read_jsonl(work / "claims.jsonl") if c.get("claim_id")}


def _ref_markers(claim: dict[str, Any], refs: dict[str, dict[str, Any]], citations: dict[str, dict[str, Any]]) -> str:
    markers: list[str] = []
    subjects = []
    if claim.get("subject_ref_id"):
        subjects.append(claim["subject_ref_id"])
    for citation_id in claim.get("citations") or []:
        citation = citations.get(citation_id)
        if citation and citation.get("resolved_ref_id"):
            subjects.append(citation["resolved_ref_id"])
    seen: set[str] = set()
    for ref_id in subjects:
        if ref_id in seen:
            continue
        seen.add(ref_id)
        ref = refs.get(ref_id)
        if ref:
            markers.append(_citation_marker(ref))
    return (" " + " ".join(markers)) if markers else ""


def render_draft(work: Path, language: str = "zh") -> dict[str, Any]:
    work = Path(work)
    claims = _load_claims(work)
    refs = {r["ref_id"]: r for r in _read_jsonl(work / "references.jsonl") if r.get("ref_id")}
    citations = {c["citation_id"]: c for c in _read_jsonl(work / "citations.jsonl") if c.get("citation_id")}
    background = _read_json(work / "background.json", default={"paragraphs": []}) or {"paragraphs": []}
    matrix = _read_json(work / "matrix.json", default={"dimensions": [], "groups": []}) or {}
    gap = _read_json(work / "gap.json", default={}) or {}
    contributions = _read_json(work / "contributions.json", default={"contributions": []}) or {}
    uncertainty = _read_json(work / "uncertainty.json", default={"items": []}) or {}

    headings = (
        ("研究背景", "相关工作", "研究空白", "本文贡献")
        if language.startswith("zh")
        else ("Background", "Related Work", "Research Gap", "Contributions")
    )

    lines: list[str] = []
    todos: list[str] = []

    lines.append(f"# {headings[0]} / {headings[1]}")
    lines.append("")
    lines.append(
        "> 本稿由 `intro-related-work` Skill 从结构化证据渲染生成：每段绑定 claim_id，"
        "每个引用标记由 `references.jsonl` 与 `citations.jsonl` 推导，不使用材料外的文献。"
        if language.startswith("zh")
        else "> Rendered by the `intro-related-work` Skill from structured evidence: every paragraph "
        "carries claim ids and every citation marker is derived from the parsed bibliography."
    )
    lines.append("")

    # --- 1. background ---------------------------------------------------------
    lines.append(f"## 1. {headings[0]}")
    lines.append("")
    paragraphs = background.get("paragraphs") or []
    if not paragraphs:
        todos.append("background.json has no paragraphs")
        lines.append("<!-- TODO: write work/background.json -->")
    for paragraph in paragraphs:
        text = str(paragraph.get("text", "")).strip()
        if not text:
            continue
        markers: list[str] = []
        for claim_id in paragraph.get("claim_ids") or []:
            claim = claims.get(claim_id)
            if claim:
                markers.append(_ref_markers(claim, refs, citations))
        lines.append(text + "".join(markers))
        lines.append("")
        if paragraph.get("claim_ids"):
            lines.append(f"<!-- claims: {', '.join(paragraph['claim_ids'])} -->")
            lines.append("")

    # --- 2. related work -------------------------------------------------------
    lines.append(f"## 2. {headings[1]}")
    lines.append("")
    dimensions = matrix.get("dimensions") or []
    if dimensions:
        lines.append("**比较维度**：" if language.startswith("zh") else "**Comparison dimensions**: ")
        for dim in dimensions:
            lines.append(f"- `{dim.get('id')}` {dim.get('name')} — {dim.get('question', '')}")
        lines.append("")
    groups = matrix.get("groups") or []
    if not groups:
        todos.append("matrix.json has no groups")
        lines.append("<!-- TODO: write work/matrix.json -->")
    for group in groups:
        lines.append(f"### {group.get('name')}")
        lines.append("")
        if group.get("route"):
            lines.append(
                f"（技术路线：{group['route']}）" if language.startswith("zh") else f"(route: {group['route']})"
            )
            lines.append("")
        for member in group.get("members") or []:
            ref = refs.get(member.get("ref_id"), {})
            marker = _citation_marker(ref) if ref else f"[{member.get('ref_id')}]"
            dim_bits = []
            for dim in dimensions:
                value = (member.get("dims") or {}).get(dim.get("id"))
                if value:
                    dim_bits.append(f"{dim.get('name')}: {value}")
            lines.append(f"- {marker} {member.get('conclusion', '')}")
            if dim_bits:
                lines.append(f"  - " + "；".join(dim_bits))
            if member.get("applicability"):
                lines.append(f"  - {'适用条件' if language.startswith('zh') else 'applies when'}: {member['applicability']}")
            if member.get("limitation"):
                lines.append(f"  - {'局限' if language.startswith('zh') else 'limitation'}: {member['limitation']}")
            if member.get("claim_ids"):
                lines.append(f"  <!-- claims: {', '.join(member['claim_ids'])} -->")
        if group.get("common_limitation"):
            lines.append("")
            lines.append(
                f"**本组共同局限**：{group['common_limitation']}"
                if language.startswith("zh")
                else f"**Shared limitation**: {group['common_limitation']}"
            )
        lines.append("")

    # --- 3. gap ----------------------------------------------------------------
    lines.append(f"## 3. {headings[2]}")
    lines.append("")
    if not gap.get("gap_statement"):
        todos.append("gap.json has no gap_statement")
        lines.append("<!-- TODO: write work/gap.json -->")
    else:
        lines.append(gap["gap_statement"])
        lines.append("")
        strength = gap.get("strength")
        if strength == "author_judgment":
            lines.append(
                "> 标注：该空白为作者判断，依据不足，未由已引文献的缺口直接推出。"
                if language.startswith("zh")
                else "> Note: this gap is the authors' judgement; it is not derived from the cited literature."
            )
            lines.append("")
        lines.append(
            "**推导链**：" if language.startswith("zh") else "**Derivation chain**:"
        )
        lines.append("")
        for item in gap.get("derivation") or []:
            ref = refs.get(item.get("from_ref_id"), {})
            marker = _citation_marker(ref) if ref else f"[{item.get('from_ref_id')}]"
            lines.append(
                f"- {marker} — claim `{item.get('limitation_claim_id')}`：{item.get('rationale', '')}"
            )
        lines.append("")
        if gap.get("covered_by_our_work"):
            covered = gap["covered_by_our_work"]
            lines.append(
                f"**本文如何填补**：{covered.get('how', '')}"
                if language.startswith("zh")
                else f"**How this work fills it**: {covered.get('how', '')}"
            )
            if covered.get("claim_ids"):
                lines.append(f"<!-- claims: {', '.join(covered['claim_ids'])} -->")
            lines.append("")

    # --- 4. contributions ------------------------------------------------------
    lines.append(f"## 4. {headings[3]}")
    lines.append("")
    items = contributions.get("contributions") or []
    if not items:
        todos.append("contributions.json has no contributions")
        lines.append("<!-- TODO: write work/contributions.json -->")
    for item in items:
        lines.append(f"**{item.get('id')}.** {item.get('text', '')}")
        lines.append("")
        if item.get("scope_note"):
            lines.append(f"  适用范围：{item['scope_note']}" if language.startswith("zh") else f"  Scope: {item['scope_note']}")
        for evidence in item.get("body_evidence") or []:
            quote = str(evidence.get("quote", "")).strip()
            lines.append(
                f"  - 对应证据 `{evidence.get('kind')}` {evidence.get('ref')} "
                f"(p.{evidence.get('page')}, §{evidence.get('section_id')}): \"{quote}\""
                if language.startswith("zh")
                else f"  - evidence `{evidence.get('kind')}` {evidence.get('ref')} "
                f"(p.{evidence.get('page')}, §{evidence.get('section_id')}): \"{quote}\""
            )
        lines.append("")

    # --- uncertainty -----------------------------------------------------------
    unresolved = [c for c in citations.values() if c.get("resolution") != "resolved"]
    items_u = uncertainty.get("items") or []
    if todos or unresolved or items_u:
        lines.append("---")
        lines.append("")
        lines.append("## 待人工确认 / Needs human confirmation")
        lines.append("")
        for todo in todos:
            lines.append(f"- [ ] {todo}")
        for citation in unresolved[:50]:
            lines.append(
                f"- [ ] 引用 `{citation.get('in_text')}` (p.{citation.get('page')}, "
                f"`{citation.get('citation_id')}`) 未能解析到参考文献条目"
            )
        for item in items_u:
            lines.append(f"- [ ] {item.get('description', item)}")
        lines.append("")

    markdown = "\n".join(lines) + "\n"
    return {"markdown": markdown, "todos": todos, "unresolved_citations": len(unresolved)}


def command_draft(work: Path, output: Path, language: str) -> dict[str, Any]:
    work = Path(work)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    state = _load_run_state(work)
    language = language or str(state.get("language") or "zh")

    rendered = render_draft(work, language)
    _atomic_write(work / "draft.md", rendered["markdown"])
    _atomic_write(output / "draft.md", rendered["markdown"])
    _append_change(work, "draft", f"rendered draft.md ({len(rendered['markdown'])} chars)")

    # related-work matrix as md + csv
    matrix = _read_json(work / "matrix.json", default={}) or {}
    dimensions = matrix.get("dimensions") or []
    refs = {r["ref_id"]: r for r in _read_jsonl(work / "references.jsonl") if r.get("ref_id")}
    md: list[str] = ["# 相关工作分组对照矩阵", ""]
    if dimensions:
        header = "| 工作 | " + " | ".join(str(d.get("name")) for d in dimensions) + " | 结论 | 适用条件 | 局限 |"
        md.append(header)
        md.append("|" + "---|" * (len(dimensions) + 5))
    else:
        md.append("| 工作 | 结论 | 适用条件 | 局限 |")
        md.append("|---|---|---|---|")
    csv_lines = ["group,ref_id,citation," + ",".join(str(d.get("id")) for d in dimensions) + ",conclusion,applicability,limitation"]
    for group in matrix.get("groups") or []:
        for member in group.get("members") or []:
            ref = refs.get(member.get("ref_id"), {})
            cells = [str((member.get("dims") or {}).get(d.get("id"), "")) for d in dimensions]
            row = [
                _citation_marker(ref) if ref else str(member.get("ref_id")),
                *cells,
                str(member.get("conclusion", "")),
                str(member.get("applicability", "")),
                str(member.get("limitation", "")),
            ]
            md.append("| " + " | ".join(cell.replace("|", "/") for cell in row) + " |")
            csv_lines.append(
                ",".join(
                    '"' + value.replace('"', '""') + '"'
                    for value in [group.get("name", ""), member.get("ref_id", ""), _citation_marker(ref) if ref else "", *cells,
                                  member.get("conclusion", ""), member.get("applicability", ""), member.get("limitation", "")]
                )
            )
    _atomic_write(output / "related_work_matrix.md", "\n".join(md) + "\n")
    _atomic_write(output / "related_work_matrix.csv", "\n".join(csv_lines) + "\n")

    # citation checklist
    citations = _read_jsonl(work / "citations.jsonl")
    rows = ["citation_id,in_text,style,page,section_id,resolution,resolved_ref_id,metadata_status"]
    for citation in citations:
        ref = refs.get(citation.get("resolved_ref_id") or "", {})
        rows.append(
            ",".join(
                '"' + str(value).replace('"', '""') + '"'
                for value in [
                    citation.get("citation_id", ""),
                    citation.get("in_text", ""),
                    citation.get("style", ""),
                    citation.get("page", ""),
                    citation.get("section_id", ""),
                    citation.get("resolution", ""),
                    citation.get("resolved_ref_id", ""),
                    ref.get("metadata_status", "n/a"),
                ]
            )
        )
    _atomic_write(output / "citation_check.csv", "\n".join(rows) + "\n")

    report = {
        "status": "ok",
        "language": language,
        "draft_chars": len(rendered["markdown"]),
        "todos": rendered["todos"],
        "unresolved_citations": rendered["unresolved_citations"],
        "outputs": ["draft.md", "related_work_matrix.md", "related_work_matrix.csv", "citation_check.csv"],
    }
    _write_json(work / "draft_report.json", report)
    return report


# --------------------------------------------------------------------------------------
# assemble
# --------------------------------------------------------------------------------------


def _render_sources(work: Path) -> list[dict[str, Any]]:
    """Machine-derived provenance: every anchor and citation the draft relies on."""

    claims = _read_jsonl(work / "claims.jsonl")
    refs = {r["ref_id"]: r for r in _read_jsonl(work / "references.jsonl") if r.get("ref_id")}
    citations = {c["citation_id"]: c for c in _read_jsonl(work / "citations.jsonl") if c.get("citation_id")}
    sources: list[dict[str, Any]] = []
    for claim in claims:
        for anchor in claim.get("anchors") or []:
            source = {
                "type": "paper_anchor",
                "claim_id": claim.get("claim_id"),
                "claim_kind": claim.get("kind"),
                "page": anchor.get("page"),
                "block_id": anchor.get("block_id"),
                "quote": anchor.get("quote"),
                "support": claim.get("support"),
            }
            source["ref_id"] = claim.get("subject_ref_id")
            sources.append(source)
        for citation_id in claim.get("citations") or []:
            citation = citations.get(citation_id)
            if not citation:
                continue
            sources.append(
                {
                    "type": "citation",
                    "claim_id": claim.get("claim_id"),
                    "citation_id": citation_id,
                    "in_text": citation.get("in_text"),
                    "page": citation.get("page"),
                    "resolution": citation.get("resolution"),
                    "ref_id": citation.get("resolved_ref_id"),
                    "ref_metadata_status": (refs.get(citation.get("resolved_ref_id") or "", {}) or {}).get(
                        "metadata_status"
                    ),
                }
            )
    return sources


def _auto_contract_values(work: Path, language: str) -> dict[str, Any]:
    refs = _read_jsonl(work / "references.jsonl")
    matrix = _read_json(work / "matrix.json", default={}) or {}
    gap = _read_json(work / "gap.json", default={}) or {}
    contributions = _read_json(work / "contributions.json", default={}) or {}
    background = _read_json(work / "background.json", default={}) or {}
    rendered = render_draft(work, language)["markdown"]

    def _section(markdown: str, index: int) -> str:
        marker = f"## {index}."
        start = markdown.find(marker)
        if start < 0:
            return ""
        nxt = markdown.find("\n## ", start + 1)
        return markdown[start : nxt if nxt > 0 else len(markdown)].strip()

    reference_lines = []
    for ref in refs:
        authors = "; ".join(ref.get("authors") or []) or "[authors missing]"
        year = ref.get("year") or "[year missing]"
        title = ref.get("title") or ref.get("raw") or "[title missing]"
        venue = ref.get("venue") or ref.get("arxiv") or ref.get("doi") or ref.get("url") or ""
        reference_lines.append(f"{ref.get('ref_id')}. {authors} ({year}). {title}. {venue}".strip())

    return {
        "background": _section(rendered, 1) or {"paragraphs": background.get("paragraphs", [])},
        "related_work": _section(rendered, 2) or matrix,
        "gap": _section(rendered, 3) or gap,
        "contributions": [item.get("text") for item in contributions.get("contributions", [])]
        or contributions,
        "references": reference_lines,
        "sources": _render_sources(work),
    }


def command_assemble(work: Path, case_path: Path | None, output: Path, request_success: bool) -> dict[str, Any]:
    work = Path(work)
    output = Path(output)
    output.mkdir(parents=True, exist_ok=True)
    state = _load_run_state(work)
    language = str(state.get("language") or "zh")

    case = _read_json(Path(case_path), default=None) if case_path else _read_json(work / "case.json", default=None)
    contract = (case or {}).get("output_contract") or {}
    properties: dict[str, Any] = contract.get("properties") or {}
    required: list[str] = list(contract.get("required") or [])

    answer = _read_json(work / "answer.json", default={}) or {}
    change_records: list[dict[str, Any]] = []
    limits: list[str] = []

    values: dict[str, Any] = dict(answer)
    auto = _auto_contract_values(work, language)
    for field in properties:
        if field in values and values[field] not in (None, "", [], {}):
            continue
        slot = CONTRACT_ALIASES.get(field.lower())
        if slot and slot in auto and auto[slot] not in (None, "", [], {}):
            values[field] = auto[slot]
            change_records.append(
                {"field": field, "action": "auto_filled", "from": f"work/*:{slot}",
                 "note": "值由结构化证据自动渲染，非模型逐字撰写，可被复核。"}
            )

    missing = [
        field
        for field in required
        if field not in values
        or values[field] is None
        or (isinstance(values[field], str) and not values[field].strip())
        or (isinstance(values[field], (list, dict)) and len(values[field]) == 0)
    ]
    if missing:
        limits.append("output_contract 必需字段未填满：" + ", ".join(missing))

    # Validate the *candidate* result rather than whatever result.json happens to be on
    # disk.  `init` deliberately leaves an early partial result.json there, and checking
    # that placeholder would report the contract as unmet before it has been filled in.
    candidate_path = work / "result.candidate.json"
    _write_json(
        candidate_path,
        {
            "case_id": (case or {}).get("case_id") or state.get("case_id"),
            **values,
        },
    )

    validation = command_verify(work, Path(case_path) if case_path else None, candidate_path)
    if not validation.get("ok"):
        limits.append(
            f"校验未通过：{len(validation.get('errors', []))} 个 error（见 validation_report.json）"
        )

    elapsed = _elapsed_seconds(work)
    budget = _load_budget(work)
    if elapsed is not None and elapsed > BUDGET_WALL_SECONDS:
        limits.append(f"运行超出 {BUDGET_WALL_SECONDS}s 预算（{elapsed}s），结果可能不完整。")

    unresolved = [c for c in _read_jsonl(work / "citations.jsonl") if c.get("resolution") != "resolved"]
    if unresolved:
        limits.append(f"{len(unresolved)} 条正文引用未能解析到参考文献条目。")

    incomplete_refs = [r.get("ref_id") for r in _read_jsonl(work / "references.jsonl") if r.get("metadata_status") != "complete"]
    if incomplete_refs:
        limits.append(f"{len(incomplete_refs)} 条参考文献元数据不完整：{incomplete_refs[:10]}")

    uncertainty = _read_json(work / "uncertainty.json", default={}) or {}
    if not uncertainty.get("items"):
        uncertainty = {
            "items": [],
            "note": (
                "未提供 uncertainty.json。以下不确定性由流水线自动记录，非模型自述。"
            ),
        }
        if limits:
            uncertainty["items"] = [{"description": limit, "origin": "pipeline_check"} for limit in limits]

    status = "success" if request_success and not limits else ("partial" if values else "failed")
    if status == "success" and not limits and not required:
        # No contract at all means we cannot claim a complete deliverable.
        status = "partial"
        limits.append("未发现 output_contract，无法判定交付是否满足契约。")

    result: dict[str, Any] = {
        "case_id": (case or {}).get("case_id") or state.get("case_id"),
        "status": status,
    }
    result.update(values)
    result["sources"] = result.get("sources") or _render_sources(work)
    result["uncertainty"] = uncertainty
    result["change_records"] = change_records + _read_jsonl(work / "changes.jsonl")
    result["verification"] = {
        "ok": validation.get("ok"),
        "errors": validation.get("errors", []),
        "warnings": validation.get("warnings", []),
        "needs_semantic_review": validation.get("needs_semantic_review", []),
        "machine_checks": validation.get("machine_checks", {}),
        "validator": f"{SKILL_NAME} {VERSION}",
    }
    result["limits"] = limits
    result["run"] = {
        "elapsed_seconds": elapsed,
        "wall_limit_seconds": BUDGET_WALL_SECONDS,
        "model_requests": {
            "limit": BUDGET_MODEL_REQUESTS,
            "self_reported": budget.get("self_reported_model_requests"),
            "measured": False,
            "note": "脚本自身不产生模型请求；该值仅当 Agent 显式记录时存在，否则为 null。",
        },
        "backend": (_read_json(work / "extract_report.json", default={}) or {}).get("backend"),
    }

    _write_json(output / "result.json", result)
    _write_json(work / "result.json", result)
    if limits:
        _atomic_write(output / "LIMITS.md", "\n".join(f"- {limit}" for limit in limits) + "\n")

    state["status"] = status
    state.setdefault("steps", []).append({"step": "assemble", "at": _now(), "status": status})
    _save_run_state(work, state)
    _append_change(work, "assemble", f"wrote result.json status={status}", {"limits": limits})

    return {
        "status": status,
        "output": str(output / "result.json"),
        "missing_required": missing,
        "limits": limits,
        "validation_ok": validation.get("ok"),
    }


# --------------------------------------------------------------------------------------
# self-test
# --------------------------------------------------------------------------------------


def self_test() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    results: dict[str, Any] = {}

    for name, module in (("irw_extract", irw_extract),):
        outcome = module.self_test()
        results[name] = {"ok": outcome["ok"], "checks": len(outcome["checks"]), "failed": len(outcome["failed"])}
        checks.append({"name": f"{name} self-test", "ok": outcome["ok"]})

    for name in ("irw_refs", "irw_validate"):
        try:
            module = __import__(name)
            outcome = module.self_test()
            results[name] = {
                "ok": outcome["ok"],
                "checks": len(outcome["checks"]),
                "failed": len(outcome["failed"]),
            }
            checks.append({"name": f"{name} self-test", "ok": outcome["ok"]})
        except Exception as exc:
            results[name] = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            checks.append({"name": f"{name} self-test", "ok": False})

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work, output = root / "work", root / "output"
        host = root / "case.json"
        host.write_text(
            json.dumps(
                {
                    "case_id": "demo-001",
                    "language": "zh",
                    "output_contract": {
                        "type": "object",
                        "properties": {
                            "research_background": {"type": "string"},
                            "related_work": {"type": "string"},
                            "research_gap": {"type": "string"},
                            "contributions": {"type": "array", "items": {"type": "string"}},
                            "evidence": {"type": "array"},
                        },
                        "required": [
                            "research_background",
                            "related_work",
                            "research_gap",
                            "contributions",
                            "evidence",
                        ],
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (root / "input").mkdir()
        (root / "input" / "task.md").write_text("写一篇引言与相关工作。", encoding="utf-8")
        init = command_init(host, root / "input" / "task.md", root / "input", work, output)
        checks.append({"name": "init finds contract fields", "ok": len(init["contract_fields"]) == 5})
        checks.append({"name": "init writes partial result early", "ok": (output / "result.json").is_file()})

        # Minimal structured evidence so assemble has something machine-derived.
        (work / "pages.jsonl").write_text(
            json.dumps({"page": 1, "text": "Recurrent models are slow. We propose attention.", "char_count": 48, "source": "test"}, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        (work / "claims.jsonl").write_text(
            "\n".join(
                json.dumps(row, ensure_ascii=False)
                for row in [
                    {
                        "claim_id": "K01",
                        "kind": "background",
                        "text": "循环模型慢",
                        "subject_ref_id": None,
                        "citations": [],
                        "anchors": [{"page": 1, "block_id": "p0001-b000", "quote": "Recurrent models are slow."}],
                        "support": "direct",
                        "status": "verified",
                    }
                ]
            )
            + "\n",
            encoding="utf-8",
        )
        assembled = command_assemble(work, host, output, request_success=False)
        checks.append({"name": "assemble without answer is not success", "ok": assembled["status"] != "success"})
        checks.append({"name": "assemble reports missing fields", "ok": len(assembled["missing_required"]) >= 1})
        result = _read_json(output / "result.json", default={})
        checks.append({"name": "result carries case_id", "ok": result.get("case_id") == "demo-001"})
        checks.append({"name": "result carries status", "ok": "status" in result})
        checks.append({"name": "result carries sources", "ok": "sources" in result})
        checks.append({"name": "result carries change_records", "ok": "change_records" in result})
        checks.append({"name": "result carries verification", "ok": "verification" in result})
        checks.append({"name": "result carries uncertainty", "ok": "uncertainty" in result})
        checks.append({"name": "result carries limits", "ok": "limits" in result})
        checks.append({"name": "no fabricated benchmark claim", "ok": "score" not in result})

        # Auto-fill from structured evidence.
        (work / "background.json").write_text(
            json.dumps({"paragraphs": [{"text": "循环模型成为长期标准。", "claim_ids": ["K01"]}]}, ensure_ascii=False),
            encoding="utf-8",
        )
        assembled2 = command_assemble(work, host, output, request_success=False)
        result2 = _read_json(output / "result.json", default={})
        checks.append({"name": "auto-filled background present", "ok": bool(result2.get("research_background"))})
        checks.append({"name": "auto-fill recorded", "ok": any(c.get("action") == "auto_filled" for c in result2.get("change_records", []))})
        checks.append({"name": "still partial without full contract", "ok": assembled2["status"] != "success"})

        draft = command_draft(work, output, "zh")
        checks.append({"name": "draft written", "ok": (output / "draft.md").is_file()})
        checks.append({"name": "matrix csv written", "ok": (output / "related_work_matrix.csv").is_file()})
        checks.append({"name": "citation checklist written", "ok": (output / "citation_check.csv").is_file()})
        checks.append({"name": "draft reports todos honestly", "ok": isinstance(draft["todos"], list)})

        status = command_status(work)
        checks.append({"name": "status reports elapsed", "ok": status["elapsed_seconds"] is not None})
        checks.append({"name": "status marks model requests unmeasured", "ok": status["model_requests"]["measured"] is False})
        checks.append({"name": "status lists stages", "ok": "pages" in status["stages"]})

    failed = [item for item in checks if not item["ok"]]
    return {"ok": not failed, "checks": checks, "failed": failed, "modules": results}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="irw.py", description=f"{SKILL_NAME} {VERSION}")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("doctor", help="report usable backends")
    p.add_argument("--work", required=True)
    p.add_argument("--pdf", default=None)

    p = sub.add_parser("init", help="start a run")
    p.add_argument("--case", default=None)
    p.add_argument("--task", default=None)
    p.add_argument("--input-dir", default="/input")
    p.add_argument("--work", required=True)
    p.add_argument("--output", required=True)

    p = sub.add_parser("extract", help="extract page/block/section artefacts")
    p.add_argument("--work", required=True)
    p.add_argument("--pdf", default=None)
    p.add_argument("--host-parser", default=None)
    p.add_argument("--force", default="auto", choices=("auto",) + irw_extract.BACKEND_ORDER)

    p = sub.add_parser("refs", help="parse bibliography and in-text citations")
    p.add_argument("--work", required=True)
    p.add_argument("--ref-section-id", default=None)

    p = sub.add_parser("status", help="show progress and budget")
    p.add_argument("--work", required=True)
    p.add_argument("--requests", type=int, default=None)

    p = sub.add_parser("verify", help="run the fail-closed validator")
    p.add_argument("--work", required=True)
    p.add_argument("--case", default=None)
    p.add_argument("--result", default=None)

    p = sub.add_parser("draft", help="render draft.md and checklists")
    p.add_argument("--work", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--lang", default=None)

    p = sub.add_parser("assemble", help="write output/result.json")
    p.add_argument("--work", required=True)
    p.add_argument("--output", required=True)
    p.add_argument("--case", default=None)
    p.add_argument("--request-success", action="store_true")

    sub.add_parser("self-test", help="run every module self-test")

    args = parser.parse_args(argv)

    if args.command == "doctor":
        payload = command_doctor(Path(args.work), Path(args.pdf) if args.pdf else None)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["preferred_backend"] else 3
    if args.command == "init":
        payload = command_init(
            Path(args.case) if args.case else None,
            Path(args.task) if args.task else None,
            Path(args.input_dir),
            Path(args.work),
            Path(args.output),
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["status"] == "ok" else 3
    if args.command == "extract":
        payload = command_extract(
            Path(args.work), Path(args.pdf) if args.pdf else None, args.host_parser, args.force
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload.get("status") in {"ok", "partial"} else 3
    if args.command == "refs":
        payload = command_refs(Path(args.work), args.ref_section_id)
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload.get("status") in {"ok", "partial"} else 3
    if args.command == "status":
        print(json.dumps(command_status(Path(args.work), args.requests), ensure_ascii=False, indent=2))
        return 0
    if args.command == "verify":
        payload = command_verify(
            Path(args.work), Path(args.case) if args.case else None, Path(args.result) if args.result else None
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload.get("ok") else 2
    if args.command == "draft":
        payload = command_draft(Path(args.work), Path(args.output), args.lang or "")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0
    if args.command == "assemble":
        payload = command_assemble(
            Path(args.work), Path(args.case) if args.case else None, Path(args.output), args.request_success
        )
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        return 0 if payload["status"] in {"success", "partial"} else 2
    if args.command == "self-test":
        outcome = self_test()
        total = len(outcome["checks"])
        print(f"self-test: {total} checks, {len(outcome['failed'])} failed, ok={outcome['ok']}")
        for key, value in outcome["modules"].items():
            print(f"  {key}: {value}")
        for item in outcome["failed"]:
            print(f"  FAIL {item['name']}")
        return 0 if outcome["ok"] else 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

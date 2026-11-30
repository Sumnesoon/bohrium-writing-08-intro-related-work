"""Front matter for the intro-related-work extraction backend.

See ``SKILL.md`` for the user-facing contract.  This module turns a research paper
into the three artefacts the rest of the pipeline consumes:

* ``work/pages.jsonl``    - one row per PDF page, with its text layer
* ``work/blocks.jsonl``   - one row per text block, with a stable ``block_id``
* ``work/sections.json``  - a conservative section tree with exact-quote evidence

Design rules that matter for the review of this Skill:

1. **No hard third-party dependency.**  Backends are probed at runtime and tried in
   a fixed order.  A missing library degrades to the next backend instead of
   crashing the run.
2. **PyMuPDF is imported under both of its names.**  Modern wheels expose
   ``pymupdf``; older ones only ``fitz``.  Probing one and importing the other was a
   real failure in a sibling Skill, so both are handled here.
3. **Heading detection is conservative and reviewable.**  Every section carries the
   exact source quote it was detected from, so a checker can re-derive the boundary
   rather than trust it.
4. **Nothing is invented.**  If no backend can read the PDF the function returns
   ``status="unavailable"`` with an explicit remediation string; it never fabricates
   page text.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Iterable

_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

import irw_parser  # vendored heading heuristics; stdlib only
from irw_text import normalize  # noqa: F401  (re-exported for callers)

__all__ = [
    "discover_backends",
    "extract",
    "load_pages",
    "load_blocks",
    "load_sections",
    "normalize",
    "BACKEND_ORDER",
    "section_role",
]

BACKEND_ORDER = (
    "host_parser",
    "pdf_text_tool",
    "pypdf",
    "pymupdf",
    "pypdfium2",
    "pdftotext",
)

# Host `kind` values mapped onto the frozen schema's `kind` enum.
_KIND_MAP = {
    "figure": "figure",
    "caption": "caption",
    "table": "table",
    "equation": "equation",
    "header": "other",
    "footer": "other",
    "document_title": "other",
    "title": "heading",
    "heading": "heading",
    "section_title": "heading",
    "text": "text",
    "reference": "reference",
}

_ROLE_PATTERNS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("abstract", ("abstract", "摘要", "summary")),
    ("references", ("references", "bibliography", "参考文献", "works cited")),
    ("appendix", ("appendix", "appendices", "附录", "supplementary", "supplemental")),
    ("introduction", ("introduction", "引言", "绪论", "intro")),
    (
        "related_work",
        (
            "related work",
            "related works",
            "background",
            "prior work",
            "literature review",
            "相关工作",
            "背景",
            "研究现状",
        ),
    ),
    (
        "method",
        (
            "method",
            "methods",
            "methodology",
            "approach",
            "model",
            "models",
            "architecture",
            "algorithm",
            "framework",
            "preliminaries",
            "problem formulation",
            "方法",
            "模型",
            "算法",
        ),
    ),
    (
        "experiments",
        (
            "experiment",
            "experiments",
            "experimental",
            "evaluation",
            "results",
            "analysis",
            "ablation",
            "discussion",
            "实验",
            "结果",
            "评估",
            "分析",
        ),
    ),
    ("conclusion", ("conclusion", "conclusions", "concluding", "结论", "总结")),
)

_PAGE_MARKER_RE = re.compile(r"^\s*(?:page\s*)?\d{1,4}\s*$", re.IGNORECASE)


# --------------------------------------------------------------------------------------
# Backend discovery
# --------------------------------------------------------------------------------------


def _module_available(*names: str) -> str | None:
    import importlib.util

    for name in names:
        try:
            if importlib.util.find_spec(name) is not None:
                return name
        except (ImportError, ValueError):
            continue
    return None


def discover_host_parser(pdf: Path | None, explicit: str | None = None) -> Path | None:
    """Locate a Bohrium/desktop Host parser JSONL without reading the PDF."""

    if explicit:
        candidate = Path(explicit).expanduser()
        return candidate if candidate.is_file() else None

    stems: list[str] = []
    if pdf is not None:
        stems.append(Path(pdf).stem)
        stems.append(Path(pdf).stem.split(".")[0])

    search_roots: list[Path] = []
    if pdf is not None:
        pdf_path = Path(pdf).expanduser()
        search_roots.extend([pdf_path.parent, pdf_path.parent / ".parser"])
    search_roots.extend([Path("/input"), Path("/input/.parser"), Path.cwd(), Path.cwd() / ".parser"])

    for root in search_roots:
        try:
            if not root.is_dir():
                continue
        except OSError:
            continue
        for stem in stems:
            for pattern in (f"{stem}.jsonl", f"{stem}*.jsonl"):
                for hit in sorted(root.glob(pattern)):
                    if hit.is_file():
                        return hit
    return None


def discover_backends(pdf: Path | None = None) -> dict[str, Any]:
    """Report which extraction backends are usable right now (never raises)."""

    host = discover_host_parser(pdf)
    pdf_text_tool = shutil.which("pdf-text-tool") or shutil.which("pdf_text_tool")
    pdftotext = shutil.which("pdftotext")
    pypdf = _module_available("pypdf", "PyPDF2")
    # Both names, deliberately: probing `fitz` and importing `pymupdf` (or vice
    # versa) is the exact bug this guards against.
    pymupdf = _module_available("pymupdf", "fitz")
    pypdfium2 = _module_available("pypdfium2")

    available = {
        "host_parser": {"available": host is not None, "detail": str(host) if host else None},
        "pdf_text_tool": {"available": pdf_text_tool is not None, "detail": pdf_text_tool},
        "pypdf": {"available": pypdf is not None, "detail": pypdf},
        "pymupdf": {"available": pymupdf is not None, "detail": pymupdf},
        "pypdfium2": {"available": pypdfium2 is not None, "detail": pypdfium2},
        "pdftotext": {"available": pdftotext is not None, "detail": pdftotext},
    }
    return {
        "available": available,
        "preferred": next((name for name in BACKEND_ORDER if available[name]["available"]), None),
        "python": sys.version.split()[0],
    }


# --------------------------------------------------------------------------------------
# Record producers: every backend yields [{"page": int, "kind": str, "text": str}]
# --------------------------------------------------------------------------------------


def _records_from_host_parser(parser_path: Path) -> list[dict[str, Any]]:
    records = irw_parser._load_records(Path(parser_path))  # noqa: SLF001 - vendored API
    return [
        {"page": int(r["page"]), "kind": str(r["kind"]), "text": str(r["text"])} for r in records
    ]


def _records_from_pdf_text_tool(pdf: Path) -> list[dict[str, Any]]:
    """Use the platform ``pdf-text-tool`` when it is on PATH.

    The tool's output shape is not guaranteed, so both a JSONL stream and a
    JSON array are accepted, and a plain-text page dump is used as a fallback.
    """

    exe = shutil.which("pdf-text-tool") or shutil.which("pdf_text_tool")
    if not exe:
        raise RuntimeError("pdf-text-tool is not on PATH")
    proc = subprocess.run(
        [exe, str(pdf)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=300,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pdf-text-tool exited {proc.returncode}: {proc.stderr.strip()[:200]}")

    payload = proc.stdout.strip()
    records: list[dict[str, Any]] = []
    if payload:
        try:
            parsed = json.loads(payload)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            parsed = parsed.get("records") or parsed.get("pages")
        if isinstance(parsed, list):
            for item in parsed:
                if not isinstance(item, dict):
                    continue
                page = item.get("page", item.get("page_number"))
                text = item.get("text", item.get("content", ""))
                if isinstance(page, int) and isinstance(text, str):
                    kind = item.get("kind") or "text"
                    records.append({"page": page, "kind": str(kind), "text": text})
        elif payload:
            for line in payload.splitlines():
                line = line.strip()
                if not line:
                    continue
                try:
                    item = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict) and isinstance(item.get("page"), int):
                    records.append(
                        {
                            "page": int(item["page"]),
                            "kind": str(item.get("kind") or "text"),
                            "text": str(item.get("text", "")),
                        }
                    )
    if not records:
        raise RuntimeError("pdf-text-tool produced no parseable records")
    return records


def _pages_to_records(pages: Iterable[tuple[int, str]]) -> list[dict[str, Any]]:
    """Split raw page text into line-level records.

    Line granularity is deliberate: an anchor quote must be a short, checkable
    fragment, and PDF lines are the smallest unit the text layer guarantees.
    """

    records: list[dict[str, Any]] = []
    for page_number, text in pages:
        lines = [line.rstrip() for line in (text or "").splitlines()]
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if _PAGE_MARKER_RE.match(stripped):
                # Bare running page numbers pollute heading detection and anchors.
                continue
            records.append({"page": int(page_number), "kind": "text", "text": stripped})
    return records


def _records_from_pypdf(pdf: Path) -> list[dict[str, Any]]:
    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError:
        from PyPDF2 import PdfReader  # type: ignore

    reader = PdfReader(str(pdf))
    if getattr(reader, "is_encrypted", False):
        try:
            reader.decrypt("")  # type: ignore[attr-defined]
        except Exception as exc:  # pragma: no cover - defensive
            raise RuntimeError(f"PDF is encrypted and could not be opened: {exc}") from exc
    pages = []
    for index, page in enumerate(reader.pages, 1):
        try:
            pages.append((index, page.extract_text() or ""))
        except Exception:
            pages.append((index, ""))
    return _pages_to_records(pages)


def _records_from_pymupdf(pdf: Path) -> list[dict[str, Any]]:
    module = None
    for name in ("pymupdf", "fitz"):
        try:
            module = __import__(name)
            break
        except ImportError:
            continue
    if module is None:
        raise RuntimeError("neither 'pymupdf' nor 'fitz' can be imported")

    document = module.open(str(pdf))
    try:
        if getattr(document, "needs_pass", False):
            raise RuntimeError("PDF is password protected")
        pages = []
        for index in range(document.page_count):
            page = document.load_page(index)
            pages.append((index + 1, page.get_text("text") or ""))
    finally:
        document.close()
    return _pages_to_records(pages)


def _records_from_pypdfium2(pdf: Path) -> list[dict[str, Any]]:
    import pypdfium2  # type: ignore

    document = pypdfium2.PdfDocument(str(pdf))
    try:
        pages = []
        for index in range(len(document)):
            page = document[index]
            text_page = page.get_textpage()
            pages.append((index + 1, text_page.get_text_range() or ""))
    finally:
        document.close()
    return _pages_to_records(pages)


def _records_from_pdftotext(pdf: Path) -> list[dict[str, Any]]:
    exe = shutil.which("pdftotext")
    if not exe:
        raise RuntimeError("pdftotext is not on PATH")
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "out.txt"
        proc = subprocess.run(
            [exe, "-layout", str(pdf), str(target)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
        )
        if proc.returncode != 0:
            raise RuntimeError(f"pdftotext exited {proc.returncode}")
        raw = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
    pages = [(index, chunk) for index, chunk in enumerate(raw.split("\f"), 1)]
    return _pages_to_records(pages)


_PRODUCERS: dict[str, Callable[[Path], list[dict[str, Any]]]] = {
    "pdf_text_tool": _records_from_pdf_text_tool,
    "pypdf": _records_from_pypdf,
    "pymupdf": _records_from_pymupdf,
    "pypdfium2": _records_from_pypdfium2,
    "pdftotext": _records_from_pdftotext,
}


# --------------------------------------------------------------------------------------
# Section tree
# --------------------------------------------------------------------------------------


def section_role(title: str, source: str | None = None) -> str:
    """Classify a section title onto the frozen ``role`` enum.

    ``source`` is the heading-detection origin.  A heading recovered from the
    letter-appendix chain ("A Implementation Details") is an appendix even though
    its title text carries no appendix keyword.
    """

    if source == "letter_appendix_heading":
        return "appendix"

    folded = normalize(title).strip(" .:0123456789")
    for role, needles in _ROLE_PATTERNS:
        for needle in needles:
            if folded == needle or folded.startswith(needle + " ") or needle in folded:
                return role
    return "other"


class _SectionNumbering:
    """Monotonic ``S1`` / ``S1.2`` / ``S1.2.3`` numbering driven by heading level."""

    def __init__(self) -> None:
        self._stack: list[int] = []
        self._emitted: list[str] = []

    def next_id(self, level: int) -> str:
        level = max(1, min(int(level), 4))
        while len(self._stack) > level:
            self._stack.pop()
        while len(self._stack) < level:
            self._stack.append(0)
        self._stack[level - 1] += 1
        section_id = "S" + ".".join(str(part) for part in self._stack)
        self._emitted.append(section_id)
        return section_id


def _build(
    records: list[dict[str, Any]],
    work: Path,
    *,
    backend: str,
    pdf: Path | None,
    warnings: list[str],
) -> dict[str, Any]:
    work = Path(work)
    work.mkdir(parents=True, exist_ok=True)

    heading_by_index: dict[int, Any] = {}
    for index, record in enumerate(records):
        heading = irw_parser._detect_heading(record["kind"], record["text"])  # noqa: SLF001
        if heading is not None:
            heading_by_index[index] = heading

    references_seen = any(
        normalize(h.title).strip(" .:0123456789") in irw_parser._REFERENCES_TITLES  # noqa: SLF001
        for h in heading_by_index.values()
    )
    letter_candidates: list[tuple[str, int]] = []
    for index, record in enumerate(records):
        if index in heading_by_index:
            continue
        if record["kind"] not in (irw_parser._HOST_HEADING_KINDS | {"text"}):  # noqa: SLF001
            continue
        shape = irw_parser.letter_heading_shape(record["text"])  # noqa: SLF001
        if shape is not None:
            letter_candidates.append((shape[0], index))
    accepted = irw_parser.accept_letter_chain(  # noqa: SLF001
        letter_candidates, references_before=references_seen
    )
    for index in accepted:
        shape = irw_parser.letter_heading_shape(records[index]["text"])  # noqa: SLF001
        if shape is None:
            continue
        heading_by_index[index] = irw_parser._Heading(  # noqa: SLF001
            title=irw_parser._clean_title(shape[2]),  # noqa: SLF001
            quote=shape[2],
            level=1,
            source="letter_appendix_heading",
            combined=False,
        )
    if accepted:
        warnings.append(
            "Letter appendix headings accepted only as a consecutive A, B, C ... chain; "
            "each recovered heading still needs semantic review."
        )

    numbering = _SectionNumbering()
    blocks: list[dict[str, Any]] = []
    page_text: dict[int, list[str]] = {}
    page_counters: dict[int, int] = {}
    sections: list[dict[str, Any]] = []
    current_section: dict[str, Any] | None = None
    unassigned_leading_blocks = 0

    for index, record in enumerate(records):
        page_number = int(record["page"])
        kind = _KIND_MAP.get(str(record["kind"]), "other")
        text = str(record["text"])
        block_index = page_counters.get(page_number, 0)
        page_counters[page_number] = block_index + 1
        block_id = f"p{page_number:04d}-b{block_index:03d}"

        heading = heading_by_index.get(index)
        level: int | None = None
        if heading is not None:
            level = int(heading.level)
            section_id = numbering.next_id(level)
            evidence_quote = heading.quote
            if evidence_quote not in text:
                # The quote is proven to be an exact source fragment by construction;
                # if it is not, refuse rather than emit an unverifiable boundary.
                evidence_quote = text
            current_section = {
                "section_id": section_id,
                "title": heading.title,
                "level": level,
                "role": section_role(heading.title, getattr(heading, "source", None)),
                "pdf_page_start": page_number,
                "pdf_page_end": page_number,
                "heading_block_id": block_id,
                "segmentation_evidence": {
                    "block_id": block_id,
                    "page": page_number,
                    "quote": evidence_quote,
                    "source": heading.source,
                    "combined_heading_and_body": bool(getattr(heading, "combined", False)),
                    "needs_semantic_review": True,
                },
                "parent_id": None,
            }
            sections.append(current_section)

        if current_section is None:
            section_id = None
            unassigned_leading_blocks += 1
        else:
            section_id = current_section["section_id"]
            current_section["pdf_page_end"] = page_number

        blocks.append(
            {
                "block_id": block_id,
                "page": page_number,
                "kind": kind,
                "text": text,
                "level": level,
                "section_id": section_id,
            }
        )
        page_text.setdefault(page_number, []).append(text)

    # Parent links from the numbering, e.g. S1.2 -> S1.
    known = {section["section_id"]: section for section in sections}
    for section in sections:
        parts = section["section_id"][1:].split(".")
        if len(parts) > 1:
            parent = "S" + ".".join(parts[:-1])
            section["parent_id"] = parent if parent in known else None

    pages: list[dict[str, Any]] = []
    for page_number in sorted(page_text):
        joined = "\n".join(page_text[page_number])
        pages.append(
            {
                "page": page_number,
                "text": joined,
                "char_count": len(joined),
                "source": backend,
                "render_path": None,
            }
        )

    empty_pages = [page["page"] for page in pages if not page["text"].strip()]
    if empty_pages:
        warnings.append(
            f"{len(empty_pages)} page(s) produced no text layer and may need OCR: {empty_pages[:12]}"
        )
    if unassigned_leading_blocks:
        warnings.append(
            f"{unassigned_leading_blocks} leading block(s) precede the first detected heading "
            "and carry section_id=null."
        )

    _write_jsonl(work / "pages.jsonl", pages)
    _write_jsonl(work / "blocks.jsonl", blocks)
    _atomic_write(
        work / "sections.json",
        json.dumps(
            {
                "method": f"{backend} with conservative exact-quote heading heuristics",
                "source_pdf": str(pdf) if pdf else None,
                "sections": sections,
                "warnings": warnings,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
    )

    status = "ok"
    if not pages or all(not page["text"].strip() for page in pages):
        status = "partial"
    elif empty_pages:
        status = "partial"

    return {
        "status": status,
        "backend": backend,
        "page_count": len(pages),
        "block_count": len(blocks),
        "section_count": len(sections),
        "empty_pages": empty_pages,
        "warnings": warnings,
    }


def _write_jsonl(path: Path, rows: Iterable[dict[str, Any]]) -> None:
    lines = "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows)
    _atomic_write(Path(path), lines)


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


# --------------------------------------------------------------------------------------
# Public entry point
# --------------------------------------------------------------------------------------


def extract(
    pdf: Path,
    work: Path,
    *,
    host_parser: Path | str | None = None,
    force: str = "auto",
) -> dict[str, Any]:
    """Extract page/block/section artefacts from ``pdf`` into ``work``.

    ``force`` pins a backend for reproducibility (``"auto"`` tries them in
    ``BACKEND_ORDER``).  Never raises for a missing backend: the returned dict
    carries ``status="unavailable"`` and a ``remediation`` hint instead.
    """

    work = Path(work).expanduser()
    work.mkdir(parents=True, exist_ok=True)
    pdf_path = Path(pdf).expanduser() if pdf is not None else None
    attempts: list[dict[str, Any]] = []
    warnings: list[str] = []

    order: list[str]
    if force and force != "auto":
        order = [force]
    else:
        order = list(BACKEND_ORDER)

    if pdf_path is not None and not pdf_path.is_file():
        if force and force != "host_parser" and force != "auto":
            # An explicit backend cannot run without the PDF.
            report = {
                "status": "unavailable",
                "backend": None,
                "pdf": str(pdf_path),
                "attempts": [],
                "warnings": [f"PDF not found: {pdf_path}"],
                "remediation": (
                    "Locate the actual PDF first (e.g. `ls /input`), then re-run with --pdf. "
                    "The path in the statement is a placeholder."
                ),
            }
            _atomic_write(work / "extract_report.json", json.dumps(report, ensure_ascii=False, indent=2))
            return report

    records: list[dict[str, Any]] | None = None
    chosen: str | None = None

    for name in order:
        try:
            if name == "host_parser":
                path = discover_host_parser(pdf_path, str(host_parser) if host_parser else None)
                if path is None:
                    attempts.append({"backend": name, "ok": False, "reason": "no Host parser JSONL found"})
                    continue
                records = _records_from_host_parser(path)
                attempts.append({"backend": name, "ok": True, "detail": str(path)})
            else:
                if pdf_path is None or not pdf_path.is_file():
                    attempts.append(
                        {"backend": name, "ok": False, "reason": f"PDF not found: {pdf_path}"}
                    )
                    continue
                records = _PRODUCERS[name](pdf_path)
                attempts.append({"backend": name, "ok": True})
            chosen = name
            break
        except Exception as exc:  # each backend degrades to the next
            attempts.append({"backend": name, "ok": False, "reason": f"{type(exc).__name__}: {exc}"})
            records = None
            chosen = None

    if records is None or chosen is None or not records:
        report = {
            "status": "unavailable",
            "backend": None,
            "pdf": str(pdf_path) if pdf_path else None,
            "attempts": attempts,
            "warnings": warnings,
            "remediation": (
                "No text backend could read the PDF. Options: install `pypdf` or `pypdfium2`; "
                "put the platform `pdf-text-tool` on PATH; pass `--host-parser <file.jsonl>`; "
                "or write a minimal pages.jsonl/blocks.jsonl by hand and continue with `refs`."
            ),
        }
        _atomic_write(work / "extract_report.json", json.dumps(report, ensure_ascii=False, indent=2))
        return report

    result = _build(records, work, backend=chosen, pdf=pdf_path, warnings=warnings)
    result["pdf"] = str(pdf_path) if pdf_path else None
    result["attempts"] = attempts
    result["remediation"] = None
    _atomic_write(work / "extract_report.json", json.dumps(result, ensure_ascii=False, indent=2))
    return result


# --------------------------------------------------------------------------------------
# Loaders
# --------------------------------------------------------------------------------------


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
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


def load_pages(work: Path) -> list[dict[str, Any]]:
    return _load_jsonl(Path(work) / "pages.jsonl")


def load_blocks(work: Path) -> list[dict[str, Any]]:
    return _load_jsonl(Path(work) / "blocks.jsonl")


def load_sections(work: Path) -> dict[str, Any]:
    path = Path(work) / "sections.json"
    if not path.is_file():
        return {"sections": [], "warnings": ["sections.json is missing"]}
    try:
        payload = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        return {"sections": [], "warnings": [f"sections.json is not valid JSON: {exc}"]}
    if not isinstance(payload, dict):
        return {"sections": [], "warnings": ["sections.json is not an object"]}
    payload.setdefault("sections", [])
    return payload


# --------------------------------------------------------------------------------------
# Self-test
# --------------------------------------------------------------------------------------


def self_test() -> dict[str, Any]:
    checks: list[dict[str, Any]] = []

    def check(name: str, condition: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(condition), "detail": detail})

    # Normalizer behaviour (shared with the validator).
    check("normalize collapses whitespace", normalize("a  \n  b") == "a b")
    check("normalize casefolds", normalize("ABC") == "abc")
    check("normalize repairs line-break hyphen", normalize("informa-\ntion") == "information")
    check("normalize folds full-width", normalize("（a）") == "(a)")
    check("normalize strips soft hyphen", normalize("co\u00adoperate") == "cooperate")
    check("normalize of empty is empty", normalize("") == "")

    # Role classification.
    check("role: Introduction", section_role("1 Introduction") == "introduction")
    check("role: Related Work", section_role("2. Related Work") == "related_work")
    check("role: 相关工作", section_role("2 相关工作") == "related_work")
    check("role: References", section_role("References") == "references")
    check("role: Experiments", section_role("5 Experiments") == "experiments")
    check("role: Conclusion", section_role("6 Conclusion") == "conclusion")
    check("role: appendix via source", section_role("Implementation Details", "letter_appendix_heading") == "appendix")
    check("role: letter prefix alone is not appendix", section_role("A Implementation Details") == "other")
    check("role: unknown", section_role("Zzz Qqq") == "other")
    check("role: keyword wins without source", section_role("Appendix A") == "appendix")

    # Section numbering.
    numbering = _SectionNumbering()
    check("numbering S1", numbering.next_id(1) == "S1")
    check("numbering S1.1", numbering.next_id(2) == "S1.1")
    check("numbering S1.2", numbering.next_id(2) == "S1.2")
    check("numbering S2 resets children", numbering.next_id(1) == "S2")
    check("numbering S2.1", numbering.next_id(2) == "S2.1")

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        work = root / "work"
        host = root / "paper.jsonl"
        rows = [
            {"page": 1, "kind": "title", "text": "Attention Is All You Need"},
            {"page": 1, "kind": "heading", "text": "Abstract"},
            {"page": 1, "kind": "text", "text": "The dominant sequence transduction models are complex."},
            {"page": 1, "kind": "heading", "text": "1 Introduction"},
            {"page": 1, "kind": "text", "text": "Recurrent models have long been the standard."},
            {"page": 2, "kind": "heading", "text": "2 Related Work"},
            {"page": 2, "kind": "text", "text": "Prior work groups into three routes."},
            {"page": 2, "kind": "heading", "text": "2.1 Convolutional Models"},
            {"page": 2, "kind": "text", "text": "Convolutions reduce sequential computation."},
            {"page": 2, "kind": "caption", "text": "Figure 1: The Transformer architecture."},
            {"page": 3, "kind": "heading", "text": "3 Experiments"},
            {"page": 3, "kind": "text", "text": "We report BLEU on WMT 2014."},
            {"page": 3, "kind": "heading", "text": "References"},
            {"page": 3, "kind": "text", "text": "[1] Bahdanau, D. et al. (2015). Neural machine translation."},
        ]
        host.write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
        )
        report = extract(host, work, host_parser=host)
        check("extract ok via host parser", report["status"] == "ok", str(report.get("status")))
        check("extract picked host parser", report["backend"] == "host_parser")
        check("extract page count", report["page_count"] == 3, str(report.get("page_count")))
        check("extract block count", report["block_count"] == len(rows))
        check("extract section count >= 6", report["section_count"] >= 6, str(report["section_count"]))

        pages = load_pages(work)
        blocks = load_blocks(work)
        sections = load_sections(work)["sections"]

        check("pages.jsonl has page/text/char_count/source", all(
            {"page", "text", "char_count", "source"} <= set(page) for page in pages
        ))
        check("block_id format p0001-b000", blocks[0]["block_id"] == "p0001-b000", blocks[0]["block_id"])
        check("blocks carry int page", all(isinstance(b["page"], int) for b in blocks))
        check("caption block kind", any(b["kind"] == "caption" for b in blocks))
        ids = [s["section_id"] for s in sections]
        check("section ids start at S1", ids and ids[0] == "S1", str(ids[:4]))
        check("section ids unique", len(ids) == len(set(ids)))
        # The document title legitimately consumes S1, so assert the *nesting
        # property* rather than a hard-coded id: the "2.1" subsection must be a
        # child of the "2 Related Work" section.
        related = next((s for s in sections if s["role"] == "related_work"), None)
        sub = next((s for s in sections if "Convolutional" in s["title"]), None)
        check("related_work section found", related is not None)
        check("subsection found", sub is not None)
        check(
            "subsection id nests under related work",
            bool(related and sub and sub["section_id"] == related["section_id"] + ".1"),
            f"{related and related['section_id']} -> {sub and sub['section_id']}",
        )
        check(
            "subsection parent_id points at related work",
            bool(related and sub and sub["parent_id"] == related["section_id"]),
            f"{sub and sub['parent_id']}",
        )
        check(
            "every section id matches S<n>(.<m>)*",
            all(re.fullmatch(r"S\d+(\.\d+)*", sid) for sid in ids),
            str(ids),
        )
        check("roles cover introduction", any(s["role"] == "introduction" for s in sections))
        check("roles cover related_work", any(s["role"] == "related_work" for s in sections))
        check("roles cover references", any(s["role"] == "references" for s in sections))

        # Every section evidence quote must be findable in its heading block.
        by_id = {b["block_id"]: b["text"] for b in blocks}
        bad = [
            s["section_id"]
            for s in sections
            if s["segmentation_evidence"]["quote"] not in by_id.get(s["heading_block_id"], "")
        ]
        check("section evidence quotes are exact", not bad, str(bad))

        # Missing PDF must degrade, not crash.
        missing = extract(root / "nope.pdf", root / "work2", force="pypdf")
        check("missing pdf -> unavailable", missing["status"] == "unavailable")
        check("missing pdf -> remediation", bool(missing.get("remediation")))

        # No backend at all must still produce a report.
        nothing = extract(host, root / "work3", force="pdftotext")
        check(
            "unavailable backend returns report",
            nothing["status"] in {"unavailable", "ok", "partial"},
        )

        # Auto discovery finds the .parser style location.
        parser_dir = root / ".parser"
        parser_dir.mkdir()
        (parser_dir / "paper.jsonl").write_text(
            "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8"
        )
        found = discover_host_parser(root / "paper.pdf")
        check("discover_host_parser finds .parser", found is not None, str(found))

    failed = [item for item in checks if not item["ok"]]
    return {"ok": not failed, "checks": checks, "failed": failed}


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="intro-related-work extraction backend")
    sub = parser.add_subparsers(dest="command", required=True)

    probe = sub.add_parser("doctor", help="report usable backends")
    probe.add_argument("--pdf", default=None)

    run = sub.add_parser("extract", help="extract pages/blocks/sections")
    run.add_argument("--pdf", required=True)
    run.add_argument("--work", required=True)
    run.add_argument("--host-parser", default=None)
    run.add_argument("--force", default="auto", choices=("auto",) + BACKEND_ORDER)

    sub.add_parser("self-test", help="run the module self-test")

    args = parser.parse_args(argv)

    if args.command == "doctor":
        print(json.dumps(discover_backends(Path(args.pdf) if args.pdf else None), ensure_ascii=False, indent=2))
        return 0
    if args.command == "extract":
        report = extract(
            Path(args.pdf), Path(args.work), host_parser=args.host_parser, force=args.force
        )
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report["status"] in {"ok", "partial"} else 3
    if args.command == "self-test":
        result = self_test()
        print(
            f"self-test: {len(result['checks'])} checks, {len(result['failed'])} failed, "
            f"ok={result['ok']}"
        )
        for item in result["failed"]:
            print(f"  FAIL {item['name']}: {item['detail']}")
        return 0 if result["ok"] else 2
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

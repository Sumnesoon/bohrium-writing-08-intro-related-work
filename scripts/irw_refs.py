#!/usr/bin/env python3
"""irw_refs.py -- bibliography + in-text citation parser for the intro-related-work Skill.

Reads the extraction artifacts produced by ``irw_extract.py`` (``pages.jsonl``,
``blocks.jsonl``, ``sections.json``) and writes inside ``--work``:

* ``references.jsonl`` -- one record per bibliography entry (spec 2.4);
* ``citations.jsonl``  -- one record per in-text citation occurrence (spec 2.5);
* ``refs_report.json`` -- coverage counters for both steps (merged, so neither
  step clobbers the section written by the other).

Contract: ``work/INTERFACES.md`` sections 2.1, 2.2, 2.4, 2.5 and 3.2.
Standard library only: no third-party imports, no network, no model calls, no
hard-coded paths, atomic writes (``os.replace``) with UTF-8 everywhere.

Public API::

    parse_references(work, *, ref_section_id=None) -> dict
    parse_citations(work) -> dict
    load_references(work) -> list[dict]
    load_citations(work) -> list[dict]
    normalize_key(text) -> str
    build_author_year_index(refs) -> dict

CLI::

    python irw_refs.py refs --work DIR [--section-id S9]
    python irw_refs.py cites --work DIR
    python irw_refs.py self-test          # alias: python irw_refs.py --self-test
"""

from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = ("parse_references", "parse_citations", "load_references", "load_citations",
           "normalize_key", "build_author_year_index", "self_test", "main")

MODULE_VERSION = "1.0.0"
REFERENCES_FILE, CITATIONS_FILE, REPORT_FILE = "references.jsonl", "citations.jsonl", "refs_report.json"

# --------------------------------------------------------------------------- constants
_NUM_MARKER_RE = re.compile(r"^\s*(?:\[(\d{1,3})\]|(\d{1,3})\s*[.)]\s+(?=\S))")
_REF_HEADING_RE = re.compile(r"^\s*(?:\d+(?:\.\d+)*\.?\s*)?(?:references?|bibliography|works\s+cited|literature\s+cited|参考文献|引用文献)\s*:?\s*$", re.IGNORECASE)
_AUTHOR_START_RE = re.compile(r"^[A-Z][\w\u00C0-\u024F'\u2019\-]*(?:\s+[A-Z][a-z\u00C0-\u024F'\u2019\-]+)?\s*(?:,\s*(?:[A-Z]\.|[A-Z][a-z\u00C0-\u024F])|\s+et\s+al\b|\s+(?:and|&)\s+[A-Z]|\s*\.\s)")
_CJK_AUTHOR_START_RE = re.compile(r"^[\u4e00-\u9fff]{2,4}(?:[,，、]\s*[\u4e00-\u9fff]{1,4})?\s*[.．]?\s*[(（]?(?:19|20)\d{2}")
_YEAR_PAREN_RE = re.compile(r"[(（\[]\s*((?:19|20)\d{2})[a-z]?\s*[)）\]]")
_YEAR_BARE_RE = re.compile(r"(?<![\d])((?:19|20)\d{2})(?![\d])")
_DOI_RE = re.compile(r"10\.\d{4,9}/[^\s,;\"'<>]+")
_ARXIV_RE = re.compile(r"(?:arxiv[:\s]*|arxiv\.org/abs/)(\d{4}\.\d{4,5}(?:v\d+)?)", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s,;\"'<>]+", re.IGNORECASE)
_INITIALS_RE = re.compile(r"^(?:[A-Z]\.)(?:\s*[A-Z]\.)*$")
_LATEX_CITE_RE = re.compile(r"\\(?:cite|citep|citet|citealp|citealt|citeauthor|citeyear|Cite|Citep|Citet)\*?(?:\[[^\]]*\]){0,2}\{([^{}]*)\}")
_NUMERIC_RE = re.compile(r"\[(\d{1,3}(?:\s*[,;，、]\s*\d{1,3}|\s*[-\u2013\u2014]\s*\d{1,3})*)\]")
_PAREN_GROUP_RE = re.compile(r"[(（]([^()（）]{1,200})[)）]")
_AY_GROUP_PART_RE = re.compile(r"^(?P<name>[A-Z][A-Za-z\u00C0-\u024F'\u2019\-]+)(?:\s+et\s+al\.?|\s*(?:&|and)\s*[A-Z][A-Za-z\u00C0-\u024F'\u2019\-]+)?\s*,?\s*(?P<year>(?:19|20)\d{2})[a-z]?$")
_NARRATIVE_AY_RE = re.compile(r"(?<![\w\u2019'\-])(?P<name>[A-Z][A-Za-z\u00C0-\u024F'\u2019\-]+)(?:\s+et\s+al\.?|\s*(?:&|and)\s*(?!\() [A-Z][A-Za-z\u00C0-\u024F'\u2019\-]+)?\s*[(（](?P<year>(?:19|20)\d{2})[a-z]?[)）]")
_SENTENCE_BOUNDARY_RE = re.compile(r"[.!?。！？]+")
_ABBREV_TAIL_RE = re.compile(r"([A-Za-z]+)$")
_NAME_STOPWORDS = frozenset({"et", "al", "and", "eds", "ed", "editors", "jr", "sr", "ii", "iii", "iv", "phd", "md", "prof", "dr", "mr", "ms", "mrs", "others", "et al"})
_SENTENCE_ABBREVIATIONS = frozenset({"al", "e", "i", "eg", "ie", "fig", "figs", "eq", "eqs", "no", "nos", "vs", "dr", "mr", "ms", "mrs", "prof", "inc", "ltd", "etc", "vol", "pp", "sec", "ref", "refs", "ch", "tab", "approx", "cf", "ca"})
_TERMINAL_CHARS = (".", "?", "!", "。", "？", "！", ")", "]", "}", "）", "】")
#: the four "core" field groups; ``venue`` stands for the venue/doi/arxiv/url group
_CORE_FIELDS: Tuple[str, ...] = ("authors", "year", "title", "venue")


# --------------------------------------------------------------------------- generic helpers
def normalize_key(text: str) -> str:
    """Lowercase and keep alphanumeric characters only (punctuation/space dropped)."""
    if text is None:
        return ""
    return "".join(ch for ch in str(text).lower() if ch.isalnum())


def _normalize_ws(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _surname(author: str) -> str:
    """Best-effort surname: text before the first comma, else the last token."""
    value = _normalize_ws(author)
    if not value:
        return ""
    value = re.sub(r"\s+et\s+al\.?$", "", value, flags=re.IGNORECASE)
    if "," in value:
        return value.split(",", 1)[0].strip()
    tokens = value.split()
    return tokens[-1].strip(" .") if tokens else value


def _clean_field(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    return _normalize_ws(value).strip(" \t.,;:()[]{}") or None


def _atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` atomically via a sibling temp file + ``os.replace``."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp_name)
        raise


def _write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    _atomic_write_text(Path(path), "".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows))


def _write_json(path: Path, obj: dict) -> None:
    _atomic_write_text(Path(path), json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def _load_jsonl(path: Path) -> List[dict]:
    """Tolerant JSONL reader: malformed lines and non-objects are skipped."""
    rows: List[dict] = []
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return rows
    for line in text.splitlines():
        line = line.strip()
        if line:
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(obj, dict):
                rows.append(obj)
    return rows


def _load_json(path: Path, default: Any = None) -> Any:
    try:
        with Path(path).open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return default


def _load_pages(work: Path) -> List[dict]:
    return _load_jsonl(Path(work) / "pages.jsonl")


def _load_blocks(work: Path) -> List[dict]:
    return _load_jsonl(Path(work) / "blocks.jsonl")


def _load_sections(work: Path) -> List[dict]:
    data = _load_json(Path(work) / "sections.json", default=None)
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict) and isinstance(data.get("sections"), list):
        return [item for item in data["sections"] if isinstance(item, dict)]
    return []


def load_references(work: Path) -> List[dict]:
    """Load ``references.jsonl`` sorted by ``index`` (bad rows tolerated)."""
    rows = [row for row in _load_jsonl(Path(work) / REFERENCES_FILE) if row.get("ref_id")]
    rows.sort(key=lambda row: (row.get("index") if isinstance(row.get("index"), int) else 10 ** 6, str(row.get("ref_id") or "")))
    return rows


def load_citations(work: Path) -> List[dict]:
    """Load ``citations.jsonl`` ordered by ``citation_id`` (bad rows tolerated)."""
    rows = [row for row in _load_jsonl(Path(work) / CITATIONS_FILE) if row.get("citation_id")]
    rows.sort(key=lambda row: str(row.get("citation_id") or ""))
    return rows


def build_author_year_index(refs: List[dict]) -> Dict[Tuple[str, int], List[str]]:
    """Index refs by ``(normalized first-author surname, year)`` -> sorted ref_ids.

    A bucket with more than one id is exactly an ambiguous author-year key.
    """
    index: Dict[Tuple[str, int], List[str]] = {}
    for ref in refs or []:
        if not isinstance(ref, dict):
            continue
        ref_id, year, authors = ref.get("ref_id"), ref.get("year"), ref.get("authors") or []
        if not ref_id or not isinstance(year, int) or not authors:
            continue
        surname = normalize_key(_surname(str(authors[0])))
        if surname:
            bucket = index.setdefault((surname, year), [])
            if ref_id not in bucket:
                bucket.append(ref_id)
    for bucket in index.values():
        bucket.sort()
    return index


# --------------------------------------------------------------------------- reference-list localisation
def _is_valid_block(block: dict) -> bool:
    return (isinstance(block, dict) and isinstance(block.get("page"), int)
            and isinstance(block.get("block_id"), str) and bool(block.get("block_id")))


def _is_ref_heading_block(block: dict) -> bool:
    return block.get("kind") == "heading" and bool(_REF_HEADING_RE.match(_normalize_ws(block.get("text") or "")))


def _detect_reference_blocks(pages: List[dict], blocks: List[dict], sections: List[dict],
                             ref_section_id: Optional[str] = None) -> Tuple[List[dict], Optional[str], List[str]]:
    """Locate bibliography blocks.

    Strategy order (spec 3.2 + brief): explicit ``ref_section_id`` ->
    section with ``role == "references"`` -> blocks with ``kind == "reference"``
    -> heading scan (block, then page text) -> density-based tail fallback.
    """
    warnings: List[str] = []
    clean = [block for block in (blocks or []) if _is_valid_block(block)]
    skipped = len(blocks or []) - len(clean)
    if skipped:
        warnings.append("skipped %d block(s) with missing/invalid block_id or page" % skipped)

    def without_heading(items: List[dict]) -> List[dict]:
        return [block for block in items if not _is_ref_heading_block(block)]

    section_ids = {s.get("section_id") for s in (sections or []) if isinstance(s, dict) and s.get("section_id")}
    if ref_section_id:
        if ref_section_id in section_ids:
            selection = without_heading([b for b in clean if b.get("section_id") == ref_section_id])
            if selection:
                return selection, str(ref_section_id), warnings
            warnings.append("ref_section_id=%r produced no blocks" % ref_section_id)
        else:
            warnings.append("ref_section_id=%r not present in sections.json" % ref_section_id)

    ref_roles = [s.get("section_id") for s in (sections or [])
                 if isinstance(s, dict) and s.get("role") == "references" and s.get("section_id")]
    if ref_roles:
        selection = without_heading([b for b in clean if b.get("section_id") in set(ref_roles)])
        if selection:
            return selection, str(ref_roles[0]), warnings
        warnings.append("section(s) with role=references contain no assigned blocks")

    selection = without_heading([b for b in clean if b.get("kind") == "reference"])
    if selection:
        first_section = selection[0].get("section_id")
        return selection, str(first_section) if first_section else None, warnings

    heading_index: Optional[int] = None
    for index, block in enumerate(clean):
        if _is_ref_heading_block(block):
            heading_index = index
            break
    if heading_index is not None:
        tail: List[dict] = []
        for block in clean[heading_index + 1:]:
            if block.get("kind") == "heading" and not _is_ref_heading_block(block):
                break
            tail.append(block)
        if tail:
            warnings.append("reference list located by heading block; trailing blocks included")
            return tail, None, warnings

    for page in reversed([p for p in (pages or []) if isinstance(p, dict) and isinstance(p.get("page"), int)]):
        if any(_REF_HEADING_RE.match(line.strip()) for line in str(page.get("text") or "").splitlines()):
            tail = without_heading([b for b in clean if b.get("page", -1) >= page["page"]])
            if tail:
                warnings.append("reference list located by heading text on page %d" % page["page"])
                return tail, None, warnings
            break

    scored: List[Tuple[int, dict]] = []
    for offset, block in enumerate(reversed(clean)):
        if offset >= 200:
            break
        lines = str(block.get("text") or "").splitlines()
        starts = sum(1 for line in lines if _line_starts_entry(line.strip(), False, None))
        if starts >= 2 or (starts == 1 and len(lines) == 1 and len(block.get("text") or "") > 40):
            scored.append((offset, block))
    if len(scored) >= 2:
        scored.reverse()
        warnings.append("fallback: %d tail block(s) look like a reference list" % len(scored))
        return [block for _offset, block in scored], None, warnings

    warnings.append("no reference list could be located")
    return [], None, warnings


def _line_starts_entry(line: str, prev_blank: bool, current: Optional[dict]) -> bool:
    """True when ``line`` opens a new bibliography entry instead of continuing one."""
    if not line:
        return False
    if _NUM_MARKER_RE.match(line) or _CJK_AUTHOR_START_RE.match(line):
        return True
    if not _AUTHOR_START_RE.match(line):
        return False
    if current is None or prev_blank:
        return True
    last_line = (current.get("lines") or [""])[-1].rstrip()
    if last_line.endswith(_TERMINAL_CHARS):
        return True
    return " ".join(current.get("lines") or []).rstrip().endswith(_TERMINAL_CHARS)


def _split_reference_entries(ref_blocks: List[dict]) -> List[dict]:
    """Split raw bibliography blocks into per-entry ``{raw, page, block_id}``."""
    entries: List[dict] = []
    current: Optional[dict] = None
    for block in ref_blocks:
        page, block_id = block.get("page"), block.get("block_id")
        prev_blank = False
        for line in str(block.get("text") or "").splitlines():
            stripped = line.strip()
            if not stripped:
                prev_blank = True
                continue
            if _line_starts_entry(stripped, prev_blank, current):
                if current is not None:
                    entries.append(current)
                current = {"lines": [stripped], "page": page, "block_id": block_id}
            elif current is None:
                current = {"lines": [stripped], "page": page, "block_id": block_id}
            else:
                current["lines"].append(stripped)
            prev_blank = False
    if current is not None:
        entries.append(current)
    result: List[dict] = []
    for entry in entries:
        raw = _normalize_ws(" ".join(entry["lines"]))
        if raw:
            result.append({"raw": raw, "page": entry["page"], "block_id": entry["block_id"]})
    return result


# --------------------------------------------------------------------------- single-entry field parsing
def _strip_marker(raw: str) -> str:
    return _NUM_MARKER_RE.sub("", _normalize_ws(raw), count=1).strip()


def _find_ids(text: str) -> Tuple[Optional[str], Optional[str], Optional[str], List[Tuple[int, int]]]:
    """Extract doi / arxiv / url plus the character spans they occupy."""
    spans: List[Tuple[int, int]] = []
    doi_match = _DOI_RE.search(text)
    arxiv_match = _ARXIV_RE.search(text)
    url_match = _URL_RE.search(text)
    for match in (doi_match, arxiv_match, url_match):
        if match:
            spans.append((match.start(), match.end()))
    doi = doi_match.group(0).rstrip(".,;)") if doi_match else None
    arxiv = arxiv_match.group(1) if arxiv_match else None
    url = url_match.group(0).rstrip(".,;)") if url_match else None
    return doi, arxiv, url, spans


def _in_spans(position: int, spans: Sequence[Tuple[int, int]]) -> bool:
    return any(start <= position < end for start, end in spans)


def _find_year(text: str, spans: Sequence[Tuple[int, int]]) -> Tuple[Optional[int], Optional[int], Optional[int]]:
    """Find the publication year; parenthesised years win over bare ones."""
    for match in _YEAR_PAREN_RE.finditer(text):
        if not _in_spans(match.start(), spans):
            return int(match.group(1)), match.start(), match.end()
    for match in _YEAR_BARE_RE.finditer(text):
        if not _in_spans(match.start(), spans):
            return int(match.group(1)), match.start(), match.end()
    return None, None, None


def _looks_like_author_prefix(prefix: str) -> bool:
    value = prefix.strip()
    if not value:
        return False
    if re.search(r"[A-Z][\w\u00C0-\u024F'\u2019\-]+\s*,\s*(?:[A-Z]\.|[A-Z][a-z\u00C0-\u024F])", value):
        return True
    if re.search(r"\bet\s+al\b", value, re.IGNORECASE):
        return True
    if re.match(r"^[\u4e00-\u9fff]{2,4}(?:\s*[,，、]\s*[\u4e00-\u9fff]{1,4})*[.．]?$", value):
        return True
    return bool(_AUTHOR_START_RE.match(value))


def _parse_authors(prefix: str) -> List[str]:
    """Turn an author prefix such as ``"Vaswani, A., Shazeer, N."`` into a list."""
    if not prefix:
        return []
    value = re.sub(r"[（(]\s*(?:eds?|editors?)\.?\s*[)）]", "", _normalize_ws(prefix), flags=re.IGNORECASE)
    value = _NUM_MARKER_RE.sub("", value, count=1).strip()
    tokens = [token.strip() for token in re.split(r"\s*(?:,|;|&|\band\b)\s*", value) if token.strip()]
    authors: List[str] = []
    for token in tokens:
        if token.rstrip(".").lower() in _NAME_STOPWORDS:
            continue
        if _INITIALS_RE.match(token):
            if authors:
                authors[-1] = "%s, %s" % (authors[-1], token)
            continue
        cleaned = re.sub(r"\s+et\s+al\.?$", "", token.strip(" .,;:"), flags=re.IGNORECASE).strip(" .,;:")
        if cleaned and len(cleaned) <= 80 and re.search(r"[A-Za-z\u00C0-\u024F\u4e00-\u9fff]", cleaned):
            authors.append(cleaned)
    return authors[:40]


def _first_sentence(text: str) -> Optional[str]:
    """First sentence-ish chunk of ``text``, or ``None`` when it is unusable."""
    value = _normalize_ws(text).lstrip(" .,;:)]}(")
    if not value:
        return None
    match = re.search(r"[.!?](?=\s|$)|[。！？]", value)
    candidate = (value[: match.start()] if match else value).strip(" .,;:()[]{} ")
    if not (2 <= len(candidate) <= 400):
        return None
    return candidate if re.search(r"[A-Za-z\u00C0-\u024F\u4e00-\u9fff]", candidate) else None


def _looks_like_author_block(candidate: str) -> bool:
    value = candidate.strip()
    if not value:
        return False
    if re.search(r"\bet\s+al\b", value, re.IGNORECASE):
        return True
    if re.search(r"[\u4e00-\u9fff]", value) and len(value) <= 60 and re.search(r"[,，、]", value):
        return True
    tokens = re.findall(r"[A-Za-z][A-Za-z\u00C0-\u024F'\u2019\-.]*", value)
    if not tokens:
        return False
    uppercase = sum(1 for token in tokens if _INITIALS_RE.match(token) or token[:1].isupper())
    return uppercase / float(len(tokens)) >= 0.7 and ("," in value or "&" in value)


def _split_leading_authors(text: str) -> Tuple[Optional[str], str]:
    """Fallback split for bibliography styles that put the year after the title."""
    match = (re.match(r"^(.{3,300}?[.。])\s+(?=[A-Z(\[])", text)
             or re.match(r"^(.{3,300}?[.。])\s+", text))
    if match and _looks_like_author_block(match.group(1)):
        return match.group(1), text[match.end():]
    return None, text


def _parse_venue_fields(rest: str) -> Dict[str, Optional[str]]:
    """Parse venue / volume / pages from the text that follows the title."""
    result: Dict[str, Optional[str]] = {"venue": None, "volume": None, "pages": None}
    value = _normalize_ws(rest).lstrip(" .,;:)]}(")
    if not value:
        return result
    value = _normalize_ws(re.sub(r"doi:\s*10\.\S+", " ", _URL_RE.sub(" ", value), flags=re.IGNORECASE))
    match = re.search(r"\bvol\.?\s*(\d{1,4})", value, re.IGNORECASE)
    if match:
        result["volume"] = match.group(1)
    if result["volume"] is None:
        match = re.search(r"(?<![\d])(\d{1,4})\s*\(\s*\d{1,3}\s*\)", value)
        if match:
            result["volume"] = match.group(1)
    match = re.search(r"(?:\bpp?\.\s*)?(?<![\d])(\d{1,5})\s*[-\u2013\u2014]\s*(\d{1,5})(?![\d])", value)
    if match:
        result["pages"] = "%s-%s" % (match.group(1), match.group(2))
    segment = value
    comma = re.search(r"[,;]", segment)
    if comma:
        segment = segment[: comma.start()]
    else:
        period = re.search(r"[.](?=\s|$)", segment)
        if period:
            segment = segment[: period.start()]
    venue = re.sub(r"^(?:in|In|IN)\s+", "", _normalize_ws(segment).strip(" .,;:()[]{}"))
    if (venue and 2 <= len(venue) <= 160 and re.search(r"[A-Za-z\u4e00-\u9fff]", venue)
            and not venue.lower().startswith("http")
            and not re.match(r"^(?:pp?\.?|vol\.?|doi|arxiv)\b", venue, re.IGNORECASE)):
        result["venue"] = venue
    return result


def _parse_reference_entry(raw: str) -> Dict[str, Any]:
    """Parse one raw bibliography entry into the spec 2.4 field set."""
    fields: Dict[str, Any] = {"authors": [], "year": None, "title": None, "venue": None,
                              "volume": None, "pages": None, "doi": None, "arxiv": None, "url": None}
    text = _strip_marker(raw)
    if not text:
        return fields
    fields["doi"], fields["arxiv"], fields["url"], spans = _find_ids(text)
    year, year_start, year_end = _find_year(text, spans)
    fields["year"] = year
    prefix = text[:year_start] if year_start is not None else ""
    if year is not None and _looks_like_author_prefix(prefix):
        fields["authors"] = _parse_authors(prefix)
        rest = text[year_end:].lstrip(" .,;:)]}(") if year_end is not None else text
    else:
        author_prefix, rest = _split_leading_authors(text)
        fields["authors"] = _parse_authors(author_prefix) if author_prefix else []
    title = _first_sentence(rest)
    fields["title"] = title
    position = rest.find(title) if title else -1
    fields.update(_parse_venue_fields(rest[position + len(title):] if position >= 0 else rest))
    for key in ("title", "venue", "volume", "pages", "doi", "arxiv", "url"):
        fields[key] = _clean_field(fields[key])
    return fields


def _metadata_status(fields: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Compute ``metadata_status`` + ``missing_fields`` in schema key order."""
    authors, year, title = fields.get("authors") or [], fields.get("year"), fields.get("title")
    has_locator = bool(fields.get("venue") or fields.get("doi") or fields.get("arxiv") or fields.get("url"))
    present = {"authors": bool(authors), "year": year is not None, "title": bool(title), "venue": has_locator}
    missing = [name for name in _CORE_FIELDS if not present[name]]
    score = sum(1 for name in _CORE_FIELDS if present[name])
    if score == 4:
        return "complete", missing
    return ("partial" if score >= 2 else "missing"), missing


def _build_key(fields: Dict[str, Any], index: int, raw: str) -> str:
    """``key`` = surname + year + first title word, lowercased alnum only."""
    authors = fields.get("authors") or []
    surname = _surname(str(authors[0])) if authors else ""
    word = re.search(r"[A-Za-z\u4e00-\u9fff][\w\u00C0-\u024F'\u2019\-]*", fields.get("title") or "")
    key = normalize_key("%s%s%s" % (surname, fields.get("year") or "", word.group(0) if word else ""))
    if not key:
        key = normalize_key(_strip_marker(raw)) or "r%02d" % index
    return key


# --------------------------------------------------------------------------- references: public entry point
def _merge_report(work: Path, updates: dict, warnings: Optional[Sequence[str]] = None) -> dict:
    """Merge ``updates`` (+ warnings) into refs_report.json without losing siblings."""
    path = Path(work) / REPORT_FILE
    data = _load_json(path, default=None)
    data = data if isinstance(data, dict) else {}
    data.update(updates)
    merged: List[str] = []
    for item in list(data.get("warnings") or []) + list(warnings or []):
        if isinstance(item, str) and item not in merged:
            merged.append(item)
    data["warnings"] = merged
    _write_json(path, data)
    return data


def parse_references(work: Path, *, ref_section_id: Optional[str] = None) -> dict:
    """Build ``references.jsonl`` + ``refs_report.json``; return coverage counters.

    Unparseable entries are never dropped: they are emitted with
    ``metadata_status == "missing"``.  Records whose ``page``/``block_id`` is not
    present in ``blocks.jsonl`` are skipped and reported as warnings instead of
    becoming dangling references.
    """
    work = Path(work)
    pages, blocks, sections = _load_pages(work), _load_blocks(work), _load_sections(work)
    if not blocks:
        info = {"status": "unavailable", "count": 0, "complete": 0, "partial": 0, "missing": 0,
                "source_section_id": ref_section_id, "warnings": ["blocks.jsonl is missing or empty"]}
        _write_jsonl(work / REFERENCES_FILE, [])
        _merge_report(work, {key: info[key] for key in ("status", "count", "complete", "partial", "missing", "source_section_id")}, info["warnings"])
        return info

    ref_blocks, source_section_id, warnings = _detect_reference_blocks(pages, blocks, sections, ref_section_id)
    refs: List[dict] = []
    off_markers: List[str] = []
    for ordinal, entry in enumerate(_split_reference_entries(ref_blocks), start=1):
        marker = _NUM_MARKER_RE.match(entry["raw"])
        marker_number = int(marker.group(1) or marker.group(2)) if marker and (marker.group(1) or marker.group(2)) else None
        if marker_number is not None and marker_number != ordinal:
            off_markers.append("%s->[%d]" % ("R%02d" % ordinal, marker_number))
        fields = _parse_reference_entry(entry["raw"])
        status, missing_fields = _metadata_status(fields)
        refs.append({
            "ref_id": "R%02d" % ordinal, "index": ordinal, "raw": entry["raw"],
            "authors": fields["authors"], "year": fields["year"], "title": fields["title"],
            "venue": fields["venue"], "volume": fields["volume"], "pages": fields["pages"],
            "doi": fields["doi"], "arxiv": fields["arxiv"], "url": fields["url"],
            "metadata_status": status, "missing_fields": missing_fields,
            "page": entry["page"], "block_id": entry["block_id"],
            "key": _build_key(fields, ordinal, entry["raw"]),
        })

    # correctness guard: never emit page/block pairs that blocks.jsonl does not contain
    valid_pairs = {(b.get("page"), b.get("block_id")) for b in blocks if _is_valid_block(b)}
    page_numbers = {p.get("page") for p in pages if isinstance(p, dict) and isinstance(p.get("page"), int)}
    guarded = [ref for ref in refs if (ref["page"], ref["block_id"]) in valid_pairs
               and (not page_numbers or ref["page"] in page_numbers)]
    if len(guarded) != len(refs):
        warnings.append("dropped %d reference(s) with inconsistent page/block_id" % (len(refs) - len(guarded)))
    refs = guarded
    if off_markers:
        warnings.append("numeric bibliography markers do not match list positions (%s); numeric citations "
                        "follow the spec mapping R{n:02d} and may not resolve" % ", ".join(off_markers[:5]))
    for ordinal, ref in enumerate(refs, start=1):
        ref["index"], ref["ref_id"] = ordinal, "R%02d" % ordinal
        ref["key"] = ref.get("key") or _build_key(ref, ordinal, ref.get("raw") or "")

    seen_keys: Dict[str, str] = {}
    for ref in refs:
        key = ref.get("key") or ""
        if key in seen_keys:
            warnings.append("duplicate key %r for %s and %s" % (key, seen_keys[key], ref["ref_id"]))
        else:
            seen_keys[key] = ref["ref_id"]

    counts = {"complete": 0, "partial": 0, "missing": 0}
    for ref in refs:
        counts[ref["metadata_status"]] = counts.get(ref["metadata_status"], 0) + 1
    status = "unavailable" if not refs else ("partial" if counts["complete"] == 0 else "ok")
    report = {"status": status, "count": len(refs), "complete": counts["complete"],
              "partial": counts["partial"], "missing": counts["missing"],
              "source_section_id": source_section_id, "warnings": warnings}
    _write_jsonl(work / REFERENCES_FILE, refs)
    _merge_report(work, {key: report[key] for key in ("status", "count", "complete", "partial", "missing", "source_section_id")}, warnings)
    return report


# --------------------------------------------------------------------------- citation scanning + resolution
def _expand_numeric(inner: str) -> List[int]:
    """Expand ``"12-15, 18"`` -> ``[12, 13, 14, 15, 18]`` (order kept, deduped)."""
    numbers: List[int] = []
    for token in re.split(r"[,;，、]", inner or ""):
        token = token.strip()
        if not token:
            continue
        range_match = re.match(r"^(\d{1,3})\s*[-\u2013\u2014]\s*(\d{1,3})$", token)
        if range_match:
            low, high = int(range_match.group(1)), int(range_match.group(2))
            numbers.extend(range(low, high + 1) if 1 <= low <= high <= low + 100 else [low, high])
        elif token.isdigit():
            numbers.append(int(token))
        else:
            numbers.extend(int(digits) for digits in re.findall(r"\d{1,3}", token))
    return list(dict.fromkeys(numbers))


def _parse_author_year_group(inner: str) -> List[dict]:
    """Parse the inside of ``(Smith, 2020; Lee, 2021)`` into author-year parts."""
    value = _normalize_ws(inner)
    if not value or len(value) > 200 or re.fullmatch(r"[\d\s,;\u2013\u2014\-]+", value):
        return []
    parsed: List[dict] = []
    for part in [p.strip() for p in re.split(r"[;；]", value) if p.strip()]:
        match = _AY_GROUP_PART_RE.match(part)
        if not match:
            return []
        parsed.append({"surname": match.group("name"), "year": int(match.group("year"))})
    return parsed


def _scan_block_citations(text: str) -> List[dict]:
    """Collect non-overlapping citation groups from one block's text."""
    candidates: List[dict] = []
    for match in _LATEX_CITE_RE.finditer(text):
        keys = [key.strip() for key in match.group(1).split(",") if key.strip()]
        if keys:
            candidates.append({"start": match.start(), "end": match.end(), "priority": 0, "style": "latex",
                               "in_text": match.group(0), "items": [{"key": key} for key in keys]})
    for match in _NUMERIC_RE.finditer(text):
        numbers = _expand_numeric(match.group(1))
        if numbers:
            candidates.append({"start": match.start(), "end": match.end(), "priority": 1, "style": "numeric",
                               "in_text": match.group(0), "items": [{"number": number} for number in numbers]})
    for match in _PAREN_GROUP_RE.finditer(text):
        parts = _parse_author_year_group(match.group(1))
        if parts:
            candidates.append({"start": match.start(), "end": match.end(), "priority": 2,
                               "style": "author-year", "in_text": match.group(0), "items": parts})
    for match in _NARRATIVE_AY_RE.finditer(text):
        candidates.append({"start": match.start(), "end": match.end(), "priority": 2, "style": "author-year",
                           "in_text": match.group(0),
                           "items": [{"surname": match.group("name"), "year": int(match.group("year"))}]})

    candidates.sort(key=lambda item: (item["start"], item["priority"], -(item["end"] - item["start"])))
    accepted: List[dict] = []
    last_end = -1
    for candidate in candidates:  # greedy: longest at a position wins, overlaps dropped
        if candidate["start"] >= last_end:
            accepted.append(candidate)
            last_end = candidate["end"]
    occurrences = [{"start": c["start"], "end": c["end"], "style": c["style"],
                    "in_text": c["in_text"], "payload": item}
                   for c in accepted for item in c["items"]]
    occurrences.sort(key=lambda item: (item["start"], item["end"], item["style"]))
    return occurrences


def _sentence_at(text: str, position: int) -> str:
    """The sentence containing ``position``, whitespace-collapsed and <= 400 chars."""
    start = 0
    for match in _SENTENCE_BOUNDARY_RE.finditer(text):
        tail = _ABBREV_TAIL_RE.search(text[: match.start()])
        word = tail.group(1).lower() if tail else ""
        if word in _SENTENCE_ABBREVIATIONS or len(word) == 1:
            continue  # abbreviation such as "et al." / "e.g." -- not a sentence break
        if match.start() >= position:
            return _trim_sentence(text[start:match.end()], position - start)
        start = match.end()
    return _trim_sentence(text[start:], position - start)


def _trim_sentence(sentence: str, relative_position: int) -> str:
    value = _normalize_ws(sentence)
    if len(value) <= 400:
        return value
    if not 0 <= relative_position <= len(value):
        return value[:400]
    window = max(0, relative_position - 200)
    return value[window:window + 400]


def _resolve_numeric(number: int, ref_ids: set) -> Tuple[str, Optional[str], List[str]]:
    candidate = "R%02d" % number if 1 <= number <= 99 else None
    if candidate and candidate in ref_ids:
        return "resolved", candidate, []
    return "unresolved", None, []


def _fallback_key_match(key: str, refs: Sequence[dict]) -> List[str]:
    """Match a latex key against normalized ``surname + year`` (tolerant keys)."""
    normalized = normalize_key(key)
    match = re.search(r"(?:19|20)\d{2}", normalized)
    if not match:
        return []
    year, prefix = int(match.group(0)), normalized[: match.start()]
    if not prefix:
        return []
    found: List[str] = []
    for ref in refs:
        authors = ref.get("authors") or []
        if ref.get("year") != year or not authors or not ref.get("ref_id"):
            continue
        surname = normalize_key(_surname(str(authors[0])))
        if surname and (surname.startswith(prefix) or prefix.startswith(surname)) and ref["ref_id"] not in found:
            found.append(ref["ref_id"])
    return sorted(found)


def _resolve_citation(occurrence: dict, refs: Sequence[dict], ref_ids: set, key_index: Dict[str, List[str]],
                      author_year_index: Dict[Tuple[str, int], List[str]]) -> Tuple[str, Optional[str], List[str]]:
    """Resolve one occurrence to ``(resolution, resolved_ref_id, candidates)``."""
    style, payload = occurrence["style"], occurrence["payload"]
    if style == "numeric":
        return _resolve_numeric(int(payload.get("number") or 0), ref_ids)
    if style == "latex":
        key = str(payload.get("key") or "")
        candidates = list(key_index.get(normalize_key(key)) or []) or _fallback_key_match(key, refs)
    else:
        year = payload.get("year")
        candidates = (list(author_year_index.get((normalize_key(str(payload.get("surname") or "")), year)) or [])
                      if isinstance(year, int) else [])
    candidates = sorted(set(candidates))
    if len(candidates) == 1:
        return "resolved", candidates[0], []
    return ("ambiguous", None, candidates) if len(candidates) > 1 else ("unresolved", None, [])


def parse_citations(work: Path) -> dict:
    """Scan every non-bibliography block into ``citations.jsonl``; merge report numbers.

    Each occurrence becomes one record, ids assigned in reading order (page, then
    block order, then character offset).  Numeric ``[n]`` maps to ``R{n:02d}``,
    latex ``\\cite{key}`` maps by ``key``, author-year maps by
    ``(first-author surname, year)``.
    """
    work = Path(work)
    pages, blocks, sections = _load_pages(work), _load_blocks(work), _load_sections(work)
    warnings: List[str] = []
    refs = load_references(work)
    if not (work / REFERENCES_FILE).exists():
        warnings.append("references.jsonl missing; ran parse_references() first")
        parse_references(work)
        refs = load_references(work)

    ref_blocks, _source, detection_warnings = _detect_reference_blocks(pages, blocks, sections, None)
    warnings.extend(detection_warnings)
    excluded_ids = {block.get("block_id") for block in ref_blocks if block.get("block_id")}
    ref_ids = {ref["ref_id"] for ref in refs if ref.get("ref_id")}
    key_index: Dict[str, List[str]] = {}
    for ref in refs:
        key = normalize_key(ref.get("key") or "")
        if key:
            bucket = key_index.setdefault(key, [])
            if ref["ref_id"] not in bucket:
                bucket.append(ref["ref_id"])
    author_year_index = build_author_year_index(refs)
    valid_pairs = {(b.get("page"), b.get("block_id")) for b in blocks if _is_valid_block(b)}
    page_numbers = {p.get("page") for p in pages if isinstance(p, dict) and isinstance(p.get("page"), int)}

    ordered = sorted(((position, block) for position, block in enumerate(blocks) if _is_valid_block(block)),
                     key=lambda pair: (pair[1].get("page"), pair[0]))
    records: List[dict] = []
    skipped = 0
    for _position, block in ordered:
        if block.get("block_id") in excluded_ids:
            continue
        text = str(block.get("text") or "")
        if not text.strip():
            continue
        if (block.get("page"), block.get("block_id")) not in valid_pairs or (page_numbers and block.get("page") not in page_numbers):
            skipped += 1
            continue
        for occurrence in _scan_block_citations(text):
            resolution, resolved_ref_id, candidates = _resolve_citation(
                occurrence, refs, ref_ids, key_index, author_year_index)
            records.append({
                "in_text": occurrence["in_text"], "style": occurrence["style"],
                "page": block["page"], "block_id": block["block_id"], "section_id": block.get("section_id"),
                "sentence": _sentence_at(text, occurrence["start"]),
                "resolved_ref_id": resolved_ref_id, "resolution": resolution, "candidates": candidates,
            })
    if skipped:
        warnings.append("skipped %d block(s) with inconsistent page/block_id" % skipped)

    for ordinal, record in enumerate(records, start=1):
        record["citation_id"] = "C%04d" % ordinal
    records = [{"citation_id": record["citation_id"], "in_text": record["in_text"], "style": record["style"],
                "page": record["page"], "block_id": record["block_id"], "section_id": record["section_id"],
                "sentence": record["sentence"], "resolved_ref_id": record["resolved_ref_id"],
                "resolution": record["resolution"], "candidates": record["candidates"]} for record in records]

    by_style: Dict[str, int] = {"numeric": 0, "author-year": 0, "latex": 0}
    for record in records:
        by_style[record["style"]] = by_style.get(record["style"], 0) + 1
    info = {"status": "ok" if records else "empty", "count": len(records),
            "resolved": sum(1 for record in records if record["resolution"] == "resolved"),
            "unresolved": sum(1 for record in records if record["resolution"] == "unresolved"),
            "ambiguous": sum(1 for record in records if record["resolution"] == "ambiguous"),
            "by_style": by_style}
    _write_jsonl(work / CITATIONS_FILE, records)
    _merge_report(work, {"citations": info}, warnings)
    result = dict(info)
    result["warnings"] = warnings
    return result


# --------------------------------------------------------------------------- self-test fixture
_REFERENCE_BLOCK_TEXT = """[1] Vaswani, A., Shazeer, N., Parmar, N., Uszkoreit, J., Jones, L., Gomez, A. N.,
  Kaiser, L., & Polosukhin, I. (2017). Attention is all you need. In Advances in
  Neural Information Processing Systems, 30, 5998-6008. doi:10.5555/3295222.3295349.
[2] Smith, J. & Jones, K. (2019). Efficient attention mechanisms. In ICML,
  pp. 1234-1245.
[3] Lee, C. (2021). Scaling laws for neural language models. Journal of Machine
  Learning Research, 22(1), 1-20.
[4] Brown, T., Mann, B., Ryder, N., Subbiah, M., Kaplan, J., Dhariwal, P. (2020).
  Language models are few-shot learners. In NeurIPS, 33, 1877-1901.
[5] Devlin, J., Chang, M. W., Lee, K., & Toutanova, K. (2019). BERT: Pre-training of
  deep bidirectional transformers for language understanding. In NAACL, pp. 4171-4186.
[6] Radford, A., Narasimhan, K., Salimans, T., & Sutskever, I. (2018). Improving
  language understanding by generative pre-training. OpenAI Technical Report.
He, K., Zhang, X., Ren, S., & Sun, J. (2016). Deep residual learning for image
  recognition. In CVPR, pp. 770-778.
Kingma, D. P., & Ba, J. (2015). Adam: A method for stochastic optimization.
  In ICLR. arXiv:1412.6980.
Hochreiter, S., & Schmidhuber, J. (1997). Long short-term memory. Neural
  Computation, 9(8), 1735-1780.
Chen, L. (2022). Graph networks for structured prediction. In NeurIPS, 35, 100-112.
[11] Chen, L. (2022). Graph models for relational learning. In ICML, pp. 201-210.
[12] Liu, Y. (2020). Retrieval augmented generation for knowledge intensive tasks.
  In ACL, pp. 1-12.
[13] Zhang, H. (2021). Contrastive learning of visual representations. In CVPR,
  pp. 33-44.
[14] Wang, Q. (2022). Diffusion models for image synthesis. In NeurIPS, 35, 55-66.
[15] Xu, R. (2023). Sparse attention with linear complexity. In ICLR.
[16] ???
Garcia, M. (2018)."""
_PAGE_ONE_TEXT = ("1 Introduction\nDeep learning has advanced rapidly [1]. Attention models are widely used [2, 3]. "
                  "Transformer variants [4-6] improve performance. Vaswani et al. (2017) proposed the Transformer. "
                  "Retrieval methods are surveyed in [12-15]. A broken pointer appears in [20]. "
                  "Enhanced graph models (Chen, 2022) are also popular.\n")
_PAGE_TWO_TEXT = ("2 Related Work\nSmith & Jones (2019) study efficiency. Lee (2021) examines scaling. "
                  "See \\cite{vaswani2017attention} for the original. Also \\cite{chen2022graph} and "
                  "\\cite{missing2020}. An unnumbered look [16] is cited too.\n")
_PAGE_THREE_TEXT = "9 References\n" + _REFERENCE_BLOCK_TEXT + "\n"


def _fixture_page(number: int, text: str) -> dict:
    return {"page": number, "text": text, "char_count": len(text), "source": "host_parser", "render_path": None}


def _fixture_block(block_id: str, page: int, kind: str, text: str, level: Optional[int], section_id: str) -> dict:
    return {"block_id": block_id, "page": page, "kind": kind, "text": text, "level": level, "section_id": section_id}


def _write_self_test_fixture(work: Path) -> dict:
    """Materialise a small but realistic extraction workspace for the self-test."""
    pages = [_fixture_page(1, _PAGE_ONE_TEXT), _fixture_page(2, _PAGE_TWO_TEXT), _fixture_page(3, _PAGE_THREE_TEXT)]
    blocks = [
        _fixture_block("p0001-b000", 1, "heading", "1 Introduction", 1, "S1"),
        _fixture_block("p0001-b001", 1, "text", _PAGE_ONE_TEXT.split("\n", 1)[1].strip(), None, "S1"),
        _fixture_block("p0002-b000", 2, "heading", "2 Related Work", 1, "S2"),
        _fixture_block("p0002-b001", 2, "text", _PAGE_TWO_TEXT.split("\n", 1)[1].strip(), None, "S2"),
        _fixture_block("p0003-b000", 3, "heading", "9 References", 1, "S9"),
        _fixture_block("p0003-b001", 3, "reference", _REFERENCE_BLOCK_TEXT, None, "S9"),
    ]
    sections = [
        {"section_id": "S1", "title": "Introduction", "level": 1, "role": "introduction",
         "pdf_page_start": 1, "pdf_page_end": 1, "heading_block_id": "p0001-b000",
         "segmentation_evidence": {"block_id": "p0001-b000", "page": 1, "quote": "1 Introduction"}, "parent_id": None},
        {"section_id": "S2", "title": "Related Work", "level": 1, "role": "related_work",
         "pdf_page_start": 2, "pdf_page_end": 2, "heading_block_id": "p0002-b000",
         "segmentation_evidence": {"block_id": "p0002-b000", "page": 2, "quote": "2 Related Work"}, "parent_id": None},
        {"section_id": "S9", "title": "References", "level": 1, "role": "references",
         "pdf_page_start": 3, "pdf_page_end": 3, "heading_block_id": "p0003-b000",
         "segmentation_evidence": {"block_id": "p0003-b000", "page": 3, "quote": "9 References"}, "parent_id": None},
    ]
    _write_jsonl(work / "pages.jsonl", pages)
    _write_jsonl(work / "blocks.jsonl", blocks)
    _write_json(work / "sections.json", {"sections": sections})
    return {"pages": pages, "blocks": blocks}


# --------------------------------------------------------------------------- self-test
def self_test() -> dict:
    """Build a synthetic workspace, run both parsers and check 20+ concrete invariants.

    Returns ``{"ok": bool, "checks": [...], "failed": [...]}``.
    """
    with tempfile.TemporaryDirectory(prefix="irw_refs_selftest_") as tmp:
        work = Path(tmp)
        fixture = _write_self_test_fixture(work)
        block_pairs = {(b["page"], b["block_id"]) for b in fixture["blocks"]}
        refs_report = parse_references(work)
        refs = load_references(work)
        report_file = _load_json(work / REPORT_FILE, default={}) or {}
        citations_report = parse_citations(work)
        citations = load_citations(work)
        report_after = _load_json(work / REPORT_FILE, default={}) or {}

        first, broken, partial = refs[0], refs[15], refs[16]
        he, kingma, hochreiter = refs[6], refs[7], refs[8]
        index = build_author_year_index(refs)
        ref_ids = {ref["ref_id"] for ref in refs}
        by_style = citations_report.get("by_style") or {}
        latex_hits = [c for c in citations if c["style"] == "latex"]
        vaswani_latex = [c for c in latex_hits if "vaswani2017attention" in c["in_text"]]
        chen_latex = [c for c in latex_hits if "chen2022graph" in c["in_text"]]
        missing_latex = [c for c in latex_hits if "missing2020" in c["in_text"]]
        author_year = [c for c in citations if c["style"] == "author-year"]
        vaswani_ay = [c for c in author_year if c["in_text"].startswith("Vaswani")]
        chen_ay = [c for c in author_year if "Chen" in c["in_text"]]
        range_hits = [c for c in citations if c["in_text"] in ("[12-15]", "[12\u201315]")]
        checks: List[dict] = []
        failed: List[str] = []

        spec = [
            ("references.count == 17", len(refs) == 17, len(refs)),
            ("report.count == 17", refs_report.get("count") == 17, refs_report.get("count")),
            ("report.count matches references.jsonl", report_file.get("count") == len(refs), report_file.get("count")),
            ("no reference entry dropped", all(ref.get("raw") for ref in refs) and len(ref_ids) == len(refs), len(ref_ids)),
            ("ref ids sequential R01..R17", [ref["ref_id"] for ref in refs] == ["R%02d" % i for i in range(1, 18)]),
            ("ref indexes sequential 1..17", [ref["index"] for ref in refs] == list(range(1, 18))),
            ("metadata complete == 15", refs_report.get("complete") == 15, refs_report.get("complete")),
            ("metadata partial == 1", refs_report.get("partial") == 1, refs_report.get("partial")),
            ("metadata missing == 1", refs_report.get("missing") == 1, refs_report.get("missing")),
            ("statuses only use the schema enum", {ref["metadata_status"] for ref in refs} <= {"complete", "partial", "missing"}),
            ("report status is ok", refs_report.get("status") == "ok", refs_report.get("status")),
            ("report source_section_id == S9", report_file.get("source_section_id") == "S9", report_file.get("source_section_id")),
            ("report warnings is a list", isinstance(report_file.get("warnings"), list)),
            ("entry 1 year == 2017", first.get("year") == 2017, first.get("year")),
            ("entry 1 title parsed", first.get("title") == "Attention is all you need", first.get("title")),
            ("entry 1 doi parsed", str(first.get("doi") or "").startswith("10.5555/"), first.get("doi")),
            ("entry 1 venue parsed", first.get("venue") == "Advances in Neural Information Processing Systems", first.get("venue")),
            ("entry 1 pages parsed", first.get("pages") == "5998-6008", first.get("pages")),
            ("entry 1 key == vaswani2017attention", first.get("key") == "vaswani2017attention", first.get("key")),
            ("entry 1 metadata_status complete", first.get("metadata_status") == "complete", first.get("metadata_status")),
            ("entry 1 authors include Vaswani", bool(first.get("authors")) and _surname(first["authors"][0]) == "Vaswani"),
            ("author-year style entry (He 2016) parsed", he.get("year") == 2016 and he.get("pages") == "770-778", (he.get("year"), he.get("pages"))),
            ("arxiv parsed for entry 8", kingma.get("arxiv") == "1412.6980", kingma.get("arxiv")),
            ("volume parsed for entry 9", hochreiter.get("volume") == "9", hochreiter.get("volume")),
            ("broken entry kept with metadata_status missing", broken.get("metadata_status") == "missing", broken.get("metadata_status")),
            ("broken entry missing_fields start with authors", (broken.get("missing_fields") or [])[:1] == ["authors"], broken.get("missing_fields")),
            ("partial entry (Garcia 2018) is partial", partial.get("metadata_status") == "partial" and partial.get("year") == 2018, partial.get("year")),
            ("normalize_key strips punctuation", normalize_key("Vaswani, A. (2017) Attention!") == "vaswania2017attention"),
            ("normalize_key handles empty input", normalize_key("") == "" and normalize_key(None) == ""),
            ("author-year index maps vaswani/2017 -> R01", index.get(("vaswani", 2017)) == ["R01"], index.get(("vaswani", 2017))),
            ("author-year index keeps duplicate Chen/2022 keys", len(index.get(("chen", 2022)) or []) == 2, index.get(("chen", 2022))),
            ("citations.count == 19", len(citations) == 19, len(citations)),
            ("report.citations merged into refs_report.json", isinstance(report_after.get("citations"), dict)),
            ("citations resolved == 15", citations_report.get("resolved") == 15, citations_report.get("resolved")),
            ("citations ambiguous == 2", citations_report.get("ambiguous") == 2, citations_report.get("ambiguous")),
            ("citations unresolved == 2", citations_report.get("unresolved") == 2, citations_report.get("unresolved")),
            ("by_style numeric == 12", by_style.get("numeric") == 12, by_style),
            ("by_style author-year == 4", by_style.get("author-year") == 4, by_style),
            ("by_style latex == 3", by_style.get("latex") == 3, by_style),
            ("range expansion [12-15] -> 4 citations", len(range_hits) == 4, len(range_hits)),
            ("range expansion [4-6] -> 3 citations", len([c for c in citations if c["in_text"] in ("[4-6]", "[4\u20136]")]) == 3),
            ("latex key resolves to R01", len(vaswani_latex) == 1 and vaswani_latex[0]["resolved_ref_id"] == "R01"),
            ("ambiguous latex key -> 2 candidates", len(chen_latex) == 1 and chen_latex[0]["resolution"] == "ambiguous" and len(chen_latex[0]["candidates"]) == 2),
            ("unknown latex key -> unresolved", bool(missing_latex) and missing_latex[0]["resolution"] == "unresolved"),
            ("narrative author-year resolves to R01", len(vaswani_ay) == 1 and vaswani_ay[0]["resolved_ref_id"] == "R01"),
            ("narrative sentence is not cut at 'et al.'", bool(vaswani_ay) and "proposed the Transformer" in vaswani_ay[0]["sentence"]),
            ("ambiguous author-year (Chen, 2022) has 2 candidates", len(chen_ay) == 1 and chen_ay[0]["resolution"] == "ambiguous" and len(chen_ay[0]["candidates"]) == 2),
            ("citation ids sequential C0001..", [c["citation_id"] for c in citations] == ["C%04d" % i for i in range(1, len(citations) + 1)]),
            ("no citation points at a reference-list block", all(c["block_id"] not in {"p0003-b000", "p0003-b001"} for c in citations)),
            ("every citation page/block_id exists in blocks", all((c["page"], c["block_id"]) in block_pairs for c in citations)),
            ("every resolved citation has an existing ref_id", all(c["resolved_ref_id"] in ref_ids for c in citations if c["resolution"] == "resolved")),
            ("every non-resolved citation has no ref_id", all(c["resolved_ref_id"] is None for c in citations if c["resolution"] != "resolved")),
            ("sentences are non-empty and <= 400 chars", all(0 < len(c["sentence"]) <= 400 for c in citations)),
            ("numeric [1] sentence keeps surrounding prose", any("Deep learning" in c["sentence"] for c in citations if c["in_text"] == "[1]")),
            ("citation styles only use the schema enum", {c["style"] for c in citations} <= {"numeric", "author-year", "latex", "other"}),
        ]
        for name, ok, *detail in spec:
            entry = {"name": name, "ok": bool(ok)}
            if not ok and detail:
                entry["detail"] = str(detail[0])[:400]
            checks.append(entry)
            if not ok:
                failed.append(name)

        second = parse_references(work)
        rerun = parse_citations(work)
        extra = [
            ("parse_references is idempotent", second.get("count") == 17, second.get("count")),
            ("parse_citations is idempotent", rerun.get("count") == len(citations), rerun.get("count")),
            ("refs_report keeps both sections after re-parse", isinstance((_load_json(work / REPORT_FILE, default={}) or {}).get("citations"), dict)),
        ]
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            exit_code = main(["refs", "--work", str(work)])
        try:
            cli_payload = json.loads(buffer.getvalue() or "{}")
        except json.JSONDecodeError:
            cli_payload = {}
        extra.append(("CLI 'refs --work' exits 0 and prints JSON", exit_code == 0 and cli_payload.get("count") == 17, (exit_code, buffer.getvalue()[:200])))
        extra.append(("CLI 'refs' did not corrupt references.jsonl", len(load_references(work)) == 17))
        for name, ok, *detail in extra:
            entry = {"name": name, "ok": bool(ok)}
            if not ok and detail:
                entry["detail"] = str(detail[0])[:400]
            checks.append(entry)
            if not ok:
                failed.append(name)

    return {"ok": not failed, "checks": checks, "failed": failed}


# --------------------------------------------------------------------------- CLI
def _emit(payload: dict) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entry point.  Returns 0 on success, 2 on invalid input / failed self-test."""
    parser = argparse.ArgumentParser(prog="irw_refs.py",
                                     description="Parse bibliography entries and in-text citations from an irw work directory.")
    parser.add_argument("--version", action="version", version="irw_refs.py " + MODULE_VERSION)
    parser.add_argument("--self-test", action="store_true", help="run the built-in self test")
    subparsers = parser.add_subparsers(dest="command")
    refs_parser = subparsers.add_parser("refs", help="build references.jsonl / refs_report.json")
    refs_parser.add_argument("--work", required=True, help="work directory")
    refs_parser.add_argument("--section-id", default=None, help="explicit reference section id")
    subparsers.add_parser("cites", help="build citations.jsonl").add_argument("--work", required=True, help="work directory")
    subparsers.add_parser("self-test", help="run the built-in self test")
    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.command == "self-test" or (getattr(args, "self_test", False) and not args.command):
        result = self_test()
        _emit(result)
        return 0 if result.get("ok") else 2
    if args.command in ("refs", "cites"):
        work = Path(args.work)
        if not work.is_dir():
            _emit({"status": "error", "error": "work directory does not exist: %s" % work})
            return 2
        if args.command == "refs":
            report = parse_references(work, ref_section_id=args.section_id)
            _emit(report)
            return 0 if report.get("status") in ("ok", "partial", "unavailable") else 2
        _emit(parse_citations(work))
        return 0
    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())

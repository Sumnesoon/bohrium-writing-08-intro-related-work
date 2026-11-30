#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Fail-closed validator for the ``intro-related-work`` Skill.

This module is the arbiter of ``validation_report.json`` (spec section 2.10).
Its single most important property is **fail-closed**: a missing, empty,
whitespace-only or wrong-typed required field is always an ``error`` and never a
silent pass.  The sibling Skill was rejected because a result with
``answer=""``, ``key_results=[]``, ``evidence=""`` and ``limitations=""`` still
validated ``ok=true``; that must be impossible here.

Public API (spec section 3.3)::

    validate_work(work, case=None, result_path=None) -> dict
    required_violations(obj, schema) -> list[str]
    quote_in_page(work, page, quote) -> bool
    check_contract(case, result) -> list[str]
    self_test() -> dict

Also exported: :func:`normalize` and :func:`contains`, which are re-exported
from the shared text module ``irw_text.py`` when it is importable, so the writer
and the checker provably share one comparison rule.  A local implementation with
the same rule is kept as a fallback and is never silently dropped.

Python 3.9+, standard library only.  No network, no globals with mutable state,
no absolute paths.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import unicodedata
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple

__all__ = [
    "normalize",
    "contains",
    "required_violations",
    "quote_in_page",
    "check_contract",
    "validate_work",
    "self_test",
    "main",
]

VALIDATOR_VERSION = "1.0.0"
REPORT_NAME = "validation_report.json"

# ---------------------------------------------------------------------------
# Text normalization -- shared rule
# ---------------------------------------------------------------------------
# BEGIN local fallback normalizer -------------------------------------------

_LIGATURES = {
    "\ufb00": "ff",
    "\ufb01": "fi",
    "\ufb02": "fl",
    "\ufb03": "ffi",
    "\ufb04": "ffl",
    "\u2018": "'",
    "\u2019": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "-",
    "\u2212": "-",
    "\u00a0": " ",
    "\u2007": " ",
    "\u202f": " ",
    "\u2009": " ",
    "\u200a": " ",
    "\u200b": "",
    "\u200c": "",
    "\u200d": "",
    "\ufeff": "",
    "\u3000": " ",
    "\u00ad": "",
}

_PUNCTUATION = {
    "\uff0c": ",",
    "\u3002": ".",
    "\u3001": ",",
    "\uff1b": ";",
    "\uff1a": ":",
    "\uff1f": "?",
    "\uff01": "!",
    "\uff08": "(",
    "\uff09": ")",
    "\uff3b": "[",
    "\uff3d": "]",
    "\uff5b": "{",
    "\uff5d": "}",
    "\u300a": "<",
    "\u300b": ">",
    "\u300c": '"',
    "\u300d": '"',
    "\u3010": "[",
    "\u3011": "]",
    "\uff05": "%",
    "\uff0b": "+",
    "\uff1d": "=",
    "\uff0d": "-",
    "\uff0f": "/",
    "\uff03": "#",
    "\uff06": "&",
    "\uff0a": "*",
    "\uff20": "@",
    "\uff5c": "|",
    "\uff5e": "~",
    "\uff04": "$",
    "\uff3e": "^",
    "\u2026": "...",
    "\u00b7": ".",
    "\u30fb": ".",
}

_WHITESPACE_RE = re.compile(r"\s+")
_LINEBREAK_HYPHEN_RE = re.compile(
    r"(?<=[A-Za-z\u00c0-\u024f])-\s*\n\s*(?=[a-z\u00c0-\u024f])"
)
_TRANSLATE_TABLE = str.maketrans({**_LIGATURES, **_PUNCTUATION})


def _local_normalize(text: Any) -> str:
    """Local copy of the shared rule (whitespace fold + width/case folding)."""

    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    folded = unicodedata.normalize("NFKC", text)
    folded = folded.translate(_TRANSLATE_TABLE)
    folded = _LINEBREAK_HYPHEN_RE.sub("", folded)
    folded = folded.casefold()
    folded = _WHITESPACE_RE.sub(" ", folded)
    return folded.strip()


def _local_contains(haystack: Any, needle: Any) -> bool:
    """Fail-closed containment: an empty needle is never contained."""

    normalized_needle = _local_normalize(needle)
    if not normalized_needle:
        return False
    return normalized_needle in _local_normalize(haystack)


# END local fallback normalizer ---------------------------------------------

# Prefer the shared normalizer so writer and validator share one rule.
try:  # pragma: no cover - trivial import plumbing
    from irw_text import normalize as _shared_normalize
    from irw_text import contains as _shared_contains
except ImportError:  # pragma: no cover
    from pathlib import Path as _Path

    _here = str(_Path(__file__).resolve().parent)
    if _here not in sys.path:
        sys.path.insert(0, _here)
    try:
        from irw_text import normalize as _shared_normalize
        from irw_text import contains as _shared_contains
    except ImportError:
        _shared_normalize = None
        _shared_contains = None

SHARED_NORMALIZER = _shared_normalize is not None

normalize: Callable[[Any], str] = (
    _shared_normalize if _shared_normalize is not None else _local_normalize
)


def contains(haystack: Any, needle: Any) -> bool:
    """True when ``needle`` occurs in ``haystack`` under the shared rule.

    Delegates to ``irw_text.contains`` when available; otherwise uses the local
    copy of the same rule.  An empty or whitespace-only ``needle`` is never a
    match (fail-closed).
    """

    if _shared_contains is not None:
        return bool(_shared_contains(haystack, needle))
    return _local_contains(haystack, needle)


# ---------------------------------------------------------------------------
# Artifact names
# ---------------------------------------------------------------------------

ARTIFACT_CORE = ("pages.jsonl", "blocks.jsonl", "sections.json", "references.jsonl")
ARTIFACT_OPTIONAL = (
    "citations.jsonl",
    "claims.jsonl",
    "matrix.json",
    "gap.json",
    "contributions.json",
    "uncertainty.json",
)
KNOWN_ARTIFACTS = ARTIFACT_CORE + ARTIFACT_OPTIONAL

REF_ID_PLACEHOLDERS = ("venue", "doi", "arxiv", "url")
_KINDS_LIMITATION = "limitation"
_LABEL_RE = re.compile(
    r"^(?:fig(?:ure)?\.?|tab(?:le)?\.?|eq(?:uation)?\.?|alg(?:orithm)?\.?|sec(?:tion)?\.?)\s*[(\[]?\s*\d+",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# Small IO helpers (atomic, utf-8)
# ---------------------------------------------------------------------------


def _atomic_write_text(path: Path, text: str) -> None:
    """Write ``text`` to ``path`` atomically (temp file + ``os.replace``)."""

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, str(path))
    except BaseException:
        try:
            if os.path.exists(tmp_name):
                os.remove(tmp_name)
        except OSError:
            pass
        raise


def _read_json(path: Path) -> Optional[Any]:
    """Read a JSON file; ``None`` when it does not exist."""

    path = Path(path)
    if not path.is_file():
        return None
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _read_jsonl(path: Path) -> Optional[List[dict]]:
    """Read a JSONL file; ``None`` when it does not exist.

    Raises ``ValueError`` on a malformed line so the caller can fail closed.
    """

    path = Path(path)
    if not path.is_file():
        return None
    rows: List[dict] = []
    with path.open("r", encoding="utf-8") as handle:
        for lineno, line in enumerate(handle, 1):
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"{path.name}:{lineno}: invalid JSON ({exc})")
            if not isinstance(obj, dict):
                raise ValueError(f"{path.name}:{lineno}: expected a JSON object")
            rows.append(obj)
    return rows


def _write_json(path: Path, obj: Any) -> None:
    _atomic_write_text(path, json.dumps(obj, ensure_ascii=False, indent=2) + "\n")


def _write_jsonl(path: Path, rows: Iterable[dict]) -> None:
    payload = "".join(
        json.dumps(row, ensure_ascii=False, sort_keys=False) + "\n" for row in rows
    )
    _atomic_write_text(path, payload)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Report collector
# ---------------------------------------------------------------------------


class _Report:
    """Collects errors / warnings / needs_semantic_review and check counters."""

    def __init__(self) -> None:
        self.errors: List[dict] = []
        self.warnings: List[dict] = []
        self.needs_semantic_review: List[dict] = []
        self.total = 0
        self.passed = 0

    def check(self, ok: bool, code: str, message: str, where: str = "") -> bool:
        self.total += 1
        if ok:
            self.passed += 1
        else:
            self.errors.append({"code": code, "message": message, "where": where})
        return bool(ok)

    def fail(self, code: str, message: str, where: str = "") -> None:
        self.total += 1
        self.errors.append({"code": code, "message": message, "where": where})

    def warn(self, code: str, message: str, where: str = "") -> None:
        self.total += 1
        self.passed += 1
        self.warnings.append({"code": code, "message": message, "where": where})

    def semantic(self, code: str, message: str, where: str = "") -> None:
        self.needs_semantic_review.append(
            {"code": code, "message": message, "where": where}
        )

    def to_dict(self) -> dict:
        return {
            "ok": not self.errors,
            "errors": self.errors,
            "warnings": self.warnings,
            "needs_semantic_review": self.needs_semantic_review,
            "machine_checks": {"total": self.total, "passed": self.passed},
            "generated_at": _now_iso(),
        }


# ---------------------------------------------------------------------------
# JSON-schema-like structural validation (the fail-closed core)
# ---------------------------------------------------------------------------

_KNOWN_TYPES = ("object", "array", "string", "integer", "number", "boolean", "null")


def _type_of(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


def _type_matches(value: Any, want: str) -> bool:
    """Type check with the spec's strictness rules.

    ``bool`` is **not** an ``integer`` (and not a ``number``); a Python ``int``
    *is* a ``number``.
    """

    if want == "object":
        return isinstance(value, dict)
    if want == "array":
        return isinstance(value, list)
    if want == "string":
        return isinstance(value, str)
    if want == "boolean":
        return isinstance(value, bool)
    if want == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if want == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if want == "null":
        return value is None
    return True  # unknown type keyword: never invent a failure


def _join_path(prefix: str, key: str) -> str:
    return f"{prefix}.{key}" if prefix else key


def _walk(
    obj: Any,
    schema: Any,
    path: str,
    required: bool,
    out: List[str],
) -> None:
    if not isinstance(schema, dict):
        return

    want = schema.get("type")
    if isinstance(want, str) and want in _KNOWN_TYPES:
        if not _type_matches(obj, want):
            out.append(
                f"{path or '<root>'}: expected type {want}, got {_type_of(obj)}"
            )
            return

    if required:
        if isinstance(obj, str) and not obj.strip():
            out.append(f"{path or '<root>'}: required string is empty")
            return
        if isinstance(obj, list) and len(obj) == 0:
            out.append(f"{path or '<root>'}: required array is empty")
            return
        if obj is None:
            out.append(f"{path or '<root>'}: required value is null")
            return

    if isinstance(obj, dict):
        raw_props = schema.get("properties")
        props: Dict[str, Any] = raw_props if isinstance(raw_props, dict) else {}
        raw_required = schema.get("required")
        req: List[str] = [k for k in raw_required if isinstance(k, str)] if isinstance(raw_required, list) else []
        if not req and props and raw_required is None:
            # A contract that lists properties but no ``required`` still means
            # "these outputs must exist"; only explicitly optional ones are
            # exempt.  This keeps an under-specified contract fail-closed.
            req = [
                name
                for name, sub in props.items()
                if not (isinstance(sub, dict) and (sub.get("optional") is True or sub.get("required") is False))
            ]
        for key in req:
            if key not in obj:
                out.append(f"{_join_path(path, key)}: required key missing")
        for key, sub in props.items():
            if key in obj:
                _walk(obj[key], sub, _join_path(path, key), key in req, out)
    elif isinstance(obj, list):
        items = schema.get("items")
        if isinstance(items, dict):
            for index, item in enumerate(obj):
                _walk(item, items, f"{path}[{index}]", required, out)


def required_violations(obj: dict, schema: dict) -> list:
    """Recursively report contract violations as human-readable strings.

    Each violation names the JSON path, for example
    ``output_contract.key_results[0].metric: required key missing``.
    """

    out: List[str] = []
    if not isinstance(schema, dict):
        return out
    _walk(obj, schema, "", True, out)
    return out


def _coerce_schema(raw: Any) -> Optional[dict]:
    """Accept a real schema, a plain field map, or a list of field names."""

    if raw is None:
        return None
    if isinstance(raw, list):
        return {
            "type": "object",
            "required": [str(x) for x in raw],
            "properties": {str(x): {} for x in raw},
        }
    if not isinstance(raw, dict):
        return None
    if "type" in raw or "properties" in raw or "required" in raw:
        schema = dict(raw)
        if not isinstance(schema.get("required"), (list, type(None))):
            schema["required"] = []
        return schema
    # Plain field map: {"answer": "string"|{"type": ...}, ...}
    props: Dict[str, Any] = {}
    for key, value in raw.items():
        if not isinstance(key, str):
            continue
        if isinstance(value, dict):
            props[key] = value
        elif isinstance(value, str) and value in _KNOWN_TYPES:
            props[key] = {"type": value}
        else:
            props[key] = {}
    return {
        "type": "object",
        "required": sorted(props.keys()),
        "properties": props,
    }


def _contract_paths(case: dict, result: dict) -> Tuple[Optional[dict], dict, str]:
    schema = _coerce_schema(case.get("output_contract"))
    if schema is None:
        return None, result, "output_contract"
    props = schema.get("properties") if isinstance(schema.get("properties"), dict) else {}
    if isinstance(result.get("output_contract"), dict) and "output_contract" not in props:
        return schema, result["output_contract"], "output_contract"
    return schema, result, "output_contract"


def _is_empty_violation(violation: str) -> bool:
    return (
        "required string is empty" in violation
        or "required array is empty" in violation
        or "required key missing" in violation
        or "required value is null" in violation
    )


def check_contract(case: dict, result: dict) -> list:
    """Strictly check ``result`` against ``case["output_contract"]``.

    Returns a list of violation strings (empty list means the contract is
    satisfied).  Absent, empty, whitespace-only and wrongly-typed values are all
    violations -- there is no lenient mode.
    """

    if not isinstance(case, dict) or not isinstance(result, dict):
        return ["output_contract: case and result must both be JSON objects"]
    schema, obj, prefix = _contract_paths(case, result)
    if schema is None:
        return []
    out: List[str] = []
    _walk(obj, schema, prefix, True, out)
    return out


# ---------------------------------------------------------------------------
# Artifact loading
# ---------------------------------------------------------------------------


def _load_artifacts(work: Path, report: _Report) -> dict:
    work = Path(work)
    present = [name for name in KNOWN_ARTIFACTS if (work / name).is_file()]
    if not present:
        report.fail(
            "WORK_EMPTY",
            "no known work artifact found; there is nothing trustworthy to validate",
            str(work.name),
        )
    else:
        foreach = ARTIFACT_CORE + ARTIFACT_OPTIONAL
        for name in foreach:
            if name not in present:
                report.warn(
                    "ARTIFACT_MISSING",
                    f"{name} is absent; checks that depend on it were skipped",
                    name,
                )

    loaded: Dict[str, Any] = {}
    for name in present:
        path = work / name
        try:
            if name.endswith(".jsonl"):
                loaded[name] = _read_jsonl(path) or []
            else:
                loaded[name] = _read_json(path)
        except (ValueError, OSError) as exc:
            loaded[name] = [] if name.endswith(".jsonl") else None
            report.fail("ARTIFACT_UNREADABLE", f"cannot read {name}: {exc}", name)
    return loaded


def _as_list(value: Any) -> List[dict]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def _sections_of(sections_doc: Any) -> List[dict]:
    if isinstance(sections_doc, dict):
        return _as_list(sections_doc.get("sections"))
    return _as_list(sections_doc)


def _index_by(rows: Sequence[dict], key: str) -> Dict[str, dict]:
    index: Dict[str, dict] = {}
    for row in rows:
        value = row.get(key)
        if isinstance(value, str) and value and value not in index:
            index[value] = row
    return index


def _resolve_case(work: Path, case: Any) -> Tuple[Optional[dict], str]:
    if isinstance(case, dict):
        return case, "argument"
    if case is not None:
        path = Path(case)
        try:
            obj = _read_json(path)
        except (ValueError, OSError):
            return None, "unreadable"
        return (obj, path.name) if isinstance(obj, dict) else (None, "invalid")
    path = Path(work) / "case.json"
    if path.is_file():
        try:
            obj = _read_json(path)
        except (ValueError, OSError):
            return None, "unreadable"
        return (obj, "case.json") if isinstance(obj, dict) else (None, "invalid")
    return None, "absent"


def _resolve_result(
    work: Path, result_path: Any
) -> Tuple[Optional[Path], Optional[Any]]:
    """Locate the assembled result to check.

    When the caller names a path explicitly, that path is the answer: a missing file
    returns ``(None, None)`` rather than silently falling through to some other
    ``result.json``.  Falling through would let a stale placeholder be checked while
    the caller believes its own candidate was validated.
    """

    if result_path is not None:
        explicit = Path(result_path)
        if not explicit.is_file():
            return None, None
        try:
            return explicit, _read_json(explicit)
        except (ValueError, OSError):
            return explicit, None

    work = Path(work)
    candidates: List[Path] = [
        work.parent / "output" / "result.json",
        work / "output" / "result.json",
        work / "result.json",
    ]
    for candidate in candidates:
        if candidate.is_file():
            try:
                return candidate, _read_json(candidate)
            except (ValueError, OSError):
                return candidate, None
    return None, None


def _assemble_result(loaded: dict) -> dict:
    """Best-effort assembly of the output object from work artifacts."""

    return {
        "sections": loaded.get("sections"),
        "references": loaded.get("references.jsonl") or [],
        "citations": loaded.get("citations.jsonl") or [],
        "claims": loaded.get("claims.jsonl") or [],
        "matrix": loaded.get("matrix.json"),
        "gap": loaded.get("gap.json"),
        "contributions": loaded.get("contributions.json"),
        "uncertainty": loaded.get("uncertainty.json"),
    }


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def _check_duplicates(report: _Report, name: str, rows: Sequence[dict], key: str) -> None:
    seen: Dict[str, int] = {}
    for row in rows:
        value = row.get(key)
        if isinstance(value, str) and value:
            seen[value] = seen.get(value, 0) + 1
    duplicates = sorted(k for k, count in seen.items() if count > 1)
    if not duplicates:
        report.check(True, "DUPLICATE_ID", f"no duplicate {key}", name)
        return
    for dup in duplicates:
        report.fail(
            "DUPLICATE_ID",
            f"duplicate {key} {dup!r} appears {seen[dup]} times",
            name,
        )


def _check_claim_anchors(report: _Report, pages: Dict[int, str], claims: List[dict]) -> None:
    for claim in claims:
        claim_id = claim.get("claim_id") or "<unnamed>"
        anchors = claim.get("anchors")
        if not isinstance(anchors, list) or not anchors:
            report.fail(
                "ANCHOR_NOT_FOUND",
                f"claim {claim_id!r} has no anchors; a claim without a page anchor cannot be verified",
                f"claims.jsonl#{claim_id}",
            )
            continue
        for index, anchor in enumerate(anchors):
            where = f"claims.jsonl#{claim_id}.anchors[{index}]"
            if not isinstance(anchor, dict):
                report.fail("ANCHOR_NOT_FOUND", "anchor is not an object", where)
                continue
            page = _to_page(anchor.get("page"))
            quote = anchor.get("quote")
            found = _quote_in_text(pages, page, quote)
            report.check(
                found,
                "ANCHOR_NOT_FOUND",
                f"anchor quote not found on page {page}: {_preview(quote)}",
                where,
            )
            if found and len(normalize(quote)) < 8:
                report.semantic(
                    "SEMANTIC_ANCHOR_SHORT",
                    f"anchor quote is very short ({_preview(quote)}); a machine cannot judge whether it supports the claim",
                    where,
                )


def _check_cited_work(report: _Report, claims: List[dict], ref_ids: set) -> None:
    for claim in claims:
        if claim.get("kind") != "cited_work":
            continue
        claim_id = claim.get("claim_id") or "<unnamed>"
        where = f"claims.jsonl#{claim_id}"
        subject = claim.get("subject_ref_id")
        if not isinstance(subject, str) or not subject.strip():
            report.fail(
                "CLAIM_CITED_WORK_NO_SUBJECT",
                "cited_work claim has no non-empty subject_ref_id",
                where,
            )
            continue
        report.check(
            subject in ref_ids,
            "CLAIM_CITED_WORK_NO_SUBJECT",
            f"subject_ref_id {subject!r} is not present in references.jsonl",
            where,
        )
        citations = claim.get("citations")
        if not isinstance(citations, list) or not citations:
            report.warn(
                "CLAIM_CITED_WORK_NO_CITATIONS",
                "cited_work claim has an empty citations list (spec 2.6 requires at least one)",
                where,
            )
        if claim.get("support") in ("inferred", "author_judgment"):
            report.semantic(
                "SEMANTIC_CLAIM_SUPPORT",
                f"claim support is {claim.get('support')!r}; the link to the cited work needs human reading",
                where,
            )


def _check_citations(report: _Report, citations: List[dict], ref_ids: set) -> None:
    unresolved: List[str] = []
    for citation in citations:
        citation_id = citation.get("citation_id") or "<unnamed>"
        where = f"citations.jsonl#{citation_id}"
        resolution = citation.get("resolution")
        resolved = citation.get("resolved_ref_id")
        if isinstance(resolved, str) and resolved.strip():
            report.check(
                resolved in ref_ids,
                "CITATION_UNRESOLVED_REF",
                f"resolved_ref_id {resolved!r} is not present in references.jsonl",
                where,
            )
        elif resolved is not None and not (isinstance(resolved, str) and not resolved.strip()):
            report.fail(
                "CITATION_UNRESOLVED_REF",
                f"resolved_ref_id has an unexpected value {resolved!r}",
                where,
            )
        if resolution == "resolved":
            if not isinstance(resolved, str) or not resolved.strip():
                report.fail(
                    "CITATION_UNRESOLVED_REF",
                    "resolution is 'resolved' but resolved_ref_id is empty",
                    where,
                )
            else:
                report.check(True, "CITATION_UNRESOLVED_REF", "citation resolved", where)
        if resolution != "resolved":
            unresolved.append(str(citation_id))
        if resolution == "ambiguous":
            report.semantic(
                "SEMANTIC_CITATION_AMBIGUOUS",
                "citation resolution is 'ambiguous'; the intended reference needs a human decision",
                where,
            )
    if unresolved:
        report.warn(
            "CITATION_UNRESOLVED",
            f"{len(unresolved)} citation(s) are not resolved: {', '.join(unresolved[:20])}",
            "citations.jsonl",
        )


def _check_matrix(report: _Report, matrix: Any, ref_ids: set) -> None:
    if not isinstance(matrix, dict):
        if matrix is None:
            return
        report.fail("MATRIX_UNKNOWN_REF", "matrix.json is not a JSON object", "matrix.json")
        return
    groups = matrix.get("groups")
    if not isinstance(groups, list):
        report.fail("MATRIX_EMPTY_GROUP", "matrix.json has no groups list", "matrix.json")
        return
    for group in groups:
        if not isinstance(group, dict):
            report.fail("MATRIX_EMPTY_GROUP", "group is not an object", "matrix.json")
            continue
        group_id = group.get("group_id") or "<unnamed>"
        gwhere = f"matrix.json#{group_id}"
        members = group.get("members")
        if not isinstance(members, list) or not members:
            report.fail(
                "MATRIX_EMPTY_GROUP",
                f"group {group_id!r} has no members",
                gwhere,
            )
            continue
        report.check(True, "MATRIX_EMPTY_GROUP", f"group {group_id} has members", gwhere)
        for index, member in enumerate(members):
            mwhere = f"{gwhere}.members[{index}]"
            if not isinstance(member, dict):
                report.fail("MATRIX_UNKNOWN_REF", "member is not an object", mwhere)
                continue
            ref_id = member.get("ref_id")
            if not isinstance(ref_id, str) or not ref_id.strip():
                report.fail(
                    "MATRIX_UNKNOWN_REF",
                    "member has no ref_id",
                    mwhere,
                )
            else:
                report.check(
                    ref_id in ref_ids,
                    "MATRIX_UNKNOWN_REF",
                    f"member ref_id {ref_id!r} is not present in references.jsonl",
                    mwhere,
                )
            claim_ids = member.get("claim_ids")
            if not isinstance(claim_ids, list) or not claim_ids:
                report.fail(
                    "MATRIX_MEMBER_NO_CLAIM",
                    f"member {ref_id!r} has no claim_ids",
                    mwhere,
                )
            else:
                report.check(True, "MATRIX_MEMBER_NO_CLAIM", "member cites claims", mwhere)
        for extra_ref in group.get("ref_ids") or []:
            if isinstance(extra_ref, str) and extra_ref:
                report.check(
                    extra_ref in ref_ids,
                    "MATRIX_UNKNOWN_REF",
                    f"group ref_id {extra_ref!r} is not present in references.jsonl",
                    gwhere,
                )


def _check_sections(report: _Report, sections: List[dict], block_index: Dict[str, dict]) -> None:
    for section in sections:
        section_id = section.get("section_id") or "<unnamed>"
        where = f"sections.json#{section_id}"
        heading_id = section.get("heading_block_id")
        evidence = section.get("segmentation_evidence")
        if not isinstance(evidence, dict):
            report.fail(
                "SECTION_EVIDENCE_MISMATCH",
                "segmentation_evidence is missing or not an object",
                where,
            )
            continue
        quote = evidence.get("quote")
        if not isinstance(heading_id, str) or not heading_id.strip():
            report.fail(
                "SECTION_EVIDENCE_MISMATCH",
                "heading_block_id is missing",
                where,
            )
            continue
        block = block_index.get(heading_id)
        if block is None:
            report.fail(
                "SECTION_EVIDENCE_MISMATCH",
                f"heading_block_id {heading_id!r} is not present in blocks.jsonl",
                where,
            )
            continue
        block_text = block.get("text")
        matched = contains(block_text, quote)
        report.check(
            matched,
            "SECTION_EVIDENCE_MISMATCH",
            f"segmentation_evidence.quote {_preview(quote)} is not found in the text of heading block {heading_id}",
            where,
        )
        evidence_block = evidence.get("block_id")
        if isinstance(evidence_block, str) and evidence_block and evidence_block != heading_id:
            report.warn(
                "SECTION_EVIDENCE_BLOCK_MISMATCH",
                f"segmentation_evidence.block_id {evidence_block!r} differs from heading_block_id {heading_id!r}",
                where,
            )


def _check_gap(report: _Report, gap: Any, claim_index: Dict[str, dict]) -> None:
    if gap is None:
        return
    if not isinstance(gap, dict):
        report.fail("GAP_DERIVATION_INVALID", "gap.json is not a JSON object", "gap.json")
        return
    strength = gap.get("strength")
    derivation = gap.get("derivation")
    if not isinstance(derivation, list):
        report.fail(
            "GAP_DERIVATION_INVALID",
            "gap.json has no derivation list",
            "gap.json",
        )
        derivation = []
    cited_sources = set()
    for index, item in enumerate(derivation):
        where = f"gap.json#derivation[{index}]"
        if not isinstance(item, dict):
            report.fail("GAP_DERIVATION_INVALID", "derivation entry is not an object", where)
            continue
        limitation_id = item.get("limitation_claim_id")
        if not isinstance(limitation_id, str) or not limitation_id.strip():
            report.fail(
                "GAP_DERIVATION_INVALID",
                "derivation entry has no limitation_claim_id",
                where,
            )
            continue
        claim = claim_index.get(limitation_id)
        if claim is None:
            report.fail(
                "GAP_DERIVATION_INVALID",
                f"limitation_claim_id {limitation_id!r} does not exist in claims.jsonl",
                where,
            )
            continue
        report.check(
            claim.get("kind") == _KINDS_LIMITATION,
            "GAP_DERIVATION_INVALID",
            f"limitation_claim_id {limitation_id!r} has kind {claim.get('kind')!r}, expected 'limitation'",
            where,
        )
        from_ref = item.get("from_ref_id")
        if item.get("cited_here") is True and isinstance(from_ref, str) and from_ref.strip():
            cited_sources.add(from_ref)
    if len(cited_sources) < 2 and strength != "author_judgment":
        report.fail(
            "GAP_DERIVATION_INVALID",
            f"only {len(cited_sources)} distinct from_ref_id with cited_here=true; "
            f"strength must be 'author_judgment' but is {strength!r}",
            "gap.json",
        )
    else:
        report.check(True, "GAP_DERIVATION_INVALID", "gap strength is consistent", "gap.json")
    if strength == "author_judgment":
        report.semantic(
            "SEMANTIC_GAP_STRENGTH",
            "gap strength is 'author_judgment'; whether the gap is defensible needs human judgement",
            "gap.json",
        )
    for index, conflict in enumerate(gap.get("conflicts") or []):
        if isinstance(conflict, dict):
            report.semantic(
                "SEMANTIC_GAP_CONFLICT",
                f"conflicting conclusions reported: {_preview(conflict.get('description'))}",
                f"gap.json#conflicts[{index}]",
            )
    covered = gap.get("covered_by_our_work")
    if isinstance(covered, dict):
        for claim_id in covered.get("claim_ids") or []:
            if isinstance(claim_id, str) and claim_id and claim_id not in claim_index:
                report.semantic(
                    "SEMANTIC_GAP_UNKNOWN_CLAIM",
                    f"covered_by_our_work.claim_ids references unknown claim {claim_id!r}",
                    "gap.json",
                )


def _check_contributions(
    report: _Report, contributions_doc: Any, pages: Dict[int, str]
) -> None:
    if contributions_doc is None:
        return
    if isinstance(contributions_doc, dict):
        rows = _as_list(contributions_doc.get("contributions"))
    else:
        rows = _as_list(contributions_doc)
    if not rows:
        report.fail(
            "CONTRIBUTION_NO_EVIDENCE",
            "contributions.json contains no contribution entries",
            "contributions.json",
        )
        return
    for index, contribution in enumerate(rows):
        contribution_id = contribution.get("id") or f"#{index}"
        where = f"contributions.json#{contribution_id}"
        evidence = contribution.get("body_evidence")
        if not isinstance(evidence, list) or not evidence:
            report.fail(
                "CONTRIBUTION_NO_EVIDENCE",
                f"contribution {contribution_id!r} has no body_evidence",
                where,
            )
            continue
        verified = False
        for ev_index, item in enumerate(evidence):
            if not isinstance(item, dict):
                continue
            page = _to_page(item.get("page"))
            if _quote_in_text(pages, page, item.get("quote")):
                verified = True
            else:
                report.fail(
                    "CONTRIBUTION_NO_EVIDENCE",
                    f"body_evidence[{ev_index}] quote not found on page {page}: {_preview(item.get('quote'))}",
                    f"{where}.body_evidence[{ev_index}]",
                )
            kind = item.get("kind")
            ref = item.get("ref")
            if kind and kind != "section" and not _is_checkable_label(ref):
                report.warn(
                    "CONTRIBUTION_BAD_REF_LABEL",
                    f"body_evidence[{ev_index}] kind={kind!r} needs a checkable label such as 'Fig. 2'; got {ref!r}",
                    f"{where}.body_evidence[{ev_index}]",
                )
        if not verified:
            report.fail(
                "CONTRIBUTION_NO_EVIDENCE",
                f"contribution {contribution_id!r} has no body_evidence quote that could be located",
                where,
            )
        else:
            report.check(True, "CONTRIBUTION_NO_EVIDENCE", "contribution has located evidence", where)


def _is_checkable_label(ref: Any) -> bool:
    return isinstance(ref, str) and bool(_LABEL_RE.match(ref.strip()))


def _metadata_complete(ref: dict) -> bool:
    authors = ref.get("authors")
    ok_authors = isinstance(authors, list) and any(
        isinstance(a, str) and a.strip() for a in authors
    )
    year = ref.get("year")
    ok_year = year is not None and year != ""
    title = ref.get("title")
    ok_title = isinstance(title, str) and bool(title.strip())
    ok_ident = any(
        isinstance(ref.get(key), str) and ref.get(key, "").strip()
        for key in REF_ID_PLACEHOLDERS
    )
    return bool(ok_authors and ok_year and ok_title and ok_ident)


def _check_references(report: _Report, refs: List[dict]) -> None:
    incomplete: List[str] = []
    for ref in refs:
        ref_id = ref.get("ref_id") or "<unnamed>"
        where = f"references.jsonl#{ref_id}"
        status = ref.get("metadata_status")
        if status not in ("complete", "partial", "missing"):
            report.fail(
                "REF_METADATA_LIE",
                f"metadata_status has an unknown value {status!r}",
                where,
            )
        complete = _metadata_complete(ref)
        if status == "complete":
            report.check(
                complete,
                "REF_METADATA_LIE",
                "metadata_status is 'complete' but authors/year/title/identifier are not all present",
                where,
            )
        elif complete:
            report.warn(
                "REF_METADATA_UNDERSTATED",
                f"metadata_status is {status!r} although the complete fields are present",
                where,
            )
        if status != "complete":
            incomplete.append(str(ref_id))
        missing = ref.get("missing_fields")
        if complete and isinstance(missing, list) and missing:
            report.warn(
                "REF_MISSING_FIELDS_STALE",
                f"missing_fields is non-empty ({missing!r}) although the record is complete",
                where,
            )
    if incomplete:
        report.warn(
            "REF_METADATA_INCOMPLETE",
            f"{len(incomplete)} reference(s) with metadata_status != 'complete': "
            f"{', '.join(incomplete[:50])}",
            "references.jsonl",
        )


def _check_uncertainty(report: _Report, uncertainty: Any) -> None:
    if uncertainty is None:
        return
    entries: List[Any]
    if isinstance(uncertainty, list):
        entries = uncertainty
    elif isinstance(uncertainty, dict):
        nested = uncertainty.get("entries")
        entries = nested if isinstance(nested, list) else [uncertainty]
    else:
        entries = [uncertainty]
    labeled: List[str] = []
    for index, entry in enumerate(entries):
        if isinstance(entry, dict):
            label = (
                entry.get("id")
                or entry.get("uncertainty_id")
                or entry.get("key")
                or entry.get("question")
                or entry.get("topic")
                or f"#{index}"
            )
        else:
            label = f"#{index}"
        labeled.append(str(label))
    report.warn(
        "UNCERTAINTY_PRESENT",
        f"uncertainty.json records {len(entries)} unresolved item(s): {', '.join(labeled[:20])}",
        "uncertainty.json",
    )
    for label in labeled:
        report.semantic(
            "SEMANTIC_UNCERTAINTY",
            f"uncertainty entry {label!r} needs human/semantic resolution",
            "uncertainty.json",
        )


def _check_claim_status(report: _Report, claims: List[dict]) -> None:
    needs_review = [
        str(claim.get("claim_id") or "<unnamed>")
        for claim in claims
        if claim.get("status") == "needs_review"
    ]
    if needs_review:
        report.warn(
            "CLAIM_NEEDS_REVIEW",
            f"{len(needs_review)} claim(s) with status 'needs_review': "
            f"{', '.join(needs_review[:50])}",
            "claims.jsonl",
        )
    for claim in claims:
        if claim.get("status") == "unsupported":
            report.fail(
                "CLAIM_UNSUPPORTED",
                "claim status is 'unsupported'",
                f"claims.jsonl#{claim.get('claim_id') or '<unnamed>'}",
            )


# ---------------------------------------------------------------------------
# Small utilities
# ---------------------------------------------------------------------------


def _to_page(value: Any) -> int:
    if isinstance(value, bool):
        return -1
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return -1
    return -1


def _preview(value: Any, limit: int = 60) -> str:
    text = value if isinstance(value, str) else repr(value)
    text = text.replace("\n", "\\n")
    return text if len(text) <= limit else text[: limit - 3] + "..."


def _page_text_map(pages: List[dict]) -> Dict[int, str]:
    mapping: Dict[int, str] = {}
    for row in pages:
        page = _to_page(row.get("page"))
        if page >= 0 and page not in mapping:
            mapping[page] = row.get("text") if isinstance(row.get("text"), str) else ""
    return mapping


def _quote_in_text(pages: Dict[int, str], page: int, quote: Any) -> bool:
    if page not in pages:
        return False
    return contains(pages[page], quote)


def quote_in_page(work: Path, page: int, quote: str) -> bool:
    """True when ``quote`` occurs on ``page`` under the shared normalizer.

    An empty/unreachable page or an empty quote returns ``False`` -- a missing
    quote never counts as a match.
    """

    work = Path(work)
    try:
        pages = _read_jsonl(work / "pages.jsonl")
    except (ValueError, OSError):
        return False
    if not pages:
        return False
    return _quote_in_text(_page_text_map(pages), _to_page(page), quote)


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------


def validate_work(
    work: Path, case: "dict | None" = None, result_path: Any = None
) -> dict:
    """Validate one work directory and write ``work/validation_report.json``.

    ``case`` may be a parsed case dict or a path to ``case.json``; when it is
    ``None`` the validator reads ``work/case.json`` if present.  ``result_path``
    is an optional override for the assembled ``result.json`` (the CLI's
    ``--result``); by default ``work/../output/result.json`` is used.  The
    report is returned and is also written atomically as UTF-8.
    """

    work = Path(work)
    report = _Report()
    loaded = _load_artifacts(work, report)

    pages = _page_text_map(_as_list(loaded.get("pages.jsonl")))
    blocks = _as_list(loaded.get("blocks.jsonl"))
    sections = _sections_of(loaded.get("sections.json"))
    refs = _as_list(loaded.get("references.jsonl"))
    citations = _as_list(loaded.get("citations.jsonl"))
    claims = _as_list(loaded.get("claims.jsonl"))
    block_index = _index_by(blocks, "block_id")
    claim_index = _index_by(claims, "claim_id")
    ref_ids = {
        row.get("ref_id")
        for row in refs
        if isinstance(row.get("ref_id"), str) and row.get("ref_id")
    }

    # 1. contract -----------------------------------------------------------
    case_obj, case_source = _resolve_case(work, case)
    result_file, result_obj = _resolve_result(work, result_path)
    if case_obj is None:
        report.warn(
            "CONTRACT_UNAVAILABLE",
            f"no output_contract available (case source: {case_source}); "
            "the contract check was skipped",
            "case.json",
        )
    else:
        schema = _coerce_schema(case_obj.get("output_contract"))
        if schema is None:
            report.warn(
                "CONTRACT_UNAVAILABLE",
                "case has no usable output_contract; the contract check was skipped",
                case_source,
            )
        else:
            if result_obj is None or not isinstance(result_obj, dict):
                # No assembled result yet (verify-before-assemble).  The contract cannot be
                # judged from work artifacts, because contract field names are the case's,
                # not ours - so skip it with an explicit warning instead of failing against
                # a synthetic object that could never satisfy the contract.
                report.warn(
                    "RESULT_MISSING",
                    "no assembled result.json yet; the output_contract check was skipped. "
                    "Run `assemble` (which validates its own candidate) before relying on it.",
                    "output_contract",
                )
            else:
                violations = check_contract(case_obj, result_obj)
                empty_like: List[str] = []
                for violation in violations:
                    report.fail("CONTRACT_REQUIRED", violation, "output_contract")
                    if _is_empty_violation(violation):
                        empty_like.append(violation)
                if empty_like:
                    report.fail(
                        "EMPTY_RESULT",
                        "contract-required field(s) are empty or absent: "
                        + "; ".join(empty_like[:20]),
                        "output_contract",
                    )
                # Every violation above is already recorded at its own JSON path, so no
                # aggregate duplicate is emitted here: one defect must produce one error.

    # 2. anchors ------------------------------------------------------------
    _check_claim_anchors(report, pages, claims)

    # 3. cited_work claims --------------------------------------------------
    _check_cited_work(report, claims, ref_ids)

    # 4. citations ----------------------------------------------------------
    _check_citations(report, citations, ref_ids)

    # 5. matrix -------------------------------------------------------------
    _check_matrix(report, loaded.get("matrix.json"), ref_ids)

    # 6. sections -----------------------------------------------------------
    _check_sections(report, sections, block_index)

    # 7. gap ----------------------------------------------------------------
    _check_gap(report, loaded.get("gap.json"), claim_index)

    # 8. contributions ------------------------------------------------------
    _check_contributions(report, loaded.get("contributions.json"), pages)

    # 9. reference metadata -------------------------------------------------
    _check_references(report, refs)

    # 10. duplicate ids -----------------------------------------------------
    _check_duplicates(report, "claims.jsonl", claims, "claim_id")
    _check_duplicates(report, "references.jsonl", refs, "ref_id")
    _check_duplicates(report, "blocks.jsonl", blocks, "block_id")
    _check_duplicates(report, "sections.json", sections, "section_id")
    _check_duplicates(report, "citations.jsonl", citations, "citation_id")

    # warnings / semantic review -------------------------------------------
    _check_claim_status(report, claims)
    _check_uncertainty(report, loaded.get("uncertainty.json"))

    result = report.to_dict()
    _write_json(work / REPORT_NAME, result)
    return result


# ---------------------------------------------------------------------------
# Self test
# ---------------------------------------------------------------------------


class _Assertions:
    def __init__(self) -> None:
        self.checks: List[str] = []
        self.failed: List[str] = []

    def ok(self, label: str, condition: bool, detail: str = "") -> bool:
        if condition:
            self.checks.append(label)
        else:
            self.failed.append(label + (f" :: {detail}" if detail else ""))
        return bool(condition)

    def result(self) -> dict:
        return {
            "ok": not self.failed,
            "checks": self.checks,
            "failed": self.failed,
        }


_PAGE_1 = (
    "1 Introduction\n"
    "Attention mechanisms have become standard. Prior work [1] shows that scaling helps."
)
_PAGE_2 = (
    "2 Related Work\n"
    "The information bottleneck is a classical idea. Informa-\n"
    "tion theory bounds the achievable rate."
)
_PAGE_3 = (
    "3 Method\n"
    "Our approach combines retrieval and reranking. See Table 3 for details."
)


def _build_valid_work(root: Path) -> Path:
    """Build a complete, internally consistent synthetic work set."""

    work = root / "work"
    work.mkdir(parents=True, exist_ok=True)
    (root / "output").mkdir(parents=True, exist_ok=True)

    _write_jsonl(work / "pages.jsonl", [
        {"page": n, "text": t, "char_count": len(t), "source": "host_parser", "render_path": None}
        for n, t in ((1, _PAGE_1), (2, _PAGE_2), (3, _PAGE_3))
    ])
    _write_jsonl(work / "blocks.jsonl", [
        {"block_id": "p0001-b000", "page": 1, "kind": "heading", "text": "1 Introduction", "level": 1, "section_id": "S1"},
        {"block_id": "p0001-b001", "page": 1, "kind": "text", "text": _PAGE_1.split("\n", 1)[1], "level": None, "section_id": "S1"},
        {"block_id": "p0002-b000", "page": 2, "kind": "heading", "text": "2 Related Work", "level": 1, "section_id": "S2"},
        {"block_id": "p0002-b001", "page": 2, "kind": "text", "text": _PAGE_2.split("\n", 1)[1].replace("-\n", "-"), "level": None, "section_id": "S2"},
        {"block_id": "p0003-b000", "page": 3, "kind": "heading", "text": "3 Method", "level": 1, "section_id": "S3"},
        {"block_id": "p0003-b001", "page": 3, "kind": "text", "text": _PAGE_3.split("\n", 1)[1], "level": None, "section_id": "S3"},
    ])
    _write_json(work / "sections.json", {"sections": [
        {"section_id": "S1", "title": "Introduction", "level": 1, "role": "introduction",
         "pdf_page_start": 1, "pdf_page_end": 1, "heading_block_id": "p0001-b000",
         "segmentation_evidence": {"block_id": "p0001-b000", "page": 1, "quote": "1 Introduction"},
         "parent_id": None},
        {"section_id": "S2", "title": "Related Work", "level": 1, "role": "related_work",
         "pdf_page_start": 2, "pdf_page_end": 2, "heading_block_id": "p0002-b000",
         "segmentation_evidence": {"block_id": "p0002-b000", "page": 2, "quote": "2  Related  Work"},
         "parent_id": None},
        {"section_id": "S3", "title": "Method", "level": 1, "role": "method",
         "pdf_page_start": 3, "pdf_page_end": 3, "heading_block_id": "p0003-b000",
         "segmentation_evidence": {"block_id": "p0003-b000", "page": 3, "quote": "3 Method"},
         "parent_id": None},
    ]})
    _write_jsonl(work / "references.jsonl", [
        {"ref_id": "R01", "index": 1, "raw": "Vaswani, A. et al. (2017). Attention is all you need. NeurIPS.",
         "authors": ["Vaswani, A."], "year": 2017, "title": "Attention is all you need", "venue": "NeurIPS",
         "volume": None, "pages": None, "doi": None, "arxiv": None, "url": None, "metadata_status": "complete",
         "missing_fields": [], "page": 1, "block_id": "p0001-b001", "key": "vaswani2017attention"},
        {"ref_id": "R02", "index": 2, "raw": "Tishby, N. et al. (1999). The information bottleneck method.",
         "authors": ["Tishby, N."], "year": 1999, "title": "The information bottleneck method", "venue": None,
         "volume": None, "pages": None, "doi": "10.1/x", "arxiv": None, "url": None, "metadata_status": "complete",
         "missing_fields": [], "page": 2, "block_id": "p0002-b001", "key": "tishby1999information"},
        {"ref_id": "R03", "index": 3, "raw": "Smith, J. (2020). Reranking retrieval. arXiv:2001.00001.",
         "authors": ["Smith, J."], "year": 2020, "title": "Reranking retrieval", "venue": None, "volume": None,
         "pages": None, "doi": None, "arxiv": "2001.00001", "url": None, "metadata_status": "complete",
         "missing_fields": [], "page": 3, "block_id": "p0003-b001", "key": "smith2020reranking"},
    ])
    _write_jsonl(work / "citations.jsonl", [
        {"citation_id": "C001", "in_text": "[1]", "style": "numeric", "page": 1, "block_id": "p0001-b001",
         "section_id": "S1", "sentence": "Prior work [1] shows that scaling helps.",
         "resolved_ref_id": "R01", "resolution": "resolved", "candidates": []},
        {"citation_id": "C002", "in_text": "[2]", "style": "numeric", "page": 2, "block_id": "p0002-b001",
         "section_id": "S2", "sentence": "The information bottleneck is a classical idea.",
         "resolved_ref_id": "R02", "resolution": "resolved", "candidates": []},
    ])
    _write_jsonl(work / "claims.jsonl", [
        {"claim_id": "K001", "kind": "cited_work", "text": "Vaswani 等人提出 Transformer。",
         "subject_ref_id": "R01", "citations": ["C001"], "support": "direct", "status": "verified",
         "anchors": [{"page": 1, "block_id": "p0001-b001", "quote": "Attention mechanisms have become standard."}]},
        {"claim_id": "K002", "kind": "limitation", "text": "信息瓶颈方法假设已知相关变量。",
         "subject_ref_id": "R02", "citations": ["C002"], "support": "direct", "status": "verified",
         "anchors": [{"page": 2, "block_id": "p0002-b001", "quote": "The information bottleneck is a classical idea."}]},
        {"claim_id": "K003", "kind": "limitation", "text": "重排序缺乏理论保证。",
         "subject_ref_id": "R03", "citations": [], "support": "direct", "status": "verified",
         "anchors": [{"page": 3, "block_id": "p0003-b001", "quote": "Our approach combines retrieval and reranking."}]},
        {"claim_id": "K004", "kind": "gap", "text": "现有工作没有联合考虑信息率与重排序。",
         "subject_ref_id": None, "citations": [], "support": "inferred", "status": "verified",
         "anchors": [{"page": 2, "block_id": "p0002-b001", "quote": "classical idea"}]},
        {"claim_id": "K005", "kind": "result", "text": "本文方法在检索上更强。",
         "subject_ref_id": None, "citations": [], "support": "direct", "status": "verified",
         "anchors": [{"page": 3, "block_id": "p0003-b001", "quote": "See Table 3 for details."}]},
    ])
    _write_json(work / "matrix.json", {
        "dimensions": [{"id": "D1", "name": "问题设定", "question": "这篇工作把任务定义成什么？"}],
        "groups": [{"group_id": "G1", "name": "信息瓶颈路线", "dimension_id": "D1", "route": "方法路线描述",
                    "common_limitation": "本组共同局限。", "claim_ids": ["K002"],
                    "members": [{"ref_id": "R01", "dims": {"D1": "序列建模"},
                                 "conclusion": "注意力足以替代循环结构。", "applicability": "长序列",
                                 "limitation": "计算量随长度平方增长。", "claim_ids": ["K001"], "citations": ["C001"]}]}],
    })
    _write_json(work / "gap.json", {
        "gap_statement": "研究空白：缺少同时约束信息率与重排序的方法。",
        "derivation": [
            {"from_ref_id": "R02", "limitation_claim_id": "K002", "cited_here": True,
             "rationale": "该限制说明单一信息率目标不足。"},
            {"from_ref_id": "R03", "limitation_claim_id": "K003", "cited_here": True,
             "rationale": "重排序缺少理论保证。"},
        ],
        "covered_by_our_work": {"claim_ids": ["K005"], "how": "本文联合优化。"},
        "evidence_claim_ids": ["K002", "K003"], "strength": "derived", "conflicts": [],
    })
    _write_json(work / "contributions.json", {"contributions": [
        {"id": "CT1", "text": "提出联合信息率与重排序的方法。", "claim_ids": ["K005"],
         "scope_note": "仅适用于英文检索语料。",
         "body_evidence": [{"kind": "section", "ref": "S3", "section_id": "S3", "page": 3,
                            "quote": "Our approach combines retrieval and reranking.", "claim_id": "K005"}]},
    ]})
    _write_json(work / "uncertainty.json",
                {"entries": [{"id": "U1", "question": "表 3 的数值口径未知。", "why": "原文未说明。"}]})
    _write_json(work / "case.json", {
        "case_id": "demo",
        "output_contract": {
            "type": "object", "required": ["answer", "key_results", "evidence", "limitations"],
            "properties": {
                "answer": {"type": "string"},
                "key_results": {"type": "array", "items": {
                    "type": "object", "required": ["metric", "value", "source"],
                    "properties": {"metric": {"type": "string"}, "value": {"type": "string"},
                                   "source": {"type": "string"}}}},
                "evidence": {"type": "string"},
                "limitations": {"type": "string"},
            },
        },
    })
    _write_json(root / "output" / "result.json", {
        "answer": "本文比较了注意力与信息瓶颈两条相关路线。",
        "key_results": [{"metric": "anchor_count", "value": "5", "source": "claims.jsonl"}],
        "evidence": "每一条结论都带有页码与逐字引文。",
        "limitations": "仅覆盖已解析的三篇参考文献。",
    })
    return work


def _copy_root(source_root: Path, destination_root: Path) -> Path:
    import shutil

    shutil.copytree(str(source_root), str(destination_root), dirs_exist_ok=True)
    return destination_root / "work"


def _package_root(base: Path, name: str) -> Path:
    root = base / name
    root.mkdir(parents=True, exist_ok=True)
    return root


def _mutate_jsonl(path: Path, fn: Callable[[List[dict]], List[dict]]) -> None:
    rows = _read_jsonl(path) or []
    _write_jsonl(path, fn(rows))


def _mutate_json(path: Path, fn: Callable[[Any], Any]) -> None:
    obj = _read_json(path)
    _write_json(path, fn(obj))


def _run_mutation(base_root: Path, tmp: Path, name: str, mutate: Callable[[Path], None]) -> Tuple[dict, Path]:
    root = _package_root(tmp, name)
    work = _copy_root(base_root, root)
    mutate(work)
    return validate_work(work), work


def _error_codes(report: dict) -> set:
    return {e.get("code") for e in report.get("errors", [])}


def self_test() -> dict:
    """Build a valid synthetic work set, then break it one way at a time."""

    assertions = _Assertions()

    # --- shared normalizer contract ---------------------------------------
    assertions.ok(
        'contains("The quick brown fox", "quick brown") is True',
        contains("The quick brown fox", "quick brown") is True,
        repr(contains("The quick brown fox", "quick brown")),
    )
    assertions.ok(
        'contains("The quick brown fox", "  ") is False (empty needle is never a match)',
        contains("The quick brown fox", "  ") is False,
        repr(contains("The quick brown fox", "  ")),
    )
    assertions.ok(
        'contains("The quick brown fox", "") is False',
        contains("The quick brown fox", "") is False,
    )
    assertions.ok(
        "normalize collapses whitespace and folds case",
        normalize("  Hello \n\t World  ") == "hello world",
        repr(normalize("  Hello \n\t World  ")),
    )
    assertions.ok(
        "normalize repairs line-break hyphenation",
        normalize("informa-\ntion") == "information",
        repr(normalize("informa-\ntion")),
    )
    assertions.ok(
        "normalize maps full-width punctuation",
        normalize("结论：可以。") == "结论:可以.",
        repr(normalize("结论：可以。")),
    )

    with tempfile.TemporaryDirectory(prefix="irw_validate_selftest_") as tmp_name:
        tmp = Path(tmp_name)
        base_root = _package_root(tmp, "base")
        base_work = _build_valid_work(base_root)

        report = validate_work(base_work)
        assertions.ok(
            "valid synthetic work set validates ok=True",
            report.get("ok") is True,
            json.dumps(report.get("errors", [])[:5], ensure_ascii=False),
        )
        assertions.ok(
            "valid run performs at least 25 machine checks",
            report.get("machine_checks", {}).get("total", 0) >= 25,
            str(report.get("machine_checks")),
        )
        assertions.ok(
            "valid report is written to work/validation_report.json",
            (base_work / REPORT_NAME).is_file(),
        )
        assertions.ok(
            "valid report has the spec 2.10 keys",
            set(report.keys())
            == {"ok", "errors", "warnings", "needs_semantic_review", "machine_checks", "generated_at"},
            str(sorted(report.keys())),
        )
        assertions.ok(
            "valid run has zero errors",
            report.get("errors") == [],
            json.dumps(report.get("errors", [])[:5], ensure_ascii=False),
        )
        assertions.ok(
            "quote_in_page finds a quote on the right page",
            quote_in_page(base_work, 1, "scaling helps") is True,
        )
        assertions.ok(
            "quote_in_page rejects a quote on the wrong page",
            quote_in_page(base_work, 2, "scaling helps") is False,
        )
        assertions.ok(
            "quote_in_page matches across line-break hyphenation",
            quote_in_page(base_work, 2, "information") is True,
            repr(normalize("Informa-\ntion")),
        )
        assertions.ok(
            "quote_in_page rejects an empty quote",
            quote_in_page(base_work, 1, "   ") is False,
        )

        # --- direct schema unit checks ------------------------------------
        int_schema = {
            "type": "object",
            "required": ["n"],
            "properties": {"n": {"type": "integer"}},
        }
        violations_bool = required_violations({"n": True}, int_schema)
        assertions.ok(
            "required_violations rejects bool where integer is required",
            any("expected type integer" in v for v in violations_bool),
            repr(violations_bool),
        )
        assertions.ok(
            "required_violations accepts int where integer is required",
            required_violations({"n": 3}, int_schema) == [],
        )
        assertions.ok(
            "required_violations accepts int where number is required",
            required_violations({"n": 3}, {"type": "object", "required": ["n"], "properties": {"n": {"type": "number"}}}) == [],
        )
        assertions.ok(
            "required_violations rejects bool where number is required",
            required_violations({"n": False}, {"type": "object", "required": ["n"], "properties": {"n": {"type": "number"}}}) != [],
        )
        nested = required_violations(
            {"key_results": [{"metric": ""}]},
            {
                "type": "object",
                "required": ["key_results"],
                "properties": {
                    "key_results": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "required": ["metric"],
                            "properties": {"metric": {"type": "string"}},
                        },
                    }
                },
            },
        )
        assertions.ok(
            "required_violations names the nested JSON path",
            any("key_results[0].metric" in v and "empty" in v for v in nested),
            repr(nested),
        )
        assertions.ok(
            "required_violations reports a missing required key",
            any("required key missing" in v for v in required_violations({}, int_schema)),
        )
        assertions.ok(
            "required_violations reports an empty required array",
            required_violations(
                {"xs": []},
                {"type": "object", "required": ["xs"], "properties": {"xs": {"type": "array"}}},
            )
            != [],
        )
        assertions.ok(
            "required_violations reports a whitespace-only required string",
            required_violations(
                {"s": "   "},
                {"type": "object", "required": ["s"], "properties": {"s": {"type": "string"}}},
            )
            != [],
        )
        assertions.ok(
            "check_contract returns [] for a satisfied contract",
            check_contract(
                {"output_contract": int_schema},
                {"n": 1},
            )
            == [],
        )
        assertions.ok(
            "check_contract flags an empty required string",
            check_contract(
                {"output_contract": {"type": "object", "required": ["answer"], "properties": {"answer": {"type": "string"}}}},
                {"answer": ""},
            )
            != [],
        )

        # --- mutations -----------------------------------------------------
        def mutate_empty_string(work: Path) -> None:
            _mutate_json(work.parent / "output" / "result.json", lambda o: {**o, "answer": ""})

        def mutate_empty_array(work: Path) -> None:
            _mutate_json(work.parent / "output" / "result.json", lambda o: {**o, "key_results": []})

        def mutate_wrong_type(work: Path) -> None:
            _mutate_json(work.parent / "output" / "result.json", lambda o: {**o, "answer": 1234})

        def mutate_missing_key(work: Path) -> None:
            def drop(obj: Any) -> Any:
                out = dict(obj)
                out.pop("limitations", None)
                return out

            _mutate_json(work.parent / "output" / "result.json", drop)

        def mutate_anchor(work: Path) -> None:
            def change(rows: List[dict]) -> List[dict]:
                for row in rows:
                    if row.get("claim_id") == "K001":
                        row["anchors"] = [{"page": 1, "block_id": "p0001-b001", "quote": "a sentence that is not in the paper"}]
                return rows

            _mutate_jsonl(work / "claims.jsonl", change)

        def mutate_dangling_ref(work: Path) -> None:
            def change(rows: List[dict]) -> List[dict]:
                for row in rows:
                    if row.get("citation_id") == "C001":
                        row["resolved_ref_id"] = "R99"
                return rows

            _mutate_jsonl(work / "citations.jsonl", change)

        def mutate_matrix_ref(work: Path) -> None:
            def change(obj: Any) -> Any:
                obj["groups"][0]["members"][0]["ref_id"] = "R404"
                return obj

            _mutate_json(work / "matrix.json", change)

        def mutate_matrix_empty_group(work: Path) -> None:
            def change(obj: Any) -> Any:
                obj["groups"][0]["members"] = []
                return obj

            _mutate_json(work / "matrix.json", change)

        def mutate_matrix_member_no_claim(work: Path) -> None:
            def change(obj: Any) -> Any:
                obj["groups"][0]["members"][0]["claim_ids"] = []
                return obj

            _mutate_json(work / "matrix.json", change)

        def mutate_section_evidence(work: Path) -> None:
            def change(obj: Any) -> Any:
                obj["sections"][1]["segmentation_evidence"]["quote"] = "completely unrelated heading"
                return obj

            _mutate_json(work / "sections.json", change)

        def mutate_section_heading_block(work: Path) -> None:
            def change(obj: Any) -> Any:
                obj["sections"][0]["heading_block_id"] = "p0009-b999"
                return obj

            _mutate_json(work / "sections.json", change)

        def mutate_gap_strength(work: Path) -> None:
            def change(obj: Any) -> Any:
                obj["derivation"] = [obj["derivation"][0]]
                obj["strength"] = "derived"
                return obj

            _mutate_json(work / "gap.json", change)

        def mutate_gap_claim_kind(work: Path) -> None:
            def change(obj: Any) -> Any:
                obj["derivation"][0]["limitation_claim_id"] = "K001"
                return obj

            _mutate_json(work / "gap.json", change)

        def mutate_contribution_no_evidence(work: Path) -> None:
            def change(obj: Any) -> Any:
                obj["contributions"][0]["body_evidence"] = []
                return obj

            _mutate_json(work / "contributions.json", change)

        def mutate_contribution_bad_quote(work: Path) -> None:
            def change(obj: Any) -> Any:
                obj["contributions"][0]["body_evidence"][0]["quote"] = "not present anywhere"
                return obj

            _mutate_json(work / "contributions.json", change)

        def mutate_metadata_lie(work: Path) -> None:
            def change(rows: List[dict]) -> List[dict]:
                for row in rows:
                    if row.get("ref_id") == "R01":
                        row["venue"] = None
                        row["doi"] = None
                        row["arxiv"] = None
                        row["url"] = None
                        row["metadata_status"] = "complete"
                return rows

            _mutate_jsonl(work / "references.jsonl", change)

        def mutate_duplicate_claim(work: Path) -> None:
            def change(rows: List[dict]) -> List[dict]:
                clone = dict(rows[0])
                rows.append(clone)
                return rows

            _mutate_jsonl(work / "claims.jsonl", change)

        def mutate_cited_work_no_subject(work: Path) -> None:
            def change(rows: List[dict]) -> List[dict]:
                for row in rows:
                    if row.get("claim_id") == "K001":
                        row["subject_ref_id"] = ""
                return rows

            _mutate_jsonl(work / "claims.jsonl", change)

        def mutate_bool_for_integer(work: Path) -> None:
            case_path = work / "case.json"
            case_obj = _read_json(case_path)
            props = case_obj["output_contract"]["properties"]
            props["score"] = {"type": "integer"}
            case_obj["output_contract"]["required"].append("score")
            _write_json(case_path, case_obj)

            def add_score(obj: Any) -> Any:
                out = dict(obj)
                out["score"] = True
                return out

            _mutate_json(work.parent / "output" / "result.json", add_score)

        mutations: List[Tuple[str, Callable[[Path], None], List[str]]] = [
            ("empty required contract string", mutate_empty_string, ["EMPTY_RESULT"]),
            ("empty required contract array", mutate_empty_array, ["EMPTY_RESULT"]),
            ("missing required contract key", mutate_missing_key, ["EMPTY_RESULT", "CONTRACT_REQUIRED"]),
            ("wrong type for contract field", mutate_wrong_type, ["CONTRACT_REQUIRED"]),
            ("bool where integer is required (contract)", mutate_bool_for_integer, ["CONTRACT_REQUIRED"]),
            ("anchor quote not in page", mutate_anchor, ["ANCHOR_NOT_FOUND"]),
            ("dangling resolved_ref_id", mutate_dangling_ref, ["CITATION_UNRESOLVED_REF"]),
            ("matrix ref not in references", mutate_matrix_ref, ["MATRIX_UNKNOWN_REF"]),
            ("matrix group with no member", mutate_matrix_empty_group, ["MATRIX_EMPTY_GROUP"]),
            ("matrix member with no claim_id", mutate_matrix_member_no_claim, ["MATRIX_MEMBER_NO_CLAIM"]),
            ("section evidence mismatch (quote)", mutate_section_evidence, ["SECTION_EVIDENCE_MISMATCH"]),
            ("section heading block missing", mutate_section_heading_block, ["SECTION_EVIDENCE_MISMATCH"]),
            ("gap with 1 source and strength derived", mutate_gap_strength, ["GAP_DERIVATION_INVALID"]),
            ("gap derivation not a limitation claim", mutate_gap_claim_kind, ["GAP_DERIVATION_INVALID"]),
            ("contribution with no evidence", mutate_contribution_no_evidence, ["CONTRIBUTION_NO_EVIDENCE"]),
            ("contribution quote not found", mutate_contribution_bad_quote, ["CONTRIBUTION_NO_EVIDENCE"]),
            ("metadata_status lie", mutate_metadata_lie, ["REF_METADATA_LIE"]),
            ("duplicate claim_id", mutate_duplicate_claim, ["DUPLICATE_ID"]),
            ("cited_work claim without subject", mutate_cited_work_no_subject, ["CLAIM_CITED_WORK_NO_SUBJECT"]),
        ]

        for name, mutate, expected_codes in mutations:
            try:
                mutated_report, mutated_work = _run_mutation(base_root, tmp, name, mutate)
            except Exception as exc:  # pragma: no cover - defensive
                assertions.ok(f"mutation {name!r} does not crash the validator", False, repr(exc))
                continue
            codes = _error_codes(mutated_report)
            assertions.ok(
                f"mutation {name!r} reports {expected_codes}",
                any(code in codes for code in expected_codes),
                f"errors={sorted(c for c in codes if c)}, report_ok={mutated_report.get('ok')}",
            )
            assertions.ok(
                f"mutation {name!r} makes ok False",
                mutated_report.get("ok") is False,
                json.dumps(mutated_report.get("errors", [])[:3], ensure_ascii=False),
            )
            assertions.ok(
                f"mutation {name!r} still writes a report",
                (mutated_work / REPORT_NAME).is_file(),
            )

        # A valid set must keep validating after all that mutation churn.
        assertions.ok(
            "valid work set still ok=True after mutations",
            validate_work(base_work).get("ok") is True,
        )

    return assertions.result()


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="irw_validate.py",
        description="Fail-closed validator for the intro-related-work Skill.",
    )
    parser.add_argument(
        "--self-test",
        action="store_true",
        dest="self_test_flag",
        help="run the built-in self test",
    )
    sub = parser.add_subparsers(dest="command")
    check = sub.add_parser("check", help="validate one work directory")
    check.add_argument("--work", required=True, help="work directory (--work DIR)")
    check.add_argument("--case", default=None, help="path to case.json")
    check.add_argument("--result", default=None, help="path to the assembled result.json")
    sub.add_parser("self-test", help="run the built-in self test")

    args = parser.parse_args(list(argv) if argv is not None else None)

    if args.self_test_flag or args.command == "self-test":
        outcome = self_test()
        print(json.dumps(outcome, ensure_ascii=False, indent=2))
        return 0 if outcome.get("ok") else 2

    if args.command == "check":
        work = Path(args.work)
        if not work.is_dir():
            print(
                json.dumps(
                    {"ok": False, "errors": [{"code": "WORK_NOT_FOUND", "message": f"no such directory: {args.work}", "where": args.work}]},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 2
        try:
            report = validate_work(work, args.case, args.result)
        except (ValueError, OSError) as exc:
            print(
                json.dumps(
                    {"ok": False, "errors": [{"code": "VALIDATION_FAILED", "message": str(exc), "where": str(work)}]},
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 2
        print(json.dumps(report, ensure_ascii=False, indent=2))
        return 0 if report.get("ok") else 2

    parser.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())

"""Shared text normalization for the intro-related-work Skill.

The writer (``irw_extract.py``) and the checker (``irw_validate.py``) must use the
*same* rule, otherwise an anchor that the writer considered a faithful quote can be
rejected by the checker for a cosmetic reason, or a fabricated quote can slip
through.  Both modules import :func:`normalize` from here.

The rule is deliberately conservative: it removes differences that are artefacts of
PDF text extraction (soft hyphens, line-break hyphenation, whitespace runs, full-width
punctuation, ligatures) and keeps everything that carries meaning (words, digits,
punctuation, order).
"""

from __future__ import annotations

import re
import unicodedata

__all__ = ["normalize", "fold", "contains", "SHARED_NORMALIZER_VERSION"]

SHARED_NORMALIZER_VERSION = "1.0.0"

# Ligatures and typographic characters that PDF text layers emit instead of ASCII.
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

# Full-width / CJK punctuation mapped onto its ASCII counterpart so that a quote
# copied from a rendered page still matches the extracted text layer.
_PUNCTUATION = {
    "，": ",",
    "。": ".",
    "、": ",",
    "；": ";",
    "：": ":",
    "？": "?",
    "！": "!",
    "（": "(",
    "）": ")",
    "［": "[",
    "］": "]",
    "｛": "{",
    "｝": "}",
    "《": "<",
    "》": ">",
    "“": '"',
    "”": '"',
    "‘": "'",
    "’": "'",
    "％": "%",
    "＋": "+",
    "＝": "=",
    "－": "-",
    "／": "/",
    "＃": "#",
    "＆": "&",
    "＊": "*",
    "＠": "@",
    "｜": "|",
    "～": "~",
    "＄": "$",
    "＾": "^",
}

# A single regex is faster and keeps the behaviour identical between modules.
_WHITESPACE_RE = re.compile(r"\s+")
# Hyphen used at a line break: "informa-\ntion" -> "information".
_LINEBREAK_HYPHEN_RE = re.compile(r"(?<=[A-Za-z\u00c0-\u024f])-\s*\n\s*(?=[a-z\u00c0-\u024f])")


def _translate(text: str) -> str:
    return text.translate(str.maketrans({**_LIGATURES, **_PUNCTUATION}))


def normalize(text: str) -> str:
    """Return the canonical form used for every quote/anchor comparison.

    Steps, in order:

    1. Unicode NFKC compatibility normalization (folds full-width latin to ASCII).
    2. Ligature / typographic-dash / zero-width substitution.
    3. Line-break hyphenation repair.
    4. Case folding.
    5. Whitespace-run collapse to a single space, then strip.
    """

    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    folded = unicodedata.normalize("NFKC", text)
    folded = _translate(folded)
    folded = _LINEBREAK_HYPHEN_RE.sub("", folded)
    folded = folded.casefold()
    folded = _WHITESPACE_RE.sub(" ", folded)
    return folded.strip()


# Backwards-friendly alias: some callers read better with a shorter name.
fold = normalize


def contains(haystack: str, needle: str) -> bool:
    """True when ``needle`` appears in ``haystack`` under the shared rule.

    An empty needle is never considered contained - an empty quote is a missing
    quote, not a universal match (this is the fail-closed behaviour).
    """

    normalized_needle = normalize(needle)
    if not normalized_needle:
        return False
    return normalized_needle in normalize(haystack)

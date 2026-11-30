"""Self-check for the ``intro-related-work`` Skill package.

Verifies the platform's resource contract before submission:

* every file is a **supported Skill resource type** (extension allowlist);
* at most 50 UTF-8 text files, 500 KB each, 2 MB in total;
* no symlinks;
* every file decodes as UTF-8 (no stray ``.pyc`` / binary blobs);
* ``SKILL.md`` frontmatter carries only ``name`` and ``description``;
* no credential-looking strings and no absolute personal paths.

The extension allowlist exists because the platform's pre-flight rejects a whole submission
over one unsupported resource type. ``.jsonl`` is **not** accepted as a Skill resource - that
was a real rejection ("unsupported Skill resource: claims.example.jsonl") - even though this
Skill writes ``.jsonl`` files at *run time*. Ship examples as ``.json`` and keep run-time
artefacts out of the package.

Run it on the Skill root, or on the ``/app/submission`` directory.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

MAX_FILES = 50
MAX_FILE_BYTES = 500 * 1024
MAX_TOTAL_BYTES = 2 * 1024 * 1024

# Resource types the platform accepts for a Skill package. Anything not listed here - and not
# an explicitly allowed extensionless standard file - is an error, because the pre-flight
# rejects the entire submission rather than skipping the offending file.
ALLOWED_SUFFIXES = {
    ".md", ".txt", ".json", ".py", ".yaml", ".yml",
    ".toml", ".cfg", ".ini", ".csv", ".sh",
}
# Files that are conventionally extensionless and harmless. Keep this list tiny: a type that
# is not provably allowed is better renamed to .txt than guessed at.
ALLOWED_EXTENSIONLESS = {"LICENSE", "NOTICE", "Makefile", "Dockerfile", "requirements"}
# Types that look textual but are rejected as Skill resources (kept for a clear message).
KNOWN_REJECTED_SUFFIXES = {".jsonl", ".ndjson", ".pyc", ".pyo", ".zip", ".tar", ".gz",
                           ".pdf", ".png", ".jpg", ".jpeg", ".parquet", ".npy", ".npz",
                           ".h5", ".pkl", ".so", ".dll", ".db", ".sqlite"}

ALLOWED_FRONTMATTER = {"name", "description"}

SKIP_DIRS = {"__pycache__", ".git", ".mypy_cache", ".pytest_cache", ".ruff_cache"}

_CREDENTIAL_PATTERNS = (
    re.compile(r"(?i)\b(api[_-]?key|secret[_-]?key|access[_-]?token|password)\b\s*[:=]\s*['\"]?[A-Za-z0-9_\-]{12,}"),
    re.compile(r"\b(?:sk|asp|ghp|gho|xox[baprs])-[A-Za-z0-9_\-]{16,}\b"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
)

_PERSONAL_PATH_PATTERNS = (
    re.compile(r"(?i)[A-Z]:\\\\?Users\\\\?[^\\\\/\s]+"),
    re.compile(r"/home/[A-Za-z0-9._-]+/"),
)


def _iter_files(root: Path) -> list[Path]:
    files: list[Path] = []
    for path in sorted(root.rglob("*")):
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.is_symlink():
            files.append(path)
            continue
        if path.is_file():
            files.append(path)
    return files


def check(root: Path) -> dict:
    root = Path(root).expanduser().resolve()
    errors: list[str] = []
    warnings: list[str] = []

    if not root.is_dir():
        return {"ok": False, "errors": [f"not a directory: {root}"], "warnings": []}

    skill_md = root / "SKILL.md"
    if not skill_md.is_file():
        errors.append("SKILL.md is missing from the Skill root")

    files = _iter_files(root)
    text_files: list[dict] = []
    total = 0
    symlinks: list[str] = []

    for path in files:
        relative = path.relative_to(root).as_posix()
        if path.is_symlink():
            symlinks.append(relative)
            continue
        try:
            size = path.stat().st_size
        except OSError as exc:
            errors.append(f"{relative}: cannot stat ({exc})")
            continue
        total += size
        if size > MAX_FILE_BYTES:
            errors.append(f"{relative}: {size} bytes exceeds the 500 KB per-file limit")
        if path.suffix == ".pyc":
            errors.append(f"{relative}: compiled bytecode must not be packaged")

        # Resource-type gate. The platform pre-flight rejects the whole submission over one
        # unsupported type, so this must be an error here too, never a warning.
        suffix = path.suffix.lower()
        unsupported: list[str] = []
        if suffix:
            if suffix in KNOWN_REJECTED_SUFFIXES:
                unsupported.append(
                    f"{relative}: '{suffix}' is not accepted as a Skill resource "
                    "(run-time artefacts belong in work/, not in the package)"
                )
            elif suffix not in ALLOWED_SUFFIXES:
                unsupported.append(f"{relative}: unsupported Skill resource type '{suffix}'")
        elif path.name not in ALLOWED_EXTENSIONLESS:
            unsupported.append(
                f"{relative}: extensionless file is not a recognised standard file "
                f"(rename it to .txt, or use one of {sorted(ALLOWED_EXTENSIONLESS)})"
            )
        errors.extend(unsupported)

        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            errors.append(f"{relative}: not decodable as UTF-8 (non-text resource)")
            continue
        text_files.append({"path": relative, "bytes": size, "suffix": suffix or None})
        for pattern in _CREDENTIAL_PATTERNS:
            if pattern.search(text):
                errors.append(f"{relative}: looks like it contains a credential")
                break
        for pattern in _PERSONAL_PATH_PATTERNS:
            match = pattern.search(text)
            if match and relative not in {"USAGE.md", "README.md", "SKILL.md"}:
                warnings.append(f"{relative}: contains an absolute personal path ({match.group(0)})")
                break

    if symlinks:
        errors.append(f"symlinks are not allowed: {symlinks}")
    if len(text_files) > MAX_FILES:
        errors.append(f"{len(text_files)} text files exceeds the {MAX_FILES}-file limit")
    if total > MAX_TOTAL_BYTES:
        errors.append(f"{total} bytes exceeds the {MAX_TOTAL_BYTES}-byte total limit")

    frontmatter: dict[str, str] = {}
    if skill_md.is_file():
        raw = skill_md.read_text(encoding="utf-8")
        if not raw.startswith("---"):
            errors.append("SKILL.md does not start with YAML frontmatter")
        else:
            end = raw.find("\n---", 3)
            if end < 0:
                errors.append("SKILL.md frontmatter is not terminated with ---")
            else:
                block = raw[3:end]
                key = None
                for line in block.splitlines():
                    if not line.strip() or line.lstrip().startswith("#"):
                        continue
                    if re.match(r"^[A-Za-z_][A-Za-z0-9_-]*\s*:", line):
                        key = line.split(":", 1)[0].strip()
                        frontmatter[key] = ""
                    elif key is not None:
                        frontmatter[key] += " " + line.strip()
                unexpected = set(frontmatter) - ALLOWED_FRONTMATTER
                if unexpected:
                    errors.append(f"SKILL.md frontmatter has unexpected keys: {sorted(unexpected)}")
                missing = ALLOWED_FRONTMATTER - set(frontmatter)
                if missing:
                    errors.append(f"SKILL.md frontmatter is missing: {sorted(missing)}")
                name = frontmatter.get("name", "").strip()
                if name and not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*", name):
                    errors.append(f"SKILL.md name '{name}' should be lower-case kebab-case")
                description = frontmatter.get("description", "").strip()
                if len(description) < 60:
                    errors.append("SKILL.md description is too short to trigger reliably")
                if root.name != name and root.name not in {"submission", "weekly-skill"}:
                    warnings.append(
                        f"directory name '{root.name}' differs from Skill name '{name}' "
                        "(harmless when the platform renames the install directory)"
                    )

    report = {
        "ok": not errors,
        "root": str(root),
        "text_files": len(text_files),
        "total_bytes": total,
        "limits": {"files": MAX_FILES, "file_bytes": MAX_FILE_BYTES, "total_bytes": MAX_TOTAL_BYTES},
        "frontmatter": frontmatter,
        "errors": errors,
        "warnings": warnings,
        "files": text_files,
    }
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="check the Skill package against the resource limits")
    parser.add_argument("root", nargs="?", default=".", help="Skill root directory")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args(argv)

    report = check(Path(args.root))
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(
            f"package: {report['text_files']} text files / {report['total_bytes']} bytes, "
            f"ok={report['ok']}"
        )
        for error in report["errors"]:
            print(f"  ERROR {error}")
        for warning in report["warnings"]:
            print(f"  warn  {warning}")
    return 0 if report["ok"] else 2


if __name__ == "__main__":
    raise SystemExit(main())

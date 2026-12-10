#!/usr/bin/env python3
"""Validate make-the-film skill structure, frontmatter, links, line endings, and hygiene."""
from __future__ import annotations

import pathlib
import re
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / "skills" / "make-the-film"
REQUIRED_FILES = [
    ROOT / "README.md",
    ROOT / "LICENSE",
    ROOT / "CONTRIBUTING.md",
    ROOT / "SECURITY.md",
    ROOT / "CHANGELOG.md",
    SKILL_DIR / "SKILL.md",
    SKILL_DIR / "TOOLING.md",
]

TEXT_EXTS = {".md", ".py", ".yml", ".yaml", ".json", ".txt"}
TEXT_NAMES = {"LICENSE", ".gitignore", ".gitattributes"}
# Local folders that are never part of the repository (see .gitignore).
SKIP_DIRS = {".git", ".venv", "node_modules", "__pycache__", "renders", "out", "work"}

# Guard against accidental local paths or credentials slipping into tracked files.
HYGIENE_PATTERNS = [
    (re.compile(r"[A-Za-z]:\\Users\\", re.I), "Windows user path"),
    (re.compile(r"/Users/[A-Za-z0-9._-]+/"), "macOS user path"),
    (re.compile(r"/home/[A-Za-z0-9._-]+/"), "Linux home path"),
    (re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"), "GitHub token"),
    (re.compile(r"BEGIN (RSA |EC |OPENSSH )?PRIVATE KEY"), "private key block"),
]

LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")
SRC_RE = re.compile(r"""(?:src|href)=["']([^"'#]+)(?:#[^"']*)?["']""")


def check_frontmatter(skill_md: pathlib.Path, errors: list[str]) -> None:
    text = skill_md.read_text(encoding="utf-8")
    if not text.startswith("---\n"):
        errors.append("SKILL.md must start with YAML frontmatter (---)")
        return
    parts = text.split("---\n", 2)
    if len(parts) < 3:
        errors.append("SKILL.md YAML frontmatter is not closed")
        return
    fm = parts[1]
    name_m = re.search(r"^name:\s*(\S+)\s*$", fm, re.M)
    desc_m = re.search(r"^description:\s*(.+)$", fm, re.M)
    if not name_m or name_m.group(1) != "make-the-film":
        errors.append("SKILL.md frontmatter must declare 'name: make-the-film'")
    if not desc_m or len(desc_m.group(1).strip()) < 20:
        errors.append("SKILL.md frontmatter must include a descriptive 'description'")


def check_line_count_sync(skill_md: pathlib.Path, readme_md: pathlib.Path, errors: list[str]) -> None:
    actual = len(skill_md.read_text(encoding="utf-8").splitlines())
    readme = readme_md.read_text(encoding="utf-8")
    pattern = re.compile(
        r"SKILL\.md(?::\s*|-)(\d+)(?:%20|\s+)lines"
        r"|\b(\d+)-line\b"
        r"|\bcomplete\s+at\s+(\d+)\s+lines\b"
    )
    for m in pattern.finditer(readme):
        claimed = int(m.group(1) or m.group(2) or m.group(3))
        if claimed != actual:
            errors.append(
                f"README.md claims SKILL.md is {claimed} lines, but actual count is {actual}"
            )


def check_files(errors: list[str]) -> None:
    for req in REQUIRED_FILES:
        if not req.is_file():
            errors.append(f"Missing required file: {req.relative_to(ROOT)}")

    for path in sorted(ROOT.rglob("*")):
        if not path.is_file() or SKIP_DIRS.intersection(path.relative_to(ROOT).parts):
            continue
        is_text = path.suffix.lower() in TEXT_EXTS or path.name in TEXT_NAMES
        if not is_text:
            continue
        raw = path.read_bytes()
        rel = path.relative_to(ROOT)
        if b"\r\n" in raw:
            errors.append(f"CRLF line endings found in {rel}")
        text = raw.decode("utf-8")
        if path != pathlib.Path(__file__).resolve():
            for rx, label in HYGIENE_PATTERNS:
                if rx.search(text):
                    errors.append(f"Hygiene check failed ({label}) in {rel}")
        if path.suffix.lower() == ".md":
            for target in list(LINK_RE.findall(text)) + list(SRC_RE.findall(text)):
                if target.startswith(("http://", "https://", "mailto:")):
                    continue
                resolved = (path.parent / target).resolve()
                if not resolved.exists():
                    errors.append(f"Broken relative link '{target}' in {rel}")


def main() -> int:
    errors: list[str] = []
    check_files(errors)
    skill_md = SKILL_DIR / "SKILL.md"
    readme_md = ROOT / "README.md"
    if skill_md.is_file():
        check_frontmatter(skill_md, errors)
    if skill_md.is_file() and readme_md.is_file():
        check_line_count_sync(skill_md, readme_md, errors)
    if errors:
        print("FAIL:")
        for e in errors:
            print(f" - {e}")
        return 1
    print("PASS: make-the-film skill validation succeeded.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

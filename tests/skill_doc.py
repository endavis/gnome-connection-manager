"""Read the shared workflow skills as structure: frontmatter, sections and commands.

Tests for a skill use these helpers to check what a program or another file relies on
(a command, a path, a section, a field name). They do not check how a sentence is worded:
a reworded sentence must not fail a test, and a wording test does not notice a changed
meaning (#1486).
"""

from __future__ import annotations

import re
import textwrap
from pathlib import Path

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
SKILLS_DIR = REPO_ROOT / ".agents" / "skills"

_SHELL_LANGS = frozenset({"bash", "sh", "shell", "console"})
_FENCE = re.compile(
    r"^(?P<indent>[ \t]*)```(?P<lang>\w*)[^\n]*\n(?P<body>.*?)^(?P=indent)```", re.S | re.M
)
_INLINE = re.compile(r"`([^`\n]+)`")
_HEADING = re.compile(r"^(#+) (.+)$")


def skill_path(name: str) -> Path:
    """Return the source file of the shared skill *name*."""
    return SKILLS_DIR / name / "SKILL.md"


def skill_text(name: str) -> str:
    """Return the source text of the shared skill *name*."""
    return skill_path(name).read_text(encoding="utf-8")


def frontmatter(text: str) -> dict[str, object]:
    """Return the YAML frontmatter of *text*."""
    match = re.match(r"---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, "no YAML frontmatter"
    data = yaml.safe_load(match.group(1))
    assert isinstance(data, dict)
    return data


def section(text: str, heading: str) -> str:
    """Return the section whose heading starts with *heading*, such as ``### Step 3:``.

    It ends at the next heading of the same or a higher level. Lines in a fenced block are
    not headings.
    """
    level = len(heading) - len(heading.lstrip("#"))
    found: list[str] | None = None
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
        match = None if in_fence else _HEADING.match(line)
        if match and found is not None and len(match.group(1)) <= level:
            break
        if found is None and match and line.startswith(heading):
            found = []
        if found is not None:
            found.append(line)
    assert found is not None, f"no section {heading!r}"
    return "\n".join(found)


def shell_lines(text: str) -> list[str]:
    """Return the commands in the fenced shell blocks of *text*, continuation lines joined."""
    lines: list[str] = []
    for match in _FENCE.finditer(text):
        if match["lang"] in _SHELL_LANGS:
            body = re.sub(r"[ \t]*\\\n\s*", " ", match["body"])
            lines += [s for line in body.splitlines() if (s := line.strip()) and s[0] != "#"]
    return lines


def fenced_blocks(text: str, lang: str) -> list[str]:
    """Return the fenced blocks of *text* marked *lang*, without their indentation."""
    return [textwrap.dedent(m["body"]) for m in _FENCE.finditer(text) if m["lang"] == lang]


def position(commands: list[str], part: str) -> int:
    """Return the index of the first of *commands* that contains *part*."""
    found = [i for i, command in enumerate(commands) if part in command]
    assert found, f"no command contains {part!r}"
    return found[0]


def prose(text: str) -> str:
    """Return *text* without its fenced blocks."""
    return _FENCE.sub("", text)


def code_spans(text: str) -> list[str]:
    """Return the inline code of *text*, outside fenced blocks."""
    return _INLINE.findall(prose(text))

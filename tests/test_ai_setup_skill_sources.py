"""The docs name only skills and commands that exist, in the directory they name (#869).

`AI_SETUP.md` once said that `/ghi-status` came from `.agents/skills/` when no such skill was
there, and two docs went on listing Copilot's `/copilot-plan` and `/codex-implement` after #976
removed them. These tests read the names, not the sentences around them (#1486):

- a `/name` or `$name` in the Codex and Copilot sections is a skill that the agent can find;
- a list item that starts with a skills directory names only skills in that directory.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from agent_roster import skip_if_absent
from skill_doc import REPO_ROOT, code_spans, section

AI_SETUP = REPO_ROOT / "docs" / "development" / "AI_SETUP.md"
SLASH_COMMANDS = REPO_ROOT / "docs" / "development" / "ai" / "slash-commands.md"

# Where each agent finds project skills. Copilot also loads Claude's single-file commands.
SKILL_DIRS = {
    "codex": (".agents/skills",),
    "copilot": (".github/skills", ".agents/skills", ".claude/skills"),
}

# Commands that the CLI itself provides.
BUILT_IN = {"codex": {"/skills"}, "copilot": {"/skills", "/subagents"}}

_NAME = re.compile(r"([/$])([a-z][a-z0-9-]*[a-z0-9])(?: .*)?")
_DIRECTORY = re.compile(r"`(\.[a-z]+/skills)/`")


def _named_skills(text: str) -> list[str]:
    """Return the skills that the inline code of *text* names, such as `/a-b` or `$a-b <n>`.

    A pattern such as `/multi-*` or `$delegate-<target>-<action>` names no single skill.
    """
    matches = [_NAME.fullmatch(span) for span in code_spans(text)]
    return [match[1] + match[2] for match in matches if match]


def _missing(names: list[str], directories: tuple[str, ...]) -> list[str]:
    return [
        name
        for name in names
        if not any((REPO_ROOT / d / name[1:] / "SKILL.md").is_file() for d in directories)
    ]


@pytest.mark.parametrize(
    ("agent", "doc", "heading"),
    [
        ("codex", AI_SETUP, "### 1. Codex CLI"),
        ("copilot", AI_SETUP, "### 3. GitHub Copilot CLI"),
        ("codex", SLASH_COMMANDS, "## Codex"),
        ("copilot", SLASH_COMMANDS, "## Copilot"),
    ],
)
def test_every_named_skill_exists(agent: str, doc: Path, heading: str) -> None:
    skip_if_absent(agent)
    names = _named_skills(section(doc.read_text(encoding="utf-8"), heading))
    assert any(f"{agent}-review" == name[1:] for name in names), "the section names no skills"
    unknown = _missing([n for n in names if n not in BUILT_IN[agent]], SKILL_DIRS[agent])
    assert unknown == [], f"{doc.name} names skills that do not exist: {unknown}"


def _wrong_credits(text: str) -> list[str]:
    """Return the skills that a list item credits to a directory that lacks them."""
    wrong = []
    for item in re.findall(r"^- .+$", text, re.MULTILINE):
        directory = _DIRECTORY.match(item, 2)
        if directory:
            wrong += _missing(_named_skills(item), (directory[1],))
    return wrong


def test_a_directory_is_credited_only_with_its_own_skills() -> None:
    skip_if_absent("copilot")
    assert _wrong_credits(AI_SETUP.read_text(encoding="utf-8")) == []


def test_the_scan_detects_the_line_this_fixed() -> None:
    line = "- `.agents/skills/` — also read by Copilot (provides `/ghi-finalize`, `/multi-*`)"
    assert _wrong_credits(line) == ["/ghi-finalize"]

"""Skills and commands post generated text from a file, never as an inline argument.

Text an agent generates (a plan, a review, a note) is written with the host's file
tool to `tmp/agents/<host>/`, then passed with `gh ... comment --body-file=<path>`.
The file form keeps the text exactly as written. This test scans every skill, command and
prompt file for the inline form.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

SCAN_ROOTS = [
    REPO_ROOT / ".agents" / "skills",
    REPO_ROOT / ".github" / "skills",
    REPO_ROOT / ".claude" / "skills",
    REPO_ROOT / ".claude" / "commands",
    REPO_ROOT / ".codex",
    REPO_ROOT / ".github" / "prompts",
    REPO_ROOT / ".copilot",
]

_COMMENT_CMD = re.compile(r"\bgh\s+(?:issue|pr)\s+comment\b")
_INLINE_BODY = re.compile(r"(?<![\w-])(?:--body(?!-file)|-b)(?=[\s=\"'])")


def inline_body_comments(text: str) -> list[int]:
    """Return 1-based line numbers of `gh issue|pr comment` commands passing inline text.

    A command continues onto the next line after a trailing backslash; the hit is
    reported on the line where the command starts.
    """
    lines = text.splitlines()
    hits: list[int] = []
    i = 0
    while i < len(lines):
        start = i
        command = lines[i]
        while command.rstrip().endswith("\\") and i + 1 < len(lines):
            i += 1
            command += " " + lines[i]
        match = _COMMENT_CMD.search(command)
        if match and _INLINE_BODY.search(command[match.end() :]):
            hits.append(start + 1)
        i += 1
    return hits


def _markdown_files() -> list[Path]:
    files: list[Path] = []
    for root in SCAN_ROOTS:
        if root.is_dir():
            files.extend(sorted(root.rglob("*.md")))
    return files


@pytest.mark.parametrize(
    "text",
    [
        'gh pr comment 1 --body "x"',
        'gh issue comment <n> --body "<plan>"',
        'gh pr comment 1 -b "x"',
        "gh pr comment 1 --body=x",
        'gh issue comment 2 \\\n  --body "x"',
        '   If yes: `gh pr comment <PR_NUMBER> --body "<review>"`',
    ],
)
def test_detector_flags_inline_body(text: str) -> None:
    assert inline_body_comments(text) == [1]


@pytest.mark.parametrize(
    "text",
    [
        "gh pr comment 1 --body-file=tmp/agents/claude/review-pr-1.md",
        "gh issue comment 1 --body-file tmp/agents/codex/plan-issue-1.md",
        'gh issue close 3 --comment "Addressed in PR #4"',
        'uv run doit pr_create --title="x" --body="y"',
        "gh variable set CODECOV_ENABLED --body true",
    ],
)
def test_detector_ignores_file_and_other_commands(text: str) -> None:
    assert inline_body_comments(text) == []


def test_skills_and_commands_post_generated_text_from_a_file() -> None:
    offenders: list[str] = []
    for path in _markdown_files():
        text = path.read_text(encoding="utf-8")
        offenders.extend(
            f"{path.relative_to(REPO_ROOT).as_posix()}:{n}" for n in inline_body_comments(text)
        )
    assert not offenders, (
        "write the text to tmp/agents/<host>/<name>.md with the host's file tool and pass "
        "--body-file=<path> instead of an inline --body: " + ", ".join(offenders)
    )

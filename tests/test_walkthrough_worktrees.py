"""The walkthrough's worktree section relies on what `implement-issue` does (#866, #976).

It tells the reader to create the issue's branch in a worktree before running
"implement issue 42", because `implement-issue` resumes on it — skipping branch
creation, and with it `git checkout main` — when the current branch already
belongs to the issue. If the skill stops doing that, the walkthrough sends
readers into a failing checkout, so these tests hold the two files together.
"""

from __future__ import annotations

import re
from pathlib import Path

from skill_doc import position, section, shell_lines, skill_text

REPO_ROOT = Path(__file__).resolve().parents[1]
WALKTHROUGH = REPO_ROOT / "docs" / "development" / "ai" / "first-5-minutes.md"
HEADING = "## When your checkout holds other work"


def _section() -> str:
    """Return the walkthrough's worktree section."""
    # Annotated local: where tests/ is a package, the helper is Any (#1351).
    text: str = section(WALKTHROUGH.read_text(encoding="utf-8"), HEADING)
    return text


def test_implement_resumes_on_the_issue_branch() -> None:
    """Step 1 looks at the current branch before it creates one, and can resume on it.

    Nothing enforces the resume, so its list item must name the branch pattern.
    """
    step1 = section(skill_text("implement-issue"), "### Step 1:")
    commands = shell_lines(step1)
    assert position(commands, "git branch --show-current") < position(commands, "worktree_create")
    items = [line for line in step1.splitlines() if line.lstrip().startswith("- ")]
    assert any("`<type>/<n>-*`" in item and "resume" in item for item in items)


def test_the_walkthrough_names_the_branch_for_the_issue() -> None:
    """Otherwise "implement issue 42" does not recognize the worktree's branch."""
    assert re.search(r"doit worktree_create --branch=[a-z]+/42-", _section())


def test_the_walkthrough_merges_a_worktree_pr_by_number() -> None:
    """From the main checkout, `doit pr_merge` without `--pr` looks up that checkout's branch."""
    assert "doit pr_merge --pr=" in _section()

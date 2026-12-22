"""`implement-issue` works in a per-issue worktree (#1095, ADR-9027)."""

from __future__ import annotations

import re

import pytest
from skill_doc import REPO_ROOT, code_spans, section, shell_lines, skill_text

AGENTS_DIR = REPO_ROOT / ".claude" / "agents"
NAME = "implement-issue"


def test_step1_creates_or_resumes_a_worktree() -> None:
    commands = shell_lines(section(skill_text(NAME), "### Step 1:"))
    create = [c for c in commands if c.startswith("uv run doit worktree_create --branch=")]
    assert create
    assert commands.index("git worktree list --porcelain") < commands.index(create[0])


def test_no_command_switches_or_moves_the_checkout() -> None:
    text = skill_text(NAME)
    assert not [c for c in shell_lines(text) if re.match(r"git (checkout|switch|pull)\b", c)]
    assert not [c for c in code_spans(text) if re.match(r"git (checkout|switch)\b", c)]


def test_every_context_dir_is_inside_the_worktree() -> None:
    outs = re.findall(r"agent_context[^\n]*--out=(\S+)", skill_text(NAME))
    local = [o for o in outs if "<context-dir>" not in o]
    assert local
    assert all(o.startswith("$WORKTREE/tmp/agents/") for o in local)


def test_no_command_uses_the_active_environment() -> None:
    """`--active` installs the worktree into the main checkout's environment."""
    text = skill_text(NAME)
    commands = [c for c in shell_lines(text) + code_spans(text) if c.startswith("uv ")]
    assert commands
    assert not [c for c in commands if "--active" in c]


@pytest.mark.parametrize("brief", ["## Planner brief", "## Plan-review brief", "## Coder brief"])
def test_every_brief_enters_the_worktree(brief: str) -> None:
    """A subagent's working directory resets between calls."""
    assert "cd <root> &&" in section(skill_text(NAME), brief)


@pytest.mark.parametrize("name", ["implement-worker.md", "implement-planner.md"])
def test_agent_definitions_enter_the_worktree(name: str) -> None:
    assert "cd <root> &&" in (AGENTS_DIR / name).read_text(encoding="utf-8")


def test_step8_gives_the_merge_command() -> None:
    step8 = section(skill_text(NAME), "### Step 8:")
    assert any(c.startswith("uv run doit pr_merge --pr=") for c in code_spans(step8))


def test_stash_rule_reaches_the_coder() -> None:
    """Nothing else enforces it: the hook blocks only `git stash clear`.

    The stash is shared by every worktree, so the brief and the agent file must both name it
    and give the replacement.
    """
    coder = section(skill_text(NAME), "## Coder brief")
    worker = (AGENTS_DIR / "implement-worker.md").read_text(encoding="utf-8")
    for text in (coder, worker):
        assert "git stash" in code_spans(text)
        assert "git show HEAD:<path>" in code_spans(text)

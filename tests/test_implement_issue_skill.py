"""The parts of the `implement-issue` skill that another file or step relies on (#976).

The skill hands work between a host, a Planner and a Coder. These tests hold the names they
share: the plan's shape, the briefs, the summary fields and the subagent settings. What the
sentences say is not checked (#1486); `test_cross_agent_contract.py` holds the workflow contract
and `test_skill_structure.py` checks the commands.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from skill_doc import REPO_ROOT, code_spans, frontmatter, section, skill_text

NAME = "implement-issue"
WORKER = REPO_ROOT / ".claude" / "agents" / "implement-worker.md"
PLANNER = REPO_ROOT / ".claude" / "agents" / "implement-planner.md"
SUMMARY_FIELDS = ("**Checks run**", "**Reads beyond the plan's pointers**")


def test_description_triggers_on_implement_issue() -> None:
    assert "implement issue" in str(frontmatter(skill_text(NAME))["description"]).lower()


def test_ask_first_triggers() -> None:
    """Nothing enforces most of these, so the list itself is checked.

    The hook stops `uv add`; it cannot see a breaking change or an edited test.
    """
    triggers = section(skill_text(NAME), "## Ask-first triggers")
    for trigger in ("dependency", "breaking change", "failing test", "blocked command"):
        assert trigger in triggers, f"ask-first list is missing {trigger!r}"


@pytest.mark.parametrize(
    ("agent", "briefs"),
    [(WORKER, ["Coder brief"]), (PLANNER, ["Planner brief", "Plan-review brief"])],
    ids=["worker", "planner"],
)
def test_agent_files_name_a_brief_that_exists(agent: Path, briefs: list[str]) -> None:
    text = agent.read_text(encoding="utf-8")
    for brief in briefs:
        assert f"**{brief}**" in text
        assert section(skill_text(NAME), f"## {brief}")


def test_planner_runs_on_opus() -> None:
    assert frontmatter(PLANNER.read_text(encoding="utf-8"))["model"] == "opus"


def test_worker_declares_no_model() -> None:
    """Copilot's `task` tool reads this file; an unknown model fails `invalid_model` (#1081)."""
    assert "model" not in frontmatter(WORKER.read_text(encoding="utf-8"))


def test_claude_host_note_names_both_subagents() -> None:
    notes = section(skill_text(NAME), "## Per-host subagent notes")
    for agent in (WORKER, PLANNER):
        assert agent.stem in code_spans(notes)


def test_plan_shape_is_the_one_the_other_steps_read() -> None:
    """The header is searched for on the issue; the fields tell the Coder where to look."""
    text = skill_text(NAME)
    planner = section(text, "## Planner brief")
    header = "## Implementation Plan for #<n>: <title>"
    assert header in planner
    pattern = re.search(r'test\("(\^#\+ [^"]+)"; "m"\)', text)
    assert pattern, "no search for an existing plan"
    assert re.search(pattern[1], header, re.MULTILINE)
    for field in ("Base commit:", "Symbols:", "Pattern:", "Tests:", "### Test Commands"):
        assert field in planner, field


def test_summary_fields_agree_everywhere() -> None:
    """The Coder writes the two fields; Steps 5 and 8 read them."""
    text = skill_text(NAME)
    readers = {
        "Coder brief": section(text, "## Coder brief"),
        "Step 5": section(text, "### Step 5:"),
        "Step 8": section(text, "### Step 8:"),
        WORKER.name: WORKER.read_text(encoding="utf-8"),
    }
    missing = [(name, f) for name, body in readers.items() for f in SUMMARY_FIELDS if f not in body]
    assert missing == []


def test_the_full_check_belongs_to_step_5() -> None:
    """Two full checks at once slow every parallel run down (#1343)."""
    text = skill_text(NAME)
    assert "uv run doit code_check" in code_spans(section(text, "### Step 5:"))
    budget = code_spans(section(text, "## Coder brief"))
    for command in ("uv run doit code_lint", "uv run doit code_type_check"):
        assert command in budget


def test_a_branch_is_rebased_not_merged() -> None:
    text = skill_text(NAME)
    assert "git push --force-with-lease origin <branch>" in code_spans(section(text, "### Step 7:"))
    assert "git merge origin/main" not in text

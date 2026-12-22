"""The `template-sync` skill: refresh the tools, check, plan, wait, then apply.

`test_skill_structure.py` checks the steps, commands and pointers.
"""

from __future__ import annotations

import re

from skill_doc import position, section, shell_lines, skill_text

NAME = "template-sync"

# The template is extracted to a directory named for the commit (ADR-9020). This fixed name
# never exists, and it is the one that a writer remembers (#805).
STALE_EXTRACT_PATH = "tmp/extracted/pyproject-template-main"


def test_the_tools_are_refreshed_before_the_check_and_the_sync_is_recorded_last() -> None:
    """A checker older than the template it compares with reports the wrong differences."""
    commands = shell_lines(skill_text(NAME))
    order = [
        "git remote get-url origin",  # stops the skill in the template itself
        "doit issue_create --type=chore",
        "bootstrap.py | python3 - --sync",
        "manage.py --yes check --template-version",
        "gh issue comment",
        "doit code_check",
        "manage.py --yes sync",
    ]
    positions = [position(commands, part) for part in order]
    assert positions == sorted(positions)


def test_the_plan_waits_for_approval_before_anything_is_applied() -> None:
    """Nothing else enforces this: an agent can apply the files without a plan."""
    text = skill_text(NAME)
    plan = section(text, "### Step 6:")
    assert any(c.startswith("gh issue comment") for c in shell_lines(plan))
    assert re.search(r"\bapproved\b", plan.split("gh issue comment", 1)[1])
    assert text.index(plan) < text.index("### Step 7: Apply")


def test_changed_hooks_are_installed_again() -> None:
    assert "doit pre_commit_install" in shell_lines(section(skill_text(NAME), "### Step 7:"))


def test_no_text_uses_the_stale_extract_path() -> None:
    assert STALE_EXTRACT_PATH not in skill_text(NAME)


# The group names the three-way report prints (`Group` in tools/pyproject_template/three_way.py).
# Literals, because this test ships and that module is shed on configuration.
REPORT_GROUPS = (
    "Changed in the template only",
    "Changed in both",
    "Added in the template",
    "Removed or renamed in the template",
    "Changed in your project only",
)


def test_every_group_the_report_prints_has_a_row_in_the_triage_step() -> None:
    triage = section(skill_text(NAME), "### Step 5:")
    for group in REPORT_GROUPS:
        assert f"**{group}**" in triage

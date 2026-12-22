"""The `merge-pr` skill checks before it merges and leaves the merge gate to the user (#1062).

`test_skill_structure.py` checks its commands against the command hook, which is what stops an
agent from adding `ready-to-merge` or overriding a block.
"""

from __future__ import annotations

import re

from skill_doc import REPO_ROOT, code_spans, frontmatter, section, shell_lines, skill_text

NAME = "merge-pr"


def test_description_carries_the_trigger_phrases() -> None:
    """A host starts the skill from these phrases."""
    description = str(frontmatter(skill_text(NAME))["description"])
    for phrase in ("is green", "merge N", "merge PR N"):
        assert phrase in description, f"description lacks {phrase!r}"


def test_preconditions_and_checks_come_before_the_merge() -> None:
    commands = shell_lines(skill_text(NAME))
    merge = next(i for i, c in enumerate(commands) if "doit pr_merge" in c)
    before = "\n".join(commands[:merge])
    for command in ("gh pr view", "gh pr checks", "gh issue view", "gh pr diff"):
        assert command in before, command


def test_preconditions_read_the_fields_they_judge() -> None:
    step1 = section(skill_text(NAME), "### Step 1:")
    view = next(c for c in shell_lines(step1) if c.startswith("gh pr view"))
    fields = re.search(r"--json (\S+)", view)
    assert fields
    judged = {"state", "mergeable", "mergeStateStatus", "labels"}
    assert judged <= set(fields[1].split(","))
    assert judged <= set(code_spans(step1))


def test_no_command_changes_the_labels() -> None:
    text = skill_text(NAME)
    assert "--add-label" not in text
    assert "gh pr edit" not in text


def test_never_section_covers_closing_an_issue() -> None:
    """Nothing else enforces this rule: no hook knows whether an issue is fully addressed."""
    assert re.search(r"\bclose\b.*\bissue\b", section(skill_text(NAME), "## Never"))


def test_an_unaddressed_issue_gets_a_comment() -> None:
    step4 = section(skill_text(NAME), "### Step 4:")
    commands = shell_lines(step4)
    assert any(c.startswith("gh issue comment") for c in commands)
    assert any("doit pr_merge" in c and "--auto-close" not in c for c in commands)


def test_agents_md_points_at_the_skill_section() -> None:
    assert "slash-commands.md#merge-pr-n" in (REPO_ROOT / "AGENTS.md").read_text(encoding="utf-8")

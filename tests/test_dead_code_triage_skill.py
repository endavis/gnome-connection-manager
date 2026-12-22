"""The `dead-code-triage` skill names real vulture settings and asks when unsure (#835).

`test_skill_structure.py` checks the steps, commands and pointers.
"""

from __future__ import annotations

import re
import tomllib

from skill_doc import REPO_ROOT, code_spans, section, shell_lines, skill_text

NAME = "dead-code-triage"


def test_the_named_settings_are_in_the_vulture_table() -> None:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    intro = skill_text(NAME).split("## Instructions", 1)[0]
    named = {"min_confidence", "paths", "ignore_names", "ignore_decorators"}
    spans = {part for span in code_spans(intro) for part in re.findall(r"\w+", span)}
    assert named <= spans
    assert named <= set(project["tool"]["vulture"])


def test_unsure_means_ask() -> None:
    """Nothing else enforces this: deleting code that an interface needs can pass every check."""
    assert re.search(r"\bask\b", section(skill_text(NAME), "### Step 2:"))


def test_an_exception_is_recorded_with_a_comment() -> None:
    """Nothing else checks that a new `ignore_names` entry says why it is there."""
    step3 = section(skill_text(NAME), "### Step 3:")
    assert "ignore_names" in step3
    assert re.search(r"\bcomment\b", step3)


def test_the_finding_is_checked_again() -> None:
    assert "doit code_deadcode" in shell_lines(section(skill_text(NAME), "### Step 4:"))

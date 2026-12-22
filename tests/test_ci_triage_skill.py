"""The `ci-triage` skill reads the log first, or measures first, then hands over the fix (#1330).

`test_skill_structure.py` checks the steps, commands and pointers.
"""

from __future__ import annotations

import re

import pytest
from skill_doc import REPO_ROOT, code_spans, position, section, shell_lines, skill_text

NAME = "ci-triage"
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci.yml"


def test_a_failure_is_read_before_it_is_reproduced() -> None:
    commands = shell_lines(section(skill_text(NAME), "### Failure mode"))
    order = ["gh pr checks", "gh run view <run-id> --log-failed", "UV_PYTHON=<version> uv run doit"]
    positions = [position(commands, part) for part in order]
    assert positions == sorted(positions)


def test_a_slowdown_is_measured_first() -> None:
    commands = shell_lines(section(skill_text(NAME), "### Performance mode"))
    assert commands[0].startswith("doit ci_timings --run=")
    assert "--compare=" in commands[0]
    assert any("--tests" in c for c in commands)


@pytest.mark.parametrize(
    ("mode", "skills"),
    [
        ("### Failure mode", {"implement-issue"}),
        ("### Performance mode", {"implement-issue", "perf-change"}),
    ],
)
def test_the_fix_is_handed_over(mode: str, skills: set[str]) -> None:
    last_step = section(section(skill_text(NAME), mode), "#### Step 4:")
    assert skills <= set(code_spans(last_step))


def test_the_named_log_line_and_artifacts_are_in_the_workflow() -> None:
    """The skill sends the reader to these names, which `ci.yml` defines."""
    workflow = CI_WORKFLOW.read_text(encoding="utf-8")
    spans = code_spans(section(skill_text(NAME), "### Performance mode"))
    for named, defined in (
        ("Log the uv cache result", "name: Log the uv cache result"),
        ("junit-*", "name: junit-"),
    ):
        assert named in spans
        assert defined in workflow


def test_the_never_section_covers_a_run_repeated_for_green() -> None:
    """Nothing else enforces this: a repeated run that passes looks like a fix."""
    assert re.search(r"\bre-?run\b", section(skill_text(NAME), "## Never"), re.IGNORECASE)

"""The `report-template-bug` skill checks first, then files on the template repository (#1090).

`doit issue_create --upstream` refuses security content and refuses to run in the template
itself. The command hook blocks `gh issue create`. `test_skill_structure.py` checks the steps,
commands and pointers.
"""

from __future__ import annotations

from skill_doc import code_spans, position, section, shell_lines, skill_text

NAME = "report-template-bug"
UPSTREAM = "endavis/pyproject-template"


def test_the_checks_come_before_the_report() -> None:
    commands = shell_lines(skill_text(NAME))
    compare = position(commands, f"repos/{UPSTREAM}/contents/<path>?ref=<sha>")
    search = position(commands, f"gh issue list -R {UPSTREAM} --state all")
    file_it = position(commands, "doit issue_create --upstream --type=fix")
    assert compare < search < file_it


def test_the_file_is_compared_at_the_recorded_commit() -> None:
    step1 = section(skill_text(NAME), "### Step 1:")
    assert "[template].commit" in code_spans(step1)
    assert any(c.startswith("diff ") for c in shell_lines(step1))


def test_no_command_files_an_advisory_on_the_template() -> None:
    """The hook allows this API call, and the finding goes to the user, not to the template."""
    assert [c for c in shell_lines(skill_text(NAME)) if "security-advisories" in c] == []


def test_a_security_finding_has_its_own_step_before_filing() -> None:
    step5 = section(skill_text(NAME), "### Step 5:")
    assert f"https://github.com/{UPSTREAM}/security/policy" in code_spans(step5)
    assert not shell_lines(step5)


def test_a_newer_template_is_suggested_before_filing() -> None:
    assert "template-sync" in code_spans(section(skill_text(NAME), "### Step 3:"))

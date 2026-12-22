"""The `python-version-bump` skill names every setting and asks before raising the floor (#833).

`test_python_versions_agree.py` checks that the settings agree, and `test_skill_structure.py`
checks the steps, commands and pointers.
"""

from __future__ import annotations

import re

from skill_doc import code_spans, section, shell_lines, skill_text

from tools.doit.install import task_install_dev

NAME = "python-version-bump"


def test_step_1_names_every_setting_that_declares_the_range() -> None:
    settings = {
        "requires-python",
        "target-version",
        "python_version",
        "pythonVersion",
        ".python-version",
        ".github/python-versions.json",
        "Programming Language :: Python :: 3.X",
    }
    assert settings <= set(code_spans(section(skill_text(NAME), "### Step 1:")))


def test_the_user_decides_on_raising_the_floor() -> None:
    """Nothing else enforces this: raising the floor passes every check."""
    text = skill_text(NAME)
    ask = section(text, "### Step 3:")
    assert re.search(r"\bask\b", ask, re.IGNORECASE)
    assert "BREAKING CHANGE:" in code_spans(ask)
    assert text.index(ask) < text.index("### Step 4:")


def test_derived_files_are_updated_before_the_final_check() -> None:
    text = skill_text(NAME)
    sync = code_spans(section(text, "### Step 5:"))
    for command in ("uv lock", "doit code_lint", "doit code_format"):
        assert command in sync, command
    assert "doit code_check" not in sync
    assert "doit code_check" in code_spans(section(text, "### Step 6:"))


def test_the_direct_sync_command_is_the_one_install_dev_runs() -> None:
    """The skill gives the command itself, because the rebuilt environment has no `doit`."""
    commands = [c for c in code_spans(section(skill_text(NAME), "### Step 5:")) if "uv sync" in c]
    assert commands
    assert set(commands) <= set(task_install_dev()["actions"])


def test_the_search_for_version_text_is_given_once() -> None:
    """Two copies of the command drifted apart before (#833)."""
    text = skill_text(NAME)
    assert len([c for c in shell_lines(text) if c.startswith("git grep")]) == 1
    assert not [c for c in code_spans(text) if c.startswith("git grep")]

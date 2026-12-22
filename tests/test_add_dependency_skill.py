"""The `add-dependency` skill vets a package and leaves the install to the user (#829).

The command hook blocks `uv add`, and `test_skill_structure.py` runs every command of the skill
through it. That file also checks the steps and pointers.
"""

from __future__ import annotations

import re
import tomllib

from skill_doc import REPO_ROOT, fenced_blocks, section, shell_lines, skill_text

NAME = "add-dependency"


def test_the_user_gets_a_command_for_each_table() -> None:
    project = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    step4 = section(skill_text(NAME), "### Step 4:")
    commands = [c for block in fenced_blocks(step4, "text") for c in block.splitlines()]
    assert commands
    assert all(c.startswith("uv add ") and ">=" in c for c in commands)
    extras = {extra for c in commands for extra in re.findall(r"--optional (\S+)", c)}
    assert extras == {"dev", "security"}
    assert extras <= set(project["optional-dependencies"])


def test_the_agent_does_not_add_the_package_another_way() -> None:
    """The hook blocks `uv add` only. An edit of `pyproject.toml` or `pip install` passes it."""
    text = skill_text(NAME)
    assert re.search(r"\bnot\b[^.]*`pyproject\.toml` by\s+hand", section(text, "### Step 4:"))
    assert [c for c in shell_lines(text) if re.search(r"\bpip install\b", c)] == []


def test_the_package_is_vetted_before_the_user_is_asked() -> None:
    commands = shell_lines(section(skill_text(NAME), "### Step 3:"))
    assert any("https://pypi.org/pypi/<package>/json" in c for c in commands)
    assert any("https://pypi.org/pypi/types-<package>/json" in c for c in commands)


def test_types_are_settled_before_the_checks_run() -> None:
    """An untyped package fails `doit code_check` until it has a stub or an override."""
    step5 = section(skill_text(NAME), "### Step 5:")
    commands = shell_lines(step5)
    assert "doit deps_licenses" in commands
    assert "doit deps_audit" in commands
    assert commands[-1] == "doit code_check"
    assert step5.index("[[tool.mypy.overrides]]") < step5.index("doit code_check")

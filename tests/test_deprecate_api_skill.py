"""The `deprecate-api` skill: its example warns the caller, and removal waits for a release (#832).

`test_skill_structure.py` checks the steps, commands and pointers.
"""

from __future__ import annotations

from typing import Any

import pytest
from skill_doc import fenced_blocks, section, shell_lines, skill_text

NAME = "deprecate-api"

# `warnings.deprecated` is missing in the oldest supported Python, and
# `typing_extensions` would be a new runtime dependency.
FORBIDDEN_DECORATORS = ("@warnings.deprecated", "@typing_extensions.deprecated")


def _forbidden(text: str) -> list[str]:
    lines = [line.strip() for block in fenced_blocks(text, "python") for line in block.splitlines()]
    return [line for line in lines if line.startswith(FORBIDDEN_DECORATORS)]


def test_the_worked_example_warns_at_the_caller() -> None:
    """Run the example: a wrong `stacklevel` would point the warning at the old function."""
    step1 = section(skill_text(NAME), "### Step 1:")
    example = next(b for b in fenced_blocks(step1, "python") if "def greet(" in b)
    namespace: dict[str, Any] = {}
    exec(compile(example, "<worked example>", "exec"), namespace)

    with pytest.warns(DeprecationWarning, match="greet_v2") as caught:
        result = namespace["greet"]("Python")

    assert result == namespace["greet_v2"]("Python")
    assert caught[0].filename == __file__


def test_the_example_test_asserts_the_warning() -> None:
    """Pytest passes when the warning disappears, unless a test asserts it."""
    step3 = section(skill_text(NAME), "### Step 3:")
    assert any("pytest.warns(DeprecationWarning" in b for b in fenced_blocks(step3, "python"))


def test_removal_checks_for_a_release_first() -> None:
    """Nothing else enforces this: no tool knows whether the warning has shipped."""
    phase2 = section(skill_text(NAME), "## Phase 2:")
    step5 = section(phase2, "### Step 5:")
    assert any(c.startswith("git tag --contains") for c in shell_lines(step5))
    assert step5.index("git tag --contains") < step5.index("Delete `<old_name>`")


def test_no_example_uses_an_unsupported_decorator() -> None:
    assert _forbidden(skill_text(NAME)) == []


def test_the_decorator_check_sees_one_in_python_code_only() -> None:
    line = '@warnings.deprecated("use new_name")'
    text = f"Avoid `{line}`.\n```python\n{line}\n```\n```text\n{line}\n```\n"
    assert _forbidden(text) == [line]

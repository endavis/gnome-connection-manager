"""The `perf-change` skill measures before and after, against the latest saved run (#836).

`test_skill_structure.py` checks the steps, commands and pointers.
"""

from __future__ import annotations

import re

from skill_doc import position, section, shell_lines, skill_text

NAME = "perf-change"

# `doit benchmark_compare` compares with the latest saved run. A run ID here would bring back
# the comparison with an old baseline (#838, #840).
_PINNED_COMPARE = re.compile(r"--benchmark-compare=\S")


def test_the_baseline_comes_before_the_comparison_and_the_checks_come_last() -> None:
    commands = shell_lines(skill_text(NAME))
    order = ["doit benchmark_save", "cProfile", "doit benchmark_compare", "doit code_check"]
    positions = [position(commands, part) for part in order]
    assert positions == sorted(positions)


def test_the_change_is_made_between_the_two_measurements() -> None:
    text = skill_text(NAME)
    change = text.index("### Step 4: Change")
    assert text.index("```bash\ndoit benchmark_save") < change
    assert change < text.index("```bash\ndoit benchmark_compare")


def test_a_missing_benchmark_is_written_first() -> None:
    assert "tests/benchmarks/" in section(skill_text(NAME), "### Step 1:")


def test_no_command_pins_the_comparison() -> None:
    assert [c for c in shell_lines(skill_text(NAME)) if _PINNED_COMPARE.search(c)] == []


def test_the_pin_check_sees_one() -> None:
    text = (
        "```bash\npytest --benchmark-compare --x\npytest --benchmark-compare=0001_baseline\n```\n"
    )
    found = [c for c in shell_lines(text) if _PINNED_COMPARE.search(c)]
    assert found == ["pytest --benchmark-compare=0001_baseline"]

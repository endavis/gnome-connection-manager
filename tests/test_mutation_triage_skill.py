"""The `mutation-triage` skill proves a kill and never locks in a bug (#830).

That an accepted mutant has a reason is enforced by `tools/mutation_issue.py`.
`test_skill_structure.py` checks the steps, commands and pointers.
"""

from __future__ import annotations

import re

from skill_doc import code_spans, section, skill_text

NAME = "mutation-triage"


def test_the_kill_is_proven_by_running_mutmut_again() -> None:
    step5 = section(skill_text(NAME), "### Step 5:")
    assert any(span.startswith("uv run mutmut run") for span in code_spans(step5))


def test_accepted_mutants_are_recorded_where_the_report_reads_them() -> None:
    """`tools/mutation_issue.py` matches an entry by these fields."""
    spans = set(code_spans(section(skill_text(NAME), "### Step 3:")))
    assert {".config/mutation-accepted.toml", "module", "function", "reason"} <= spans


def test_a_real_bug_stops_the_run() -> None:
    """Nothing else enforces this: a test that asserts the wrong behavior passes every check."""
    step3 = section(skill_text(NAME), "### Step 3:")
    assert re.search(r"\bstop\b[^.]*\breport\b", step3, re.IGNORECASE)

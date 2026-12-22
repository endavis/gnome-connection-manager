"""The `property-tests` skill keeps the Hypothesis profiles and the user's other edits (#831).

`test_hypothesis_profiles.py` checks the profiles, and `test_skill_structure.py` checks the
steps, commands and pointers.
"""

from __future__ import annotations

import re

from skill_doc import code_spans, fenced_blocks, section, skill_text

NAME = "property-tests"

_OVERRIDE = re.compile(r"@settings\([^)]*\b(?:max_examples|deadline)\b")


def test_no_example_overrides_the_profiles() -> None:
    text = skill_text(NAME)
    code = [*code_spans(text), *fenced_blocks(text, "python")]
    assert [example for example in code if _OVERRIDE.search(example)] == []


def test_the_override_check_sees_one() -> None:
    assert _OVERRIDE.search("@settings(max_examples=10)")
    assert not _OVERRIDE.search("@settings(...)")


def test_undoing_the_break_does_not_discard_other_work() -> None:
    """Nothing else enforces this: `git checkout -- <file>` also drops uncommitted work."""
    paragraphs = section(skill_text(NAME), "### Step 4:").split("\n\n")
    checkout = [p for p in paragraphs if "git checkout --" in p]
    assert checkout
    assert all("uncommitted" in p for p in checkout)
    assert any(s.startswith("git diff") for p in paragraphs for s in code_spans(p))


def test_a_counterexample_is_pinned() -> None:
    assert "@example(...)" in code_spans(section(skill_text(NAME), "### Step 5:"))

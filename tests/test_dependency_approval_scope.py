"""The architectural conventions put every new dependency under Ask First (#842).

`.github/CONTRIBUTING.md` requires approval before adding any dependency: a
runtime dependency, an entry in the `dev` or `security` extra, or a type stub.
`architectural-conventions.md` once scoped that rule to runtime dependencies in
three places, which read as permission to add a dev library without asking.
These tests hold the two files to the same scope: the kinds of dependency that
each names, not the sentence that names them (#1486). The command hook blocks
`uv add` as well.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTRIBUTING = REPO_ROOT / ".github" / "CONTRIBUTING.md"
CONVENTIONS = REPO_ROOT / "docs" / "development" / "ai" / "architectural-conventions.md"
APPROVAL = re.compile(r"\bask(?:ing)?\b|\bapprov(?:al|e)\b|\bconsent\b", re.IGNORECASE)
# What each file must name in one sentence: a runtime dependency, both extras and stubs.
KINDS = ("runtime", "`dev`", "`security`", "stub")


def _approval_sentences(path: Path) -> list[str]:
    """Return the sentences of *path* that ask for approval, line breaks removed."""
    text = " ".join(path.read_text(encoding="utf-8").split())
    return [s for s in re.split(r"(?<=[.!?])\s+", text) if APPROVAL.search(s)]


@pytest.mark.parametrize("path", [CONTRIBUTING, CONVENTIONS], ids=lambda p: p.name)
def test_each_file_puts_every_kind_of_dependency_under_approval(path: Path) -> None:
    sentences = _approval_sentences(path)
    assert any(all(kind in sentence for kind in KINDS) for sentence in sentences)


def test_no_approval_rule_is_scoped_to_runtime_dependencies() -> None:
    """A sentence that asks for approval and names runtime deps must name the dev extra too."""
    narrowed = [
        sentence
        for sentence in _approval_sentences(CONVENTIONS)
        if "runtime" in sentence.lower() and "`dev`" not in sentence
    ]
    assert not narrowed

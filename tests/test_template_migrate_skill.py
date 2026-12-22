"""The `template-migrate` skill works in a project without the template, and plans first.

That project has no `doit`, no `tools/pyproject_template/` and no `docs/template/`, so template
documents are fetched. `test_skill_structure.py` checks the steps, commands and pointers.
"""

from __future__ import annotations

import re

import pytest
from skill_doc import section, shell_lines, skill_text

NAME = "template-migrate"

# Only `docs/template/` is certain to be the template's. The project may have its own
# `AGENTS.md` or `pyproject.toml`, and reading those locally is right.
_LOCAL_READ = re.compile(r"\b(cat|less|head|tail|open|Read)\s+[\"'`]?docs/template/")

# A count of steps or hook types goes stale when the checklist or the config changes (#1174).
_STATED_COUNT = re.compile(r"\b(\d+|four|two)[- ](step|hook type)s?\b|\bthe \d+ steps\b", re.I)


def test_the_documents_are_fetched_from_one_commit() -> None:
    commands = shell_lines(section(skill_text(NAME), "### Step 2:"))
    base = "https://raw.githubusercontent.com/endavis/pyproject-template/$TEMPLATE_SHA"
    assert f'RAW="{base}"' in commands
    assert any(c.startswith("curl") and "docs/template/migration.md" in c for c in commands)


def test_no_text_reads_a_template_document_from_disk() -> None:
    assert _LOCAL_READ.findall(skill_text(NAME)) == []


def test_the_local_read_check_sees_one() -> None:
    assert _LOCAL_READ.search("cat docs/template/migration.md")
    assert _LOCAL_READ.search("Read `docs/template/consumer-notes.md` first")
    assert not _LOCAL_READ.search('curl -sSL "$RAW/docs/template/migration.md"')
    assert not _LOCAL_READ.search("cat pyproject.toml")


def test_the_plan_waits_for_the_owner_before_anything_changes() -> None:
    """Nothing else enforces this: the project has none of the template's hooks."""
    text = skill_text(NAME)
    inventory = text.index("### Step 3: Inventory")
    plan = section(text, "### Step 6:")
    execute = section(text, "### Step 8:")
    assert inventory < text.index(plan) < text.index(execute)
    assert "TEMPLATE_MIGRATION_PLAN.md" in plan
    assert re.search(r"\bowner\b[^.]*\bproceed\b", plan)
    assert re.search(r"\bowner approves\b", execute)


def test_no_text_restates_a_step_or_hook_count() -> None:
    assert _STATED_COUNT.search(skill_text(NAME)) is None


def test_the_count_check_sees_one() -> None:
    for sample in ("the 15-step checklist", "declares four hook types", "the 15 steps"):
        assert _STATED_COUNT.search(sample), sample


@pytest.mark.parametrize(
    "name",
    [
        "version_provider",  # a project can keep a static version (#971)
        "update_changelog_on_bump",  # or a hand-written changelog (#971)
        "README.template.md",  # becomes README.md (#697)
        "--ignore-existing",  # the second copy, which brings the shipped tests (#1175)
        '"$f.old"',  # the backup of a file that has to be merged
        "ready-to-merge",
        "manage.py sync",  # records the sync point (ADR-9020)
        "manage.py repo",
        "doit pre_commit_install",
        "template-sync",  # for a project that has migrated already
        ".copilot/",
        ".codex/",
    ],
)
def test_the_plan_covers_the_names_that_a_migration_meets(name: str) -> None:
    assert name in skill_text(NAME)

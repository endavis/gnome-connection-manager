"""The tables in command-blocking.md name what the hook's rule tables hold (#1489).

The rule categories live in parts beside the entry file, so a table that lists them can
drift from the code without any test noticing. These tests compare names and structure
only: which flags, sequences, workflow commands, labels and protected files the code holds
against the rows that list them, and the verdict of every BLOCKED or ALLOWED example in the
git and destructive tables. They never compare a sentence, so rewording a reason cannot fail them.

Ships with the hook (``tools/hooks/``): it checks shipped code against shipped docs.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from hook_loader import DANGEROUS_HOOK_PATH, load_hook
from skill_doc import section

if TYPE_CHECKING:
    import types

DOC_PATH = (
    Path(__file__).resolve().parents[1] / "docs" / "development" / "ai" / "command-blocking.md"
)
_SPAN = re.compile(r"`([^`]+)`")
_ROW = re.compile(r"^\|(.+)\|$")
_NEWLINE_MARK = "*(newline)*"

hook: types.ModuleType = load_hook(DANGEROUS_HOOK_PATH, "_hook_doc_tables")
_DOC_TEXT = DOC_PATH.read_text(encoding="utf-8")


def _rows(heading: str) -> list[list[str]]:
    """The cells of each data row of the first table under *heading*."""
    table: list[list[str]] = []
    for line in section(_DOC_TEXT, heading).splitlines():
        match = _ROW.match(line)
        if not match:
            if table:
                break  # the table ended
            continue
        cells = [cell.strip() for cell in re.split(r"(?<!\\)\|", match.group(1))]
        if all(set(cell) <= {"-", ":"} for cell in cells):
            continue  # the separator row
        table.append(cells)
    return table[1:]  # drop the header row


def _first_spans(heading: str) -> list[list[str]]:
    """The backticked spans in the first cell of each row under *heading*."""
    return [_SPAN.findall(row[0]) for row in _rows(heading)]


# --- Names --------------------------------------------------------------------------------


def test_dangerous_flags_table_lists_the_flags() -> None:
    """Each flag the code blocks is a row, and each row is a flag the code blocks."""
    listed = {spans[0] for spans in _first_spans("#### Dangerous Flags")}
    assert listed == set(hook.destructive.DANGEROUS_FLAGS)


def test_dangerous_sequences_table_lists_the_sequences() -> None:
    """Each token sequence the code blocks is a row, in the same order."""
    listed = [spans[0] for spans in _first_spans("#### Dangerous Sequences")]
    assert listed == [
        " ".join(sequence) for sequence, _reason in hook.destructive.DANGEROUS_SEQUENCES
    ]


def test_workflow_table_lists_each_blocked_workflow_command() -> None:
    """Each command in ``BLOCKED_WORKFLOW_COMMANDS`` starts a span in the first column."""
    spans = [span.rstrip("*") for row in _first_spans("#### Blocked Workflow") for span in row]
    missing = [
        " ".join(command)
        for command in hook.github_rules.BLOCKED_WORKFLOW_COMMANDS
        if not any(span.startswith(" ".join(command)) for span in spans)
    ]
    assert missing == []


def test_governance_labels_table_lists_the_labels() -> None:
    """Each label the code treats as a governance control is a row, and no other."""
    listed = {spans[0] for spans in _first_spans("#### Governance Labels")}
    assert listed == set(hook.github_rules.GOVERNANCE_LABELS)


def test_protected_files_table_lists_the_protected_files() -> None:
    """Each protected file name, shell and env files and AI CLI settings alike, is a row."""
    listed = {span for spans in _first_spans("#### Env-Var Persistence Blocks") for span in spans}
    assert listed == set(hook.env_files.ENV_PERSISTENCE_TARGETS) | set(
        hook.env_files._AI_CLI_SETTINGS_TARGETS
    )


def test_protected_files_table_names_the_required_parent_path() -> None:
    """A file that is protected only under a parent path has that path in its row."""
    rows = {
        span: row
        for row in _rows("#### Env-Var Persistence Blocks")
        for span in _SPAN.findall(row[0])
    }
    for name, parent in hook.env_files.ENV_PERSISTENCE_TARGETS.items():
        if parent:
            assert parent in rows[name][1], name


# --- Structure of the examples ------------------------------------------------------------


def _examples(heading: str) -> list[tuple[str, str, str]]:
    """``(command, verdict, context)`` for each testable example under *heading*.

    A cell holds one command, or several that share their first word (``rm -rf /``,
    ``rm -fr /*``); a span that only gives an argument (``~/``) is not a command and is
    left out. ``*(newline)*`` joins the spans around it into one multi-line command.
    ``context`` is the text outside the spans, which names the branch (``(on main)``).
    """
    found: list[tuple[str, str, str]] = []
    for row in _rows(heading):
        cell, result = row[0], row[1]
        verdict = result.split()[0].strip("*")
        if verdict not in {"BLOCKED", "ALLOWED"}:
            continue
        context = _SPAN.sub("", cell)
        if _NEWLINE_MARK in cell:
            parts = [_SPAN.findall(part) for part in cell.split(_NEWLINE_MARK)]
            commands = ["\n".join(span for spans in parts for span in spans[:1])]
        else:
            spans = [span.replace("\\n", "\n") for span in _SPAN.findall(cell)]
            commands = [span for span in spans if span.split()[0] == spans[0].split()[0]]
        found.extend((command, verdict, context) for command in commands)
    return found


def _branch_of(context: str, default: str) -> str:
    """The branch an example runs on: ``(on main)`` or ``(on feature)``, else *default*."""
    if "(on feature)" in context:
        return "feature"
    return "main" if "(on main)" in context else default


def _verdict(command: str, branch: str, monkeypatch: pytest.MonkeyPatch) -> str:
    """What ``check_command`` says about *command* when the current branch is *branch*."""
    monkeypatch.setattr(hook, "get_current_branch", lambda directory=None: branch)
    blocked, _reason = hook.check_command(command)
    return "BLOCKED" if blocked else "ALLOWED"


_DESTRUCTIVE = _examples("#### Destructive and Hook-Skipping Commands")
_PROTECTED = _examples("#### Protected Branch Operations")


def test_the_example_tables_were_read() -> None:
    """A table that changed shape must not leave the example tests with nothing to check."""
    assert len(_DESTRUCTIVE) >= 20
    assert len(_PROTECTED) >= 15
    assert {verdict for _c, verdict, _x in _DESTRUCTIVE + _PROTECTED} == {"BLOCKED", "ALLOWED"}


@pytest.mark.parametrize(
    ("command", "verdict", "context"),
    _DESTRUCTIVE,
    ids=[command for command, _v, _c in _DESTRUCTIVE],
)
def test_destructive_table_examples_get_their_verdict(
    command: str, verdict: str, context: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each BLOCKED or ALLOWED example in the destructive table gets that verdict."""
    # The default is a feature branch: these rows are about the command, not the branch,
    # and on main a bare `git push -n` or `git merge -n` is a protected-branch block.
    assert _verdict(command, _branch_of(context, "feature"), monkeypatch) == verdict


@pytest.mark.parametrize(
    ("command", "verdict", "context"),
    _PROTECTED,
    ids=[command for command, _v, _c in _PROTECTED],
)
def test_protected_branch_table_examples_get_their_verdict(
    command: str, verdict: str, context: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Each BLOCKED or ALLOWED example in the git table gets that verdict on its branch."""
    assert _verdict(command, _branch_of(context, "main"), monkeypatch) == verdict

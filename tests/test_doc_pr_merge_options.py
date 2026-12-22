"""Every `doit pr_merge` option a doc shows must parse with the task's real options (#1451).

The docs told readers to run `doit pr_merge --delete-branch=false`, which doit rejects.
Each `doit pr_merge` mention is read from the committed Markdown, its leading `--options`
are parsed with doit's own parser against `task_pr_merge()["params"]`, and a placeholder
such as `<number>` gets a stand-in value.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from doc_scan import committed_markdown_files
from doit.cmdparse import CmdOption, TaskParse

from tools.doit.github import task_pr_merge

REPO_ROOT = Path(__file__).resolve().parents[1]

_MERGE_RE = re.compile(r"doit pr_merge((?:[ \t]+--[^\s`]+)*)")
_PLACEHOLDER_RE = re.compile(r"<[^>\s]+>")
# CHANGELOG.md records commands as they were at each release.
_EXCLUDED = ("CHANGELOG.md",)


def merge_option_lines(text: str) -> list[list[str]]:
    """Return the option tokens of each `doit pr_merge` mention in *text*, placeholders filled."""
    found: list[list[str]] = []
    for match in _MERGE_RE.finditer(text):
        tokens = [_PLACEHOLDER_RE.sub("1", t).rstrip(".,;:)") for t in match.group(1).split()]
        found.append(tokens)
    return found


def parse_merge_options(tokens: list[str]) -> dict[str, object]:
    """Parse *tokens* with doit's parser and the real task's options; raise when it rejects them."""
    options = [CmdOption(param) for param in task_pr_merge()["params"]]
    values, _rest = TaskParse(options).parse(tokens)
    return dict(values)


def _docs() -> list[Path]:
    return [
        p
        for p in committed_markdown_files(REPO_ROOT)
        if p.relative_to(REPO_ROOT).as_posix() not in _EXCLUDED
    ]


@pytest.mark.parametrize("path", _docs(), ids=lambda p: p.relative_to(REPO_ROOT).as_posix())
def test_doc_pr_merge_options_parse(path: Path) -> None:
    for tokens in merge_option_lines(path.read_text(encoding="utf-8")):
        try:
            parse_merge_options(tokens)
        except Exception as exc:
            pytest.fail(f"`doit pr_merge {' '.join(tokens)}` does not parse: {exc}")


def test_reader_finds_options_and_fills_placeholders() -> None:
    text = "run `doit pr_merge --pr=<number> --keep-branch`, then\n```\ndoit pr_merge\n```"
    assert merge_option_lines(text) == [["--pr=1", "--keep-branch"], []]


def test_a_rejected_doc_line_fails_to_parse() -> None:
    (tokens,) = merge_option_lines("doit pr_merge --delete-branch=false")
    with pytest.raises(Exception, match="must not have an argument"):
        parse_merge_options(tokens)


def test_keep_branch_line_parses() -> None:
    assert parse_merge_options(["--keep-branch"])["delete_branch"] is False

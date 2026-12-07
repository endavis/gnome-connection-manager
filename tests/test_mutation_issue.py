"""Tests for tools/mutation_issue.py (#1352). No test reaches the real ``gh``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.mutation_issue import (
    MAX_BODY_CHARS,
    TITLE,
    decide,
    find_open_issue,
    main,
    parse_results,
    render_body,
    score,
)

URL = "https://example.test/runs/1"
LISTING = (
    "    pkg.core.x_a__mutmut_1: killed\n"
    "    pkg.core.xǁCǁm__mutmut_2: survived\n"
    "\n"
    "    pkg.core.x_c__mutmut_3: no tests\n"
    "    pkg.core.x_d__mutmut_4: timeout\n"
)


class FakeGh:
    """Records every call and answers ``issue list`` with *issues*."""

    def __init__(self, issues: list[dict[str, object]] | None = None) -> None:
        self.issues = issues or []
        self.calls: list[tuple[list[str], str | None]] = []

    def __call__(self, args: list[str], stdin: str | None = None) -> str:
        self.calls.append((args, stdin))
        return json.dumps(self.issues) if args[:2] == ["issue", "list"] else ""

    def verbs(self) -> list[str]:
        return [a[1] for a, _ in self.calls if a[0] == "issue"]


def _write(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "results.txt"
    path.write_text(text, encoding="utf-8")
    return path


def _run(path: Path, gh: FakeGh) -> int:
    return main([str(path), "--run-url", URL, "--owner", "me"], gh=gh, today="2026-01-04")


def test_parse_results_handles_spaces_blanks_and_unicode() -> None:
    assert parse_results(LISTING) == [
        ("pkg.core.x_a__mutmut_1", "killed"),
        ("pkg.core.xǁCǁm__mutmut_2", "survived"),
        ("pkg.core.x_c__mutmut_3", "no tests"),
        ("pkg.core.x_d__mutmut_4", "timeout"),
    ]


def test_score() -> None:
    results = [(f"m{i}", "killed") for i in range(74)] + [(f"s{i}", "survived") for i in range(6)]
    assert score(results) == "92.5% (74 of 80 mutants killed)"
    assert "%" not in score([])


def test_body_lists_survivors_only() -> None:
    body = render_body(parse_results(LISTING), URL, "2026-01-04")

    assert "pkg.core.xǁCǁm__mutmut_2" in body
    assert "pkg.core.x_c__mutmut_3" in body
    assert "x_a__mutmut_1" not in body
    assert "x_d__mutmut_4" not in body
    for text in (URL, "2026-01-04", "mutation-triage", "mutmut show", "25.0%"):
        assert text in body


def test_body_truncates_and_counts_the_rest() -> None:
    results = [(f"pkg.module.function_{'x' * 30}__mutmut_{i}", "survived") for i in range(5000)]
    body = render_body(results, URL, "2026-01-04")

    assert len(body) <= MAX_BODY_CHARS
    listed = sum(1 for line in body.splitlines() if line.startswith("- `pkg."))
    more = [line for line in body.splitlines() if "more, listed in the run's" in line]
    assert len(more) == 1
    assert more[0].startswith("- … and ")
    assert listed + int(more[0].split()[3]) == 5000


@pytest.mark.parametrize(
    ("status", "issue", "expected"),
    [
        ("survived", None, "create"),
        ("survived", 7, "update"),
        ("killed", 7, "close"),
        ("killed", None, "none"),
        (None, 7, "skip"),
    ],
)
def test_decide(status: str | None, issue: int | None, expected: str) -> None:
    results = [("m", status)] if status else []
    assert decide(results, issue) == expected


def test_find_open_issue_matches_the_exact_title() -> None:
    gh = FakeGh([{"number": 3, "title": TITLE + " (copy)"}, {"number": 9, "title": TITLE}])
    assert find_open_issue(gh) == 9
    assert find_open_issue(FakeGh([{"number": 3, "title": "other"}])) is None


@pytest.mark.parametrize("content", [None, ""])
def test_unusable_results_change_nothing(tmp_path: Path, content: str | None) -> None:
    path = tmp_path / "missing.txt" if content is None else _write(tmp_path, content)
    gh = FakeGh([{"number": 9, "title": TITLE}])

    assert _run(path, gh) == 0
    assert not {"create", "edit", "close", "comment"} & set(gh.verbs())


def test_survivors_and_no_issue_creates_one(tmp_path: Path) -> None:
    gh = FakeGh()
    assert _run(_write(tmp_path, LISTING), gh) == 0

    ((args, stdin),) = [c for c in gh.calls if c[0][:2] == ["issue", "create"]]
    assert args[args.index("--title") + 1] == TITLE
    assert [args[i + 1] for i, a in enumerate(args) if a == "--label"] == [
        "automated",
        "needs-triage",
    ]
    assert args[args.index("--assignee") + 1] == "me"
    assert stdin is not None
    assert "pkg.core.xǁCǁm__mutmut_2" in stdin


def test_survivors_and_an_issue_edits_then_comments(tmp_path: Path) -> None:
    gh = FakeGh([{"number": 9, "title": TITLE}])
    assert _run(_write(tmp_path, LISTING), gh) == 0

    assert gh.verbs() == ["list", "edit", "comment"]
    assert gh.calls[1][0][:3] == ["issue", "edit", "9"]
    assert gh.calls[1][1] is not None


def test_no_survivors_comments_then_closes(tmp_path: Path) -> None:
    gh = FakeGh([{"number": 9, "title": TITLE}])
    assert _run(_write(tmp_path, "    a: killed\n    b: timeout\n"), gh) == 0

    assert gh.verbs() == ["list", "comment", "close"]


def test_no_survivors_and_no_issue_does_nothing(tmp_path: Path) -> None:
    gh = FakeGh()
    assert _run(_write(tmp_path, "    a: killed\n"), gh) == 0
    assert gh.verbs() == ["list"]


def test_a_gh_failure_propagates(tmp_path: Path) -> None:
    def failing(args: list[str], stdin: str | None = None) -> str:
        raise RuntimeError("gh failed")

    with pytest.raises(RuntimeError):
        main([str(_write(tmp_path, LISTING)), "--run-url", URL, "--owner", "me"], gh=failing)

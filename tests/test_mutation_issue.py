"""Tests for tools/mutation_issue.py (#1352). No test reaches the real ``gh``."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools.mutation_issue import (
    MAX_BODY_CHARS,
    TITLE,
    Accepted,
    AcceptedFileError,
    changed_lines,
    classify,
    decide,
    find_open_issue,
    load_accepted,
    main,
    mutant_key,
    parse_diffs,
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


def _run(path: Path, gh: FakeGh, *extra: str) -> int:
    # An absent accepted file keeps a project's real one out of these tests.
    args = [str(path), "--run-url", URL, "--owner", "me"]
    if "--accepted" not in extra:
        args += ["--accepted", str(path.parent / "absent.toml")]
    return main([*args, *extra], gh=gh, today="2026-01-04")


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
        main(
            [
                str(_write(tmp_path, LISTING)),
                "--run-url", URL, "--owner", "me",
                "--accepted", str(tmp_path / "absent.toml"),
            ],
            gh=failing,
        )  # fmt: skip


# Output of mutmut 3.10.0's `mutmut show pkg.log.x_f__mutmut_1`: a `# name: status` line, then
# `mutmut.mutation.diff_apply.get_diff_for_mutant(name, source=SRC, path="src/pkg/log.py")`.
SRC = """\
def x_f__mutmut_orig(a):
    return a + 1


def x_f__mutmut_1(a):
    return a - 1
"""
MUTMUT_SHOW_DIFF = (
    "--- src/pkg/log.py\n+++ src/pkg/log.py\n@@ -1,2 +1,2 @@\n def f(a):\n"
    "-    return a + 1\n+    return a - 1"
)
MUTMUT_SHOW_SAMPLE = "# pkg.log.x_f__mutmut_1: survived\n" + MUTMUT_SHOW_DIFF + "\n"


def test_the_installed_mutmut_still_prints_the_recorded_diff() -> None:
    from mutmut.mutation.diff_apply import get_diff_for_mutant

    diff = get_diff_for_mutant("pkg.log.x_f__mutmut_1", source=SRC, path="src/pkg/log.py")
    assert diff == MUTMUT_SHOW_DIFF


def test_parse_diffs_reads_the_recorded_sample() -> None:
    assert parse_diffs(MUTMUT_SHOW_SAMPLE) == {
        "pkg.log.x_f__mutmut_1": ("-return a + 1", "+return a - 1")
    }


def test_parse_diffs_handles_concatenated_records_and_stray_lines() -> None:
    text = (
        "stray line\n"
        "# pkg.m.xǁCǁm__mutmut_2: survived\n--- a\n+++ a\n-  x = 1\n+  x = 2\n"
        "# pkg.m.x_g__mutmut_3: no tests\n-    -- sql\n+    y\n"
    )
    assert parse_diffs(text) == {
        "pkg.m.xǁCǁm__mutmut_2": ("-x = 1", "+x = 2"),
        "pkg.m.x_g__mutmut_3": ("--- sql", "+y"),
    }
    assert parse_diffs("") == {}


def test_changed_lines_skips_headers_and_context() -> None:
    assert changed_lines(["--- a", "+++ b", "@@ -1 +1 @@", " ctx", "-  old ", "+\tnew"]) == (
        "-old",
        "+new",
    )


@pytest.mark.parametrize(
    ("name", "key"),
    [
        ("pkg.mod.x_f__mutmut_1", ("pkg.mod", "x_f")),
        ("pkg.mod.xǁCǁm__mutmut_12", ("pkg.mod", "xǁCǁm")),
        ("x_f__mutmut_1", ("", "x_f")),
    ],
)
def test_mutant_key(name: str, key: tuple[str, str]) -> None:
    assert mutant_key(name) == key


def _toml(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "accepted.toml"
    path.write_text(text, encoding="utf-8")
    return path


ENTRY = (
    '[[accepted]]\nmodule = "pkg.core"\nfunction = "xǁCǁm"\nreason = "dead default"\n'
    'diff = """\n-    x = 1\n+    x = 2\n"""\n'
)


def test_load_accepted_missing_file_is_empty(tmp_path: Path) -> None:
    assert load_accepted(tmp_path / "nope.toml") == []


SHIPPED_ACCEPTED = Path(__file__).resolve().parents[1] / ".config" / "mutation-accepted.toml"


def test_the_shipped_accepted_file_loads() -> None:
    """The shipped file parses; what it accepts is the project's to decide."""
    load_accepted(SHIPPED_ACCEPTED)


def example_toml(text: str) -> str:
    """The commented-out example: the run of ``#`` lines from ``# [[accepted]]``, uncommented."""
    lines = text.splitlines()
    start = lines.index("# [[accepted]]")
    run: list[str] = []
    for line in lines[start:]:
        if not line.startswith("#"):
            break
        run.append(line.removeprefix("# ").removeprefix("#"))
    return "\n".join(run) + "\n"


def _assert_example(entry: Accepted) -> None:
    assert entry.function == "xǁJsonLinesExporterǁexport"
    assert entry.diff == (
        '-with self.path.open("a", encoding="utf-8") as handle:',
        '+with self.path.open("a", encoding="UTF-8") as handle:',
    )


def test_the_shipped_example_entry_is_valid(tmp_path: Path) -> None:
    """The commented-out example, uncommented, loads; so it cannot drift from the format."""
    example = example_toml(SHIPPED_ACCEPTED.read_text(encoding="utf-8"))

    (entry,) = load_accepted(_toml(tmp_path, example))
    _assert_example(entry)


@pytest.mark.parametrize("position", ["before", "after"])
def test_a_real_entry_beside_the_example_changes_nothing(tmp_path: Path, position: str) -> None:
    """A project may add an entry above or below the example; the example still extracts alone."""
    shipped = SHIPPED_ACCEPTED.read_text(encoding="utf-8")
    marker = "# [[accepted]]"
    if position == "before":
        index = shipped.index(marker)
        text = shipped[:index] + ENTRY + "\n" + shipped[index:]
    else:
        text = shipped.rstrip("\n") + "\n\n" + ENTRY
    path = tmp_path / "with-entry.toml"
    path.write_text(text, encoding="utf-8")

    assert Accepted("pkg.core", "xǁCǁm", ("-x = 1", "+x = 2"), "dead default") in load_accepted(
        path
    )
    (entry,) = load_accepted(_toml(tmp_path, example_toml(text)))
    _assert_example(entry)


def test_load_accepted_reads_a_valid_entry(tmp_path: Path) -> None:
    assert load_accepted(_toml(tmp_path, ENTRY)) == [
        Accepted("pkg.core", "xǁCǁm", ("-x = 1", "+x = 2"), "dead default")
    ]


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        (ENTRY.replace('reason = "dead default"\n', ""), "`reason` must be a non-empty string"),
        (ENTRY.replace("dead default", "   "), "`reason` must be a non-empty string"),
        (ENTRY.replace('reason = "dead default"', 'reason = ""'), "`reason`"),
        (ENTRY.replace('module = "pkg.core"', "module = 3"), "`module`"),
        (ENTRY.replace('function = "xǁCǁm"\n', ""), "`function`"),
        (ENTRY.replace("-    x = 1\n+    x = 2\n", "no change\n"), "no changed"),
        ("[[accepted]\n", "not valid TOML"),
        ('accepted = "x"\n', "array of tables"),
        ("accepted = [1]\n", "entry 1 is not a table"),
    ],
)
def test_load_accepted_rejects_a_bad_file(tmp_path: Path, text: str, fragment: str) -> None:
    path = _toml(tmp_path, text)
    with pytest.raises(AcceptedFileError) as err:
        load_accepted(path)
    assert fragment in str(err.value)
    assert str(path) in str(err.value)


def test_a_bad_entry_message_names_the_entry_and_function(tmp_path: Path) -> None:
    with pytest.raises(AcceptedFileError, match=r"entry 2 \(pkg\.core\.xǁCǁm\)"):
        load_accepted(_toml(tmp_path, ENTRY + ENTRY.replace("dead default", "")))


SURVIVOR = "pkg.core.xǁCǁm__mutmut_7"
RESULTS = [(SURVIVOR, "survived"), ("pkg.core.x_a__mutmut_1", "killed")]
ACC = Accepted("pkg.core", "xǁCǁm", ("-x = 1", "+x = 2"), "dead default")


def test_matching_survives_renumbering_but_not_a_different_diff_or_function() -> None:
    diffs = {SURVIVOR: ("-x = 1", "+x = 2")}
    assert classify(RESULTS, diffs, [ACC]) == ([], [SURVIVOR], [], [])
    other_diff = {SURVIVOR: ("-x = 1", "+x = 3")}
    assert classify(RESULTS, other_diff, [ACC])[:2] == ([SURVIVOR], [])
    other_fn = Accepted("pkg.core", "xǁCǁother", ACC.diff, "r")
    assert classify(RESULTS, diffs, [other_fn])[:2] == ([SURVIVOR], [])
    reordered = Accepted("pkg.core", "xǁCǁm", ("+x = 2", "-x = 1"), "r")
    assert classify(RESULTS, diffs, [reordered])[:2] == ([SURVIVOR], [])


def test_classify_reports_stale_entries_and_undiffed_survivors() -> None:
    open_names, accepted, stale, undiffed = classify(RESULTS, {}, [ACC])
    assert (open_names, accepted, stale, undiffed) == ([SURVIVOR], [], [ACC], [SURVIVOR])


def test_decide_with_accepted_survivors() -> None:
    results = [("a", "survived"), ("b", "no tests")]
    assert decide(results, 7, frozenset({"a", "b"})) == "close"
    assert decide(results, None, frozenset({"a", "b"})) == "none"
    assert decide(results, 7, frozenset({"a"})) == "update"
    assert decide(results, None, frozenset({"a"})) == "create"
    assert decide([], 7, frozenset({"a"})) == "skip"


def test_score_names_the_accepted_count_without_changing_the_rest() -> None:
    results = [("k", "killed"), ("s", "survived")]
    assert (
        score(results, 1)
        == "50.0% (1 of 2 mutants killed); 1 more survived but are accepted as equivalent"
    )
    assert score(results, 0) == score(results) == "50.0% (1 of 2 mutants killed)"


def test_body_counts_accepted_and_lists_stale_and_undiffed() -> None:
    results = [("a", "survived"), ("b", "survived"), ("c", "survived"), ("k", "killed")]
    body = render_body(
        results,
        URL,
        "2026-01-04",
        accepted_names=["a"],
        stale=[ACC],
        undiffed_names=["c"],
    )
    assert "left 2 mutant(s) alive" in body
    assert "- Accepted as equivalent: 1" in body
    assert "- `a`" not in body
    assert "- `b`" in body
    assert "Stale entries" in body
    assert "`pkg.core` `xǁCǁm`: dead default" in body
    assert "1 survivor(s) have no diff" in body


def test_body_truncates_the_stale_list_and_stays_within_the_limit() -> None:
    stale = [Accepted("pkg.m", f"x_f{i}", ("-a",), "r" * 40) for i in range(500)]
    results = [(f"pkg.m.x_s{i}__mutmut_1", "survived") for i in range(3000)]
    body = render_body(results, URL, "2026-01-04", stale=stale)

    assert len(body) <= MAX_BODY_CHARS
    assert any(line.startswith("- … and ") and line.endswith("more.") for line in body.splitlines())


def _accepted_file(tmp_path: Path) -> Path:
    return _toml(tmp_path, ENTRY.replace('"xǁCǁm"', '"xǁCǁm"'))


def _diffs_file(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "diffs.txt"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_bad_accepted_file_fails_before_any_gh_call(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    gh = FakeGh()
    bad = _toml(tmp_path, ENTRY.replace("dead default", ""))

    assert _run(_write(tmp_path, LISTING), gh, "--accepted", str(bad)) == 1
    assert gh.calls == []
    assert capsys.readouterr().err.startswith("Error: ")


def test_all_survivors_accepted_closes_and_lists_stale_entries(tmp_path: Path) -> None:
    gh = FakeGh([{"number": 9, "title": TITLE}])
    stale = ENTRY.replace("xǁCǁm", "x_gone")
    accepted = _toml(tmp_path, ENTRY + stale)
    diffs = _diffs_file(tmp_path, f"# {SURVIVOR}: survived\n-    x = 1\n+    x = 2\n")
    results = _write(tmp_path, f"    {SURVIVOR}: survived\n    pkg.core.x_a__mutmut_1: killed\n")

    assert _run(results, gh, "--accepted", str(accepted), "--diffs", str(diffs)) == 0

    assert gh.verbs() == ["list", "comment", "close"]
    comment = gh.calls[1][0][gh.calls[1][0].index("--body") + 1]
    assert "x_gone" in comment


def test_a_missing_diffs_file_leaves_every_survivor_open(tmp_path: Path) -> None:
    gh = FakeGh()
    results = _write(tmp_path, f"    {SURVIVOR}: survived\n")

    assert _run(results, gh, "--accepted", str(_accepted_file(tmp_path)),
                "--diffs", str(tmp_path / "none.txt")) == 0  # fmt: skip

    ((_, stdin),) = [c for c in gh.calls if c[0][:2] == ["issue", "create"]]
    assert stdin is not None
    assert "no diff" in stdin
    assert f"- `{SURVIVOR}`" in stdin


def test_stale_entries_print_a_warning(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    gh = FakeGh()
    assert _run(_write(tmp_path, LISTING), gh, "--accepted", str(_accepted_file(tmp_path))) == 0
    assert "::warning::" in capsys.readouterr().out


@pytest.mark.parametrize("status", ["not checked", "suspicious", "segfault", "no tests"])
def test_decide_never_closes_on_a_run_that_judged_no_mutant(status: str) -> None:
    results = [(f"m{n}", status) for n in range(10)]
    accepted = frozenset(name for name, _ in results)

    assert decide(results, 7, accepted) != "close"
    assert decide(results, None, accepted) != "none"


@pytest.mark.parametrize("status", ["not checked", "suspicious", "segfault"])
def test_decide_skips_a_run_that_judged_no_mutant(status: str) -> None:
    results = [(f"m{n}", status) for n in range(10)]

    assert decide(results, 7) == "skip"
    assert decide(results, None) == "skip"


@pytest.mark.parametrize("judged", ["killed", "timeout"])
def test_decide_still_closes_a_run_that_judged_a_mutant(judged: str) -> None:
    """A run cut short after one verdict, the rest not checked, is a real run."""
    results = [("a", judged), *((f"m{n}", "not checked") for n in range(9))]

    assert decide(results, 7) == "close"
    assert decide(results, None) == "none"

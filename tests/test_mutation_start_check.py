"""Tests for tools/mutation_start_check.py (#1547).

The decisions are tested against a fake mutmut that returns canned output. The real mutmut runs
in a scratch project too, with a package that is not named ``gnome_connection_manager``, so a name that the
script hard-coded would fail there.
"""

from __future__ import annotations

import os
import sys
import textwrap
from collections.abc import Sequence
from pathlib import Path

import pytest

from tools.mutation_start_check import (
    NOTHING_TO_TEST,
    PASSING_STATUSES,
    SENTINEL,
    check,
    clean_output,
    main,
    make_runner,
    parse_listing,
)

MUTANT = "pkg.mod.x_f__mutmut_1"


class FakeMutmut:
    """Answers each mutmut command from a table and records the commands it was given."""

    def __init__(
        self,
        run_sentinel: tuple[int, str],
        listing: tuple[int, str] = (0, ""),
        covering: dict[str, str] | None = None,
        run_mutant: tuple[int, str] = (0, ""),
        final_listing: tuple[int, str] | None = None,
    ) -> None:
        self.run_sentinel = run_sentinel
        self.listing = listing
        self.covering = covering or {}
        self.run_mutant = run_mutant
        self.final_listing = final_listing
        self.calls: list[list[str]] = []
        self.ran_mutant = False

    def __call__(self, args: Sequence[str]) -> tuple[int, str]:
        self.calls.append(list(args))
        if args[0] == "run" and args[1] == SENTINEL:
            return self.run_sentinel
        if args[0] == "run":
            self.ran_mutant = True
            return self.run_mutant
        if args[0] == "results":
            if self.ran_mutant and self.final_listing is not None:
                return self.final_listing
            return self.listing
        if args[0] == "tests-for-mutant":
            return 0, self.covering.get(args[1], "")
        raise AssertionError(args)

    @property
    def commands(self) -> list[str]:
        return [c[0] for c in self.calls]


def _reached() -> tuple[int, str]:
    return 1, f"AssertionError: Filtered for specific mutants\nFilter: ('{SENTINEL}',)"


def _fake(status: str) -> FakeMutmut:
    return FakeMutmut(
        run_sentinel=_reached(),
        listing=(0, f"    {MUTANT}: not checked\n"),
        covering={MUTANT: "tests/test_a.py::test_a\n"},
        final_listing=(0, f"    {MUTANT}: {status}\n"),
    )


@pytest.mark.parametrize("status", PASSING_STATUSES)
def test_a_tested_mutant_passes(
    status: str, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake(status)
    assert check(tmp_path, fake) == 0
    assert f"checked {MUTANT}: {status}" in capsys.readouterr().out
    assert ["run", MUTANT] in fake.calls


@pytest.mark.parametrize("status", ["no tests", "suspicious", "segfault", "not checked", "skipped"])
def test_another_status_fails(status: str, tmp_path: Path) -> None:
    assert check(tmp_path, _fake(status)) == 1


def test_a_mutant_missing_from_the_final_listing_fails(tmp_path: Path) -> None:
    fake = _fake("killed")
    fake.final_listing = (0, "")
    assert check(tmp_path, fake) == 1


def test_a_failing_mutant_run_fails_with_its_output(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = _fake("killed")
    fake.run_mutant = (1, "mutant run broke")
    assert check(tmp_path, fake) == 1
    assert "mutant run broke" in capsys.readouterr().out


def test_a_failing_test_fails_with_its_output_and_runs_nothing_else(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    output = (
        "FAILED tests/test_frame.py::test_caller\n1 failed, 9 passed\n"
        "failed to collect stats. runner returned 1"
    )
    fake = FakeMutmut(run_sentinel=(1, output), listing=(0, ""))
    assert check(tmp_path, fake) == 1
    assert "FAILED tests/test_frame.py::test_caller" in capsys.readouterr().out
    assert ["run", MUTANT] not in fake.calls
    assert "tests-for-mutant" not in fake.commands


def test_a_project_with_nothing_to_mutate_is_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    fake = FakeMutmut(
        run_sentinel=(1, f"Stopping early, because we {NOTHING_TO_TEST}."), listing=(0, "")
    )
    assert check(tmp_path, fake) == 0
    assert "skipped" in capsys.readouterr().out
    assert fake.commands == ["run", "results"]


def test_an_empty_listing_with_another_message_fails(tmp_path: Path) -> None:
    assert check(tmp_path, FakeMutmut(run_sentinel=(1, "some crash"), listing=(0, ""))) == 1


def test_a_crashing_results_command_fails_even_with_the_known_message(tmp_path: Path) -> None:
    fake = FakeMutmut(run_sentinel=(1, NOTHING_TO_TEST), listing=(1, "Traceback"))
    assert check(tmp_path, fake) == 1


def test_mutants_that_no_test_covers_fail(tmp_path: Path) -> None:
    fake = FakeMutmut(
        run_sentinel=(1, NOTHING_TO_TEST), listing=(0, f"    {MUTANT}: not checked\n")
    )
    assert check(tmp_path, fake) == 1
    assert ["run", MUTANT] not in fake.calls


def test_the_first_covered_mutant_is_run(tmp_path: Path) -> None:
    other = "pkg.mod.x_g__mutmut_1"
    fake = FakeMutmut(
        run_sentinel=_reached(),
        listing=(0, f"    {MUTANT}: not checked\n    {other}: not checked\n"),
        covering={other: "tests/test_a.py::test_a\n"},
        final_listing=(0, f"    {other}: killed\n"),
    )
    assert check(tmp_path, fake) == 0
    assert ["run", other] in fake.calls
    assert ["run", MUTANT] not in fake.calls


def test_an_existing_mutants_directory_stops_the_run_untouched(tmp_path: Path) -> None:
    kept = tmp_path / "mutants" / "stats.json"
    kept.parent.mkdir()
    kept.write_text("old")
    fake = _fake("killed")
    assert check(tmp_path, fake) == 1
    assert fake.calls == []
    assert kept.read_text() == "old"


def test_parse_listing_splits_on_the_last_separator() -> None:
    assert parse_listing("    a.b: caught by type check\n\nnoise\n") == [
        ("a.b", "caught by type check")
    ]


def test_clean_output_drops_spinner_redraws_and_blank_lines() -> None:
    assert clean_output("a\rb\n\n  \nc\n") == "a\nb\nc"


def test_github_annotation_only_on_github(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    check(tmp_path, FakeMutmut(run_sentinel=(1, "crash"), listing=(0, "")))
    assert "::error::" in capsys.readouterr().out
    monkeypatch.delenv("GITHUB_ACTIONS")
    check(tmp_path, FakeMutmut(run_sentinel=(1, "crash"), listing=(0, "")))
    assert "::error::" not in capsys.readouterr().out


def test_main_uses_the_runner_it_is_given(tmp_path: Path) -> None:
    fake = _fake("killed")
    assert main(["--root", str(tmp_path)], runner=fake) == 0


# Real mutmut, in a scratch project whose package is not named gnome_connection_manager.
real_mutmut = pytest.mark.skipif(
    sys.platform != "linux",
    reason="runs the real mutmut, which the weekly workflow runs on Linux only",
)

# The scratch project needs no pytest plugin, so it loads none: one in the environment that
# cannot be imported would stop its pytest before it collects a test (#1574).
PYPROJECT = textwrap.dedent(
    """\
    [project]
    name = "demo-app"
    version = "0.0.0"

    [tool.mutmut]
    source_paths = ["src/"]
    pytest_add_cli_args_test_selection = ["tests/"]
    pytest_add_cli_args = ["--assert=plain"]

    [tool.pytest.ini_options]
    addopts = ["--disable-plugin-autoload"]
    """
)

CORE = textwrap.dedent(
    """\
    import sys


    def double(x: int) -> int:
        return x * 2


    def caller_file() -> str:
        return sys._getframe(1).f_code.co_filename
    """
)

NO_FUNCTIONS = 'NAME = "demo"\n'


def _project(root: Path, source: str, test: str) -> Path:
    (root / "src" / "demo_app").mkdir(parents=True)
    (root / "tests").mkdir()
    (root / "pyproject.toml").write_text(PYPROJECT, encoding="utf-8")
    (root / "src" / "demo_app" / "__init__.py").write_text("", encoding="utf-8")
    (root / "src" / "demo_app" / "core.py").write_text(source, encoding="utf-8")
    (root / "tests" / "test_core.py").write_text(test, encoding="utf-8")
    return root


@real_mutmut
def test_real_a_test_that_fails_on_rewritten_code_fails_the_check(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    test = textwrap.dedent(
        """\
        from demo_app import core


        def test_double() -> None:
            assert core.double(2) == 4


        def test_caller_frame() -> None:
            assert core.caller_file().endswith("test_core.py")
        """
    )
    root = _project(tmp_path, CORE, test)
    assert check(root, make_runner(root)) == 1
    assert "test_caller_frame" in capsys.readouterr().out


@real_mutmut
def test_real_the_same_project_without_that_test_passes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    test = (
        "from demo_app import core\n\n\n"
        "def test_double() -> None:\n    assert core.double(2) == 4\n"
    )
    root = _project(tmp_path, CORE, test)
    assert check(root, make_runner(root)) == 0
    assert "checked demo_app.core.x_double__mutmut_" in capsys.readouterr().out


@real_mutmut
def test_real_an_unimportable_plugin_in_the_environment_does_not_fail(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    site = tmp_path / "site"
    dist_info = site / "badplug-1.0.dist-info"
    dist_info.mkdir(parents=True)
    (dist_info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: badplug\nVersion: 1.0\n", encoding="utf-8"
    )
    (dist_info / "entry_points.txt").write_text(
        "[pytest11]\nbadplug = badplug_missing.plugin\n", encoding="utf-8"
    )
    paths = [str(site), os.environ.get("PYTHONPATH", "")]
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join(path for path in paths if path))
    test = (
        "from demo_app import core\n\n\n"
        "def test_double() -> None:\n    assert core.double(2) == 4\n"
    )
    root = _project(tmp_path / "project", CORE, test)
    assert check(root, make_runner(root)) == 0
    assert "checked demo_app.core.x_double__mutmut_" in capsys.readouterr().out


@real_mutmut
def test_real_a_surviving_mutant_does_not_fail(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    test = "from demo_app import core\n\n\ndef test_double() -> None:\n    core.double(2)\n"
    root = _project(tmp_path, CORE, test)
    assert check(root, make_runner(root)) == 0
    assert ": survived." in capsys.readouterr().out


@real_mutmut
def test_real_a_package_with_nothing_to_mutate_is_skipped(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    test = (
        "from demo_app import core\n\n\ndef test_name() -> None:\n    assert core.NAME == 'demo'\n"
    )
    root = _project(tmp_path, NO_FUNCTIONS, test)
    assert check(root, make_runner(root)) == 0
    assert "skipped" in capsys.readouterr().out

"""Tests for tools/doit/testing.py task wiring."""

from __future__ import annotations

import os
import shlex
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import ClassVar

import pytest

from tools.doit import testing
from tools.doit.testing import task_code_test, usable_cpu_count


class TestTaskTest:
    """``task_code_test`` depends on ``deps_check`` first (#1033).

    ``deps_check`` warns, without failing, when the environment has drifted
    from ``uv.lock`` — the replacement for the ``post-merge``/``post-checkout``
    pre-commit hooks that used to auto-sync on checkout.
    """

    def test_depends_on_env_check(self) -> None:
        assert "deps_check" in task_code_test()["task_dep"]

    @staticmethod
    def _tokens() -> list[str]:
        action = task_code_test()["actions"][0]
        assert isinstance(action, str)
        return shlex.split(action)

    def test_still_runs_pytest_in_parallel(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """#1343: an explicit worker count from usable CPUs, not ``-n auto``."""
        monkeypatch.delenv("PYTEST_XDIST_AUTO_NUM_WORKERS", raising=False)
        monkeypatch.setattr(testing, "count_live_xdist_runs", lambda: 0)
        tokens = self._tokens()
        assert tokens[:3] == ["uv", "run", "pytest"]
        assert "-n" in tokens
        assert tokens[tokens.index("-n") + 1] == str(usable_cpu_count())

    def test_env_override_keeps_auto(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "2")
        tokens = self._tokens()
        assert tokens[tokens.index("-n") + 1] == "auto"

    def test_empty_env_override_is_unset(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "")
        monkeypatch.setattr(testing, "count_live_xdist_runs", lambda: 0)
        tokens = self._tokens()
        assert tokens[tokens.index("-n") + 1] == str(usable_cpu_count())

    def test_failure_output_is_terse(self) -> None:
        """#1075: quiet, failure summary and short tracebacks."""
        tokens = self._tokens()
        assert "-q" in tokens
        assert "-rfE" in tokens
        assert "--tb=short" in tokens

    def test_has_no_verbose_flag(self) -> None:
        """#1075: ``-v`` prints one PASSED line per test into the failure dump."""
        tokens = self._tokens()
        assert not {"-v", "-vv", "--verbose"} & set(tokens)

    def test_verbosity_is_zero(self) -> None:
        assert task_code_test()["verbosity"] == 0


class TestUsableCpuCount:
    """#1343: CPUs this process may use, with a fallback chain and a floor of 1."""

    def test_uses_process_cpu_count(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(os, "process_cpu_count", lambda: 5, raising=False)
        assert usable_cpu_count() == 5

    def test_falls_back_to_affinity(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delattr(os, "process_cpu_count", raising=False)
        monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: {0, 1, 2}, raising=False)
        assert usable_cpu_count() == 3

    def test_falls_back_to_cpu_count(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delattr(os, "process_cpu_count", raising=False)
        monkeypatch.delattr(os, "sched_getaffinity", raising=False)
        monkeypatch.setattr(os, "cpu_count", lambda: 7)
        assert usable_cpu_count() == 7

    def test_floor_is_one(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delattr(os, "process_cpu_count", raising=False)
        monkeypatch.delattr(os, "sched_getaffinity", raising=False)
        monkeypatch.setattr(os, "cpu_count", lambda: None)
        assert usable_cpu_count() == 1

    def test_none_process_cpu_count_falls_through(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(os, "process_cpu_count", lambda: None, raising=False)
        monkeypatch.setattr(os, "sched_getaffinity", lambda _pid: {0, 1}, raising=False)
        assert usable_cpu_count() == 2


class TestIsXdistMain:
    """#1344: only the interpreter running pytest with xdist workers counts."""

    @pytest.mark.parametrize(
        "argv",
        [
            ["/v/bin/python3", "/v/bin/pytest", "-n", "4", "-q"],
            ["python", "-m", "pytest", "-n4"],
            ["pytest", "--numprocesses=auto"],
            ["python.exe", "C:\\v\\Scripts\\pytest.exe", "-n", "2"],
            ["python", "/v/bin/pytest", "-n=3"],
        ],
    )
    def test_true(self, argv: list[str]) -> None:
        assert testing._is_xdist_main(argv)

    @pytest.mark.parametrize(
        "argv",
        [
            ["uv", "run", "pytest", "-n", "4"],
            ["/bin/sh", "-c", "uv run pytest -n 4"],
            ["python", "-c", "import sys;exec(eval(sys.stdin.readline()))"],
            ["python", "/v/bin/pytest", "-q"],
            ["python", "/v/bin/pytest", "-n", "0"],
            ["python", "-m", "pytest", "-n"],
            ["python"],
            [],
        ],
    )
    def test_false(self, argv: list[str]) -> None:
        assert not testing._is_xdist_main(argv)


class TestLinuxArgvs:
    """#1344: read argv from a fake /proc."""

    @staticmethod
    def _proc(tmp_path: Path) -> Path:
        proc = tmp_path / "proc"
        for pid, args in (("100", ["python", "pytest", "-n", "4"]), ("200", ["bash"])):
            (proc / pid).mkdir(parents=True)
            (proc / pid / "cmdline").write_bytes("\0".join(args).encode() + b"\0")
        (proc / "self").mkdir()
        (proc / "300").mkdir()  # no cmdline: unreadable, skipped
        return proc

    def test_reads_digit_entries(self, tmp_path: Path) -> None:
        proc = self._proc(tmp_path)
        uid = os.stat(tmp_path).st_uid
        argvs = testing._linux_argvs(uid, 0, proc)
        assert sorted(argvs) == [["bash"], ["python", "pytest", "-n", "4"]]

    def test_excludes_self_pid(self, tmp_path: Path) -> None:
        proc = self._proc(tmp_path)
        uid = os.stat(tmp_path).st_uid
        assert testing._linux_argvs(uid, 100, proc) == [["bash"]]

    def test_other_uid_excluded(self, tmp_path: Path) -> None:
        proc = self._proc(tmp_path)
        uid = os.stat(tmp_path).st_uid
        assert testing._linux_argvs(uid + 1, 0, proc) == []


class TestMacosArgvs:
    """#1344: parse ``ps`` output through an injected runner."""

    @staticmethod
    def _runner(
        stdout: str,
        returncode: int = 0,
        calls: list[tuple[list[str], dict[str, object]]] | None = None,
    ) -> Callable[..., subprocess.CompletedProcess[str]]:
        def run(cmd: list[str], **kwargs: object) -> subprocess.CompletedProcess[str]:
            if calls is not None:
                calls.append((cmd, kwargs))
            return subprocess.CompletedProcess(cmd, returncode, stdout, "")

        return run

    def test_parses_and_skips(self) -> None:
        out = "  123 /x/python /x/pytest -n 4\n  456 bash\n\n  oops\n  789 skipme\n"
        argvs = testing._macos_argvs(1, 789, self._runner(out))
        assert argvs == [["/x/python", "/x/pytest", "-n", "4"], ["bash"]]

    def test_nonzero_exit_is_empty(self) -> None:
        assert testing._macos_argvs(1, 0, self._runner("123 bash\n", returncode=1)) == []

    def test_uses_list_args_without_shell(self) -> None:
        calls: list[tuple[list[str], dict[str, object]]] = []
        testing._macos_argvs(7, 0, self._runner("", calls=calls))
        cmd, kwargs = calls[0]
        assert cmd[:3] == ["ps", "-U", "7"]
        assert not kwargs.get("shell")


class TestCountLiveXdistRuns:
    """#1344: routing by platform and never raising."""

    MAIN: ClassVar[list[str]] = ["python", "pytest", "-n", "2"]

    @pytest.fixture(autouse=True)
    def _posix_uid(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """Windows has no ``os.getuid``; the linux/darwin routing tests run there too."""
        if not hasattr(os, "getuid"):
            monkeypatch.setattr(os, "getuid", lambda: 1000, raising=False)

    def test_windows_is_zero_without_listing(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom(*_a: object) -> list[list[str]]:
            raise AssertionError("must not list")

        monkeypatch.setattr(testing, "_linux_argvs", boom)
        monkeypatch.setattr(testing, "_macos_argvs", boom)
        assert testing.count_live_xdist_runs("win32") == 0

    def test_linux_counts_mains_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        listing = [self.MAIN, self.MAIN, ["uv", "run", "pytest", "-n", "2"], ["bash"]]
        monkeypatch.setattr(testing, "_linux_argvs", lambda *_a: listing)
        assert testing.count_live_xdist_runs("linux") == 2

    def test_darwin_routes_to_macos(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(testing, "_macos_argvs", lambda *_a: [self.MAIN])
        assert testing.count_live_xdist_runs("darwin") == 1

    @pytest.mark.parametrize(
        "exc", [OSError("x"), ValueError("x"), subprocess.TimeoutExpired("ps", 5)]
    )
    def test_failure_is_zero(self, monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
        def boom(*_a: object) -> list[list[str]]:
            raise exc

        monkeypatch.setattr(testing, "_linux_argvs", boom)
        assert testing.count_live_xdist_runs("linux") == 0


class TestXdistWorkersArg:
    """#1344: usable CPUs divided among live runs, floor 1."""

    @pytest.mark.parametrize(("live", "expected"), [(0, "6"), (1, "3"), (2, "2"), (10, "1")])
    def test_divides(self, monkeypatch: pytest.MonkeyPatch, live: int, expected: str) -> None:
        monkeypatch.delenv("PYTEST_XDIST_AUTO_NUM_WORKERS", raising=False)
        monkeypatch.setattr(testing, "usable_cpu_count", lambda: 6)
        monkeypatch.setattr(testing, "count_live_xdist_runs", lambda: live)
        assert testing._xdist_workers_arg() == expected

    def test_override_skips_count(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def boom() -> int:
            raise AssertionError("must not count")

        monkeypatch.setenv("PYTEST_XDIST_AUTO_NUM_WORKERS", "2")
        monkeypatch.setattr(testing, "count_live_xdist_runs", boom)
        assert testing._xdist_workers_arg() == "auto"

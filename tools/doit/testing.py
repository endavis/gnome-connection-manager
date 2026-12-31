"""Testing-related doit tasks."""

import os
import subprocess  # nosec B404  # runs `ps` with list args to count live xdist runs on macOS
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from doit.tools import title_with_actions


def _positive_int(value: object) -> int | None:
    """Return ``value`` when it is an int above zero, else ``None``."""
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return None


def usable_cpu_count() -> int:
    """Return the number of CPUs this process may use, at least 1.

    Prefers ``os.process_cpu_count()`` (3.13+), then the scheduler affinity, then
    ``os.cpu_count()``. pytest-xdist's ``-n auto`` prefers the host's physical core
    count over the affinity, so overlapping runs oversubscribe (#1343).
    """
    process_cpu_count = getattr(os, "process_cpu_count", None)
    if process_cpu_count is not None:
        found: int | None = _positive_int(process_cpu_count())
        if found is not None:
            return found
    affinity = getattr(os, "sched_getaffinity", None)
    if affinity is not None:
        found = _positive_int(len(affinity(0)))
        if found is not None:
            return found
    found = _positive_int(os.cpu_count())
    return found if found is not None else 1


def _basename(arg: str) -> str:
    """Return the last component of ``arg``, splitting on ``/`` and ``\\``."""
    return arg.replace("\\", "/").rsplit("/", 1)[-1]


def _strip_exe(name: str) -> str:
    """Return ``name`` lowercased without a trailing ``.exe``."""
    lowered = name.lower()
    return lowered[:-4] if lowered.endswith(".exe") else lowered


def _has_xdist_flag(args: Sequence[str]) -> bool:
    """Return True when ``args`` holds an xdist worker flag with a value other than 0."""
    for index, arg in enumerate(args):
        value: str | None = None
        if arg in ("-n", "--numprocesses"):
            value = args[index + 1] if index + 1 < len(args) else None
        elif arg.startswith("--numprocesses="):
            value = arg.split("=", 1)[1]
        elif arg.startswith("-n="):
            value = arg[3:]
        elif arg.startswith("-n") and not arg.startswith("--"):
            value = arg[2:]
        if value:
            return value != "0"
    return False


def _is_xdist_main(argv: Sequence[str]) -> bool:
    """Return True when ``argv`` is a pytest process that starts xdist workers (#1344).

    ``uv run`` parents, the shell doit spawns and xdist's execnet workers are not
    matched: only the interpreter running pytest (or the ``pytest`` script itself).
    """
    if not argv:
        return False
    first = _strip_exe(_basename(argv[0]))
    rest: Sequence[str]
    if first.startswith("python") and len(argv) > 1:
        second = _strip_exe(_basename(argv[1]))
        if second in ("pytest", "py.test"):
            rest = argv[2:]
        elif argv[1] == "-m" and len(argv) > 2 and argv[2] == "pytest":
            rest = argv[3:]
        else:
            return False
    elif first in ("pytest", "py.test"):
        rest = argv[1:]
    else:
        return False
    return _has_xdist_flag(rest)


def _linux_argvs(uid: int, self_pid: int, proc: Path = Path("/proc")) -> list[list[str]]:
    """Return the argv of each process owned by ``uid`` under ``proc``, except ``self_pid``."""
    argvs: list[list[str]] = []
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) == self_pid:
            continue
        try:
            if entry.stat().st_uid != uid:
                continue
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        argv = [part for part in raw.decode("utf-8", errors="replace").split("\0") if part]
        if argv:
            argvs.append(argv)
    return argvs


def _macos_argvs(
    uid: int,
    self_pid: int,
    run: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> list[list[str]]:
    """Return the argv of each process owned by ``uid`` from ``ps``, except ``self_pid``.

    ``ps`` joins argv with spaces, so a path holding spaces can be misread.
    """
    result = run(
        ["ps", "-U", str(uid), "-o", "pid=,command="],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=5,
        check=False,
    )
    if result.returncode != 0:
        return []
    argvs: list[list[str]] = []
    for line in result.stdout.splitlines():
        parts = line.split()
        if len(parts) < 2 or not parts[0].isdigit() or int(parts[0]) == self_pid:
            continue
        argvs.append(parts[1:])
    return argvs


def count_live_xdist_runs(platform: str = sys.platform) -> int:
    """Return how many pytest-xdist runs the current user has live, excluding this process.

    Reads ``/proc`` on Linux and ``ps`` on macOS. Windows, other platforms and any
    failure count 0, the #1343 behavior (#1344).
    """
    try:
        if platform.startswith("linux"):
            argvs = _linux_argvs(os.getuid(), os.getpid())
        elif platform == "darwin":
            argvs = _macos_argvs(os.getuid(), os.getpid())
        else:
            return 0
    except (OSError, ValueError, subprocess.SubprocessError):
        return 0
    return sum(1 for argv in argvs if _is_xdist_main(argv))


def _xdist_workers_arg() -> str:
    """Return the ``-n`` value: ``auto`` with the xdist env override, else a divided count."""
    if os.environ.get("PYTEST_XDIST_AUTO_NUM_WORKERS"):
        return "auto"
    return str(max(1, usable_cpu_count() // (count_live_xdist_runs() + 1)))


def task_code_test() -> dict[str, Any]:
    """Run pytest with parallel execution and terse failure output.

    ``-q -rfE --tb=short`` keeps the short tracebacks and the failure summary but drops
    the one ``PASSED`` line per test that ``-v`` printed (#1075). For per-test output,
    run ``uv run pytest -v`` directly.

    Passes ``-n <usable CPUs>`` rather than ``-n auto`` (#1343). When
    ``PYTEST_XDIST_AUTO_NUM_WORKERS`` is set, ``-n auto`` is kept so xdist's own
    override applies. Otherwise the CPUs are divided among the user's live xdist runs:
    ``usable CPUs // (live runs + 1)``, at least 1 (#1344).

    ``deps_check`` runs first (#1033): see ``tools/doit/quality.py::task_code_check``.
    """
    return {
        "task_dep": ["deps_check"],
        "actions": [f"uv run pytest -n {_xdist_workers_arg()} -q -rfE --tb=short"],
        "title": title_with_actions,
        "verbosity": 0,
    }


def task_code_coverage() -> dict[str, Any]:
    """Run pytest with coverage (note: parallel execution disabled for accurate coverage).

    Then checks the package alone against ``[tool.package_coverage] fail_under`` (#1527), from
    the data the run left behind. The combined gate is ``fail_under`` under
    ``[tool.coverage.report]``.
    """
    return {
        "actions": [
            "uv run pytest "
            "--cov --cov-report=term-missing "
            "--cov-report=html:tmp/htmlcov --cov-report=xml:tmp/coverage.xml -v",
            "uv run python tools/package_coverage.py",
        ],
        "title": title_with_actions,
    }


def task_code_mutate() -> dict[str, Any]:
    """Run mutation testing with mutmut."""
    return {
        "actions": [
            "uv run mutmut run",
            "uv run mutmut results",
        ],
        "title": title_with_actions,
        "verbosity": 2,
    }

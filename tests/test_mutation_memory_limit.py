"""``tests/conftest.py`` limits the memory of a process that tests a mutant (#1553).

A mutant can turn a loop into one that allocates without end, and mutmut limits
only CPU time. Each scenario runs in a child Python process that imports the real
``conftest.py``; a stub ``mutmut`` module in ``sys.modules`` stands in for mutmut.
Nothing here allocates without a bound: the one allocation test stops at 1 GB at
most, and refuses to start when the child has no limit.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform != "linux",
    reason="RLIMIT_AS is POSIX-only: Windows has no resource module, macOS may refuse it",
)

TESTS = Path(__file__).parent
MB = 1024**2

_CHILD = """
import resource, sys, types
if {stub_mutmut!r}:
    sys.modules["mutmut"] = types.ModuleType("mutmut")
sys.path.insert(0, {tests!r})
import conftest
soft = resource.getrlimit(resource.RLIMIT_AS)[0]
if {allocate!r}:
    if soft == resource.RLIM_INFINITY:
        sys.exit(3)  # no limit: never allocate
    chunks = []
    try:
        for _ in range(100):  # at most 1 GB
            chunks.append(bytearray(10 * 1024 * 1024))
    except MemoryError:
        print("stopped")
        sys.exit(0)
    print("not stopped")
    sys.exit(1)
print("inf" if soft == resource.RLIM_INFINITY else soft)
"""


def _run(
    value: str | None,
    *,
    stub_mutmut: bool = True,
    allocate: bool = False,
    before: tuple[int, int] | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run the child; *before* is an (soft, hard) address-space limit set before it starts."""
    import resource  # not on Windows; the module is skipped there

    env = {k: v for k, v in os.environ.items() if k != "MUTATION_MEMORY_LIMIT_MB"}
    if value is not None:
        env["MUTATION_MEMORY_LIMIT_MB"] = value

    def preset() -> None:
        if before:
            resource.setrlimit(resource.RLIMIT_AS, before)

    code = _CHILD.format(stub_mutmut=stub_mutmut, tests=str(TESTS), allocate=allocate)
    return subprocess.run(
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
        preexec_fn=preset,
    )


def test_a_runaway_allocation_is_stopped() -> None:
    result = _run("512", allocate=True)

    assert (result.returncode, result.stdout.strip()) == (0, "stopped"), result.stderr


def test_the_default_is_2_gb() -> None:
    assert _run(None).stdout.strip() == str(2048 * MB)


def test_a_project_can_raise_it() -> None:
    assert _run("4096").stdout.strip() == str(4096 * MB)


def test_zero_switches_it_off() -> None:
    assert _run("0").stdout.strip() == "inf"


def test_without_mutmut_nothing_is_limited() -> None:
    assert _run("512", stub_mutmut=False).stdout.strip() == "inf"


@pytest.mark.parametrize("value", ["abc", "-1", "1.5", "2GB"])
def test_a_bad_value_fails_clearly(value: str) -> None:
    result = _run(value)

    assert result.returncode != 0
    assert "MUTATION_MEMORY_LIMIT_MB" in result.stderr
    assert "whole number of megabytes" in result.stderr


def test_a_stricter_existing_limit_is_kept() -> None:
    result = _run("4096", before=(1024 * MB, -1))

    assert result.stdout.strip() == str(1024 * MB)

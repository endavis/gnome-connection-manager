"""A process reaped while a test helper looks at it counts as ended (#594).

Three scenario scripts each hold an ``ended(pid)``. Reading ``/proc/<pid>/stat`` from a
file opened before the process was reaped raises ProcessLookupError, not
FileNotFoundError, so a helper that caught only the second failed a scenario whose
process had ended. These tests run each script's own ``ended``, taken out of its source.
"""

from __future__ import annotations

import ast
import builtins
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from tests import test_rdp, test_rdp_tab, test_shortcut_target

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")

SCRIPTS = {
    "test_rdp": test_rdp._END_SCRIPT,
    "test_rdp_tab": test_rdp_tab._SCRIPT,
    "test_shortcut_target": test_shortcut_target._SCRIPT,
}


def helper(script: str, opener: Callable[..., Any] | None = None) -> Callable[..., bool]:
    """Return the script's own ``ended``, run with `opener` as its ``open``."""
    for node in ast.parse(script).body:
        if isinstance(node, ast.FunctionDef) and node.name == "ended":
            namespace: dict[str, Any] = {
                "os": os,
                "time": time,
                "pump": lambda seconds=0.0: time.sleep(seconds),
                "open": opener or builtins.open,
            }
            exec(compile(ast.Module([node], []), "<ended>", "exec"), namespace)
            found: Callable[..., bool] = namespace["ended"]
            return found
    raise AssertionError("the script has no ended()")


def call(name: str, pid: int, opener: Callable[..., Any] | None = None) -> bool:
    """Ask the named script's helper about `pid`; the one that waits is asked for no wait."""
    ended = helper(SCRIPTS[name], opener)
    return ended(pid, 0) if name == "test_shortcut_target" else ended(pid)


@pytest.fixture
def child() -> Iterator[subprocess.Popen[bytes]]:
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        yield process
    finally:
        if process.poll() is None:
            process.kill()
        process.wait()


def wait_for_zombie(pid: int) -> None:
    """Wait until the killed child is a zombie, which is when it has ended but is not reaped."""
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        with Path(f"/proc/{pid}/stat").open() as file:
            if file.read().rsplit(")", 1)[1].split()[0] == "Z":
                return
        time.sleep(0.005)
    raise AssertionError("the child never became a zombie")


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_live_process_has_not_ended(name: str, child: subprocess.Popen[bytes]) -> None:
    assert call(name, child.pid) is False


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_zombie_has_ended(name: str, child: subprocess.Popen[bytes]) -> None:
    os.kill(child.pid, signal.SIGKILL)
    wait_for_zombie(child.pid)
    assert call(name, child.pid) is True


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_reaped_process_has_ended(name: str, child: subprocess.Popen[bytes]) -> None:
    child.kill()
    child.wait()
    assert call(name, child.pid) is True


@pytest.mark.parametrize("name", SCRIPTS)
def test_a_process_reaped_after_the_open_has_ended(
    name: str, child: subprocess.Popen[bytes]
) -> None:
    """The file is open when the process is reaped, so the read raises ProcessLookupError."""

    def open_then_reap(path: str) -> Any:
        file = Path(path).open()  # noqa: SIM115 -- the caller reads it, then closes it
        child.kill()
        child.wait()
        return file

    assert call(name, child.pid, open_then_reap) is True

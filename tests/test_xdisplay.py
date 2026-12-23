"""`tests/xdisplay.py` (#509): an Xvfb of a run's own, shared by the suite and the sandbox.

An Xvfb also ends with the process that started it, killed or not (#628). The tests of that
start a process of their own to kill, as one killed in this process would be the run's.
"""

from __future__ import annotations

import os
import re
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from unittest.mock import call, patch

import pytest

from tests import xdisplay
from tests.test_sandbox import left_behind, needs_setpriv

needs_xvfb = pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb")

REPO = Path(__file__).resolve().parents[1]


def test_holder_reads_the_padded_pid_xvfb_writes(tmp_path: Path) -> None:
    lock = tmp_path / "lock"
    lock.write_text("      1234\n")
    assert xdisplay.holder(lock) == 1234


@pytest.mark.parametrize("content", [None, "", "garbage\n"])
def test_holder_is_none_while_the_lock_names_nobody(tmp_path: Path, content: str | None) -> None:
    lock = tmp_path / "lock"
    if content is not None:
        lock.write_text(content)
    assert xdisplay.holder(lock) is None


def test_lock_file_is_xvfbs() -> None:
    assert xdisplay.lock_file(95) == Path("/tmp/.X95-lock")


def test_free_number_skips_a_number_with_a_lock_file(tmp_path: Path) -> None:
    taken = {90, 91}

    def lock(number: int) -> Path:
        path = tmp_path / f"lock{number}"
        if number in taken:
            path.touch()
        return path

    with (
        patch.object(xdisplay, "lock_file", side_effect=lock),
        patch.object(xdisplay, "is_up", return_value=False),
    ):
        assert xdisplay.free_number() == 92


def test_free_number_skips_a_number_with_a_server(tmp_path: Path) -> None:
    with (
        patch.object(xdisplay, "lock_file", side_effect=lambda n: tmp_path / f"l{n}"),
        patch.object(xdisplay, "is_up", side_effect=lambda n: n == 90),
    ):
        assert xdisplay.free_number() == 91


def test_free_number_is_none_when_every_number_is_taken(tmp_path: Path) -> None:
    with patch.object(xdisplay, "is_up", return_value=True):
        assert xdisplay.free_number() is None


def test_start_is_none_without_xvfb() -> None:
    with patch.object(xdisplay.shutil, "which", return_value=None):
        assert xdisplay.start() is None


@needs_xvfb
def test_start_gives_a_display_that_is_up_and_ours_and_stop_ends_it() -> None:
    started = xdisplay.start()
    assert started is not None
    process, display = started
    try:
        number = int(display.removeprefix(":"))
        assert xdisplay.is_up(number)
        assert xdisplay.holder(xdisplay.lock_file(number)) == process.pid
    finally:
        xdisplay.stop(process)
    assert process.poll() is not None
    # The lock, not is_up: another worker may take the number as soon as it is free (#555).
    assert xdisplay.holder(xdisplay.lock_file(number)) != process.pid
    xdisplay.stop(process)  # safe once it has exited


@needs_xvfb
def test_a_display_whose_lock_names_another_process_is_not_ours() -> None:
    spawned: list[subprocess.Popen[bytes]] = []
    real_popen = subprocess.Popen
    real_is_up = xdisplay.is_up

    def recording_popen(argv: list[str], **kwargs: object) -> subprocess.Popen[bytes]:
        process = real_popen(argv, **kwargs)  # type: ignore[call-overload]
        spawned.append(process)
        # The clock is patched, so `start()` gives up after two sleeps, wherever Xvfb's
        # start-up has got to. Wait here instead, counting real sleeps, until the server is
        # up and so holds its lock: what ends it is then what the test measures (#568).
        display = next(word for word in argv if re.fullmatch(r":\d+", word))
        number = int(display.removeprefix(":"))
        for _ in range(500):
            if real_is_up(number) or process.poll() is not None:
                break
            time.sleep(0.02)
        return process  # type: ignore[no-any-return]

    try:
        with (
            patch.object(xdisplay, "ATTEMPTS", 2),
            patch.object(xdisplay, "free_number", side_effect=[95, 96]),
            patch.object(xdisplay, "is_up", return_value=True),
            patch.object(xdisplay, "holder", return_value=-1),
            patch.object(xdisplay, "give_up", wraps=xdisplay.give_up) as gave_up,
            patch.object(xdisplay.time, "monotonic", side_effect=_fast_clock()),
            patch.object(xdisplay.subprocess, "Popen", side_effect=recording_popen),
        ):
            assert xdisplay.start() is None
        assert len(spawned) == 2, "it tried again"
        assert all(process.poll() is not None for process in spawned), "and left none running"
        # That no lock names a process this test spawned, not that no lock is left: once
        # nothing leaves one, another worker may be given :95 or :96, and its lock names its
        # own server (#555, #568).
        ours = {process.pid for process in spawned}
        for number in (95, 96):
            named = xdisplay.holder(xdisplay.lock_file(number))
            assert named not in ours, f"the lock of :{number} names {named}, a process spawned here"
        # SIGTERM alone clears the lock of a server that is up, so the lock cannot tell
        # `give_up` from a bare `stop()`. That `start()` ends each attempt through it can.
        assert gave_up.call_args_list == [
            call(spawned[0], xdisplay.lock_file(95)),
            call(spawned[1], xdisplay.lock_file(96)),
        ]
    finally:
        for process in spawned:
            xdisplay.stop(process)


@pytest.mark.parametrize(
    ("holds", "kept"),
    [("the process", False), ("another process", True), ("no lock", False)],
)
def test_give_up_removes_the_lock_its_process_left(tmp_path: Path, holds: str, kept: bool) -> None:
    """A `sleep` stands in for an Xvfb that ends on SIGTERM leaving its lock (#568)."""
    process = subprocess.Popen(["sleep", "30"])
    lock = tmp_path / "lock"
    try:
        # Written as Xvfb writes one: the pid, padded to ten columns.
        if holds == "the process":
            lock.write_text(f"{process.pid:>10}\n")
        elif holds == "another process":
            lock.write_text(f"{os.getpid():>10}\n")
        xdisplay.give_up(process, lock)
        assert process.poll() is not None, "it ended the process"
        assert lock.exists() is kept
        if kept:
            assert xdisplay.holder(lock) == os.getpid(), "and left the other's lock as it was"
    finally:
        xdisplay.stop(process)


def _fast_clock():
    """A clock that jumps 4 s a reading, so a 10 s wait ends in a few."""
    value = 0.0

    def clock() -> float:
        nonlocal value
        value += 4.0
        return value

    return clock


def test_stop_kills_what_will_not_terminate() -> None:
    process = subprocess.Popen(  # noqa: S603  # a fixed list: sh running a constant script, with no input from outside
        ["/bin/sh", "-c", "trap '' TERM; echo ready; while :; do sleep 1; done"],
        stdout=subprocess.PIPE,
    )
    try:
        assert process.stdout is not None
        process.stdout.readline()
        xdisplay.stop(process, grace=0.3)
        assert process.poll() is not None
    finally:
        process.kill()
        process.wait()
        if process.stdout:
            process.stdout.close()


# --- an Xvfb ends with the process that started it (#628) ------------------------------


@needs_setpriv
def test_end_with_parent_runs_nothing_where_the_parent_is_another() -> None:
    """`sh` checks the parent, for one that has ended before `setpriv` has asked (#628).

    That moment is too short to hit on purpose, so the pid named is another's, which `sh`
    cannot tell from a parent that is gone: the command is a child of this process, finds that
    `$PPID` is not the pid it was given, and runs nothing. Named as it is by default, with
    this process, it runs.
    """
    command = ["/bin/sh", "-c", "echo ran"]
    ours = subprocess.run(
        xdisplay.end_with_parent(command), capture_output=True, text=True, timeout=30, check=False
    )
    other = subprocess.run(
        xdisplay.end_with_parent(command, parent=os.getppid()),
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )

    assert (ours.returncode, ours.stdout) == (0, "ran\n"), ours.stderr
    assert (other.returncode, other.stdout) == (1, ""), other.stderr


@needs_setpriv
def test_popen_gives_the_pid_the_command_has_as_its_own() -> None:
    """`setpriv` and `sh` each exec the next, so `Popen`'s pid is the command's.

    `start()` counts a display as its own only once the lock file names that pid, and an
    Xvfb writes the pid it has itself.
    """
    with subprocess.Popen(
        xdisplay.end_with_parent(["/bin/sh", "-c", "echo $$"]), stdout=subprocess.PIPE, text=True
    ) as process:
        printed, _ = process.communicate(timeout=30)

        assert int(printed) == process.pid


def test_end_with_parent_is_the_command_itself_without_setpriv() -> None:
    """Where util-linux's `setpriv` is not installed, the server starts as it did before."""
    command = ["/usr/bin/Xvfb", ":95", "-screen", "0", xdisplay.SCREEN]

    def which(name: str) -> str | None:
        return None if name == "setpriv" else f"/usr/bin/{name}"

    with patch.object(xdisplay.shutil, "which", side_effect=which):
        assert xdisplay.end_with_parent(command) == command
        assert xdisplay.end_with_parent(command, parent=1) == command


# What a process that starts an Xvfb runs: it says which, then waits for its input to end.
# It never stops the server, as a process that has been killed cannot.
STARTS_AN_XVFB = """
import sys

from tests import xdisplay

started = xdisplay.start()
assert started is not None, "no Xvfb came up"
process, display = started
print(display.removeprefix(":"), process.pid, flush=True)
sys.stdin.read()
"""


def first_line(process: subprocess.Popen[str], seconds: float = 60.0) -> str:
    """The first line `process` prints, or "" if it ends without one or is silent for `seconds`."""
    assert process.stdout is not None
    ready, _, _ = select.select([process.stdout], [], [], seconds)
    return process.stdout.readline() if ready else ""


@needs_xvfb
@needs_setpriv
@pytest.mark.parametrize("how", ["killed", "exits"])
def test_an_xvfb_ends_with_the_process_that_started_it(how: str) -> None:
    """The server ends with its starter, which does not stop it, and could not if killed (#628).

    A child Python starts an Xvfb through the real `start()`, says which and waits. It is then
    killed, which runs nothing of its own, or let go to end as a script does that never stops
    its server. Either way `left_behind` must find no server running and no lock naming it.
    """
    servers: dict[int, int] = {}
    left: list[str] = []
    with subprocess.Popen(
        [sys.executable, "-c", STARTS_AN_XVFB],
        cwd=REPO,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        text=True,
    ) as starter:
        try:
            said = first_line(starter)
            assert said, f"the starter started no Xvfb, and has ended with {starter.poll()}"
            number, pid = map(int, said.split())
            servers[number] = pid
            if how == "killed":
                starter.kill()
            else:
                assert starter.stdin is not None
                starter.stdin.close()
            ended = -signal.SIGKILL if how == "killed" else 0
            assert starter.wait(timeout=30) == ended
        finally:
            # However it ended, nothing is left of the run: a server still up is ended by its
            # pid, and its lock removed, so that a failure here takes no number from the next run.
            if starter.poll() is None:
                starter.kill()
            left = left_behind(servers)
    assert left == [], f"left by a starter that {how}: {left}"

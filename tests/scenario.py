"""Start a script that runs the real GTK, and judge how it ended (#631, #622).

`tests/conftest.py` stubs all of `gi`, so a test that wants the real GTK starts a Python of its
own on a script and reads what the script wrote. `run_script` does that for a script that needs
no talking to, `running_script` for one the test talks to while it runs, and both judge the
ending in `RunningScript.finish`, the same way for every file. `own_display` gives a script an
Xvfb of its own.

It uses the standard library, pytest and `tests.xdisplay` only: nothing of `gi` or of the
package, so that importing it needs no display.
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, TYPE_CHECKING

import pytest

from tests import xdisplay

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

REPO = Path(__file__).resolve().parents[1]

# Python's own header of a traceback.
TRACEBACK = "Traceback (most recent call last):"

# What a display of its own is without: a Wayland socket, which GTK prefers whenever it is set,
# and the scales and the configuration folder of whoever runs the suite.
UNSET_FOR_A_DISPLAY = ("WAYLAND_DISPLAY", "GDK_SCALE", "GDK_DPI_SCALE", "XDG_CONFIG_HOME")

# Where the kernel lists mounts, a name here so that a test can point it at a file of its own.
MOUNTS = Path("/proc/mounts")

# The seconds each signal gets to end a script's processes before the next one is sent.
GRACE = 2.0


def glib_complaints(stderr: str) -> list[str]:
    """The criticals GLib reported, as PyGObject prints them or as GLib does itself.

    Opening a web host once gave two: addTab made a terminal before it knew it needed
    none, and VTE 0.76 reports criticals as a terminal that never joined a window is
    dropped. Warnings are left out: on CI, GTK warns that it has no accessibility bus
    and no icon theme, which says nothing about GCM.
    """
    return [line for line in stderr.splitlines() if ": Warning: " in line or "-CRITICAL **" in line]


def raised(stderr: str) -> list[str]:
    """The line each traceback in `stderr` ended with: what was raised.

    PyGObject prints what a signal handler raises and carries on, so a scenario can exit 0
    having printed OK while GCM's code raised (AGENTS.md), and this is how that shows. Only
    Python's own header counts: the stack that `faulthandler` dumps on SIGUSR2 under
    `GCM_TRACE` says `most recent call first`, and is none. Python colours a traceback under
    FORCE_COLOR even when it goes to a file (measured on 3.14.4), so the escape codes of
    colour go first, or `ZeroDivisionError` would not read as itself.
    """
    lines = re.sub(r"\x1b\[[0-9;]*m", "", stderr).splitlines()
    return [
        next((later for later in lines[number + 1 :] if later and not later.startswith(" ")), "")
        for number, line in enumerate(lines)
        if TRACEBACK in line
    ]


def _exception(line: str) -> str:
    """The name of the exception an exception line of a traceback starts with."""
    return line.split(":")[0].rsplit(".")[-1]


@contextmanager
def own_display(size: str = xdisplay.SCREEN) -> Iterator[dict[str, str]]:
    """An Xvfb of the script's own for the length of the block, and the environment to use it.

    Keys and a pointer are a display's (AGENTS.md, on XTest): on the suite's, other workers'
    windows take them, so a scenario that uses them has a display of its own. The environment
    is this process's with that display and GDK_BACKEND=x11, and without the names in
    `UNSET_FOR_A_DISPLAY`; a test adds what is its own to it. A server that does not come up
    fails the test: the developer's display is not the fallback (#603).
    """
    started = xdisplay.start(size)
    if started is None:
        pytest.fail("no Xvfb of its own came up")
    server, display = started
    try:
        environment = dict(os.environ, DISPLAY=display, GDK_BACKEND="x11")
        for name in UNSET_FOR_A_DISPLAY:
            environment.pop(name, None)
        yield environment
    finally:
        xdisplay.stop(server)


def _read(file: IO[bytes]) -> str:
    """Everything `file` holds now, read at an offset: the script's descriptor is another
    one of the same open file, and a read at its position would move where its next write goes."""
    descriptor = file.fileno()
    data = os.pread(descriptor, os.fstat(descriptor).st_size, 0)
    return data.decode("utf-8", errors="replace")


@dataclass
class RunningScript:
    """A script that has been started: its process, and what it has written so far.

    Its output goes to two files, not pipes. A process the script left running holds a pipe
    open after the script has ended. Measured on Python 3.14.4, `subprocess.run(timeout=3)`
    then raised `TimeoutExpired` for a script that, with files, was seen to end in 0.03 s.
    `written()` reads the files while the block is open.
    """

    process: subprocess.Popen[bytes]
    files: tuple[IO[bytes], IO[bytes]]  # what it writes to standard output and standard error
    finished: bool = False

    def written(self) -> tuple[str, str]:
        """What the script has written so far to standard output and standard error.

        A script the test talks to prints what it wants seen with `flush=True`: Python holds
        what it prints to a file back until the buffer fills or the script ends.
        """
        out, err = self.files
        return _read(out), _read(err)

    def finish(
        self,
        *,
        timeout: float = 120,
        word: str | None = "OK",
        raises: str | None = None,
        status: int = 0,
    ) -> subprocess.CompletedProcess[str]:
        """Wait for the script, end what it left running, and fail unless it did as it should.

        It should end within `timeout` seconds from now with exit status `status`, print `word`
        at the start of a line of standard output, and print no traceback, bar one that ends in
        `raises`. `word` is `OK` unless the script ends with another, and `None` where the test
        reads the output itself. A scenario that means to raise says which exception, as
        PyGObject prints what a signal handler raises and carries on (see `raised`). A failure
        says what was wrong, says in plain words when the time ran out, and shows the exit
        status and the end of each output. What comes back is the result, for a test that
        looks further.
        """
        self.finished = True
        wrong: list[str] = []
        try:
            code = self.process.wait(timeout)
        except subprocess.TimeoutExpired:
            wrong.append(
                f"it was still running after {timeout:g} s, the time it had, and was ended"
            )
        else:
            if code != status:
                wrong.append(f"it ended with status {code}, not {status}")
        _end_group(self.process)
        out, err = self.written()
        if word is not None and not re.search(rf"^{re.escape(word)}", out, re.MULTILINE):
            wrong.append(f"it never printed {word} at the start of a line")
        thrown = raised(err)
        if raises is not None and not any(_exception(line) == raises for line in thrown):
            wrong.append(f"it never raised {raises}")
        unexpected = [line for line in thrown if _exception(line) != raises]
        if unexpected:
            only = f", and only {raises} was expected" if raises else ""
            wrong.append("it raised " + ", ".join(unexpected) + only)
        if wrong:
            raise AssertionError(
                "; ".join(wrong)
                + f"\nexit status {self.process.returncode}"
                + f"\n--- the end of its standard output ---\n{out[-2000:]}"
                + f"\n--- the end of its standard error ---\n{err[-3000:]}"
            )
        return subprocess.CompletedProcess(self.process.args, self.process.returncode, out, err)


def _end_group(leader: subprocess.Popen[bytes]) -> None:
    """End every process of the script's group, the script itself included, and collect it.

    The script leads a session of its own, so its group is its own, and a test's processes are
    not in it. A group of its own alone would end them as well, but measured on a pty, a child
    in one that read /dev/tty was stopped, and one in a session of its own found no terminal
    to read. SIGTERM comes first, as an X server a script started removes its lock file when
    it ends by it, and SIGKILL after `GRACE` seconds for what is left.
    """
    for number in (signal.SIGTERM, signal.SIGKILL):
        deadline = time.monotonic() + GRACE
        try:
            os.killpg(leader.pid, number)
            while time.monotonic() < deadline:
                leader.poll()
                os.killpg(leader.pid, 0)
                time.sleep(0.01)
        except ProcessLookupError:
            return


def _mounted_in(folder: Path) -> bool:
    """Whether a mount is listed at `folder` or below it.

    The kernel writes a space, a tab, a newline and a backslash of a path as an octal escape.
    """
    written = re.sub(r"[ \t\n\\]", lambda found: f"\\{ord(found[0]):03o}", str(folder))
    return f" {written}" in MOUNTS.read_text(encoding="utf-8", errors="replace")


def _remove(folder: Path) -> None:
    """Remove `folder` with all it holds, unless it holds a mount.

    A mount in it is not emptied: that deletes what the mount shows. It is tried again for a
    moment, as a shell that a console's end hung up can still write into it, a history file
    among others, as the folder goes.
    """
    for _attempt in range(20):
        if _mounted_in(folder):
            return
        shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists():
            return
        time.sleep(0.05)


@contextmanager
def running_script(
    script: str | Path, *arguments: object, env: Mapping[str, str] | None = None
) -> Iterator[RunningScript]:
    """Start `script` with `arguments`, from the repository's folder, and give it to the test.

    `script` is the text of a script, run as `python -c`, or the `Path` of a file. `env` is the
    environment, this process's where none is given. Each script gets a folder of its own as its
    TMPDIR, unless `env` names one of its own that differs from this process's: the scenarios
    make their HOME with `tempfile.mkdtemp()`, and nothing removed them (#631). It is made by
    `tempfile.mkdtemp()` too, so it is a short path, as a socket's path holds 108 bytes and
    pytest's `tmp_path` is too long for one. It is removed once the script and its group have
    ended, however they ended.

    The test calls `finish()` on what it is given, with the checks it needs. A block left
    without having called it runs `finish()` with its defaults, so that a test that talks to a
    script cannot leave the checks out. A block that fails is not finished: the script is
    ended, the folder removed, and the test's own error stands.
    """
    folder = Path(tempfile.mkdtemp()).resolve()
    environment = dict(os.environ if env is None else env)
    given = environment.get("TMPDIR")
    if given is None or given == os.environ.get("TMPDIR"):
        environment["TMPDIR"] = str(folder)
    command = [sys.executable, *(["-c", script] if isinstance(script, str) else [str(script)])]
    try:
        with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
            process = subprocess.Popen(
                [*command, *map(str, arguments)],
                cwd=REPO,
                env=environment,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=err,
                start_new_session=True,
            )
            try:
                running = RunningScript(process, (out, err))
                yield running
                if not running.finished:
                    running.finish()
            finally:
                _end_group(process)
    finally:
        _remove(folder)


def run_script(
    script: str | Path,
    *arguments: object,
    env: Mapping[str, str] | None = None,
    timeout: float = 120,
    word: str | None = "OK",
    raises: str | None = None,
    status: int = 0,
) -> subprocess.CompletedProcess[str]:
    """Start `script` as `running_script` does and `finish` it, with `finish`'s checks."""
    with running_script(script, *arguments, env=env) as running:
        return running.finish(timeout=timeout, word=word, raises=raises, status=status)

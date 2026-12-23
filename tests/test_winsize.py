r"""gcm-winsize, which passes a tab's size on to the terminal of the program ssh.expect runs (#666).

ssh.expect once passed the size on from a `trap { ... } WINCH`, and Expect's own handler for a
trap deadlocks when its signal lands in Tcl's event loop: a session resized as it printed froze
for good, and one that ended as its tab was resized showed a Tcl error with the status 1. The
script now starts this helper, and ends it with a pipe that only the script holds.

The first tests run the script as a tab runs it, the leader of a session on a pty of its own,
against a fake ssh: the freeze itself, the race as a connection ends, that nothing is left
running however a session ends, what the helper holds open, and what ^C, ^Z and ^\ do while ssh
connects. The last run the helper alone, with a pty for its tab, a pipe for its standard input
and a second pty for the program's terminal.

A search for processes here names the test's own folder as well as the helper: every other
test's helper runs beside it, and a search by the helper's name alone would find those, and
kill them.

Nothing here imports GCM. The relay that a test runs is started as `python -m`, as
tests/test_osc52.py starts it, so tests/test_mutmut_config.py has nothing here to select.
"""

from __future__ import annotations

import ast
import contextlib
import errno
import fcntl
import os
import resource
import select
import shlex
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "data" / "scripts" / "ssh.expect"
HELPER = REPO / "data" / "scripts" / "gcm-winsize"
PASSWORD = "not-a-password"
EXPECT = shutil.which("expect")

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="reads /proc")
needs_expect = pytest.mark.skipif(EXPECT is None, reason="needs expect")

# -- the harness: a tab, and the processes it starts ----------------------------------


def _as_a_tab(controlling: int | None) -> Callable[[], None]:
    """What a tab's process runs between fork and exec: the signals it should have, and no core.

    A shell that starts pytest as a background job leaves SIGHUP, SIGINT and SIGQUIT ignored in
    it, and an ignored signal stays ignored across exec: ^\\ then does nothing to expect,
    measured. A SIGQUIT would also leave a core file in the folder of the test.
    """

    def prepare() -> None:
        for number in (signal.SIGHUP, signal.SIGINT, signal.SIGQUIT):
            signal.signal(number, signal.SIG_DFL)
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if controlling is not None:
            fcntl.ioctl(controlling, termios.TIOCSCTTY, 0)

    return prepare


def size_of(fd: int) -> tuple[int, int, int, int]:
    """The rows, columns and pixel sizes of a terminal."""
    rows, cols, x, y = struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, bytes(8)))
    return rows, cols, x, y


class Tab:
    """A process run as VTE runs a tab's: the leader of a session whose terminal is a pty.

    The tab's size is set before the process starts. `stdin` replaces the tab as the process's
    standard input, in which case its standard output is the tab, the controlling terminal;
    `controlling=False` leaves the session with none. `keep` bounds what is kept of the
    output: a session that prints without a pause prints megabytes a second.
    """

    def __init__(
        self,
        argv: Sequence[str],
        *,
        env: Mapping[str, str] | None = None,
        cwd: Path | None = None,
        size: tuple[int, int, int, int] = (24, 80, 0, 0),
        stdin: int | None = None,
        controlling: bool = True,
        keep: int | None = None,
    ) -> None:
        self.master, slave = os.openpty()
        self.slave_name = os.ttyname(slave)
        self.keep = keep
        self.out = b""
        self.ended = False
        self.set_size(*size)
        try:
            self.process = subprocess.Popen(
                list(argv),
                stdin=slave if stdin is None else stdin,
                stdout=slave,
                stderr=slave,
                env=None if env is None else dict(env),
                cwd=cwd,
                start_new_session=True,
                preexec_fn=_as_a_tab((0 if stdin is None else 1) if controlling else None),
            )
        except BaseException:
            os.close(self.master)
            raise
        finally:
            os.close(slave)

    def __enter__(self) -> Tab:
        return self

    def __exit__(self, *exception: object) -> None:
        self.close()

    def set_size(self, rows: int, cols: int, x: int = 0, y: int = 0) -> None:
        """Resize the tab, as the window around it being resized does."""
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, x, y))

    def echo_off(self) -> None:
        """Turn the tab's echo off, so that a key typed into it shows nothing but its effect."""
        modes = termios.tcgetattr(self.master)
        modes[3] &= ~termios.ECHO
        termios.tcsetattr(self.master, termios.TCSANOW, modes)

    def read(self) -> bool:
        """Read what has arrived. False once the tab's output has ended."""
        try:
            data = os.read(self.master, 65536)
        except OSError as error:
            if error.errno != errno.EIO:
                raise
            data = b""
        if not data:
            self.ended = True
            return False
        self.out += data
        if self.keep is not None and len(self.out) > 2 * self.keep:
            self.out = self.out[-self.keep :]
        return True

    def pump_for(self, seconds: float) -> None:
        """Read whatever arrives for `seconds`."""
        pump([self], seconds)

    def until(self, text: str, seconds: float = 10) -> bool:
        """Read until `text` has arrived. False if it did not within `seconds`."""
        needle = text.encode()
        end = time.monotonic() + seconds
        while needle not in self.out and not self.ended and time.monotonic() < end:
            self.pump_for(0.02)
        return needle in self.out

    def reap(self, seconds: float) -> int | None:
        """The process's status once it has ended, or None if it has not within `seconds`.

        A process ended by a signal has the signal's number, negated.
        """
        end = time.monotonic() + seconds
        while (code := self.process.poll()) is None and time.monotonic() < end:
            self.pump_for(0.005)
        return code

    def hang_up(self) -> None:
        """Close the tab, as closing it does: the kernel hangs up the session's terminal."""
        os.close(self.master)
        self.master = -1
        self.ended = True

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.kill()
        self.process.wait()
        if self.master >= 0:
            os.close(self.master)
            self.master = -1


def pump(tabs: Sequence[Tab], seconds: float) -> None:
    """Read whatever arrives at any of `tabs` for `seconds`. A tab nobody reads is a frozen tab."""
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        live = {tab.master: tab for tab in tabs if not tab.ended}
        if not live:
            time.sleep(left)
            return
        for fd in select.select(list(live), [], [], left)[0]:
            live[fd].read()


def wait_until(condition: Callable[[], object], seconds: float, every: float = 0.005) -> bool:
    """Whether `condition` came true within `seconds`, asked every `every` seconds."""
    end = time.monotonic() + seconds
    while True:
        if condition():
            return True
        if time.monotonic() >= end:
            return False
        time.sleep(every)


class Found(NamedTuple):
    pid: int
    state: str
    argv: list[str]


def processes(*words: str) -> list[Found]:
    """The processes whose command line holds every one of `words`. A zombie's is empty."""
    found = []
    for entry in Path("/proc").iterdir():
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        try:
            argv = (entry / "cmdline").read_bytes().decode(errors="replace").split("\0")
            state = (entry / "stat").read_text().rsplit(")", 1)[1].split()[0]
        except OSError:  # gone since the listing, which raises ProcessLookupError or this
            continue
        if all(word in " ".join(argv) for word in words):
            found.append(Found(int(entry.name), state, argv))
    return found


def helpers(folder: Path) -> list[Found]:
    """The helper's processes started from the copy in `folder`: running or stopped, no zombie."""
    return [found for found in processes(f"{folder}/{HELPER.name}") if found.state != "Z"]


def left_after(folder: Path, seconds: float) -> list[Found]:
    """What is left of the helper in `folder` once `seconds` have passed, or sooner if none."""
    wait_until(lambda: not helpers(folder), seconds)
    return helpers(folder)


@pytest.fixture
def folder(tmp_path: Path) -> Iterator[Path]:
    """The test's own folder. Whatever still runs from it afterwards is killed."""
    yield tmp_path
    for found in processes(f"{tmp_path}/"):
        if found.state != "Z":
            with contextlib.suppress(ProcessLookupError):
                os.kill(found.pid, signal.SIGKILL)


# -- the script, as a tab runs it ----------------------------------------------------


def environment(**extra: str) -> dict[str, str]:
    """What the script runs under: the password in its environment, as GCM gives it (#314)."""
    return {**os.environ, "GCM_PASSWORD": PASSWORD, **extra}


def prepare(folder: Path, fake: str, *, edit: Callable[[str], str] | None = None) -> Path:
    """A copy of ssh.expect in `folder` that runs `fake` as its ssh, with the helper beside it."""
    program = folder / "ssh"
    program.write_text("#!/bin/sh\n" + fake)
    program.chmod(0o755)
    text = SCRIPT.read_text()
    assert text.count('"/usr/bin/ssh"') == 1, "ssh.expect no longer names its ssh once"
    text = text.replace('"/usr/bin/ssh"', f'"{program}"')
    script = folder / SCRIPT.name
    script.write_text(text if edit is None else edit(text))
    shutil.copy2(HELPER, folder / HELPER.name)
    return script


def command(script: Path) -> list[str]:
    """The command that runs the script as GCM does, for ssh."""
    return [EXPECT or "expect", str(script), "ssh", "-l", "me", "example.invalid"]


# A fake ssh that asks for the password as ssh does, opening the terminal itself and turning echo
# off first, and starts a session whose terminal is raw. The session says its size as its own
# terminal has it.
SESSION = r"""
exec 3</dev/tty
stty -echo
printf "me@example.invalid's password: "
read answer <&3
exec 3<&-
stty raw
printf 'SESSION<%s>\r\n' "$(stty size)"
"""

# A session that prints without a pause, as a build does, and says its size every 100 lines.
PRINTING = (
    SESSION
    + r"""
n=0
while :; do
    printf 'a line of output, as a build or a log prints it\r\n'
    n=$((n + 1))
    if [ $((n % 100)) -eq 0 ]; then printf 'SIZE<%s>\r\n' "$(stty size)"; fi
done
"""
)

# ssh against a port nothing listens on: it says so, and ends with the status 255.
REFUSED = r"""
printf 'ssh: connect to host 127.0.0.1 port 1: Connection refused\r\n'
exit 255
"""

# A program that closes its terminal and runs on, with SIGHUP ignored for the hangup that
# follows the script's end.
CLOSES_ITS_TERMINAL = r"""
trap '' HUP
printf 'started\r\n'
sleep 0.5
printf 'closing\r\n'
sleep 0.05
exec </dev/null >/dev/null 2>&1
sleep 3
exit 7
"""


# -- the freeze (#666) ---------------------------------------------------------------


@needs_expect
def test_sessions_resized_as_they_print_do_not_freeze(folder: Path) -> None:
    """Three sessions print without a pause while their tabs are resized 60 times a second for
    1.5 s, and a last size is set. The trap that ssh.expect had froze such a session for good,
    so it never printed again, and never said the last size. Each tab is read all through: a tab
    nobody reads is a frozen tab, whatever the script does. Only a tail of the output is kept."""
    script = prepare(folder, PRINTING)
    last = (47, 131)
    want = f"SIZE<{last[0]} {last[1]}>".encode()
    with contextlib.ExitStack() as stack:
        tabs = [
            stack.enter_context(Tab(command(script), env=environment(), cwd=folder, keep=65536))
            for _ in range(3)
        ]
        end = time.monotonic() + 10
        while time.monotonic() < end and not all(b"SIZE<" in tab.out for tab in tabs):
            pump(tabs, 0.02)
        assert all(b"SIZE<" in tab.out for tab in tabs), "a session never started to print"

        start = time.monotonic()
        changes = 0
        while time.monotonic() - start < 1.5:
            changes += 1
            for tab in tabs:
                tab.set_size(24 + changes % 17, 80 + changes % 41)
            pump(tabs, start + changes / 60 - time.monotonic())
        for tab in tabs:
            tab.set_size(*last)

        end = time.monotonic() + 10
        while time.monotonic() < end and not all(want in tab.out for tab in tabs):
            pump(tabs, 0.02)
        frozen = [number for number, tab in enumerate(tabs) if want not in tab.out]
        assert not frozen, f"after {changes} changes, sessions {frozen} never said {want!r}"


@needs_expect
def test_a_connection_that_ends_as_its_tab_is_resized_ends_cleanly(folder: Path) -> None:
    """The trap also ran as the program ended, and lost the program's status: the tab showed a
    Tcl error and the status 1, or the script never ended (the first attempt of run 51236481425
    failed test_a_failed_connection_shows_why_in_its_tab_against_real_gtk so, #666). Each tab's
    size changes at every turn of a busy loop, from the turn that read ssh's message until its
    script has ended: the script ends a millisecond or two after the message, and a change that
    comes later finds nothing to break. A loop that waited a millisecond between its turns
    missed that moment in most runs of the old script. Changes from the start of the script
    find the deadlock of the test above instead, which is not what this one is for. 48 runs,
    12 at once."""
    script = prepare(folder, REFUSED)
    failed = []
    for _ in range(4):
        with contextlib.ExitStack() as stack:
            tabs = [
                stack.enter_context(Tab(command(script), env=environment(), cwd=folder))
                for _ in range(12)
            ]
            rows = 24
            began = time.monotonic()
            while any(tab.process.poll() is None for tab in tabs):
                if time.monotonic() - began > 6:
                    for tab in tabs:  # never ended
                        if tab.process.poll() is None:
                            tab.process.kill()
                    break
                live = {tab.master: tab for tab in tabs if not tab.ended}
                ready = select.select(list(live), [], [], 0)[0] if live else []
                for fd in ready:
                    live[fd].read()
                rows = 73 - rows  # 24, 49, 24, ...
                for tab in tabs:
                    if tab.process.returncode is None and not tab.ended and b"port 1" in tab.out:
                        tab.set_size(rows, 80)
            pump(tabs, 0.1)
            for tab in tabs:
                tab.process.wait()
                text = tab.out.decode(errors="replace").replace("\r", "")
                clean = "while executing" not in text and "couldn't open" not in text
                if tab.process.returncode != 255 or not clean:
                    failed.append((tab.process.returncode, text))
        if failed:
            break
    assert not failed, f"{len(failed)} runs did not end with 255 and a clean tab: {failed[:3]}"


# -- nothing is left running (point 2) ---------------------------------------------------

# How a session ends: what ends it, the fake that runs once its session has started, and the
# status the script gives the tab, as it did before the helper. A program killed by a signal
# gives 128 and its number, as does expect given SIGTERM or a ^C, which it catches. Expect hung
# up or given SIGKILL ends with no status of its own, the signal's number negated.
ENDINGS = [
    pytest.param("program", "sleep 0.4; printf 'bye\\r\\n'; exit 0", 0, id="the program exits 0"),
    pytest.param("program", "sleep 0.4; printf 'bye\\r\\n'; exit 7", 7, id="the program exits 7"),
    pytest.param(
        "program",
        "sleep 0.4; printf 'bye\\r\\n'; kill -TERM $$",
        128 + signal.SIGTERM,
        id="the program is killed by TERM",
    ),
    pytest.param(
        "program",
        "sleep 0.4; printf 'bye\\r\\n'; kill -KILL $$",
        128 + signal.SIGKILL,
        id="the program is killed by KILL",
    ),
    pytest.param("tab", "exec sleep 600", -signal.SIGHUP, id="the tab closes"),
    pytest.param("kill", "exec sleep 600", -signal.SIGKILL, id="expect is killed by SIGKILL"),
    pytest.param("term", "exec sleep 600", 128 + signal.SIGTERM, id="expect is killed by SIGTERM"),
    pytest.param("ctrl-c", None, 128 + signal.SIGINT, id="^C while the program connects"),
]


def end_it(tab: Tab, how: str) -> None:
    """Do what `how` says to a session that is running."""
    if how == "program":
        assert tab.until("bye"), tab.out
    elif how == "tab":
        tab.hang_up()
    elif how == "kill":
        os.kill(tab.process.pid, signal.SIGKILL)
    elif how == "term":
        os.kill(tab.process.pid, signal.SIGTERM)
    elif how == "ctrl-c":
        os.write(tab.master, b"\x03")


def start_session(folder: Path, program: str | None, argv: Sequence[str] | None = None) -> Tab:
    """Run the script with a fake that is `program` once its session has started, and return the
    tab once it has. With none, the program only sleeps and no session starts."""
    script = prepare(folder, "exec sleep 600\n" if program is None else SESSION + program)
    # What the relay needs to import itself, as tests/test_osc52.py gives it.
    env = environment(PYTHONPATH=str(REPO / "src")) if argv else environment()
    tab = Tab([*(argv or []), *command(script)], env=env, cwd=folder)
    try:
        if program is not None:
            assert tab.until("SESSION<"), tab.out
    except BaseException:
        tab.close()
        raise
    return tab


@needs_expect
@pytest.mark.parametrize(("how", "program", "status"), ENDINGS)
def test_nothing_is_left_running_when_a_session_ends(
    folder: Path, how: str, program: str | None, status: int
) -> None:
    """However a session ends, its helper does, with the script, and the script ends within a
    second with the status it had without the helper. The helper is seen running first, so that
    its absence is not a helper that never started."""
    with start_session(folder, program) as tab:
        assert wait_until(lambda: helpers(folder), 5), "the helper never ran"
        end_it(tab, how)
        code = tab.reap(1)
        assert code == status, (code, tab.out)
        assert not left_after(folder, 3)


@needs_expect
@pytest.mark.parametrize(
    ("how", "program"),
    [
        pytest.param("program", "sleep 0.4; printf 'bye\\r\\n'; exit 7", id="the program exits 7"),
        pytest.param(
            "program", "sleep 0.4; printf 'bye\\r\\n'; kill -TERM $$", id="the program is killed"
        ),
        pytest.param("relay", "exec sleep 600", id="the relay is killed"),
    ],
)
def test_nothing_is_left_running_when_a_session_under_the_relay_ends(
    folder: Path, how: str, program: str
) -> None:
    """The same under the relay that runs a tab while OSC 52 or raw recording is on. Only what
    is left running is asserted. The relay hangs up the script's terminal as the script exits,
    a race of the relay's own: measured, the status came out 129, SIGHUP, with the old script,
    and 7 with this one, each time, and neither is the helper's to promise."""
    relay = [sys.executable, "-m", "gnome_connection_manager.relay", "--"]
    with start_session(folder, program, relay) as tab:
        assert wait_until(lambda: helpers(folder), 5), "the helper never ran"
        if how == "relay":
            os.kill(tab.process.pid, signal.SIGKILL)
        else:
            end_it(tab, how)
        assert tab.reap(3) is not None, "the relay never ended"
        assert not left_after(folder, 3)


@needs_expect
def test_the_pipe_alone_ends_the_helper(folder: Path) -> None:
    """Only the script holds the pipe's write end, so its end of file ends the helper where
    no hangup comes: a shell stays as the session's leader, and expect is killed outright."""
    script = prepare(folder, SESSION + "exec sleep 600\n")
    assert EXPECT
    line = f"{shlex.quote(EXPECT)} {shlex.quote(str(script))} ssh -l me example.invalid; sleep 30"
    with Tab(["sh", "-c", line], env=environment(), cwd=folder) as tab:
        assert tab.until("SESSION<"), tab.out
        assert wait_until(lambda: helpers(folder), 5), "the helper never ran"
        (expect,) = [
            found
            for found in processes(f"{script}")
            if Path(found.argv[0]).name == "expect" and found.state != "Z"
        ]
        os.kill(expect.pid, signal.SIGKILL)
        assert not left_after(folder, 1)
        assert tab.process.poll() is None, "the shell ended, so a hangup could have ended it"


@needs_expect
def test_the_helper_ends_once_the_program_has_closed_its_terminal(folder: Path) -> None:
    """The script closes the pipe before it waits for the program, which may have closed its
    terminal and run on: expect sees its output end, and nothing else would end the helper
    until the program did, 3 s on."""
    script = prepare(folder, CLOSES_ITS_TERMINAL)
    with Tab(command(script), env=environment(), cwd=folder) as tab:
        assert tab.until("started"), tab.out
        assert wait_until(lambda: helpers(folder), 5), "the helper never ran"
        assert tab.until("closing"), tab.out
        assert not left_after(folder, 1.5), "the helper outlived the program's output"
        assert tab.process.poll() is None, "the script ended with the helper, not the program"
        assert tab.reap(8) == 7


# -- what the helper holds (point 4) ---------------------------------------------------


def holders(target: str) -> list[int]:
    """The processes that have `target` open."""
    found = []
    for entry in Path("/proc").iterdir():
        if entry.name.isdigit():
            try:
                links = [str(link.readlink()) for link in (entry / "fd").iterdir()]
            except OSError:  # not ours to read, or gone since the listing
                continue
            if target in links:
                found.append(int(entry.name))
    return found


@needs_expect
def test_the_helper_holds_none_of_the_programs_and_is_in_the_tabs_group(
    folder: Path,
) -> None:
    """The program's terminal is open in the program only: held by the helper, the program's
    end would not reach the script as an end of file. And the helper is in the group of the
    script, the tab's foreground group, which is how the tab's signals reach it, with no
    password in its environment."""
    script = prepare(folder, SESSION + "printf 'PROGRAM<%s>\\r\\n' \"$$\"\nexec sleep 600\n")
    with Tab(command(script), env=environment(), cwd=folder) as tab:
        assert tab.until("PROGRAM<"), tab.out
        program = int(tab.out.split(b"PROGRAM<")[1].split(b">")[0])
        assert wait_until(lambda: helpers(folder), 5), "the helper never ran"
        (helper,) = helpers(folder)

        terminal = str(Path(f"/proc/{program}/fd/0").readlink())
        assert terminal.startswith("/dev/pts/"), terminal
        assert holders(terminal) == [program]
        assert b"GCM_PASSWORD" not in Path(f"/proc/{helper.pid}/environ").read_bytes()
        assert os.getpgid(helper.pid) == os.getsid(helper.pid) == tab.process.pid
        assert os.tcgetpgrp(tab.master) == tab.process.pid


# -- ^C, ^Z and ^\ while ssh connects (point 3) ------------------------------------------

KEYS = {"ctrl-c": b"\x03", "ctrl-z": b"\x1a", "ctrl-backslash": b"\x1c"}


def echo_is_off(tab: Tab) -> bool:
    """Whether the script has turned the tab's echo off, which it does as it starts."""
    fd = os.open(tab.slave_name, os.O_RDWR | os.O_NOCTTY)
    try:
        return not termios.tcgetattr(fd)[3] & termios.ECHO
    finally:
        os.close(fd)


def catches_winch(pid: int) -> bool:
    """Whether the process has a handler for SIGWINCH, which the helper sets after it has
    ignored ^C and ^\\."""
    try:
        for line in Path(f"/proc/{pid}/status").read_text().splitlines():
            if line.startswith("SigCgt:"):
                return bool(int(line.split()[1], 16) & (1 << (signal.SIGWINCH - 1)))
    except OSError:
        pass
    return False


@needs_expect
@pytest.mark.parametrize("stderr", ["hidden", "on the tab"])
@pytest.mark.parametrize("when", ["as the script starts", "once the helper runs"])
@pytest.mark.parametrize("key", KEYS)
def test_keys_typed_while_ssh_connects_leave_the_tab_as_it_was(
    folder: Path, key: str, when: str, stderr: str
) -> None:
    """^C, ^Z and ^\\ typed in the tab reach every process of its foreground group, the helper
    among them. The script ends with ^C and with ^\\ as it did, and runs on with ^Z, whose
    group is orphaned: its parent is GCM, in another session. The helper ignores the first two
    and is left asleep by the third, and the tab shows nothing, with its echo off, also where
    the helper's own errors go to the tab: a test copy of the script gives them there. The keys
    are typed as the script starts, which is as it turns the tab's echo off, and once the helper
    has ignored the first two, which its handler for SIGWINCH, set after them, shows."""

    def visible(text: str) -> str:
        assert text.count(">/dev/null 2>/dev/null &") == 1
        return text.replace(">/dev/null 2>/dev/null &", ">/dev/null 2>@ stderr &")

    script = prepare(folder, "exec sleep 600\n", edit=visible if stderr != "hidden" else None)
    with Tab(command(script), env=environment(), cwd=folder) as tab:
        if when == "as the script starts":
            assert wait_until(lambda: echo_is_off(tab), 10, every=0), "echo was never turned off"
        else:
            assert wait_until(lambda: any(catches_winch(h.pid) for h in helpers(folder)), 10)
        os.write(tab.master, KEYS[key])

        if key == "ctrl-z":
            assert wait_until(lambda: helpers(folder), 5), "the helper never ran"
            tab.pump_for(0.3)
            assert tab.process.poll() is None, "the script ended"
            states = {found.pid: found.state for found in processes(f"{folder}/")}
            assert states[tab.process.pid] != "T", "the script was stopped"
            assert {h.state for h in helpers(folder)} <= {"S", "R"}, "the helper was stopped"
        else:
            # Before expect has set its own handler for ^C, which it sets as it starts, the
            # signal ends it as it ends anything.
            code = tab.reap(3)
            ends = {128 + signal.SIGINT, -signal.SIGINT} if key == "ctrl-c" else {-signal.SIGQUIT}
            assert code in ends, code
            assert not left_after(folder, 3)
            tab.pump_for(0.2)
        assert tab.out == b"", tab.out


# -- the helper alone ---------------------------------------------------------------------


class Alone:
    """The helper alone, as the script runs it: a pty for its tab, which is its controlling
    terminal and where its output and errors go, a pipe for its standard input, and a second
    pty for the program's terminal, 24 by 80 to start with."""

    def __init__(
        self,
        *,
        tab_size: tuple[int, int, int, int] = (30, 100, 800, 600),
        ended: bool = False,
        terminal: str | None = None,
        controlling: bool = True,
        driver: str | None = None,
    ) -> None:
        self.program_master, self.program_slave = os.openpty()
        fcntl.ioctl(self.program_slave, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
        read_end, self.pipe = os.pipe()
        if ended:
            os.close(self.pipe)
            self.pipe = -1
        name = terminal or os.ttyname(self.program_slave)
        argv = [sys.executable, "-I", "-S"]
        argv += [str(HELPER), name] if driver is None else ["-c", driver, str(HELPER), name]
        try:
            self.tab = Tab(argv, size=tab_size, stdin=read_end, controlling=controlling)
        finally:
            os.close(read_end)
        self.tab.echo_off()

    def __enter__(self) -> Alone:
        return self

    def __exit__(self, *exception: object) -> None:
        self.end()
        self.tab.close()
        os.close(self.program_master)
        os.close(self.program_slave)

    def end(self) -> None:
        """End the helper's standard input, as the script's end does."""
        if self.pipe >= 0:
            os.close(self.pipe)
            self.pipe = -1

    def program_size(self) -> tuple[int, int, int, int]:
        return size_of(self.program_slave)

    def wait_for_size(self, size: tuple[int, int, int, int], seconds: float = 5) -> bool:
        """Whether the program's terminal had `size` within `seconds`."""
        return wait_until(lambda: self.program_size() == size, seconds)


def test_the_helper_copies_the_tabs_size_at_once_pixels_included() -> None:
    with Alone() as alone:
        assert alone.wait_for_size((30, 100, 800, 600)), alone.program_size()


def test_the_last_size_of_a_burst_arrives() -> None:
    """59 changes a millisecond apart, 20 times over. A shell that waited for the signal lost
    the last, measured: dash left 46 rows and bash 97 where the tab had 99."""
    with Alone() as alone:
        assert alone.wait_for_size((30, 100, 800, 600)), alone.program_size()
        for burst in range(20):
            for rows in range(41, 100):
                alone.tab.set_size(rows, 80 + burst)
                time.sleep(0.001)
            assert alone.wait_for_size((99, 80 + burst, 0, 0), 2), (burst, alone.program_size())


# What `-c` runs in the helper's place: the helper, with the first size it reads the one the tab
# had, and the tab resized as it reads, so that the change lands between the read and the wait.
ORDERING = r"""
import fcntl, os, runpy, struct, sys, termios

helper, terminal = sys.argv[1:3]
real = fcntl.ioctl
changed = []


def ioctl(fd, request, arg=0, mutate_flag=True):
    if request == termios.TIOCGWINSZ and not changed:
        changed.append(True)
        before = real(fd, request, arg)
        tab = os.open("/dev/tty", os.O_RDWR | os.O_NOCTTY)
        real(tab, termios.TIOCSWINSZ, struct.pack("HHHH", 50, 150, 0, 0))
        os.close(tab)
        return before
    return real(fd, request, arg)


fcntl.ioctl = ioctl
sys.argv = [helper, terminal]
runpy.run_path(helper, run_name="__main__")
"""


def test_a_change_that_lands_as_the_helper_reads_is_not_lost() -> None:
    """The signal must be caught before the size is read, and the wake-up drained before it is
    copied: then the change that comes as the first read is made leaves a byte, and the helper
    reads again. The first size it reads is the old one, and the tab is the new one by then."""
    with Alone(driver=ORDERING) as alone:
        assert alone.wait_for_size((50, 150, 0, 0), 3), alone.program_size()


def cpu_seconds(pid: int) -> float:
    fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def test_the_helper_does_not_spin_once_a_size_has_been_copied() -> None:
    """A wake-up left in the pipe would wake it again at once, for ever."""
    with Alone() as alone:
        for rows in range(31, 51):
            alone.tab.set_size(rows, 100)
            time.sleep(0.002)
        assert alone.wait_for_size((50, 100, 0, 0)), alone.program_size()
        time.sleep(0.2)
        before = cpu_seconds(alone.tab.process.pid)
        time.sleep(0.5)
        assert cpu_seconds(alone.tab.process.pid) - before < 0.05


def test_the_helper_ends_with_its_pipe_and_prints_nothing() -> None:
    with Alone() as alone:
        assert alone.wait_for_size((30, 100, 800, 600)), alone.program_size()
        alone.end()
        assert alone.tab.reap(2) == 0, "it did not end with its pipe"
        alone.tab.pump_for(0.1)
        assert alone.tab.out == b""


def test_with_its_pipe_already_at_its_end_the_helper_copies_nothing() -> None:
    """The program may be gone, and its terminal's name given to another terminal, which the
    helper must not resize: so it looks at its pipe before each copy, the first included."""
    with Alone(ended=True) as alone:
        assert alone.tab.reap(5) == 0
        assert alone.program_size() == (24, 80, 0, 0)
        alone.tab.pump_for(0.1)
        assert alone.tab.out == b""


@pytest.mark.parametrize("where", ["no controlling terminal", "a missing path", "a regular file"])
def test_the_helper_ends_where_there_is_no_terminal_to_copy_between(
    tmp_path: Path, where: str
) -> None:
    """It ends, printing nothing and with the status 0, before its pipe does."""
    regular = tmp_path / "not-a-terminal"
    regular.write_text("")
    options = {
        "no controlling terminal": {"controlling": False},
        "a missing path": {"terminal": str(tmp_path / "missing")},
        "a regular file": {"terminal": str(regular)},
    }[where]
    with Alone(**options) as alone:
        assert alone.tab.reap(2) == 0, "it did not end"
        alone.tab.pump_for(0.1)
        assert alone.tab.out == b""
    assert regular.read_bytes() == b""


def test_the_helper_ignores_ctrl_c_and_ctrl_backslash_and_runs_until_its_pipe_ends() -> None:
    """Both reach it as they reach the script, being typed in the tab's foreground group. With
    the tab's echo off, whatever the tab shows is the helper's own."""
    with Alone() as alone:
        assert alone.wait_for_size((30, 100, 800, 600)), alone.program_size()
        for key in (b"\x03", b"\x1c"):
            os.write(alone.tab.master, key)
        alone.tab.pump_for(0.3)
        assert alone.tab.process.poll() is None, "a key ended it"
        assert alone.tab.out == b""
        alone.end()
        assert alone.tab.reap(2) == 0


def test_the_helper_imports_only_the_standard_library_it_needs() -> None:
    """It runs as `python3 -I -S`, from a path, and a fresh interpreter cannot import GCM under
    install.sh's launcher (#415)."""
    imported = set()
    for node in ast.walk(ast.parse(HELPER.read_text())):
        if isinstance(node, ast.Import):
            imported |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module or ".")
    assert imported == {"fcntl", "os", "select", "signal", "sys", "termios"}

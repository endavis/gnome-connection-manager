"""An Xvfb of a run's own, shared by the test suite and `doit app_sandbox --xvfb` (#509).

Lives in `tests/`, not `tools/` or `utils/`: `tests/conftest.py` imports it, and mutmut's
copy of the tree has no `tools/`, while `utils/` would ship in the package and be mutated
where no Xvfb runs. `tools/doit/gcm.py` imports it lazily.

It imports only the standard library: three tests copy it alone into a scratch folder, beside
a copy of `tests/conftest.py`, to run a pytest of their own.
"""

from __future__ import annotations

import os
import shutil
import socket
import subprocess  # nosec B404  # runs Xvfb
import time
from pathlib import Path

SCREEN = "1920x1080x24"
ATTEMPTS = 10


def lock_file(number: int) -> Path:
    """The lock file Xvfb writes for display :number, holding its process's id."""
    return Path(f"/tmp/.X{number}-lock")


def is_up(number: int) -> bool:
    """True once display :number accepts a connection.

    Checks the abstract socket first. WSLg mounts /tmp/.X11-unix read-only, so Xvfb
    cannot create the filesystem socket there at all and only the abstract one appears;
    waiting for the path would wait forever. Xvfb's own -displayfd never reports back
    under that same condition, which is why readiness is probed rather than asked for.
    """
    for address in (f"\0/tmp/.X11-unix/X{number}", f"/tmp/.X11-unix/X{number}"):
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            sock.connect(address)
            return True
        except OSError:
            continue
        finally:
            sock.close()
    return False


def free_number() -> int | None:
    """The first display number from 90 to 199 with no lock file and no server, or None."""
    for number in range(90, 200):
        if lock_file(number).exists() or is_up(number):
            continue
        return number
    return None


def holder(lock: Path) -> int | None:
    """The process a display's lock file names, or None while it names none yet."""
    try:
        return int(lock.read_text().strip())
    except (OSError, ValueError):
        return None


# What `end_with_parent` has `sh` run, with the pid of the process that must still be its
# parent as `$0` and the command as `$@`: go on only while that process is, then become the
# command.
IF_STILL_ITS_CHILD = 'test "$PPID" = "$0" || exit 1; exec "$@"'


def end_with_parent(argv: list[str], parent: int | None = None) -> list[str]:
    """`argv`, wrapped so that the kernel ends its program with the process that started it (#628).

    A pytest ended by SIGKILL, or by the OOM killer, never reached `pytest_unconfigure`, and a
    SIGKILL of doit runs no handler either, so an Xvfb stayed up with its lock and its display
    number. The command is now `setpriv --pdeathsig=TERM`, util-linux's, which has the kernel
    send its program a SIGTERM when its parent ends; then `sh -c IF_STILL_ITS_CHILD <parent>`;
    then `argv`. Each execs the next, so `Popen` gives the pid of the command's own program,
    which `start()` compares with the lock file. Measured, a program that printed its own pid
    printed `Popen`'s in 20 of 20 starts.

    The signal is TERM, not KILL, as KILL runs no clean-up: after a parent's SIGKILL an Xvfb
    given KILL left its /tmp/.X<n>-lock and its socket in 6 of 6 rounds, and one given TERM in
    0 of 6. A SIGTERM in an Xvfb's first moments can still leave its lock, as `give_up` says
    (#568).

    `sh` is there for the moment before `setpriv` has asked, as the kernel signals only a child
    that has asked by the time its parent ends. With `setpriv` alone, a parent SIGKILLed the
    instant `Popen` returned left the child running in 29 of 200 starts (Python 3.12.3, and
    util-linux 2.39.3 and 2.41.3 alike). `sh` finds that its parent is no longer the process
    named in `$0` and exits: 0 of 200 were left.

    The signal follows the thread that started the child, not the process: a child whose
    starting thread ended while the process went on was ended with it, measured. Every caller
    of `start()` is on its process's main thread, those of xdist's workers included.

    Not `preexec_fn`, which can ask for the same signal: it left none of 200 running either,
    but it runs Python between fork and exec, which subprocess's documentation calls unsafe
    beside threads, and xdist's workers have two OS threads.

    Where `setpriv` is not installed `argv` comes back as it is, and the server ends only
    through `stop()`. `parent` is the process the command must be a child of: this one unless a
    test names another, to see that the command then runs nothing.
    """
    setpriv = shutil.which("setpriv")
    if setpriv is None:
        return argv
    started_by = str(os.getpid() if parent is None else parent)
    ends_with_it = [setpriv, "--pdeathsig=TERM", "--", "/bin/sh", "-c", IF_STILL_ITS_CHILD]
    return [*ends_with_it, started_by, *argv]


def start(size: str = SCREEN) -> tuple[subprocess.Popen[bytes], str] | None:
    """Spawn an Xvfb of this run's own and return (process, ":N"), or None.

    The number is chosen free and then bound, and two runs can choose the same one. The
    one that loses sees the other's server come up, and its own exits only once it finds
    the lock taken, which under load took longer than the wait meant for it. Two runs
    then shared a display: each one's keys reached the other's windows, and the first to
    finish took the server down under the other. So a display counts as its own only once
    the lock file Xvfb writes names its own process.

    An attempt it gives up on ends through `give_up`, not a bare kill: a lock left behind
    would make `free_number()` skip that number from then on (#568).

    The server ends with the process that started it, however that ends (`end_with_parent`,
    #628), so the caller must be a thread that lasts as long as the display is needed.
    """
    xvfb = shutil.which("Xvfb")
    if xvfb is None:
        return None
    for _attempt in range(ATTEMPTS):
        number = free_number()
        if number is None:
            break
        try:
            process = subprocess.Popen(  # nosec B603
                end_with_parent([xvfb, f":{number}", "-screen", "0", size, "-nolisten", "tcp"]),
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return None
        lock = lock_file(number)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and process.poll() is None:
            if is_up(number) and holder(lock) == process.pid:
                return process, f":{number}"
            time.sleep(0.02)
        give_up(process, lock)
    return None


def stop(process: subprocess.Popen[bytes], grace: float = 5.0) -> None:
    """End `process`: terminate, wait `grace` seconds, then kill. Safe once it has exited."""
    if process.poll() is None:
        process.terminate()
    try:
        process.wait(timeout=grace)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def give_up(process: subprocess.Popen[bytes], lock: Path) -> None:
    """End an attempt `start()` gives up on, leaving no lock that names it (#568).

    A lock left behind makes `free_number()` skip its number from then on. This ends the
    process through `stop()`, whose SIGTERM lets Xvfb remove its lock as it ends, where
    SIGKILL runs no clean-up at all (#555). But SIGTERM does not do it alone. Measured,
    one sent as soon as the lock named the process, before the display was up, left the
    lock in 40 of 40 rounds, and one sent 0.04 s after the start, with the display up,
    removed it in 40 of 40. So the lock goes here too, where it still names `process`
    once that has ended: a lock that names a process that has ended is stale, and an
    Xvfb takes such a lock over by itself.

    The removal has one race, found by reasoning and not measured. The pid is read and
    the file then removed by its path, so a server that took the lock over between the
    two would lose its new lock. That needs a server to reach this number in that instant
    after a give-up, which is rare: a 10 s wait run out, a server that exited by itself,
    or a test of this. The harm would be bounded: `free_number()` still skips the number
    while `is_up` is true, and a `start()` whose lock never names its process gives up
    after its wait and tries another number.
    """
    stop(process)
    if holder(lock) == process.pid:
        lock.unlink(missing_ok=True)

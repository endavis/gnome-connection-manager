"""A PTY relay that sits between a child process and VTE.

VTE implements no OSC 52 and offers no way to observe unhandled OSC sequences, so the
only way to support it is to see the bytes first. This runs as its own process rather
than as an IO watch inside GCM: VTE keeps its C read path, and a stall or crash here
cannot freeze the interface. `script(1)` and the existing `ssh.expect` are the same
shape of middle-man.

Run as::

    python -m gnome_connection_manager.relay [--clipboard-socket PATH]
        [--raw-log PATH] -- COMMAND [ARGS]

Bytes are forwarded unmodified in both directions. The OSC 52 sequence is passed
through as well: VTE ignores it, so filtering would be extra risk for no gain.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import errno
import fcntl
import json
import os
import select
import signal
import socket
import struct
import sys
import termios
import time
import tty
from pathlib import Path

from gnome_connection_manager.utils.osc52 import Osc52Scanner

BUFFER_SIZE = 65536
# Seconds a program that has closed its terminal is given to exit before the relay closes its
# own end of that terminal. Closing it hangs up a program that still runs, and the hangup takes
# the place of the program's own status (#667). data/scripts/ssh.expect closes its terminal a
# moment before it exits: measured on Ubuntu 26.04 with Python 3.14.4 and expect 5.45.4, it
# exited at most 0.8 ms after a read of that terminal failed, and at most 32 ms with a tenth of
# a CPU to itself. A second is about 30 times the longest of those, and as long as END_WAIT in
# app.py. Notes: docs/design/recording.md.
EXIT_WAIT = 1.0
# How often, in seconds, the program is asked whether it has exited.
EXIT_POLL = 0.001


def window_size(fd):
    with contextlib.suppress(OSError):
        return struct.unpack("HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8))
    return None


def set_window_size(fd, size):
    if size is None:
        return
    with contextlib.suppress(OSError):
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", *size))


class RawRecorder:
    """Writes the child's output byte for byte, with a companion timing file.

    The bytes alone are not enough. Concatenating them discards the write boundaries,
    and those are what separate one frame from the next -- replaying a bare stream in
    file-sized blocks collapses a whole full-screen session to its final screen. The
    timing file records `<delay> <bytes>` per chunk, the same shape `script -t` writes,
    so the boundaries can be reproduced.

    The stream itself stays byte-identical to what the child produced, which keeps it
    greppable and keeps existing recordings valid. A failure here must never disturb
    the session, so it degrades to doing nothing.
    """

    def __init__(self, path, timing_path=None):
        self._handle = None
        self._timing = None
        self._last = None
        if not path:
            return
        try:
            self._handle = Path(path).open("ab", buffering=0)  # noqa: SIM115  # closed below
        except OSError:
            self._handle = None
            return
        if timing_path:
            try:
                self._timing = Path(timing_path).open("a", buffering=1)  # noqa: SIM115  # kept as self._timing, closed below by _close_timing()
            except OSError:
                self._timing = None

    def write(self, chunk):
        if self._handle is None:
            return
        now = time.monotonic()
        delay = 0.0 if self._last is None else now - self._last
        self._last = now
        try:
            self._handle.write(chunk)
        except OSError:
            # close() drops the timing file too, so the guard below then declines to
            # record a chunk that never landed. No early return is needed.
            self.close()
        if self._timing is not None:
            try:
                self._timing.write(f"{delay:.6f} {len(chunk)}\n")
            except OSError:
                self._close_timing()

    def _close_timing(self):
        if self._timing is not None:
            try:
                self._timing.close()
            finally:
                self._timing = None

    def close(self):
        self._close_timing()
        if self._handle is not None:
            try:
                self._handle.close()
            finally:
                self._handle = None


class ClipboardChannel:
    """One-way link back to GCM. A failure here must never disturb the session."""

    def __init__(self, path):
        self._socket = None
        if not path:
            return
        try:
            self._socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self._socket.connect(path)
        except OSError:
            self._socket = None

    def send(self, selection, data):
        if self._socket is None:
            return
        message = json.dumps(
            {"selection": selection, "data": base64.b64encode(data).decode("ascii")}
        )
        try:
            self._socket.sendall(message.encode("utf-8") + b"\n")
        except OSError:
            self._socket = None

    def close(self):
        if self._socket is not None:
            self._socket.close()
            self._socket = None


def exit_status_within(pid: int, seconds: float) -> int | None:
    """The wait status of `pid` once it has exited, or None where it has not in `seconds`.

    The relay asks this of a program that has closed its terminal, before it closes its own
    end of it: that hangs up a program which still runs, and the hangup takes the place of
    the program's own status (#667). It looks before it first sleeps, so a program that has
    exited is not waited for. A clean exit is 0, so ask whether the answer `is None`.
    """
    deadline = time.monotonic() + seconds
    while True:
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            return status
        if time.monotonic() >= deadline:
            return None
        time.sleep(EXIT_POLL)


def relay(command, clipboard_socket=None, raw_log=None, timing_log=None):
    """Run `command` on its own pty, forwarding bytes to and from this process's tty."""
    # Made here rather than by pty.fork(), so that it has its size before the program
    # starts. Sized after, measured under load, a program reading its size at once read
    # 0 by 0, and one that had a SIGWINCH handler by then was sent a resize (#339).
    master_fd, slave_fd = os.openpty()

    # The handler passes a resize on itself. The loop waits in select, which a signal does
    # not end (PEP 475), so a resize left to the loop reached an idle program only when a
    # byte next went through, in either direction (#319).
    #
    # Python runs a handler only when its eval loop next checks for one, so a signal that
    # lands after the last check and before `select` enters the kernel leaves `select`
    # blocked, not interrupted, until a byte comes, and the resize is lost for an idle
    # program: measured under load, 4 of 48 first resizes (#478). The wakeup fd closes
    # that window: the C-level handler writes a byte to a pipe whenever the signal
    # arrives, `select` watches the pipe, and so it returns and the loop's next check
    # runs the handler. The forked child keeps the C-level wakeup fd until it execs,
    # which is harmless: a byte the relay drains, and the pipe's fds are not inherited.
    def on_sigwinch(_signum, _frame):
        set_window_size(master_fd, window_size(sys.stdout.fileno()))

    with_winch = False
    wake_read = wake_write = previous_wakeup = -1
    try:
        signal.signal(signal.SIGWINCH, on_sigwinch)
        # Off the main thread neither a handler nor a wakeup fd can be set, so the pipe
        # is made only once the handler is, and the wakeup fd is the last that can fail.
        read_end, write_end = os.pipe()
        os.set_blocking(read_end, False)
        os.set_blocking(write_end, False)
        try:
            previous_wakeup = signal.set_wakeup_fd(
                write_end,
                warn_on_full_buffer=False,  # pragma: no mutate - a full pipe is already a wake-up
            )
        except ValueError:
            os.close(read_end)
            os.close(write_end)
            raise
        wake_read, wake_write = read_end, write_end
        with_winch = True
    except ValueError:
        pass
    # After the handler, so that a resize between the two is not lost.
    set_window_size(master_fd, window_size(sys.stdout.fileno()))

    child_pid = os.fork()
    if child_pid == 0:
        # The child keeps the handler until it execs, which ends it, and meanwhile it can
        # only set the size the relay sets, or find the pty closed.
        try:
            os.close(master_fd)
            os.login_tty(slave_fd)
            os.execvp(command[0], command)
        except OSError as error:
            # Say what a shell does of a command it cannot run: its name and the reason. On
            # the standard error, which is the program's pty by now, whose output the loop
            # below forwards, or the relay's own where login_tty failed. The tab then shows
            # why it ended with 127, where it showed nothing (#700). Nothing may be raised
            # here: this is still the relay's code, in a child that has no program to run.
            with contextlib.suppress(OSError):
                os.write(2, f"{command[0]}: {error.strerror}\n".encode(errors="replace"))
            os._exit(127)
    os.close(slave_fd)

    # Our own tty must be raw: the child's pty already does echo and line editing, and
    # doing it twice mangles everything the user types.
    stdin_fd = sys.stdin.fileno()
    # Replaced below whichever way the try goes, so "" would do as well (#337).
    saved = None  # pragma: no mutate
    try:
        saved = termios.tcgetattr(stdin_fd)
        tty.setraw(stdin_fd)
    except termios.error:
        saved = None

    scanner = Osc52Scanner()
    stdin_open = True
    clipboard = ClipboardChannel(clipboard_socket)
    recorder = RawRecorder(raw_log, timing_log)
    try:
        while True:
            watched = [master_fd, stdin_fd] if stdin_open else [master_fd]
            if with_winch:
                watched.append(wake_read)
            try:
                readable, _, _ = select.select(watched, [], [])
            except OSError as exc:
                if exc.errno == errno.EINTR:
                    # Never reached: Python retries a select a signal interrupts (PEP 475).
                    continue  # pragma: no mutate
                break
            if with_winch and wake_read in readable:
                # Only a wake-up: the handler runs now that select has returned. Drained
                # until the pipe is empty, so that no byte left do not wake it again.
                with contextlib.suppress(BlockingIOError):
                    while os.read(wake_read, BUFFER_SIZE):
                        pass
            if master_fd in readable:
                try:
                    chunk = os.read(master_fd, BUFFER_SIZE)
                except OSError:
                    break
                if not chunk:
                    # Never reached on Linux, which ends a pty's output with EIO, handled
                    # above, rather than with an empty read: measured (#337).
                    break  # pragma: no mutate
                recorder.write(chunk)
                # Every write goes, the two of a pair included. Whether they are one copy
                # is for GCM to say: it re-checks the preference there as well (#393).
                for selection, data in scanner.feed(chunk):
                    clipboard.send(selection, data)
                _write_all(sys.stdout.fileno(), chunk)
            if stdin_open and stdin_fd in readable:
                try:
                    chunk = os.read(stdin_fd, BUFFER_SIZE)
                except OSError:
                    chunk = b""
                if not chunk:
                    # Input ending is not a reason to kill the child: stop watching and
                    # keep relaying its output until it closes on its own.
                    stdin_open = False
                else:
                    _write_all(master_fd, chunk)
        # The program has let go of its terminal, which is not yet its exit: ssh.expect closes
        # it a moment before it exits. Closing the relay's end hangs up a program that still
        # runs, and the hangup takes the place of its own status (#667). So it is asked for its
        # status before that, and only one still running when the wait is over is hung up.
        # Inside the try, so that an exception, SIGINT's, skips the wait and the close below
        # hangs the program up at once.
        status = exit_status_within(child_pid, EXIT_WAIT)
    finally:
        if saved is not None:
            with contextlib.suppress(termios.error, OSError):
                termios.tcsetattr(stdin_fd, termios.TCSAFLUSH, saved)
        clipboard.close()
        recorder.close()
        if with_winch:
            # The handler must not reach the pty's number once it is closed, nor the
            # wakeup fd the pipe's.
            signal.set_wakeup_fd(previous_wakeup)
            signal.signal(signal.SIGWINCH, signal.SIG_DFL)
            os.close(wake_read)
            os.close(wake_write)
        # Nothing closes the pty before this, so closing it does not fail (#337).
        with contextlib.suppress(OSError):  # pragma: no mutate
            os.close(master_fd)

    if status is None:
        # Hung up by the close above, or it took no notice of that: waited for to its end.
        _, status = os.waitpid(child_pid, 0)
    if os.WIFSIGNALED(status):
        return 128 + os.WTERMSIG(status)
    return os.WEXITSTATUS(status)


def _write_all(fd, data):
    while data:
        try:
            written = os.write(fd, data)
        except OSError as exc:
            if exc.errno == errno.EINTR:
                # Never reached: Python retries a write a signal interrupts (PEP 475).
                continue  # pragma: no mutate
            return
        data = data[written:]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="gcm-relay", description=__doc__)
    parser.add_argument("--clipboard-socket", default=None)
    parser.add_argument("--raw-log", default=None)
    parser.add_argument("--timing-log", default=None)
    parser.add_argument("command", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    command = args.command[1:] if args.command[:1] == ["--"] else args.command
    if not command:
        parser.error("no command given")
    return relay(command, args.clipboard_socket, args.raw_log, args.timing_log)


if __name__ == "__main__":
    sys.exit(main())

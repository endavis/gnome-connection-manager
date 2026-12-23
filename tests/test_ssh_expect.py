"""ssh.expect, which runs every host with a stored password: what it passes on to the tab.

That is the exit status, which a tab's Close console setting decides on (#210), and what
the program printed: why a connection failed (#212), and everything before the login
(#214). It is also what the user types at the host key question, which the script used
to answer itself (#216).

The script runs as a tab runs it, on a pty, with only its ssh or telnet swapped for a
fake that prints what the real one would and exits with its status. FreeRDP's client is
not named in the script but given to it, so a fake one is given instead (#225). The
installed ssh exits 255 on an error, measured with a connection it could not make. The
fakes turn echo off before they ask for a password, as ssh, login and FreeRDP do. The
script is given the password in its environment, as GCM gives it (#314).

The script starts gcm-winsize, which passes the tab's size on (#666), so each copy of it
has the helper beside it, as an install does, unless a test is about a copy without one.
The helper's own tests are in tests/test_winsize.py.

The script answers a question only while the program is really asking it (#677). The fakes
give each program a greeting, a banner or a certificate with the word login or password in
it, and ssh a question of a program it started, such as a jump host's ssh, and the tests see
what is shown and what is typed: nothing is typed for that text, ssh's own question is
answered once, and the terminal is the user's as soon as a session has started. A fake ssh
asks as ssh does: it opens /dev/tty itself, which the script looks for, turns echo off,
writes the question, reads the answer there and closes it. A value of the host's that begins
with a dash is typed as it is (#678). Three tests run a real ssh against a real sshd as this
user, and skip where there is none.
"""

from __future__ import annotations

import fcntl
import os
import pwd
import select
import shutil
import socket
import struct
import subprocess
import termios
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Mapping, Sequence

SCRIPT = Path(__file__).resolve().parents[1] / "data" / "scripts" / "ssh.expect"
HELPER = SCRIPT.parent / "gcm-winsize"
PASSWORD = "not-a-password"
# The line that names the interpreter the helper runs under, which a test may replace.
PYTHON = "set python /usr/bin/python3"

pytestmark = pytest.mark.skipif(shutil.which("expect") is None, reason="needs expect")

# Each program as the script names it, and the arguments GCM gives the script for it.
# The script names no FreeRDP client: GCM gives it as the first argument.
PROGRAMS = {
    "ssh": ('"/usr/bin/ssh"', ["-l", "me", "example.invalid"]),
    "telnet": ('"/usr/bin/telnet"', ["-l", "me", "example.invalid", "23"]),
    "rdp": (None, ["/v:example.invalid", "/port:3389", "/u:me"]),
}


def _ssh_asks(question: str, into: str = "pw") -> str:
    """The lines of a fake that asks `question` as ssh does: it opens the terminal itself,
    turns echo off, writes the question, reads the answer from the terminal into `into`, turns
    echo on and closes the terminal. The script tells ssh's own question from the question of a
    program ssh started by which process has the terminal open. `question` may hold \\n and
    \\r, which the shell writes as a line break."""
    return (
        f"exec 3</dev/tty\nstty -echo\nprintf '%b' \"{question}\"\n"
        f"IFS= read -r {into} <&3\nstty echo\nexec 3<&-\n"
    )


# A first connection: ssh asks about the host's key and waits for an answer, asking again
# until it gets one it takes, then the banner and the password prompt. The fake reports
# what it was given, not the password.
QUESTION = "(yes/no/[fingerprint])? "
ASKED_AGAIN = "Please type 'yes', 'no' or the fingerprint: "
FIRST_CONNECTION = (
    r"""
printf "The authenticity of host 'example.invalid (192.0.2.1)' can't be established.\r\n"
printf "ED25519 key fingerprint is SHA256:GCMTESTFINGERPRINT.\r\n"
printf "This key is not known by any other names.\r\n"
printf "Are you sure you want to continue connecting (yes/no/[fingerprint])? "
while :; do
    read answer || answer=no
    case "$answer" in
        yes|SHA256:GCMTESTFINGERPRINT) break ;;
        no) printf "Host key verification failed.\r\n"; exit 255 ;;
    esac
    printf "Please type 'yes', 'no' or the fingerprint: "
done
printf "Warning: Permanently added 'example.invalid' (ED25519) to the list of known hosts.\r\n"
printf "GCM-TEST banner: authorised use only\r\n"
"""
    + _ssh_asks("me@example.invalid's password: ")
    + r"""printf "\r\nWelcome (answer %s, password %s)\r\n" "$answer" \
    "$([ "$pw" = not-a-password ] && echo right || echo wrong)"
exit 0
"""
)

# telnet's own lines, a banner, then login: and Password:, and a refusal.
TELNET_LOGIN = r"""
printf "Trying 192.0.2.1...\r\nConnected to example.invalid.\r\nEscape character is '^]'.\r\n"
printf "GCM-TEST telnet banner\r\n\r\n"
printf "login: "
read user
stty -echo
printf "Password: "
read pw
stty echo
printf "\r\nLogin incorrect (user %s, password %s)\r\n" "$user" \
    "$([ "$pw" = not-a-password ] && echo right || echo wrong)"
exit 1
"""

# FreeRDP 3's first connection, in its words as measured with 3.31 (#225): the details of
# a certificate it cannot verify and a question it asks again until it gets an answer it
# takes, then a domain and a password, the password with echo off.
RDP_QUESTION = "Do you trust the above certificate? (Y/T/N) "
RDP_FIRST_CONNECTION = r"""
printf "Certificate details for example.invalid:3389 (RDP-Server):\r\n"
printf "\tCommon Name: example.invalid\r\n"
printf "\tThumbprint:  GCM:TEST:THUMBPRINT\r\n"
printf "The above X.509 certificate could not be verified, possibly because you do not have\r\n"
printf "the CA certificate in your certificate store, or the certificate has expired.\r\n"
while :; do
    printf "Do you trust the above certificate? (Y/T/N) "
    read answer || answer=N
    case "$answer" in
        [YyTt]) break ;;
        [Nn]) printf "certificate not trusted, aborting.\r\n"; exit 143 ;;
    esac
    printf "\r\n"
done
printf "\r\nDomain:          "
read domain
stty -echo
printf "\r\n\r\nPassword:        "
read pw
stty echo
printf "\r\nconnected (answer %s, domain [%s], password %s)\r\n" "$answer" "$domain" \
    "$([ "$pw" = not-a-password ] && echo right || echo wrong)"
exit 0
"""

# FreeRDP 2.11 given /u:, and FreeRDP 3 given DOMAIN\user: no domain question.
RDP_PASSWORD_ONLY = r"""
stty -echo
printf "Password: "
read pw
stty echo
printf "\r\nconnected (password %s)\r\n" "$([ "$pw" = not-a-password ] && echo right || echo wrong)"
exit 0
"""

# ssh logging in with a key the server accepts, so with no password prompt, and its
# terminal raw once the session has started, as OpenSSH 9.6 puts it, measured (#313).
# The session reports what it was typed and the size of its terminal. A raw terminal
# turns no Enter into a new line, so it reads the answer's 11 bytes.
KEY_ACCEPTED = r"""
printf "Authenticated with a key\r\n"
stty raw -echo
printf "remote$ "
typed=$(dd bs=1 count=11 2>/dev/null)
printf "\r\ntyped [%s], size [%s]\r\n" "$typed" "$(stty size)"
exit 0
"""

# KEY_ACCEPTED for a test that resizes the tab from the 24 by 80 it starts at: the session says
# its size once that is not 24 by 80, which the helper's first copy brings about a moment after
# the program starts, and which a busy machine delays by much more than the answer takes to type.
KEY_ACCEPTED_ONCE_RESIZED = r"""
printf "Authenticated with a key\r\n"
stty raw -echo
printf "remote$ "
typed=$(dd bs=1 count=11 2>/dev/null)
n=0
while [ "$(stty size)" = "24 80" ] && [ "$n" -lt 200 ]; do sleep 0.05; n=$((n + 1)); done
printf "\r\ntyped [%s], size [%s]\r\n" "$typed" "$(stty size)"
exit 0
"""

# ssh asking for a key's passphrase, which the script does not answer, with echo off in
# canonical mode, as OpenSSH 9.6 reads one, measured (#313).
PASSPHRASE_QUESTION = "Enter passphrase for key '/home/me/.ssh/id_ed25519': "
PASSPHRASE = rf"""
stty -echo
printf "{PASSPHRASE_QUESTION}"
read phrase
stty echo
printf "\r\npassphrase [%s]\r\n" "$phrase"
exit 0
"""

# What a fake prints of the password it read: whether it was the stored one, never the
# password itself.
RIGHT = '"$([ "$pw" = not-a-password ] && echo right || echo wrong)"'


class Run(NamedTuple):
    code: int | None  # None: still running at the deadline, and killed
    seen: str
    answered_at: list[float]  # seconds from the start, when each answer was typed


def _prints(output: str | None, status: int) -> str:
    """A fake that prints `output` as one line, or nothing when it is None, then exits."""
    line = "" if output is None else f"printf '%s\\r\\n' '{output}'\n"
    return f"{line}exit {status}\n"


def _run(
    tmp_path: Path,
    fake: str,
    connection: str = "ssh",
    answers: Sequence[tuple[str, bytes]] = (),
    seconds: float = 30,
    telnet_timeout: int | None = None,
    raw: bool = False,
    arguments: Sequence[str] | None = None,
    resize: tuple[int, int] | None = None,
    pause: str | None = None,
    helper: bool = True,
    scripts: Path | None = None,
    python: str | None = None,
    env: Mapping[str, str | None] | None = None,
    cwd: Path | None = None,
) -> Run:
    """Run ssh.expect against a fake program: its exit code, and what reached the pty.

    Each of `answers` types its bytes once its text has reached the pty, after the text
    of the one before it, as a user would. With `raw`, each also waits for the script to
    put the terminal in raw mode, as interact does: until then a Ctrl+C interrupts the
    script, not the program. `telnet_timeout` replaces the script's 20 s wait for a
    prompt it knows. `arguments` replaces the program's arguments. `resize` changes the
    terminal's rows and columns half a second after the start, from the 24 by 80 it
    starts at, as a new tab's terminal settles its size then. `pause` holds the script
    for a second before the line that begins with it, so that the change comes before
    that line runs. `helper` puts gcm-winsize beside the script's copy, as an install
    does, and is False for a copy that has none. `scripts` is the folder the script's copy
    and the helper go in, `tmp_path` unless given: the fake stays in `tmp_path`, as `eval
    spawn` splits its program's path at spaces. `python` replaces the interpreter the
    script runs the helper with. `env` is changed in the script's environment, a value of
    None removing the variable, and `cwd` is its working directory.
    """
    program, args = PROGRAMS[connection]
    if arguments is not None:
        args = list(arguments)
    path = tmp_path / connection
    path.write_text("#!/bin/sh\n" + fake)
    path.chmod(0o755)
    text = SCRIPT.read_text()
    if program is None:
        args = [str(path), *args]
    else:
        assert text.count(program) == 1, f"ssh.expect no longer names {program} once"
        text = text.replace(program, f'"{path}"')
    folder = tmp_path if scripts is None else scripts
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "ssh.expect"
    if python is not None:
        assert text.count(PYTHON) == 1, "ssh.expect no longer names the helper's python once"
        text = text.replace(PYTHON, f"set python {{{python}}}")
    if telnet_timeout is not None:
        assert text.count("set timeout 20") == 1, "ssh.expect no longer waits 20 s for telnet"
        text = text.replace("set timeout 20", f"set timeout {telnet_timeout}")
    if pause is not None:
        assert text.count(pause) == 1, f"ssh.expect no longer has {pause!r} once"
        text = text.replace(pause, f"after 1000\n{pause}")
    script.write_text(text)
    if helper:
        shutil.copy2(HELPER, folder / HELPER.name)
    environment = {**os.environ, "GCM_PASSWORD": PASSWORD}
    for name, value in (env or {}).items():
        if value is None:
            environment.pop(name, None)
        else:
            environment[name] = value

    master, slave = os.openpty()
    slave_name = os.ttyname(slave)
    if resize is not None:
        fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    process = subprocess.Popen(
        [shutil.which("expect") or "expect", str(script), connection, *args],
        stdin=slave,
        stdout=slave,
        stderr=slave,
        env=environment,
        cwd=cwd,
        # The pty as the controlling terminal, as VTE gives a tab: the script's stty
        # refuses to run without one.
        start_new_session=True,
        preexec_fn=lambda: fcntl.ioctl(0, termios.TIOCSCTTY, 0),
    )
    os.close(slave)
    start = time.monotonic()
    deadline = start + seconds
    resize_at = None if resize is None else start + 0.5
    pending = list(answers)
    answered_at: list[float] = []
    after = 0  # where the next answer's text is looked for
    code: int | None = None
    seen = b""
    try:
        while time.monotonic() < deadline:
            if resize is not None and resize_at is not None and time.monotonic() >= resize_at:
                fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", *resize, 0, 0))
                resize_at = None
            until = deadline if resize_at is None else min(deadline, resize_at)
            ready, _, _ = select.select([master], [], [], max(until - time.monotonic(), 0))
            if not ready:
                continue
            try:
                chunk = os.read(master, 4096)
            except OSError:  # EIO, which arrived before expect had exited
                break
            if not chunk:
                break
            seen += chunk
            shown = seen.decode(errors="replace")
            while pending and (found := shown.find(pending[0][0], after)) >= 0:
                if raw:
                    _wait_for_raw_mode(slave_name, deadline)
                after = found + len(pending[0][0])
                answered_at.append(time.monotonic() - start)
                os.write(master, pending.pop(0)[1])
        if process.poll() is None:
            process.wait(timeout=max(deadline - time.monotonic(), 0.1))
        code = process.returncode
    except subprocess.TimeoutExpired:
        pass
    finally:
        # Only once expect has exited: closing the master hangs up its terminal, and
        # expect then dies of SIGHUP instead of exiting with ssh's status.
        if process.poll() is None:
            process.kill()
        os.close(master)
    return Run(code, seen.decode(errors="replace").replace("\r", ""), answered_at)


def _wait_for_raw_mode(name: str, deadline: float) -> None:
    """Until interact has put the terminal in raw mode, where Ctrl+C is only a key."""
    while time.monotonic() < deadline:
        fd = os.open(name, os.O_RDWR | os.O_NOCTTY)
        try:
            if not termios.tcgetattr(fd)[3] & termios.ISIG:
                return
        finally:
            os.close(fd)
        time.sleep(0.01)


def _in_order(seen: str, *parts: str) -> None:
    at = 0
    for part in parts:
        found = seen.find(part, at)
        assert found >= 0, f"{part!r} not after {seen[:at][-60:]!r} in {seen!r}"
        at = found + len(part)


def test_a_host_key_failure_reaches_the_tab_as_a_failure(tmp_path):
    """This branch used to exit on its own, with 0, which Close console read as a clean
    exit: Only on clean exit closed the tab over the message."""
    code, seen, _ = _run(tmp_path, _prints("Host key verification failed.", 255))

    assert code == 255
    assert seen.count("Host key verification failed.") == 1


# What each program printed when the name did not resolve, measured through GCM (#212).
FAILURES = {
    "ssh": ("ssh: Could not resolve hostname example.invalid: Name or service not known", 255),
    "telnet": ("Server lookup failure:  example.invalid:23, Name or service not known", 1),
    "rdp": (
        "[ERROR][com.freerdp.core] - [freerdp_tcp_is_hostname_resolvable]: "
        "ERRCONNECT_DNS_NAME_NOT_FOUND [0x00020005]",
        140,
    ),
}


@pytest.mark.parametrize("connection", ["ssh", "telnet", "rdp"])
def test_a_failed_connection_shows_why(tmp_path, connection):
    """The error matched none of the script's patterns, and log_user 0 had kept it off
    the screen, so a connection that failed left an empty tab (#212)."""
    output, status = FAILURES[connection]

    code, seen, _ = _run(tmp_path, _prints(output, status), connection)

    assert seen.count(output) == 1
    assert code == status


# Not 1: expect exits with 1 when the script itself fails, so 1 could not tell them apart.
@pytest.mark.parametrize(
    ("connection", "status"), [("ssh", 255), ("ssh", 0), ("telnet", 3), ("rdp", 134), ("rdp", 0)]
)
def test_a_program_that_prints_nothing_keeps_its_status(tmp_path, connection, status):
    code, _, _ = _run(tmp_path, _prints(None, status), connection)

    assert code == status


def test_a_clean_logout_reaches_the_tab_as_one(tmp_path):
    code, _, _ = _run(tmp_path, _prints("Connection to example.invalid closed.", 0))

    assert code == 0


def test_a_new_host_key_waits_for_the_user(tmp_path):
    """The script used to answer yes to an unknown host key itself, so a host with a
    stored password trusted any key, and then sent the password to its server (#216)."""
    code, seen, _ = _run(tmp_path, FIRST_CONNECTION, seconds=2)

    assert code is None  # still asking at the deadline
    assert seen.endswith(QUESTION), seen
    assert "Permanently added" not in seen


@pytest.mark.parametrize("answer", ["yes", "SHA256:GCMTESTFINGERPRINT"])
def test_a_new_host_key_is_trusted_once_the_user_answers(tmp_path, answer):
    """Then the script goes on to the password, as before. Until #214 none of this reached
    the tab: not the question, the fingerprint, ssh's warning that the key was added, nor
    the banner."""
    code, seen, _ = _run(tmp_path, FIRST_CONNECTION, answers=[(QUESTION, f"{answer}\r".encode())])

    assert code == 0
    _in_order(
        seen,
        "The authenticity of host 'example.invalid (192.0.2.1)' can't be established.",
        "ED25519 key fingerprint is SHA256:GCMTESTFINGERPRINT.",
        f"Are you sure you want to continue connecting (yes/no/[fingerprint])? {answer}",
        "Warning: Permanently added 'example.invalid' (ED25519) to the list of known hosts.",
        "GCM-TEST banner: authorised use only",
        "me@example.invalid's password: ",
        f"Welcome (answer {answer}, password right)",
    )
    assert PASSWORD not in seen
    # log_user is 0 while the script spawns, or spawn would echo its command line.
    assert "spawn" not in seen


def test_answering_no_ends_the_connection(tmp_path):
    code, seen, _ = _run(tmp_path, FIRST_CONNECTION, answers=[(QUESTION, b"no\r")], seconds=10)

    assert code == 255
    assert seen.count("Host key verification failed.") == 1
    assert "password:" not in seen


def test_an_answer_ssh_refuses_is_asked_again(tmp_path):
    """ssh asks again in words of its own, which the script must hand to the user too."""
    answers = [(QUESTION, b"y\r"), (ASKED_AGAIN, b"yes\r")]

    code, seen, _ = _run(tmp_path, FIRST_CONNECTION, answers=answers, seconds=10)

    assert code == 0
    _in_order(seen, f"{QUESTION}y", f"{ASKED_AGAIN}yes", "Welcome (answer yes, password right)")


def test_an_answer_typed_before_the_question_is_not_lost(tmp_path):
    """ssh reads an answer typed ahead once it asks, so the script must pass it on too.
    interact dropped all of it but the Enter when it was typed before interact began."""
    fake = FIRST_CONNECTION.replace('printf "Are you sure', 'sleep 1\nprintf "Are you sure', 1)
    answers = [("This key is not known by any other names.", b"yes\r")]

    code, seen, _ = _run(tmp_path, fake, answers=answers, seconds=10)

    assert code == 0
    assert "Welcome (answer yes, password right)" in seen


def test_ctrl_c_at_the_question_is_not_a_clean_exit(tmp_path):
    """Ctrl+C at the question kills ssh. For a program killed by a signal exp_wait gives
    0, which the script passed on as a clean exit, so Only on clean exit closed the tab."""
    code, seen, _ = _run(tmp_path, FIRST_CONNECTION, answers=[(QUESTION, b"\x03")], raw=True)

    assert code == 128 + 2  # SIGINT, as a shell reports it
    # interact returns when ssh ends, and the expect block must not go on after it.
    assert "while executing" not in seen, seen


def test_a_program_killed_by_a_signal_is_not_a_clean_exit(tmp_path):
    code, _, _ = _run(tmp_path, "kill -TERM $$\n")

    assert code == 128 + 15


# -- ssh that never asks for the password (#313) ----------------------------


def test_a_session_that_needs_no_password_is_the_users(tmp_path):
    """ssh logs in with a key the server accepts and never asks for the password. The
    script waited for it for ever, and nothing typed reached the session. Now the
    terminal is the user's once ssh's session has started."""
    answers = [("remote$ ", b"echo typed\r")]

    code, seen, _ = _run(tmp_path, KEY_ACCEPTED, answers=answers, seconds=10)

    assert code == 0, seen
    assert "typed [echo typed]" in seen, seen
    assert PASSWORD not in seen


def test_a_session_that_needs_no_password_gets_the_tabs_size(tmp_path):
    """The tab is resized after the program has been spawned and before the helper that
    passes the size on has started, which the pause makes a second. The program started
    with the size read before the spawn, and the helper's first copy gives it the new one.
    A new tab settles its size after the script has started, in GCM at about 0.15 s and
    0.35 s after the program starts."""
    answers = [("remote$ ", b"echo typed\r")]

    code, seen, _ = _run(
        tmp_path,
        KEY_ACCEPTED_ONCE_RESIZED,
        answers=answers,
        seconds=10,
        resize=(40, 120),
        pause="set winsize [file join",
    )

    assert code == 0, seen
    assert "size [40 120]" in seen, seen


def test_a_question_the_script_does_not_answer_is_the_users(tmp_path):
    """ssh asks for a key's passphrase before any password, and the script, waiting for
    the password, left the question unanswerable. Now what ssh reads with echo off, and
    is not the password, is the user's to answer."""
    answers = [(PASSPHRASE_QUESTION, b"my passphrase\r")]

    code, seen, _ = _run(tmp_path, PASSPHRASE, answers=answers, seconds=10)

    assert code == 0, seen
    assert "passphrase [my passphrase]" in seen, seen


def test_a_slow_connection_still_gets_the_password(tmp_path):
    """While ssh connects, its terminal is canonical with echo, and the script waits on
    for the password, here for 3 s, rather than hand the terminal over."""
    fake = (
        "sleep 3\n"
        + _ssh_asks("me@example.invalid's password: ")
        + 'printf "\\r\\nWelcome (password %s)\\r\\n" '
        '"$([ "$pw" = not-a-password ] && echo right || echo wrong)"\nexit 0\n'
    )

    code, seen, _ = _run(tmp_path, fake, seconds=10)

    assert code == 0, seen
    assert "Welcome (password right)" in seen, seen


# -- ssh answers a question only while ssh is asking one (#677) ---------------


def _asks(question: str) -> str:
    """The rest of a fake ssh that asks `question` as ssh does, reads the password, and says
    whether it was the stored one."""
    return _ssh_asks(question) + f'printf "\\r\\nWelcome (password %s)\\r\\n" {RIGHT}\nexit 0\n'


# A key login: the session has started, so ssh's terminal is raw, when the server's
# greeting arrives, and sshd's greeting holds the word login:. The session reports what it
# was typed, 11 bytes as the answer's.
KEY_GREETING = r"""
printf "Authenticated with a key\r\n"
stty raw -echo
printf "Last login: Tue Dec 22 18:30:01 2026 from 192.0.2.5\r\n"
printf "remote$ "
typed=$(dd bs=1 count=11 2>/dev/null)
printf "\r\nthe session was typed [%s]\r\n" "$typed"
exit 0
"""


def test_a_key_login_types_nothing_into_the_session(tmp_path: Path) -> None:
    """After a login with a key sshd's greeting, `Last login:`, is shown and nothing is typed
    into the session: ssh has the user from -l, so the script never types it. The script once
    typed the user name and Enter there, as the line holds `login:` (#677)."""
    answers = [("remote$ ", b"echo typed\r")]

    code, seen, _ = _run(tmp_path, KEY_GREETING, answers=answers, seconds=10)

    assert code == 0, seen
    assert "the session was typed [echo typed]" in seen, seen
    assert seen.count("Last login:") == 1
    assert PASSWORD not in seen


@pytest.mark.parametrize(
    "greeting",
    [
        'printf "Reminder, your password: expires in 3 days\\r\\nremote$ "\n',
        'printf "Reminder, your password: "\nsleep 0.3\nprintf "expires in 3 days\\r\\nremote$ "\n',
    ],
    ids=["a whole line", "a line that stops at the word"],
)
def test_a_greeting_with_the_word_password_in_it_is_shown_and_nothing_is_typed(
    tmp_path: Path, greeting: str
) -> None:
    """A greeting with the word password in it, whole or stopping at the word and going on a
    moment later, is shown, and nothing is typed into the session: once the session has
    started the terminal is the user's (#677)."""
    fake = (
        "stty raw -echo\n"
        + greeting
        + 'typed=$(dd bs=1 count=11 2>/dev/null)\nprintf "\\r\\nthe session was typed [%s]\\r\\n" "$typed"\n'
        "exit 0\n"
    )

    code, seen, _ = _run(tmp_path, fake, answers=[("remote$ ", b"echo typed\r")], seconds=10)

    assert code == 0, seen
    assert "the session was typed [echo typed]" in seen, seen


def test_a_greeting_in_one_piece_with_the_prompt_is_shown_once(tmp_path: Path) -> None:
    """The greeting and the session's prompt arrive in one piece: the greeting's lines are
    shown, the terminal is the user's, and the prompt, which has no line end yet, is shown
    once."""
    fake = (
        "stty raw -echo\n"
        'printf "Last login: Tue Dec 22 18:30:01 2026 from 192.0.2.5\\r\\nWelcome\\r\\nremote$ "\n'
        'typed=$(dd bs=1 count=11 2>/dev/null)\nprintf "\\r\\nthe session was typed [%s]\\r\\n" "$typed"\n'
        "exit 0\n"
    )

    code, seen, _ = _run(tmp_path, fake, answers=[("remote$ ", b"echo typed\r")], seconds=10)

    assert code == 0, seen
    assert seen.count("Welcome") == 1
    assert seen.count("remote$ ") == 1
    assert "the session was typed [echo typed]" in seen, seen


@pytest.mark.parametrize(
    "banner",
    [
        'printf "Authorised use only. Forgotten your password: call the helpdesk.\\r\\n"\nsleep 0.3\n',
        'printf "Authorised use only. Forgotten your password: "\nsleep 0.4\n'
        'printf "call the helpdesk.\\r\\n"\n',
    ],
    ids=["a whole line", "a line that stops at the word"],
)
def test_a_banner_with_the_word_password_in_it_is_shown_and_the_password_is_typed_once_at_the_question(
    tmp_path: Path, banner: str
) -> None:
    """A banner with the word password in it, whole or stopping at the word, is shown as it
    is while ssh connects with echo on. ssh turns echo off before it writes its question, so
    the password is typed once, at the question after the banner (#677)."""
    fake = banner + _asks("me@example.invalid's password: ")

    code, seen, _ = _run(tmp_path, fake, seconds=10)

    assert code == 0, seen
    assert "Welcome (password right)" in seen, seen
    assert PASSWORD not in seen


@pytest.mark.parametrize("connection", ["ssh", "rdp"])
def test_a_line_with_the_word_password_in_the_middle_is_shown_and_nothing_is_typed_for_it(
    tmp_path: Path, connection: str
) -> None:
    """The question of ssh and of FreeRDP is the last line that has arrived: a line that goes
    on after the word password is shown, and nothing is typed for it, with echo off too. The
    program reads what was typed before the question, which is nothing, and the password is
    typed at the question that follows."""
    question = "me@example.invalid's password: " if connection == "ssh" else "Password: "
    fake = (
        "exec 3</dev/tty\nstty -echo\n"
        'printf "Server notice: your password: expires in 3 days\\r\\n"\n'
        "early=$(timeout --foreground 0.3 dd bs=1 count=1 2>/dev/null)\n"
        'printf "typed early [%s]\\r\\n" "$early"\n'
        f'printf "{question}"\nIFS= read -r pw <&3\nstty echo\nexec 3<&-\n'
        f'printf "\\r\\nWelcome (password %s)\\r\\n" {RIGHT}\nexit 0\n'
    )

    code, seen, _ = _run(tmp_path, fake, connection, seconds=10)

    assert code == 0, seen
    assert "typed early []" in seen, seen
    assert "Welcome (password right)" in seen, seen


# -- a program ssh started: a jump host's ssh (#677) ----------------------------


def _through_a_jump_host(question: str, asked: int = 1) -> str:
    """A fake ssh that starts a program on the same terminal before it asks for the host's
    password, as ssh starts a jump host's ssh: a child process that opens the terminal
    itself, asks `question` `asked` times, and says what it read. The fake's own process then
    asks the host's question, says whether the password it read was the stored one, and says
    what its session was typed in the 0.3 s after."""
    child = (
        "(\nn=0\n"
        f"while [ $n -lt {asked} ]; do\n"
        'if [ $n -gt 0 ]; then printf "Permission denied, please try again.\\r\\n"; fi\n'
        + _ssh_asks(question, "jump")
        + 'printf "\\r\\nthe jump host was given [%s]\\r\\n" "$jump"\n'
        "n=$((n + 1))\ndone\n)\n"
    )
    return (
        child
        + _ssh_asks("me@example.invalid's password: ")
        + f'printf "\\r\\nthe host was given a password that was %s\\r\\n" {RIGHT}\n'
        "stty raw -echo min 0 time 3\n"
        "typed=$(dd bs=1 count=64 2>/dev/null)\n"
        'printf "the session was typed [%s]\\r\\n" "$typed"\nexit 0\n'
    )


@pytest.mark.parametrize(
    ("question", "waits_for"),
    [
        ("\\nPassword: ", "Password: "),
        ("\\rPassword: ", "Password: "),
        ("me@example.invalid's password: ", "password: "),
        ("(jumper@jump.example) Password: ", "Password: "),
    ],
    ids=["on two lines", "after a carriage return", "user@host's password", "(user@host) Password"],
)
def test_a_question_of_a_program_ssh_started_is_the_users(
    tmp_path: Path, question: str, waits_for: str
) -> None:
    """ssh starts a jump host's ssh on the same terminal, and that asks for its own password
    first. The question is the user's: it is shown and handed over until Enter, as the host
    key question is. The stored password is typed once, when ssh itself asks, and nothing is
    typed into the session after it (#677)."""
    fake = _through_a_jump_host(question)

    code, seen, _ = _run(tmp_path, fake, answers=[(waits_for, b"jump-pw\r")], seconds=10)

    assert code == 0, seen
    assert "the jump host was given [jump-pw]" in seen, seen
    assert "the host was given a password that was right" in seen, seen
    assert "the session was typed []" in seen, seen
    assert PASSWORD not in seen


def test_a_question_of_a_program_ssh_started_asked_again_is_the_users_again(
    tmp_path: Path,
) -> None:
    """The jump host's ssh asks again after a wrong password, in the same words, and that is
    the user's again. The stored password is typed once, at ssh's own question."""
    fake = _through_a_jump_host("jumper@jump.example's password: ", asked=2)
    answers = [
        ("jump.example's password: ", b"jump-pw\r"),
        ("jump.example's password: ", b"jump-pw2\r"),
    ]

    code, seen, _ = _run(tmp_path, fake, answers=answers, seconds=10)

    assert code == 0, seen
    assert "the jump host was given [jump-pw]" in seen, seen
    assert "the jump host was given [jump-pw2]" in seen, seen
    assert "the host was given a password that was right" in seen, seen
    assert "the session was typed []" in seen, seen


def test_ssh_s_question_is_answered_where_proc_does_not_show_its_files(tmp_path: Path) -> None:
    """The script looks at ssh's open files in /proc, and where that cannot be read for ssh,
    here for a program that is executable and not readable, it types the password at ssh's
    question, and shows nothing of the look."""
    shell = tmp_path / "shell"
    shutil.copy(Path("/bin/sh").resolve(), shell)
    shell.chmod(0o111)
    body = tmp_path / "body.sh"
    body.write_text(_asks("me@example.invalid's password: "))

    code, seen, _ = _run(tmp_path, f"exec {shell} {body}\n", seconds=10)

    assert code == 0, seen
    assert "Welcome (password right)" in seen, seen
    assert "while executing" not in seen, seen


# -- the terminal is the user's as soon as the session has greeted (#677) -----


# The session has started, ssh's terminal is raw, and the server's greeting is its first line.
# The session then waits for one byte for 0.7 s and no longer, by the terminal's own timeout
# (min 0 time 7), which no dd or shell has to implement: a byte typed at the greeting is read
# only where the script hands the terminal over within that.
GREETS_THEN_WAITS = r"""
stty raw -echo min 0 time 7
printf "Welcome to example.invalid\r\n"
got=$(dd bs=1 count=1 2>/dev/null)
printf "the session got [%s]\r\n" "$got"
exit 0
"""


def _banner_of(lines: int) -> str:
    """The commands of a fake that prints a pre-login text of this many lines."""
    return (
        f"i=0\nwhile [ $i -lt {lines} ]; do "
        'printf "banner line %s of the pre-login text\\r\\n" $i; i=$((i+1)); done\n'
    )


def test_a_session_is_the_users_as_soon_as_it_greets(tmp_path: Path) -> None:
    """The greeting is the session's first line: the terminal is the user's as soon as it
    arrives, so a byte typed at the greeting reaches the session within 0.7 s."""
    code, seen, _ = _run(tmp_path, GREETS_THEN_WAITS, answers=[("Welcome to", b"x")], seconds=10)

    assert code == 0, seen
    assert "the session got [x]" in seen, seen


def test_a_long_banner_costs_few_looks_and_still_gets_the_password(tmp_path: Path) -> None:
    """A banner of 40,000 lines is shown whole once, few looks are made at ssh's terminal, a
    look being a program, stty, and the password is typed at the question after it. An stty
    first in the PATH counts the looks, which are `stty -a`, and runs the real one for
    everything else, the script's own and the fake's among it."""
    stty = shutil.which("stty")
    assert stty, "stty is not installed"
    shim = tmp_path / "bin" / "stty"
    shim.parent.mkdir()
    looks = tmp_path / "looks"
    shim.write_text(
        f'#!/bin/sh\ncase "$*" in -a) echo look >> "{looks}" ;; esac\nexec {stty} "$@"\n'
    )
    shim.chmod(0o755)
    fake = _banner_of(40000) + _asks("me@example.invalid's password: ")
    environment = {"PATH": f"{shim.parent}{os.pathsep}{os.environ['PATH']}"}

    code, seen, _ = _run(tmp_path, fake, seconds=60, env=environment)

    made = looks.read_text().count("look") if looks.exists() else 0
    assert code == 0, seen[-300:]
    assert "Welcome (password right)" in seen, seen[-300:]
    assert seen.count("banner line") == 40000
    # A look at every chunk is 408 to 412. The script's are 9 to 17 when the machine is idle,
    # and up to 109 with eight runs at once on four CPUs, where the longest wait between
    # looks, 100 ms, adds to them.
    assert made < 250, f"{made} looks at ssh's terminal"


# -- the password, which GCM gives in the environment (#314) -----------------

# ssh asking for the password after a banner and a second, up to three times as it does
# by default, then a session that reads a line. It says how many characters each try it
# refused had, never what, and what the session read.
PASSWORD_TRIES = (
    r"""
printf "GCM-TEST banner\r\n"
sleep 1
n=0
while [ $n -lt 3 ]; do
    n=$((n+1))
"""
    + _ssh_asks("me@example.invalid's password: ")
    + r"""    printf "\r\n"
    if [ "$pw" = not-a-password ]; then
        printf "accepted on try %s\r\nremote$ " $n
        read line
        printf "\r\nthe session read [%s]\r\n" "$line"
        exit 0
    fi
    printf "Permission denied, try %s had %s characters\r\n" $n ${#pw}
done
exit 255
"""
)


@pytest.mark.parametrize(("typed", "read"), [(b"\r", ""), (b"ls", "ls")])
def test_keys_typed_before_the_prompt_are_not_the_password(tmp_path, typed, read):
    """GCM typed the password into the tab 2 s after the spawn, and the script took the
    line there for it: an Enter pressed first was an empty password, and text typed first
    went in front of it, each a failed login. Now what is typed waits for the session,
    where the Enter typed at its prompt ends the line, and does not show before then."""
    answers = [("GCM-TEST banner", typed), ("remote$ ", b"\r")]

    code, seen, _ = _run(tmp_path, PASSWORD_TRIES, answers=answers, seconds=10)

    assert code == 0, seen
    assert seen.partition("me@example.invalid's password: ")[0] == "GCM-TEST banner\n", seen
    assert "accepted on try 1" in seen, seen
    assert f"the session read [{read}]" in seen, seen
    assert PASSWORD not in seen


@pytest.mark.parametrize("password", [" s3cret ", "   "])
@pytest.mark.parametrize("connection", ["ssh", "telnet", "rdp"])
def test_a_password_is_typed_with_its_spaces(monkeypatch, tmp_path, connection, password):
    """What the host dialog saves (#634) is what the program is given, spaces at either end
    and spaces alone included. The fake reads the line whole: a `read pw` alone would take
    the spaces off itself."""
    monkeypatch.setitem(globals(), "PASSWORD", password)
    fake = (
        _ssh_asks("me@example.invalid's password: ")
        + f'if [ "$pw" = \'{password}\' ]; then printf "\\r\\nright\\r\\n"; '
        'else printf "\\r\\nwrong\\r\\n"; fi\nexit 0\n'
    )

    code, seen, _ = _run(tmp_path, fake, connection, seconds=10)

    assert code == 0, seen
    assert "right" in seen, seen


@pytest.mark.parametrize("connection", ["ssh", "telnet", "rdp"])
def test_the_program_does_not_inherit_the_password(tmp_path, connection):
    """The script unsets it before it starts the program, so that neither the program
    nor anything it runs has it."""
    fake = 'printf "[%s]\\r\\n" "${GCM_PASSWORD-unset}"\nexit 0\n'

    code, seen, _ = _run(tmp_path, fake, connection)

    assert code == 0, seen
    assert "[unset]" in seen, seen


def test_a_session_after_the_password_gets_the_tabs_size(tmp_path):
    """As for a session that needs no password, with a password asked for first. The
    session reads its size once that is not the 24 by 80 the tab started with, which is
    the helper's first copy, which the pause delays, however busy the machine is."""
    fake = (
        _ssh_asks("me@example.invalid's password: ") + 'printf "\\r\\nremote$ "\nread line\nn=0\n'
        'while [ "$(stty size)" = "24 80" ] && [ "$n" -lt 200 ]; do sleep 0.05; n=$((n + 1)); done\n'
        'printf "\\r\\nsize [%s]\\r\\n" "$(stty size)"\nexit 0\n'
    )
    answers = [("remote$ ", b"\r")]

    code, seen, _ = _run(
        tmp_path,
        fake,
        answers=answers,
        seconds=10,
        resize=(40, 120),
        pause="set winsize [file join",
    )

    assert code == 0, seen
    assert "size [40 120]" in seen, seen


@pytest.mark.parametrize("connection", ["ssh", "telnet", "rdp"])
def test_every_connection_type_gets_the_tabs_size(tmp_path: Path, connection: str) -> None:
    """Telnet and RDP hosts with a stored password run through the same script, and so start
    the same helper. The tab is resized as in the tests above, and the program, whichever it is,
    says its terminal's size once that is not the 24 by 80 the tab started with."""
    fake = (
        'n=0\nwhile [ "$(stty size)" = "24 80" ] && [ "$n" -lt 200 ]; do sleep 0.05; n=$((n + 1)); done\n'
        'printf "size [%s]\\r\\n" "$(stty size)"\nexit 0\n'
    )

    code, seen, _ = _run(
        tmp_path,
        fake,
        connection,
        seconds=10,
        resize=(40, 120),
        pause="set winsize [file join",
    )

    assert code == 0, seen
    assert "size [40 120]" in seen, seen


def test_a_change_of_size_before_the_spawn_reaches_the_program(tmp_path):
    """The script starts the program at once, while a new tab may still be settling its
    size. Expect gives the program the size its own terminal had when expect started, or
    when stty last read it, so the script reads the tab's size right before the spawn, and
    the tab resized before that is the size the program starts with. Run with no helper,
    so that only that read can give the program the size."""
    fake = 'printf "size [%s]\\r\\n" "$(stty size)"\nexit 0\n'

    code, seen, _ = _run(
        tmp_path, fake, resize=(40, 120), pause="catch { stty rows }", helper=False
    )

    assert code == 0, seen
    assert "size [40 120]" in seen, seen
    assert "while executing" not in seen, seen


def _path_without_python(tmp_path: Path) -> str:
    """A PATH that holds expect and the sleep the fake runs, and no python3."""
    tools = tmp_path / "tools"
    tools.mkdir()
    for name in ("expect", "sleep"):
        found = shutil.which(name)
        assert found, f"{name} is not installed"
        (tools / name).symlink_to(found)
    return str(tools)


@pytest.mark.parametrize("case", ["no python3", "a python3 that fails", "no helper file"])
def test_a_session_works_where_the_helper_cannot_start(tmp_path: Path, case: str) -> None:
    """The script starts the helper in a `catch`, with its output and errors thrown away,
    so a session goes on with the size it started with where there is no python3, where
    there is one that fails, or where the file is not beside the script, and the tab shows
    nothing of it. The program lingers, for the failure to be printed if it could be."""
    options: dict[str, Any] = {}
    if case == "no python3":
        options = {
            "python": "/nonexistent/python3",
            "env": {"PATH": _path_without_python(tmp_path)},
        }
    elif case == "a python3 that fails":
        shim = tmp_path / "python3"
        shim.write_text(
            "#!/bin/sh\necho 'python3 says so on its output'\n"
            "echo 'python3 says so on its errors' >&2\nexit 3\n"
        )
        shim.chmod(0o755)
        options = {"python": str(shim)}
    else:
        options = {"helper": False}
    fake = "printf 'a line of the program\\r\\n'\nsleep 0.5\nexit 7\n"

    code, seen, _ = _run(tmp_path, fake, **options)

    assert code == 7, seen
    assert seen == "a line of the program\n"


def test_a_folder_with_a_space_and_braces_still_has_its_helper_found(tmp_path: Path) -> None:
    """The script finds the helper beside it by its own path, which an install can give a
    space, and a launcher's folders do, and braces, which Tcl reads as a word's end. Only
    the script's folder has them: `eval spawn` splits its program's path at spaces."""
    answers = [("remote$ ", b"echo typed\r")]

    code, seen, _ = _run(
        tmp_path,
        KEY_ACCEPTED_ONCE_RESIZED,
        answers=answers,
        seconds=10,
        resize=(40, 120),
        pause="set winsize [file join",
        scripts=tmp_path / "my gcm {x}",
    )

    assert code == 0, seen
    assert "size [40 120]" in seen, seen


def test_an_environment_that_would_break_python_leaves_the_helper_alone(tmp_path: Path) -> None:
    """The helper runs as `python3 -I -S`, so a PYTHONPATH and a working directory that
    hold an os.py and a signal.py which raise on import change nothing it imports, and
    the tab shows nothing of them."""
    hostile = tmp_path / "hostile"
    hostile.mkdir()
    for name in ("os.py", "signal.py"):
        (hostile / name).write_text(f"raise SystemExit('hostile {name}')\n")
    answers = [("remote$ ", b"echo typed\r")]

    code, seen, _ = _run(
        tmp_path,
        KEY_ACCEPTED_ONCE_RESIZED,
        answers=answers,
        seconds=10,
        resize=(40, 120),
        pause="set winsize [file join",
        env={"PYTHONPATH": str(hostile)},
        cwd=hostile,
    )

    assert code == 0, seen
    assert "size [40 120]" in seen, seen
    assert "hostile" not in seen


def test_telnet_shows_what_comes_before_its_login(tmp_path):
    code, seen, _ = _run(tmp_path, TELNET_LOGIN, "telnet")

    assert code == 1
    _in_order(
        seen,
        "Trying 192.0.2.1...",
        "Connected to example.invalid.",
        "Escape character is '^]'.",
        "GCM-TEST telnet banner",
        "login: me",
        "Password: ",
        "Login incorrect (user me, password right)",
    )
    assert PASSWORD not in seen


def test_a_prompt_the_script_does_not_know_is_shown_at_once(tmp_path):
    """A prompt that matches none of the patterns waits for the user. What the user types
    reaches telnet only once the script's timeout starts interact, as it always has, and
    what came before the prompt used to be lost even then. Now it shows at once, well
    inside the timeout, which is cut to 5 s here to keep the test short."""
    fake = 'printf "GCM-TEST telnet banner\\r\\nLogin: "\nread user\nprintf "\\r\\nbye %s\\r\\n" "$user"\n'

    code, seen, answered_at = _run(
        tmp_path, fake, "telnet", answers=[("Login: ", b"me\n")], seconds=15, telnet_timeout=5
    )

    assert code == 0
    _in_order(seen, "GCM-TEST telnet banner", "Login: ", "bye me")
    assert answered_at and answered_at[0] < 2.5, answered_at


# -- telnet answers each question once, at the end of what has arrived (#677) --

# A banner with login: and password: in its sentences, a pause, then the two questions.
TELNET_BANNER = (
    r"""
printf "Trying 192.0.2.1...\r\nConnected to example.invalid.\r\n"
printf "Please give your login: name and password: as issued.\r\n\r\n"
sleep 0.2
printf "login: "
read user
stty -echo
printf "Password: "
read pw
stty echo
printf "\r\nuser [%s] password %s\r\n" "$user" """
    + RIGHT
    + "\nexit 0\n"
)


def test_a_telnet_banner_with_login_and_password_in_it_is_shown_and_each_question_answered_once(
    tmp_path: Path,
) -> None:
    """A banner with login: and password: in its sentences is shown as it is. The user name is
    typed once, at the login: question, and the password once, at the Password: question:
    each ends what has arrived (#677)."""
    code, seen, _ = _run(tmp_path, TELNET_BANNER, "telnet", seconds=10)

    assert code == 0, seen
    assert "user [me] password right" in seen, seen
    assert PASSWORD not in seen


def test_a_telnet_question_followed_by_a_colour_or_cursor_move_is_answered(tmp_path: Path) -> None:
    """A device can set a colour or move the cursor after its question: the script allows for
    terminal control sequences after the words, and types the user name and the password at
    the questions. That is allowed for, and was not measured with a real device."""
    fake = (
        r"""
printf "Trying 192.0.2.1...\r\nConnected\r\n\r\n"
printf "login: \033[24;11H"
read user
stty -echo
printf "Password: \033[0m"
read pw
stty echo
printf "\r\nuser [%s] password %s\r\n" "$user" """
        + RIGHT
        + "\nexit 0\n"
    )

    code, seen, _ = _run(tmp_path, fake, "telnet", seconds=10)

    assert code == 0, seen
    assert "user [me] password right" in seen, seen


def test_a_telnet_device_that_asks_only_for_a_password_gets_it(tmp_path: Path) -> None:
    """The two questions are answered independently: a device that asks for a password alone
    gets it."""
    fake = (
        r"""
printf "Trying 192.0.2.1...\r\nConnected\r\n\r\n"
stty -echo
printf "Password: "
read pw
stty echo
printf "\r\npassword %s\r\n" """
        + RIGHT
        + "\nexit 0\n"
    )

    code, seen, _ = _run(tmp_path, fake, "telnet", seconds=10)

    assert code == 0, seen
    assert "password right" in seen, seen
    assert PASSWORD not in seen


def test_a_second_telnet_login_question_is_the_users(tmp_path: Path) -> None:
    """The user name is typed once. A device that asks for it again, after a name it refused,
    gets the user's answer, as ssh's second password question does."""
    fake = (
        'printf "login: "\nread first\nprintf "login: "\nread second\n'
        'printf "\\r\\nfirst [%s] second [%s]\\r\\n" "$first" "$second"\nexit 0\n'
    )
    answers = [("login: ", b""), ("login: ", b"someone\n")]

    code, seen, _ = _run(tmp_path, fake, "telnet", answers=answers, seconds=10, telnet_timeout=5)

    assert code == 0, seen
    assert "first [me] second [someone]" in seen, seen


# -- FreeRDP (#225) ----------------------------------------------------------


def test_an_rdp_certificate_waits_for_the_user(tmp_path):
    """FreeRDP's certificate question is the user's to answer, as ssh's host key question
    is (#216): the script hands the terminal over and types nothing of its own."""
    code, seen, _ = _run(tmp_path, RDP_FIRST_CONNECTION, "rdp", seconds=2)

    assert code is None  # still asking at the deadline
    assert seen.endswith(RDP_QUESTION), seen
    assert "Domain:" not in seen


@pytest.mark.parametrize("answer", ["Y", "T"])
def test_an_rdp_certificate_is_trusted_once_the_user_answers(tmp_path, answer):
    """Then the script answers the domain with nothing and types the password."""
    answers = [(RDP_QUESTION, f"{answer}\r".encode())]

    code, seen, _ = _run(tmp_path, RDP_FIRST_CONNECTION, "rdp", answers=answers)

    assert code == 0
    _in_order(
        seen,
        "Certificate details for example.invalid:3389 (RDP-Server):",
        "Thumbprint:  GCM:TEST:THUMBPRINT",
        f"{RDP_QUESTION}{answer}",
        "Domain:",
        "Password:",
        f"connected (answer {answer}, domain [], password right)",
    )
    assert PASSWORD not in seen
    assert "spawn" not in seen


def test_refusing_an_rdp_certificate_ends_the_connection(tmp_path):
    answers = [(RDP_QUESTION, b"N\r")]

    code, seen, _ = _run(tmp_path, RDP_FIRST_CONNECTION, "rdp", answers=answers, seconds=10)

    assert code == 143
    assert seen.count("certificate not trusted, aborting.") == 1
    assert "Password:" not in seen


def test_an_answer_freerdp_refuses_is_asked_again(tmp_path):
    answers = [(RDP_QUESTION, b"x\r"), (RDP_QUESTION, b"Y\r")]

    code, seen, _ = _run(tmp_path, RDP_FIRST_CONNECTION, "rdp", answers=answers, seconds=10)

    assert code == 0
    _in_order(
        seen,
        f"{RDP_QUESTION}x",
        f"{RDP_QUESTION}Y",
        "connected (answer Y, domain [], password right)",
    )


def test_freerdp_asking_for_the_password_alone_gets_it(tmp_path):
    """FreeRDP 2 asks for no domain, measured with 2.11, and FreeRDP 3 asks for none
    once the user is given as DOMAIN\\user."""
    code, seen, _ = _run(tmp_path, RDP_PASSWORD_ONLY, "rdp")

    assert code == 0
    assert "connected (password right)" in seen
    assert PASSWORD not in seen


def test_freerdp_gets_its_arguments_as_given(tmp_path):
    """spawn goes through eval, which would read a backslash as an escape and split an
    argument at a space."""
    fake = "printf '[%s]\\r\\n' \"$@\"\nexit 0\n"
    arguments = ["/v:example.invalid", "/port:3389", "/u:CORP\\me", "/t:A B"]

    code, seen, _ = _run(tmp_path, fake, "rdp", arguments=arguments)

    assert code == 0
    _in_order(seen, "[/v:example.invalid]", "[/port:3389]", "[/u:CORP\\me]", "[/t:A B]")


# A certificate with the word Password: in it, in the middle of a line and at the end of one,
# where the output stops for 0.4 s, with echo on as FreeRDP's terminal has it until FreeRDP
# reads the password. The question about the certificate and the one about the domain are
# read with echo on too.
RDP_CERTIFICATE_WITH_WORDS = (
    r"""
printf "Certificate details for example.invalid:3389 (RDP-Server):\r\n"
printf "\tCommon Name: example.invalid\r\n"
printf "\tIssuer: CN = Password: Reset Authority\r\n"
printf "\tSubject: CN = example.invalid, OU = Password: "
sleep 0.4
printf "\r\n\tThumbprint:  GCM:TEST:THUMBPRINT\r\n"
printf "Do you trust the above certificate? (Y/T/N) "
read answer
printf "\r\nDomain:          "
read domain
stty -echo
printf "\r\n\r\nPassword:        "
read pw
stty echo
printf "\r\nconnected (answer %s, domain [%s], password %s)\r\n" "$answer" "$domain" """
    + RIGHT
    + "\nexit 0\n"
)


def test_an_rdp_certificate_with_the_word_password_in_it_is_shown_and_the_password_is_typed_once(
    tmp_path: Path,
) -> None:
    """A certificate with the word Password: in it, in the middle of a line and at the end of
    one, is shown as it is, and so are the question about the certificate and the one about
    the domain. The password is typed once, where FreeRDP asks for it with what is typed
    hidden (#677)."""
    code, seen, _ = _run(
        tmp_path,
        RDP_CERTIFICATE_WITH_WORDS,
        "rdp",
        answers=[(RDP_QUESTION, b"Y\r")],
        seconds=10,
    )

    assert code == 0, seen
    assert "connected (answer Y, domain [], password right)" in seen, seen
    assert PASSWORD not in seen


# -- values of the host's that begin with a dash (#678) ------------------------


@pytest.mark.parametrize("connection", ["ssh", "telnet", "rdp"])
def test_a_value_that_begins_with_a_dash_is_typed(tmp_path: Path, connection: str) -> None:
    """A stored password such as -made-up-pw and a Telnet user name such as -me are typed as
    they are: a value that begins with a dash stopped the script with `bad flag` (#678)."""
    question = "me@example.invalid's password: " if connection == "ssh" else "Password: "
    fake = (
        ('printf "login: "\nread user\n' if connection == "telnet" else "")
        + _ssh_asks(question)
        + 'printf "\\r\\nuser [%s] password %s\\r\\n" "$user" '
        + '"$([ "$pw" = -made-up-pw ] && echo right || echo wrong)"\nexit 0\n'
    )
    arguments = ["-l", "-me", "example.invalid", "23"] if connection == "telnet" else None

    code, seen, _ = _run(
        tmp_path,
        fake,
        connection,
        seconds=10,
        env={"GCM_PASSWORD": "-made-up-pw"},
        arguments=arguments,
    )

    assert "bad flag" not in seen, seen
    assert code == 0, seen
    assert "password right" in seen, seen
    if connection == "telnet":
        assert "user [-me]" in seen, seen


# -- a real ssh and a real sshd (#677) ---------------------------------------------

SSHD = shutil.which(
    "sshd", path=os.pathsep.join([os.environ.get("PATH", ""), "/usr/sbin", "/sbin"])
)
SSH = shutil.which("ssh")
SSH_KEYGEN = shutil.which("ssh-keygen")
needs_sshd = pytest.mark.skipif(
    not (SSHD and SSH and SSH_KEYGEN), reason="needs ssh, ssh-keygen and sshd"
)


class Server(NamedTuple):
    port: int
    log: Path
    ssh: str  # the text of a fake ssh that runs the installed one, told to read the test's own file


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


@pytest.fixture
def start_sshd(tmp_path: Path) -> Iterator[Callable[..., Server]]:
    """sshd as this user on 127.0.0.1, and an ssh that reads a configuration of the test's
    only: measured, ssh -F still reads the default keys in ~/.ssh unless it is given an
    IdentityFile and told IdentitiesOnly. The server's command greets, waits 1.5 s, and says
    what was typed meanwhile. An sshd that is not root's checks no password, and logs each as
    failed. `banner` is what sshd shows before the login, and `key` the one ssh offers: `good`
    is accepted, `other` is not."""
    servers: list[subprocess.Popen[bytes]] = []

    def start(greeting: str, banner: str | None = None, key: str = "good") -> Server:
        root = tmp_path / "sshd"
        root.mkdir(mode=0o700)
        for name in ("hostkey", "good", "other"):
            subprocess.run(
                ["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(root / name)], check=True
            )
        shutil.copy(root / "good.pub", root / "authorized_keys")
        (root / "greeting.txt").write_text(greeting + "\n")
        greeter = root / "greeter.sh"
        greeter.write_text(
            f"#!/bin/sh\ncat {root}/greeting.txt\n"
            "typed=$(timeout 1.5 dd bs=64 count=1 2>/dev/null)\n"
            "printf 'the remote command read: [%s]\\n' \"$typed\"\n"
        )
        greeter.chmod(0o755)
        banner_line = ""
        if banner is not None:
            (root / "banner.txt").write_text(banner)
            banner_line = f"Banner {root}/banner.txt\n"
        (root / "ssh_config").write_text(
            f"Host *\n  UserKnownHostsFile {root}/known_hosts\n  GlobalKnownHostsFile /dev/null\n"
            f"  StrictHostKeyChecking no\n  IdentitiesOnly yes\n  IdentityAgent none\n"
            f"  IdentityFile {root}/{key}\n  NumberOfPasswordPrompts 1\n"
        )
        log = root / "sshd.log"
        # Another worker can take the port between its choosing and sshd binding it.
        for _attempt in range(5):
            port = _free_port()
            (root / "sshd_config").write_text(
                f"Port {port}\nListenAddress 127.0.0.1\nHostKey {root}/hostkey\n"
                f"PidFile {root}/sshd.pid\nAuthorizedKeysFile {root}/authorized_keys\n"
                "UsePAM no\nStrictModes no\nPasswordAuthentication yes\n"
                f"KbdInteractiveAuthentication no\nForceCommand {greeter}\n{banner_line}"
            )
            with log.open("w") as out:
                server = subprocess.Popen(
                    [str(SSHD), "-D", "-e", "-f", str(root / "sshd_config")],
                    stdout=out,
                    stderr=subprocess.STDOUT,
                )
            servers.append(server)
            deadline = time.monotonic() + 10
            while server.poll() is None and time.monotonic() < deadline:
                try:
                    socket.create_connection(("127.0.0.1", port), 1).close()
                    break
                except OSError:
                    time.sleep(0.05)
            if server.poll() is None:
                break
        else:
            pytest.fail(f"sshd did not start: {log.read_text()}")
        return Server(port, log, f'exec {SSH} -F {root}/ssh_config "$@"\n')

    yield start
    for server in servers:
        if server.poll() is None:
            server.terminate()
        server.wait(timeout=10)


@needs_sshd
@pytest.mark.parametrize(
    "greeting",
    [
        "Last login: Tue Dec 22 18:30:01 2026 from 192.0.2.5",
        "Reminder, your password: expires in 3 days",
    ],
    ids=["Last login", "a password mentioned"],
)
def test_a_real_ssh_session_is_typed_nothing(
    tmp_path: Path, start_sshd: Callable[..., Server], greeting: str
) -> None:
    """A real ssh logs in with a key, and the server's command greets with `Last login:` or
    with a line that has the word password in it, then reads what was typed. The greeting is
    shown and the command reads nothing. -T is among the host's arguments, as a host can
    have it: an sshd that is not root's cannot give a login a terminal (#677)."""
    server = start_sshd(greeting)
    user = pwd.getpwuid(os.getuid()).pw_name
    arguments = ["-l", user, "-p", str(server.port), "-T", "127.0.0.1"]

    code, seen, _ = _run(tmp_path, server.ssh, arguments=arguments, seconds=30)

    assert code == 0, seen
    assert greeting in seen, seen
    assert "the remote command read: []" in seen, seen


@needs_sshd
def test_a_real_ssh_gets_the_password_once_at_its_question(
    tmp_path: Path, start_sshd: Callable[..., Server]
) -> None:
    """sshd shows a banner with the word password in it and no newline at its end, so ssh's
    question follows it on the same line. The key ssh offers is not accepted, so ssh asks:
    the password is typed once, at the question, and sshd's log has one failed attempt. The
    banner is shown, and the password is not."""
    banner = "Authorised use only. Forgotten your password: call the helpdesk."
    server = start_sshd("unused", banner=banner, key="other")
    user = pwd.getpwuid(os.getuid()).pw_name
    arguments = ["-l", user, "-p", str(server.port), "127.0.0.1"]

    code, seen, _ = _run(tmp_path, server.ssh, arguments=arguments, seconds=30)

    assert code == 255, seen
    assert banner in seen, seen
    assert PASSWORD not in seen
    assert server.log.read_text().count("Failed password for") == 1, server.log.read_text()

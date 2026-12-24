"""`tools/start_installed.sh`, which runs on each package CI installs, run against fakes (#563).

The script starts GCM as a package installed it, and fails unless GCM's main window shows, a shell
runs in its console, and GCM then stays up having printed no traceback and no complaint of GTK's.
No real GCM, GTK or X server is part of these tests. The program the script is given is a fake
that does the steps a test names, and the script's PATH holds a fake `xwininfo`, a fake `getent`
whose passwd entry has a login shell that is a link to bash, a `readlink` that notes what the
script found, and links to the few programs the script uses, so that nothing else of the machine,
a desktop least of all, can be reached.

The fakes wait on each other through files in one folder, never on a time, so that a crowded CPU
changes how long a test takes and never what it finds:

- The fake GCM does what it prints first, and then, before any other step, writes `started`.
  `xwininfo` answers only once that file is there, so what the script says GCM printed does not
  depend on which of the two is faster.
- `xwininfo` decides whether the window is there, and only then writes its arguments to
  `xwininfo-args`. A `window` step shows it once that file exists, so the script has asked once
  and found none: a script that gives up at its first look fails each such test. A window that
  is there from the start, as `window-now` makes it, is for a test with a limit of 1 second,
  which a second look could miss on a slow CPU.
- `xwininfo` writes `seen` when it describes a window, and a step that is to follow the
  script's sight of it waits for that file.
- The script finds the console by asking where a child's standard input leads. The `readlink`
  it is given is the real one, and writes `console-seen` when the answer is a terminal: what the
  script concludes is then settled, so a step that waits for this file acts while the script is
  staying up, and never before it has seen the console.
- The one place the script waits a tenth of a second is where it gives a GCM that is printing a
  traceback the time to end. A test of that asks for a `sleep` that writes down what it is asked,
  and the fake GCM prints the rest of the traceback once it has seen the tenth.
- A fake with nothing left to do stays up until its parent, the script, is gone, so that a test
  that times out leaves nothing running.

A test that must fail by the script's own time limit gives a limit of 1 second, which can only end
it sooner. Those that pass give 30 seconds, and a stay of 0 or 1 second. One that waits for the
script to find something during the stay gives it 30, as what it finds ends the stay.

The script is run by its path, as CI runs it, in a session of its own, and with a TMPDIR of the
test's own, so that a test sees whether the script removed the folder it made. Nothing here
imports `gnome_connection_manager`: tests/test_mutmut_config.py fails on a test file that does
and is not selected for the mutation run.
"""

from __future__ import annotations

import configparser
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import textwrap
import time
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple
from xml.etree import ElementTree

import pytest

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "start_installed.sh"
GLADE = ROOT / "data" / "ui" / "gnome-connection-manager.glade"
STORE = ROOT / "src" / "gnome_connection_manager" / "utils" / "store.py"
CONFIGPATHS = ROOT / "src" / "gnome_connection_manager" / "utils" / "configpaths.py"

# Where the programs the script uses are looked for, whatever the PATH of the run says: a
# developer's PATH may begin with a wrapper of some program's.
SYSTEM_PATH = "/usr/bin:/bin"
# The programs of the system the script runs, and nothing else is on the PATH it is given.
USED_BY_THE_SCRIPT = (
    "cat",
    "cut",
    "env",
    "grep",
    "id",
    "mkdir",
    "mktemp",
    "rm",
    "sleep",
    "timeout",
)

TITLE = "Gnome Connection Manager"
# The two lines a good start prints, which fail nothing: GCM's own, and the image loaders' that
# newer releases have, which cannot make their sandbox in a container.
GOOD_START_LINE = "System doesn't support transparency"
GLYCIN_LINE = "WARNING: Glycin running without sandbox."
TRACEBACK = textwrap.dedent(
    """\
    Traceback (most recent call last):
      File "/usr/lib/python3/dist-packages/gnome_connection_manager/app.py", line 3512, in __init__
        super().__init__(path, root, domain, application=application)
    FileNotFoundError: [Errno 2] No such file or directory: '/usr/share/gnome-connection-manager/ui/icon.png'
    """
)
TRACEBACK_LAST_LINE = TRACEBACK.splitlines()[-1]

# What GLib's log handler and PyGObject print, each in the form its source prints it. The first
# four are GTK's and GLib's libraries naming themselves before a hyphen, and the next is the
# default domain's, which names none.
COMPLAINTS = {
    "warning": "(gnome-connection-manager:4242): Gtk-WARNING **: 10:11:12.345: "
    "Could not load image 'icon.png': Failed to open file",
    "critical": "(gnome-connection-manager:4242): GLib-GObject-CRITICAL **: 10:11:12.345: "
    "g_object_set_data: assertion 'G_IS_OBJECT (object)' failed",
    "error": "(gnome-connection-manager:4242): Gdk-ERROR **: 10:11:12.345: "
    "The program received an X Window System error",
    "default-domain": "(gnome-connection-manager:4242): WARNING **: 10:11:12.345: "
    "Unable to connect to the session bus",
    "pygobject": "/usr/lib/python3/dist-packages/gnome_connection_manager/app.py:3512: Warning: "
    "g_object_set_property: object class 'GtkWindow' has no property named 'icon-nme'",
}

# Where the script is in its waits when it finds something, as its messages say it.
BEFORE_WINDOW = "before its window showed"
BEFORE_CONSOLE = "before its console ran a shell"
AFTER_CONSOLE = "after its window showed"

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="runs a bash script with fake executables, and signals a process",
)

# One step of a fake GCM: what it does, and what to do it with.
Step = tuple[str, ...]


def say(text: str) -> Step:
    """Prints a line. Everything it prints before its first other step is there before the
    script's first look."""
    return ("print", text)


# The steps of a fake GCM. It writes `started` before the first step that is not a print or a
# window that is there from the start, which is what lets `xwininfo` answer.
SAY_THE_TRACEBACK: Step = ("print-file", "traceback")
WINDOW: Step = ("window", "IsViewable")  # shown once the script has asked and found none
WINDOW_NOW: Step = ("window-now", "IsViewable")  # there before the script's first look
UNMAPPED_WINDOW_NOW: Step = ("window-now", "IsUnMapped")
SEEN: Step = ("wait", "seen")  # the script has been shown the window
CONSOLE_SEEN: Step = ("wait", "console-seen")  # and the console, a shell on a terminal
SHELL: Step = ("shell",)  # the login shell, on a terminal of its own
SHELL_ON_A_PIPE: Step = ("shell-on-a-pipe",)  # the login shell, its input a pipe
OTHER_PROGRAM_ON_A_TERMINAL: Step = ("other-program-on-a-terminal",)
END_THE_SHELL: Step = ("end-shell",)
STAY: Step = ("stay",)  # until the script is gone
IGNORE_TERM: Step = ("ignore-term",)
SAY_THE_REST_OF_THE_TRACEBACK: Step = ("print-file", "traceback-rest")


def wait_for_a_sleep_of(seconds: str) -> Step:
    """Waits until the script has asked for a sleep of that many seconds (run_script with
    `note_sleeps`)."""
    return ("wait-for-a-sleep", seconds)


def end_with(status: int) -> Step:
    return ("exit", str(status))


# The program the script is given. It is Python for its console: the shell must be a child of
# the process the script started, with a terminal for its input, and `pty.fork` makes one. The
# shell is bash, the program the passwd entry of the fake `getent` links to, started with no
# start-up file and no history; its HOME is the script's scratch one in any case.
FAKE_GCM = r'''
"""Stands in for /usr/bin/gnome-connection-manager: it does the steps of FAKE_STEPS, in order."""
import json
import os
import pty
import signal
import subprocess
import sys
import time

control: str = os.environ["FAKE_DIR"]
shell: str = os.environ["FAKE_SHELL"]
parent: int = os.getppid()
masters: list[int] = []  # a console ends with its master, so these stay open as long as this does
console: int = 0


def path(name: str) -> str:
    return os.path.join(control, name)


def touch(name: str) -> None:
    open(path(name), "w").close()


def record(name: str, text: str) -> None:
    with open(path(name), "a") as out:
        out.write(text + "\n")


def parent_is_up() -> bool:
    return os.getppid() == parent


def wait_for(name: str) -> None:
    while not os.path.exists(path(name)):
        if not parent_is_up():
            sys.exit(1)
        time.sleep(0.05)


def sleeps() -> list[str]:
    try:
        with open(path("sleeps")) as noted:
            return noted.read().split("\n")
    except OSError:
        return []


def show(state: str) -> None:
    with open(path("window.new"), "w") as out:
        out.write("  Map State: %s\n" % state)
    os.replace(path("window.new"), path("window"))


def on_a_terminal(program: str, *arguments: str) -> int:
    pid, master = pty.fork()
    if pid == 0:
        try:
            environment = dict(os.environ, HISTFILE="/dev/null")
            os.execve(program, [os.path.basename(program), *arguments], environment)
        finally:
            os._exit(127)
    masters.append(master)
    record("children", str(pid))
    return pid


record("pid", str(os.getpid()))
record("cwd", os.getcwd())
with open(path("env"), "w") as out:
    for name, value in os.environ.items():
        out.write("%s=%s\n" % (name, value))
try:
    with open(os.path.join(os.environ["HOME"], ".config", "gcm", "gcm.conf")) as conf:
        with open(path("gcm.conf"), "w") as copy:
            copy.write(conf.read())
except OSError:
    pass

for verb, *rest in json.loads(os.environ["FAKE_STEPS"]):
    argument = rest[0] if rest else ""
    if verb not in ("print", "print-file", "window-now"):
        touch("started")
    if verb == "print":
        print(argument, flush=True)
    elif verb == "print-file":
        with open(path(argument)) as source:
            sys.stdout.write(source.read())
        sys.stdout.flush()
    elif verb == "window-now":
        show(argument)
    elif verb == "window":
        wait_for("xwininfo-args")
        show(argument)
    elif verb == "wait":
        wait_for(argument)
    elif verb == "shell":
        console = on_a_terminal(shell, "--norc", "--noprofile")
    elif verb == "shell-on-a-pipe":
        child = subprocess.Popen(
            [shell, "--norc", "--noprofile"],
            stdin=subprocess.PIPE,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        record("children", str(child.pid))
    elif verb == "other-program-on-a-terminal":
        on_a_terminal(sys.executable, "-IS", "-c", "import time; time.sleep(600)")
    elif verb == "end-shell":
        os.kill(console, signal.SIGKILL)
        os.waitpid(console, 0)
    elif verb == "exit":
        sys.exit(int(argument))
    elif verb == "wait-for-a-sleep":
        while argument not in sleeps():
            if not parent_is_up():
                sys.exit(1)
            time.sleep(0.05)
    elif verb == "ignore-term":
        signal.signal(signal.SIGTERM, lambda *_: touch("term"))
    elif verb == "stay":
        while parent_is_up():
            time.sleep(0.05)
    else:
        raise SystemExit("no step called " + verb)
'''

# `xwininfo -name TITLE`: it describes the window there is, and exits 1 with a message where
# there is none, as the real one does (xwininfo 1.1.6). It describes an unmapped window too.
FAKE_XWININFO = textwrap.dedent(
    r"""
    #!/bin/bash
    # It answers once the fake GCM has started and printed its first lines, so that what the
    # script says GCM printed does not depend on which of the two is the faster. Bounded: 10 s.
    for ((i = 0; i < 200; i++)); do [[ -e $FAKE_DIR/started ]] && break; sleep 0.05; done
    found=
    [[ -s $FAKE_DIR/window ]] && found=1
    printf '%s\n' "$@" >> "$FAKE_DIR/xwininfo-args"
    if [[ -n $found ]]; then
        printf 'xwininfo: Window id: 0x400003 "%s"\n\n' "$2"
        cat "$FAKE_DIR/window"
        : > "$FAKE_DIR/seen"
        exit 0
    fi
    echo "xwininfo: error: No window with name \"$2\" exists!" >&2
    exit 1
    """
).lstrip()

# `getent passwd UID`: the entry of a person whose login shell is a link to bash, so that the
# script has to follow the link to find the program its console runs.
FAKE_GETENT = textwrap.dedent(
    r"""
    #!/bin/bash
    [[ $1 == passwd ]] || exit 2
    printf 'person:x:%s:%s:A person:/home/person:%s\n' "$2" "$2" "$FAKE_LOGIN_SHELL"
    """
).lstrip()

# readlink as it is, and a note when it has been asked where a child's standard input leads and
# the answer is a terminal. The script's `console_runs` is then settled: it reads this answer
# last, and the note is written before it is given.
FAKE_READLINK = textwrap.dedent(
    r"""
    #!/bin/bash
    answer=$("$FAKE_REAL_READLINK" "$@") || exit
    printf '%s\n' "$answer"
    case "$*:$answer" in
        /proc/*/fd/0:/dev/pts/*) : > "$FAKE_DIR/console-seen" ;;
    esac
    """
).lstrip()


# sleep as it is, and a note of what it was asked to sleep for. The script asks for a tenth of a
# second in one place only, where it gives a GCM that is printing a traceback the time to end.
FAKE_SLEEP = textwrap.dedent(
    r"""
    #!/bin/bash
    printf '%s\n' "$*" >> "$FAKE_DIR/sleeps"
    exec "$FAKE_REAL_SLEEP" "$@"
    """
).lstrip()


class Run(NamedTuple):
    code: int
    stdout: str
    stderr: str
    control: Path  # the folder the fakes talk through
    scratch: Path  # the TMPDIR: where the script made its folder of its own
    shell: Path  # the program the script is to find as the login shell, links followed

    @property
    def output(self) -> str:
        """What the script printed, both streams."""
        return self.stdout + self.stderr

    def pids(self) -> list[int]:
        return recorded_pids(self.control)


def recorded_pids(control: Path) -> list[int]:
    """The fake GCM, and every child it started, as it wrote them down."""
    found: list[int] = []
    for name in ("pid", "children"):
        file = control / name
        if file.exists():
            found += [int(line) for line in file.read_text(encoding="utf-8").split()]
    return found


def _fake(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


def _python_fake(path: Path, source: str) -> Path:
    """A fake written in Python, run by the interpreter of this test, as isolated as it goes.

    Its file is bash that execs the interpreter, so that a path with a space in it, which a
    shebang cannot hold, does no harm; the program keeps the process of the one that was run.
    """
    program = path.with_name(path.name + ".py")
    program.write_text(source, encoding="utf-8")
    return _fake(
        path, f"#!/bin/bash\nexec {shlex.quote(sys.executable)} -IS {shlex.quote(str(program))}\n"
    )


def system_program(name: str) -> str:
    found = shutil.which(name, path=SYSTEM_PATH)
    assert found, f"this machine has no {name} in {SYSTEM_PATH}"
    return found


def process_is_gone(pid: int) -> bool:
    """Whether the process has ended. A zombie has: only its parent is left to reap it, and one
    whose parent is gone waits for init, which may be a while."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except (FileNotFoundError, ProcessLookupError):
        return True
    # The state follows the name in parentheses, which may hold a parenthesis.
    return stat.rpartition(")")[2].split()[0] in {"Z", "X"}


def is_of_the_run(pid: int, control: Path) -> bool:
    """Whether the process is running and was started by the run whose folder this is: its
    environment has the folder. A pid written down may be another process's by now."""
    try:
        environment = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
    except OSError:
        return False
    return f"FAKE_DIR={control}".encode() in environment and not process_is_gone(pid)


def wait_until(condition: Callable[[], bool], seconds: float = 30.0) -> bool:
    """Waits for a state, and says whether it came. The bound only ends a test that has failed."""
    deadline = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > deadline:
            return False
        time.sleep(0.05)
    return True


def run_script(
    tmp_path: Path,
    steps: list[Step],
    *,
    window: int | str | None = 30,
    stay: int | str | None = 0,
    program: bool = True,
    with_xwininfo: bool = True,
    note_sleeps: bool = False,
    env: dict[str, str] | None = None,
    timeout: int = 60,
) -> Run:
    """Run the script on a fake GCM that does `steps`, and say what happened.

    A `window` or a `stay` that is None is left out of the arguments, and so is the program
    where `program` is False. Without `with_xwininfo`, the PATH has no xwininfo at all. With
    `note_sleeps`, its sleep notes what it is asked for in `sleeps`.
    """
    control = tmp_path / "control"
    scratch = tmp_path / "scratch"
    bin_dir = tmp_path / "bin"
    for folder in (control, scratch, bin_dir):
        folder.mkdir()
    (control / "traceback").write_text(TRACEBACK, encoding="utf-8")
    rest = "".join(TRACEBACK.splitlines(keepends=True)[1:])
    (control / "traceback-rest").write_text(rest, encoding="utf-8")
    for name in USED_BY_THE_SCRIPT:
        if not (note_sleeps and name == "sleep"):
            (bin_dir / name).symlink_to(system_program(name))
    if note_sleeps:
        _fake(bin_dir / "sleep", FAKE_SLEEP)
    _fake(bin_dir / "readlink", FAKE_READLINK)
    _fake(bin_dir / "getent", FAKE_GETENT)
    if with_xwininfo:
        _fake(bin_dir / "xwininfo", FAKE_XWININFO)
    gcm = _python_fake(tmp_path / "fake-gcm", FAKE_GCM)
    shell = Path(system_program("bash")).resolve()
    login_shell = tmp_path / "login-shell"
    login_shell.symlink_to(shell)
    home = tmp_path / "home"
    home.mkdir()
    environment = {
        "PATH": str(bin_dir),
        "HOME": str(home),
        "TMPDIR": str(scratch),
        "DISPLAY": ":99",
        "FAKE_DIR": str(control),
        "FAKE_STEPS": json.dumps(steps),
        "FAKE_SHELL": str(shell),
        "FAKE_LOGIN_SHELL": str(login_shell),
        "FAKE_REAL_READLINK": system_program("readlink"),
        "FAKE_REAL_SLEEP": system_program("sleep"),
        **(env or {}),
    }
    arguments: list[str] = []
    if program:
        arguments.append(str(gcm))
        for value in (window, stay):
            if value is None:
                break
            arguments.append(str(value))
    process = subprocess.Popen(
        [str(SCRIPT), *arguments],
        env=environment,
        cwd=ROOT,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        pytest.fail(f"the script was still running after {timeout} s")
    return Run(process.returncode, stdout, stderr, control, scratch, shell)


@pytest.fixture(autouse=True)
def _no_process_is_left(tmp_path: Path) -> Iterator[None]:
    """Ends what a test's run left behind, a failing test's or a mutant's, after the test."""
    yield
    control = tmp_path / "control"
    for pid in recorded_pids(control):
        if is_of_the_run(pid, control):
            os.kill(pid, signal.SIGKILL)


def assert_nothing_left(run: Run) -> None:
    """The script's own folder is removed, and neither GCM nor what it started is running."""
    assert list(run.scratch.iterdir()) == [], "the script left its scratch folder behind"
    for pid in run.pids():
        assert wait_until(partial(process_is_gone, pid)), f"the script left process {pid} running"


def main_window_title() -> str:
    """The title the glade file gives wMain."""
    for element in ElementTree.parse(GLADE).iter("object"):
        if element.get("id") == "wMain":
            for prop in element.findall("property"):
                if prop.get("name") == "title":
                    return prop.text or ""
    raise AssertionError("the glade file gives wMain no title")


def seen_environment(run: Run) -> dict[str, str]:
    """The environment the fake GCM was started with."""
    seen: dict[str, str] = {}
    for line in (run.control / "env").read_text(encoding="utf-8").splitlines():
        name, equals, value = line.partition("=")
        if equals:
            seen[name] = value
    return seen


def at(phase: str, *happening: Step) -> list[Step]:
    """The steps of a GCM that does `happening` where `phase` says, and otherwise starts well.

    Only what is `happening` can fail it: it goes on to show its window and run a shell, and
    stays up. Before the window it prints before the script's first look, which finds no window
    as the window is shown only after it, and so checks. Before the console it happens once the
    script has seen the window and no shell has been started, which none ever is. After the
    console it happens once the script has found the shell, so the script is staying up.
    """
    if phase == BEFORE_WINDOW:
        return [*happening, WINDOW, SHELL, STAY]
    if phase == BEFORE_CONSOLE:
        return [WINDOW, SEEN, *happening, STAY]
    return [WINDOW, SHELL, CONSOLE_SEEN, *happening, STAY]


# What the script does the stay for: a test that waits for a failure to end the stay gives 30, as
# the failure ends it sooner.
LONG_STAY = 30


# Where a test has the fake GCM do what it is about, and the stay that gives the script the time
# to find it there.
PHASES = pytest.mark.parametrize(
    ("phase", "stay"),
    [
        pytest.param(BEFORE_WINDOW, 0, id="before-the-window"),
        pytest.param(BEFORE_CONSOLE, 0, id="before-the-console"),
        pytest.param(AFTER_CONSOLE, LONG_STAY, id="after-the-console"),
    ],
)


def test_git_tracks_the_script_as_executable() -> None:
    """CI runs it by its path, so a mode of 100644 in git fails there and nowhere before."""
    listing = subprocess.run(
        ["git", "ls-files", "-s", "--", "tools/start_installed.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    assert listing.startswith("100755 "), f"git has the script as {listing!r}: git add it, 0755"


# -- a start that passes ---------------------------------------------------------------------


def test_a_gcm_that_shows_its_window_and_a_shell_and_stays_up_passes(tmp_path: Path) -> None:
    # The two lines a good start prints fail nothing, and they are shown on success, as
    # what GCM printed.
    run = run_script(
        tmp_path, [say(GOOD_START_LINE), say(GLYCIN_LINE), WINDOW, SHELL, STAY], stay=1
    )

    assert run.code == 0, run.output
    assert f'GCM\'s window "{TITLE}" showed after ' in run.stdout
    assert f"with {run.shell} in its console, and GCM stayed up for 1 s more." in run.stdout
    assert "--- what GCM printed:" in run.stdout
    assert GOOD_START_LINE in run.stdout
    assert GLYCIN_LINE in run.stdout
    assert_nothing_left(run)


def test_a_gcm_that_printed_nothing_says_so_on_success(tmp_path: Path) -> None:
    run = run_script(tmp_path, [WINDOW, SHELL, STAY])

    assert run.code == 0, run.output
    assert "--- GCM printed nothing." in run.stdout
    assert "--- what GCM printed:" not in run.stdout
    assert_nothing_left(run)


def test_it_asks_for_a_window_and_a_stay_of_its_own_when_given_none(tmp_path: Path) -> None:
    """CI gives it the program alone: the stay is then 3 seconds, and it says so."""
    run = run_script(tmp_path, [WINDOW, SHELL, STAY], window=None, stay=None)

    assert run.code == 0, run.output
    assert "GCM stayed up for 3 s more." in run.stdout
    assert_nothing_left(run)


def test_gcm_gets_a_scratch_home_and_nothing_of_the_checkout(tmp_path: Path) -> None:
    run = run_script(
        tmp_path,
        [WINDOW, SHELL, STAY],
        env={
            "XDG_CONFIG_HOME": str(tmp_path / "xdg"),
            "WAYLAND_DISPLAY": "wayland-99",
            "GCM_DATA_DIR": str(tmp_path / "data"),
            "PYTHONPATH": str(ROOT / "src"),
            "LANGUAGE": "es",
            "GDK_BACKEND": "wayland",
            "LC_ALL": "POSIX",
            "SHELL": "/bin/not-the-shell-of-the-passwd-entry",
        },
    )

    assert run.code == 0, run.output
    seen = seen_environment(run)
    cwd = Path((run.control / "cwd").read_text(encoding="utf-8").strip())
    assert cwd.parent == run.scratch, "GCM did not start in the folder the script made"
    assert cwd != ROOT
    assert seen["HOME"] == str(cwd / "home")
    assert seen["DISPLAY"] == ":99", "the display of xvfb-run is GCM's"
    assert seen["GDK_BACKEND"] == "x11"
    assert seen["LC_ALL"] == "C.UTF-8"
    assert seen["PYTHONUNBUFFERED"] == "1"
    for name in (
        "XDG_CONFIG_HOME",
        "WAYLAND_DISPLAY",
        "GCM_DATA_DIR",
        "PYTHONPATH",
        "LANGUAGE",
        "SHELL",
    ):
        assert name not in seen, f"GCM was given {name}={seen[name]}"
    assert_nothing_left(run)


def test_its_gcm_conf_turns_the_update_check_off(tmp_path: Path) -> None:
    run = run_script(tmp_path, [WINDOW, SHELL, STAY])

    conf = configparser.RawConfigParser()
    assert conf.read(run.control / "gcm.conf", encoding="utf-8"), "GCM found no gcm.conf in HOME"
    assert conf.getboolean("options", "check-updates") is False
    # The fake read it from $HOME/.config/gcm, which is where GCM looks with no XDG_CONFIG_HOME
    # and no ~/.gcm, and [options] check-updates is the setting that turns the check off.
    paths = CONFIGPATHS.read_text(encoding="utf-8")
    assert 'XDG_DIR_NAME = "gcm"' in paths
    assert 'XDG_CONFIG_HOME_DEFAULT = ".config"' in paths
    store = STORE.read_text(encoding="utf-8")
    assert re.search(r'\(\s*"CHECK_UPDATES",\s*"options",\s*"check-updates",\s*bool,?\s*\)', store)


def test_the_title_is_the_main_windows(tmp_path: Path) -> None:
    run = run_script(tmp_path, [WINDOW, SHELL, STAY])

    assert run.code == 0, run.output
    asked = (run.control / "xwininfo-args").read_text(encoding="utf-8").splitlines()
    assert asked[0::2] == ["-name"] * (len(asked) // 2), asked
    assert set(asked[1::2]) == {main_window_title()}, asked
    assert main_window_title() == TITLE


# -- what it finds in what GCM printed -------------------------------------------------------


@PHASES
def test_a_traceback_fails_wherever_it_is_printed(tmp_path: Path, phase: str, stay: int) -> None:
    run = run_script(tmp_path, at(phase, SAY_THE_TRACEBACK), stay=stay)

    assert run.code == 1
    assert f"GCM printed a traceback {phase}." in run.stderr
    assert TRACEBACK_LAST_LINE in run.stderr
    assert_nothing_left(run)


def test_a_traceback_fails_though_gcm_exits_0(tmp_path: Path) -> None:
    """A package without its glade file did exactly this, measured: a traceback, and status 0."""
    run = run_script(tmp_path, [SAY_THE_TRACEBACK, end_with(0)])

    assert run.code == 1
    assert f"GCM printed a traceback {BEFORE_WINDOW}." in run.stderr
    assert "ended by itself" not in run.output
    assert TRACEBACK_LAST_LINE in run.stderr
    assert_nothing_left(run)


@pytest.mark.parametrize("complaint", list(COMPLAINTS.values()), ids=list(COMPLAINTS))
@PHASES
def test_a_complaint_of_gtk_or_glib_fails_wherever_it_is_printed(
    tmp_path: Path, phase: str, stay: int, complaint: str
) -> None:
    run = run_script(tmp_path, at(phase, say(complaint)), stay=stay)

    assert run.code == 1
    assert f"GTK or GLib complained {phase}." in run.stderr
    assert complaint in run.stderr, "what GCM printed was not shown"
    assert_nothing_left(run)


def test_a_traceback_is_shown_whole_though_gcm_is_still_printing_it(tmp_path: Path) -> None:
    """A traceback is written line by line, and GCM may be at it still when the script finds
    its first line: it gives GCM a tenth of a second at a time to end, and shows all of it. The
    rest is printed once the script has asked for the first of those, and GCM ends after it."""
    steps = [
        say(TRACEBACK.splitlines()[0]),
        wait_for_a_sleep_of("0.1"),
        SAY_THE_REST_OF_THE_TRACEBACK,
        end_with(1),
    ]
    run = run_script(tmp_path, steps, note_sleeps=True)

    assert run.code == 1
    assert f"GCM printed a traceback {BEFORE_WINDOW}." in run.stderr
    assert TRACEBACK_LAST_LINE in run.stderr, "the traceback was cut short"
    assert_nothing_left(run)


def test_a_complaint_is_the_reason_where_gcm_exits_after_it(tmp_path: Path) -> None:
    """Told after what GCM printed, which is the cause where there is one."""
    complaint = COMPLAINTS["warning"]
    run = run_script(tmp_path, [say(complaint), end_with(1)])

    assert run.code == 1
    assert f"GTK or GLib complained {BEFORE_WINDOW}." in run.stderr
    assert "ended by itself" not in run.output
    assert_nothing_left(run)


GOOD_LINES = [say(GOOD_START_LINE), say(GLYCIN_LINE)]


@pytest.mark.parametrize(
    "steps",
    [
        pytest.param([*GOOD_LINES, WINDOW, SHELL, STAY], id="before-the-window"),
        pytest.param([WINDOW, SEEN, *GOOD_LINES, SHELL, STAY], id="before-the-console"),
        pytest.param([WINDOW, SHELL, CONSOLE_SEEN, *GOOD_LINES, STAY], id="after-the-console"),
    ],
)
def test_the_two_lines_of_a_good_start_fail_nothing_wherever_they_are_printed(
    tmp_path: Path, steps: list[Step]
) -> None:
    """Each is in the log at a check of the script's, and neither is a complaint."""
    run = run_script(tmp_path, steps, stay=1)

    assert run.code == 0, run.output
    assert_nothing_left(run)


# -- GCM ending ------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [0, 3])
def test_gcm_ending_before_its_window_fails(tmp_path: Path, status: int) -> None:
    run = run_script(tmp_path, [say(GOOD_START_LINE), end_with(status)])

    assert run.code == 1
    assert f"GCM ended by itself {BEFORE_WINDOW}, with status {status}." in run.stderr
    assert GOOD_START_LINE in run.stderr, "what GCM printed was not shown"
    assert not (run.control / "window").exists()
    assert_nothing_left(run)


def test_gcm_ending_before_its_console_fails(tmp_path: Path) -> None:
    run = run_script(tmp_path, [WINDOW, SEEN, end_with(0)])

    assert run.code == 1
    assert f"GCM ended by itself {BEFORE_CONSOLE}, with status 0." in run.stderr
    assert_nothing_left(run)


def test_gcm_ending_after_its_console_fails(tmp_path: Path) -> None:
    # It ends once the script has found the shell, with status 0. The stay is long because a
    # failure ends it sooner.
    run = run_script(tmp_path, at(AFTER_CONSOLE, end_with(0)), stay=LONG_STAY)

    assert run.code == 1
    assert f"GCM ended by itself {AFTER_CONSOLE}, with status 0." in run.stderr
    assert (run.control / "console-seen").exists()
    assert_nothing_left(run)


# -- the window ------------------------------------------------------------------------------


@pytest.mark.parametrize("quiet", [False, True], ids=["gcm-printed-a-line", "gcm-printed-nothing"])
def test_no_window_in_time_fails(tmp_path: Path, quiet: bool) -> None:
    steps = [STAY] if quiet else [say(GOOD_START_LINE), STAY]
    run = run_script(tmp_path, steps, window=1)

    assert run.code == 1
    assert f'no window titled "{TITLE}" showed in 1 s.' in run.stderr
    if quiet:
        assert "GCM printed nothing" in run.stderr
    else:
        assert GOOD_START_LINE in run.stderr, "what GCM printed was not shown"
    assert_nothing_left(run)


def test_a_window_that_is_not_mapped_does_not_count(tmp_path: Path) -> None:
    """GTK keeps a hidden 10x10 window that xwininfo describes, with status 0, as IsUnMapped."""
    run = run_script(tmp_path, [UNMAPPED_WINDOW_NOW, STAY], window=1)

    assert run.code == 1
    assert f'no window titled "{TITLE}" showed in 1 s.' in run.stderr
    assert (run.control / "seen").exists(), "xwininfo was never given the window to judge"
    assert_nothing_left(run)


# -- the console -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "console",
    [
        pytest.param([], id="no-child-at-all"),
        pytest.param([SHELL_ON_A_PIPE], id="the-shell-with-a-pipe-for-its-input"),
        pytest.param([OTHER_PROGRAM_ON_A_TERMINAL], id="another-program-on-a-terminal"),
    ],
)
def test_no_shell_on_a_terminal_in_time_fails(tmp_path: Path, console: list[Step]) -> None:
    """GCM has other children than its console: the image loaders of newer releases, whose input
    is a pipe. The window is there from the start, so that the limit of 1 second is the console's."""
    run = run_script(tmp_path, [WINDOW_NOW, *console, STAY], window=1)

    assert run.code == 1
    assert f"no {run.shell} ran in a console in 1 s." in run.stderr
    assert not (run.control / "console-seen").exists(), "the script took it for the console"
    assert_nothing_left(run)


def test_a_shell_that_ends_during_the_stay_fails(tmp_path: Path) -> None:
    """The script found it, so it is past the wait for the console, and only the end of the stay
    shows that it ended. GCM goes on running, so nothing else fails it."""
    run = run_script(tmp_path, at(AFTER_CONSOLE, END_THE_SHELL), stay=2)

    assert run.code == 1
    assert f"the {run.shell} in the console ended by itself." in run.stderr
    assert (run.control / "console-seen").exists()
    assert_nothing_left(run)


# -- stopping GCM ----------------------------------------------------------------------------


def test_a_gcm_that_ignores_sigterm_is_killed(tmp_path: Path) -> None:
    """The one test that takes about 3 seconds: the script waits that long for SIGTERM to work."""
    run = run_script(tmp_path, [IGNORE_TERM, WINDOW, SHELL, STAY], timeout=30)

    assert run.code == 0, run.output
    assert (run.control / "term").exists(), "GCM was not asked to end before it was killed"
    assert_nothing_left(run)


# -- what it asks of its caller --------------------------------------------------------------


def test_a_missing_xwininfo_is_named_at_once(tmp_path: Path) -> None:
    """Else every look at the window fails, and the script waits out its limit to say no window
    showed. A limit of 30 seconds would make that last 30 seconds, which a test would notice."""
    run = run_script(tmp_path, [WINDOW, SHELL, STAY], with_xwininfo=False)

    assert run.code == 1
    assert "start_installed.sh: xwininfo is not installed" in run.stderr
    assert not (run.control / "pid").exists(), "GCM was started all the same"
    assert_nothing_left(run)


@pytest.mark.parametrize(
    ("window", "stay", "program"),
    [
        pytest.param("soon", 0, True, id="a-window-limit-that-is-no-number"),
        pytest.param(30, "a-while", True, id="a-stay-that-is-no-number"),
        pytest.param(30, 0, False, id="no-program"),
    ],
)
def test_it_refuses_what_is_not_a_program_and_whole_seconds(
    tmp_path: Path, window: int | str, stay: int | str, program: bool
) -> None:
    run = run_script(tmp_path, [WINDOW, SHELL, STAY], window=window, stay=stay, program=program)

    assert run.code == 2
    assert "usage" in run.stderr
    assert not (run.control / "pid").exists(), "GCM was started all the same"
    assert_nothing_left(run)

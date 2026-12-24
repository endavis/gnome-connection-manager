"""`tests/scenario.py` (#631, #622): how a script that runs the real GTK is started and judged.

Each rule of `RunningScript.finish`, and each thing the helper does around it, is broken by a
script that fails it, and the same script passes where the test says what it does: `status=`,
`raises=` or `word=`. The scripts are plain Python, as none of the rules is about GTK. One
uses PyGObject's own signal handling, which is what the rule about tracebacks is for, and that
needs no display.

None of them waits for a time to pass: a test that has to see a script in a state waits for
what the script has written, and a script that never ends is given a second at most.

The last tests hold the other test files to the helper: `started_by_hand` finds a function that
starts a Python on a script of GTK's itself, and a new one fails
`test_every_gtk_script_goes_through_the_helper`.
"""

from __future__ import annotations

import ast
import os
import re
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests import scenario, xdisplay

if TYPE_CHECKING:
    from collections.abc import Iterator, Mapping

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the helper starts a session of its own, ends its group by killpg and reads /proc/mounts",
)

needs_xvfb = pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb")


def alive(pid: int) -> bool:
    """Whether `pid` is running. One that has ended and waits for its parent to collect it is not."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8")
    except FileNotFoundError:
        return False
    return stat.rpartition(")")[2].split()[0] != "Z"


def wait_for(running: scenario.RunningScript, text: str) -> None:
    """Until the script has written `text` to standard output: a state, never a time.

    It stops at once, saying what the script wrote, where the script has ended instead.
    """
    deadline = time.monotonic() + 60
    while text not in running.written()[0]:
        assert running.process.poll() is None, running.written()
        assert time.monotonic() < deadline, running.written()
        time.sleep(0.01)


# A traceback printed where PyGObject would print one for a signal handler, and the script goes on.
ZERO_DIVISION = "try:\n    1 / 0\nexcept ZeroDivisionError:\n    traceback.print_exc()\n"
KEY_ERROR = "try:\n    {}['x']\nexcept KeyError:\n    traceback.print_exc()\n"
RAISES = "import traceback\n" + ZERO_DIVISION + "print('OK')\n"
RAISES_TWO = "import traceback\n" + ZERO_DIVISION + KEY_ERROR + "print('OK')\n"

# PyGObject's: a handler of a real signal raises, and `emit` returns as if nothing had happened.
# A GObject signal needs no display. Gtk, Gdk and Vte are not imported, so nothing is pinned.
SIGNAL_HANDLER = """
import gi
gi.require_version("GObject", "2.0")
from gi.repository import GObject


class Thing(GObject.Object):
    __gsignals__ = {"ping": (GObject.SignalFlags.RUN_FIRST, None, ())}


def handler(_thing):
    return 1 / 0


thing = Thing()
thing.connect("ping", handler)
thing.emit("ping")
print("OK")
"""

# Says where its TMPDIR is, as the scenarios put their HOME in one, and ends as it is told.
FOLDER = """
import os, sys, tempfile
from pathlib import Path
Path(sys.argv[1]).write_text(os.environ["TMPDIR"])
Path(tempfile.mkdtemp(), "gcm.conf").write_text("a HOME of a scenario")
print("OK" if sys.argv[2] == "pass" else "NOT OK")
"""

# The same, and then it never ends, with a process of its own that does not either.
HANGS = """
import os, subprocess, sys, time
from pathlib import Path
Path(sys.argv[1]).write_text(os.environ["TMPDIR"])
child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
print(child.pid, flush=True)
print("hanging", flush=True)
time.sleep(60)
"""

# Ends by its own hand when asked to, as an X server does by removing its lock file.
ENDS_WHEN_ASKED = """
import os, signal, sys, time
from pathlib import Path
note = Path(sys.argv[1])


def end(_number, _frame):
    note.write_text("ended when asked")
    os._exit(0)


signal.signal(signal.SIGTERM, end)
print("ready", flush=True)
time.sleep(60)
"""

# Takes no notice of being asked, so that only SIGKILL ends it.
IGNORES_BEING_ASKED = """
import signal, time
signal.signal(signal.SIGTERM, signal.SIG_IGN)
print("ready", flush=True)
time.sleep(60)
"""


def tmpdir_of(told: Path) -> Path:
    """The folder a script was given as its TMPDIR, which it wrote into `told`."""
    return Path(told.read_text(encoding="utf-8"))


# -- what is judged -------------------------------------------------------------------------


def test_a_script_that_ended_as_it_should_gives_its_result() -> None:
    result = scenario.run_script("import sys; print('OK'); print('and more', file=sys.stderr)")

    assert (result.returncode, result.stdout, result.stderr) == (0, "OK\n", "and more\n")


def test_a_script_is_started_with_its_arguments_from_the_repository_and_with_no_input(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)  # so that the repository is the helper's doing, not this process's
    script = (
        "import os, sys\n"
        "print('OK', *sys.argv[1:], os.getcwd(), repr(sys.stdin.read()), os.getsid(0) == os.getpid())"
    )

    result = scenario.run_script(script, "one", 2, Path("three"))

    assert result.stdout == f"OK one 2 three {scenario.REPO} '' True\n"


def test_a_path_is_run_as_a_file_and_a_text_as_a_script(tmp_path: Path) -> None:
    named = tmp_path / "named.py"
    named.write_text("import sys\nprint('OK', sys.argv)\n", encoding="utf-8")

    from_a_file = scenario.run_script(named, "an argument")
    from_a_text = scenario.run_script("import sys; print('OK', sys.argv)", "an argument")

    assert from_a_file.stdout == f"OK [{str(named)!r}, 'an argument']\n"
    assert from_a_text.stdout == "OK ['-c', 'an argument']\n"


# Each is a script that breaks one rule, what the test says of it, and what the failure says.
@pytest.mark.parametrize(
    ("script", "options", "complaint"),
    [
        pytest.param("print('NOT OK')", {}, "it never printed OK at the start", id="no-word"),
        pytest.param(
            "print('COLOURS-OK')", {}, "it never printed OK at the start", id="the-wrong-word"
        ),
        pytest.param(
            "print('OK')", {"word": "COLOURS-OK"}, "never printed COLOURS-OK", id="the-asked-word"
        ),
        pytest.param(
            "print('OK'); raise SystemExit(3)", {}, "ended with status 3, not 0", id="status"
        ),
        pytest.param("print('OK')", {"status": 3}, "ended with status 0, not 3", id="asked-status"),
        pytest.param(RAISES, {}, "it raised ZeroDivisionError: division by zero", id="traceback"),
        pytest.param(
            "print('OK')",
            {"raises": "ZeroDivisionError"},
            "never raised ZeroDivisionError",
            id="not-raised",
        ),
        pytest.param(
            RAISES_TWO,
            {"raises": "ZeroDivisionError"},
            "it raised KeyError: 'x', and only ZeroDivisionError was expected",
            id="another-beside-the-expected",
        ),
        pytest.param(
            RAISES,
            {"raises": "KeyError"},
            "it raised ZeroDivisionError: division by zero, and only",
            id="another",
        ),
    ],
)
def test_a_script_that_breaks_a_rule_fails_with_a_message_of_its_own(
    script: str, options: dict[str, object], complaint: str
) -> None:
    with pytest.raises(AssertionError) as failed:
        scenario.run_script(script, **options)

    assert complaint in str(failed.value)


# The same scripts, and what the test says so that each passes.
@pytest.mark.parametrize(
    ("script", "options"),
    [
        pytest.param("print('NOT OK')", {"word": None}, id="no-word-wanted"),
        pytest.param("print('COLOURS-OK')", {"word": "COLOURS-OK"}, id="its-own-word"),
        pytest.param("print('OK now')", {}, id="more-after-the-word"),
        pytest.param("print('OK'); raise SystemExit(3)", {"status": 3}, id="its-own-status"),
        pytest.param(RAISES, {"raises": "ZeroDivisionError"}, id="the-exception-it-means-to-raise"),
        pytest.param(
            "import os, signal; print('OK', flush=True); os.kill(os.getpid(), signal.SIGKILL)",
            {"status": -9},
            id="killed",
        ),
    ],
)
def test_the_same_script_passes_where_the_test_says_what_it_does(
    script: str, options: dict[str, object]
) -> None:
    scenario.run_script(script, **options)


def test_a_signal_handler_that_raises_fails_a_script_that_exited_0_and_printed_ok() -> None:
    """The case the helper is for: exit status 0 and the word, and `1 / 0` raised all the same."""
    pytest.importorskip("gi", reason="PyGObject not available")

    with pytest.raises(AssertionError) as failed:
        scenario.run_script(SIGNAL_HANDLER)

    message = str(failed.value)
    assert "it raised ZeroDivisionError: division by zero" in message
    # It is the only thing wrong: the script exited 0 and printed OK.
    assert "it ended with status" not in message
    assert "never printed" not in message
    assert scenario.run_script(SIGNAL_HANDLER, raises="ZeroDivisionError").stdout == "OK\n"


def test_a_failure_shows_the_end_of_both_outputs_and_the_exit_status() -> None:
    script = (
        "import sys\n"
        "print('HEAD-OUT', 'x' * 5000, 'TAIL-OUT')\n"
        "print('HEAD-ERR', 'y' * 5000, 'TAIL-ERR', file=sys.stderr)\n"
        "sys.exit(4)\n"
    )

    with pytest.raises(AssertionError) as failed:
        scenario.run_script(script)

    message = str(failed.value)
    assert "TAIL-OUT" in message
    assert "TAIL-ERR" in message
    assert "exit status 4" in message
    assert "HEAD-OUT" not in message
    assert "HEAD-ERR" not in message


def test_a_script_that_hangs_is_ended_and_the_failure_says_the_time_ran_out(
    tmp_path: Path,
) -> None:
    with scenario.running_script(HANGS, tmp_path / "told") as running:
        wait_for(running, "hanging")
        child = int(running.written()[0].split()[0])
        assert alive(child)

        with pytest.raises(AssertionError) as failed:
            running.finish(timeout=1)

    message = str(failed.value)
    assert "it was still running after 1 s, the time it had, and was ended" in message
    assert "hanging" in message  # what it had printed
    assert not alive(child)
    assert running.process.poll() is not None


def test_a_script_is_asked_to_end_before_it_is_killed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The script has `GRACE` seconds to run its handler of SIGTERM, and 2 can be too few on a
    # crowded machine. A long one costs nothing where the script ends at once.
    monkeypatch.setattr(scenario, "GRACE", 60)
    note = tmp_path / "note"

    with scenario.running_script(ENDS_WHEN_ASKED, note) as running:
        wait_for(running, "ready")
        with pytest.raises(AssertionError, match="still running"):
            running.finish(timeout=0.5)

    assert note.read_text(encoding="utf-8") == "ended when asked"


def test_a_script_that_takes_no_notice_of_being_asked_is_killed_after_the_grace(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scenario, "GRACE", 0.2)

    with scenario.running_script(IGNORES_BEING_ASKED) as running:
        wait_for(running, "ready")
        with pytest.raises(AssertionError, match="still running"):
            running.finish(timeout=0.5)

    assert running.process.returncode == -signal.SIGKILL


def test_a_process_a_script_leaves_running_neither_holds_up_the_test_nor_outlives_it() -> None:
    script = (
        "import subprocess, sys\n"
        "child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(300)'])\n"
        "print(child.pid)\n"
        "print('OK')\n"
    )
    started = time.monotonic()

    result = scenario.run_script(script)

    # The child holds the script's output open for 300 s: with pipes the test waits for it. A
    # limit of 120 s is far from both that and what a slow machine takes to end a script.
    assert time.monotonic() - started < 120
    assert not alive(int(result.stdout.split()[0]))


def test_a_test_talks_to_a_script_while_it_runs(tmp_path: Path) -> None:
    script = (
        "import sys, time\n"
        "from pathlib import Path\n"
        "go = Path(sys.argv[1])\n"
        "print('ready', flush=True)\n"
        "while not go.exists():\n"
        "    time.sleep(0.01)\n"
        "print('heard', flush=True)\n"
        "print('OK')\n"
    )
    go = tmp_path / "go"

    with scenario.running_script(script, go) as running:
        wait_for(running, "ready")
        assert running.process.poll() is None
        assert "heard" not in running.written()[0]
        go.write_text("now", encoding="utf-8")
        result = running.finish(timeout=60)

    assert result.stdout.splitlines() == ["ready", "heard", "OK"]


def test_a_block_left_without_finish_is_checked_as_finish_would() -> None:
    with scenario.running_script("print('OK')"):
        pass

    with (
        pytest.raises(AssertionError, match="it never printed OK"),
        scenario.running_script("print('NOT OK')"),
    ):
        pass


def test_a_block_that_fails_ends_the_script_and_the_tests_own_error_stands(tmp_path: Path) -> None:
    told = tmp_path / "told"

    with (
        pytest.raises(KeyError, match="the test's own"),
        scenario.running_script(HANGS, told) as running,
    ):
        wait_for(running, "hanging")
        child = int(running.written()[0].split()[0])
        raise KeyError("the test's own")

    assert running.process.poll() is not None
    assert not alive(child)
    assert not tmpdir_of(told).exists()


# -- the folder each script is given --------------------------------------------------------


def test_the_folder_a_script_is_given_is_a_short_path_and_gone_after_it_passed(
    tmp_path: Path,
) -> None:
    told = tmp_path / "told"

    scenario.run_script(FOLDER, told, "pass")

    folder = tmpdir_of(told)
    # `mkdtemp`'s own, in the temporary folder itself: a socket's path holds 108 bytes, and a
    # count of /tmp/tmp* sees it.
    assert folder.parent == Path(tempfile.gettempdir()).resolve()
    assert folder.name.startswith("tmp")
    assert not folder.exists()


def test_the_folder_is_gone_after_a_failure(tmp_path: Path) -> None:
    told = tmp_path / "told"

    with pytest.raises(AssertionError):
        scenario.run_script(FOLDER, told, "fail")

    assert not tmpdir_of(told).exists()


@pytest.mark.parametrize(
    ("failures", "gone"),
    [
        pytest.param(2, True, id="a-third-try-removes-it"),
        pytest.param(10**6, False, id="it-is-left"),
    ],
)
def test_the_folder_is_tried_again_for_a_moment_and_then_left_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failures: int, gone: bool
) -> None:
    """A shell that a console's end hung up can write into it as it goes, and remove fails."""
    remove = shutil.rmtree
    tries: list[object] = []

    def removes_after_failing(folder: Path, ignore_errors: bool = False) -> None:
        tries.append(folder)
        if len(tries) > failures:
            remove(folder, ignore_errors=ignore_errors)

    monkeypatch.setattr(scenario.shutil, "rmtree", removes_after_failing)
    told = tmp_path / "told"

    scenario.run_script(FOLDER, told, "pass")

    folder = tmpdir_of(told)
    assert folder.exists() is not gone
    if gone:
        assert len(tries) == failures + 1
    else:
        assert 1 < len(tries) < 100  # it tried again, and gave up
    remove(folder, ignore_errors=True)


def test_the_folder_is_gone_after_a_hang(tmp_path: Path) -> None:
    told = tmp_path / "told"

    with scenario.running_script(HANGS, told) as running:
        wait_for(running, "hanging")
        assert tmpdir_of(told).is_dir()
        with pytest.raises(AssertionError, match="still running"):
            running.finish(timeout=1)

    assert not tmpdir_of(told).exists()


@pytest.mark.parametrize(
    "environment",
    ["none given", "a copy of this process's", "one without a TMPDIR", "one with its own"],
)
def test_a_tmpdir_of_the_tests_own_is_kept_and_any_other_is_replaced(
    tmp_path: Path, environment: str
) -> None:
    mine = tmp_path / "mine"
    mine.mkdir()
    given: dict[str, Mapping[str, str] | None] = {
        "none given": None,
        "a copy of this process's": dict(os.environ),
        "one without a TMPDIR": {},
        "one with its own": {**os.environ, "TMPDIR": str(mine)},
    }
    kept = environment == "one with its own"

    result = scenario.run_script(
        "import os; print(os.environ.get('TMPDIR')); print('OK')", env=given[environment]
    )

    tmpdir = Path(result.stdout.split()[0])
    assert (tmpdir == mine) is kept
    assert tmpdir.exists() is kept
    assert mine.is_dir()


@pytest.mark.parametrize(
    ("parent", "where", "left"),
    [
        pytest.param("tmp", "inside", True, id="a-mount-in-it"),
        pytest.param("a folder", "inside", True, id="a-mount-in-it-where-the-path-has-a-space"),
        pytest.param("tmp", "elsewhere", False, id="a-mount-elsewhere"),
    ],
)
def test_a_folder_with_a_mount_in_it_is_left_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, parent: str, where: str, left: bool
) -> None:
    """`/proc/mounts` is a file the script writes, so that no mount is needed (that takes root).

    Emptying a mount would delete what it shows. The folder is made in `tmp_path`, which pytest
    clears, so that the one this leaves behind is not one left in /tmp.
    """
    folders = tmp_path / parent
    folders.mkdir()
    mounts = tmp_path / "mounts"
    told = tmp_path / "told"
    monkeypatch.setattr(tempfile, "tempdir", str(folders))
    monkeypatch.setattr(scenario, "MOUNTS", mounts)
    script = r"""
import os, sys
from pathlib import Path
folder = Path(os.environ["TMPDIR"])
Path(sys.argv[1]).write_text(str(folder))
(folder / "mnt").mkdir()
(folder / "mnt" / "precious").write_text("what a mount shows")
point = str(folder / "mnt") if sys.argv[3] == "inside" else "/somewhere/else"
escaped = point.replace("\\", "\\134").replace(" ", "\\040")
Path(sys.argv[2]).write_text(f"a-device {escaped} fuse.sshfs rw 0 0\n")
print("OK")
"""

    scenario.run_script(script, told, mounts, where)

    folder = tmpdir_of(told)
    assert folder.parent == folders.resolve()
    assert folder.exists() is left
    if left:
        assert (folder / "mnt" / "precious").read_text(encoding="utf-8") == "what a mount shows"


# -- a display of the script's own ----------------------------------------------------------


@needs_xvfb
def test_a_display_of_its_own_is_another_server_with_the_names_dropped_and_ends_with_the_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in scenario.UNSET_FOR_A_DISPLAY:
        monkeypatch.setenv(name, "set by the test")
    sizes: list[str] = []
    start = xdisplay.start

    def recording(size: str = xdisplay.SCREEN) -> object:
        sizes.append(size)
        return start(size)

    monkeypatch.setattr(xdisplay, "start", recording)

    with scenario.own_display("800x600x24") as environment:
        display = environment["DISPLAY"]
        number = int(display.removeprefix(":"))
        server = xdisplay.holder(xdisplay.lock_file(number))
        assert server is not None
        assert xdisplay.is_up(number)
        assert display != os.environ.get("DISPLAY")
        assert environment["GDK_BACKEND"] == "x11"
        assert not set(scenario.UNSET_FOR_A_DISPLAY) & environment.keys()
        assert environment["PATH"] == os.environ["PATH"]
        # This process's own environment is left as it was.
        assert os.environ["WAYLAND_DISPLAY"] == "set by the test"

    assert sizes == ["800x600x24"]
    with pytest.raises(ProcessLookupError):
        os.kill(server, 0)


def test_no_server_fails_the_test_and_never_falls_back_to_the_display_it_has(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(xdisplay, "start", lambda size=xdisplay.SCREEN: None)

    with pytest.raises(pytest.fail.Exception, match="no Xvfb of its own"), scenario.own_display():
        pytest.fail("the block ran with no display of its own")


# -- what is read of the output -------------------------------------------------------------

HEADER = "Traceback (most recent call last):\n"
FRAME = '  File "<string>", line 1, in <module>\n'


@pytest.mark.parametrize(
    ("stderr", "expected"),
    [
        pytest.param("", [], id="nothing"),
        pytest.param(
            HEADER + FRAME + "ZeroDivisionError: division by zero\n",
            ["ZeroDivisionError: division by zero"],
            id="one",
        ),
        pytest.param(
            HEADER
            + FRAME
            + "ZeroDivisionError: division by zero\n\n"
            + "During handling of the above exception, another exception occurred:\n\n"
            + HEADER
            + FRAME
            + "KeyError: 'x'\n",
            ["ZeroDivisionError: division by zero", "KeyError: 'x'"],
            id="chained-each-ends-in-its-own-line",
        ),
        pytest.param(
            "Stack (most recent call first):\n"
            + FRAME
            + "Current thread 0x1 (most recent call first):\n",
            [],
            id="a-dump-of-faulthandler-is-none",
        ),
        pytest.param("a Traceback is no header\n", [], id="the-word-alone-is-none"),
        pytest.param(
            HEADER
            + '  File \x1b[35m"<string>"\x1b[0m, line \x1b[35m1\x1b[0m, in \x1b[35m<module>\x1b[0m\n'
            + "\x1b[1;35mZeroDivisionError\x1b[0m: \x1b[35mdivision by zero\x1b[0m\n",
            ["ZeroDivisionError: division by zero"],
            id="colour-is-dropped",
        ),
        pytest.param(HEADER + FRAME, [""], id="cut-off-before-its-last-line"),
    ],
)
def test_raised_is_the_last_line_of_each_traceback(stderr: str, expected: list[str]) -> None:
    assert scenario.raised(stderr) == expected


def test_glib_complaints_are_the_criticals_and_the_warnings_of_python_but_not_gtks() -> None:
    critical = "(process:1): Gtk-CRITICAL **: 12:00:00.000: gtk_widget_show: assertion failed"
    warning = "/usr/lib/python3/gi/overrides/Gtk.py:1: Warning: g_object_set: not found"
    stderr = "\n".join([critical, "(process:1): Gtk-WARNING **: no icon theme", warning, "fine"])

    assert scenario.glib_complaints(stderr) == [critical, warning]


# -- a test file that starts a script by hand -----------------------------------------------

TESTS = Path(__file__).resolve().parent

# What a script that runs the real GTK says in its text: PyGObject's repository, or GCM's own `app`.
GTK = re.compile(r"gi\.repository|gnome_connection_manager(?:\.app\b| import app\b)")

# Each program a test file starts with a Python of its own and not through the helper, named as
# `started_by_hand` names it, and why it is no scenario script. One line each.
STARTED_BY_HAND = {
    "test_conftest.py::test_gtk_in_the_environment_the_hook_leaves_makes_no_connection_to_a_wayland_socket": (
        "asks GTK what it does with no display, in an environment the test builds whole"
    ),
    "test_install.py::install_on_terminal": "puts bash on a terminal for install.sh; no GTK",
    "test_mutmut_config.py::_run_pytest_as": "runs whole pytest runs, which are no script",
    "test_osc52.py::_relay_an_idle_program": "the relay on a terminal of the test's own; no GTK",
    "test_osc52.py::test_what_ends_the_relay_ends_its_program": (
        "the same, and the test ends the relay itself"
    ),
    "test_store.py::test_the_key_file_and_the_store_import_nothing_from_gi": (
        "imports with `gi` out of reach, to show that neither module needs it"
    ),
}


def _is_sys_executable(node: ast.expr) -> bool:
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "executable"
        and isinstance(node.value, ast.Name)
        and node.value.id == "sys"
    )


def _starts_python(elements: list[ast.expr]) -> bool:
    """Whether a list or a tuple holds `sys.executable`, with anything but `"-m"` after it."""
    for index, element in enumerate(elements):
        if _is_sys_executable(element):
            after = elements[index + 1] if index + 1 < len(elements) else None
            if not (isinstance(after, ast.Constant) and after.value == "-m"):
                return True
    return False


def _functions_starting_python(node: ast.AST, function: str) -> Iterator[str]:
    """The function each list or tuple under `node` that starts a Python is built in."""
    for child in ast.iter_child_nodes(node):
        if isinstance(child, (ast.List, ast.Tuple)) and _starts_python(child.elts):
            yield function
        if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
            yield from _functions_starting_python(child, child.name)
        else:
            yield from _functions_starting_python(child, function)


def started_by_hand(tests: Path) -> list[str]:
    """`file::function` for each function under `tests` that starts a Python on a script of GTK's.

    A function does where it builds a list or a tuple of `sys.executable` and anything but
    `"-m"`, as `[sys.executable, "-c", script]` and `[sys.executable, "check.py"]` do, in a
    `test_*.py` that runs the real GTK: one of its string constants matches `GTK`, or names a
    file under `helpers/` that does. A program started with `-m` is a module, not a script.
    The file is named by its path under `tests`, the function by its own name, and `<module>`
    stands for a list outside any.

    It reads the syntax tree, not the text of whole files: a name in a comment, or an import of
    the test's own, is the test process's, and only the strings a test holds are scripts.
    """
    helpers = [
        path.name
        for path in sorted((tests / "helpers").glob("*.py"))
        if GTK.search(path.read_text(encoding="utf-8"))
    ]
    found: set[str] = set()
    for path in tests.rglob("test_*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        strings = [
            node.value
            for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str)
        ]
        if any(GTK.search(text) or any(name in text for name in helpers) for text in strings):
            name = path.relative_to(tests).as_posix()
            found.update(
                f"{name}::{function}" for function in _functions_starting_python(tree, "<module>")
            )
    return sorted(found)


def test_every_gtk_script_goes_through_the_helper() -> None:
    """A script of GTK's goes through `tests/scenario.py`, or its test says why not (#631, #622).

    PyGObject prints what a signal handler raises and carries on, so a scenario exits 0 having
    printed OK while GCM's code raised: `run_script` fails it on a traceback. It also gives the
    script a TMPDIR of its own, removed with it, and ends what the script left running. A test
    that starts the script itself has none of that. So what `started_by_hand` finds in the
    tests must be what `STARTED_BY_HAND` lists: a function not in it fails, and so does an
    exception that no longer holds.

    The limit: it sees `sys.executable` in a list or a tuple. A program started with `-m` is
    not a script, so the pytest runs and the GCMs of `test_main.py`, `test_sandbox.py` and the
    like, which have checks of their own, are not seen, and nor is a Python under another name.
    """
    assert all(reason.strip() for reason in STARTED_BY_HAND.values()), (
        "an exception needs its reason"
    )

    found = started_by_hand(TESTS)

    new = [name for name in found if name not in STARTED_BY_HAND]
    stale = [name for name in STARTED_BY_HAND if name not in found]
    assert not new, (
        "these start a Python on a script of GTK's themselves:\n"
        + "".join(f"  {TESTS.name}/{name}\n" for name in new)
        + "Start it with `run_script`, or `running_script` where the test talks to it, from "
        "tests/scenario.py: that fails it on a traceback a signal handler printed (#622), gives it "
        "a TMPDIR that goes with it and ends what it left running (#631). If it is no scenario "
        "script, add it to STARTED_BY_HAND with the reason."
    )
    assert not stale, (
        "these are in STARTED_BY_HAND and no longer start a Python by hand, so take them out:\n"
        + "".join(f"  {name}\n" for name in stale)
    )


# The same scenario, started the way every file did before the helper, and through it.
RUNS_GTK = "import gi\nfrom gi.repository import Gtk\nprint('OK')\n"
BY_HAND = "subprocess.run([sys.executable, '-c', SCRIPT], capture_output=True, text=True)"
THROUGH_THE_HELPER = "run_script(SCRIPT)"


def a_test_file(script: str, start: str) -> str:
    """The text of a test file that holds `script` and has a test, `test_it`, that runs `start`."""
    return (
        "import subprocess\n"
        "import sys\n"
        "\n"
        "from tests.scenario import run_script\n"
        "\n"
        f"SCRIPT = {script!r}\n"
        "\n"
        "\n"
        "def test_it():\n"
        f"    {start}\n"
    )


def flagged_in(folder: Path, text: str) -> list[str]:
    """What `started_by_hand` says of `folder` once it holds `test_example.py`, of `text`."""
    (folder / "test_example.py").write_text(text, encoding="utf-8")
    return started_by_hand(folder)


def test_a_script_started_by_hand_is_flagged_and_one_through_the_helper_is_not(
    tmp_path: Path,
) -> None:
    assert flagged_in(tmp_path, a_test_file(RUNS_GTK, BY_HAND)) == ["test_example.py::test_it"]
    assert flagged_in(tmp_path, a_test_file(RUNS_GTK, THROUGH_THE_HELPER)) == []


@pytest.mark.parametrize(
    ("start", "flagged"),
    [
        pytest.param("subprocess.run([sys.executable, '-c', SCRIPT])", True, id="a-list"),
        pytest.param("subprocess.run((sys.executable, '-c', SCRIPT))", True, id="a-tuple"),
        pytest.param("subprocess.Popen([sys.executable, 'check.py'])", True, id="a-file"),
        pytest.param(
            "subprocess.run([sys.executable, '-I', '-c', SCRIPT])", True, id="an-option-first"
        ),
        pytest.param("subprocess.run([sys.executable, *arguments])", True, id="arguments-spread"),
        pytest.param("subprocess.run(['env', sys.executable])", True, id="nothing-after-it"),
        pytest.param("subprocess.run([sys.executable, '-m', 'pytest'])", False, id="a-module"),
        pytest.param(
            "subprocess.run(['env', sys.executable, '-m', 'pytest'])",
            False,
            id="a-module-after-env",
        ),
        pytest.param("subprocess.run([sys.platform, '-c', SCRIPT])", False, id="another-sys-name"),
        pytest.param("subprocess.run([want.executable, '-c', SCRIPT])", False, id="not-sys"),
        pytest.param("run_script(SCRIPT, ['one'], ('two',))", False, id="through-the-helper"),
    ],
)
def test_a_python_started_on_anything_but_a_module_is_flagged(
    tmp_path: Path, start: str, flagged: bool
) -> None:
    expected = ["test_example.py::test_it"] if flagged else []

    assert flagged_in(tmp_path, a_test_file(RUNS_GTK, start)) == expected


@pytest.mark.parametrize(
    ("script", "gtk"),
    [
        pytest.param("from gi.repository import Gtk", True, id="gi-repository"),
        pytest.param("import gi.repository.Vte", True, id="gi-repository-whole"),
        pytest.param("from gnome_connection_manager import app", True, id="app-from-the-package"),
        pytest.param("from gnome_connection_manager.app import conf", True, id="app-by-its-name"),
        pytest.param("import gnome_connection_manager.app as app", True, id="app-imported-whole"),
        pytest.param("from gnome_connection_manager.utils import store", False, id="store"),
        pytest.param("from gnome_connection_manager import application", False, id="app-prefix"),
        pytest.param("import gi", False, id="gi-alone"),
        pytest.param("print('OK')", False, id="no-gtk"),
    ],
)
def test_a_file_runs_gtk_where_one_of_its_strings_imports_it(
    tmp_path: Path, script: str, gtk: bool
) -> None:
    expected = ["test_example.py::test_it"] if gtk else []

    assert flagged_in(tmp_path, a_test_file(script, BY_HAND)) == expected


def test_a_name_in_a_comment_or_an_import_of_the_test_itself_is_no_script(tmp_path: Path) -> None:
    text = (
        "# from gi.repository import Gtk\n"
        "import subprocess\n"
        "import sys\n"
        "from gi.repository import Gtk\n"
        "from gnome_connection_manager import app\n"
        "\n"
        "\n"
        "def test_it():\n"
        "    subprocess.run([sys.executable, '-c', 'print(1)'])\n"
    )

    assert flagged_in(tmp_path, text) == []


def test_a_function_is_named_for_the_def_that_builds_the_list(tmp_path: Path) -> None:
    text = (
        "import subprocess\n"
        "import sys\n"
        "\n"
        "SCRIPT = 'from gi.repository import Gtk'\n"
        "COMMAND = [sys.executable, '-c', SCRIPT]\n"
        "\n"
        "\n"
        "def start(script):\n"
        "    subprocess.Popen([sys.executable, '-c', script])\n"
        "    subprocess.Popen((sys.executable, 'check.py'))\n"
        "\n"
        "\n"
        "async def later():\n"
        "    return [sys.executable, 'check.py']\n"
        "\n"
        "\n"
        "class Scenarios:\n"
        "    def run(self):\n"
        "        def inner():\n"
        "            return [sys.executable, 'check.py']\n"
        "        return inner\n"
        "\n"
        "    def module(self):\n"
        "        return [sys.executable, '-m', 'pytest']\n"
        "\n"
        "\n"
        "def test_it():\n"
        "    start(SCRIPT)\n"
    )

    # `start` builds two and is named once; `test_it` and `module` build none.
    assert flagged_in(tmp_path, text) == [
        "test_example.py::<module>",
        "test_example.py::inner",
        "test_example.py::later",
        "test_example.py::start",
    ]


def test_only_test_files_are_read_and_a_file_is_named_by_its_path_under_tests(
    tmp_path: Path,
) -> None:
    text = a_test_file(RUNS_GTK, BY_HAND)
    (tmp_path / "sub").mkdir()
    for name in ("sub/test_deep.py", "sub/helper.py", "test_b.py", "test_a.py", "conftest.py"):
        (tmp_path / name).write_text(text, encoding="utf-8")

    assert started_by_hand(tmp_path) == [
        "sub/test_deep.py::test_it",
        "test_a.py::test_it",
        "test_b.py::test_it",
    ]


def test_a_file_that_names_a_helper_that_runs_gtk_is_a_file_that_runs_gtk(tmp_path: Path) -> None:
    helpers = tmp_path / "helpers"
    helpers.mkdir()
    (helpers / "draws.py").write_text("from gi.repository import Gtk\n", encoding="utf-8")
    (helpers / "plain.py").write_text("print('OK')\n", encoding="utf-8")
    for helper in ("draws", "plain", "missing"):
        text = a_test_file(f"tests/helpers/{helper}.py", "subprocess.run([sys.executable, SCRIPT])")
        (tmp_path / f"test_{helper}.py").write_text(text, encoding="utf-8")

    assert started_by_hand(tmp_path) == ["test_draws.py::test_it"]


def test_the_helper_names_no_gtk_so_that_the_scan_would_leave_it_be(tmp_path: Path) -> None:
    """`tests/scenario.py` builds its command of `sys.executable`, and is no `test_*.py`, so the
    scan does not read it. It names no script of GTK's in its strings, and must go on so, to be
    left be on the day that it is read."""
    text = (TESTS / "scenario.py").read_text(encoding="utf-8")

    assert flagged_in(tmp_path, text) == []
    # Not for want of the list: one string of GTK's, and the scan finds where it is built.
    assert flagged_in(tmp_path, text + "\nGTK_SCRIPT = 'from gi.repository import Gtk'\n") == [
        "test_example.py::running_script"
    ]

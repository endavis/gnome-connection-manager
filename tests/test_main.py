"""Tests for the lightweight entry point logic.

`run` sets nothing in the environment, which every program GCM starts inherits (#636): the
tests here say so of `run`, of everything under `src/`, and of real GCM and what it starts.
"""

from __future__ import annotations

import ast
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING
from unittest import mock

import pytest

from gnome_connection_manager import main as gcm_main
from tests.test_connections import glib_complaints

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO = Path(__file__).resolve().parents[1]
PATH_VARIABLES = ("GCM_DATA_DIR", "GCM_GLADE_DIR", "GCM_SCRIPTS_DIR")


@pytest.fixture(autouse=True)
def clear_gcm_env() -> Iterator[None]:
    """Start each test without the path variables, and put the environment back
    afterwards as it was. `monkeypatch.delenv` records nothing for a variable that is not
    set, so the values `main.run` then set outlived the test, and every later test on the
    same worker read GCM's data from /usr/share (#281). `main.run` sets none now (#636), and
    a test that sets one must still not leave it behind."""
    with mock.patch.dict(os.environ):
        for key in PATH_VARIABLES:
            os.environ.pop(key, None)
        yield


@pytest.fixture
def dummy_app(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, str]]:
    """Stub out the heavy GTK application main entry point.

    Each call of `app.main()` appends the environment it was made in: what every program GCM
    starts inherits (#636)."""
    environments: list[dict[str, str]] = []

    def fake_main() -> None:
        environments.append(dict(os.environ))

    module = sys.modules.get("gnome_connection_manager.app")
    if module is None:
        import gnome_connection_manager.app as module  # noqa: F401  # imported for its effect: the next line reads the module from sys.modules

        module = sys.modules["gnome_connection_manager.app"]

    monkeypatch.setattr(module, "main", fake_main)
    monkeypatch.setattr("gnome_connection_manager.app", module)
    return environments


def changes(before: dict[str, str], after: dict[str, str]) -> dict[str, str | None]:
    """What differs between two environments: each variable with its value in `after`, or
    None where it has gone. A failure then shows what changed, not the whole environment."""
    return {
        name: after.get(name)
        for name in before.keys() | after.keys()
        if before.get(name) != after.get(name)
    }


@pytest.mark.parametrize(
    "given",
    [
        pytest.param({}, id="none-set"),
        pytest.param({"GCM_DATA_DIR": "/mine/data"}, id="the-data-folder-alone"),
        pytest.param(
            {
                "GCM_DATA_DIR": "/mine/data",
                "GCM_GLADE_DIR": "/mine/data/ui",
                "GCM_SCRIPTS_DIR": "/mine/data/scripts",
            },
            id="all-three",
        ),
    ],
)
def test_run_leaves_the_environment_as_it_found_it(
    monkeypatch: pytest.MonkeyPatch, dummy_app: list[dict[str, str]], given: dict[str, str]
) -> None:
    """Every program GCM starts inherits its environment, a console above all, and a GCM that
    sets the three paths gives them to the tabs it opens: the next GCM started from one runs
    on its files (#636). So `run` adds nothing, and takes nothing away: a value the user set
    before starting GCM reaches the consoles, as it does from any terminal."""
    for name, value in given.items():
        monkeypatch.setenv(name, value)
    before = dict(os.environ)

    assert gcm_main.run([]) == 0

    # `app.main` ran once, in the environment `run` was given, and `run` changed nothing.
    assert [changes(before, seen) for seen in dummy_app] == [{}]
    assert changes(before, dict(os.environ)) == {}


def docstrings_of(tree: ast.AST) -> set[int]:
    """The `id` of each string constant of `tree` that is a docstring, the first statement of
    a module, class or function that is one."""
    found: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Module | ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
            first = node.body[0] if node.body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                found.add(id(first.value))
    return found


def test_gcm_sets_none_of_the_three_variables() -> None:
    """Of everything under `src/`, only `app.py` holds the name of one of the three, to read
    `GCM_DATA_DIR`. `run` is called with `app.main` stubbed, so the test above cannot see a
    write there, nor in `app.py` itself, and a variable is set or read by its name (#636).
    Docstrings are left out: they say what GCM no longer does."""
    holding: list[tuple[str, str]] = []
    for path in sorted((REPO / "src").rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        docstrings = docstrings_of(tree)
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and id(node) not in docstrings
            ):
                holding += [(path.name, name) for name in PATH_VARIABLES if name in node.value]

    assert holding == [("app.py", "GCM_DATA_DIR")], holding


# `app` says where it found its files, once imported. Nothing here opens a window, so it needs
# no display.
_BASE_PATH_PROBE = """
import sys
sys.argv = ["gcm"]
from gnome_connection_manager import app
print("APP-FILE", app.__file__)
print("BASE-PATH", app.BASE_PATH)
"""


def import_app(variable: str | None, packages_in: Path | None, home: Path) -> dict[str, str]:
    """`app.__file__` and `app.BASE_PATH`, as `app` says them in a process of its own, with
    `home` for its HOME.

    `variable` is the `GCM_DATA_DIR` the process is started with, or None for a process with
    none. With `packages_in` the package is found there first, through `PYTHONPATH`."""
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in (*PATH_VARIABLES, "XDG_CONFIG_HOME")
    }
    environment.update(HOME=str(home), GDK_BACKEND="x11")
    if variable is not None:
        environment["GCM_DATA_DIR"] = variable
    if packages_in is not None:
        environment["PYTHONPATH"] = str(packages_in)

    result = subprocess.run(
        [sys.executable, "-c", _BASE_PATH_PROBE],
        capture_output=True,
        text=True,
        cwd=REPO,
        env=environment,
        timeout=90,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    return dict(
        line.split(" ", 1)
        for line in result.stdout.splitlines()
        if line.startswith(("APP-FILE ", "BASE-PATH "))
    )


@pytest.mark.skipif(
    sys.platform == "win32", reason="a link to a folder needs a privilege on Windows"
)
@pytest.mark.parametrize("case", ["unset", "empty", "a-folder", "no-data-beside-the-package"])
def test_where_gcm_takes_its_files_from_against_real_gtk(case: str, tmp_path: Path) -> None:
    """`app.py` finds its own data folder, so `run` need not name it, and reads a
    `GCM_DATA_DIR` the user set: the folder it names, else the `data` beside `src`, else the
    packages' folder (#636).

    `app` runs in a process of its own, as it reads the variable as it is imported, which
    also keeps this out of mutmut's run, where it could kill no mutant."""
    pytest.importorskip("gi", reason="PyGObject not available")
    (tmp_path / "home").mkdir()
    mine = tmp_path / "mine"
    mine.mkdir()
    # The package seen through a link, in a folder with no `data` beside its `src`: as one
    # installed with the system's Python is, where the data is in the packages' folder.
    bare = tmp_path / "bare" / "src"
    bare.mkdir(parents=True)
    (bare / "gnome_connection_manager").symlink_to(REPO / "src" / "gnome_connection_manager")
    cases: dict[str, tuple[str | None, Path | None, str]] = {
        "unset": (None, None, str(REPO / "data")),
        "empty": ("", None, str(REPO / "data")),
        "a-folder": (str(mine), None, str(mine)),
        "no-data-beside-the-package": (None, bare, "/usr/share/gnome-connection-manager"),
    }
    variable, packages_in, expected = cases[case]

    found = import_app(variable, packages_in, tmp_path / "home")

    assert found["BASE-PATH"] == expected, found
    if packages_in is not None:
        assert found["APP-FILE"].startswith(str(packages_in)), found


def write_reporter(root: Path) -> tuple[Path, Path]:
    """A `/bin/sh` script that says which of the three variables it holds, and the folder it
    says so in, both in `root`.

    Run with no argument it writes `local`, and with one it writes a file of that name, a
    `NAME=value` line for each of the three it holds. The file is moved into place from
    another, so that a reader never sees half of it. It exits 0: a command that failed opens
    a message box."""
    reports = root / "reports"
    reports.mkdir()
    reporter = root / "reporter"
    reporter.write_text(
        "#!/bin/sh\n"
        f"out={shlex.quote(str(reports))}/${{1:-local}}\n"
        "env | grep -E '^GCM_(DATA|GLADE|SCRIPTS)_DIR=' | sort > \"$out.part\"\n"
        'mv "$out.part" "$out"\n'
        'echo "reported ${1:-local}"\n',
        encoding="utf-8",
    )
    reporter.chmod(0o755)
    return reporter, reports


# Real GCM, started through `main.run` as its entry points start it, with a HOME of its own,
# and a shell that reports which of the three variables it holds. GCM opens its startup
# console, which runs that shell with no relay between them. A command host then opens, with
# raw recording on so that its programs run under the relay: a command before connecting, its
# command line, and a command after disconnecting, each the same reporter. The script waits on
# conditions, each with a deadline, never on a pause of a fixed length.
_SESSION_SCRIPT = r"""
import faulthandler, json, os, shlex, sys, time
faulthandler.dump_traceback_later(60, exit=True)
reports, reporter = sys.argv[1], sys.argv[2]
sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gio, GLib
from gnome_connection_manager import app, main

NAMES = ("GCM_DATA_DIR", "GCM_GLADE_DIR", "GCM_SCRIPTS_DIR")
KINDS = ("local", "before", "line", "after")

def held():
    return {name: os.environ[name] for name in NAMES if name in os.environ}

def reported(kind):
    # What the reporter wrote for `kind`: None until it has moved its report into place.
    try:
        with open(os.path.join(reports, kind)) as handle:
            return dict(line.split("=", 1) for line in handle.read().splitlines())
    except OSError:
        return None

started_with = held()
app.conf.CHECK_UPDATES = False
app.conf.OSC52_ENABLED = 0
app.conf.RAW_SESSION_LOG = 0
messages = []
app.msgbox = lambda text, *args, **kwargs: messages.append(text)
failures = []
opened = []
deadline = time.monotonic() + 40

def command(kind):
    return shlex.quote(reporter) + " " + kind

def step():
    quit_now = False
    try:
        controller = getattr(app, "wMain", None)
        if not opened:
            if controller is not None and reported("local") is not None:
                # Raw recording puts the relay between GCM and each program of the host.
                app.conf.RAW_SESSION_LOG = 1
                host = app.Host("Lab", "rack 4", "", "", "admin", "")
                host.type, host.port = "command", "623"
                host.type_settings = {"command.line": command("line")}
                host.before_command = command("before")
                host.after_command = command("after")
                controller.addTab(controller.nbConsole, host)
                notebook = controller.nbConsole
                opened.append(app.page_terminal(notebook.get_nth_page(notebook.get_n_pages() - 1)))
        elif all(reported(kind) is not None for kind in KINDS):
            quit_now = True
        if time.monotonic() > deadline:
            failures.append("the four programs had not all reported after 40 s")
            quit_now = True
    except Exception as error:
        failures.append(repr(error))
        quit_now = True
    if quit_now:
        Gio.Application.get_default().quit()
        return False
    return True

GLib.timeout_add(50, step)
status = main.run(["gcm"])
print(json.dumps({
    "status": status,
    "started_with": started_with,
    "reports": {kind: reported(kind) for kind in KINDS},
    "gcm_holds": held(),
    "base_path": app.BASE_PATH,
    "raw_path": getattr(opened[0] if opened else None, "raw_path", None),
    "messages": messages,
    "failures": failures,
}))
"""


@pytest.mark.skipif(
    sys.platform == "win32" or not os.environ.get("DISPLAY"),
    reason="needs an X server, and a POSIX shell for the programs it starts",
)
@pytest.mark.parametrize("user_set", [False, True], ids=["none-set", "the-three-set"])
def test_a_gcm_and_what_it_starts_against_real_gtk(tmp_path: Path, user_set: bool) -> None:
    """The console GCM opens as it starts, and the command before connecting, the command
    line and the command after disconnecting of a command host, the last three under the relay,
    hold none of the three variables unless GCM was started with them (#636). Started with
    them, as a user sets one to run GCM on other files, each holds them as they were given,
    and GCM reads `GCM_DATA_DIR`. The values are a link to the tree's `data`, so that they
    differ from what GCM works out for itself."""
    pytest.importorskip("gi", reason="PyGObject not available")
    reporter, reports = write_reporter(tmp_path)
    home = tmp_path / "home"
    home.mkdir()
    given: dict[str, str] = {}
    if user_set:
        mine = tmp_path / "mine"
        mine.symlink_to(REPO / "data")
        given = {
            "GCM_DATA_DIR": str(mine),
            "GCM_GLADE_DIR": str(mine / "ui"),
            "GCM_SCRIPTS_DIR": str(mine / "scripts"),
        }
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in PATH_VARIABLES and key != "XDG_CONFIG_HOME"
    }
    environment.update(given)
    environment.update(HOME=str(home), SHELL=str(reporter), GDK_BACKEND="x11")

    result = subprocess.run(
        [sys.executable, "-c", _SESSION_SCRIPT, str(reports), str(reporter)],
        capture_output=True,
        text=True,
        cwd=REPO,
        env=environment,
        timeout=90,
        check=False,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    # PyGObject prints what a signal handler raises, and carries on.
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []
    seen = json.loads(result.stdout.strip().splitlines()[-1])
    assert seen["failures"] == [], seen
    assert seen["status"] == 0, seen
    assert seen["started_with"] == given, "the case started GCM with something else"
    assert seen["reports"] == dict.fromkeys(("local", "before", "line", "after"), given), seen
    assert seen["gcm_holds"] == given, seen
    assert seen["base_path"] == (given.get("GCM_DATA_DIR") or str(REPO / "data")), seen
    assert seen["raw_path"], seen
    assert seen["messages"] == [], seen


def test_these_tests_leave_the_environment_as_they_found_it(tmp_path: Path) -> None:
    """Which test runs after these is xdist's choice, so they run in a pytest of their
    own, followed by one that reads what they left: a variable that was not set must
    still not be, and one that was must keep its value (#281)."""
    probe = tmp_path / "test_left_behind.py"
    before = "/before"
    expected = {"GCM_DATA_DIR": None, "GCM_GLADE_DIR": None, "GCM_SCRIPTS_DIR": before}
    # tests/conftest.py clears the three as a run starts (#547), so one handed to the run in
    # its environment would not be set for the tests. The probe sets it as it is collected:
    # after that clearing, and before the first of the tests has run.
    probe.write_text(
        f"import os\n\nos.environ['GCM_SCRIPTS_DIR'] = {before!r}\n\n\n"
        "def test_left_behind():\n"
        f"    assert {{key: os.environ.get(key) for key in {PATH_VARIABLES!r}}} == {expected!r}\n"
    )
    root = Path(__file__).resolve().parent.parent
    # Its three cases and the probe make the 4 passed that it expects.
    tests = [f"{__file__}::test_run_leaves_the_environment_as_it_found_it"]
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in PATH_VARIABLES and not key.startswith("PYTEST_")
    }
    # These tests open no window, so the run needs no Xvfb of its own.
    env["GCM_TEST_REAL_DISPLAY"] = "1"
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "--no-cov",
            "--rootdir",
            str(root),
            "-c",
            str(root / "pyproject.toml"),
            *tests,
            str(probe),
        ],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stdout[-3000:] + result.stderr[-3000:]
    assert "4 passed" in result.stdout, result.stdout[-3000:]

"""What `tests/conftest.py` does to the environment of a run before its first test (#547, #603).

A GCM up to 2.3.0 gives `GCM_DATA_DIR`, `GCM_GLADE_DIR` and `GCM_SCRIPTS_DIR` to its tabs
(#636). `app.py` takes its data folder from the first when it is imported, so
`doit code_check` run from such a tab tested the checkout's code against the running GCM's
glade file and scripts. `pytest_configure` clears the three, as it must while a developer's
own GCM may be that old.

A run with no Xvfb used to keep the developer's display, and the real-GTK tests then opened
their windows on the desktop (#603). `pytest_configure` now clears `DISPLAY` and
`WAYLAND_DISPLAY`, pins `GDK_BACKEND=x11` and says why once on stderr, so the tests that need
a display skip, unless `GCM_TEST_REAL_DISPLAY` asks for the real one. Its tests run the real
hook against a dict standing in for `os.environ`, in a pytest of its own with and without
xdist, and in front of GTK itself, which alone shows that the pin is needed. None has a
display of the developer's in reach: each names a stand-in, and the only socket GTK may look
for is a scratch one.

The Xvfb the hook starts ends with the pytest that started it, one ended by SIGKILL
included (#628): a test here kills a pytest of its own, run plain and under xdist.

Nothing here imports the package or takes `app_module`, and it tests no code mutmut mutates,
so it is not among the tests mutmut runs (`tests/test_mutmut_config.py` keeps that list).
"""

from __future__ import annotations

import contextlib
import os
import shlex
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tests import conftest, xdisplay
from tests.child_pytest import plugin_options
from tests.test_sandbox import left_behind, needs_setpriv, needs_xvfb

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO = Path(__file__).resolve().parents[1]

# What a GCM up to 2.3.0 gives its tabs, so that a shell in one inherits them (#636).
DATA_VARIABLES = ("GCM_DATA_DIR", "GCM_GLADE_DIR", "GCM_SCRIPTS_DIR")


def test_the_suite_does_not_inherit_the_data_paths_a_gcm_tab_sets() -> None:
    """With them inherited the suite read the running GCM's `data/`, not the checkout's.

    Run from a tab of a GCM up to 2.3.0, `doit code_check` then failed tests that pass
    without them. Nothing sets them on CI, so this passes there whatever `pytest_configure`
    does: the next test is the one that can fail there.
    """
    inherited = [name for name in DATA_VARIABLES if name in os.environ]

    assert not inherited, f"tests/conftest.py left these set for the run (#547): {inherited}"


def test_a_pytest_started_with_the_data_paths_set_runs_without_them(tmp_path: Path) -> None:
    """The test above, in a pytest of its own that is started with all three set.

    That is what the shell in a tab of a GCM up to 2.3.0 gives the suite and CI never does,
    so only a run started so fails there when the pop is dropped. The path they are set to
    exists nowhere, so nothing reads it by chance. The run goes through the real
    `tests/conftest.py`. It draws no window, so it needs no Xvfb of its own, and
    `GCM_TEST_REAL_DISPLAY` is the first of `pytest_configure`'s returns after mutmut's: a
    pop moved below any of the others fails here too.
    """
    nowhere = str(tmp_path / "no-such-data")
    environment = {
        **os.environ,
        **dict.fromkeys(DATA_VARIABLES, nowhere),
        "GCM_TEST_REAL_DISPLAY": "1",
    }
    test = test_the_suite_does_not_inherit_the_data_paths_a_gcm_tab_sets
    node = f"{Path(__file__).resolve()}::{test.__name__}"

    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "--no-cov", node],
        cwd=REPO,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "1 passed" in result.stdout, output


# --- a run with no Xvfb keeps off the developer's display (#603) -------------------------

# The start of the one line the hook prints, which the tests count.
MESSAGE_PREFIX = "GCM tests:"

CONFTEST = Path(__file__).resolve().with_name("conftest.py")
XDISPLAY = Path(__file__).resolve().with_name("xdisplay.py")


def desktop_environment(tmp_path: Path, **changes: str) -> dict[str, str]:
    """What a developer's shell on a Wayland desktop holds, with a PATH that has no Xvfb in it.

    `DISPLAY` and `WAYLAND_DISPLAY` are a GNOME session's, `GDK_BACKEND` is one a developer
    might have exported, and `PATH` names an empty folder of the test's. *changes* sets or
    adds variables. The hook is run against this dict in place of `os.environ`, and no process
    that draws is started in it as it stands: the one test that starts GTK replaces `DISPLAY`
    and gives it a runtime directory of its own.
    """
    no_tools = tmp_path / "no-tools"
    no_tools.mkdir(exist_ok=True)
    return {
        "DISPLAY": ":0",
        "WAYLAND_DISPLAY": "wayland-0",
        "GDK_BACKEND": "wayland",
        "PATH": str(no_tools),
        **changes,
    }


def run_the_hook(monkeypatch: pytest.MonkeyPatch, environment: dict[str, str]) -> None:
    """Run the real `pytest_configure` with *environment* standing in for `os.environ`.

    Only while the hook runs: the real environment is back when this returns, so what a test
    starts afterwards has nothing of the hook's in it, and no variable of the real
    environment is changed by it at any time.
    """
    with monkeypatch.context() as patched:
        patched.setattr(os, "environ", environment)
        conftest.pytest_configure(None)


def test_without_xvfb_the_hook_takes_the_desktops_display_away(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """No Xvfb: `DISPLAY` and `WAYLAND_DISPLAY` go, the backend is x11, and it says why once.

    The hook used to return at once and keep the developer's display, so the real-GTK tests
    opened their windows on the desktop (#603). `xdisplay.start` is stubbed to find no Xvfb,
    and the PATH holds none either, so this is a machine without the package, whichever
    machine runs it. The `GDK_BACKEND` a developer exported must go too, as `setdefault`
    would not take it. Dropping a pop, the pin, the message or its `file=sys.stderr` fails it.
    """
    environment = desktop_environment(tmp_path)
    monkeypatch.setattr(xdisplay, "start", lambda: None)

    run_the_hook(monkeypatch, environment)

    assert "DISPLAY" not in environment
    assert "WAYLAND_DISPLAY" not in environment
    assert environment["GDK_BACKEND"] == "x11"
    said = capsys.readouterr().err
    assert said.count(MESSAGE_PREFIX) == 1 and len(said.splitlines()) == 1, said
    assert "Xvfb is not installed" in said and "xvfb package" in said, said
    assert "GCM_TEST_REAL_DISPLAY=1" in said, said


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="the Xvfb here is a /bin/sh script, run by its executable bit",
)
def test_with_an_xvfb_that_does_not_come_up_the_message_says_that_and_not_that_it_is_missing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """`start()` is also None where Xvfb is installed and does not come up, and that is said.

    A message that said "not installed" then would send a developer to install what is
    installed (#603). `xdisplay.start` is the real one, and the Xvfb it finds is a script
    that records its run and exits at once, so every attempt gives up as an Xvfb that dies
    does. It starts no server and reaches no display, and the dict is the only environment
    the hook reads: the PATH it searches for Xvfb holds this script alone.
    """
    tools = tmp_path / "tools"
    tools.mkdir()
    ran = tmp_path / "ran"
    fake = tools / "Xvfb"
    fake.write_text(f"#!/bin/sh\necho ran >> {shlex.quote(str(ran))}\nexit 1\n", encoding="utf-8")
    fake.chmod(0o755)
    environment = desktop_environment(tmp_path, PATH=str(tools))

    run_the_hook(monkeypatch, environment)

    assert ran.is_file(), "the real start() did not run the Xvfb on the PATH"
    assert "DISPLAY" not in environment
    assert "WAYLAND_DISPLAY" not in environment
    assert environment["GDK_BACKEND"] == "x11"
    said = capsys.readouterr().err
    assert said.count(MESSAGE_PREFIX) == 1 and len(said.splitlines()) == 1, said
    assert "did not start" in said, said
    assert "not installed" not in said, said
    assert "GCM_TEST_REAL_DISPLAY=1" in said, said


@pytest.mark.parametrize(
    ("variable", "value"),
    [
        pytest.param("GCM_TEST_REAL_DISPLAY", "1", id="the-real-display-was-asked-for"),
        pytest.param("PYTEST_XDIST_WORKER", "gw0", id="a-worker-of-xdist"),
    ],
)
def test_the_hook_returns_before_it_starts_xvfb_and_leaves_the_environment_alone(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    variable: str,
    value: str,
) -> None:
    """Two returns come before the fallback: a run that asked for the display, and a worker.

    A run with `GCM_TEST_REAL_DISPLAY` set wants its desktop, so the hook must not take it
    away nor say anything. A worker has its controller's environment and the one message the
    controller printed; the hook must not start an Xvfb of its own there, as two workers
    racing for a display number is what the second return is for. `xdisplay.start` raises, so
    a fallback moved above either return fails here, whether it started an Xvfb or not.
    """
    environment = desktop_environment(tmp_path, **{variable: value})
    before = dict(environment)

    def start_must_not_run() -> None:
        raise AssertionError("the hook started an Xvfb where it returns first")

    monkeypatch.setattr(xdisplay, "start", start_must_not_run)

    run_the_hook(monkeypatch, environment)

    assert environment == before
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "")


# The tests of the pytest of its own that runs the real hook: one gated on a display as the
# repo's are, which has to skip, and one that checks what the run left in its environment.
# The gated one fails if it runs, and it draws nothing.
CHILD_TESTS = """
import os

import pytest


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display",
)
def test_that_needs_a_display():
    raise AssertionError("it ran, so the run kept a display")


def test_that_sees_no_display_and_the_x11_backend():
    assert "DISPLAY" not in os.environ
    assert "WAYLAND_DISPLAY" not in os.environ
    assert os.environ.get("GDK_BACKEND") == "x11"
"""


def a_child_run(tmp_path: Path, tests: str) -> dict[str, str]:
    """Set up a pytest of its own under a copy of `tests/conftest.py`, and give its environment.

    `tmp_path` gets the copy of `tests/conftest.py`, a `tests` package holding the copy of
    `tests/xdisplay.py` it imports, and `test_child.py`, written from the `tests` given.
    What comes back is this process's environment, less what would make the child another
    run: every `PYTEST_` variable, so the child is no xdist worker, and takes no option from
    this run's environment, its plugin options being `plugin_options()`, which the caller
    gives it (#671); `GCM_TEST_REAL_DISPLAY` and `MUTANT_UNDER_TEST`, which end the hook
    early; and `GDK_BACKEND`, which this process has pinned if its own run started an Xvfb:
    passed on, it would let the child's check of the pin pass without the hook.
    `XDG_RUNTIME_DIR` is dropped beside them: the child runs no GTK, but no compositor's
    socket should be in its reach. The PATH is this process's own.
    """
    shutil.copy(CONFTEST, tmp_path / "conftest.py")
    # conftest.py imports `tests.xdisplay`, so the copy needs a `tests` package to find it in.
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "__init__.py").touch()
    shutil.copy(XDISPLAY, tmp_path / "tests" / "xdisplay.py")
    (tmp_path / "test_child.py").write_text(tests, encoding="utf-8")
    return {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("PYTEST_")
        and key not in {"GCM_TEST_REAL_DISPLAY", "MUTANT_UNDER_TEST", "GDK_BACKEND"}
        and key != "XDG_RUNTIME_DIR"
    }


def run_a_pytest_without_xvfb(
    tmp_path: Path, options: list[str]
) -> subprocess.CompletedProcess[str]:
    """Run `CHILD_TESTS` under a copy of the real `tests/conftest.py`, on a PATH with no Xvfb.

    The environment is `a_child_run`'s, but for its PATH, which names an empty folder, and
    `DISPLAY` and `WAYLAND_DISPLAY`, which are stand-ins that name nothing.
    """
    environment = a_child_run(tmp_path, CHILD_TESTS)
    no_tools = tmp_path / "no-tools"
    no_tools.mkdir()
    environment.update(
        PATH=str(no_tools), DISPLAY="unix:4242", WAYLAND_DISPLAY="gcm-test-no-such-wayland"
    )
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            # The child reads no pyproject.toml, so it is given the plugin options of GCM's
            # addopts (#252, #671).
            *plugin_options(),
            "-rs",
            *options,
            "test_child.py",
        ],
        cwd=tmp_path,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


@pytest.mark.parametrize(
    "options", [pytest.param([], id="plain"), pytest.param(["-n", "2"], id="xdist")]
)
def test_a_pytest_with_no_xvfb_skips_what_needs_a_display_and_says_why_once(
    tmp_path: Path, options: list[str]
) -> None:
    """The real hook, in a pytest of its own: the gated test skips, and the message is one.

    The run is given stand-ins for the developer's display, and no Xvfb on its PATH. With
    xdist the controller configures first and the workers inherit what it did, so the
    message comes once, not once for each worker, and the workers' gated test skips on the
    cleared variables they were given. A worker that printed would make it three.
    """
    if options:
        pytest.importorskip("xdist")

    result = run_a_pytest_without_xvfb(tmp_path, options)

    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "1 passed, 1 skipped" in result.stdout, output
    assert "needs a display" in result.stdout, output
    assert result.stderr.count(MESSAGE_PREFIX) == 1, output


# The tests of the pytest that is killed, which holds each Xvfb it started until it is: the
# run's own, which the hook starts, and one a test starts for itself. A plain run holds in its
# first test. xdist gives two tests to two workers in turn, and each holds in its one.
HOLDING_TESTS = """
import os
import time
from pathlib import Path

import pytest

from tests import xdisplay


@pytest.mark.parametrize("worker", [1, 2])
def test_that_holds_its_displays(worker):
    displays = f"{os.environ['DISPLAY']} {xdisplay.start()[1]}"
    name = os.environ.get("PYTEST_XDIST_WORKER", "plain")
    part = Path(__file__).with_name(f"{name}.part")
    part.write_text(displays, encoding="utf-8")
    part.rename(part.with_suffix(".held"))
    time.sleep(120)
"""


@needs_xvfb
@needs_setpriv
@pytest.mark.parametrize(
    ("options", "holders"),
    [pytest.param([], 1, id="plain"), pytest.param(["-n", "2"], 2, id="xdist")],
)
def test_a_pytest_ended_with_sigkill_leaves_no_xvfb(
    tmp_path: Path, options: list[str], holders: int
) -> None:
    """A pytest killed outright takes each Xvfb that it, or a worker of it, started (#628).

    `pytest_unconfigure` stopped the run's Xvfb on every end but a SIGKILL or the OOM killer's,
    which ran nothing, so the server stayed up with its lock and its display number. The real
    hook starts one in a pytest of its own, and each holder starts another from a test, as a
    worker does for a private display. Once every holder is holding, the run is killed, and
    `left_behind` must find that none of those servers is running or has left its lock. The
    last takes xdist's workers, which end some seconds after their controller, and their own
    servers with them.
    """
    if options:
        pytest.importorskip("xdist")
    environment = a_child_run(tmp_path, HOLDING_TESTS)
    output = tmp_path / "output.txt"
    with output.open("wb") as stream:
        run = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "pytest",
                "-p",
                "no:cacheprovider",
                *plugin_options(),
                *options,
                "test_child.py",
            ],
            cwd=tmp_path,
            env=environment,
            stdout=stream,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    servers: dict[int, int] = {}
    left: list[str] = []
    try:
        deadline = time.monotonic() + 60
        held = sorted(tmp_path.glob("*.held"))
        while len(held) < holders and run.poll() is None and time.monotonic() < deadline:
            time.sleep(0.05)
            held = sorted(tmp_path.glob("*.held"))
        said = output.read_text(encoding="utf-8", errors="replace")
        assert len(held) == holders, f"{len(held)} of {holders} held; the run said:\n{said}"
        # The run's display is in every file: a set counts it once.
        numbers = {
            int(display.removeprefix(":"))
            for path in held
            for display in path.read_text(encoding="utf-8").split()
        }
        for number in sorted(numbers):
            pid = xdisplay.holder(xdisplay.lock_file(number))
            assert pid is not None, f"the lock of :{number} names no process; the run said:\n{said}"
            servers[number] = pid
        assert len(servers) == 1 + holders, f"one for the run and one for each holder: {servers}"
        run.kill()
        left = left_behind(servers, 30)
    finally:
        # The run is not reaped before this, so that its number is still its own, the group's
        # too, and what the run left in its group, a worker or a server, goes by SIGTERM.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(run.pid, signal.SIGTERM)
        run.wait()
        left_behind(servers, 10)
    assert left == [], f"left by a pytest killed outright: {left}"


@dataclass
class Connections:
    """How many connections a `listening_on` socket has taken."""

    count: int = 0


@contextlib.contextmanager
def listening_on(path: Path) -> Iterator[Connections]:
    """Listen on a unix socket at *path*, taking each connection and closing it at once.

    It stands where a Wayland compositor's socket would, so that a GTK process looking for
    one is seen doing it. Leaving the block ends the thread only once the connections still
    queued are taken, so the count is final then.
    """
    connections = Connections()
    stop = threading.Event()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
        server.bind(str(path))
        server.listen(16)
        server.settimeout(0.05)

        def serve() -> None:
            while True:
                try:
                    connection, _address = server.accept()
                except TimeoutError:
                    if stop.is_set():
                        return
                    continue
                connections.count += 1
                connection.close()

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            yield connections
        finally:
            stop.set()
            thread.join()


# What GDK 3 does with the environment the hook leaves: it opens a display, or fails to.
GTK_CHILD = """
import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gtk

print(f"GTK initialized: {Gtk.init_check()[0]}")
"""


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="a unix socket in a runtime directory of mode 0700 is POSIX",
)
def test_gtk_in_the_environment_the_hook_leaves_makes_no_connection_to_a_wayland_socket(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The backend pin is what keeps GDK 3 off a Wayland session, not the two pops (#603).

    With `DISPLAY` and `WAYLAND_DISPLAY` both unset and `GDK_BACKEND` unset, a GTK 3 process
    still connected to `$XDG_RUNTIME_DIR/wayland-0`, libwayland's default name. This starts
    one in the environment the hook leaves, and counts its connections to a `wayland-0` of
    the test's own, in a runtime directory of its own. No real display is in reach:
    `DISPLAY` is a stand-in that names nothing, `WAYLAND_DISPLAY` names the scratch socket,
    and the child has no session bus. It fails on a hook that pops the two and pins nothing,
    saying how many connections were made.
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    runtime = tmp_path / "rt"
    runtime.mkdir(mode=0o700)
    home = tmp_path / "home"
    home.mkdir()
    environment = desktop_environment(tmp_path, DISPLAY="unix:4242", XDG_RUNTIME_DIR=str(runtime))
    # A developer's shell on a GNOME session exports no GDK_BACKEND: that is the case that
    # was measured, and the one a hook that only pops the two variables fails.
    del environment["GDK_BACKEND"]
    monkeypatch.setattr(xdisplay, "start", lambda: None)

    run_the_hook(monkeypatch, environment)

    # Whatever the hook did, nothing the child can reach is real.
    reachable = {"PATH", "XDG_RUNTIME_DIR", "GDK_BACKEND", "DISPLAY", "WAYLAND_DISPLAY"}
    assert environment["XDG_RUNTIME_DIR"] == str(runtime)
    assert set(environment) <= reachable
    assert environment.get("DISPLAY", "unix:4242") == "unix:4242"
    assert environment.get("WAYLAND_DISPLAY", "wayland-0") == "wayland-0"
    with listening_on(runtime / "wayland-0") as wayland:
        result = subprocess.run(
            [sys.executable, "-c", GTK_CHILD],
            env={**environment, "HOME": str(home)},
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    output = f"stdout: {result.stdout!r}\nstderr: {result.stderr!r}"
    assert wayland.count == 0, f"GTK connected to wayland-0 {wayland.count} times\n{output}"
    # That it ran and found no display, so a failed import cannot pass for this.
    assert "GTK initialized: False" in result.stdout, output

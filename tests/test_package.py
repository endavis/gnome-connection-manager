"""Package-level integration tests for lightweight modules."""

from __future__ import annotations

import os
import pwd
import sys
import types

import pytest

import gnome_connection_manager
from gnome_connection_manager import __main__ as gcm_entrypoint
from tests.scenario import glib_complaints, run_script
from tests.test_config import RefusalDialog
from tests.test_i18n import german_catalog, german_text


def test_package_exports_run_from_main_module() -> None:
    from gnome_connection_manager import main as gcm_main

    assert gnome_connection_manager.run is gcm_main.run
    assert "run" in gnome_connection_manager.__all__


def test_main_dunder_module_invokes_run(monkeypatch: pytest.MonkeyPatch) -> None:
    captured = {}

    def fake_run(argv: list[str]) -> int:
        captured["argv"] = list(argv)
        return 123

    monkeypatch.setattr("gnome_connection_manager.main.run", fake_run)

    result = gcm_entrypoint.main()

    assert result == 123
    assert captured["argv"] == sys.argv


# -- importing the app must not block or exit (#118) -------------------------

_IMPORT_PROBE = """
import os, sys, tempfile
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
# No expect on PATH, and no display: the two conditions that used to hang the import.
os.environ["PATH"] = tempfile.mkdtemp()
os.environ.pop("DISPLAY", None); os.environ.pop("WAYLAND_DISPLAY", None)
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gnome_connection_manager import app
print("IMPORT-OK", callable(app.require_expect))
"""


def test_importing_the_app_neither_blocks_nor_exits() -> None:
    """The import used to run an expect check and report it with a modal dialog.

    `Gtk.MessageDialog.run()` waits for a button, so importing the module with nobody at
    the screen never returned, and `sys.exit(1)` on the failure path meant importing it
    could end the interpreter. It presented as CI taking seven minutes rather than as an
    error: every test importing the module in a subprocess sat on an invisible dialog
    until its own timeout.

    The timeout here is the assertion. If the import blocks again, this fails rather than
    hanging the suite.
    """
    run_script(_IMPORT_PROBE, timeout=60, word="IMPORT-OK True")


def test_require_expect_reports_on_stderr_when_there_is_no_display(monkeypatch, capsys) -> None:
    """With no display there is nobody to click OK, so the dialog would be a hang."""
    import gnome_connection_manager.app as app_mod

    monkeypatch.setattr(app_mod, "expect_is_installed", lambda: False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    with pytest.raises(SystemExit) as exit_info:
        app_mod.require_expect()

    assert exit_info.value.code == 1
    assert "install expect" in capsys.readouterr().err


def test_require_expect_says_it_in_the_users_language_on_stderr(
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The message and its advice were English under every locale (#639). Both are the
    catalog's now, and the command in the advice stays as it is typed: no catalog
    translates it.

    German is `app_module._`, so that the machine's own locale decides nothing.
    """
    monkeypatch.setattr(app_module, "_", german_catalog().gettext)
    monkeypatch.setattr(app_module, "expect_is_installed", lambda: False)
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    with pytest.raises(SystemExit) as exit_info:
        app_module.require_expect()

    message = german_text("You must install expect")
    advice = german_text("Install it with: {}").format("sudo apt install expect")
    assert exit_info.value.code == 1
    assert capsys.readouterr().err == f"{message}. {advice}\n"


def test_require_expect_says_it_in_the_users_language_in_a_dialog(
    app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With a display the message is a dialog's text, in the catalog's language (#639)."""
    monkeypatch.setattr(app_module, "_", german_catalog().gettext)
    monkeypatch.setattr(app_module, "expect_is_installed", lambda: False)
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)

    with pytest.raises(SystemExit) as exit_info:
        app_module.require_expect()

    assert exit_info.value.code == 1
    [dialog] = RefusalDialog.shown
    assert dialog.text == german_text("You must install expect")


# -- the shell a local console runs where SHELL is unset (#544) --------------


def _login_shell() -> str:
    """What `local_shell` gives where `SHELL` is unset: the shell of this user's passwd
    entry, or /bin/sh where there is no entry or its shell field is empty."""
    try:
        return pwd.getpwuid(os.getuid()).pw_shell or "/bin/sh"
    except KeyError:
        return "/bin/sh"


def _answer_passwd(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType, shell: str | None
) -> list[int]:
    """Make the app's `pwd.getpwuid` answer with a passwd entry whose shell field is
    `shell`, or raise the KeyError it raises for a uid passwd has no line for when `shell`
    is None. The list returned gets each uid it is asked for."""
    asked: list[int] = []

    def getpwuid(uid: int) -> types.SimpleNamespace:
        asked.append(uid)
        if shell is None:
            raise KeyError(f"getpwuid(): uid not found: {uid}")
        return types.SimpleNamespace(pw_shell=shell)

    monkeypatch.setattr(app_module.pwd, "getpwuid", getpwuid)
    return asked


def test_a_local_console_runs_shell_where_it_is_set(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """Where `SHELL` is set the console runs it, as it did before #544, and the passwd entry
    is not read: a wrapper given as `SHELL` stays the shell."""
    asked = _answer_passwd(monkeypatch, app_module, "/bin/dash")

    assert app_module.local_shell({"SHELL": "/usr/bin/zsh"}) == "/usr/bin/zsh"
    assert asked == [], "the passwd entry was read although SHELL is set"


def test_a_local_console_runs_the_passwd_shell_where_shell_is_unset(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """Under `env -i`, with no `SHELL`, GCM stopped at import with `KeyError: 'SHELL'`
    (#544). The console runs the shell of the user's passwd entry now."""
    _answer_passwd(monkeypatch, app_module, "/bin/dash")

    assert app_module.local_shell({}) == "/bin/dash"


def test_an_empty_shell_counts_as_unset(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """`SHELL=` names no program, so it is read as unset."""
    _answer_passwd(monkeypatch, app_module, "/bin/dash")

    assert app_module.local_shell({"SHELL": ""}) == "/bin/dash"


def test_a_uid_passwd_has_no_line_for_runs_bin_sh(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """Measured, `getent passwd 54321` found no line and `pwd.getpwuid(54321)` raised
    `KeyError`: not every uid has an entry to read the shell from (#544)."""
    _answer_passwd(monkeypatch, app_module, None)

    assert app_module.local_shell({}) == "/bin/sh"


def test_an_empty_shell_field_in_the_passwd_entry_means_bin_sh(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """passwd(5): "If this field is empty, it defaults to the value /bin/sh." """
    _answer_passwd(monkeypatch, app_module, "")

    assert app_module.local_shell({}) == "/bin/sh"


def test_the_passwd_entry_read_is_the_real_uids(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """The entry is looked up by the real uid, `os.getuid()`."""
    asked = _answer_passwd(monkeypatch, app_module, "/bin/dash")
    monkeypatch.setattr(app_module.os, "getuid", lambda: 4242)

    assert app_module.local_shell({}) == "/bin/dash"
    assert asked == [4242]


def test_a_shell_is_passed_on_where_the_environment_has_none(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """The programs GCM starts inherit its environment, and bash does not export the `SHELL`
    it sets, so with none in GCM's own the programs in a console saw none (#559). The value
    is the shell the console runs, the module's `SHELL`, and not one worked out again."""
    monkeypatch.setattr(app_module, "SHELL", "/opt/probe/shell")
    environ: dict[str, str] = {}

    app_module.pass_shell_on(environ)

    assert environ == {"SHELL": "/opt/probe/shell"}


def test_an_empty_shell_is_passed_on_too(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """`SHELL=` names no program and `local_shell` reads it as unset, so it is filled as an
    unset one is. `os.environ.setdefault` alone would keep it."""
    monkeypatch.setattr(app_module, "SHELL", "/opt/probe/shell")
    environ = {"SHELL": ""}

    app_module.pass_shell_on(environ)

    assert environ == {"SHELL": "/opt/probe/shell"}


def test_a_shell_given_is_left_as_it_is(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """A `SHELL` given stays, a wrapper among them, and nothing else is touched: the
    programs GCM starts see it as they did before #559."""
    monkeypatch.setattr(app_module, "SHELL", "/opt/probe/shell")
    environ = {"SHELL": "/usr/bin/zsh", "HOME": "/h"}

    app_module.pass_shell_on(environ)

    assert environ == {"SHELL": "/usr/bin/zsh", "HOME": "/h"}


def test_main_gives_the_programs_it_starts_shell_where_it_is_unset(
    monkeypatch: pytest.MonkeyPatch, app_module: types.ModuleType
) -> None:
    """`main()` passes the shell on before its first step: `require_expect` starts a program
    of its own, `expect -v`, and the programs GCM starts inherit its environment (#559)."""
    # Both calls, in this order: `setenv` records what was there, so that `main()`'s write is
    # undone at teardown, whatever it was. A bare `delenv("SHELL", raising=False)` records
    # nothing where `SHELL` is absent, and `main()`'s would stay in the pytest process.
    monkeypatch.setenv("SHELL", "")
    monkeypatch.delenv("SHELL")
    seen: list[str | None] = []

    def stop() -> None:
        seen.append(os.environ.get("SHELL"))
        raise SystemExit(1)

    def never_built() -> None:
        pytest.fail("main() built the application")

    monkeypatch.setattr(app_module, "require_expect", stop)
    monkeypatch.setattr(app_module, "GcmApplication", never_built)

    with pytest.raises(SystemExit):
        app_module.main(["gcm"])

    assert seen == [app_module.SHELL]


_NO_SHELL_PROBE = """
import os, sys, tempfile
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
os.environ.pop("SHELL", None)
from gnome_connection_manager import app
print("SHELL-IS", app.SHELL)
"""


def test_the_app_imports_without_shell() -> None:
    """The import stopped with `KeyError: 'SHELL'` where `SHELL` was unset, as under
    `env -i`, and `gnome-connection-manager` exited before any window opened (#544). The
    shell is the passwd entry's now. The import opens no window, so this needs no display."""
    result = run_script(_NO_SHELL_PROBE, timeout=60, word=None)

    assert f"SHELL-IS {_login_shell()}" in result.stdout.splitlines()


# GCM opens a local console as it starts, and nothing is typed or clicked. The script waits
# on conditions, each with a deadline, never on a pause of a fixed length.
_LOCAL_CONSOLE_SCRIPT = r"""
import faulthandler, os, sys, tempfile, time
faulthandler.dump_traceback_later(60, exit=True)
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
os.environ.pop("SHELL", None)
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app

def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        Gtk.main_iteration_do(False)
        time.sleep(0.005)
    return condition()

def program_of(pid):
    # What /proc says the process runs, its argv[0]: None once there is no such process, and
    # "" where its command line reads empty.
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            return handle.read().split(b"\0")[0].decode()
    except OSError:
        return None

app.conf.CHECK_UPDATES = False
# The startup console, with no relay between GCM and its shell: with either option on, the
# child would be the relay's Python.
app.conf.STARTUP_LOCAL = True
app.conf.OSC52_ENABLED = 0
app.conf.RAW_SESSION_LOG = 0
app.wMain = app.Wmain(application=None)

notebook = app.wMain.nbConsole
assert notebook.get_n_pages() == 1, "expected the startup console, found %d tabs" % (
    notebook.get_n_pages())
terminal = app.page_terminal(notebook.get_nth_page(0))
assert terminal is not None, "the startup console holds no terminal"
assert until(lambda: getattr(terminal, "child_pid", None)), "the console started no process"
pid = terminal.child_pid

# The console runs `env -u VIRTUAL_ENV <shell>` and env execs the shell, so the process is
# env first and the shell after. A command line that reads empty is no more the shell's than
# env's, so it is waited out too, up to the deadline. A process that is gone is not waited for.
programs = []
def shell_started():
    programs.append(program_of(pid))
    return programs[-1] not in ("env", "")

assert until(shell_started), "the console's process %d was not the shell after 10 s: %r" % (
    pid, programs[-3:])
assert programs[-1], "the console's process %d has ended" % pid
print("SHELL-RAN", programs[-1])
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs an X server")
def test_a_local_console_runs_the_login_shell_without_shell_against_real_gtk() -> None:
    """GCM opens a local console as it starts. With `SHELL` unset its process, once
    `env -u VIRTUAL_ENV` has started the shell, is the shell of the user's passwd entry
    (#544). Before, GCM stopped at import and opened no console at all."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = run_script(
        _LOCAL_CONSOLE_SCRIPT,
        env={**os.environ, "GDK_BACKEND": "x11"},
        timeout=90,
        word="SHELL-RAN",
    )

    assert f"SHELL-RAN {_login_shell()}" in result.stdout.splitlines()
    assert glib_complaints(result.stderr) == []


# The same console, and a program typed into it. What `printenv SHELL` prints there is what
# the programs GCM starts see. `main()` opens the application's window, so the scenario makes
# `main()`'s first call itself and builds the window as the script above does. It prints no
# `SHELL-RAN`: the passwd shell is in stdout whether or not `pass_shell_on` did its work.
_LOCAL_CONSOLE_PROGRAM_SCRIPT = r"""
import faulthandler, os, shlex, sys, tempfile, time
faulthandler.dump_traceback_later(60, exit=True)
home = tempfile.mkdtemp()
os.environ["HOME"] = home; sys.argv = ["gcm"]
os.environ.pop("SHELL", None)
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app

def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        Gtk.main_iteration_do(False)
        time.sleep(0.005)
    return condition()

def program_of(pid):
    # What /proc says the process runs, its argv[0]: None once there is no such process, and
    # "" where its command line reads empty.
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            return handle.read().split(b"\0")[0].decode()
    except OSError:
        return None

app.pass_shell_on(os.environ)
app.conf.CHECK_UPDATES = False
# With no relay between GCM and its shell, as in the script above.
app.conf.STARTUP_LOCAL = True
app.conf.OSC52_ENABLED = 0
app.conf.RAW_SESSION_LOG = 0
app.wMain = app.Wmain(application=None)

notebook = app.wMain.nbConsole
assert notebook.get_n_pages() == 1, "expected the startup console, found %d tabs" % (
    notebook.get_n_pages())
terminal = app.page_terminal(notebook.get_nth_page(0))
assert terminal is not None, "the startup console holds no terminal"
assert until(lambda: getattr(terminal, "child_pid", None)), "the console started no process"
pid = terminal.child_pid

# `env -u VIRTUAL_ENV <shell>`: env first and the shell after, as in the script above.
programs = []
def shell_started():
    programs.append(program_of(pid))
    return programs[-1] not in ("env", "")

assert until(shell_started), "the console's process %d was not the shell after 10 s: %r" % (
    pid, programs[-3:])
assert programs[-1], "the console's process %d has ended" % pid

# The redirection creates the file before printenv writes to it, so it is END, written after
# printenv has ended, that is waited for. The line uses no `$?`, so that it runs in any
# login shell.
seen = os.path.join(home, "shell-seen")
quoted = shlex.quote(seen)
app.vte_feed(terminal, "printenv SHELL > %s; echo END >> %s\r" % (quoted, quoted))

def lines_written():
    try:
        with open(seen) as handle:
            return handle.read().splitlines()
    except OSError:
        return []

assert until(lambda: "END" in lines_written()), (
    "printenv had not ended after 10 s, the file holds %r" % lines_written())
lines = lines_written()
for line in lines[:lines.index("END")]:
    print("SHELL-SEEN", line)
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs an X server")
def test_a_local_consoles_programs_see_shell_without_it_against_real_gtk() -> None:
    """The console runs the passwd shell where `SHELL` is unset (#544), and `printenv SHELL`
    typed into it prints that shell once `main()`'s first call has been made: bash does not
    export the `SHELL` it sets, so before #559 the programs in the console saw none."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = run_script(
        _LOCAL_CONSOLE_PROGRAM_SCRIPT,
        env={**os.environ, "GDK_BACKEND": "x11"},
        timeout=90,
        word="SHELL-SEEN",
    )

    assert f"SHELL-SEEN {_login_shell()}" in result.stdout.splitlines()
    assert glib_complaints(result.stderr) == []

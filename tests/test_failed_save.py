"""A save that fails is told to the person, and Quit still works (#600).

`writeConfig` raises where the disk or the folder refuses gcm.conf. Nothing said so: a
traceback on standard error, a host dialog that stayed open after OK, and a Quit that ended
nothing, so that a host just added was lost with the window. `save_changes` and
`save_before_quit` (app.py) are now what every caller saves through, and `try_save` is what
they and the window's close call. Each caller follows something the person did, bar the one
save GCM makes by itself, as its window closes: that one only logs, since nobody may be
there to answer a message, and GCM ends whatever it raised.

Three kinds of test:

- the real `writeConfig`, against a configuration folder it cannot write (mode 0500), against
  a disk that takes no byte (a limit of 0 on the size of a file this process may write), and
  against a character UTF-8 cannot hold, a lone surrogate, through the functions that tell the
  person, with what the folder holds as it was after each (#616);
- the order each caller saves in, with `writeConfig` and the dialog it follows made to say
  which came first;
- the real GTK, in a process of its own on the suite's display: the host dialog, Preferences
  and Quit, against a folder GCM cannot write, as a person would press them.
"""

from __future__ import annotations

import ast
import errno
import json
import logging
import os
import resource
import subprocess
import sys
import types
from pathlib import Path

import pytest

from tests.test_config import RefusalDialog, _wmain_that_saves, saved_sections
from tests.test_connections import glib_complaints
from tests.test_wconfig import (
    CheckButtonStub,
    ComboBoxStub,
    DonateButton,
    EntryStub,
    SpinButtonStub,
    WmainStub,
    make_wconfig,
)
from tests.test_whost import make_whost
from tests.test_wmain import DROP, aim, drag_recorders, drawn_tree, drop_here, make_host

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "src" / "gnome_connection_manager" / "app.py"

# The three messages' English, as app.py has them. A test that draws the message through the
# stubbed gi compares with `app_module._(...)` of these, as the locale it runs in may
# translate; the scenario runs in C.UTF-8, which GCM never translates.
FAILED = "GCM could not save its configuration."
KEPT = (
    "Your changes are lost when GCM closes unless a later save works. GCM saves everything "
    "again at your next change and when you quit."
)
ASKED = "If you quit now, what you changed since the last save that worked is lost. Quit anyway?"


class Message(RefusalDialog):
    """A message dialog as `msgbox` and `msgconfirm` draw it, answered with `answer` when run.

    RefusalDialog records the text, the type, the parent and the second text, and keeps each
    one run in `RefusalDialog.shown`. `test_the_message_fake_matches_real_gtk` holds what this
    offers to the real Gtk.MessageDialog.
    """

    answer: object = None

    def set_icon_from_file(self, *_args: object, **_kwargs: object) -> None:
        pass

    def run(self) -> object:
        super().run()
        return self.answer


@pytest.fixture
def shown(app_module, monkeypatch):
    """The messages GCM draws, in order: each answered OK, and recorded by `Message`."""
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(Message, "answer", app_module.Gtk.ResponseType.OK)
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", Message)
    return RefusalDialog.shown


def test_the_message_fake_matches_real_gtk() -> None:
    """conftest stubs all of gi, so the fake could offer methods GTK does not have."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for name in ("format_secondary_text", "set_icon_from_file", "run", "destroy"):
        assert hasattr(Gtk.MessageDialog, name), f"Gtk.MessageDialog has no {name}"


def test_a_message_without_a_second_text_draws_none(app_module, shown) -> None:
    """Every message GCM showed before this one has no `detail`, and gives GTK none."""
    app_module.msgbox("plain")
    app_module.msgconfirm("plain?")

    assert [(message.text, message.detail) for message in shown] == [
        ("plain", None),
        ("plain?", None),
    ]


# -- the real writeConfig, made to fail ---------------------------------------------------


def real_wmain(app_module, monkeypatch):
    """A Wmain with the real `writeConfig`, over the configuration folder the module chose.

    The folder is made, as main() makes it, and `updateTree` is the only part of the window
    a folder edit needs besides.
    """
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})
    wmain = _wmain_that_saves(app_module)
    wmain.updateTree = lambda: None
    Path(app_module.CONFIG_DIR).mkdir(parents=True)
    return wmain


def refuse_the_folder(folder: Path) -> int:
    """A configuration folder GCM may not write in: no file can be made in it."""
    folder.chmod(0o500)
    return errno.EACCES


def allow_the_folder(folder: Path) -> None:
    folder.chmod(0o700)


# The limit on a file's size this process started with, which `make_room` puts back.
FILE_SIZE = resource.getrlimit(resource.RLIMIT_FSIZE)


def fill_the_disk(folder: Path) -> int:
    """A disk that takes no more: a file can be made in the folder, and no byte of it written.

    The limit is this process's own, on the size of a file, so whichever file GCM makes in the
    folder is the one that fails, whatever it is called. It is 0 and no other number, as a write
    that fits in part returns the bytes that did, with no error. CPython ignores SIGXFSZ, so the
    write raises an `OSError` and the process goes on.
    """
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, FILE_SIZE[1]))
    return errno.EFBIG


def make_room(folder: Path) -> None:
    resource.setrlimit(resource.RLIMIT_FSIZE, FILE_SIZE)


def listing(folder: Path) -> dict[str, bytes]:
    """What `folder` holds: each file's name and bytes, and a folder's name with a `/` and no
    bytes. A save or an export that fails leaves it as it was, so a file it left behind is a
    name more."""
    found: dict[str, bytes] = {}
    for entry in sorted(folder.iterdir()):
        if entry.is_dir():
            found[f"{entry.name}/"] = b""
        else:
            found[entry.name] = entry.read_bytes()
    return found


# Run as a user other than root, which a folder's mode does not bind, and not on Windows,
# which has neither mode bits nor a limit on a file's size. CI runs as neither.
CAUSES = [
    pytest.param(
        refuse_the_folder,
        allow_the_folder,
        id="a folder GCM may not write in",
        marks=pytest.mark.skipif(
            sys.platform == "win32" or os.geteuid() == 0,
            reason="a folder's mode bits are POSIX behaviour, and root is not bound by them",
        ),
    ),
    pytest.param(
        fill_the_disk,
        make_room,
        id="a full disk",
        marks=pytest.mark.skipif(
            sys.platform == "win32",
            reason="a limit on a file's size is POSIX behaviour, and Windows has none",
        ),
    ),
]


@pytest.mark.parametrize(("cause", "put_right"), CAUSES)
def test_a_change_that_cannot_be_saved_is_told_and_goes_with_the_next_save(
    app_module, monkeypatch, caplog, shown, cause, put_right
) -> None:
    """Measured before the fix: the edit raised out of apply_folder_edit, and the folder was
    in the tree with no word that it was not in the file."""
    wmain = real_wmain(app_module, monkeypatch)
    # A host in the file, so that what a message or the log might quote of it is there to
    # be found.
    host = make_host(app_module)
    host.name, host.password = "leaky-name", "leaky-password"
    monkeypatch.setattr(app_module, "groups", {host.group: [host]})
    root = app_module.ROOT_FOLDER
    folder = Path(app_module.CONFIG_DIR)
    config = Path(app_module.CONFIG_FILE)
    wmain.writeConfig()
    before = config.read_bytes()
    kept = listing(folder)

    code = cause(folder)
    try:
        with caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
            made = wmain.apply_folder_edit(
                lambda: app_module.folders.add(root, "first"), root, "first"
            )
    finally:
        put_right(folder)

    assert made is True  # the edit happened, and the callers select its row
    [message] = shown
    assert message.text == app_module._(FAILED)
    assert message.message_type == app_module.Gtk.MessageType.ERROR
    file, reason, blank, advice = message.detail.split("\n")
    assert (file, blank, advice) == (app_module.CONFIG_FILE, "", app_module._(KEPT))
    assert os.strerror(code) in reason
    assert config.read_bytes() == before
    # Names and bytes: a save that fails leaves the folder as it was, and no file of its own in it.
    assert listing(folder) == kept
    [record] = [each for each in caplog.records if "Could not save" in each.getMessage()]
    assert record.levelno == logging.ERROR
    assert record.getMessage().startswith(f"Could not save {app_module.CONFIG_FILE}: ")
    assert os.strerror(code) in record.getMessage()
    for said in (message.detail, record.getMessage()):
        assert "leaky" not in said

    # What was changed is in the window still, and goes into the next save that works.
    shown.clear()
    assert wmain.apply_folder_edit(lambda: app_module.folders.add(root, "second"), root, "second")
    assert shown == []
    written = saved_sections(config)
    names = {written.get(name, "name") for name in written.sections() if name.startswith("folder ")}
    assert {"first", "second"} <= names


def test_a_character_the_encoding_lacks_is_a_failed_save_too(
    app_module, monkeypatch, caplog, shown
) -> None:
    """gcm.conf is written in UTF-8, which holds every character bar a lone surrogate, and a
    host's text can hold one: it is how Python keeps a byte of a name that is not text, and
    no encoding has it. Its error is a UnicodeError, which is no OSError."""
    wmain = real_wmain(app_module, monkeypatch)
    folder = Path(app_module.CONFIG_DIR)
    config = Path(app_module.CONFIG_FILE)
    wmain.writeConfig()
    before = config.read_bytes()
    kept = listing(folder)
    host = make_host(app_module)
    host.description = "name\udce9"
    monkeypatch.setattr(app_module, "groups", {host.group: [host]})

    with caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
        app_module.save_changes(wmain)

    [message] = shown
    assert message.text == app_module._(FAILED)
    file, reason, blank, advice = message.detail.split("\n")
    assert (file, blank, advice) == (app_module.CONFIG_FILE, "", app_module._(KEPT))
    assert "can't encode" in reason
    assert len([each for each in caplog.records if "Could not save" in each.getMessage()]) == 1
    # The earlier gcm.conf is as it was, and no cut-short file of the failed save is beside it.
    assert config.read_bytes() == before
    assert listing(folder) == kept


def test_a_fault_of_gcms_own_is_not_told_as_a_failed_save(app_module, shown) -> None:
    """Anything but a refusal by the disk or the encoding is a fault in GCM. Its text could
    quote a stored value, and a message would hide a broken save from the tests."""
    wmain = object.__new__(app_module.Wmain)

    def broken() -> None:
        raise KeyError("section")

    wmain.writeConfig = broken

    with pytest.raises(KeyError):
        app_module.save_changes(wmain)

    assert shown == []


# -- the order each caller saves in -------------------------------------------------------


def test_a_drop_is_finished_before_its_change_is_saved(monkeypatch, app_module) -> None:
    """A message that the save failed is modal, and GTK's source side gives up on a drop that
    is not finished within a short time."""
    drag_recorders(monkeypatch, app_module)
    events: list[str] = []
    monkeypatch.setattr(app_module.Gtk, "drag_finish", lambda *args: events.append("finish"))
    wmain, (web, _nas) = drawn_tree(app_module, monkeypatch, "ops/web", "home/nas")
    wmain.writeConfig = lambda: events.append("save")
    aim(wmain, "home", DROP.INTO_OR_BEFORE)

    drop_here(wmain, f"host:{web.id}")

    assert web.group == "home"
    assert events == ["finish", "save"]


@pytest.mark.parametrize("select", ["web", "prod", None], ids=["a host", "a folder", "nothing"])
def test_a_delete_that_removes_nothing_saves_nothing(monkeypatch, app_module, select) -> None:
    """It saved after the question however it was answered, and with nothing selected, so a
    save that fails would have been told for a delete that did nothing."""
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/prod/web")
    wmain.treeServers.selected = wmain.treeModel.find(select)[1] if select else None
    monkeypatch.setattr(app_module, "msgconfirm", lambda text: app_module.Gtk.ResponseType.CANCEL)

    wmain.on_btnDel_clicked(None)

    assert [host.name for hosts in app_module.groups.values() for host in hosts] == ["web"]
    assert wmain.writes == 0
    assert wmain.said == []


def saving(events, fails):
    """A `writeConfig` that notes the save, and raises as a full disk does where `fails`."""

    def write() -> None:
        events.append("save")
        if fails:
            raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    return write


def host_dialog_ok(app_module, monkeypatch, events, fails):
    """The host dialog's OK, with its window, the main window's tree and the save recording."""
    whost, closing = make_whost(app_module)
    closing.destroy = lambda: events.append("close")
    monkeypatch.setattr(app_module, "groups", {"ops": []})
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=lambda: None, writeConfig=saving(events, fails)),
        raising=False,
    )
    return whost.on_okbutton1_clicked


def preferences_ok(app_module, monkeypatch, events, fails):
    """Preferences' OK, as tests/test_wconfig.py stubs the widgets it reads."""
    for name, stub in (
        ("CheckButton", CheckButtonStub),
        ("SpinButton", SpinButtonStub),
        ("ComboBox", ComboBoxStub),
        ("Entry", EntryStub),
    ):
        monkeypatch.setattr(app_module.Gtk, name, stub, raising=False)
    wconfig, closing = make_wconfig(app_module)
    closing.destroy = lambda: events.append("close")
    wmain = WmainStub(DonateButton())
    wmain.conf = app_module.conf
    wmain.writeConfig = saving(events, fails)
    monkeypatch.setattr(app_module, "wMain", wmain, raising=False)
    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setattr(app_module, "snippets", [])
    return wconfig.on_okbutton1_clicked


@pytest.mark.parametrize("fails", [False, True], ids=["saved", "not saved"])
@pytest.mark.parametrize("dialog", [host_dialog_ok, preferences_ok], ids=["host", "preferences"])
def test_ok_closes_the_dialog_before_its_change_is_saved(
    app_module, monkeypatch, dialog, fails
) -> None:
    """So that a message that the save failed is over the main window, where the change is,
    and not over a dialog with nothing left to do in it."""
    events: list[str] = []
    monkeypatch.setattr(
        app_module, "msgbox", lambda text, parent=None, detail="": events.append("message")
    )
    press_ok = dialog(app_module, monkeypatch, events, fails)

    press_ok(None)

    assert events == (["close", "save", "message"] if fails else ["close", "save"])


# -- Quit, and the window's close ---------------------------------------------------------


def quitting(app_module, events):
    """A Wmain with no console open, whose save fails as a full disk's does."""
    wmain = object.__new__(app_module.Wmain)
    wmain.count = 0
    wmain.get_widget = lambda name: types.SimpleNamespace(get_size=lambda: (10, 20))
    wmain.writeConfig = saving(events, fails=True)
    wmain.end_sessions = lambda: events.append("end")
    wmain.quit_application = lambda: events.append("quit")
    return wmain


@pytest.mark.parametrize(
    ("answer", "ends"), [("CANCEL", False), ("OK", True)], ids=["cancel", "quit anyway"]
)
def test_quit_asks_before_anything_is_ended(app_module, monkeypatch, shown, answer, ends) -> None:
    """Cancel leaves everything as it was, so the question comes before the first session is
    ended. A save that works asks nothing, as tests/test_quit_confirm.py holds."""
    events: list[str] = []
    monkeypatch.setattr(Message, "answer", getattr(app_module.Gtk.ResponseType, answer))
    wmain = quitting(app_module, events)

    wmain.request_quit()

    assert events == (["save", "end", "quit"] if ends else ["save"])
    [question] = shown
    assert question.text == app_module._(FAILED)
    assert question.message_type == app_module.Gtk.MessageType.QUESTION
    file, reason, blank, advice = question.detail.split("\n")
    assert (file, blank, advice) == (app_module.CONFIG_FILE, "", app_module._(ASKED))
    assert os.strerror(errno.ENOSPC) in reason


def raised_by_the_save(error):
    def write() -> None:
        raise error

    return write


def raised_by_a_console_window(error):
    def destroy() -> None:
        raise error

    return destroy


@pytest.mark.parametrize(
    ("where", "error", "comes_out"),
    [
        ("save", PermissionError(errno.EACCES, "Permission denied"), None),
        ("save", KeyError("section"), KeyError),
        ("window", OSError(errno.EIO, "Input/output error"), OSError),
    ],
    ids=["a refused save", "a fault in the save", "a console window that will not close"],
)
def test_closing_the_window_ends_gcm_whatever_the_save_raises(
    app_module, caplog, shown, where, error, comes_out
) -> None:
    """The window is going already, and nobody may be there to answer a message, as at the
    end of a desktop session. A refused save is logged and nothing is shown; anything else
    is raised, but not before `quit_application` has ended the update check and the
    application."""
    events: list[str] = []
    wmain = object.__new__(app_module.Wmain)
    wmain.writeConfig = (
        raised_by_the_save(error) if where == "save" else lambda: events.append("save")
    )
    wmain.console_windows = [
        types.SimpleNamespace(
            destroy=raised_by_a_console_window(error) if where == "window" else lambda: None
        )
    ]
    wmain.quit_application = lambda: events.append("quit")

    with caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
        if comes_out is None:
            wmain.on_wMain_destroy(None)
        else:
            with pytest.raises(comes_out):
                wmain.on_wMain_destroy(None)

    assert events[-1:] == ["quit"]
    assert shown == []
    if comes_out is None:
        assert "Could not save" in caplog.text


# -- no save goes round the functions that tell the person --------------------------------


def references(tree: ast.AST, watched: set[str]) -> dict[str, set[str]]:
    """The functions each watched name is read in: as an attribute (`self.writeConfig`) or as
    a name (`try_save`), called or not. `<module>` for one outside every function."""
    found: dict[str, set[str]] = {name: set() for name in watched}

    def visit(node: ast.AST, inside: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                visit(child, child.name)
                continue
            if isinstance(child, ast.Attribute) and child.attr in watched:
                found[child.attr].add(inside)
            if isinstance(child, ast.Name) and child.id in watched:
                found[child.id].add(inside)
            visit(child, inside)

    visit(tree, "<module>")
    return found


def test_every_save_goes_through_the_functions_that_tell_the_user() -> None:
    """`writeConfig` is called by `try_save` alone, and `try_save` by the three that decide
    what is said, and by the start's save of what a load made up, which says nothing: a bare
    call again is the traceback and the dialog left open (#600)."""
    found = references(ast.parse(APP.read_text(encoding="utf-8")), {"writeConfig", "try_save"})

    assert found["writeConfig"] == {"try_save"}
    assert found["try_save"] == {
        "on_wMain_destroy",
        "save_before_quit",
        "save_changes",
        "save_what_the_load_made_up",
    }


def test_the_scan_finds_a_reference_in_a_method_a_function_and_a_module() -> None:
    source = (
        "def a():\n    controller.writeConfig()\n\n"
        "class B:\n    def c(self):\n        run(self.writeConfig)\n\n"
        "try_save(x)\n"
    )

    found = references(ast.parse(source), {"writeConfig", "try_save", "other"})

    assert found == {"writeConfig": {"a", "c"}, "try_save": {"<module>"}, "other": set()}


# -- real GTK -----------------------------------------------------------------------------

# HOME is the test's own, so that nothing here can touch a real configuration, and the folder
# is made read-only once the first save has made gcm.conf. Each message is found among the
# toplevels and answered as a person would, by the timer that runs through the modal loop.
_SCRIPT = r"""
import json, os, sys
from pathlib import Path
way, os.environ["HOME"] = sys.argv[1:3]
os.environ.pop("XDG_CONFIG_HOME", None)
sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import GLib, Gtk
from gnome_connection_manager import app

assert app.CONFIG_DIR.startswith(os.environ["HOME"]), app.CONFIG_DIR
app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
folder, stored = Path(app.CONFIG_DIR), Path(app.CONFIG_FILE)
app.configpaths.ensure(folder)
application = app.GcmApplication()
facts, answers = {"shown": [], "ended": 0, "config file": str(stored)}, []
end_sessions = app.Wmain.end_sessions

def ending(self):
    facts["ended"] += 1
    end_sessions(self)

app.Wmain.end_sessions = ending

def buttons(widget):
    found = [widget] if isinstance(widget, Gtk.Button) else []
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            found += buttons(child)
    return found

def press_ok(window):
    # The glade gives the button no id.
    [ok] = [button for button in buttons(window) if button.get_label() == "OK"]
    answers.append(Gtk.ResponseType.OK)
    ok.clicked()
    return window.get_visible()

def answer():
    # Each message shown, read and answered as a person would.
    for window in Gtk.Window.list_toplevels():
        if isinstance(window, Gtk.MessageDialog) and window.get_visible():
            over = window.get_transient_for() == app.wMain.wMain
            texts = [window.get_property(name) for name in ("text", "secondary-text")]
            facts["shown"].append([*texts, over])
            window.response(answers.pop(0))
    return True

def act():
    app.wMain.writeConfig()
    before = stored.read_text()
    folder.chmod(0o500)
    dialog = app.Whost()
    dialog.init("Work")
    dialog.txtName.set_text("box")
    dialog.txtHost.set_text("box.example")
    facts["host dialog still open"] = press_ok(dialog.get_widget("wHost"))
    facts["hosts"] = [host.name for host in app.groups["Work"]]
    if way == "quit":
        there = set(Gtk.Window.list_toplevels())
        app.wMain.on_btnConfig_clicked(None)
        [prefs] = [w for w in Gtk.Window.list_toplevels()
                   if w not in there and w.get_title() == "Preferences"]
        facts["preferences still open"] = press_ok(prefs)
        answers[:] = [Gtk.ResponseType.CANCEL]
        application.activate_action("quit", None)
        facts["after Cancel"] = [facts["ended"], app.wMain.wMain.get_visible()]
        answers.append(Gtk.ResponseType.OK)
        application.activate_action("quit", None)
    else:
        app.wMain.wMain.close()
    facts["file as it was"] = stored.read_text() == before
    return False

GLib.timeout_add(100, answer)
GLib.timeout_add(1000, act)
GLib.timeout_add_seconds(30, lambda: os._exit(7))
facts["status"] = application.run(["gcm"])
folder.chmod(0o700)
print(json.dumps(facts))
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real dialog")
@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="a folder's mode bits are POSIX behaviour, and root is not bound by them",
)
@pytest.mark.parametrize("way", ["quit", "close"])
def test_a_failed_save_against_real_gtk(way, tmp_path) -> None:
    """The host dialog's OK, Preferences' OK and Quit, or the window's close, against a
    configuration folder GCM may not write in. Before the fix the dialog stayed open and
    Quit did nothing, so the scenario ended by its own timer, with status 7."""
    pytest.importorskip("gi", reason="PyGObject not available")
    folder = tmp_path / ".config" / "gcm"
    try:
        result = subprocess.run(
            [sys.executable, "-c", _SCRIPT, way, str(tmp_path)],
            capture_output=True,
            text=True,
            cwd=REPO,
            timeout=120,
            env={**os.environ, "LC_ALL": "C.UTF-8"},
        )
    finally:
        if folder.is_dir():
            folder.chmod(0o700)

    assert result.returncode == 0, result.stderr[-3000:]
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []
    facts = json.loads(result.stdout.splitlines()[-1])
    # The test's own folder, and nothing else's.
    assert facts["config file"] == str(folder / "gcm.conf")
    assert facts["status"] == 0
    assert facts["file as it was"] is True
    assert facts["host dialog still open"] is False
    assert facts["hosts"] == ["box"]
    shown = facts["shown"]
    assert [text for text, _detail, _over in shown] == [FAILED] * len(shown)
    # Every message is over the main window, which holds what was changed.
    assert all(over for _text, _detail, over in shown), shown
    for _text, detail, _over in shown:
        file, reason, blank = detail.split("\n")[:3]
        assert (file, blank) == (facts["config file"], "")
        assert "Permission denied" in reason
    advice = [detail.split("\n", 3)[3] for _text, detail, _over in shown]
    if way == "quit":
        assert advice == [KEPT, KEPT, ASKED, ASKED]
        assert facts["preferences still open"] is False
        # Cancel ended nothing and left the window up; OK ended the sessions, once.
        assert facts["after Cancel"] == [0, True]
        assert facts["ended"] == 1
        assert result.stderr.count("Could not save") == 4
    else:
        assert advice == [KEPT]
        # The window's close asks nothing, and ends no session of its own.
        assert facts["ended"] == 0
        assert result.stderr.count("Could not save") == 2

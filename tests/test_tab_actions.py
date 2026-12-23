"""What a tab action does to a real tab, run as GCM's menus run it (#621).

Seven actions act on a tab. Each hands a method of its own to `Wmain.trigger_tab_action`, which
runs it for the tab whose menu is open, else for the tab in use. These scenarios activate the
real action as GTK does, by the tab menu's item and by `activate_action`, against real
terminals, and look at what it did. Rename's dialog is the real one. Elsewhere Clone, Close
console, the move to a window and Reconnect are run so, by a key or a menu, on the tab in use
(`tests/test_console_window.py`, `tests/test_console_keys.py`), and Reset and Clear and Rename
by their handlers, with the dialog replaced (`tests/test_shortcut_target.py`,
`tests/test_tab_pages.py`). Here an item is chosen in the menu of a tab that is not in use and,
for Reset, Reset and Clear and Rename, the action is then activated with no menu open, which
acts on the tab in use. With no tab open, none of the seven does anything.

Measured with VTE 0.76 and 0.84: both resets end what a program left on, such as the line
drawing character set, in which `qqq` is drawn as a line. Reset keeps every row, those scrolled
off included, and Reset and Clear keeps none, so each scenario fails on the other's action.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_connections import glib_complaints
from tests.test_console_window import _private_display

REPO = Path(__file__).resolve().parents[1]

_SCRIPT = r'''
import faulthandler, os, sys, time
faulthandler.dump_traceback_later(100, exit=True)
scenario, scratch = sys.argv[1], sys.argv[2]
os.environ["HOME"] = os.path.join(scratch, "home"); os.makedirs(os.environ["HOME"])
os.environ["SHELL"] = "/bin/sh"; sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import GLib, Gtk, Vte
from gnome_connection_manager import app

app.conf.STARTUP_LOCAL = False  # only the tabs each scenario opens
app.conf.CHECK_UPDATES = False
app.conf.UPDATE_TITLE = 1
# Started as GCM starts, so that a menu's item finds the application's action.
application = app.GcmApplication()
assert application.register(None)
application.activate()
w = application._controller

def pump(seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        Gtk.main_iteration_do(False)
        time.sleep(0.005)
    return condition()

def label_of(name):
    for number in range(w.nbConsole.get_n_pages()):
        label = w.nbConsole.get_tab_label(w.nbConsole.get_nth_page(number))
        if label.get_text().strip() == name:
            return label

def drawn_labels():
    pages = [w.nbConsole.get_nth_page(number) for number in range(w.nbConsole.get_n_pages())]
    return [w.nbConsole.get_tab_label(page).label.get_text().strip() for page in pages]

def terminal(name):
    return app.page_terminal(label_of(name).widget_)

def rows(name):
    """The rows of text `name` holds, those scrolled off the top included."""
    v = terminal(name)
    whole, _ = v.get_text_range_format(Vte.Format.TEXT, 0, 0, v.get_cursor_position()[1] + 1, 0)
    return (whole or "").split()

def choose(name, item):
    """Choose an item of `name`'s tab menu. GTK hides a menu before the item's action runs."""
    label_of(name).prepare_menu()
    chosen = getattr(w.popupMenuTab, item)
    assert chosen.get_visible() and chosen.is_sensitive(), item
    w.popupMenuTab.emit("hide")
    chosen.activate()
    pump()

def garble(name):
    """What a binary file printed by mistake leaves: rows of text, then letters drawn as lines."""
    text = "".join(f"KEPT-{number}\r\n" for number in range(200))
    terminal(name).feed((text + "\x1b(0qqq\r\n").encode())
    assert until(lambda: rows(name)[-1:] == ["───"]), rows(name)[-3:]

def state(name):
    """What `qqq` is drawn as in `name` now, and whether its first row is still held."""
    before = len(rows(name))
    terminal(name).feed(b"qqq\r\n")
    # VTE reads what is fed from the main loop, so wait for the row rather than for a while.
    assert until(lambda: len(rows(name)) > before), rows(name)[-3:]
    return rows(name)[-1], "KEPT-0" in rows(name)

w.addTab(w.nbConsole, app.Host("", "A"))
w.addTab(w.nbConsole, app.Host("", "B"))
# B, opened last, is the tab in use. Each shell has printed its prompt, so nothing prints later.
assert until(lambda: rows("A") and rows("B")), (rows("A"), rows("B"))
pump(0.5)
assert w.page_in_use() is label_of("B").widget_

if scenario in ("reset", "reset-and-clear"):
    item, action, kept = {
        "reset": ("mnuReset", "console-reset", True),
        "reset-and-clear": ("mnuClear", "console-reset-clear", False),
    }[scenario]
    garble("A")
    garble("B")
    # From the menu of a tab that is not in use, which is the one reset.
    choose("A", item)
    assert (state("A"), state("B")) == (("qqq", kept), ("───", True)), (state("A"), state("B"))
    # With no menu open, the tab in use.
    application.activate_action(action, None)
    pump()
    assert state("B") == ("qqq", kept), state("B")

elif scenario == "rename":
    prompts, names = [], ["first", "second"]

    def answer():
        """Type the next name in the prompt, once it is up, and press Enter in it."""
        for window in Gtk.Window.list_toplevels():
            if isinstance(window, app.EntryDialog) and window.get_visible():
                prompts.append((window.get_title(), window.entry.get_text()))
                window.entry.set_text(names[len(prompts) - 1])
                window.entry.activate()
                return False
        return True

    title = w.wMain.get_title()
    GLib.timeout_add(50, answer)
    choose("A", "mnuRename")
    assert prompts == [("Rename tab", "A")], prompts
    assert drawn_labels() == ["first", "B"], drawn_labels()
    assert w.wMain.get_title() == title, "the title names a tab that is not in use"
    # With no menu open, the tab in use, which the window's title names too.
    GLib.timeout_add(50, answer)
    application.activate_action("console-rename", None)
    assert prompts[1:] == [("Rename tab", "B")], prompts
    assert drawn_labels() == ["first", "second"], drawn_labels()
    assert w.wMain.get_title() == title.replace(" - B", " - second") != title, w.wMain.get_title()

elif scenario == "reconnect":
    kept = terminal("B").child_pid
    app.vte_feed(terminal("A"), "exit\n")
    assert until(lambda: not label_of("A").is_active), "A's shell never ended"
    choose("A", "mnuReopen")
    assert until(lambda: terminal("A").child_pid), "A was not started again"
    app.vte_feed(terminal("A"), "echo again-$((40 + 2))\n")
    assert until(lambda: "again-42" in rows("A")), rows("A")
    assert label_of("A").is_active and drawn_labels() == ["A", "B"], drawn_labels()
    assert kept and terminal("B").child_pid == kept, "B was started again"

elif scenario == "window":
    page = label_of("A").widget_
    choose("A", "mnuWindow")
    assert until(lambda: len(w.console_windows) == 1), w.console_windows
    [window] = w.console_windows
    assert window.notebook.get_children() == [page] and drawn_labels() == ["B"], drawn_labels()

elif scenario == "no-tab":
    for _tab in range(2):
        application.activate_action("console-close", None)
        pump()
    assert drawn_labels() == [] and w.page_in_use() is None, drawn_labels()
    windows = len(Gtk.Window.list_toplevels())
    for action in ("reset", "reset-clear", "clone", "rename", "reconnect", "close", "window"):
        application.activate_action("console-" + action, None)
        pump()
        assert drawn_labels() == [], (action, drawn_labels())
        assert len(Gtk.Window.list_toplevels()) == windows, (action, "opened a window")

else:
    raise SystemExit("no scenario " + scenario)
print("OK")
'''


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb for a display of its own")
@pytest.mark.parametrize(
    "scenario", ["reset", "reset-and-clear", "rename", "reconnect", "window", "no-tab"]
)
def test_a_tab_action_against_real_gtk(scenario: str, tmp_path: Path) -> None:
    pytest.importorskip("gi", reason="PyGObject not available")
    process, display = _private_display()
    environment = dict(os.environ, DISPLAY=display, GDK_BACKEND="x11")
    for name in ("WAYLAND_DISPLAY", "GDK_SCALE", "GDK_DPI_SCALE", "XDG_CONFIG_HOME"):
        environment.pop(name, None)
    try:
        result = subprocess.run(
            [sys.executable, "-c", _SCRIPT, scenario, str(tmp_path)],
            capture_output=True,
            text=True,
            cwd=REPO,
            env=environment,
            timeout=120,
        )
    finally:
        process.terminate()
        process.wait()

    assert result.returncode == 0, result.stderr[-3000:] + result.stdout[-1500:]
    assert "OK" in result.stdout
    # PyGObject prints what a signal handler raises, and carries on.
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []

"""The server tree's tooltip shows a host as it was typed (#620).

Each scenario runs against real GTK in a process of its own, on an Xvfb of its own, with the
pointer moved onto the host's row through XTest: what is checked is the text of the tooltip
window GTK draws, not the markup GCM built. A `&` or a `<` in that markup, as GCM once built it,
made GTK draw an empty tooltip and warn on stderr.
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
import ctypes, faulthandler, os, sys, time
faulthandler.dump_traceback_later(100, exit=True)
scenario, scratch = sys.argv[1], sys.argv[2]
os.environ["HOME"] = os.path.join(scratch, "home")
os.makedirs(os.environ["HOME"], exist_ok=True)
os.environ.pop("XDG_CONFIG_HOME", None)
os.environ["SHELL"] = "/bin/sh"
sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app

app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
application = app.GcmApplication()
assert application.register(None)
application.activate()
w = application._controller
shown = []
app.msgbox = shown.append

def pump(seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

def until(condition, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        Gtk.main_iteration_do(False)
        time.sleep(0.005)
    return condition()

def pointer():
    """Real motion, through XTest, on the scenario's own display."""
    x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
    xtst = ctypes.cdll.LoadLibrary("libXtst.so.6")
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    xtst.XTestFakeMotionEvent.argtypes = [
        ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong
    ]
    display = x11.XOpenDisplay(None)
    assert display, "no connection to the display for XTest"

    def move(x, y):
        xtst.XTestFakeMotionEvent(display, -1, int(x), int(y), 0)
        x11.XFlush(display)

    return move

move = pointer()

def hover(name):
    """Bring the pointer onto the row called `name`, as a person's comes to it."""
    rows = []
    w.treeModel.foreach(lambda model, path, it: rows.append((model.get_value(it, 0), path.copy())))
    found = [path for row, path in rows if row == name]
    assert found, [row for row, path in rows]
    area = w.treeServers.get_cell_area(found[0], w.treeServers.get_column(0))
    _, x, y = w.treeServers.get_bin_window().get_origin()
    # In the part of the row in sight: the tree is narrower than a long name, and the middle of
    # its row can be past the pane's edge.
    x += min(area.x + area.width // 2, w.treeServers.get_allocated_width() // 2)
    y += area.y + area.height // 2
    move(x - 30, y)
    pump(0.1)
    move(x, y)

def tooltip():
    """The text of each label of the tooltip on the screen, or None."""
    for window in Gtk.Window.list_toplevels():
        if window.get_visible() and window.__gtype__.name == "GtkTooltipWindow":
            labels, pending = [], [window]
            while pending:
                widget = pending.pop()
                if isinstance(widget, Gtk.Label):
                    labels.append(widget.get_text())
                if isinstance(widget, Gtk.Container):
                    pending.extend(widget.get_children())
            return labels
    return None

def shows(host):
    """What the tooltip of `host`, alone in a folder of the tree, says."""
    app.groups.clear()
    app.groups["Lab"] = [host]
    w.updateTree()
    w.treeServers.expand_all()
    # Started with no configuration, the window is too short to show the tree's rows, as the
    # the-tree-menu scenario in tests/test_host_files.py measured, so it is made taller.
    w.wMain.resize(900, 600)
    w.wMain.present()
    assert until(w.wMain.is_active)
    assert until(lambda: w.treeServers.get_allocated_height() > 200)
    # After the pane is set to its saved width, which GCM does 900 ms after starting.
    pump(1)
    w.hpMain.set_position(300)
    pump(0.5)
    assert w.hpMain.get_position() == 300
    hover(host.name)
    assert until(lambda: tooltip() is not None, 5), "no tooltip"
    pump(0.3)
    return tooltip()

def odd(field):
    """A `&`, a bare `<`, and a tag that would be read as markup: each in a field of its own."""
    return f"{field} & <b>{field}</b> < 3"

if scenario == "as-typed":
    # Host(group, name, description, address, user, password, key, port, tunnel, type, commands).
    # GCM treats a type it has none of as Telnet, so the odd one still draws a row.
    host = app.Host(
        "Lab", odd("name"), odd("description"), odd("address"), odd("user"), "", "", "22", "",
        odd("type"), "",
    )
    wanted = (
        f"{odd('name')}\n{odd('type')}:{odd('user')}@{odd('address')}\n{odd('description')}"
    )
    assert shows(host) == [wanted], tooltip()
elif scenario == "ordinary-host":
    host = app.Host("Lab", "router", "edge router", "192.0.2.10", "eric", "", "", "22", "", "ssh", "")
    assert shows(host) == ["router\nssh:eric@192.0.2.10\nedge router"], tooltip()
elif scenario == "no-fields":
    # A Host built from fewer arguments holds None for its description, address and user.
    host = app.Host("Lab", "bare")
    assert host.description is None and host.host is None and host.user is None
    labels = shows(host)
    assert len(labels) == 1 and labels[0].split("\n")[0] == "bare", labels
    # Such a host has no password or commands either, so no host GCM could save: closing the
    # window writes the configuration, which fails on it, and that is no part of this scenario.
    app.groups.clear()
else:
    raise SystemExit("no scenario " + scenario)
assert shown == [], shown
w.wMain.destroy()
print("OK")
'''


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb for a display of its own")
@pytest.mark.parametrize("scenario", ["as-typed", "ordinary-host", "no-fields"])
def test_the_trees_tooltip_against_real_gtk(tmp_path: Path, scenario: str) -> None:
    """Real motion, so on a display of its own: on the one the other tests share, another
    test's window can be where the pointer lands."""
    pytest.importorskip("gi", reason="PyGObject not available")
    environment = dict(os.environ)
    for name in ("XDG_CONFIG_HOME", "WAYLAND_DISPLAY", "GDK_SCALE", "GDK_DPI_SCALE"):
        environment.pop(name, None)
    process, display = _private_display()
    try:
        environment.update(DISPLAY=display, GDK_BACKEND="x11")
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

    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-3000:]
    assert "OK" in result.stdout
    # PyGObject prints what a signal handler raises, and carries on.
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    # GTK's own complaint of markup it could not read is `Gtk-WARNING **`, which glib_complaints
    # does not look for, and a process on a session bus prints warnings of its own: so this
    # names it.
    assert "error parsing markup" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []

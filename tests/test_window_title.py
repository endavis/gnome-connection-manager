"""The main window's title: Preferences' Title, and with Dynamic title its tab's name (#665).

Each scenario runs real GTK and real terminals in a process of its own, starts GCM on a
gcm.conf, and reads each window's title, and its class, from the X server: the place the
desktop's list of windows and its icon for a window are read from.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_connections import glib_complaints

REPO = Path(__file__).resolve().parents[1]

_SCRIPT = r"""
import ctypes, os, sys, tempfile, time
from pathlib import Path
scenario, dynamic, startup = sys.argv[1:]
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
os.environ["SHELL"] = "/bin/sh"; os.environ.pop("ENV", None)
os.environ["GDK_BACKEND"] = "x11"
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); gi.require_version("Vte", "2.91")
gi.require_version("GdkX11", "3.0")
from gi.repository import Gdk, GdkX11, Gtk
from gnome_connection_manager import app

app.conf.CHECK_UPDATES = False
app.conf.CONFIRM_ON_CLOSE_TAB = 0
app.require_config_dir()
Path(app.CONFIG_FILE).write_text(
    f"[options]\napp-title = Work\nupdate-title = {dynamic}\nstartup-local = {startup}\n"
)
app.wMain = w = app.Wmain(application=None)

def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        Gtk.main_iteration_do(False)
        time.sleep(0.005)
    return condition()

# What the desktop reads of a window, from the X server: its title, and its class.
x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
x11.XOpenDisplay.restype = ctypes.c_void_p
x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
texts = ctypes.POINTER(ctypes.c_char_p)
x11.XFetchName.argtypes = x11.XGetClassHint.argtypes = [ctypes.c_void_p, ctypes.c_ulong, texts]
x_display = x11.XOpenDisplay(None)
assert x_display, "no connection to the display"

def told(window, read):
    found = (ctypes.c_char_p * 2)()
    Gdk.Display.get_default().sync()  # what GTK has set has reached the server
    assert read(x_display, window.get_window().get_xid(), found), "the window has none"
    return b" ".join(filter(None, found)).decode()

def title(window=None):
    window = window or w.wMain
    return told(window, x11.XFetchName) if window.get_realized() else None

def shows(expected, window=None):
    # A window that was just made has its title from the main loop's next turns, not from
    # the call that made it, so wait for the state rather than for a time.
    assert until(lambda: title(window) == expected), (expected, title(window))

def class_of(window):
    return told(window, x11.XGetClassHint)

def page_of(name):
    for notebook in w.console_notebooks():
        for position in range(notebook.get_n_pages()):
            page = notebook.get_nth_page(position)
            if notebook.get_tab_label(page).get_text().strip() == name:
                return page

def show(name):
    page = page_of(name)
    page.get_parent().set_current_page(page.get_parent().page_num(page))

def open_tabs(*names):
    for name in names:
        w.addTab(w.nbConsole, app.Host("", name))

def preferences(**values):
    # Preferences, with a control of each setting given set to its value, and OK.
    prefs = app.Wconfig()
    for control in prefs.tblGeneral.get_children():
        name = getattr(control, "field", "").removeprefix("conf.")
        if name in values:
            value = values.pop(name)
            if isinstance(control, Gtk.CheckButton):
                control.set_active(value)
            else:
                control.set_text(value)
    assert not values, values
    prefs.on_okbutton1_clicked(None)

def console_window_of(name):
    w.toggle_console_window(page_of(name))
    assert until(lambda: len(w.console_windows) == 1 and w.console_windows[0].get_realized())
    return w.console_windows[0]

assert until(w.wMain.get_realized)
window_class = class_of(w.wMain)
if scenario == "title-alone-at-the-start":
    # The startup tab is open, and Title is what the window says.
    shows("Work")
    open_tabs("A", "B", "C")
    show("A")
    shows("Work")
    show("B")
    shows("Work")
    # A second pane with two tabs, and a switch between them there.
    w.split_notebook(app.HSPLIT)
    pane = page_of("B").get_parent()
    assert pane is not w.nbConsole
    w.move_page(page_of("C"), pane)
    show("C")
    show("B")
    shows("Work")
    # A console window names its tab after Title.
    window = console_window_of("C")
    shows("Work - C", window)
    shows("Work")
elif scenario == "a-title-saved-in-preferences":
    window = console_window_of("local")
    shows("Work")
    shows("Work - local", window)
    for typed, shown in (("Lab", "Lab"), ("", app.app_name), ("Den", "Den"), ("   ", app.app_name)):
        preferences(APP_TITLE=typed)
        shows(shown)
        shows(shown + " - local", window)
    # A console window made now has that title before a tab is in it, too.
    assert w.open_console_window(300, 200).get_title() == app.app_name
elif scenario == "dynamic-title-ticked-and-unticked":
    # With it on the title follows the tab, as before.
    shows("Work - local")
    open_tabs("A")
    shows("Work - A")
    show("local")
    shows("Work - local")
    preferences(APP_TITLE="Lab")
    shows("Lab - local")
    # Unticked in Preferences, the tab's name goes, and ticked again it is back.
    preferences(UPDATE_TITLE=False)
    shows("Lab")
    show("A")
    shows("Lab")
    preferences(UPDATE_TITLE=True)
    shows("Lab - A")
    show("local")
    shows("Lab - local")
elif scenario == "no-console-at-the-start":
    # With Dynamic title ticked, a window that shows no tab is Title alone: it read the name of
    # a placeholder page of the glade file, "Work - page 2".
    shows("Work")
    # A console opened later is in the title, as before.
    open_tabs("A")
    shows("Work - A")
elif scenario == "a-title-saved-with-no-console-open":
    shows("Work - local")
    w.nbConsole.remove(page_of("local"))
    assert w.count == 0
    # No tab is shown, so the new Title shows at once.
    preferences(APP_TITLE="Lab")
    shows("Lab")
    open_tabs("A")
    shows("Lab - A")
else:
    raise SystemExit("no scenario " + scenario)
# The desktop finds GCM's icon by the window's class, which no title changes.
assert class_of(w.wMain) == window_class, (window_class, class_of(w.wMain))
assert window_class.startswith("gcm "), window_class
print("OK")
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs an X display for a real window")
@pytest.mark.parametrize(
    ("scenario", "dynamic", "startup_console"),
    [
        ("title-alone-at-the-start", False, True),
        ("a-title-saved-in-preferences", False, True),
        ("dynamic-title-ticked-and-unticked", True, True),
        ("no-console-at-the-start", True, False),
        ("a-title-saved-with-no-console-open", True, True),
    ],
)
def test_the_main_windows_title_against_real_gtk(
    scenario: str, dynamic: bool, startup_console: bool
) -> None:
    """With Dynamic title off the main window is titled Title alone: as GCM starts, whatever
    tab it shows and in whichever pane, as Preferences saves another Title, and as Dynamic
    title is unticked, which takes the tab's name out. With it on the title follows the tab,
    as before, and a window that shows no tab is Title alone too: at the start with no
    console, and as a Title is saved with none open. A console window has Title and its tab's
    name throughout, and an empty Title leaves GCM's own name in both."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT, scenario, str(dynamic), str(startup_console)],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    assert "OK" in result.stdout
    # PyGObject prints what a signal handler raises, and carries on.
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []

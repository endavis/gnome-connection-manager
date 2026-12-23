"""A console moved to a window of its own, and back (#255).

Each scenario runs real GCM, started as GCM starts so that its shortcuts are the windows'
accelerators, with real terminals, on an Xvfb of its own. Its own, because these move the
keyboard between windows and press keys and drag tabs with real X input, through XTest:
on the display the other tests share, a key could reach another test's window, and their
windows could take the keyboard from these. XTest is reached through ctypes, so that
python-xlib need not be a dependency.

Measured with that input under X11 and no window manager: a window joined to the
application runs its shortcuts, presenting a window makes it active before the next key
arrives, and a tab dropped on the bare root window asks its notebook for a window with the
pointer's position.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests import xdisplay
from tests.test_connections import glib_complaints

REPO = Path(__file__).resolve().parents[1]

_SCRIPT = r'''
import ctypes, faulthandler, os, signal, sys, tempfile, time
faulthandler.dump_traceback_later(100, exit=True)
scenario, scratch = sys.argv[1], sys.argv[2]
os.environ["HOME"] = tempfile.mkdtemp(); os.environ["SHELL"] = "/bin/sh"; sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gdk, Gtk, Vte
from gnome_connection_manager import app

app.conf.CONFIRM_ON_CLOSE_TAB = 0
app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
app.conf.AUTO_CLOSE_TAB = 0
app.conf.BELL_NOTIFY = 0
# Started as GCM starts, so that its shortcuts are the windows' accelerators. It is
# NON_UNIQUE, so it never reaches a GCM already running.
application = app.GcmApplication()
assert application.register(None)
application.activate()
w = application._controller
w.wMain.move(0, 0)
w.wMain.resize(1000, 700)
TITLE = app.conf.APP_TITLE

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

def tabs(notebook):
    pages = (notebook.get_nth_page(i) for i in range(notebook.get_n_pages()))
    return [page for page in pages if hasattr(notebook.get_tab_label(page), "rename")]

def title(page):
    return page.get_parent().get_tab_label(page).get_text().strip()

def names():
    """Each pane's tabs, and then each console window's, by title."""
    return [[title(page) for page in tabs(notebook)] for notebook in w.console_notebooks()]

def page_of(name):
    for notebook in w.console_notebooks():
        for page in tabs(notebook):
            if title(page) == name:
                return page

def label_of(name):
    page = page_of(name)
    return page.get_parent().get_tab_label(page)

def terminal(name):
    return page_of(name).get_children()[0]

def window_of(name):
    return w.console_window_of(page_of(name).get_parent())

def open_tabs(*hosts, log=False):
    for name in hosts:
        host = app.Host("", name)
        host.log = log
        w.addTab(w.nbConsole, host)
    pump(0.5)

def screen(name):
    v = terminal(name)
    row = v.get_cursor_position()[1]
    whole, _ = v.get_text_range_format(Vte.Format.TEXT, 0, 0, row, 10000)
    return whole or ""

def run(name, command, expect):
    """Type `command` into `name`'s shell and wait for `expect` on its screen."""
    app.vte_feed(terminal(name), command + "\r")
    assert until(lambda: expect in screen(name)), screen(name)

def use(window):
    window.present()
    assert until(window.is_active), window.get_title()

def text_of(item):
    """A menu item's text as drawn, or None for one without a label, a separator."""
    child = item.get_child()
    return child.get_text() if isinstance(child, Gtk.Label) else None

def split_off(name, vertical=False):
    """Split H, or Split V, with `name` in use, which moves it into a pane of its own."""
    page = page_of(name)
    page.get_parent().set_current_page(page.get_parent().page_num(page))
    w.wMain.set_focus(terminal(name))
    pump()
    if vertical:
        application._on_action_split_vertical(None, None)
    else:
        application._on_action_split_horizontal(None, None)
    pump()

# Real input, through XTest, on the scenario's own display.
CONTROL, SHIFT, RETURN, ESCAPE, F11 = 0xFFE3, 0xFFE1, 0xFF0D, 0xFF1B, 0xFFC8
X = {}

def xtest():
    if not X:
        x11 = ctypes.cdll.LoadLibrary("libX11.so.6")
        xtst = ctypes.cdll.LoadLibrary("libXtst.so.6")
        x11.XOpenDisplay.restype = ctypes.c_void_p
        x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        x11.XFlush.argtypes = [ctypes.c_void_p]
        x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        x11.XKeysymToKeycode.restype = ctypes.c_ubyte
        xtst.XTestFakeKeyEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        xtst.XTestFakeButtonEvent.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_int, ctypes.c_ulong]
        xtst.XTestFakeMotionEvent.argtypes = [
            ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_ulong
        ]
        display = x11.XOpenDisplay(None)
        assert display, "no connection to the display for XTest"
        X.update(x11=x11, xtst=xtst, display=display)
    return X

def press(*keysyms):
    """Press the keys together, and let them go in reverse, as a person does."""
    x = xtest()
    codes = [x["x11"].XKeysymToKeycode(x["display"], keysym) for keysym in keysyms]
    for code in codes:
        x["xtst"].XTestFakeKeyEvent(x["display"], code, True, 0)
    for code in reversed(codes):
        x["xtst"].XTestFakeKeyEvent(x["display"], code, False, 0)
    x["x11"].XFlush(x["display"])
    pump(0.4)

def point(x_, y_):
    x = xtest()
    x["xtst"].XTestFakeMotionEvent(x["display"], -1, int(x_), int(y_), 0)
    x["x11"].XFlush(x["display"])

def button(number, down):
    x = xtest()
    x["xtst"].XTestFakeButtonEvent(x["display"], number, down, 0)
    x["x11"].XFlush(x["display"])

def centre(widget):
    """Where `widget` is on the screen. A tab's text draws on its own event box's window.

    Aim at the text, not the middle of the tab: that is the close button's edge.
    """
    allocation = widget.get_allocation()
    _, x, y = widget.get_window().get_origin()
    return x + allocation.x + allocation.width // 2, y + allocation.y + allocation.height // 2

def hold(start, end, via=()):
    """Press at `start` and move through `via` to `end` in steps, as a hand does, and keep the button down."""
    point(*start)
    pump(0.1)
    button(1, True)
    pump(0.1)
    steps = 25
    here = start
    for there in (*via, end):
        for step in range(1, steps + 1):
            point(here[0] + (there[0] - here[0]) * step // steps,
                  here[1] + (there[1] - here[1]) * step // steps)
            pump(0.03)
        here = there
    pump(0.2)

def drag(start, end, via=()):
    """Press at `start`, move through `via` to `end` in steps, as a hand does, and let go there."""
    hold(start, end, via)
    button(1, False)
    pump(0.8)

def middle(widget):
    """Where the middle of `widget` is on the screen, for a widget with a window or without."""
    top = widget.get_toplevel()
    x, y = widget.translate_coordinates(top, 0, 0)
    _, left, above = top.get_window().get_origin()
    allocation = widget.get_allocation()
    return left + x + allocation.width // 2, above + y + allocation.height // 2

def middle_of_handle(paned):
    """Where the middle of `paned`'s handle is on the screen."""
    handle = paned.get_handle_window()
    _, x, y = handle.get_origin()
    return x + handle.get_width() // 2, y + handle.get_height() // 2

def terminal_menu(name):
    """Open `name`'s terminal menu by a real Ctrl+right-click, and report its Split items."""
    x = xtest()
    point(*centre(terminal(name)))
    pump(0.1)
    control = x["x11"].XKeysymToKeycode(x["display"], CONTROL)
    x["xtst"].XTestFakeKeyEvent(x["display"], control, True, 0)
    button(3, True)
    button(3, False)
    x["xtst"].XTestFakeKeyEvent(x["display"], control, False, 0)
    x["x11"].XFlush(x["display"])
    assert until(lambda: w.popupMenu.get_visible()), "the terminal's menu did not open"
    shown = (w.popupMenu.mnuSplitH.get_visible(), w.popupMenu.mnuSplitV.get_visible())
    w.popupMenu.popdown()
    pump()
    return shown

if scenario == "out-by-its-menu-and-back-by-its-key":
    app.conf.LOG_PATH = scratch
    open_tabs("A", "C")
    open_tabs("B", log=True)
    run("B", "KEPT=yes; echo ready", "ready")
    label, kept = label_of("B"), terminal("B")
    label.prepare_menu()
    item = w.popupMenuTab.mnuWindow
    assert item.get_visible() and item.get_label() == "Move to New Window", item.get_label()
    item.activate()
    w.popupMenuTab.emit("hide")
    pump(0.5)

    window = window_of("B")
    assert window is not None and window.get_visible(), names()
    assert names() == [["A", "C"], ["B"]], names()
    # The same tab, label and terminal, so the same session: its shell kept its variable.
    assert label_of("B") is label and terminal("B") is kept
    assert until(window.is_active)
    assert w.page_in_use() is page_of("B")
    assert window.get_focus() is kept, window.get_focus()
    assert window.get_title() == TITLE + " - B", window.get_title()
    run("B", "echo out-$KEPT", "out-yes")

    press(CONTROL, SHIFT, ord("m"))
    assert until(lambda: w.console_windows == ()), names()
    assert not window.get_visible()
    assert names() == [["A", "C", "B"]], names()
    assert label_of("B") is label and terminal("B") is kept
    assert until(w.wMain.is_active)
    assert w.page_in_use() is page_of("B")
    assert w.wMain.get_focus() is kept, w.wMain.get_focus()
    run("B", "echo back-$KEPT", "back-yes")
    # Its log went on through both moves.
    app.vte_feed(kept, "echo LOGGED-$KEPT\r")
    logs = [p for p in __import__("pathlib").Path(scratch).rglob("*.log")]
    assert until(lambda: any("LOGGED-yes" in p.read_text(errors="replace") for p in logs)), logs

elif scenario == "a-key-in-a-console-window-acts-on-its-tab":
    open_tabs("A", "B")
    run("B", "KEPT=yes; echo ready", "ready")
    w.toggle_console_window(page_of("B"))
    window = window_of("B")
    assert until(window.is_active)

    press(CONTROL, SHIFT, ord("d"))  # Clone
    assert until(lambda: names() == [["A"], ["B", "B"]]), names()
    press(CONTROL, SHIFT, ord("w"))  # Close console: the clone, which is in use there
    assert until(lambda: names() == [["A"], ["B"]]), names()
    press(CONTROL, SHIFT, ord("n"))  # New local console
    assert until(lambda: names() == [["A"], ["B", "local"]]), names()
    press(CONTROL, SHIFT, ord("w"))
    assert until(lambda: names() == [["A"], ["B"]]), names()

    # Find searches this window's tab, from a search box of its own.
    press(CONTROL, SHIFT, ord("l"))
    assert window.search_bar.get_search_mode()
    assert window.get_focus() is window.search_entry, window.get_focus()
    window.search_entry.set_text("KEPT")
    press(RETURN)
    assert w.search["terminal"] is terminal("B"), w.search
    press(ESCAPE)
    assert not window.search_bar.get_search_mode()
    assert until(lambda: window.get_focus() is terminal("B")), window.get_focus()

    # A key only the application has, which the terminal's own handler would not take.
    opened = []

    class Cluster:
        def __init__(self, terms):
            opened.append(terms)

        def get_widget(self, _name):
            return Gtk.Window()

    app.Wcluster = Cluster
    press(CONTROL, SHIFT, ord("u"))
    assert [term for _title, term in opened[0]] == [terminal("A"), terminal("B")], opened

    # F11 fills the screen with this window, not the main one.
    asked = []
    window.fullscreen = lambda: asked.append("fullscreen")
    press(F11)
    assert asked == ["fullscreen"], asked
    assert not w._current_fullscreen_state
    assert w.get_widget("toolbar1").get_visible()

    # Back in the main window, a key acts on the main window's tab.
    use(w.wMain)
    press(CONTROL, SHIFT, ord("w"))
    assert until(lambda: names() == [[], ["B"]]), names()
    run("B", "echo still-$KEPT", "still-yes")

elif scenario == "a-mark-flags-the-console-window":
    open_tabs("A", "B")
    w.toggle_console_window(page_of("B"))
    window = window_of("B")
    use(w.wMain)
    assert not w.is_watched(terminal("B"))
    app.vte_feed(terminal("B"), "printf '\\a'\r")
    assert until(lambda: label_of("B").needs_attention)
    assert window.get_urgency_hint() and not w.wMain.get_urgency_hint()

    use(window)
    assert not window.get_urgency_hint()
    assert w.is_watched(terminal("B"))
    app.vte_feed(terminal("A"), "printf '\\a'\r")
    assert until(lambda: label_of("A").needs_attention)
    assert w.wMain.get_urgency_hint() and not window.get_urgency_hint()

elif scenario == "closing-it-moves-its-consoles-back":
    open_tabs("A", "B", "C", "D")
    split_off("D")
    second = page_of("D").get_parent()
    w.wMain.set_focus(terminal("D"))  # the main window's pane in use is D's
    pump()
    w.toggle_console_window(page_of("B"))
    window = window_of("B")
    w.move_page(page_of("C"), window.notebook)
    window.notebook.set_current_page(1)
    run("B", "KEPT=b; echo ready", "ready")
    run("C", "KEPT=c; echo ready", "ready")
    ended = []
    w.session_ended = ended.append
    assert names() == [["A"], ["D"], ["B", "C"]], names()
    assert w.main_notebook() is second
    # One moved back by the command goes there too, and out again.
    w.toggle_console_window(page_of("B"))
    assert names() == [["A"], ["D", "B"], ["C"]], names()
    w.move_page(page_of("B"), window.notebook)
    window.notebook.set_current_page(0)
    pump()

    window.close()
    assert until(lambda: w.console_windows == ()), names()
    assert not window.get_visible()
    # Into the main window's pane in use, in their order, and none of them ended.
    assert names() == [["A"], ["D", "C", "B"]], names()
    assert ended == [], ended
    assert label_of("B").is_active and label_of("C").is_active
    assert until(w.wMain.is_active)
    assert w.page_in_use() is page_of("C")
    assert w.wMain.get_focus() is terminal("C"), w.wMain.get_focus()
    run("B", "echo back-$KEPT", "back-b")
    run("C", "echo back-$KEPT", "back-c")

elif scenario == "every-console-comes-back":
    open_tabs("A", "B", "C", "D")
    # B in a window, then C and D in a second one, which shows C.
    w.toggle_console_window(page_of("B"))
    first = window_of("B")
    w.toggle_console_window(page_of("C"))
    second = window_of("C")
    w.move_page(page_of("D"), second.notebook)
    second.notebook.set_current_page(0)
    for name, value in (("B", "b"), ("C", "c"), ("D", "d")):
        run(name, "KEPT=" + value + "; echo ready", "ready")
    ended = []
    w.session_ended = ended.append
    kept = {name: (label_of(name), terminal(name)) for name in "ABCD"}
    assert names() == [["A"], ["B"], ["C", "D"]], names()
    assert w.console_windows == (first, second), names()

    # The console windows open at +0+0 as the main window does, and with no window manager
    # nothing puts one in front of another: raise the main window over them, so that a
    # click lands on its toolbar.
    use(w.wMain)
    w.treeServers.grab_focus()
    assert w.wMain.get_focus() is w.treeServers, w.wMain.get_focus()
    toolbar = w.get_widget("toolbar1")
    items = [toolbar.get_nth_item(n) for n in range(toolbar.get_n_items())]
    actions = [item.get_action_name() if isinstance(item, Gtk.ToolButton) else None for item in items]
    place = actions.index("app.unsplit")
    assert actions[place + 1] == "app.all-to-main-window", actions
    button_ = items[place + 1]
    assert button_.get_label() == "Move All to Main Window", button_.get_label()
    assert button_.get_tooltip_text() == (
        "Move every console in a console window back into the main window"
    ), button_.get_tooltip_text()
    # In the bar, not pushed into its overflow menu.
    assert button_.get_mapped() and button_.is_sensitive(), actions

    point(*centre(button_))
    pump(0.1)
    button(1, True)
    button(1, False)
    assert until(lambda: w.console_windows == ()), names()
    assert not first.get_visible() and not second.get_visible()
    # Into the main window's pane in use, the windows' consoles in their order, none ended.
    assert names() == [["A", "B", "C", "D"]], names()
    assert ended == [], ended
    for name in "ABCD":
        assert (label_of(name), terminal(name)) == kept[name], name
        assert label_of(name).is_active, name
    # The keyboard went to the console the pane showed, from the server tree.
    assert until(w.wMain.is_active)
    assert w.page_in_use() is page_of("A")
    assert w.wMain.get_focus() is terminal("A"), w.wMain.get_focus()
    for name, value in (("B", "b"), ("C", "c"), ("D", "d")):
        run(name, "echo back-$KEPT", "back-" + value)

    # From the menu bar, with nothing left in the main window's pane. The windows open in
    # an order that is not the tabs', so that the order back is the windows'.
    w.toggle_console_window(page_of("C"))
    third = window_of("C")
    w.move_page(page_of("D"), third.notebook)
    w.toggle_console_window(page_of("A"))
    fourth = window_of("A")
    w.move_page(page_of("B"), fourth.notebook)
    pump()
    assert names() == [[], ["C", "D"], ["A", "B"]], names()
    assert w.console_windows == (third, fourth), names()
    use(w.wMain)
    w.treeServers.grab_focus()
    view = [item for item in w.menubar.get_children() if text_of(item) == "View"][0]
    entries = view.get_submenu().get_children()
    texts = [text_of(item) for item in entries]
    place = texts.index("Unsplit")
    assert texts[place + 1] == "Move All to Main Window", texts
    entries[place + 1].activate()
    assert until(lambda: w.console_windows == ()), names()
    assert not third.get_visible() and not fourth.get_visible()
    assert names() == [["C", "D", "A", "B"]], names()
    assert ended == [], ended
    # The pane had none to keep showing, so it shows the first one back.
    assert w.page_in_use() is page_of("C")
    assert w.wMain.get_focus() is terminal("C"), w.wMain.get_focus()

    # With no console window open there is nothing to move, and the keyboard stays put.
    w.treeServers.grab_focus()
    shown = w.nbConsole.get_current_page()
    assert application.lookup_action("all-to-main-window").get_enabled() and button_.is_sensitive()
    application.activate_action("all-to-main-window", None)
    pump(0.3)
    assert names() == [["C", "D", "A", "B"]], names()
    assert w.nbConsole.get_current_page() == shown
    assert w.wMain.get_focus() is w.treeServers, w.wMain.get_focus()
    assert ended == [], ended

    # With the main window split they go into the pane in use, the one the keyboard was
    # last in there, and not into the first.
    split_off("B")
    pane = page_of("B").get_parent()
    assert names() == [["C", "D", "A"], ["B"]], names()
    w.toggle_console_window(page_of("D"))
    w.toggle_console_window(page_of("A"))
    use(w.wMain)
    w.wMain.set_focus(terminal("B"))
    w.treeServers.grab_focus()
    assert w.main_notebook() is pane
    application.activate_action("all-to-main-window", None)
    assert until(lambda: w.console_windows == ()), names()
    assert names() == [["C"], ["B", "D", "A"]], names()
    assert ended == [], ended
    assert w.page_in_use() is page_of("B")
    assert w.wMain.get_focus() is terminal("B"), w.wMain.get_focus()

elif scenario == "it-closes-when-its-last-tab-leaves":
    open_tabs("A", "B", "C")
    # Dropped into a pane: GTK's drag takes the page out and puts it in with its label.
    w.toggle_console_window(page_of("B"))
    window = window_of("B")
    page, label = page_of("B"), label_of("B")
    window.notebook.detach_tab(page)
    w.nbConsole.append_page(page, label)
    assert until(lambda: w.console_windows == ()), names()
    assert not window.get_visible()

    # Its close button.
    w.toggle_console_window(page_of("B"))
    window = window_of("B")
    label_of("B").close_tab(None)
    assert until(lambda: w.console_windows == ()), names()
    assert not window.get_visible()

    # Close console, which takes the page out another way.
    w.toggle_console_window(page_of("C"))
    window = window_of("C")
    assert until(window.is_active)
    application.activate_action("console-close", None)
    assert until(lambda: w.console_windows == ()), names()
    assert not window.get_visible()
    assert names() == [["A"]], names()

elif scenario == "every-window-is-reached":
    open_tabs("A", "B")
    w.toggle_console_window(page_of("B"))
    window = window_of("B")

    # The open-console list, chosen from the main window.
    use(w.wMain)
    menu = Gtk.Menu()
    w.build_console_menu(menu)
    rows = [item for item in menu.get_children() if not isinstance(item, Gtk.SeparatorMenuItem)]
    texts = [item.get_child().get_text() for item in rows]
    assert texts[0] == "Pane 1" and texts[2] == "Window 1", texts
    assert texts[1].endswith("A") and texts[3].endswith("B"), texts
    rows[3].activate()
    assert until(window.is_active)
    assert w.window_in_use is window
    assert window.get_focus() is terminal("B"), window.get_focus()

    # The cluster window.
    opened = []

    class Cluster:
        def __init__(self, terms):
            opened.append(terms)

        def get_widget(self, _name):
            return Gtk.Window()

    app.Wcluster = Cluster
    w.on_btnCluster_clicked(None)
    assert [term for _title, term in opened[0]] == [terminal("A"), terminal("B")], opened

    # Preferences.
    app.conf.BUFFER_LINES = 4321
    w.apply_settings_to_open_consoles()
    assert terminal("B").get_scrollback_lines() == 4321

    # Quitting: the question counts every window's consoles, and every session ends.
    asked = []
    app.msgconfirm = lambda text: asked.append(text) or Gtk.ResponseType.CANCEL
    app.conf.CONFIRM_ON_EXIT = True
    assert w.on_wMain_delete_event(w.wMain) is True
    assert " 2 " in asked[0], asked
    ended = []
    w.session_ended = ended.append
    w.end_sessions()
    assert ended == [terminal("A"), terminal("B")], ended
    ended.clear()
    kept = terminal("B")
    # Closing the main window quits, and ends the console window's session with it.
    w.wMain.destroy()
    assert until(lambda: kept in ended), ended
    assert not window.get_visible()

elif scenario == "no-splits-in-a-console-window":
    open_tabs("A", "B", "C", "D")
    w.toggle_console_window(page_of("B"))
    window = window_of("B")
    w.move_page(page_of("C"), window.notebook)
    pump()

    label_of("B").prepare_menu()
    menu = w.popupMenuTab
    assert not menu.mnuSplitH.get_visible() and not menu.mnuSplitV.get_visible()
    assert menu.mnuWindow.get_label() == "Move to Main Window", menu.mnuWindow.get_label()
    # Split, asked for anyway, does nothing there.
    application.activate_action("split-horizontal", None)
    menu.emit("hide")
    pump()
    assert window.notebook.get_parent().get_parent() is window
    assert names() == [["A", "D"], ["B", "C"]], names()

    label_of("A").prepare_menu()
    assert menu.mnuSplitH.get_visible() and menu.mnuSplitV.get_visible()
    assert menu.mnuWindow.get_label() == "Move to New Window", menu.mnuWindow.get_label()
    menu.emit("hide")
    pump()

    use(window)
    assert terminal_menu("B") == (False, False)
    use(w.wMain)
    assert terminal_menu("A") == (True, True)

    # A double-click on its tab strip, past the last tab, opens a local console there.
    use(window)
    last = label_of("C")
    _, x, y = last.get_window().get_origin()
    allocation = last.get_allocation()
    point(x + allocation.x + allocation.width + 60, y + allocation.y + allocation.height // 2)
    pump(0.1)
    for _click in range(2):
        button(1, True)
        button(1, False)
    assert until(lambda: names()[-1] == ["B", "C", "local"]), names()
    w.toggle_console_window(page_of("local"))
    assert until(lambda: names()[-1] == ["B", "C"]), names()

    # Its open-console button opens the list, there.
    use(window)
    point(*centre(window.notebook.get_action_widget(Gtk.PackType.END)))
    pump(0.1)
    button(1, True)
    button(1, False)

    def shown_menu():
        for top in Gtk.Window.list_toplevels():
            child = top.get_child() if top.get_mapped() else None
            if isinstance(child, Gtk.Menu):
                return child

    assert until(lambda: shown_menu() is not None), "the open-console list did not open"
    texts = [item.get_child().get_text() for item in shown_menu().get_children()
             if not isinstance(item, Gtk.SeparatorMenuItem)]
    assert "Window 1" in texts, texts
    press(ESCAPE)
    assert until(lambda: shown_menu() is None)

    # Its title is its tab's, Dynamic title or not.
    assert not app.conf.UPDATE_TITLE
    window.notebook.set_current_page(window.notebook.page_num(page_of("B")))
    assert window.get_title() == TITLE + " - B", window.get_title()
    window.notebook.set_current_page(window.notebook.page_num(page_of("C")))
    assert window.get_title() == TITLE + " - C", window.get_title()
    assert w.wMain.get_title() == TITLE, w.wMain.get_title()

elif scenario == "a-tab-dropped-outside-every-notebook":
    open_tabs("A", "B")
    run("B", "KEPT=yes; echo ready", "ready")
    label, kept = label_of("B"), terminal("B")
    drag(centre(label.label), (1500, 850))
    window = window_of("B")
    assert window is not None, names()
    assert names() == [["A"], ["B"]], names()
    assert label_of("B") is label and terminal("B") is kept
    assert window.get_position() == (1500, 850), window.get_position()
    assert until(window.is_active)
    assert until(lambda: window.get_focus() is kept), window.get_focus()
    run("B", "echo out-$KEPT", "out-yes")

    # Out of that window onto the desktop again: a window of its own once more, and the
    # one it left, now empty, closes.
    drag(centre(label_of("B").label), (1200, 200))
    second = window_of("B")
    assert second is not None and second is not window, names()
    assert until(lambda: w.console_windows == (second,)), names()
    assert not window.get_visible()
    assert second.get_position() == (1200, 200), second.get_position()
    window = second

    # And back, dropped on the main window's tab strip.
    drag(centre(label_of("B").label), centre(label_of("A").label))
    assert until(lambda: w.console_windows == ()), names()
    assert not window.get_visible()
    assert sorted(names()[0]) == ["A", "B"], names()
    assert label_of("B") is label and terminal("B") is kept
    run("B", "echo back-$KEPT", "back-yes")

elif scenario == "a-tab-dropped-on-a-console-window-joins-it":
    # On another window's terminal, which is where GTK used to stop looking (#407).
    open_tabs("A", "B", "C")
    run("B", "KEPT=yes; echo ready", "ready")
    w.move_to_new_window(page_of("C"))
    pump(0.5)
    window = window_of("C")
    window.move(1000, 300)
    pump(0.5)
    label, kept = label_of("B"), terminal("B")
    drag(centre(label.label), centre(terminal("C")))
    assert names() == [["A"], ["C", "B"]], names()
    assert w.console_windows == (window,), names()
    assert window_of("B") is window
    assert label_of("B") is label and terminal("B") is kept
    assert until(lambda: window.get_focus() is kept), window.get_focus()
    run("B", "echo out-$KEPT", "out-yes")

elif scenario == "a-tab-dropped-on-the-main-window-joins-it":
    open_tabs("A", "B")
    run("B", "KEPT=yes; echo ready", "ready")
    w.move_to_new_window(page_of("B"))
    pump(0.5)
    window = window_of("B")
    window.move(1100, 300)
    pump(0.5)
    label, kept = label_of("B"), terminal("B")
    drag(centre(label.label), centre(terminal("A")))
    assert until(lambda: w.console_windows == ()), names()
    assert not window.get_visible()
    assert sorted(names()[0]) == ["A", "B"], names()
    assert label_of("B") is label and terminal("B") is kept
    run("B", "echo back-$KEPT", "back-yes")

elif scenario == "a-tab-dropped-on-its-own-console-stays":
    open_tabs("A", "B")
    w.move_to_new_window(page_of("B"))
    pump(0.5)
    window = window_of("B")
    window.move(1000, 300)
    pump(0.5)
    page = page_of("B")
    drag(centre(label_of("B").label), centre(terminal("B")))
    assert names() == [["A"], ["B"]], names()
    assert w.console_windows == (window,)
    assert page_of("B") is page and page.get_parent() is window.notebook

elif scenario == "a-tab-dropped-on-a-splits-bar-stays":
    # The bar between a split's panes takes a tab and moves nothing, where a console window
    # opened for it (#534). Anywhere else outside the notebooks, one still does.
    heard = []
    hear_motion = w.on_split_drag_motion

    def hear(paned, context, x, y, time):
        taken = hear_motion(paned, context, x, y, time)
        heard.append((x, y, taken))
        return taken

    w.on_split_drag_motion = hear  # split_notebook connects the handler by this name
    open_tabs("A", "B", "C")
    run("B", "KEPT=yes; echo ready", "ready")
    split_off("B", vertical=True)
    assert names() == [["A", "C"], ["B"]], names()
    paned = page_of("A").get_parent().get_parent()
    assert isinstance(paned, Gtk.VPaned), paned
    bar = middle_of_handle(paned)

    def window_opened_for(name):
        return page_of(name) is not None and window_of(name) is not None

    def let_go_on_the_bar(name, via=()):
        page, pane, label, kept = page_of(name), page_of(name).get_parent(), label_of(name), terminal(name)
        before = names()
        del heard[:]
        drag(centre(label.label), bar, via)
        assert w.console_windows == (), names()
        assert names() == before, names()
        assert page_of(name) is page and page.get_parent() is pane
        assert label_of(name) is label and label.get_parent() is pane, label.get_parent()
        assert terminal(name) is kept
        assert until(lambda: w.dragged_tab is None) and w.pending_join is None
        # The handler was given the pointer's place relative to the paned's allocation, in
        # the window the paned is drawn in, and said the handle took the tab.
        _, left, above = paned.get_window().get_origin()
        origin = paned.get_allocation()
        place = (bar[0] - left - origin.x, bar[1] - above - origin.y)
        assert heard and heard[-1] == (*place, True), (heard, place)

    # From the top pane's strip, down to the bar. The bar is a few pixels above the bottom
    # pane's strip. A drag straight there was not heard by the paned (measured: the tab
    # stayed and no window opened, but whether a drag began was not recorded), so that one
    # goes up into the top pane and back down onto the bar.
    let_go_on_the_bar("A")
    let_go_on_the_bar("B", via=((bar[0], bar[1] - 120),))
    run("B", "echo out-$KEPT", "out-yes")
    run("A", "echo A-$((6*7))", "A-42")

    # Unchanged: a spot outside the notebooks that takes no tab opens a console window. One
    # is the bar between the server pane and the consoles, which is not a split's. Its hit
    # area is 9 pixels wide and reaches into the consoles' side, whose margin the split's
    # paned owns, and its middle is on the split's own bar. So it is aimed a quarter of the
    # way down, where the split's paned hears the drag over its margin and declines it.
    handle = w.hpMain.get_handle_window()
    _, left, above = handle.get_origin()
    del heard[:]
    drag(centre(label_of("C").label), (left + handle.get_width() // 2, above + handle.get_height() // 4))
    assert heard and heard[-1][2] is False, heard
    assert until(lambda: window_opened_for("C")), names()
    opened = window_of("C")
    assert w.console_windows == (opened,), names()
    assert names() == [["A"], ["B"], ["C"]], names()

    # The toolbar is another. Straight there from the strip no window opened (measured), so
    # the drag goes down into the top pane, above the window just opened, and back up.
    toolbar = middle(w.get_widget("toolbar1"))
    drag(centre(label_of("A").label), toolbar, via=((toolbar[0], 200),))
    assert until(lambda: window_opened_for("A")), names()
    toolbar_window = window_of("A")
    assert toolbar_window is not opened, names()
    assert w.console_windows == (opened, toolbar_window), names()

elif scenario == "a-tab-moved-out-with-the-pointer-on-a-splits-bar-stays":
    # Under Wayland a release made before any drop target has answered is cancelled, and an
    # idle moves the tab out unless the pointer is on a split's bar then (#534). X11 never
    # queues that idle, so it is called by hand here with the pointer put where it would be,
    # through XTest. The GDK calls it makes are real; Wayland's answers to them are not.
    open_tabs("A", "B", "C")
    run("B", "KEPT=yes; echo ready", "ready")
    split_off("B", vertical=True)
    assert names() == [["A", "C"], ["B"]], names()
    paned = page_of("A").get_parent().get_parent()
    assert isinstance(paned, Gtk.VPaned), paned
    handle = paned.get_handle_window()
    _, left, above = handle.get_origin()
    width, height = handle.get_width(), handle.get_height()
    across, along = left + width // 2, above + height // 2
    top = page_of("A").get_parent()

    def on_a_bar(where):
        """Put the pointer at `where`, and ask whether it is on a split's bar."""
        point(*where)
        pump(0.3)
        return w.pointer_on_split_bar()

    def showing():
        """The console the top pane shows: a page not showing has no window to aim at."""
        return top.get_nth_page(top.get_current_page()).get_children()[0]

    # On the handle, to each edge of it, and not a pixel beyond.
    assert on_a_bar((across, along))
    assert on_a_bar((across, above)) and on_a_bar((across, above + height - 1))
    assert on_a_bar((left, along)) and on_a_bar((left + width - 1, along))
    assert not on_a_bar((across, above - 1)) and not on_a_bar((across, above + height))
    # In the main window and beside the bar: the bar between the server pane and the consoles.
    assert not on_a_bar((left - 1, along))
    # A pixel past the main window's right edge, which is the paned's.
    assert not on_a_bar((left + width, along))
    # Over a console, over the toolbar, and outside every window of GCM's.
    assert not on_a_bar(centre(showing()))
    assert not on_a_bar(middle(w.get_widget("toolbar1")))
    assert not on_a_bar((1500, 850))

    # With the pointer on the bar, the tab is left where it was.
    page, pane, label, kept = page_of("B"), page_of("B").get_parent(), label_of("B"), terminal("B")
    assert on_a_bar((across, along))
    assert w.move_out_after_drag(page) is False
    assert w.console_windows == (), names()
    assert names() == [["A", "C"], ["B"]], names()
    assert page_of("B") is page and page.get_parent() is pane
    assert label_of("B") is label and terminal("B") is kept
    run("B", "echo still-$KEPT", "still-yes")

    # Over another window of GCM's the answer is False, whatever that window holds.
    w.move_to_new_window(page_of("C"))
    other = window_of("C")
    other.move(1000, 300)
    pump(0.5)
    assert not on_a_bar(centre(terminal("C")))

    # With the pointer outside every notebook, on the toolbar, the tab moves out as it did.
    # Over a console of the main window it no longer does: B joins that pane (#538), which the
    # scenario below measures.
    point(*middle(w.get_widget("toolbar1")))
    pump(0.3)
    assert w.move_out_after_drag(page) is False
    moved = window_of("B")
    assert moved is not None and moved is not other, names()
    assert w.console_windows == (other, moved), names()
    assert label_of("B") is label and terminal("B") is kept
    run("B", "echo out-$KEPT", "out-yes")

elif scenario == "a-tab-moved-out-over-a-notebook-stays-or-joins-it":
    # Under Wayland a release made before any drop target has answered is cancelled, and an
    # idle then puts the tab where the pointer is: it stays over its own notebook and joins
    # another, and a window opens only for a tab let go outside every notebook (#538). X11
    # never queues that idle, so it is called by hand here with the pointer put where it would
    # be, through XTest. The GDK calls it makes are real; Wayland's answers to them are not.
    open_tabs("A", "B", "C", "D", "E")
    run("B", "KEPT=yes; echo ready", "ready")
    split_off("B", vertical=True)
    assert names() == [["A", "C", "D", "E"], ["B"]], names()
    counted = []

    def bounded(notebook):
        """The pointer is over `notebook` on its first pixel and its last, and not a pixel
        beyond (where a window that lies against it has its own notebook). Where it lies on
        the screen comes from its allocation and the window it is drawn in, not from the
        `translate_coordinates` that is measured."""
        allocation = notebook.get_allocation()
        _, left, above = notebook.get_window().get_origin()
        x, y = left + allocation.x, above + allocation.y
        last = (x + allocation.width - 1, y + allocation.height - 1)

        def over(where):
            point(*where)
            pump(0.1)
            return w.notebook_under_pointer()

        assert over((x, y)) is notebook and over(last) is notebook
        assert over((last[0], y)) is notebook and over((x, last[1])) is notebook
        assert over((x - 1, y)) is not notebook and over((x, y - 1)) is not notebook
        assert over((last[0] + 1, y)) is not notebook and over((x, last[1] + 1)) is not notebook

    top, bottom = page_of("A").get_parent(), page_of("B").get_parent()
    bounded(top)
    bounded(bottom)

    def shown(notebook):
        """The console `notebook` shows: a page not showing has no window to aim at."""
        return notebook.get_nth_page(notebook.get_current_page()).get_children()[0]

    def let_go(name, where):
        """Put the pointer at `where`, run the idle for `name`'s tab, and see the tab, its
        label and its console come through as they were, however far it went."""
        page, label, kept = page_of(name), label_of(name), terminal(name)
        point(*where)
        pump(0.3)
        assert w.move_out_after_drag(page) is False
        pump(0.3)
        assert page_of(name) is page and label_of(name) is label and terminal(name) is kept
        assert page.get_parent().get_tab_label(page) is label and label.get_parent() is page.get_parent()
        counted.append(name)
        tag = f"alive{len(counted)}"
        run(name, f"echo {tag}-$((6*7))", f"{tag}-42")
        return page

    def stays(name, where):
        before, notebook = names(), page_of(name).get_parent()
        assert let_go(name, where).get_parent() is notebook
        assert names() == before, names()

    # Over its own notebook, B stays: over its console, and over its tab.
    stays("B", centre(terminal("B")))
    assert w.console_windows == (), names()
    stays("B", centre(label_of("B").label))
    assert w.console_windows == (), names()
    assert w.collect_paneds(w.console_side()) != [] and bottom.get_parent() is not None

    # Over the other pane's console, B joins that notebook. Its own pane, emptied, goes, as
    # it does when a tab is dropped out of it.
    assert let_go("B", centre(shown(top))).get_parent() is top
    assert names() == [["A", "C", "D", "E", "B"]], names()
    assert w.console_windows == (), names()
    assert w.collect_paneds(w.console_side()) == [] and bottom.get_parent() is None
    assert until(lambda: w.wMain.get_focus() is terminal("B")), w.wMain.get_focus()

    # Over the other pane's tab strip, too.
    split_off("B", vertical=True)
    assert names() == [["A", "C", "D", "E"], ["B"]], names()
    top = page_of("A").get_parent()
    assert let_go("B", centre(label_of("A").label)).get_parent() is top
    assert names() == [["A", "C", "D", "E", "B"]], names()
    assert w.console_windows == (), names()
    assert w.collect_paneds(w.console_side()) == []

    # Over a console window, a tab of the main window joins that window's notebook: over its
    # console, and over its tab strip.
    w.move_to_new_window(page_of("C"))
    window = window_of("C")
    window.move(1000, 300)
    pump(0.5)
    assert names() == [["A", "D", "E", "B"], ["C"]], names()
    bounded(window.notebook)
    assert let_go("D", centre(shown(window.notebook))).get_parent() is window.notebook
    assert names() == [["A", "E", "B"], ["C", "D"]], names()
    assert let_go("E", centre(label_of("C").label)).get_parent() is window.notebook
    assert names() == [["A", "B"], ["C", "D", "E"]], names()
    assert w.console_windows == (window,), names()
    assert until(lambda: window.get_focus() is terminal("E")), window.get_focus()

    # And over its own console window's notebook, a tab stays.
    stays("C", centre(shown(window.notebook)))
    stays("C", centre(label_of("C").label))
    assert w.console_windows == (window,), names()

    # Outside every notebook, a window opens as it did: on the toolbar for a tab of the main
    # window, and on the server tree for one of a console window.
    let_go("A", middle(w.get_widget("toolbar1")))
    toolbar_window = window_of("A")
    assert toolbar_window is not None and toolbar_window is not window, names()
    assert w.console_windows == (window, toolbar_window), names()
    assert names() == [["B"], ["C", "D", "E"], ["A"]], names()
    # With no window manager a new window opens at 0,0, over the main window and its tree.
    toolbar_window.move(1000, 0)
    pump(0.5)
    let_go("D", middle(w.get_widget("treeServers")))
    tree_window = window_of("D")
    assert tree_window is not None and tree_window not in (window, toolbar_window), names()
    assert w.console_windows == (window, toolbar_window, tree_window), names()
    assert names() == [["B"], ["C", "E"], ["A"], ["D"]], names()

elif scenario == "a-tab-from-a-console-window-let-go-on-a-splits-bar-joins-the-main-window":
    # A tab of the main window let go on the bar between a split's panes stays (the two
    # scenarios above on the bar measure that). One from a console window joins the main
    # window's pane in use instead, as Move to Main Window puts it, where it went back to its
    # window (#541). A slow drop is taken by the paned's drop site and joins once the drag is
    # over (#505). Under Wayland a quick flick is cancelled before any site answers and an idle
    # calls move_out_after_drag; X11 never queues that idle, so it is called by hand here with
    # the pointer put on the bar through XTest.
    heard = []
    hear_drop = w.on_split_drag_drop

    def hear(paned, context, x, y, time):
        taken = hear_drop(paned, context, x, y, time)
        heard.append((x, y, taken))
        return taken

    w.on_split_drag_drop = hear  # split_notebook connects the handler by this name
    open_tabs("A", "B", "C")
    run("C", "KEPT=yes; echo ready", "ready")
    split_off("B", vertical=True)
    assert names() == [["A", "C"], ["B"]], names()
    paned = page_of("A").get_parent().get_parent()
    assert isinstance(paned, Gtk.VPaned), paned
    bar = middle_of_handle(paned)

    def out(name):
        """Move `name`'s tab to a console window of its own, off to the right of the main window."""
        w.move_to_new_window(page_of(name))
        pump(0.5)
        window = window_of(name)
        window.move(1100, 300)
        pump(0.5)
        return window

    def bottom_in_use():
        """Put the keyboard in the bottom pane. The top pane is the original notebook, which
        is also what the pane in use falls back to, so a join there would prove nothing."""
        w.wMain.set_focus(terminal("B"))
        pump()
        assert w.main_notebook() is page_of("B").get_parent() is not w.nbConsole, names()

    # A slow drop from the console window, onto the bar. It comes down onto the bar from the
    # top pane, as the bottom pane's tab does in the scenario above, where a drag straight
    # there was not heard by the paned. A straight drag from a console window was not tried.
    window = out("C")
    assert names() == [["A"], ["B"], ["C"]], names()
    bottom_in_use()
    page, label, kept = page_of("C"), label_of("C"), terminal("C")
    del heard[:]
    drag(centre(label.label), bar, via=((bar[0], bar[1] - 120),))
    # The paned's drop site took it. An overshoot onto the bottom pane's strip would also put
    # the tab in that pane, through GtkNotebook's own drop, so the site is asked as well.
    _, left, above = paned.get_window().get_origin()
    origin = paned.get_allocation()
    place = (bar[0] - left - origin.x, bar[1] - above - origin.y)
    assert heard and heard[-1] == (*place, True), (heard, place)
    assert until(lambda: w.console_windows == ()), names()
    assert not window.get_visible()
    assert until(lambda: w.dragged_tab is None) and w.pending_join is None
    assert names() == [["A"], ["B", "C"]], names()
    assert page_of("C") is page and page.get_parent() is page_of("B").get_parent()
    assert label_of("C") is label and label.get_parent() is page.get_parent()
    assert terminal("C") is kept
    run("C", "echo back-$KEPT", "back-yes")

    # A quick flick: the idle's pointer checks are real, and so is the move.
    window = out("C")
    assert names() == [["A"], ["B"], ["C"]], names()
    bottom_in_use()
    point(*bar)
    pump(0.3)
    assert w.pointer_on_split_bar()
    assert w.move_out_after_drag(page_of("C")) is False
    assert until(lambda: w.console_windows == ()), names()
    assert not window.get_visible()
    assert names() == [["A"], ["B", "C"]], names()
    assert page_of("C") is page and page.get_parent() is page_of("B").get_parent()
    assert label_of("C") is label and label.get_parent() is page.get_parent()
    assert terminal("C") is kept
    run("C", "echo flick-$KEPT", "flick-yes")

elif scenario == "a-tab-reorders-in-its-strip":
    # A reorder within the strip begins no drag, so the handler on motion leaves it alone.
    open_tabs("A", "B", "C")
    begun = []
    w.nbConsole.connect("drag-begin", lambda *_args: begun.append(1))
    drag(centre(label_of("A").label), centre(label_of("C").label))
    assert names() == [["B", "C", "A"]], names()
    assert begun == [], begun
    assert w.dragged_tab is None

elif scenario == "a-tab-reorders-after-a-drag-that-never-ended":
    # A drag whose drag-end never came leaves dragged_tab set. The press that starts the
    # next one ends it, or its motion would be swallowed and no tab could be moved again.
    open_tabs("A", "B", "C")
    w.dragged_tab = page_of("B")
    drag(centre(label_of("A").label), centre(label_of("C").label))
    assert names() == [["B", "C", "A"]], names()
    assert w.dragged_tab is None

elif scenario == "a-tab-comes-back-from-a-drag-that-never-ended":
    # A drag whose answer never comes (#533). Under Wayland the compositor can ignore the
    # drag GTK began, and GtkNotebook then keeps the tab's label in the drag's icon, and
    # draws no current tab, until a drag-end that never arrives. The next press on a tab bar
    # ended GCM's side of it (#401) and now ends GTK's too. Under X11 GDK grabs the pointer
    # for a drag, so no press reaches a notebook during one: the drag here is a real one,
    # held by XTest, and the press is the handler called by hand with a real Gdk.EventButton
    # (what the button-press-event signal passes it), as Wayland would deliver the next one.
    open_tabs("A", "B", "C")
    notebook = w.nbConsole
    notebook.set_current_page(notebook.page_num(page_of("B")))
    pump()
    page, label, kept = page_of("B"), label_of("B"), terminal("B")
    before, places = names(), [centre(label_of(name).label) for name in "ABC"]
    seen = []

    def failed(_notebook, _context, result):
        seen.append(("drag-failed", result))
        return False

    notebook.connect("drag-failed", failed)
    notebook.connect("drag-end", lambda *_args: seen.append(("drag-end", None)))

    # B's tab, dragged from its strip into its console, with the button still down.
    hold(places[1], centre(kept))
    assert until(lambda: label.get_parent() is not notebook), "no drag began"
    assert w.dragged_tab is page and isinstance(w.dragged_context, Gdk.DragContext)
    assert seen == [], seen

    press = Gdk.EventButton()
    press.type = Gdk.EventType.BUTTON_PRESS
    press.button = 1
    assert w.on_notebook_button_press(notebook, press) is False
    # Both came inside the cancel, before the handler returned: a drag-end that came later
    # could clear the state of a drag begun meanwhile.
    assert seen == [("drag-failed", Gtk.DragResult.ERROR), ("drag-end", None)], seen

    assert until(lambda: label.get_parent() is notebook), "GTK's drag was not ended"
    pump(0.8)
    # Once each, in GTK's order, and the failure an ERROR. A failure for want of a target
    # asks for a window through create-window (#255), and none opened.
    assert seen == [("drag-failed", Gtk.DragResult.ERROR), ("drag-end", None)], seen
    assert w.dragged_tab is None and w.dragged_context is None and w.pending_join is None
    assert w.console_windows == (), names()
    assert names() == before, names()
    assert page_of("B") is page and label_of("B") is label and terminal("B") is kept
    assert [centre(label_of(name).label) for name in "ABC"] == places

    # The button goes up over the console. Nothing is left of the drag: a click selects a
    # tab, and a tab still reorders in its strip. The click is a real press, which shows
    # that the event handed to the handler above is the class a press brings.
    heard = []

    def hear(_notebook, event):
        # Read inside the handler: GTK frees the event once the signal has run, and a field
        # read later can find another event's memory (#537's scenario read button 0 so).
        heard.append((type(event), event.type, event.button))
        return False

    notebook.connect("button-press-event", hear)
    button(1, False)
    pump(0.5)
    point(*places[2])
    pump(0.1)
    button(1, True)
    button(1, False)
    assert until(lambda: notebook.get_current_page() == notebook.page_num(page_of("C")))
    assert heard and heard[-1] == (type(press), press.type, press.button), heard
    drag(centre(label_of("A").label), centre(label_of("C").label))
    assert names() == [["B", "C", "A"]], names()
    assert w.dragged_tab is None
    assert seen == [("drag-failed", Gtk.DragResult.ERROR), ("drag-end", None)], seen

elif scenario == "a-tab-comes-back-at-the-release-of-a-drag-that-never-ended":
    # The same drag, ended sooner (#537). Under WSLg every drag the compositor never took had
    # its button-1 release reach a notebook within 32 ms of drag-begin, and the release now
    # ends GTK's drag as the button goes up, where #533's press ended it at the next click on
    # a tab bar. Under X11 GDK grabs the pointer for a drag, so no release reaches a notebook
    # during one: the drag here is a real one, held by XTest, and the release is the handler
    # called by hand with a real Gdk.EventButton (what the button-release-event signal passes
    # it), as Wayland would deliver it.
    open_tabs("A", "B", "C")
    notebook = w.nbConsole
    notebook.set_current_page(notebook.page_num(page_of("B")))
    pump()
    page, label, kept = page_of("B"), label_of("B"), terminal("B")
    before, places = names(), [centre(label_of(name).label) for name in "ABC"]
    seen = []

    def failed(_notebook, _context, result):
        seen.append(("drag-failed", result))
        return False

    notebook.connect("drag-failed", failed)
    notebook.connect("drag-end", lambda *_args: seen.append(("drag-end", None)))

    # B's tab, dragged from its strip into its console, with the button still down.
    hold(places[1], centre(kept))
    assert until(lambda: label.get_parent() is not notebook), "no drag began"
    assert w.dragged_tab is page and isinstance(w.dragged_context, Gdk.DragContext)
    assert seen == [], seen

    # The release of another button is not the drag's: nothing ends.
    other = Gdk.EventButton()
    other.type = Gdk.EventType.BUTTON_RELEASE
    other.button = 3
    assert w.on_notebook_button_release(notebook, other) is False
    pump(0.3)
    assert seen == [], seen
    assert w.dragged_tab is page and isinstance(w.dragged_context, Gdk.DragContext)
    assert label.get_parent() is not notebook

    release = Gdk.EventButton()
    release.type = Gdk.EventType.BUTTON_RELEASE
    release.button = 1
    assert w.on_notebook_button_release(notebook, release) is False
    # Both came inside the cancel, before the handler returned: a drag-end that came later
    # could clear the state of a drag begun meanwhile.
    assert seen == [("drag-failed", Gtk.DragResult.ERROR), ("drag-end", None)], seen

    assert until(lambda: label.get_parent() is notebook), "GTK's drag was not ended"
    pump(0.8)
    # Once each, in GTK's order, and the failure an ERROR. A failure for want of a target
    # asks for a window through create-window (#255), and none opened.
    assert seen == [("drag-failed", Gtk.DragResult.ERROR), ("drag-end", None)], seen
    assert w.dragged_tab is None and w.dragged_context is None and w.pending_join is None
    assert w.console_windows == (), names()
    assert names() == before, names()
    assert page_of("B") is page and label_of("B") is label and terminal("B") is kept
    assert [centre(label_of(name).label) for name in "ABC"] == places

    # The button goes up over the console. Nothing is left of the drag: a click selects a
    # tab, and a tab still reorders in its strip. The click is a real press and release,
    # which shows that the event handed to the handler above is the class a release brings.
    # What a release holds is read inside the handler: an event kept past it read as another
    # type with button 0, measured.
    heard = []

    def hear(_notebook, event):
        heard.append((type(event), event.type, event.button))
        return False

    notebook.connect("button-release-event", hear)
    button(1, False)
    pump(0.5)
    point(*places[2])
    pump(0.1)
    button(1, True)
    button(1, False)
    assert until(lambda: notebook.get_current_page() == notebook.page_num(page_of("C")))
    pump(0.3)
    assert heard and set(heard) == {(type(release), release.type, release.button)}, heard
    drag(centre(label_of("A").label), centre(label_of("C").label))
    assert names() == [["B", "C", "A"]], names()
    assert w.dragged_tab is None
    assert seen == [("drag-failed", Gtk.DragResult.ERROR), ("drag-end", None)], seen

elif scenario == "a-compositor-that-starts-later-gives-transparency":
    # On X11 GTK takes the owner of the selection _NET_WM_CM_S0 for the compositor. So a second
    # client that takes it, and gives it up, has the real screen emit the real signal, as
    # picom's start and end do (#660).
    gdk_screen = Gdk.Screen.get_default()
    rgba = gdk_screen.get_rgba_visual()
    assert rgba is not None and not gdk_screen.is_composited()
    selection = Gdk.Atom.intern("_NET_WM_CM_S0", False)
    compositor = Gtk.Clipboard.get_for_display(Gdk.Display.open(os.environ["DISPLAY"]), selection)

    def start():
        compositor.set_text("compositor", -1)
        assert until(gdk_screen.is_composited)
        pump(0.5)

    def stop():
        compositor.clear()
        assert until(lambda: not gdk_screen.is_composited())
        pump(0.5)

    def drawn(window):
        return window.get_window().get_visual()

    def kept(window):
        """What the start of a compositor must leave as it is."""
        return window.get_visible(), window.get_mapped(), window.get_size(), window.get_position()

    def alpha(name):
        return round(terminal(name).get_color_background_for_draw().alpha, 2)

    app.conf.TRANSPARENCY = 30
    open_tabs("A", "B", "C")
    for name in "ABC":
        run(name, "KEPT=" + name + "; echo ready", "ready")
    w.toggle_console_window(page_of("B"))
    windows = (w.wMain, window_of("B"))
    for number, window in enumerate(windows, 1):
        window.move(40 * number, 30 * number)
    use(w.wMain)
    w.wMain.set_focus(terminal("A"))
    pump(0.5)
    before = [kept(window) for window in windows]
    assert before[0][3] == (40, 30), before  # not where one shown again would go, (0, 0)
    assert [drawn(window) == rgba for window in windows] == [False, False]
    assert [alpha(name) for name in "ABC"] == [1, 1, 1]

    start()
    assert [drawn(window) == rgba for window in windows] == [True, True]
    assert [kept(window) for window in windows] == before, [kept(window) for window in windows]
    # A window manager gives the keyboard to the window shown last, measured under openbox. There
    # is none here, so this reads that the active window is the X window made last.
    main, console = (window.get_window().get_xid() for window in windows)
    assert main > console, (main, console)
    # Every console shows through, those already open too, and none has lost its session.
    assert [alpha(name) for name in "ABC"] == [0.7, 0.7, 0.7]
    assert w.wMain.get_focus() is terminal("A"), w.wMain.get_focus()
    for name in "ABC":
        assert "ready" in screen(name), screen(name)
        run(name, "echo still-$KEPT", "still-" + name)

    stop()
    assert [alpha(name) for name in "ABC"] == [1, 1, 1]

    # A window that is hidden stays so. One already on the visual is not made again, which
    # would bring it to the front each time a compositor restarts.
    w.toggle_console_window(page_of("C"))
    hidden = window_of("C")
    hidden.hide()
    pump()
    assert drawn(hidden) != rgba
    same = w.wMain.get_window()
    start()
    assert drawn(hidden) == rgba and not hidden.get_visible() and not hidden.get_mapped()
    assert w.wMain.get_window() is same
    assert [kept(window) for window in windows] == before, [kept(window) for window in windows]
    assert [alpha(name) for name in "ABC"] == [0.7, 0.7, 0.7]
    hidden.show()
    run("C", "echo back-$KEPT", "back-C")

elif scenario == "untraced-catches-no-user-signal":
    # GCM_TRACE is unset: no handler for SIGUSR1 or SIGUSR2 is installed, which only the
    # process's own table of caught signals shows (#507).
    caught = int([l for l in open("/proc/self/status") if l.startswith("SigCgt")][0].split()[1], 16)
    assert not caught & (1 << (signal.SIGUSR1 - 1)), hex(caught)
    assert not caught & (1 << (signal.SIGUSR2 - 1)), hex(caught)

elif scenario == "a-drag-is-traced":
    caught = int([l for l in open("/proc/self/status") if l.startswith("SigCgt")][0].split()[1], 16)
    assert caught & (1 << (signal.SIGUSR1 - 1)), hex(caught)
    assert caught & (1 << (signal.SIGUSR2 - 1)), hex(caught)
    open_tabs("A", "B", "C")
    run("B", "KEPT=yes; echo ready", "ready")
    w.move_to_new_window(page_of("C"))
    pump(0.5)
    window = window_of("C")
    window.move(1000, 300)
    pump(0.5)
    drag(centre(label_of("B").label), centre(terminal("C")))
    assert names() == [["A"], ["C", "B"]], names()
    pump(0.5)
    # Then a tab dropped on the bare root window.
    drag(centre(label_of("A").label), (100, 900))
    pump(0.5)
    open(os.path.join(app.CONFIG_DIR, "trace-mark"), "w").write("after the drops\nsecond line\n")
    os.kill(os.getpid(), signal.SIGUSR1)
    pump(0.5)
    os.kill(os.getpid(), signal.SIGUSR2)
    pump(0.5)

else:
    raise SystemExit("no scenario " + scenario)
print("OK")
'''


def _private_display(size="1920x1080x24"):
    """An Xvfb of the scenario's own, as (process, display).

    The number is chosen free and then bound, and two workers can choose the same one.
    The one that loses sees the other's server come up, and its own exits only once it
    finds the lock taken, which under load took longer than the wait meant for it. Two
    scenarios then shared a display: each one's keys reached the other's windows, and
    the first to finish took the server down under the other, which exited with status
    1 and no word why. So a display counts as its own only once the lock file Xvfb
    writes names its own process.
    """
    started = xdisplay.start(size)
    if started is None:
        pytest.fail("no Xvfb of its own came up")
    return started


def _run_scenario(scenario, tmp_path, **extra):
    """Run `scenario` of _SCRIPT on a display of its own; the result, GCM_TRACE as `extra`
    gives it and otherwise unset."""
    pytest.importorskip("gi", reason="PyGObject not available")
    process, display = _private_display()
    environment = dict(os.environ, DISPLAY=display, GDK_BACKEND="x11")
    for name in ("WAYLAND_DISPLAY", "GDK_SCALE", "GDK_DPI_SCALE", "XDG_CONFIG_HOME", "GCM_TRACE"):
        environment.pop(name, None)
    environment.update(extra)
    try:
        return subprocess.run(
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


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb for a display of its own")
@pytest.mark.parametrize(
    "scenario",
    [
        "out-by-its-menu-and-back-by-its-key",
        "a-key-in-a-console-window-acts-on-its-tab",
        "a-mark-flags-the-console-window",
        "closing-it-moves-its-consoles-back",
        "every-console-comes-back",
        "it-closes-when-its-last-tab-leaves",
        "every-window-is-reached",
        "no-splits-in-a-console-window",
        "a-tab-dropped-outside-every-notebook",
        "a-tab-dropped-on-a-console-window-joins-it",
        "a-tab-dropped-on-the-main-window-joins-it",
        "a-tab-dropped-on-its-own-console-stays",
        "a-tab-dropped-on-a-splits-bar-stays",
        "a-tab-moved-out-with-the-pointer-on-a-splits-bar-stays",
        "a-tab-moved-out-over-a-notebook-stays-or-joins-it",
        "a-tab-from-a-console-window-let-go-on-a-splits-bar-joins-the-main-window",
        "a-tab-reorders-in-its-strip",
        "a-tab-reorders-after-a-drag-that-never-ended",
        "a-tab-comes-back-from-a-drag-that-never-ended",
        "a-tab-comes-back-at-the-release-of-a-drag-that-never-ended",
        "a-compositor-that-starts-later-gives-transparency",
        "untraced-catches-no-user-signal",
    ],
)
def test_a_console_window_against_real_gtk(scenario, tmp_path):
    result = _run_scenario(scenario, tmp_path)

    assert result.returncode == 0, result.stderr[-3000:]
    assert "OK" in result.stdout
    # PyGObject prints what a signal handler raises, and carries on.
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb for a display of its own")
def test_a_traced_drag_against_real_gtk(tmp_path):
    """GCM_TRACE=drag writes the drag's lines in order, to stderr, and GCM goes on (#507)."""
    result = _run_scenario("a-drag-is-traced", tmp_path, GCM_TRACE="drag")

    assert result.returncode == 0, result.stderr[-3000:]
    assert "OK" in result.stdout
    assert "Traceback" not in result.stderr.replace("most recent call first", "")
    assert glib_complaints(result.stderr) == []
    lines = [line for line in result.stderr.splitlines() if " drag: " in line]
    stamp = re.compile(r"^\[\s*\d+\.\d{3}\] drag: ")
    assert all(stamp.match(line) for line in lines), lines
    assert sum(" drag: environment " in line for line in lines) == 1
    assert "KEPT" not in "\n".join(lines)

    def position(text, start=0):
        found = [i for i, line in enumerate(lines) if i >= start and text in line]
        assert found, (text, lines)
        return found[0]

    # The first drag, in order: press, begin, the drop's two moves, end.
    press = position("button-press: button 1")
    begin = position("drag-begin: B from notebook 1", press)
    take = position("take_dropped_tab: B dropped on notebook 2", begin)
    end = position("drag-end: B", take)
    join = position("join_after_drop: B to notebook 2, drag is over", end)
    tabs = position("tabs notebook 1 (pane 1 of 1): A | notebook 2 (window 1): C, B", join)
    assert "stray labels: none" in lines[tabs]
    # Dropped on the bare root window, X11 asks for a window: measured, it emits no
    # drag-failed there, so none is asserted.
    created = position("create-window: A from notebook 1", tabs)
    assert not any("drag-failed" in line for line in lines)
    # GDK grabs the pointer for a drag under X11, so no release reached a notebook while one
    # was on, and the release that ends a drag the compositor never took (#537) has nothing
    # to end here.
    assert not any("button-release" in line and "drag of" in line for line in lines), lines
    position("tabs notebook 1", created)
    mark = position("=== MARK after the drops ===", created)
    assert "tabs notebook 1" in lines[mark + 1]
    assert "most recent call first" in result.stderr

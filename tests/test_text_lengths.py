"""A text's length is told to VTE and to GTK in bytes, not in characters (#614, #615), and a
search for a text VTE refuses finds nothing (#649).

`Vte.Regex.new_for_search` and `Gtk.Clipboard.set_text` take the length of their text in
bytes, and GCM gave them `len(text)`, which counts characters. Text with a non-ASCII
character lost its end: a search for `búsqueda` was one for `búsqued`, and Copy Address on
`höst.example` put `höst.exampl` on the clipboard. Each scenario runs real GCM code against a
real VTE or the real clipboard, in a process of its own, on an Xvfb of its own: the clipboard
belongs to the display, as the keyboard does.

Against the code before the fix:

- `a-word-with-non-ascii-characters` selected `búsqued`, `ññ`, `日`, `höst.exampl` and, for
  `año?`, raised AttributeError. The console holds a line that only begins like the word, and
  then the word: the search must select the word, not what the line shares with it. `año?` is
  `año\\?` once escaped, and `len` cut it to `año\\`, which VTE refuses; `init_search` then
  fell back to a search of its own, which raised.
- `copy-address` read back `höst.exampl`, `日本語.e`, and for `ñññ`, whose cut at 3 bytes falls
  inside its second character, text that is not valid UTF-8, with GTK's warnings.
- `a-pattern-vte-rejects` is #649's. VTE refuses 50,000 characters, and the search must then do
  what one for a word that is not there does, which each step measures beside it on the same
  terminal: VTE answers False, and the word an earlier search found is no longer selected. Before
  that fix the first press raised AttributeError in `init_search`, each later one KeyError in
  `find_word`, and that word stayed selected.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_connections import glib_complaints
from tests.test_console_window import _private_display

REPO = Path(__file__).resolve().parents[1]

# Each word a console is searched for, with a line that only begins like it. They go to the
# scenario as JSON, which is ASCII, so that no locale decides how its script is read.
WORDS = [
    ("búsqueda", "búsquedo"),
    ("ñññ", "ññ"),
    ("日本語", "日本"),
    ("höst.example", "höst.exampla"),
    ("año?", "año"),
]
# The addresses of the hosts whose Copy Address is read back from the clipboard. The cut of
# `ñññ` at 3 bytes falls inside its second character.
ADDRESSES = ["höst.example", "ñññ", "日本語.example"]

_SCRIPT = r'''
import faulthandler, json, logging, os, sys, time
faulthandler.dump_traceback_later(100, exit=True)
scenario, scratch, given = sys.argv[1], sys.argv[2], json.loads(sys.argv[3])
os.environ["HOME"] = os.path.join(scratch, "home")
os.makedirs(os.environ["HOME"])
sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gdk, Gtk, Vte
from gnome_connection_manager import app

app.conf.CHECK_UPDATES = False
app.conf.STARTUP_LOCAL = False  # only the consoles each scenario opens

windows = []  # each Gtk.OffscreenWindow stays referenced for as long as its terminal is used

def pump(seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

def until(condition, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        Gtk.main_iteration_do(False)
        time.sleep(0.005)
    return condition()

def text_of(terminal):
    text, _ = terminal.get_text_range_format(Vte.Format.TEXT, 0, 0, 20, 0)
    return text or ""

def console(*rows):
    """A real terminal, drawn offscreen, that holds `rows` once VTE has read them: it reads
    what is fed from the main loop."""
    window = Gtk.OffscreenWindow()
    window.set_default_size(800, 400)
    terminal = Vte.Terminal()
    window.add(terminal)
    window.show_all()
    windows.append(window)
    for row in rows:
        terminal.feed((row + "\r\n").encode())
    assert until(lambda: rows[-1] in text_of(terminal)), (rows, text_of(terminal))
    return terminal

def searcher(terminal, text):
    """A Wmain whose search box holds `text`, to search `terminal`: init_search and find_word
    read nothing else of it."""
    wmain = object.__new__(app.Wmain)
    entry = Gtk.Entry()
    entry.set_text(text)
    wmain.search_box = lambda: entry
    wmain.get_target_terminal = lambda: terminal
    return wmain

if scenario == "a-word-with-non-ascii-characters":
    selected = {}
    for word, decoy in given["words"]:
        terminal = console(decoy, word)
        wmain = searcher(terminal, word)
        try:
            wmain.init_search()
            wmain.find_word()
        except Exception as error:
            selected[word] = type(error).__name__
            continue
        selected[word] = terminal.get_text_selected(Vte.Format.TEXT)
    # Every pair is run and compared once, so that a failure shows each of them.
    assert selected == {word: word for word, _ in given["words"]}, selected

elif scenario == "a-pattern-vte-rejects":
    # An entry keeps 65,534 characters at most, and VTE refuses 40,000 as too large.
    texts = {"absent": "zzz", "refused": "a" * 50000}
    logged = []
    handler = logging.Handler()
    handler.emit = logged.append
    app.logger.addHandler(handler)

    def press(wmain, terminal, text, backwards):
        """Search for `text` as Find Next does, or Find Previous: which of VTE's searches ran
        and what it answered, and the text selected after it."""
        wmain.search_box().set_text(text)
        asked.clear()
        assert wmain.init_search() is True, len(text)
        wmain.find_word(backwards=backwards)
        pump(0.05)
        return list(asked), terminal.get_text_selected(Vte.Format.TEXT) or None

    for earlier in (None, "two"):
        for backwards in (False, True):
            terminal, asked = console("one", "two", "three"), []
            search = "search_find_previous" if backwards else "search_find_next"
            for name in ("search_find_next", "search_find_previous"):
                real = getattr(terminal, name)
                setattr(terminal, name, lambda name=name, real=real: asked.append((name, real())))
            wmain = searcher(terminal, "")
            seen = {}
            for name, text in texts.items():
                if earlier:
                    found = press(wmain, terminal, earlier, backwards)
                    assert found == ([(search, True)], earlier), (name, found)
                # Pressed twice: the second time init_search has nothing to set again.
                seen[name] = [press(wmain, terminal, text, backwards) for _ in range(2)]
            nothing = [([(search, False)], None)] * 2
            assert seen == {"absent": nothing, "refused": nothing}, (earlier, seen)
            # And the next search is as good as ever.
            assert press(wmain, terminal, "two", backwards) == ([(search, True)], "two")

    # Said once for each refused search, without what was searched for, or a traceback.
    assert [record.levelname for record in logged] == ["WARNING"] * 4, logged
    assert all(record.exc_info is None for record in logged), logged
    assert not any("aaa" in record.getMessage() for record in logged), logged

elif scenario == "copy-address":
    app.wMain = w = app.Wmain(application=None)
    # The path of a choice in the tree's menu: the application's action handler.
    application = app.GcmApplication()
    application._controller = w
    hosts = [
        app.Host("Lab", f"host-{number}", "", address, "", "", "", "22", "", "ssh", "")
        for number, address in enumerate(given["addresses"])
    ]
    app.groups.clear()
    app.groups["Lab"] = hosts
    w.updateTree()
    w.treeServers.expand_all()

    def row_of(host):
        rows = []

        def visit(model, path, iter_):
            if model.get_value(iter_, 1) is host:
                rows.append(path.copy())

        w.treeModel.foreach(visit)
        assert len(rows) == 1, (host.host, rows)
        return rows[0]

    clipboard = Gtk.Clipboard.get_default(Gdk.Display.get_default())
    copied = {}
    for host in hosts:
        selection = w.treeServers.get_selection()
        selection.unselect_all()
        selection.select_path(row_of(host))
        assert w.get_selected_host() is host, host.host
        application._on_action_copy_address(None, None)
        pump(0.1)
        copied[host.host] = clipboard.wait_for_text()
    # Every address is copied and compared once, so that a failure shows each of them.
    assert copied == {address: address for address in given["addresses"]}, copied

else:
    raise SystemExit("no scenario " + scenario)
print("OK")
'''


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb for a display of its own")
@pytest.mark.parametrize(
    "scenario",
    [
        "a-word-with-non-ascii-characters",
        "a-pattern-vte-rejects",
        "copy-address",
    ],
)
def test_text_lengths_against_real_gtk(scenario: str, tmp_path: Path) -> None:
    pytest.importorskip("gi", reason="PyGObject not available")
    given = json.dumps({"words": WORDS, "addresses": ADDRESSES})
    # The clipboard belongs to the display, as the keyboard does: another worker's test sets
    # it on the one the suite shares.
    process, display = _private_display()
    environment = dict(os.environ, DISPLAY=display, GDK_BACKEND="x11")
    for name in ("WAYLAND_DISPLAY", "GDK_SCALE", "GDK_DPI_SCALE", "XDG_CONFIG_HOME"):
        environment.pop(name, None)
    try:
        result = subprocess.run(
            [sys.executable, "-c", _SCRIPT, scenario, str(tmp_path), given],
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

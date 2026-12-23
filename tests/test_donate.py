"""The Donate button opens PayPal's page without waiting for it (#617).

Each scenario runs against real GTK in a process of its own, with nothing on its PATH but a fake
`xdg-open` (or nothing at all) and an audit hook that refuses to start any program from Python.
So nothing here can reach a real browser or send a request to PayPal.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_connections import glib_complaints
from tests.test_host_files import without_applications

REPO = Path(__file__).resolve().parents[1]

_SCRIPT = r'''
import faulthandler, os, signal, sys, time
from urllib.parse import parse_qs, urlsplit
faulthandler.dump_traceback_later(100, exit=True)
scenario, scratch = sys.argv[1], sys.argv[2]
os.environ["HOME"] = os.path.join(scratch, "home")
os.makedirs(os.environ["HOME"], exist_ok=True)
os.environ.pop("XDG_CONFIG_HOME", None)
os.environ["SHELL"] = "/bin/sh"
sys.argv = ["gcm"]

# The tripwire. Once armed, nothing may start a program from Python, whoever asks and whenever, so
# that a handler which runs xdg-open itself, or leaves that to an idle or a thread, is stopped
# before a process starts. GLib.spawn_async is C and does not pass here: what keeps a real
# xdg-open and a real launcher out of it is the PATH and the data folders the test gives it.
armed = []
STOPPED = ("subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.startfile")

def tripwire(event, args):
    if armed and event in STOPPED:
        raise RuntimeError(f"a test may not start a program: {event} {args!r}")

sys.addaudithook(tripwire)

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

def until(condition, seconds=10):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        Gtk.main_iteration_do(False)
        time.sleep(0.005)
    return condition()

temp = os.environ["TMPDIR"]
before = sorted(os.listdir(temp))

def complete(path):
    """Whether a file the fake xdg-open writes holds all it will: the shell creates it empty,
    then writes."""
    try:
        with open(path) as handle:
            return handle.read().endswith("\n")
    except FileNotFoundError:
        return False

def assert_paypal_link(url):
    """The saved button, by parts: a substring of a URL is no check of it."""
    parts = urlsplit(url)
    wanted = ("https", "www.paypal.com", "/cgi-bin/webscr", "")
    assert (parts.scheme, parts.netloc, parts.path, parts.fragment) == wanted, (
        f"not PayPal's page: {url}"
    )
    wanted_query = {"cmd": ["_s-xclick"], "hosted_button_id": ["10257762"]}
    assert parse_qs(parts.query, keep_blank_values=True) == wanted_query, (
        f"not the Donate button's saved button: {url}"
    )

def assert_no_new_file():
    """No temporary file, as Donate once wrote one and never deleted it."""
    now = sorted(os.listdir(temp))
    assert now == before, f"Donate left a file in the temp folder: {now}"

assert shown == [], shown
button = w.get_widget("btnDonate")

if scenario == "returns-at-once":
    # The fake writes what it was given, then its process id, and sleeps for 30 s.
    args_file, pid_file = os.path.join(scratch, "args"), os.path.join(scratch, "pid")
    armed.append(True)
    started = time.monotonic()
    button.clicked()
    took = time.monotonic() - started
    assert took < 10, f"Donate took {took:.1f} s to return: GCM waited for xdg-open"
    assert until(lambda: complete(args_file) and complete(pid_file)), "xdg-open was never run"
    pid = int(open(pid_file).read())
    try:
        given = open(args_file).read().splitlines()
        assert len(given) == 1, f"xdg-open was given {given}"
        url = given[0]
        assert_paypal_link(url)
        assert_no_new_file()
        assert shown == [], shown
    finally:
        # Out of the fake's 30 s, whatever was found. A fake that has gone already, which GLib
        # has then reaped, is no process to kill.
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
    # A failure xdg-open reports is said once it exits, which shows GCM was watching the child.
    assert until(lambda: shown), "GCM did not see xdg-open end"
    pump(0.3)
    assert shown == [f"Could not open {url}: xdg-open exited with status -9"], shown
elif scenario == "no-xdg-open":
    armed.append(True)
    button.clicked()
    pump(0.3)
    assert len(shown) == 1, shown
    said = "Could not open "
    assert shown[0].startswith(said), shown
    # GLib's words after the address are its own, and translated: only that there are some.
    url, _colon, reason = shown[0][len(said):].partition(": ")
    assert_paypal_link(url)
    assert reason, shown
else:
    raise SystemExit("no scenario " + scenario)
assert_no_new_file()
w.wMain.destroy()
print("OK")
'''


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for real GTK",
)
@pytest.mark.parametrize("scenario", ["returns-at-once", "no-xdg-open"])
def test_donate_against_real_gtk(tmp_path: Path, scenario: str) -> None:
    """The click is the real one, on the button. It returns at once with an `xdg-open` that
    never exits, hands it one address of PayPal's, and writes no file; with none, it says so."""
    pytest.importorskip("gi", reason="PyGObject not available")
    folders = {
        name: tmp_path / name for name in ("bin", "sandbox", "nothing", "share", "tmp", "scenario")
    }
    for folder in folders.values():
        folder.mkdir()
    # gdk-pixbuf on Ubuntu 26.04 decodes an SVG through glycin, which starts `bwrap` by name,
    # and GTK aborts on an icon it cannot load. So that program alone is on PATH beside the
    # fake, and nothing of the system's that could open a page.
    bwrap = shutil.which("bwrap")
    if bwrap:
        (folders["sandbox"] / "bwrap").symlink_to(bwrap)
    path = [str(folders["sandbox"])]
    if scenario == "returns-at-once":
        # Looked up here, while PATH is still the system's: the scenario's has no sleep on it, so
        # the fake ends in the whole name of one.
        sleeper = shutil.which("sleep")
        assert sleeper is not None, "no sleep to keep the fake xdg-open running"
        scratch = folders["scenario"]
        fake = folders["bin"] / "xdg-open"
        fake.write_text(
            "#!/bin/sh\n"
            f'printf "%s\\n" "$@" > "{scratch}/args"\n'
            f'echo $$ > "{scratch}/pid"\n'
            f"exec {sleeper} 30\n"
        )
        fake.chmod(0o755)
        path.insert(0, str(folders["bin"]))
    environment = dict(os.environ)
    for name in ("XDG_CONFIG_HOME", "BROWSER", "GDK_SCALE", "GDK_DPI_SCALE"):
        environment.pop(name, None)
    environment.update(
        PATH=os.pathsep.join(path),
        # GIO finds no application to launch, as in test_open_in_file_manager_against_real_gio.
        XDG_DATA_HOME=str(folders["nothing"]),
        XDG_CONFIG_DIRS=str(folders["nothing"]),
        XDG_DATA_DIRS=os.pathsep.join([str(folders["share"]), *without_applications(tmp_path)]),
        # So that a temporary file would show here.
        TMPDIR=str(folders["tmp"]),
    )

    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT, scenario, str(folders["scenario"])],
        capture_output=True,
        text=True,
        cwd=REPO,
        env=environment,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout[-2000:] + result.stderr[-3000:]
    assert "OK" in result.stdout
    # PyGObject prints what a signal handler raises, and carries on.
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []

"""GCM's text files are UTF-8 under any locale, and a file it reads is read as UTF-8 first (#662).

GCM opened gcm.conf, an export, a session log and a saved buffer with no encoding named, so
Python chose the locale's. Under a locale that is not UTF-8 a name with an umlaut was read as
the wrong characters. A name typed there was saved in the locale's encoding, beside the older
ones in UTF-8, and then GCM could not read its own file under a UTF-8 locale. A save, or a
session log, stopped at a character the encoding lacks.

Both tests run GCM's code in processes of their own, under locales built by `localedef` as
`tests/test_i18n.py` builds them (#618). `open()` takes the locale's encoding in C, not through
`locale.getencoding`, so patching that function here changes nothing about what the old code
did: only a process under a real locale fails on it. A script is ASCII, as the process decodes
its `-c` argument in the locale's encoding, and tells this one what it saw as JSON, which is
ASCII too. A process under a locale that is not UTF-8 writes its output in that encoding, so
this one reads it as UTF-8 with what is not valid replaced.

- `test_write_is_utf8_under_the_locale` is `configfile.write` and `configfile.load` alone,
  under each of three locales. On the old code the two that are not UTF-8 raise
  `UnicodeEncodeError` where the name holds a character their encoding lacks, `ü` for EUC-KR
  and Korean for Latin-1.
- `test_one_configuration_under_two_locales` is steps 1 to 3 of the issue through a real
  GCM, in a process each, sharing one home. On the old code step 2 reads the name as `MÃ¼ller`,
  its session log stops at the euro sign, Save Buffer raises `UnicodeEncodeError`, and step 3
  cannot read the file the second step saved.
"""

from __future__ import annotations

import codecs
import contextlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, NamedTuple

import pytest

from tests.test_connections import glib_complaints
from tests.test_i18n import _SCRUBBED, REPO, build_private_locale

# What else a process under a locale must not inherit from this one, beside `_SCRUBBED` and the
# LC_ variables: a folder of locales, and what makes Python read and write UTF-8 whatever the
# locale says, which would hide the fault.
_ALSO_SCRUBBED = {"LOCPATH", "PYTHONUTF8", "PYTHONIOENCODING", "PYTHONCOERCECLOCALE"}

# A name with a character Latin-1 lacks, Korean, and one EUC-KR lacks, `ü`.
NAME = "M\u00fcller \uc11c\ubc84"


def environment(name: str, locales: Path) -> dict[str, str]:
    """The environment of a process that runs under the locale `name`, built in `locales`."""
    kept = {
        key: value
        for key, value in os.environ.items()
        if key not in _SCRUBBED | _ALSO_SCRUBBED and not key.startswith("LC_")
    }
    return {**kept, "LC_ALL": name, "LOCPATH": str(locales)}


def locale_in(name: str, tmp_path: Path) -> Path:
    """The folder of the private locales, holding `name` unless `localedef` cannot build it."""
    locales = tmp_path / "locales"
    locales.mkdir()
    # C.UTF-8 is glibc's own, which LOCPATH leaves in place. The other two are built, and CI,
    # which fails on a skip, has what builds them.
    if name != "C.UTF-8" and not (
        shutil.which("localedef") and build_private_locale(name, locales)
    ):
        pytest.skip(f"localedef cannot build {name} here")
    return locales


def codec_of(name: object) -> str | None:
    """Python's name of the codec `name` names, so that `iso8859-1` and `ISO-8859-1` are one."""
    try:
        return codecs.lookup(str(name)).name
    except LookupError:
        return None


# -- configfile.write and configfile.load, under a real locale ------------------------------

# Writes a configuration whose host has NAME and reads the file back, in the locale this
# process runs under. It tells what the locale is, what `open` would use there, the text the
# parser made, and the name `load` read: the file's bytes are read by the test.
_WRITE = r"""
import configparser, io, json, locale, os, sys
from pathlib import Path
from gnome_connection_manager.utils import configfile

path = Path(sys.argv[1])
config = configparser.RawConfigParser()
config.add_section("host 1")
config.set("host 1", "name", "M\u00fcller \uc11c\ubc84")
text = io.StringIO()
config.write(text)
with open(os.devnull, "w") as probe:
    opens_in = probe.encoding
facts = {"locale": locale.getencoding(), "open": opens_in, "text": text.getvalue()}
configfile.write(path, config, 0o600)
facts["read"] = configfile.load(path).config.get("host 1", "name")
print(json.dumps(facts))
"""


@pytest.mark.parametrize(
    ("name", "codec"),
    [
        pytest.param("C.UTF-8", "utf-8", id="C.UTF-8"),
        pytest.param("de_DE.ISO-8859-1", "iso8859-1", id="de_DE.ISO-8859-1"),
        pytest.param("ko_KR.EUC-KR", "euc_kr", id="ko_KR.EUC-KR"),
    ],
)
def test_write_is_utf8_under_the_locale(name: str, codec: str, tmp_path: Path) -> None:
    """The file `configfile.write` makes is the text in UTF-8, and `load` reads it as it was.

    The two locales that are not UTF-8 fail on the old code, where `write` encoded with
    `open`'s default: Latin-1 has no Korean and EUC-KR has no `ü`, so `write` raised
    `UnicodeEncodeError`. `C.UTF-8` is the control, which passes there. The locale must really
    be in force: one that cannot be set leaves Python in C, which it makes UTF-8, and every
    case would pass without having been under a locale at all.
    """
    assert _WRITE.isascii()
    locales = locale_in(name, tmp_path)
    folder = tmp_path / "out"
    folder.mkdir()

    result = subprocess.run(
        [sys.executable, "-c", _WRITE, str(folder / "gcm.conf")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=REPO,
        env=environment(name, locales),
        stdin=subprocess.DEVNULL,
        timeout=60,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    facts = json.loads(result.stdout.splitlines()[-1])
    assert (codec_of(facts["locale"]), codec_of(facts["open"])) == (codec, codec), facts
    written = (folder / "gcm.conf").read_bytes()
    assert written == facts["text"].encode("utf-8")
    assert NAME.encode("utf-8") in written
    # Read back in the locale it was written in, whatever that is.
    assert facts["read"] == NAME
    assert list(folder.iterdir()) == [folder / "gcm.conf"], "write left a file beside it"


# -- steps 1 to 3 of the issue, through a real GCM ------------------------------------------

# One GCM, which `job` says what to do in: "save" a host through the host dialog, "edit" it and
# open a console with logging on, or just "start". Each runs GCM through `app.main`, as the
# launcher does, and at its end quits as a person does. What a person does is done here: the
# host dialog is filled and its OK handler run, the file chooser Save Buffer opens and each
# message are found among the toplevels and answered, each window once, by a timer that runs
# through their modal loops. Every wait is for a state, bar the watchdog. It prints one line
# last, what it saw, as JSON. A message shown before the window exists, as `main` shows one for
# a file it cannot read, is taken by the same timer, and `main` then exits.
_SCENARIO = r'''
import faulthandler, json, locale, os, sys, time, traceback
from pathlib import Path

faulthandler.dump_traceback_later(90, exit=True)
job = json.loads(sys.argv[1])
step, home, scratch = job["step"], job["home"], Path(job["scratch"])
saved = scratch / "saved"
os.environ["HOME"] = home
os.environ.pop("XDG_CONFIG_HOME", None)
# A local console runs $SHELL, which app.py reads as it is imported: one that prints nothing,
# so that what this scenario feeds the terminal is all it holds.
os.environ["SHELL"] = str(scratch / "quiet")
sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gio, GLib, Gtk
from gnome_connection_manager import app

assert app.CONFIG_DIR.startswith(home), app.CONFIG_DIR
app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
with open(os.devnull, "w") as probe:
    opens_in = probe.encoding
facts = {"step": step, "locale": locale.getencoding(), "open": opens_in, "shown": [],
         "gave up on": [], "error": None}
answered, looked = [], {}
started = time.monotonic()

def met(window, seen):
    return any(window is each for each in seen)

def contents(path):
    try:
        return Path(path).read_bytes()
    except OSError:
        return b""

def hosts():
    return [[host.name, host.description]
            for group in sorted(app.groups) for host in app.groups[group]]

def until(condition, what, seconds=20):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        Gtk.main_iteration_do(False)
        time.sleep(0.005)
    facts["gave up on"].append(what)
    return False

def choose(window):
    # Told the folder and the name it holds once, and answered once it gives the file (#675):
    # a chooser takes a file only when its folder is loaded, which it shows by giving it.
    name = window.get_current_name()
    if id(window) not in looked:
        looked[id(window)] = time.monotonic()
        window.set_current_folder(str(saved))
        window.set_current_name(name)
    elif window.get_filename() == str(saved / name):
        answered.append(window)
        facts["saved file"] = str(saved / name)
        window.response(Gtk.ResponseType.OK)
    elif time.monotonic() - looked[id(window)] > 20:
        answered.append(window)
        facts["chooser held"] = [name, window.get_filename()]
        window.response(Gtk.ResponseType.CANCEL)

def answer():
    for window in Gtk.Window.list_toplevels():
        if not window.get_visible() or met(window, answered):
            continue
        if isinstance(window, Gtk.FileChooserDialog):
            choose(window)
        elif isinstance(window, Gtk.MessageDialog):
            answered.append(window)
            texts = [window.get_property(name) for name in ("text", "secondary-text")]
            facts["shown"].append(texts)
            window.response(Gtk.ResponseType.OK)
    return True

def log_and_save_a_buffer(controller):
    """A console with logging on, a line with a character no Latin-1 text holds fed to its
    terminal, and Save Buffer as the action does it."""
    logged = app.Host("", "logtab")
    logged.log = True
    controller.addTab(controller.nbConsole, logged)
    page = controller.nbConsole.get_nth_page(controller.nbConsole.get_n_pages() - 1)
    terminal = app.page_terminal(page)
    until(lambda: getattr(terminal, "child_pid", None), "the console's program to start")
    log = Path(terminal.session_stem + ".log")
    facts["log"] = str(log)
    # The log is written once the cursor leaves a row, so the line ends with a newline.
    terminal.feed((job["feed"] + "\r\n").encode("utf-8"))
    until(lambda: job["feed"].encode("utf-8") in contents(log), "the log to hold the line")
    controller.lastPath = str(saved)
    try:
        facts["saved"] = controller.show_save_buffer(terminal)
    except Exception:
        facts["saved"] = False
        facts["save raised"] = traceback.format_exc().splitlines()[-1]

def work(application, controller):
    if step == "save":
        dialog = app.Whost()
        dialog.init("Work")
        dialog.txtName.set_text(job["name"])
        dialog.txtHost.set_text("mueller.example")
        dialog.on_okbutton1_clicked(None)
        facts["hosts after the save"] = hosts()
    else:
        facts["hosts at the start"] = hosts()
    if step == "edit":
        [host] = app.groups["Work"]
        dialog = app.Whost()
        dialog.init("Work", host)
        dialog.txtDescription.set_text(job["description"])
        dialog.on_okbutton1_clicked(None)
        facts["hosts after the edit"] = hosts()
        log_and_save_a_buffer(controller)
        # A console is open as GCM quits, which it would ask about.
        app.conf.CONFIRM_ON_EXIT = False
    application.activate_action("quit", None)

def tick():
    # Once GCM is up: `_controller` is set as `Wmain` has been made, the configuration read.
    application = Gio.Application.get_default()
    controller = getattr(application, "_controller", None)
    if controller is None:
        if application is not None and time.monotonic() - started > 45:
            facts["error"] = "GCM did not come up in 45 s"
            application.quit()
            return False
        return True
    try:
        work(application, controller)
    except BaseException:
        facts["error"] = traceback.format_exc()
        application.quit()
    return False

GLib.timeout_add(100, answer)
GLib.timeout_add(50, tick)
try:
    facts["status"] = app.main(["gcm"])
except SystemExit as stopped:
    facts["status"] = stopped.code
print(json.dumps(facts), flush=True)
sys.exit(facts["status"] or 0)
'''

# What the second process types, and the line it feeds a console: `€` is in no Latin-1 text.
DESCRIPTION = "Gr\u00fcn"
FEED = "price: 5 \u20ac"
HOST = "M\u00fcller"


class Step(NamedTuple):
    """What one GCM of the scenario did, and what it left in gcm.conf."""

    code: object  # its exit status, or "timeout"
    facts: dict[str, Any]  # the JSON it printed last, or nothing where it printed none
    stderr: str
    config: bytes  # gcm.conf as the step left it


def raised(stderr: str) -> list[str]:
    """The line each traceback in `stderr` ended with: what was raised."""
    lines = stderr.splitlines()
    return [
        next((later for later in lines[number + 1 :] if later and not later.startswith(" ")), "")
        for number, line in enumerate(lines)
        if "Traceback" in line
    ]


def as_text(output: str | bytes | None) -> str:
    """What a timed-out child had written: `TimeoutExpired` holds bytes even where `text`."""
    if isinstance(output, bytes):
        return output.decode("utf-8", errors="replace")
    return output or ""


def run_gcm(job: dict[str, str], name: str, locales: Path, home: Path) -> Step:
    """One GCM of the scenario under the locale `name`, and gcm.conf as it left it."""
    assert _SCENARIO.isascii()
    try:
        done = subprocess.run(
            [sys.executable, "-c", _SCENARIO, json.dumps({**job, "home": str(home)})],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            cwd=REPO,
            env=environment(name, locales),
            stdin=subprocess.DEVNULL,
            timeout=120,
        )
        code, out, err = done.returncode, done.stdout, done.stderr
    except subprocess.TimeoutExpired as expired:
        code, out, err = "timeout", as_text(expired.stdout), as_text(expired.stderr)
    facts: dict[str, Any] = {}
    lines = out.splitlines()
    if lines:
        with contextlib.suppress(ValueError):  # no facts: the exit status and stderr say why
            facts = json.loads(lines[-1])
    config = home / ".config" / "gcm" / "gcm.conf"
    return Step(code, facts, err, config.read_bytes() if config.is_file() else b"")


def utf8_holding(config: bytes, *lines: str) -> bool:
    """Whether `config` is valid UTF-8 and has each of `lines` in it, as that encodes them."""
    try:
        config.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return all(line.encode("utf-8") in config.splitlines() for line in lines)


def file_holds(path: object, text: str) -> bool:
    """Whether the file at `path`, a string a child gave or nothing, holds `text` as UTF-8."""
    if not isinstance(path, str) or not Path(path).is_file():
        return False
    return text.encode("utf-8") in Path(path).read_bytes()


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for real windows")
@pytest.mark.skipif(sys.platform == "win32", reason="the console runs a POSIX shell script")
def test_one_configuration_under_two_locales(tmp_path: Path) -> None:
    """Both texts read as they were typed under each locale, and nothing a locale lacks is lost.

    Step 1 saves a host called Müller through the host dialog under `C.UTF-8`. Step 2 starts
    GCM on that configuration under `de_DE.ISO-8859-1`, where the name must read `Müller` and
    not `MÃ¼ller`, gives the host the description `Grün`, and opens a console with logging on
    whose terminal gets a line with the euro sign, which Latin-1 lacks: the session log must
    hold it, and so must the file Save Buffer writes. Step 3 starts GCM under `C.UTF-8` again,
    which must start and read both texts. gcm.conf is valid UTF-8 holding both at the end of
    steps 2 and 3.

    All three run before anything is judged, so that a failure names everything that went
    wrong. On the old code step 2 reads `MÃ¼ller`, the euro sign stops the log and Save
    Buffer, each with a `UnicodeEncodeError`, and step 3 stops at `main`'s message that the
    file cannot be read. A wait that times out is a fact too, and a process is ended after
    90 s, so none of it can hang.
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    legacy = "de_DE.ISO-8859-1"
    locales = locale_in(legacy, tmp_path)
    home, scratch = tmp_path / "home", tmp_path / "scratch"
    home.mkdir()
    (scratch / "saved").mkdir(parents=True)
    quiet = scratch / "quiet"
    quiet.write_text("#!/bin/sh\nexec sleep 600\n", encoding="utf-8")
    quiet.chmod(0o755)
    job = {"scratch": str(scratch), "name": HOST, "description": DESCRIPTION, "feed": FEED}

    runs = {
        "1 save": run_gcm({**job, "step": "save"}, "C.UTF-8", locales, home),
        "2 edit": run_gcm({**job, "step": "edit"}, legacy, locales, home),
        "3 start": run_gcm({**job, "step": "start"}, "C.UTF-8", locales, home),
    }

    saved, edited, started = runs["1 save"], runs["2 edit"], runs["3 start"]
    both = ("name = " + HOST, "description = " + DESCRIPTION)
    checks: list[tuple[str, object, object]] = []
    for label, run in runs.items():
        facts = run.facts
        checks += [
            (f"{label}: exit status", run.code, 0),
            (f"{label}: facts printed", bool(facts), True),
            (f"{label}: raised", raised(run.stderr), []),
            (f"{label}: GLib complaints", glib_complaints(run.stderr), []),
            (f"{label}: messages shown", facts.get("shown"), []),
            (f"{label}: error", facts.get("error"), None),
            (f"{label}: waits that gave up", facts.get("gave up on"), []),
        ]
    checks += [
        ("1 save: the host saved", saved.facts.get("hosts after the save"), [[HOST, ""]]),
        ("1 save: gcm.conf holds the name in UTF-8", utf8_holding(saved.config, both[0]), True),
        ("2 edit: the locale in force", codec_of(edited.facts.get("locale")), "iso8859-1"),
        ("2 edit: what open uses there", codec_of(edited.facts.get("open")), "iso8859-1"),
        ("2 edit: the host read", edited.facts.get("hosts at the start"), [[HOST, ""]]),
        (
            "2 edit: the host after the edit",
            edited.facts.get("hosts after the edit"),
            [[HOST, DESCRIPTION]],
        ),
        ("2 edit: the session log holds the line", file_holds(edited.facts.get("log"), FEED), True),
        ("2 edit: Save Buffer saved", edited.facts.get("saved"), True),
        ("2 edit: what Save Buffer raised", edited.facts.get("save raised"), None),
        ("2 edit: a chooser left unanswered", edited.facts.get("chooser held"), None),
        (
            "2 edit: the saved buffer holds the line",
            file_holds(edited.facts.get("saved file"), FEED),
            True,
        ),
        ("2 edit: gcm.conf is UTF-8 holding both", utf8_holding(edited.config, *both), True),
        ("3 start: the locale in force", codec_of(started.facts.get("locale")), "utf-8"),
        ("3 start: the host read", started.facts.get("hosts at the start"), [[HOST, DESCRIPTION]]),
        ("3 start: gcm.conf is UTF-8 holding both", utf8_holding(started.config, *both), True),
    ]

    wrong = [f"{what}: {got!r}, not {want!r}" for what, got, want in checks if got != want]
    if wrong:
        said = [
            f"{label} wrote:\n{run.stderr[-1500:]}"
            for label, run in runs.items()
            if run.code and run.stderr.strip()
        ]
        pytest.fail("\n".join(["", *wrong, *said]), pytrace=False)

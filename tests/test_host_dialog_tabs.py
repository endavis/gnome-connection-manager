"""The host dialog's tabs per connection type, in the real dialog (#277): SSH's options
and its port forwarding only for SSH, and the Terminal tab only for a host whose tab is a
terminal. And a host saved before they moved, of each type, opens with every value in
place and is saved as it was."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.test_connections import glib_complaints

REPO = Path(__file__).resolve().parents[1]

# HOME is redirected so this can never touch a real configuration. A page is known by a
# widget on it, so that the tabs read the same in any language.
_SCRIPT = r"""
import configparser, json, os, sys, tempfile, time
scenario, vnc = sys.argv[1], sys.argv[2]
os.environ["HOME"] = tempfile.mkdtemp(); os.environ.pop("XDG_CONFIG_HOME", None)
sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app
from gnome_connection_manager.utils import connections
from gnome_connection_manager.utils.configfile import HOST_PREFIX

app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
app.wMain = w = app.Wmain(application=None)
# As with gtk-vnc, which draws a VNC host's desktop in its tab, or without it, wherever
# this runs. Only whether VNC has a page is read.
app.TYPE_PAGES = {"vnc": object} if vnc == "drawn" else {}

def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

MARKS = {
    "Properties": "txtName",
    "SSH": "txtPrivateKey",
    "Port forwarding": "treeTunel",
    "Commands": "txtCommands",
    "Terminal": "txtTerm",
}

def tabs(dialog):
    # The tabs drawn: a hidden page takes its tab with it.
    pump(0.2)
    notebook = dialog.get_widget("nbHost")
    drawn = []
    for n in range(notebook.get_n_pages()):
        page = notebook.get_nth_page(n)
        if not notebook.get_tab_label(page).get_mapped():
            continue
        names = [name for name, mark in MARKS.items() if dialog.get_widget(mark).is_ancestor(page)]
        names += [
            connections.named(type_id).settings_title
            for type_id, (own, _controls) in dialog.type_pages.items()
            if own is page
        ]
        assert len(names) == 1, (n, names)
        drawn += names
    return drawn

def opened(group="", host=None):
    dialog = app.Whost()
    dialog.init(group, host)
    dialog.get_widget("wHost").present()
    return dialog

shown = {}
if scenario == "tabs":
    for kind in connections.CONNECTION_TYPES:
        dialog = opened()
        dialog.cmbType.set_active_id(kind.id)
        shown[kind.id] = tabs(dialog)
        dialog.get_widget("wHost").destroy()
    # Back to SSH after a type that has none of its tabs.
    dialog = opened()
    spins = (dialog.get_widget("txtKeepAlive"), dialog.get_widget("txtCompressionLevel"))
    # Greyed as their boxes start, unticked, whatever the type.
    assert not any(spin.get_sensitive() for spin in spins)
    dialog.cmbType.set_active_id("web")
    tabs(dialog)
    dialog.cmbType.set_active_id("ssh")
    shown["ssh again"] = tabs(dialog)
    assert not any(spin.get_sensitive() for spin in spins)
    keep_alive = dialog.get_widget("chkKeepAlive")
    keep_alive.set_active(True)
    dialog.get_widget("chkCompression").set_active(True)
    assert all(spin.get_sensitive() for spin in spins)
    # Another type turns keep-alive off, and choosing SSH again shows it off. It stayed
    # ticked over a keep-alive of 0.
    dialog.cmbType.set_active_id("telnet")
    dialog.cmbType.set_active_id("ssh")
    assert not keep_alive.get_active() and not spins[0].get_sensitive()
    assert spins[0].get_text() == "0", spins[0].get_text()
    # Ten lines of commands at the least, in the font they are drawn in: the dialog is
    # as tall as its tallest page, and Properties is shorter now.
    commands = dialog.get_widget("txtCommands")
    notebook = dialog.get_widget("nbHost")
    [page] = [notebook.get_nth_page(n) for n in range(notebook.get_n_pages()) if commands.is_ancestor(notebook.get_nth_page(n))]
    notebook.set_current_page(notebook.page_num(page))
    pump(0.2)
    line = commands.create_pango_layout("Xg").get_pixel_size()[1]
    assert commands.get_parent().get_allocated_height() >= 10 * line, (commands.get_parent().get_allocated_height(), line)
    dialog.get_widget("wHost").destroy()
elif scenario == "round-trip":
    # A host of each type as an older GCM saved it, every value set, those of tabs its
    # type is no longer shown included. Port forwards are kept for SSH alone, and the
    # command after disconnecting for a host with a tab, as before, and its tab name (#349)
    # and its tab colour (#350). Its password has spaces at both ends (#634), and it holds
    # what a newer GCM may have written: a setting named after its type, one after a type
    # this GCM does not know, and an option of the host's own that has no dot (#635).
    for kind in connections.CONNECTION_TYPES:
        host = app.Host(
            "Work", kind.id + "-box", "kept as it was",
            "" if kind.id == "local" else "box.example", "alice", " s3cret ",
            "/home/alice/.ssh/id_ed25519", "2222",
            "8080:localhost:80" if kind.ssh_options else "", kind.id,
            "ls\n##D=1000\npwd", "120", "#00ff00", "#002b36",
            True, True, True, "9", "-v", True, 1, 2, "xterm-256color", True,
            "id-" + kind.id,
        )
        host.before_command = "true"
        host.after_command = "true" if kind.opens_tab else ""
        host.tab_name = "tpl {name} ({type})" if kind.opens_tab else ""
        host.tab_color = "#e01b24" if kind.opens_tab else ""
        host.prefix_keys = "CTRL+A,F5"
        if kind.id == "command":
            host.type_settings = {"command.line": "echo {name}"}
        if kind.id == "rdp":
            # A choice, a flag and text, each off its default (#278).
            host.type_settings = {
                "rdp.display": "all-monitors", "rdp.resize": "False",
                "rdp.size": "1920x1080", "rdp.scale": "150",
            }
        host.type_settings = {
            **host.type_settings, kind.id + ".future-setting": "1", "serial.speed": "9600",
        }
        host.unknown_options = {"future-flag": "yes"}
        app.groups.setdefault("Work", []).append(host)
    w.writeConfig()
    app.groups.clear()
    w.loadConfig()

    def sections():
        saved = configparser.RawConfigParser()
        saved.read(app.CONFIG_FILE)
        # By id, since an edit moves a host to the end of its folder's list. Not the
        # password, which is encrypted afresh with each save.
        return {
            saved.get(name, "id"): {key: value for key, value in saved.items(name) if key != "pass"}
            for name in saved.sections()
            if name.startswith(HOST_PREFIX)
        }

    before = sections()
    assert len(before) == len(connections.CONNECTION_TYPES), before
    for kind in connections.CONNECTION_TYPES:
        [host] = [host for host in app.groups["Work"] if host.type == kind.id]
        dialog = opened("Work", host)
        shown[kind.id] = tabs(dialog)
        dialog.on_okbutton1_clicked(None)
    after = sections()
    assert after == before, [(id, before[id], after.get(id)) for id in before if after.get(id) != before[id]]
    app.groups.clear()
    w.loadConfig()
    passwords = {host.type: host.password for host in app.groups["Work"]}
    assert set(passwords.values()) == {" s3cret "}, passwords

    # A change of type drops the settings of the type the host had, and keeps what this GCM
    # does not know, whatever type it is named after: an RDP host becomes SSH, an SSH host
    # RDP with a Size (#635).
    def retyped(host_id, type_id, size=None):
        [host] = [host for host in app.groups["Work"] if host.id == host_id]
        dialog = opened("Work", host)
        dialog.cmbType.set_active_id(type_id)
        if size is not None:
            dialog.type_pages["rdp"][1]["size"].set_text(size)
        dialog.on_okbutton1_clicked(None)

    retyped("id-rdp", "ssh")
    retyped("id-ssh", "rdp", "1280x720")
    changed = sections()
    assert changed["id-rdp"]["type"] == "ssh", changed["id-rdp"]
    assert changed["id-ssh"]["type"] == "rdp", changed["id-ssh"]
    assert not {key for key in changed["id-rdp"] if key.startswith("rdp.")} - {"rdp.future-setting"}, changed["id-rdp"]
    assert changed["id-ssh"]["rdp.size"] == "1280x720", changed["id-ssh"]
    for id, own in (("id-rdp", "rdp.future-setting"), ("id-ssh", "ssh.future-setting")):
        assert {key: changed[id].get(key) for key in (own, "serial.speed", "future-flag")} == {
            own: "1", "serial.speed": "9600", "future-flag": "yes"}, changed[id]
elif scenario == "unread-password":
    # A host of each type, and four more of SSH's, saved under one key and read under
    # another (#598).
    def stored():
        saved = configparser.RawConfigParser()
        saved.read(app.CONFIG_FILE)
        return {
            saved.get(name, "name"): saved.get(name, "pass")
            for name in saved.sections()
            if name.startswith(HOST_PREFIX)
        }

    def box_of(dialog):
        # The box as drawn, by its text, or None.
        pump(0.1)
        found, left = [], [dialog.get_widget("wHost")]
        while left:
            widget = left.pop()
            if isinstance(widget, Gtk.CheckButton) and widget.get_mapped() and widget.get_label() == app._("Keep the unreadable password"):
                found.append(widget)
            if isinstance(widget, Gtk.Container):
                left += widget.get_children()
        assert len(found) < 2, found
        return found[0] if found else None

    kinds = [kind.id for kind in connections.CONNECTION_TYPES]
    names = [*kinds, "typed", "none", "cleared", "wheel", "spaces"]
    for name in names:
        type_id = name if name in kinds else "ssh"
        host = app.Host(
            "Work", name, "", "" if type_id == "local" else "box.example", "alice", "s3cret",
            "", "22", "", type_id, "", "0", "", "", False, False, False, "", "", False, 0, 0, "", False, "id-" + name,
        )
        if type_id == "command":
            host.type_settings = {"command.line": "echo {name}"}
        app.groups.setdefault("Work", []).append(host)
    w.writeConfig()
    before, key = stored(), app.enc_passwd
    app.enc_passwd = "another key"
    app.groups.clear()
    w.loadConfig()
    for name in names:
        [host] = [host for host in app.groups["Work"] if host.name == name]
        dialog = opened("Work", host)
        box = box_of(dialog)
        assert box.get_active() and dialog.txtPass.get_text() == ""
        if name in ("typed", "cleared"):
            dialog.txtPass.set_text("new one")
            assert not box.get_active() and not box.get_sensitive()
        if name == "cleared":
            dialog.txtPass.set_text("")
            assert box.get_active() and box.get_sensitive()
            # A line end alone is nothing typed, as OK reads it: a paste brings one.
            dialog.txtPass.set_text("new one")
            dialog.txtPass.set_text("\n")
            assert box.get_active() and box.get_sensitive()
        if name == "spaces":
            # Spaces alone are a password, as OK reads it (#634).
            dialog.txtPass.set_text("  ")
            assert not box.get_active() and not box.get_sensitive()
        if name == "none":
            box.set_active(False)
        if name == "wheel":
            # A change of type leaves the box alone, as one the wheel over Type makes in
            # passing does. It empties the field for a type without credentials, and the
            # address for a local one, which OK refuses empty.
            for type_id in ("local", "web", "ssh"):
                dialog.cmbType.set_active_id(type_id)
                assert box_of(dialog) is box, type_id
                assert box.get_active() and box.is_sensitive(), type_id
                assert dialog.txtPass.get_text() == "", type_id
            dialog.txtHost.set_text("box.example")
        dialog.on_okbutton1_clicked(None)
    after = stored()
    kept = {name for name in names if after[name] == before[name]}
    assert kept == {*kinds, "cleared", "wheel"}, sorted(kept)
    app.groups.clear()
    w.loadConfig()
    read = {host.name: host.password for host in app.groups["Work"]}
    assert (read["typed"], read["none"], read["spaces"]) == ("new one", "", "  "), read
    for name in ("typed", "none", "spaces"):
        # A password GCM reads, or none: no box.
        [host] = [host for host in app.groups["Work"] if host.name == name]
        dialog = opened("Work", host)
        assert box_of(dialog) is None
        dialog.get_widget("wHost").destroy()
    # The key put back.
    app.enc_passwd = key
    app.groups.clear()
    w.loadConfig()
    read = {host.name: host.password for host in app.groups["Work"]}
    assert {read[name] for name in kept} == {"s3cret"}, read
else:
    raise SystemExit("no scenario " + scenario)
print(json.dumps(shown))
"""

TERMINAL = ["Properties", "Commands", "Terminal"]


def expected_tabs(vnc):
    return {
        "ssh": ["Properties", "SSH", "Port forwarding", "Commands", "Terminal"],
        "telnet": TERMINAL,
        "rdp": ["Properties", "RDP", "Commands", "Terminal"],
        "local": TERMINAL,
        # It opens no tab, and so no terminal.
        "web": ["Properties", "Commands"],
        # A viewer runs in a terminal where gtk-vnc is missing.
        "vnc": ["Properties", "Commands"] if vnc == "drawn" else TERMINAL,
        "command": ["Properties", "Command line", "Commands", "Terminal"],
    }


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real dialog")
@pytest.mark.parametrize("vnc", ["drawn", "viewer"])
@pytest.mark.parametrize("scenario", ["tabs", "round-trip", "unread-password"])
def test_the_host_dialog_against_real_gtk(scenario, vnc):
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT, scenario, vnc],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []
    shown = json.loads(result.stdout.splitlines()[-1])
    expected = {} if scenario == "unread-password" else expected_tabs(vnc)
    if scenario == "tabs":
        expected["ssh again"] = expected["ssh"]
    assert shown == expected


# A type and a choice this GCM does not know, such as a newer GCM may have written (#669): each is
# an entry of its own in the box that holds the choices, for that host alone, selected as the file
# has it, so that OK keeps it until another is chosen. It is the script above up to its scenarios,
# whose `opened`, `tabs` and `pump` it uses, and a body of its own. It compares with
# `connections.CONNECTION_TYPES` there: this file imports nothing of GCM, so the weekly mutation
# run, which cannot draw a dialog, leaves it out.
_UNKNOWN_BODY = r"""
app.msgbox = lambda text, *args, **kwargs: (_ for _ in ()).throw(AssertionError(text))

def wait_for(read, wanted, what, seconds=30):
    # A state, never a time: GTK is pumped a little between two looks, and the wait ends
    # when `read()` is `wanted`, or fails saying what it was.
    end = time.monotonic() + seconds
    value = read()
    while value != wanted and time.monotonic() < end:
        pump(0.05)
        value = read()
    assert value == wanted, (what, value, wanted)

KNOWN_TYPES = [kind.id for kind in connections.CONNECTION_TYPES]
KNOWN_DISPLAYS = [value for value, _label in connections.RDP.settings[0].choices]
TWO_FORWARDS = ["8080:localhost:80", "8443:localhost:443"]
THREE_FORWARDS = [*TWO_FORWARDS, "9000:localhost:9000"]

def ids_of(box):
    return [row[1] for row in box.get_model()]

def display_box(dialog):
    return dialog.type_pages["rdp"][1]["display"]

def host_of(name, type_id, address, port, tunnel, **settings):
    host = app.Host(
        "Work", name, "", address, "alice" if address else "", "", "", port, tunnel, type_id,
        "", "0", "", "", False, False, False, "", "", False, 0, 0, "", False, "id-" + name,
    )
    host.type_settings = settings
    return host

# A type of a newer GCM, with no address and no number for a port; a choice of RDP's that this
# GCM does not offer, beside a Size; one it does; and an SSH host with three port forwards.
for host in (
    host_of("serial", "serial", "", "", ",".join(TWO_FORWARDS), **{"serial.speed": "9600"}),
    host_of("span", "rdp", "desk.example", "3389", "", **{"rdp.display": "span", "rdp.size": "1920x1080"}),
    host_of("plain", "rdp", "desk.example", "3389", "", **{"rdp.display": "tab"}),
    host_of("forwards", "ssh", "box.example", "22", ",".join(THREE_FORWARDS)),
):
    app.groups.setdefault("Work", []).append(host)
w.writeConfig()
app.groups.clear()
w.loadConfig()

def sections():
    saved = configparser.RawConfigParser()
    saved.read(app.CONFIG_FILE)
    # By id, and not the password, which is encrypted afresh with each save.
    return {
        saved.get(name, "id"): {key: value for key, value in saved.items(name) if key != "pass"}
        for name in saved.sections()
        if name.startswith(HOST_PREFIX)
    }

def current(name):
    [host] = [host for filed in app.groups.values() for host in filed if host.id == "id-" + name]
    return host

def edit(name, change=lambda dialog: None):
    host = current(name)
    dialog = opened(host.group, host)
    change(dialog)
    dialog.on_okbutton1_clicked(None)

def differing(before, after, name):
    id = "id-" + name
    return {key for key in before[id].keys() | after[id].keys() if before[id].get(key) != after[id].get(key)}

before = sections()
assert sorted(before) == ["id-forwards", "id-plain", "id-serial", "id-span"], sorted(before)
assert before["id-serial"]["type"] == "serial" and before["id-serial"]["port"] == "", before["id-serial"]
assert before["id-span"]["rdp.display"] == "span", before["id-span"]

# A new host's boxes offer exactly what this GCM knows.
dialog = opened("Work")
assert ids_of(dialog.cmbType) == KNOWN_TYPES, ids_of(dialog.cmbType)
assert ids_of(display_box(dialog)) == KNOWN_DISPLAYS, ids_of(display_box(dialog))
dialog.get_widget("wHost").destroy()

# An edit shows the type or the choice the file has, selected, in the one host's boxes.
boxes = {
    "serial": (KNOWN_TYPES + ["serial"], "serial", KNOWN_DISPLAYS, "window"),
    "span": (KNOWN_TYPES, "rdp", KNOWN_DISPLAYS + ["span"], "span"),
    "plain": (KNOWN_TYPES, "rdp", KNOWN_DISPLAYS, "tab"),
    "forwards": (KNOWN_TYPES, "ssh", KNOWN_DISPLAYS, "window"),
}
for name, (types, chosen_type, displays, chosen_display) in boxes.items():
    dialog = opened("Work", current(name))
    assert (ids_of(dialog.cmbType), dialog.cmbType.get_active_id()) == (types, chosen_type), name
    assert (ids_of(display_box(dialog)), display_box(dialog).get_active_id()) == (displays, chosen_display), name
    assert dialog.cmbType.get_active_text() == chosen_type, name
    if name == "serial":
        # What a type opened as Telnet is shown, and the values it was saved with.
        wait_for(lambda: tabs(dialog), ["Properties", "Commands", "Terminal"], "the tabs of serial")
        assert (dialog.txtHost.get_text(), dialog.txtPort.get_text()) == ("", ""), name
        assert [row[3] for row in dialog.treeModel] == TWO_FORWARDS, name
    dialog.get_widget("wHost").destroy()

# A blank type or a blank choice is no unknown one: it gets no entry of its own, and the boxes show
# what they showed. Kept in memory, and never saved.
blank = host_of("blank", "", "box.example", "22", "", **{"rdp.display": ""})
dialog = opened("Work", blank)
assert (ids_of(dialog.cmbType), dialog.cmbType.get_active_id()) == (KNOWN_TYPES, "ssh")
assert (ids_of(display_box(dialog)), display_box(dialog).get_active_id()) == (KNOWN_DISPLAYS, "window")
dialog.get_widget("wHost").destroy()

# OK with nothing changed keeps every section as it was: the type, the choice, the blank port
# and the forwards, which each OK once turned over, as one that only renames a host does.
for name in ("serial", "span", "plain", "forwards"):
    edit(name)
for again in range(2):
    edit("forwards")
assert sections() == before, [(id, before[id], sections().get(id)) for id in before if sections().get(id) != before[id]]
app.groups.clear()
w.loadConfig()
assert sections() == before

# Only what was changed differs: a new name and folder.
for name in ("serial", "span"):
    def moved(dialog, name=name):
        dialog.txtName.set_text(name + "-moved")
        dialog.cmbGroup.get_children()[0].set_text("Other")
    edit(name, moved)
after = sections()
for name in ("serial", "span"):
    assert differing(before, after, name) == {"name", "group", "folder"}, (name, before["id-" + name], after["id-" + name])
    assert after["id-" + name]["group"] == "Other", after["id-" + name]
assert after["id-plain"] == before["id-plain"] and after["id-forwards"] == before["id-forwards"]

# Another is picked: it is saved, and what a newer GCM wrote of the type stays (#635).
edit("serial", lambda dialog: (dialog.cmbType.set_active_id("ssh"), dialog.txtHost.set_text("box.example")))
edit("span", lambda dialog: display_box(dialog).set_active_id("full-screen"))
app.groups.clear()
w.loadConfig()
picked = sections()
serial = picked["id-serial"]
assert (serial["type"], serial["host"], serial["port"]) == ("ssh", "box.example", "22"), serial
assert (serial["serial.speed"], serial["tunnel"]) == ("9600", after["id-serial"]["tunnel"]), serial
span = picked["id-span"]
assert (span["type"], span["rdp.display"], span["rdp.size"]) == ("rdp", "full-screen", "1920x1080"), span

# And now the boxes offer what this GCM knows, for the hosts and for a new one.
for name in ("serial", "span"):
    dialog = opened("Other", current(name))
    assert ids_of(dialog.cmbType) == KNOWN_TYPES and ids_of(display_box(dialog)) == KNOWN_DISPLAYS, name
    dialog.get_widget("wHost").destroy()
dialog = opened("Work")
assert ids_of(dialog.cmbType) == KNOWN_TYPES and ids_of(display_box(dialog)) == KNOWN_DISPLAYS
dialog.get_widget("wHost").destroy()
print("OK")
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real dialog")
def test_a_type_and_a_choice_gcm_does_not_know_against_real_gtk():
    pytest.importorskip("gi", reason="PyGObject not available")
    script = _SCRIPT[: _SCRIPT.index("shown = {}\n")] + _UNKNOWN_BODY
    result = subprocess.run(
        [sys.executable, "-c", script, "unknown", "viewer"],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []
    assert result.stdout.splitlines()[-1] == "OK", result.stdout[-1000:]

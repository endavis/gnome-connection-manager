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

"""Tests for the Whost dialog logic (host add/edit flows), without GTK but for one round
trip through the real dialog."""

from __future__ import annotations

import os
import subprocess
import sys
import types
from pathlib import Path
from xml.etree import ElementTree

import pytest

from gnome_connection_manager.utils.folders import FolderTree


class TextEntry:
    def __init__(self, text: str = ""):
        self.text = text

    def get_text(self) -> str:
        return self.text

    def set_text(self, value: str) -> None:
        self.text = value


class ComboStub:
    def __init__(self, text: str):
        self.text = text

    def get_active_text(self) -> str:
        return self.text


class CheckStub:
    def __init__(self, active: bool = False):
        self.active = active

    def get_active(self) -> bool:
        return self.active

    def set_active(self, value: bool) -> None:
        self.active = value


class BufferStub:
    def __init__(self, text: str = ""):
        self.text = text

    def get_text(self, *_args, **_kwargs) -> str:
        return self.text

    def set_text(self, value: str) -> None:
        self.text = value

    def get_start_iter(self):
        return 0

    def get_end_iter(self):
        return len(self.text)


class TextViewStub:
    def __init__(self, text: str = ""):
        self.buffer = BufferStub(text)
        self.sensitive = None

    def get_buffer(self) -> BufferStub:
        return self.buffer

    def set_sensitive(self, value=None, *_args, **_kwargs):
        self.sensitive = value


class TreeModelStub(list):
    def append(self, value):
        super().append(value)


class ColorButtonStub:
    def __init__(self, rgba):
        self._rgba = rgba
        self.sensitive = None

    def get_rgba(self):
        return self._rgba

    def set_rgba(self, rgba):
        self._rgba = rgba

    def set_sensitive(self, value):
        self.sensitive = value


class DestroyStub:
    def __init__(self):
        self.destroyed = False

    def destroy(self):
        self.destroyed = True


def make_whost(
    app_module, *, commands: str = "", keepalive: str = "", commands_enabled: bool | None = None
):
    whost = object.__new__(app_module.Whost)
    whost.cmbGroup = ComboStub("ops")
    whost.txtName = TextEntry("router")
    whost.txtDescription = TextEntry("edge router")
    whost.txtHost = TextEntry("router.example.com")
    whost.cmbType = ComboStub("ssh")
    whost.txtUser = TextEntry("netops")
    whost.txtPass = TextEntry("secret")
    whost.txtPrivateKey = TextEntry("/home/netops/.ssh/id_rsa")
    whost.txtPort = TextEntry("2222")
    whost.txtCommands = TextViewStub(commands)
    whost.chkCommands = CheckStub(bool(commands) if commands_enabled is None else commands_enabled)
    whost.txtKeepAlive = TextEntry(keepalive or "30")
    whost.chkKeepAlive = CheckStub(bool(keepalive))
    whost.treeModel = TreeModelStub()
    whost.chkX11 = CheckStub(True)
    whost.chkAgent = CheckStub(True)
    whost.chkCompression = CheckStub(False)
    whost.txtCompressionLevel = TextEntry("5")
    whost.txtExtraParams = TextEntry("-oStrictHostKeyChecking=no")
    whost.chkLogging = CheckStub(True)
    whost.cmbBackspace = types.SimpleNamespace(get_active=lambda: 1)
    whost.cmbDelete = types.SimpleNamespace(get_active=lambda: 2)
    whost.txtTerm = TextEntry("xterm-256color")
    whost.txtPrefixKeys = TextEntry("")
    whost.txtBeforeCommand = TextEntry("")
    whost.txtAfterCommand = TextEntry("")
    whost.txtTabName = TextEntry("")
    whost.chkTabColor = CheckStub(False)
    whost.btnTabColor = ColorButtonStub(types.SimpleNamespace(red=1, green=0, blue=0))
    whost.btnFColor = ColorButtonStub(types.SimpleNamespace(red=1, green=1, blue=1))
    whost.btnBColor = ColorButtonStub(types.SimpleNamespace(red=0, green=0, blue=0))
    whost.isNew = True
    # The real dialog sets these in __init__ and overwrites them in init() for an edit.
    whost.oldId = ""
    whost.oldPosition = None
    whost.type_pages = {}  # as new() leaves them: no type here has settings (#228)

    destroy_stub = DestroyStub()
    widgets = {
        "chkDefaultColors": CheckStub(True),
        "wHost": destroy_stub,
    }
    whost.widgets = widgets
    whost.get_widget = lambda name: widgets[name]
    return whost, destroy_stub


def test_whost_on_okbutton_adds_host_and_updates_wmain(monkeypatch, app_module):
    whost, destroy_stub = make_whost(app_module)
    monkeypatch.setattr(app_module, "groups", {"ops": []})

    class WmainStub:
        def __init__(self):
            self.tree_calls = 0
            self.write_calls = 0

        def updateTree(self):
            self.tree_calls += 1

        def writeConfig(self):
            self.write_calls += 1

    wmain_stub = WmainStub()
    monkeypatch.setattr(app_module, "wMain", wmain_stub, raising=False)
    captured: dict = {}
    monkeypatch.setattr(app_module, "msgbox", lambda text: captured.setdefault("msg", text))

    whost.on_okbutton1_clicked(None)

    assert "msg" not in captured
    assert len(app_module.groups["ops"]) == 1
    host = app_module.groups["ops"][0]
    assert host.name == "router"
    assert host.host == "router.example.com"
    assert host.user == "netops"
    assert host.term == "xterm-256color"
    assert wmain_stub.tree_calls == 1
    assert wmain_stub.write_calls == 1
    assert destroy_stub.destroyed is True


def test_whost_on_okbutton_validates_port(monkeypatch, app_module):
    whost, destroy_stub = make_whost(app_module)
    whost.txtPort = TextEntry("invalid")
    monkeypatch.setattr(app_module, "groups", {"ops": []})
    messages: dict = {}
    monkeypatch.setattr(app_module, "msgbox", lambda text: messages.setdefault("msg", text))

    whost.on_okbutton1_clicked(None)

    assert messages["msg"] == app_module._("Invalid port")
    assert app_module.groups["ops"] == []
    assert destroy_stub.destroyed is False


def save_as(app_module, monkeypatch, ctype, *, address="router.example.com", tunnels=()):
    """Save a new host of type `ctype` through the dialog: what was saved, and any message."""
    whost, _destroy = make_whost(app_module)
    whost.cmbType = ComboStub(ctype)
    whost.txtHost = TextEntry(address)
    for tunnel in tunnels:
        whost.treeModel.append([*tunnel.split(":")[:3], tunnel])
    monkeypatch.setattr(app_module, "groups", {"ops": []})
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=lambda: None, writeConfig=lambda: None),
        raising=False,
    )
    messages: list = []
    monkeypatch.setattr(app_module, "msgbox", messages.append)

    whost.on_okbutton1_clicked(None)

    return app_module.groups["ops"], messages


def test_a_local_host_is_saved_without_an_address(monkeypatch, app_module):
    saved, messages = save_as(app_module, monkeypatch, "local", address="")

    assert messages == []
    assert [(host.type, host.host) for host in saved] == [("local", "")]


@pytest.mark.parametrize("ctype", ["ssh", "telnet", "rdp"])
def test_a_remote_host_is_refused_without_an_address(monkeypatch, app_module, ctype):
    saved, messages = save_as(app_module, monkeypatch, ctype, address="")

    assert messages == [app_module._("Fields group, name and host are required")]
    assert saved == []


@pytest.mark.parametrize(("ctype", "kept"), [("ssh", True), ("telnet", False), ("rdp", False)])
def test_only_an_ssh_host_keeps_its_port_forwards(monkeypatch, app_module, ctype, kept):
    """The page is hidden for the others, and whatever it held is not saved with them."""
    saved, _messages = save_as(app_module, monkeypatch, ctype, tunnels=["8080:localhost:80"])

    assert saved[0].tunnel == (["8080:localhost:80"] if kept else [""])


# -- the dialog changes shape by connection type, on purpose (#103) -----------


class Field:
    """A dialog control, as far as the type handler uses one."""

    def __init__(self):
        self.text = "kept"
        self.sensitive = None
        self.active = False

    def set_text(self, text):
        self.text = text

    def set_sensitive(self, value):
        self.sensitive = value

    def get_active(self):
        return self.active

    def set_active(self, value):
        self.active = value


CONNECTION_FIELDS = ("txtUser", "txtPassword", "txtPort", "txtHost", "txtExtraParams")
# What else the type handler reads or sets.
HANDLED_FIELDS = (
    *CONNECTION_FIELDS,
    "chkKeepAlive",
    "txtKeepAlive",
    "chkCommands",
    "txtCommands",
    "txtAfterCommand",
    "txtTabName",
    "chkTabColor",
    "btnTabColor",
)
# The tabs a type may not be shown: SSH's options, its port forwarding, and the terminal's
# settings (#277).
TYPE_TABS = ("sshGrid", "tunnelGrid", "terminalPage")


class Page:
    """A tab's page, as far as the type handler uses one."""

    def __init__(self):
        self.visible = None

    def set_visible(self, visible):
        self.visible = visible


def choose_type(app_module, ctype, ticked=()):
    """The dialog's controls and tabs once `ctype` is chosen, with no type's own page, and
    the boxes named in `ticked` ticked before it is."""
    dialog = app_module.Whost.__new__(app_module.Whost)
    dialog.type_pages = {}
    fields = {name: Field() for name in HANDLED_FIELDS}
    for name, field in fields.items():
        field.active = name in ticked
        setattr(dialog, name, field)
    pages = {name: Page() for name in TYPE_TABS}
    dialog.get_widget = lambda name: pages[name] if name in pages else fields[name]

    dialog.on_cmbType_changed(types.SimpleNamespace(get_active_text=lambda: ctype))
    return fields, pages


@pytest.mark.parametrize(
    ("ctype", "shown"),
    [
        ("ssh", {"sshGrid", "tunnelGrid", "terminalPage"}),
        ("telnet", {"terminalPage"}),
        ("rdp", {"terminalPage"}),
        ("local", {"terminalPage"}),
        ("command", {"terminalPage"}),
        # It opens no tab, and so no terminal.
        ("web", set()),
    ],
)
def test_a_type_is_shown_only_the_tabs_it_uses(app_module, ctype, shown):
    """SSH's options and its port forwarding for SSH alone, and the Terminal tab for a
    host whose tab is a terminal (#277). Written down in HOSTS-AND-FOLDERS.md and
    AGENTS.md, since a tab that comes and goes with the type reads as a glitch unless you
    know it is meant, and this holds the dialog to what is written."""
    _fields, pages = choose_type(app_module, ctype)

    assert {name: page.visible for name, page in pages.items()} == {
        name: name in shown for name in TYPE_TABS
    }


@pytest.mark.parametrize("drawn_by_gcm", [True, False])
def test_a_vnc_host_has_a_terminal_tab_only_without_gtk_vnc(app_module, monkeypatch, drawn_by_gcm):
    """With gtk-vnc GCM draws the desktop in the tab itself, and without it a viewer runs
    in a terminal, which the Terminal tab's settings then apply to (#234, #277)."""
    monkeypatch.setattr(app_module, "TYPE_PAGES", {"vnc": object} if drawn_by_gcm else {})

    _fields, pages = choose_type(app_module, "vnc")

    assert pages["terminalPage"].visible is not drawn_by_gcm
    assert pages["sshGrid"].visible is False and pages["tunnelGrid"].visible is False


GLADE = Path(__file__).resolve().parents[1] / "data" / "ui" / "gnome-connection-manager.glade"


def ids_on(page_id):
    """The id of every widget on the notebook page `page_id`."""
    page = ElementTree.parse(GLADE).getroot().find(f".//object[@id='{page_id}']")
    return {widget.get("id") for widget in page.iter("object")} - {None}


SSH_OPTIONS = (
    "txtPrivateKey",
    "btnBrowse",
    "chkKeepAlive",
    "txtKeepAlive",
    "chkX11",
    "chkAgent",
    "chkCompression",
    "txtCompressionLevel",
)
TERMINAL_OPTIONS = (
    "chkLogging",
    "txtTerm",
    "txtPrefixKeys",
    "chkDefaultColors",
    "btnFColor",
    "btnBColor",
    "cmbBackspace",
    "cmbDelete",
)


def test_every_ssh_option_is_on_the_ssh_tab():
    """Hidden with its tab for any other type. They sat on Properties, greyed for every
    other type, which made the one tab that vanished look like a fault (#277)."""
    assert set(SSH_OPTIONS) <= ids_on("sshGrid")


def test_the_terminal_tab_holds_what_only_a_terminal_uses():
    """Logging and TERM moved from Properties to the tab with the colours and keys, and
    the tab is shown only for a host whose tab is a terminal (#277)."""
    assert set(TERMINAL_OPTIONS) <= ids_on("terminalPage")


@pytest.mark.parametrize(
    ("ctype", "live", "cleared"),
    [
        ("local", (), ("txtUser", "txtPassword", "txtHost")),
        ("ssh", CONNECTION_FIELDS, ()),
        ("telnet", CONNECTION_FIELDS, ()),
        ("rdp", CONNECTION_FIELDS, ()),
        # The browser asks for a login itself, and no program runs to take arguments.
        ("web", ("txtPort", "txtHost"), ("txtUser", "txtPassword", "txtExtraParams")),
        # gtk-vnc takes the user and password, and a VNC viewer the extra arguments.
        ("vnc", CONNECTION_FIELDS, ()),
    ],
)
def test_a_type_greys_and_clears_the_connection_fields_it_does_not_use(
    app_module, ctype, live, cleared
):
    """A local shell has no address, user, password or port. The port is then 23, since
    the dialog refuses to save a host without a valid one. A web host has an address and
    a port and nothing else, and keeps no password it never uses (#231)."""
    fields, _pages = choose_type(app_module, ctype)

    assert {name: fields[name].sensitive for name in CONNECTION_FIELDS} == {
        name: name in live for name in CONNECTION_FIELDS
    }
    assert tuple(name for name in CONNECTION_FIELDS if fields[name].text == "") == cleared
    assert fields["txtPort"].text == {"local": "23", "web": "443"}.get(
        ctype, fields["txtPort"].text
    )


@pytest.mark.parametrize("ctype", ["local", "ssh", "telnet", "rdp", "vnc", "web"])
def test_the_command_after_disconnecting_needs_a_session_to_end(app_module, ctype):
    """A web host opens no tab, so it has no session to end (#238). The command before
    connecting applies to every type: the handler leaves it alone."""
    fields, _pages = choose_type(app_module, ctype)

    after = fields["txtAfterCommand"]
    assert after.sensitive is (ctype != "web")
    assert after.text == ("" if ctype == "web" else "kept")


# -- the commands box keeps its text when the box is unticked (#151) ----------


def make_loadable_whost(app_module, monkeypatch):
    """A dialog stubbed just far enough to run `init` against a stored host."""
    dialog = app_module.Whost.__new__(app_module.Whost)
    dialog.show_dialog = lambda: None  # the real one maps a window (#424)
    dialog.type_pages = {}  # as new() leaves them: no type here has settings (#228)
    for name in (
        "txtName",
        "txtDescription",
        "txtHost",
        "txtUser",
        "txtPass",
        "txtPrivateKey",
        "txtPort",
        "txtCompressionLevel",
        "txtExtraParams",
        "txtTerm",
        "txtPrefixKeys",
        "txtBeforeCommand",
        "txtAfterCommand",
        "txtTabName",
    ):
        setattr(dialog, name, TextEntry())
    dialog.cmbGroup = types.SimpleNamespace(get_children=lambda: [TextEntry()])
    dialog.cmbType = types.SimpleNamespace(
        get_model=lambda: types.SimpleNamespace(get_iter_first=lambda: None)
    )
    dialog.treeModel = TreeModelStub()
    dialog.txtCommands = TextViewStub()
    dialog.chkCommands = CheckStub()
    dialog.txtKeepAlive = TextViewStub()
    dialog.txtKeepAlive.set_text = lambda _value: None
    dialog.chkKeepAlive = CheckStub()
    for name in ("chkX11", "chkAgent", "chkCompression", "chkLogging"):
        setattr(dialog, name, CheckStub())
    for name in ("btnFColor", "btnBColor"):
        setattr(dialog, name, types.SimpleNamespace(set_sensitive=lambda _v: None, set_rgba=None))
        getattr(dialog, name).set_rgba = lambda _v: None
    dialog.cmbBackspace = types.SimpleNamespace(set_active=lambda _v: None)
    dialog.cmbDelete = types.SimpleNamespace(set_active=lambda _v: None)
    dialog.chkTabColor = CheckStub()
    dialog.btnTabColor = ColorButtonStub(None)
    dialog.get_widget = lambda _name: CheckStub()
    dialog.update_texttags = lambda *_args: None
    monkeypatch.setattr(app_module, "parse_color_rgba", lambda _color: None)
    return dialog


def make_stored_host(app_module, *, commands, enabled):
    host = app_module.Host("ops", "router", "", "router.example.com", "netops")
    host.commands = commands
    host.commands_enabled = enabled
    host.keep_alive = "0"
    host.font_color = ""
    host.back_color = ""
    host.compressionLevel = ""
    host.extra_params = ""
    host.term = ""
    host.description = ""
    host.password = ""
    host.private_key = ""
    host.port = "22"
    host.tunnel = [""]
    return host


def test_init_loads_disabled_commands_into_the_box(monkeypatch, app_module):
    """#151: the text belongs to the host, the tick decides whether it runs."""
    dialog = make_loadable_whost(app_module, monkeypatch)

    dialog.init("ops", make_stored_host(app_module, commands="echo hi", enabled=False))

    assert dialog.txtCommands.get_buffer().get_text() == "echo hi"
    assert dialog.chkCommands.get_active() is False
    assert dialog.txtCommands.sensitive is False


def test_init_ticks_the_box_for_enabled_commands(monkeypatch, app_module):
    dialog = make_loadable_whost(app_module, monkeypatch)

    dialog.init("ops", make_stored_host(app_module, commands="echo hi", enabled=True))

    assert dialog.txtCommands.get_buffer().get_text() == "echo hi"
    assert dialog.chkCommands.get_active() is True
    assert dialog.txtCommands.sensitive is True


def test_init_greys_an_rdp_hosts_commands_even_when_ticked(monkeypatch, app_module):
    """An RDP host sends none (#225), so its box is grey, and the tick is kept."""
    dialog = make_loadable_whost(app_module, monkeypatch)
    host = make_stored_host(app_module, commands="echo hi", enabled=True)
    host.type = "rdp"

    dialog.init("ops", host)

    assert dialog.chkCommands.get_active() is True
    assert dialog.txtCommands.sensitive is False


def test_unticking_the_box_keeps_the_commands(monkeypatch, app_module):
    """The reported bug: closing the dialog with the box unticked wiped the text."""
    whost, _destroy = make_whost(app_module, commands="echo hi", commands_enabled=False)
    monkeypatch.setattr(app_module, "groups", {"ops": []})
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=lambda: None, writeConfig=lambda: None),
        raising=False,
    )

    whost.on_okbutton1_clicked(None)

    host = app_module.groups["ops"][0]
    assert host.commands == "echo hi"
    assert host.commands_enabled is False
    assert app_module.host_sends_commands(host) is False


def test_ticking_the_box_marks_the_commands_for_sending(monkeypatch, app_module):
    whost, _destroy = make_whost(app_module, commands="echo hi", commands_enabled=True)
    monkeypatch.setattr(app_module, "groups", {"ops": []})
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=lambda: None, writeConfig=lambda: None),
        raising=False,
    )

    whost.on_okbutton1_clicked(None)

    host = app_module.groups["ops"][0]
    assert host.commands == "echo hi"
    assert host.commands_enabled is True
    assert app_module.host_sends_commands(host) is True


def test_the_commands_box_uses_methods_gtk_really_has():
    """conftest stubs all of gi, so a fake can offer methods the real widget lacks.

    The buffer fake grew `get_start_iter`/`get_end_iter` when the dialog stopped
    short-circuiting them behind the checkbox (#151); nothing else would catch a typo.
    """
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for name in ("get_text", "set_text", "get_start_iter", "get_end_iter"):
        assert hasattr(Gtk.TextBuffer, name), f"Gtk.TextBuffer has no {name}"
    for name in ("get_buffer", "set_sensitive"):
        assert hasattr(Gtk.TextView, name), f"Gtk.TextView has no {name}"
    for name in ("get_active", "set_active"):
        assert hasattr(Gtk.CheckButton, name), f"Gtk.CheckButton has no {name}"


def test_init_remembers_the_id_being_edited(monkeypatch, app_module):
    """Saving rebuilds the record, so the dialog has to carry the id across."""
    dialog = make_loadable_whost(app_module, monkeypatch)
    stored = make_stored_host(app_module, commands="", enabled=False)

    dialog.init("ops", stored)

    assert dialog.oldId == stored.id


def test_init_remembers_where_the_host_sat(monkeypatch, app_module):
    dialog = make_loadable_whost(app_module, monkeypatch)
    stored = make_stored_host(app_module, commands="", enabled=False)
    stored.position = 3

    dialog.init("ops", stored)

    assert dialog.oldPosition == 3


@pytest.mark.parametrize(("group", "kept"), [("ops", 3), ("netops/core", None)])
def test_an_edit_keeps_the_hosts_place_only_while_it_stays_in_its_folder(
    monkeypatch, app_module, group, kept
):
    """A position orders a host among its siblings; in another folder it means nothing."""
    stored = make_stored_host(app_module, commands="", enabled=False)
    monkeypatch.setattr(app_module, "groups", {"ops": [stored]})
    whost, _destroy = make_whost(app_module)
    whost.cmbGroup = ComboStub(group)
    whost.isNew = False
    whost.oldGroup = "ops"
    whost.oldName = "router"
    whost.oldId = stored.id
    whost.oldPosition = 3
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=lambda: None, writeConfig=lambda: None),
        raising=False,
    )

    whost.on_okbutton1_clicked(None)

    assert app_module.groups[group][0].position == kept


def test_editing_a_host_keeps_its_id(monkeypatch, app_module):
    """ADR-0001: an edit is the same record, however many fields changed."""
    stored = make_stored_host(app_module, commands="", enabled=False)
    whost, _destroy = make_whost(app_module)
    whost.isNew = False
    whost.oldGroup = "ops"
    whost.oldName = "router"
    whost.oldId = stored.id
    monkeypatch.setattr(app_module, "groups", {"ops": [stored]})
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=lambda: None, writeConfig=lambda: None),
        raising=False,
    )

    whost.on_okbutton1_clicked(None)

    saved = app_module.groups["ops"][0]
    assert saved is not stored
    assert saved.description == "edge router"
    assert saved.id == stored.id


def test_adding_a_host_gives_it_a_new_id(monkeypatch, app_module):
    whost, _destroy = make_whost(app_module)
    monkeypatch.setattr(app_module, "groups", {"ops": []})
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=lambda: None, writeConfig=lambda: None),
        raising=False,
    )

    whost.on_okbutton1_clicked(None)

    assert app_module.groups["ops"][0].id


def test_moving_a_host_in_the_dialog_refiles_it_and_keeps_the_old_folder(monkeypatch, app_module):
    stored = make_stored_host(app_module, commands="", enabled=False)
    monkeypatch.setattr(app_module, "groups", {"ops": [stored]})
    app_module.sync_folders()
    old_folder = stored.folder
    whost, _destroy = make_whost(app_module)
    whost.cmbGroup = ComboStub("netops/core")
    whost.isNew = False
    whost.oldGroup = "ops"
    whost.oldName = "router"
    whost.oldId = stored.id
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=app_module.sync_folders, writeConfig=lambda: None),
        raising=False,
    )

    whost.on_okbutton1_clicked(None)

    moved = app_module.groups["netops/core"][0]
    assert app_module.folders.path_for(moved.folder) == "netops/core"
    assert app_module.folders.path_for(old_folder) == "ops"
    assert list(app_module.groups) == ["netops/core"]


def test_the_group_list_offers_every_folder_including_empty_ones(monkeypatch, app_module):
    """Filing a host in an empty folder is the point of having one."""
    stored = make_stored_host(app_module, commands="", enabled=False)
    stored.group = "ops/prod"
    monkeypatch.setattr(app_module, "groups", {"ops/prod": [stored]})
    app_module.sync_folders()
    app_module.folders.add(app_module.ROOT_FOLDER, "archive")
    offered: list = []
    combo = types.SimpleNamespace(remove_all=lambda: offered.clear(), append_text=offered.append)

    app_module.Whost.list_folders_in(combo)

    assert offered == ["archive", "ops", "ops/prod"]


# -- commands run on this computer (#238) ------------------------------------


def test_init_loads_the_local_commands(monkeypatch, app_module):
    dialog = make_loadable_whost(app_module, monkeypatch)
    host = make_stored_host(app_module, commands="", enabled=False)
    host.before_command = "nmcli con up office"
    host.after_command = "nmcli con down office"

    dialog.init("ops", host)

    assert dialog.txtBeforeCommand.get_text() == "nmcli con up office"
    assert dialog.txtAfterCommand.get_text() == "nmcli con down office"


def saved_host(app_module, monkeypatch, whost):
    """The host OK files, from the groups it files it in."""
    groups: dict = {}
    monkeypatch.setattr(app_module, "groups", groups, raising=False)
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=lambda: None, writeConfig=lambda: None),
        raising=False,
    )
    whost.on_okbutton1_clicked(None)
    [host] = groups["ops"]
    return host


def test_ok_saves_the_local_commands(monkeypatch, app_module):
    whost, _destroy = make_whost(app_module)
    whost.txtBeforeCommand.set_text("  nmcli con up office ")
    whost.txtAfterCommand.set_text(" nmcli con down office  ")

    host = saved_host(app_module, monkeypatch, whost)

    assert host.before_command == "nmcli con up office"
    assert host.after_command == "nmcli con down office"


def test_ok_saves_no_command_after_for_a_host_without_a_tab(monkeypatch, app_module):
    """Even one written into gcm.conf by hand, which init shows in the greyed field."""
    whost, _destroy = make_whost(app_module)
    whost.cmbType = ComboStub("web")
    whost.txtUser = TextEntry("")
    whost.txtPass = TextEntry("")
    whost.txtBeforeCommand.set_text("nmcli con up office")
    whost.txtAfterCommand.set_text("nmcli con down office")

    host = saved_host(app_module, monkeypatch, whost)

    assert host.before_command == "nmcli con up office"
    assert host.after_command == ""


# -- a host's own tab name (#349) ---------------------------------------------


def test_init_loads_the_tab_name(monkeypatch, app_module):
    dialog = make_loadable_whost(app_module, monkeypatch)
    host = make_stored_host(app_module, commands="", enabled=False)
    host.tab_name = "tpl {name}"

    dialog.init("ops", host)

    assert dialog.txtTabName.get_text() == "tpl {name}"


def test_ok_saves_the_tab_name_without_the_spaces_around_it(monkeypatch, app_module):
    whost, _destroy = make_whost(app_module)
    whost.txtTabName.set_text("  tpl {name}  ")

    assert saved_host(app_module, monkeypatch, whost).tab_name == "tpl {name}"


def test_ok_saves_no_tab_name_for_a_host_without_a_tab(monkeypatch, app_module):
    """Even one written into gcm.conf by hand, which init shows in the greyed field."""
    whost, _destroy = make_whost(app_module)
    whost.cmbType = ComboStub("web")
    whost.txtUser = TextEntry("")
    whost.txtPass = TextEntry("")
    whost.txtTabName.set_text("tpl {name}")

    assert saved_host(app_module, monkeypatch, whost).tab_name == ""


@pytest.mark.parametrize("ctype", ["local", "ssh", "telnet", "rdp", "vnc", "command", "web"])
def test_the_tab_name_needs_a_tab(app_module, ctype):
    """A web host opens no tab, so it has none to name: greyed and cleared, as the command
    after disconnecting is. Every other type keeps what it holds."""
    fields, _pages = choose_type(app_module, ctype)

    field = fields["txtTabName"]
    assert field.sensitive is (ctype != "web")
    assert field.text == ("" if ctype == "web" else "kept")


def test_the_tab_name_is_on_properties_below_the_name():
    """On the tab every type is shown, a VNC host's too, which has no Terminal tab while
    gtk-vnc draws it (#277), and beside the name it stands in for."""
    root = ElementTree.parse(GLADE).getroot()
    properties = root.find(".//object[@id='nbHost']/child/object")
    rows: dict[int, list[str]] = {}
    for child in properties.findall("child"):
        widget = child.find("object")
        row = int(child.find("packing/property[@name='top-attach']").text)
        label = widget.find("property[@name='label']")
        rows.setdefault(row, []).append(widget.get("id") or label.text)

    [row] = [row for row, cells in rows.items() if "txtTabName" in cells]
    assert sorted(rows[row]) == ["Tab name", "txtTabName"]
    assert "txtName" in rows[row - 1]


# -- a host's own tab colour (#350) ------------------------------------------


def shown_colour(app_module, monkeypatch, host, tree=None):
    """What init shows of `host`'s tab colour: whether the box is ticked, and the colour
    the button holds, None where init left it, with `tree` the folders it reads."""
    dialog = make_loadable_whost(app_module, monkeypatch)
    monkeypatch.setattr(app_module, "parse_color_rgba", lambda colour: colour)
    monkeypatch.setattr(app_module, "folders", tree or FolderTree())
    dialog.init("ops", host)
    return dialog.chkTabColor.get_active(), dialog.btnTabColor.get_rgba()


def test_init_ticks_the_tab_colour_of_a_host_with_its_own(monkeypatch, app_module):
    host = make_stored_host(app_module, commands="", enabled=False)
    host.tab_color = "#E01B24"

    assert shown_colour(app_module, monkeypatch, host) == (True, "#e01b24")


def test_init_shows_the_folders_colour_unticked(monkeypatch, app_module):
    """What the host's tabs take while the box is unticked, and where ticking it starts."""
    tree = FolderTree()
    folder_id = tree.ensure_path("ops")
    tree.folders[folder_id].tab_color = "#3584e4"
    host = make_stored_host(app_module, commands="", enabled=False)
    host.folder = folder_id

    assert shown_colour(app_module, monkeypatch, host, tree) == (False, "#3584e4")


@pytest.mark.parametrize("stored", ["", "crimson"])
def test_init_leaves_the_button_alone_with_no_colour_to_show(monkeypatch, app_module, stored):
    """A colour a hand edit left that cannot be read is no colour: the box is unticked."""
    host = make_stored_host(app_module, commands="", enabled=False)
    host.tab_color = stored

    assert shown_colour(app_module, monkeypatch, host) == (False, None)


def test_ok_saves_the_tab_colour_while_ticked(monkeypatch, app_module):
    whost, _destroy = make_whost(app_module)
    whost.chkTabColor = CheckStub(True)
    whost.btnTabColor = ColorButtonStub(picked("#e01b24"))

    assert saved_host(app_module, monkeypatch, whost).tab_color == "#e01b24"


def test_ok_saves_no_tab_colour_unticked(monkeypatch, app_module):
    """The tabs take the folder's then: none is saved, not the colour the button holds."""
    whost, _destroy = make_whost(app_module)
    whost.btnTabColor = ColorButtonStub(picked("#e01b24"))

    assert saved_host(app_module, monkeypatch, whost).tab_color == ""


def test_ok_saves_no_tab_colour_for_a_host_without_a_tab(monkeypatch, app_module):
    """Even one written into gcm.conf by hand, which init shows in the greyed box."""
    whost, _destroy = make_whost(app_module)
    whost.cmbType = ComboStub("web")
    whost.txtUser = TextEntry("")
    whost.txtPass = TextEntry("")
    whost.chkTabColor = CheckStub(True)

    assert saved_host(app_module, monkeypatch, whost).tab_color == ""


@pytest.mark.parametrize("ctype", ["local", "ssh", "telnet", "rdp", "vnc", "command", "web"])
@pytest.mark.parametrize("ticked", [False, True])
def test_the_tab_colour_needs_a_tab(app_module, ctype, ticked):
    """A web host opens no tab, so it has none to colour: greyed and unticked, as its tab
    name is cleared. Every other type keeps the box as it was, and the colour can be
    chosen while it is ticked."""
    fields, _pages = choose_type(app_module, ctype, ticked=("chkTabColor",) if ticked else ())

    has_tab = ctype != "web"
    assert fields["chkTabColor"].sensitive is has_tab
    assert fields["chkTabColor"].active is (ticked and has_tab)
    assert fields["btnTabColor"].sensitive is (ticked and has_tab)


@pytest.mark.parametrize(
    ("active", "sensitive", "chosen"),
    [(True, True, True), (False, True, False), (True, False, False)],
)
def test_ticking_the_box_lets_the_colour_be_chosen(app_module, active, sensitive, chosen):
    """But not in a box greyed for a type without a tab, which init may tick for a colour
    a hand edit gave a web host."""
    dialog = app_module.Whost.__new__(app_module.Whost)
    dialog.btnTabColor = ColorButtonStub(None)
    box = types.SimpleNamespace(get_active=lambda: active, get_sensitive=lambda: sensitive)

    dialog.on_chkTabColor_toggled(box)

    assert dialog.btnTabColor.sensitive is chosen


def test_the_tab_colour_is_on_properties_below_the_tab_name():
    """On the tab every type is shown, beside the tab name it marks the same tabs as. As
    a new SSH host's dialog starts, unticked, with the button greyed (#277)."""
    root = ElementTree.parse(GLADE).getroot()
    properties = root.find(".//object[@id='nbHost']/child/object")
    rows: dict[int, list[str]] = {}
    for child in properties.findall("child"):
        widget = child.find("object")
        row = int(child.find("packing/property[@name='top-attach']").text)
        label = widget.find("property[@name='label']")
        rows.setdefault(row, []).append(widget.get("id") or label.text)

    [row] = [row for row, cells in rows.items() if "chkTabColor" in cells]
    assert sorted(rows[row]) == ["btnTabColor", "chkTabColor"]
    assert "txtTabName" in rows[row - 1]
    box = root.find(".//object[@id='chkTabColor']")
    button = root.find(".//object[@id='btnTabColor']")
    assert box.find("property[@name='active']") is None
    assert button.find("property[@name='sensitive']").text == "False"


def picked(colour: str) -> types.SimpleNamespace:
    """A colour as a colour button gives it: each component a fraction of 1."""
    red, green, blue = (int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5))
    return types.SimpleNamespace(red=red, green=green, blue=blue)


@pytest.mark.parametrize(
    "colour", ["#002b36", "#00ff00", "#0000ff", "#ff8000", "#010203", "#000000", "#282a36"]
)
def test_a_hosts_own_colours_are_saved_as_six_digits(monkeypatch, app_module, colour):
    """Written with `:x`, a component under 16 lost a digit: #002b36 was saved as #02b36,
    which GTK cannot read, and #010203 as #123, which it reads as #112233 (#259)."""
    whost, _destroy = make_whost(app_module)
    whost.widgets["chkDefaultColors"] = CheckStub(False)
    whost.btnFColor = ColorButtonStub(picked(colour))
    whost.btnBColor = ColorButtonStub(picked(colour))

    host = saved_host(app_module, monkeypatch, whost)

    assert (host.font_color, host.back_color) == (colour, colour)


@pytest.mark.parametrize(
    ("components", "diff", "expected"),
    [
        ((0.999, 0.999, 0.999), 0, "#ffffff"),  # rounded, where int() gave #fefefe
        ((16 / 255, 32 / 255, 48 / 255), -14, "#021222"),  # two digits, not #21222
        ((0, 0, 0), -14, "#000000"),  # held at 0, not #-e-e-e
        ((1, 1, 1), 14, "#ffffff"),  # held at 255, not #10d10d10d
    ],
)
def test_color_to_hex_writes_each_component_as_a_byte(app_module, components, diff, expected):
    red, green, blue = components
    rgba = types.SimpleNamespace(red=red, green=green, blue=blue)

    assert app_module.color_to_hex(rgba, diff) == expected


# A host's own colours, picked in the real dialog, written to gcm.conf and read back as
# GCM starts: into the dialog again, and into a console (#259). Both colours here lost a
# digit when saved before, and came back white. HOME is redirected so this can never
# touch a real configuration.
_HOST_COLOURS_SCRIPT = """
import configparser, os, sys, tempfile
os.environ["HOME"] = tempfile.mkdtemp(); os.environ["SHELL"] = "/bin/sh"; sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gdk, Vte
from gnome_connection_manager import app
from gnome_connection_manager.utils.configfile import HOST_PREFIX

app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
app.wMain = w = app.Wmain(application=None)

def colour(spec):
    rgba = Gdk.RGBA()
    assert rgba.parse(spec), spec
    return rgba

def hex_of(rgba):
    return "#%02x%02x%02x" % tuple(round(c * 255) for c in (rgba.red, rgba.green, rgba.blue))

font, back = "#00ff00", "#002b36"
dialog = app.Whost()
dialog.init("")
dialog.cmbGroup.get_children()[0].set_text("Work")
dialog.txtName.set_text("box")
dialog.txtHost.set_text("example.test")
dialog.get_widget("chkDefaultColors").set_active(False)
dialog.btnFColor.set_rgba(colour(font))
dialog.btnBColor.set_rgba(colour(back))
dialog.on_okbutton1_clicked(None)
saved = configparser.RawConfigParser()
saved.read(app.CONFIG_FILE)
[section] = [name for name in saved.sections() if name.startswith(HOST_PREFIX)]
written = saved.get(section, "font-color"), saved.get(section, "back-color")
assert written == (font, back), written

app.groups.clear()
w.loadConfig()
host = app.groups["Work"][0]
edit = app.Whost()
edit.init("Work", host)
assert not edit.get_widget("chkDefaultColors").get_active()
shown = hex_of(edit.btnFColor.get_rgba()), hex_of(edit.btnBColor.get_rgba())
assert shown == (font, back), shown
edit.get_widget("wHost").destroy()

terminal = Vte.Terminal()
terminal.host = host
w.apply_preferences_to_terminal(terminal)
drawn = hex_of(terminal.get_color_background_for_draw())
assert drawn == back, drawn
print("OK")
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real dialog")
def test_a_hosts_own_colours_come_back_as_picked_against_real_gtk():
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _HOST_COLOURS_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "Traceback" not in result.stderr, result.stderr[-2000:]
    assert "OK" in result.stdout


# -- a host's own prefix keys (#452) -----------------------------------------------


def test_init_loads_the_prefix_keys(monkeypatch, app_module):
    dialog = make_loadable_whost(app_module, monkeypatch)
    host = make_stored_host(app_module, commands="", enabled=False)
    host.prefix_keys = "CTRL+A,F5"

    dialog.init("ops", host)

    assert dialog.txtPrefixKeys.get_text() == "CTRL+A,F5"


def test_ok_saves_the_prefix_keys_in_the_form_gcm_conf_holds(monkeypatch, app_module):
    whost, _destroy = make_whost(app_module)
    whost.txtPrefixKeys.set_text(" ctrl+a , CTRL+SHIFT+B,ctrl+a")

    assert saved_host(app_module, monkeypatch, whost).prefix_keys == "CTRL+A,CTRL+SHIFT+B"


def test_ok_saves_the_prefix_keys_of_a_type_whose_page_is_hidden(monkeypatch, app_module):
    """As `term` is (#277): a hidden page keeps what its widgets hold."""
    whost, _destroy = make_whost(app_module)
    whost.cmbType = ComboStub("web")
    whost.txtUser = TextEntry("")
    whost.txtPass = TextEntry("")
    whost.txtPrefixKeys.set_text("CTRL+A")

    assert saved_host(app_module, monkeypatch, whost).prefix_keys == "CTRL+A"


def test_the_prefix_keys_entry_takes_the_key_pressed(app_module):
    """The handler is connected in the glade, by name, and takes the key as a prefix."""
    root = ElementTree.parse(GLADE).getroot()
    entry = root.find(".//object[@id='txtPrefixKeys']")
    signal = entry.find("signal[@name='key-press-event']")
    assert signal.get("handler") == "on_txtPrefixKeys_key_press_event"
    assert hasattr(app_module.Whost, "on_txtPrefixKeys_key_press_event")


def test_the_prefix_keys_are_on_the_terminal_page():
    root = ElementTree.parse(GLADE).getroot()
    page = root.find(".//object[@id='terminalPage']")
    assert page.find(".//object[@id='txtPrefixKeys']") is not None


# -- a password is saved as it was typed (#634) -------------------------------


@pytest.mark.parametrize("typed", [" s3cret ", "   ", "\ts3cret", "s3cret  ", "  a  b  "])
def test_ok_saves_a_password_as_it_was_typed(monkeypatch, app_module, typed):
    """The login is given what was saved, so a space at either end is the password's own,
    and spaces alone are a password."""
    whost, _destroy = make_whost(app_module)
    whost.txtPass.set_text(typed)

    assert saved_host(app_module, monkeypatch, whost).password == typed


@pytest.mark.parametrize(
    ("typed", "saved"),
    [
        ("s3cret\n", "s3cret"),
        (" s3cret \r\n", " s3cret "),
        ("\ns3cret", "s3cret"),
        ("\n", ""),
        ("s3\ncret", "s3\ncret"),
    ],
)
def test_ok_leaves_out_a_line_end_pasted_with_a_password(monkeypatch, app_module, typed, saved):
    """A pasted line brings its own into the field, which nobody typed there."""
    whost, _destroy = make_whost(app_module)
    whost.txtPass.set_text(typed)

    assert saved_host(app_module, monkeypatch, whost).password == saved


def test_ok_still_strips_a_name_an_address_a_port_and_a_user(monkeypatch, app_module):
    whost, _destroy = make_whost(app_module)
    whost.txtName.set_text("  router ")
    whost.txtHost.set_text(" router.example.com  ")
    whost.txtPort.set_text(" 2222 ")
    whost.txtUser.set_text("  netops ")

    host = saved_host(app_module, monkeypatch, whost)

    assert (host.name, host.host, host.port, host.user) == (
        "router",
        "router.example.com",
        "2222",
        "netops",
    )


# -- an edit keeps what the dialog does not show (#635) -------------------------


def test_init_remembers_what_the_dialog_does_not_show(monkeypatch, app_module):
    """Saving rebuilds the record, so OK starts from what it had: the type, and the settings
    and options of it that no control shows, as copies the host's own cannot change."""
    dialog = make_loadable_whost(app_module, monkeypatch)
    stored = make_stored_host(app_module, commands="", enabled=False)
    stored.type = "rdp"
    stored.type_settings = {"rdp.size": "1920x1080", "serial.speed": "9600"}
    stored.unknown_options = {"future-flag": "yes"}

    dialog.init("ops", stored)
    stored.type_settings["rdp.size"] = "changed"
    stored.unknown_options["future-flag"] = "changed"

    assert dialog.old_type == "rdp"
    assert dialog.old_type_settings == {"rdp.size": "1920x1080", "serial.speed": "9600"}
    assert dialog.old_unknown_options == {"future-flag": "yes"}


class PageControl:
    """A control of a type's own page, as far as type_page_values reads one of any kind."""

    def __init__(self, value):
        self.value = value

    def get_active(self):
        return self.value

    def get_active_id(self):
        return self.value

    def get_text(self):
        return self.value


def rdp_page(size):
    """The RDP page showing its defaults, bar the Size."""
    controls = {
        "display": PageControl("window"),
        "resize": PageControl(True),
        "size": PageControl(size),
        "scale": PageControl(""),
    }
    return types.SimpleNamespace(), controls


@pytest.mark.parametrize(
    ("was", "chosen", "page", "size"),
    [
        # Neither type draws a Size, which a hand edit left in an SSH host's section.
        pytest.param("ssh", "ssh", "1280x720", "1920x1080", id="SSH to SSH"),
        pytest.param("rdp", "rdp", "1280x720", "1280x720", id="RDP to RDP: the page's"),
        pytest.param("rdp", "ssh", "1280x720", None, id="RDP to SSH: the type it had goes"),
        pytest.param("ssh", "rdp", "1280x720", "1280x720", id="SSH to RDP: the page's"),
        pytest.param("ssh", "rdp", "", None, id="SSH to RDP: the page's, which is the default"),
    ],
)
def test_an_edit_keeps_what_the_dialog_does_not_show(
    monkeypatch, app_module, was, chosen, page, size
):
    """A setting no type draws, whatever type it is named after, and an option GCM does not
    know, stay. A setting of the type the host had goes, as its page is hidden, and one of
    the type chosen is its page's; the Size is the one that ever changes."""
    stored = make_stored_host(app_module, commands="", enabled=False)
    stored.type = was
    stored.type_settings = {"ssh.future": "1", "serial.speed": "9600", "rdp.size": "1920x1080"}
    stored.unknown_options = {"future-flag": "yes"}
    monkeypatch.setattr(app_module, "groups", {"ops": [stored]})
    whost, _destroy = make_whost(app_module)
    whost.cmbType = ComboStub(chosen)
    whost.type_pages = {"rdp": rdp_page(page)}
    whost.isNew = False
    whost.oldGroup = "ops"
    whost.oldName = "router"
    whost.oldId = stored.id
    whost.old_type = was
    whost.old_type_settings = dict(stored.type_settings)
    whost.old_unknown_options = dict(stored.unknown_options)
    monkeypatch.setattr(
        app_module,
        "wMain",
        types.SimpleNamespace(updateTree=lambda: None, writeConfig=lambda: None),
        raising=False,
    )

    whost.on_okbutton1_clicked(None)

    saved = app_module.groups["ops"][0]
    assert saved.type == chosen
    kept = {"ssh.future": "1", "serial.speed": "9600"}
    assert saved.type_settings == (kept | ({"rdp.size": size} if size else {}))
    assert saved.unknown_options == {"future-flag": "yes"}
    assert saved.unknown_options is not whost.old_unknown_options


def test_a_new_host_has_none_of_them_and_a_mapping_of_its_own(monkeypatch, app_module):
    """None of the dialog's, which no host was opened for: nothing is shared between hosts
    through what the class holds."""
    whost, _destroy = make_whost(app_module)

    saved = saved_host(app_module, monkeypatch, whost)
    saved.unknown_options["future-flag"] = "yes"
    saved.type_settings["rdp.size"] = "1920x1080"

    assert saved.type == "ssh"
    assert app_module.Whost.old_unknown_options == {}
    assert app_module.Whost.old_type_settings == {}

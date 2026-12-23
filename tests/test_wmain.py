"""Tests for selected Wmain helpers that depend on tree/host interactions."""

from __future__ import annotations

import ast
import configparser
import inspect
import io
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import Any

import pytest

from gnome_connection_manager.utils import crypto, logpaths, shortcuts
from gnome_connection_manager.utils.folders import FolderTree
from tests.test_config import RefusalDialog
from tests.test_i18n import EDITOR_COMMAND_HELP, german_catalog, german_text


class FakeIter:
    def __init__(self, label: str, host=None, has_child: bool = False):
        self.label = label
        self.host = host
        self.has_child = has_child


class FakeTreeModel:
    def __init__(self):
        self._iters: dict[str, FakeIter] = {}

    def register(self, path: str, host=None, has_child: bool = False) -> FakeIter:
        iter_ = FakeIter(path, host=host, has_child=has_child)
        self._iters[path] = iter_
        return iter_

    def get_iter(self, path: str):
        return self._iters[path]

    def get_value(self, iter_, column: int):
        if column == 0:
            return iter_.label
        if column == 1:
            return iter_.host
        raise ValueError("unsupported column")

    def iter_has_child(self, iter_):
        return iter_.has_child


class FakeSelection:
    def __init__(self, model, iter_):
        self.model = model
        self.iter = iter_

    def get_selected(self):
        return self.model, self.iter


class FakeTreeView:
    def __init__(self, selection):
        self._selection = selection

    def get_selection(self):
        return self._selection


class DummyTreeStore:
    def __init__(self):
        self.rows: list[tuple] = []
        self.folders: dict[str, list[str]] = {}
        self.root_nodes: list[DummyTreeNode] = []

    def clear(self):
        self.rows.clear()
        self.folders.clear()
        self.root_nodes.clear()

    def prepend(self, parent, row):
        self.rows.insert(0, row)
        node = DummyTreeNode(row[0])
        if parent:
            parent.add_child(node)
        else:
            self.root_nodes.append(node)
        return node

    def append(self, parent, row):
        node = DummyTreeNode(row[0], host=row[1])
        if parent:
            parent.add_child(node)
        else:
            self.root_nodes.append(node)
        return node

    def foreach(self, callback, nodes=None):
        return None

    def get_objects(self):
        return []


class DummyMenu:
    def __init__(self):
        self.children = []

    def connect(self, *_args):
        return 0

    def foreach(self, callback):
        self.children.clear()

    def prepend(self, item):
        self.children.insert(0, item)

    def append(self, item):
        self.children.append(item)

    def remove(self, item):
        if item in self.children:
            self.children.remove(item)

    def get_children(self):
        return list(self.children)


class DummyMenuItem:
    def __init__(self, label):
        self._label = label
        self._submenu = None
        self._callbacks = []

    def set_submenu(self, menu):
        self._submenu = menu

    def get_submenu(self):
        return self._submenu

    def get_children(self):
        return []

    def get_label(self):
        return self._label

    def set_label(self, label):
        self._label = label

    def show(self):
        pass

    def connect(self, *args):
        self._callbacks.append(args)


class MenuItemStub:
    def __init__(self, shortcut, label):
        self.shortcut = shortcut
        self.label = label
        self.action_name = None
        self.target_value = None

    def set_action_name(self, name):
        self.action_name = name

    def set_action_target_value(self, value):
        self.target_value = value


class FakeTreePath(tuple):
    def copy(self):
        return self


class RecordingTreeStore:
    """The slice of Gtk.TreeStore the tree code uses, kept as nested nodes."""

    def __init__(self):
        self.roots: list = []

    def clear(self):
        self.roots.clear()

    def append(self, parent, row):
        node = types.SimpleNamespace(row=list(row), children=[])
        (parent.children if parent is not None else self.roots).append(node)
        return node

    def get_value(self, node, column):
        return node.row[column]

    def set_value(self, node, column, value):
        node.row[column] = value

    def get_iter_first(self):
        return self.roots[0] if self.roots else None

    def get_iter(self, path):
        nodes, node = self.roots, None
        for index in path:
            node = nodes[index]
            nodes = node.children
        return node

    def foreach(self, func):
        def walk(nodes, prefix):
            for index, node in enumerate(nodes):
                path = FakeTreePath((*prefix, index))
                if func(self, path, node) or walk(node.children, path):
                    return True
            return False

        walk(self.roots, ())

    def find(self, name):
        found: list = []
        self.foreach(lambda _m, path, node: node.row[0] == name and found.append((path, node)))
        return found[0]

    def shape(self, nodes=None):
        nodes = self.roots if nodes is None else nodes
        return [
            (n.row[0], self.shape(n.children)) if n.children or n.row[1] is None else n.row[0]
            for n in nodes
        ]


class FolderTreeView:
    """The slice of Gtk.TreeView the folder and drag code uses."""

    def __init__(self, store):
        self.store = store
        self.selected = None
        self.dest = None
        self.pressed = None
        self.collapsed: set = set()
        self.cursor = None
        self.expanded_to: list = []
        self.stopped: list = []
        self.dest_row = "unset"

    def get_selection(self):
        return types.SimpleNamespace(
            get_selected=lambda: (self.store, self.selected),
            unselect_all=lambda: setattr(self, "selected", None),
        )

    def get_dest_row_at_pos(self, _x, _y):
        return self.dest

    def get_path_at_pos(self, _x, _y):
        return None if self.pressed is None else (self.pressed, None, 0, 0)

    def set_drag_dest_row(self, path, pos):
        self.dest_row = (path, pos)

    def stop_emission_by_name(self, name):
        self.stopped.append(name)

    def expand_all(self):
        self.collapsed.clear()

    def collapse_row(self, path):
        self.collapsed.add(tuple(path))
        return True

    def row_expanded(self, path):
        return tuple(path) not in self.collapsed

    def expand_to_path(self, path):
        self.expanded_to.append(tuple(path))

    def set_cursor(self, path, _column, _start_editing):
        self.cursor = tuple(path)


class DeletionTreeModel:
    """Minimal tree model to exercise delete logic."""

    def __init__(self, label: str, host=None, has_child: bool = False, child_host=None):
        self.selection_iter = object()
        self.selection_label = label
        self.selection_host = host
        self.selection_has_child = has_child
        self.child_iter = object() if has_child else None
        self.child_host = child_host
        self.child_label = child_host.name if child_host else ""

    def get_value(self, iter_, column: int):
        if iter_ is self.selection_iter:
            return self.selection_label if column == 0 else self.selection_host
        if iter_ is self.child_iter:
            return self.child_label if column == 0 else self.child_host
        raise ValueError("Unknown iter")

    def iter_has_child(self, iter_):
        return iter_ is self.selection_iter and self.selection_has_child

    def iter_children(self, iter_):
        return self.child_iter if iter_ is self.selection_iter else None

    def iter_parent(self, iter_):
        return self.selection_iter if iter_ is self.child_iter else None


def make_host(app_module):
    return app_module.Host(
        "ops/prod",
        "router",
        "edge router",
        "router.example.com",
        "netops",
        "secret",
        "/home/netops/.ssh/id_rsa",
        "2200",
        "L8080:localhost:80",
        "ssh",
        "echo hello\nrun-checks",
        "30",
        "#111111",
        "#222222",
        True,
        True,
        False,
        "5",
        "-oStrictHostKeyChecking=no",
        True,
        7,
        8,
        "xterm-256color",
    )


def make_wmain_with_host(app_module, host, has_child=False):
    model = FakeTreeModel()
    iter_ = model.register(
        "ops/prod/router", host=host if not has_child else None, has_child=has_child
    )
    selection = FakeSelection(model, iter_)
    tree = FakeTreeView(selection)

    wmain = object.__new__(app_module.Wmain)
    wmain.treeModel = model
    wmain.treeServers = tree
    wmain._context_tree_path = None
    return wmain, iter_


def make_wmain_for_tree(app_module, monkeypatch, groups=None):
    """A Wmain whose updateTree is real, drawn onto RecordingTreeStore."""
    monkeypatch.setattr(app_module.Gtk, "MenuItem", DummyMenuItem)
    monkeypatch.setattr(app_module.Gtk, "Menu", DummyMenu)
    if groups is not None:
        monkeypatch.setattr(app_module, "groups", groups)
    wmain = object.__new__(app_module.Wmain)
    wmain.treeModel = RecordingTreeStore()
    wmain.treeServers = FolderTreeView(wmain.treeModel)
    wmain.menuServers = DummyMenu()
    wmain.nbConsole = object()
    wmain.window = object()
    wmain.wMain = object()
    wmain.update_row_color = lambda *args: None
    wmain.addTab = lambda nb, host: None
    wmain.writes = 0
    wmain.writeConfig = lambda: setattr(wmain, "writes", wmain.writes + 1)
    wmain._drag_source_path = None
    return wmain


def hosts_named(app_module, *names):
    """Hosts from make_host, renamed and filed at the given group paths."""
    made = []
    for spec in names:
        group, name = spec.rsplit("/", 1)
        host = make_host(app_module)
        host.group, host.name = group, name
        made.append(host)
    return made


def menu_shape(menu):
    return [
        (item.get_label(), menu_shape(item.get_submenu()))
        if item.get_submenu()
        else item.get_label()
        for item in menu.get_children()
    ]


def test_get_selected_host_returns_none_for_group(app_module):
    host = make_host(app_module)
    wmain, iter_ = make_wmain_with_host(app_module, host, has_child=True)

    assert wmain.get_selected_host() is None


def test_get_selected_host_returns_host_for_leaf(app_module):
    host = make_host(app_module)
    wmain, iter_ = make_wmain_with_host(app_module, host)

    assert wmain.get_selected_host() is host


def test_duplicate_selected_host_clones_entry(monkeypatch, app_module):
    host = make_host(app_module)
    # What a newer GCM may have written: a setting with a dot in its name, and an option
    # with none (#635).
    host.type_settings = {"ssh.future-setting": "1"}
    host.unknown_options = {"future-flag": "yes"}
    wmain, iter_ = make_wmain_with_host(app_module, host)
    monkeypatch.setattr(app_module, "groups", {"ops/prod": [host]})

    calls = {"write": 0, "tree": 0}
    wmain.updateTree = lambda: calls.__setitem__("tree", calls["tree"] + 1)
    wmain.writeConfig = lambda: calls.__setitem__("write", calls["write"] + 1)
    wmain.get_group = lambda _iter: "ops/prod"

    wmain.duplicate_selected_host()

    cloned_hosts = app_module.groups["ops/prod"]
    assert len(cloned_hosts) == 2
    assert cloned_hosts[1].name == "router (copy)"
    assert cloned_hosts[1].type_settings == {"ssh.future-setting": "1"}
    assert cloned_hosts[1].unknown_options == {"future-flag": "yes"}
    assert calls["write"] == 1
    assert calls["tree"] == 1


def test_duplicate_host_never_gives_a_name_its_folder_has(monkeypatch, app_module):
    """The steps #351 measured: copy, copy, delete the first copy, copy, copy. The fourth
    copy was a second `router (copy) (copy)`."""
    host = make_host(app_module)
    wmain, _iter = make_wmain_with_host(app_module, host)
    monkeypatch.setattr(app_module, "groups", {"ops/prod": [host]})
    wmain.updateTree = lambda: None
    wmain.writeConfig = lambda: None
    wmain.get_group = lambda _iter: "ops/prod"
    folder = app_module.groups["ops/prod"]

    wmain.duplicate_selected_host()
    wmain.duplicate_selected_host()
    # As Delete does it.
    folder.remove(next(h for h in folder if h.name == "router (copy)"))
    wmain.duplicate_selected_host()
    wmain.duplicate_selected_host()

    assert [h.name for h in folder] == [
        "router",
        "router (copy) (copy)",
        "router (copy)",
        "router (copy) (copy) (copy)",
    ]


def test_copy_selected_address_sets_clipboard(monkeypatch, app_module):
    host = make_host(app_module)
    wmain, iter_ = make_wmain_with_host(app_module, host)

    clipboard = ClipboardStub()
    monkeypatch.setattr(app_module.Gdk.Display, "get_default", lambda: object())
    monkeypatch.setattr(app_module.Gtk.Clipboard, "get_default", lambda *_args: clipboard)

    wmain.copy_selected_address()

    assert clipboard.text == host.host
    assert clipboard.length == len(host.host)
    assert clipboard.stored is True


def test_populate_commands_menu_lists_snippets(monkeypatch, app_module):
    """By name, the one with a key showing it, each sending its snippet by id (#240).
    Folders, and what is drawn, are checked against real GTK in test_snippets.py."""
    wmain = object.__new__(app_module.Wmain)
    wmain.popupMenu = types.SimpleNamespace(mnuCommands=DummyMenu())
    created_items = []

    class CommandsModel:
        def __init__(self):
            self.items = []
            self.cleared = 0

        def remove_all(self):
            self.cleared += 1
            self.items = []

        def append_item(self, item):
            self.items.append(item)

    commands_model = CommandsModel()
    monkeypatch.setattr(
        app_module.Gtk.Application,
        "get_default",
        lambda: types.SimpleNamespace(commands_menu=commands_model),
        raising=False,
    )

    def fake_create(shortcut, label):
        item = MenuItemStub(shortcut, label)
        created_items.append(item)
        return item

    class PlainItem(MenuItemStub):
        def __init__(self, label):
            super().__init__(None, label)
            created_items.append(self)

        def show(self):
            pass

    wmain.createMenuItem = fake_create
    monkeypatch.setattr(app_module.Gtk, "MenuItem", PlainItem, raising=False)
    Snippet = app_module.snippetlib.Snippet
    monkeypatch.setattr(
        app_module,
        "snippets",
        [
            Snippet("aa11bb22", "reboot", "run reboot now", "ALT+R"),
            Snippet("cc33dd44", "up", "uptime"),
        ],
    )

    wmain.populateCommandsMenu()

    # The picker first, then a separator, then the library (#240).
    assert [(item.shortcut, item.label, item.action_name) for item in created_items] == [
        (None, "Find Snippet…", "app.find-snippet"),
        ("ALT+R", "reboot", "app.send-snippet"),
        (None, "up", "app.send-snippet"),
    ]
    children = wmain.popupMenu.mnuCommands.children
    assert children[0] is created_items[0] and children[2:] == created_items[1:]
    assert commands_model.cleared == 1
    assert len(commands_model.items) == 2


def test_populate_commands_menu_without_an_application(monkeypatch, app_module):
    """The popup menu must still fill in even if the menu model is unavailable."""
    wmain = object.__new__(app_module.Wmain)
    wmain.popupMenu = types.SimpleNamespace(mnuCommands=DummyMenu())
    wmain.createMenuItem = lambda shortcut, label: MenuItemStub(shortcut, label)
    monkeypatch.setattr(app_module.Gtk.Application, "get_default", lambda: None, raising=False)
    Snippet = app_module.snippetlib.Snippet
    monkeypatch.setattr(app_module, "snippets", [Snippet("aa11bb22", "reboot", "reboot", "ALT+R")])

    wmain.populateCommandsMenu()

    # The picker, a separator, and the snippet.
    assert len(wmain.popupMenu.mnuCommands.children) == 3


def test_get_context_tree_iter_prefers_context_path(app_module):
    host = make_host(app_module)
    wmain, iter_ = make_wmain_with_host(app_module, host)
    explicit_iter = FakeIter("explicit", host=host)
    wmain.treeModel._iters["explicit"] = explicit_iter
    wmain._context_tree_path = "explicit"

    assert wmain.get_context_tree_iter() is explicit_iter


def test_on_btnDel_clicked_removes_host(monkeypatch, app_module):
    host = make_host(app_module)
    model = DeletionTreeModel(label=host.name, host=host, has_child=False)
    selection = FakeSelection(model, model.selection_iter)
    tree = FakeTreeView(selection)

    wmain = object.__new__(app_module.Wmain)
    wmain.treeModel = model
    wmain.treeServers = tree
    calls = {"tree": 0, "write": 0}
    wmain.updateTree = lambda: calls.__setitem__("tree", calls["tree"] + 1)
    wmain.writeConfig = lambda: calls.__setitem__("write", calls["write"] + 1)

    monkeypatch.setattr(app_module, "groups", {host.group: [host]})
    monkeypatch.setattr(app_module, "msgconfirm", lambda _text: app_module.Gtk.ResponseType.OK)

    wmain.on_btnDel_clicked(None)

    assert app_module.groups[host.group] == []
    assert calls["tree"] == 1
    assert calls["write"] == 1


def test_deleting_a_folder_removes_its_hosts_and_every_folder_below(monkeypatch, app_module):
    prod, db, home = hosts_named(app_module, "ops/prod/web", "ops/prod/db/pg", "home/nas")
    groups = {"ops/prod": [prod], "ops/prod/db": [db], "home": [home]}
    wmain = make_wmain_for_tree(app_module, monkeypatch, groups)
    wmain.updateTree()
    asked: list = []
    monkeypatch.setattr(
        app_module, "msgconfirm", lambda text: asked.append(text) or app_module.Gtk.ResponseType.OK
    )
    wmain.treeServers.selected = wmain.treeModel.find("prod")[1]

    wmain.on_btnDel_clicked(None)

    assert wmain.treeModel.shape() == [("home", ["nas"]), ("ops", [])]
    assert [h.name for hs in app_module.groups.values() for h in hs] == ["nas"]
    assert asked == [
        "{} [ops/prod]?".format(app_module._("Do you really want to remove all hosts in group"))
    ]
    assert wmain.writes == 1


def test_deleting_an_empty_folder_asks_about_the_folder(monkeypatch, app_module):
    wmain = make_wmain_for_tree(
        app_module, monkeypatch, {"ops": hosts_named(app_module, "ops/web")}
    )
    app_module.sync_folders()
    app_module.folders.add(app_module.ROOT_FOLDER, "archive")
    wmain.updateTree()
    asked: list = []
    monkeypatch.setattr(
        app_module, "msgconfirm", lambda text: asked.append(text) or app_module.Gtk.ResponseType.OK
    )
    wmain.treeServers.selected = wmain.treeModel.find("archive")[1]

    wmain.on_btnDel_clicked(None)

    assert asked == ["{} [archive]?".format(app_module._("Delete folder"))]
    assert wmain.treeModel.shape() == [("ops", ["web"])]


def test_set_context_terminal_tracks_terminal_state(app_module, monkeypatch):
    wmain = object.__new__(app_module.Wmain)
    terminal = app_module.Vte.Terminal()
    called = {"sync": 0}
    wmain.sync_console_log_action = lambda term: called.__setitem__("sync", called["sync"] + 1)

    wmain.set_context_terminal(terminal)

    assert wmain._context_terminal is terminal
    assert called["sync"] == 1

    wmain.clear_context_terminal()
    assert wmain._context_terminal is None


def test_get_target_terminal_prefers_the_context_then_the_tab_in_use(app_module):
    """And a tab in use that holds no terminal gives none, not another tab's (#223)."""
    wmain = object.__new__(app_module.Wmain)
    ctx = app_module.Vte.Terminal()
    in_use = app_module.Vte.Terminal()
    wmain._context_terminal = ctx
    wmain._context_tab_widget = None
    wmain.page_in_use = lambda: types.SimpleNamespace(get_children=lambda: [in_use])

    assert wmain.get_target_terminal() is ctx

    wmain._context_terminal = None
    assert wmain.get_target_terminal() is in_use

    wmain.page_in_use = lambda: types.SimpleNamespace(get_children=lambda: [object()])
    assert wmain.get_target_terminal() is None

    wmain.page_in_use = lambda: None
    assert wmain.get_target_terminal() is None


def test_focus_again_gives_the_keyboard_only_to_the_tab_in_use(app_module):
    """A new tab's second take of the keyboard, 200 ms on. Another tab in use by then
    keeps it (#264), and the timer runs once whichever way."""
    wmain = object.__new__(app_module.Wmain)
    focused: list[object] = []
    wmain.wMain = types.SimpleNamespace(set_focus=focused.append)
    page, other, keyboard = object(), object(), object()

    wmain.page_in_use = lambda: other
    assert not wmain.focus_again(page, keyboard)
    assert focused == []

    wmain.page_in_use = lambda: page
    assert not wmain.focus_again(page, keyboard)
    assert focused == [keyboard]


def test_an_action_that_raises_leaves_no_context(app_module):
    """A context left behind sent the next key to its tab, a page already closed (#223)."""
    wmain = object.__new__(app_module.Wmain)
    wmain._context_tab_widget = types.SimpleNamespace(get_children=lambda: [object()])
    wmain._context_terminal = None

    def fail():
        raise RuntimeError("the action failed")

    with pytest.raises(RuntimeError):
        wmain.trigger_tab_action(fail)

    assert wmain._context_tab_widget is None
    assert wmain._context_terminal is None


@pytest.mark.parametrize("opened", ["the tab's menu", "its terminal's menu", "no menu", "no tab"])
def test_a_tab_action_runs_for_one_tab_and_then_forgets_it(app_module, opened):
    """The tab whose menu is open, or whose terminal's is, else the tab in use (#219, #221).
    It stays the tab while the action runs, whichever comes into use. No tab, no action."""
    wmain = object.__new__(app_module.Wmain)
    wmain.sync_console_log_action = lambda terminal: None
    terminal = app_module.Vte.Terminal()
    page = types.SimpleNamespace(get_children=lambda: [terminal], get_parent=lambda: object())
    terminal.get_parent = lambda: page
    another = types.SimpleNamespace(get_children=lambda: [app_module.Vte.Terminal()])
    wmain._context_tab_widget = page if opened == "the tab's menu" else None
    wmain._context_terminal = terminal if opened == "its terminal's menu" else None
    in_use = {"no menu": page, "no tab": None}.get(opened, another)
    wmain.page_in_use = lambda: in_use
    acted_on = []

    def action():
        wmain.page_in_use = lambda: another
        acted_on.append((wmain.get_context_tab_widget(), wmain.get_target_terminal()))

    wmain.trigger_tab_action(action)

    assert acted_on == ([] if opened == "no tab" else [(page, terminal)])
    assert wmain._context_tab_widget is None
    assert wmain._context_terminal is None


def test_a_tab_without_a_terminal_leaves_no_context_terminal(app_module):
    """Its tab menu then offers no terminal to act on, not one left from before."""
    wmain = object.__new__(app_module.Wmain)
    wmain._context_terminal = app_module.Vte.Terminal()
    page = types.SimpleNamespace(get_children=lambda: [object()])

    wmain.set_context_tab_widget(page)

    assert wmain._context_tab_widget is page
    assert wmain._context_terminal is None
    assert wmain.get_target_terminal() is None


def test_send_snippet_by_id_types_it_into_the_target_terminal(monkeypatch, app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = types.SimpleNamespace(host=None)
    wmain.get_target_terminal = lambda: terminal
    fed: list = []
    monkeypatch.setattr(app_module, "vte_feed", lambda term, data: fed.append((term, data)))
    Snippet = app_module.snippetlib.Snippet
    monkeypatch.setattr(app_module, "snippets", [Snippet("aa11bb22", "hi", "echo hi {name}")])

    wmain.send_snippet_by_id("aa11bb22")
    wmain.send_snippet_by_id("gone")

    # A tab without a host leaves its placeholders as written.
    assert fed == [(terminal, "echo hi {name}")]


class PaneStub:
    def __init__(self, position):
        self._position = position
        self.previous_position = 150
        self.positions = []

    def set_position(self, value):
        self.positions.append(value)
        self._position = value

    def get_position(self):
        return self._position


class ToolbarStub:
    def __init__(self):
        self.visible = False

    def show(self):
        self.visible = True

    def hide(self):
        self.visible = False


class ToolItemStub:
    def __init__(self, width, homogeneous=True):
        self.width = width
        self.homogeneous = homogeneous

    def set_homogeneous(self, value):
        self.homogeneous = value

    def get_homogeneous(self):
        return self.homogeneous


class ItemToolbarStub(ToolbarStub):
    """A toolbar that pads homogeneous items out to the widest, the way GTK does."""

    def __init__(self, items):
        super().__init__()
        self.items = list(items)

    def get_n_items(self):
        return len(self.items)

    def get_nth_item(self, index):
        return self.items[index]

    def natural_width(self):
        widest = max((i.width for i in self.items), default=0)
        return sum(widest if i.homogeneous else i.width for i in self.items)


class ClipboardStub:
    def __init__(self, text=None):
        self.text = text
        self.length = None
        self.stored = False

    def wait_for_text(self):
        return self.text

    def set_text(self, text, length):
        self.text = text
        self.length = length

    def store(self):
        self.stored = True


class ClipboardTerminal:
    """Mirrors the Vte.Terminal clipboard surface. Only add methods VTE really has."""

    def __init__(self, has_selection: bool = True, screen_text: str = "visible screen\n"):
        self.copied: list = []
        self.pasted = 0
        self.pasted_text: list = []
        self.selected: list = []
        self._has_selection = has_selection
        self.screen_text = screen_text
        self.font_scale = 1.0

    def get_has_selection(self):
        return self._has_selection

    def copy_clipboard_format(self, fmt):
        self.copied.append(fmt)

    def paste_clipboard(self):
        self.pasted += 1

    def paste_text(self, text):
        self.pasted_text.append(text)

    def select_all(self):
        self.selected.append("all")
        self._has_selection = True

    def unselect_all(self):
        self.selected.append("none")
        self._has_selection = False

    def get_text_format(self, fmt):
        return self.screen_text

    def get_text(self, *args):
        return (self.screen_text, None)

    def get_font_scale(self):
        return self.font_scale

    def set_font_scale(self, scale):
        # Vte clamps for real; the fake mirrors that so tests cannot drift optimistic.
        self.font_scale = min(4.0, max(0.25, scale))


class LogWriter:
    def __init__(self):
        self.entries: list[str] = []
        self.flushes = 0

    def write(self, data: str):
        self.entries.append(data)

    def flush(self):
        self.flushes += 1


class LogTerminal(ClipboardTerminal):
    def __init__(self, text: str, row: int = 1, col: int = 1):
        super().__init__()
        self.text = text
        self.log = LogWriter()
        self.last_logged_row = 0
        self.last_logged_col = 0
        self.cursor = (col, row)
        self.last_call = None

    def get_cursor_position(self):
        return self.cursor

    def get_text_range(self, *args):
        self.last_call = ("range", args)
        return (self.text, None)

    def get_text_range_format(self, *args):
        self.last_call = ("format", args)
        return (self.text, None)

    def flush(self):
        pass


def test_set_panel_visible_updates_conf_and_positions(monkeypatch, app_module):
    wmain = object.__new__(app_module.Wmain)
    pane = PaneStub(position=250)
    pane.previous_position = 30
    wmain.hpMain = pane
    toggled = []
    wmain.get_widget = lambda name: None
    wmain._update_toggle_action = lambda name, state: toggled.append((name, state))
    monkeypatch.setattr(app_module.GLib, "timeout_add", lambda delay, func: func())
    app_module.conf.SHOW_PANEL = False

    wmain.set_panel_visible(True)

    assert pane.positions[-1] == 30
    assert app_module.conf.SHOW_PANEL is True
    # the menu check item is driven by the action state, not by a glade widget
    assert toggled == [("toggle-panel", True)]


def test_set_panel_visible_false_saves_position(monkeypatch, app_module):
    wmain = object.__new__(app_module.Wmain)
    pane = PaneStub(position=120)
    wmain.hpMain = pane
    toggled = []
    wmain.get_widget = lambda name: None
    wmain._update_toggle_action = lambda name, state: toggled.append((name, state))
    monkeypatch.setattr(app_module.GLib, "timeout_add", lambda delay, func: func())
    app_module.conf.SHOW_PANEL = True

    wmain.set_panel_visible(False)

    assert pane.previous_position == 120
    assert pane.positions[-1] == 0
    assert app_module.conf.SHOW_PANEL is False
    assert toggled == [("toggle-panel", False)]


def test_set_toolbar_visible_toggles_widgets(monkeypatch, app_module):
    wmain = object.__new__(app_module.Wmain)
    toolbar = ToolbarStub()
    toggled = []
    wmain.get_widget = lambda name: toolbar if name == "toolbar1" else None
    wmain._update_toggle_action = lambda name, state: toggled.append((name, state))
    app_module.conf.SHOW_TOOLBAR = False

    wmain.set_toolbar_visible(True)

    assert toolbar.visible is True
    assert app_module.conf.SHOW_TOOLBAR is True
    assert toggled == [("toggle-toolbar", True)]

    wmain.set_toolbar_visible(False)

    assert toolbar.visible is False
    assert app_module.conf.SHOW_TOOLBAR is False
    assert toggled[-1] == ("toggle-toolbar", False)


def test_fit_toolbar_items_stops_gtk_padding_every_item(app_module):
    """Homogeneous items are padded to the widest, which is what pushed the toolbar
    past the screen and hid buttons in an unusable overflow menu (#86)."""
    wmain = object.__new__(app_module.Wmain)
    toolbar = ItemToolbarStub([ToolItemStub(183), ToolItemStub(43), ToolItemStub(43)])
    wmain.get_widget = lambda name: toolbar if name == "toolbar1" else None

    assert toolbar.natural_width() == 183 * 3

    wmain.fit_toolbar_items()

    assert all(not item.homogeneous for item in toolbar.items)
    assert toolbar.natural_width() == 183 + 43 + 43


def test_fit_toolbar_items_survives_a_missing_toolbar(app_module):
    wmain = object.__new__(app_module.Wmain)
    wmain.get_widget = lambda _name: None

    wmain.fit_toolbar_items()  # must not raise


def test_fit_toolbar_items_skips_an_absent_item(app_module):
    wmain = object.__new__(app_module.Wmain)
    toolbar = ItemToolbarStub([ToolItemStub(43), None, ToolItemStub(43)])
    wmain.get_widget = lambda name: toolbar if name == "toolbar1" else None

    wmain.fit_toolbar_items()

    assert [i.homogeneous for i in toolbar.items if i is not None] == [False, False]


def test_the_toolbar_fit_runs_at_startup(app_module):
    """The fix is inert unless __init__ calls it, and __init__ needs a real GTK to run.

    Asserted against the source for the same reason the menu coverage check is
    (test_application.py): there is no way to construct a Wmain under the gi stubs.
    """
    source = inspect.getsource(app_module.Wmain.__init__)

    assert "self.fit_toolbar_items()" in source, (
        "Wmain.__init__ no longer fits the toolbar; its items go back to being padded "
        "to the widest and the last buttons fall into the unusable overflow menu (#86)"
    )


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for real GTK",
)
def test_tool_items_really_are_homogeneous_by_default():
    """The fix is only load-bearing if GTK really defaults this on."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    item = Gtk.ToolButton()

    assert item.get_homogeneous() is True, "GTK no longer pads items; the fix is moot"
    item.set_homogeneous(False)
    assert item.get_homogeneous() is False


def test_toolbar_stub_matches_the_real_gtk_toolbar_api():
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for name in ("get_n_items", "get_nth_item"):
        assert hasattr(ItemToolbarStub, name), f"fake is missing {name}"
        assert hasattr(Gtk.Toolbar, name), f"Gtk.Toolbar has no {name}"
    for name in ("set_homogeneous", "get_homogeneous"):
        assert hasattr(ToolItemStub, name), f"fake is missing {name}"
        assert hasattr(Gtk.ToolItem, name), f"Gtk.ToolItem has no {name}"


def test_update_tree_draws_subfolders_then_hosts_each_in_name_order(monkeypatch, app_module):
    gamma, beta, alpha = hosts_named(app_module, "ops/gamma", "ops/prod/beta", "ops/alpha")
    groups = {"ops": [gamma, alpha], "ops/prod": [beta], "unused": []}
    wmain = make_wmain_for_tree(app_module, monkeypatch, groups)

    wmain.updateTree()

    assert wmain.treeModel.shape() == [("ops", [("prod", ["beta"]), "alpha", "gamma"])]
    assert menu_shape(wmain.menuServers) == [("ops", [("prod", ["beta"]), "alpha", "gamma"])]
    assert "unused" not in app_module.groups


def test_update_tree_draws_an_empty_folder_but_keeps_it_out_of_the_servers_menu(
    monkeypatch, app_module
):
    """The tree is where folders are managed; the servers menu is for connecting."""
    wmain = make_wmain_for_tree(
        app_module, monkeypatch, {"ops": hosts_named(app_module, "ops/alpha")}
    )
    app_module.sync_folders()
    app_module.folders.add(app_module.ROOT_FOLDER, "archive")

    wmain.updateTree()

    assert wmain.treeModel.shape() == [("archive", []), ("ops", ["alpha"])]
    assert menu_shape(wmain.menuServers) == [("ops", ["alpha"])]


def test_terminal_copy_helpers(monkeypatch, app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    _clipboard(monkeypatch, app_module, "hello")

    wmain.terminal_copy(terminal)
    assert terminal.copied == [app_module.Vte.Format.TEXT]

    wmain.terminal_paste(terminal)
    assert terminal.pasted_text == ["hello"]

    wmain.terminal_copy_paste(terminal)
    assert terminal.copied[-1] == app_module.Vte.Format.TEXT
    assert terminal.pasted_text == ["hello", "hello"]

    wmain.terminal_copy_all(terminal)
    assert terminal.selected == ["all", "none"]


def test_terminal_copy_without_selection_leaves_clipboard_alone(app_module):
    """VTE serves an empty string when it owns the clipboard with no selection."""
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal(has_selection=False)

    wmain.terminal_copy(terminal)

    assert terminal.copied == []


def test_terminal_copy_paste_without_selection_still_pastes(monkeypatch, app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal(has_selection=False)
    _clipboard(monkeypatch, app_module, "hello")

    wmain.terminal_copy_paste(terminal)

    assert terminal.copied == []
    assert terminal.pasted_text == ["hello"]


def test_terminal_copy_all_deselects_after_copying(app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal(has_selection=False)

    wmain.terminal_copy_all(terminal)

    assert terminal.copied == [app_module.Vte.Format.TEXT]
    assert terminal.selected == ["all", "none"]
    assert terminal.get_has_selection() is False


def test_clipboard_terminal_fake_matches_real_vte_api():
    """Guards against the fake offering methods Vte.Terminal lacks."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Vte", "2.91")
    from gi.repository import Vte

    for name in (
        "get_has_selection",
        "copy_clipboard_format",
        "get_font_scale",
        "set_font_scale",
        "paste_clipboard",
        "paste_text",
        "select_all",
        "unselect_all",
    ):
        assert hasattr(ClipboardTerminal, name), f"fake is missing {name}"
        assert hasattr(Vte.Terminal, name), f"Vte.Terminal has no {name}"


def test_clipboard_stub_matches_real_gtk_clipboard_api():
    """wait_for_text is the sync read terminal_paste relies on; prove GTK really has it."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for name in ("wait_for_text", "set_text", "store"):
        assert hasattr(ClipboardStub, name), f"fake is missing {name}"
        assert hasattr(Gtk.Clipboard, name), f"Gtk.Clipboard has no {name}"


def test_on_contents_changed_uses_text_range_pre72(monkeypatch, app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("output\n")
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 60, raising=False)

    wmain.on_contents_changed(terminal)

    assert terminal.last_call[0] == "range"
    assert terminal.log.entries == ["output\n"]
    assert terminal.last_logged_row == terminal.cursor[1]
    assert terminal.last_logged_col == terminal.cursor[0]


def test_on_contents_changed_uses_format_api(monkeypatch, app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("formatted\n")
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 80, raising=False)

    wmain.on_contents_changed(terminal)

    assert terminal.last_call[0] == "format"
    assert terminal.log.entries == ["formatted\n"]


def test_logging_keeps_the_trailing_newline(monkeypatch, app_module):
    """These two tests previously asserted "output" for input "output\n".

    They pinned the truncation rather than catching it, which is why a bug that ate a
    newline from every write survived with the logger under test.
    """
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 80, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("one\ntwo\n")

    wmain.on_contents_changed(terminal)

    assert terminal.log.entries == ["one\ntwo\n"]
    assert "".join(terminal.log.entries).endswith("\n")


def test_logging_a_range_that_ends_mid_line_keeps_its_last_character(monkeypatch, app_module):
    """A chunk ending at a prompt has no trailing newline, so [:-1] ate real content.

    Measured against VTE: a range of "aaa\nbbb\n$ some-command" was logged as
    "aaa\nbbb\n$ some-comman".
    """
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 80, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("aaa\nbbb\n$ some-command")

    wmain.on_contents_changed(terminal)

    assert terminal.log.entries == ["aaa\nbbb\n$ some-command"]


def test_logging_an_empty_range_writes_nothing(monkeypatch, app_module):
    """A backwards range returns "" from VTE, and None from the pre-0.72 call."""
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 80, raising=False)
    wmain = object.__new__(app_module.Wmain)

    for empty in ("", None):
        terminal = LogTerminal(empty)
        wmain.on_contents_changed(terminal)
        assert terminal.log.entries == [""], f"for {empty!r}"


def test_importar_servidores_loads_hosts(monkeypatch, tmp_path, app_module):
    host = make_host(app_module)
    host.type_settings = {"rdp.domain": "CORP"}  # a type's own settings go along (#228)
    host.unknown_options = {"future-flag": "yes"}  # and so do the options GCM does not know (#635)
    password = "secretpw"
    filename = tmp_path / "hosts.ini"

    monkeypatch.setattr(app_module.conf, "VERSION", "1")

    exporter = object.__new__(app_module.Wmain)
    exporter.window = object()
    exporter.wMain = object()
    monkeypatch.setattr(app_module, "groups", {"ops/prod": [host]})
    monkeypatch.setattr(app_module, "show_open_dialog", lambda **kwargs: str(filename))
    monkeypatch.setattr(app_module, "inputbox", lambda *args, **kwargs: password)
    exporter.on_exportar_servidores1_activate(None)

    wmain = object.__new__(app_module.Wmain)
    wmain.window = object()
    wmain.wMain = object()
    called = {"update": 0}
    wmain.updateTree = lambda: called.__setitem__("update", called["update"] + 1)
    # The import saves (#654). Not for real here: tests/test_export_import.py does.
    wmain.writeConfig = lambda: None

    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(
        app_module, "msgconfirm", lambda *_args, **_kwargs: app_module.Gtk.ResponseType.OK
    )
    messages: list[str] = []
    monkeypatch.setattr(app_module, "msgbox", lambda text: messages.append(text))
    monkeypatch.setattr(app_module, "groups", {})

    wmain.on_importar_servidores1_activate(None)

    assert messages == []
    assert "ops/prod" in app_module.groups
    assert called["update"] == 1
    imported = app_module.groups["ops/prod"][0]
    assert imported.name == host.name
    assert imported.host == host.host
    assert imported.type_settings == {"rdp.domain": "CORP"}
    assert imported.unknown_options == {"future-flag": "yes"}


def test_exportar_servidores_writes_encrypted_hosts(monkeypatch, tmp_path, app_module):
    host = make_host(app_module)
    password = "secretpw"
    filename = tmp_path / "export.ini"

    wmain = object.__new__(app_module.Wmain)
    wmain.window = object()
    wmain.wMain = object()

    monkeypatch.setattr(app_module, "show_open_dialog", lambda **kwargs: str(filename))
    monkeypatch.setattr(app_module, "inputbox", lambda *args, **kwargs: password)
    monkeypatch.setattr(app_module, "groups", {"ops/prod": [host]})

    wmain.on_exportar_servidores1_activate(None)

    cp = configparser.RawConfigParser()
    cp.read(filename)
    assert cp.get("gcm", "gcm")
    assert cp.get("host 1", "group") == "ops/prod"
    assert cp.get("host 1", "name") == host.name


class DummyTreeNode:
    def __init__(self, label, host=None):
        self.label = label
        self.host = host
        self.children: list[DummyTreeNode] = []

    def add_child(self, child):
        self.children.append(child)

    def iterchildren(self):
        return self.children


def _clipboard(monkeypatch, app_module, text=None):
    clipboard = ClipboardStub(text)
    monkeypatch.setattr(app_module.Gdk.Display, "get_default", lambda: object())
    monkeypatch.setattr(app_module.Gtk.Clipboard, "get_default", lambda *_args: clipboard)
    return clipboard


def test_copy_screen_uses_format_api(monkeypatch, app_module):
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 76, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal(screen_text="ALT-LINE-000\nALT-LINE-001\n\n")
    clipboard = _clipboard(monkeypatch, app_module)

    wmain._copy_screen(terminal)

    assert clipboard.text == "ALT-LINE-000\nALT-LINE-001"


def test_copy_screen_uses_legacy_api_pre72(monkeypatch, app_module):
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 60, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal(screen_text="legacy screen\n")
    clipboard = _clipboard(monkeypatch, app_module)

    wmain._copy_screen(terminal)

    assert clipboard.text == "legacy screen"


def test_copy_screen_ignores_blank_screen(monkeypatch, app_module):
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 76, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal(screen_text="   \n\n")
    clipboard = _clipboard(monkeypatch, app_module)

    wmain._copy_screen(terminal)

    assert clipboard.text is None


def test_terminal_copy_falls_back_to_screen_only_when_enabled(monkeypatch, app_module):
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 76, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal(has_selection=False, screen_text="screen body\n")

    monkeypatch.setattr(app_module.conf, "COPY_SCREEN_IF_NO_SELECTION", 0)
    clipboard = _clipboard(monkeypatch, app_module)
    wmain.terminal_copy(terminal)
    assert clipboard.text is None
    assert terminal.copied == []

    monkeypatch.setattr(app_module.conf, "COPY_SCREEN_IF_NO_SELECTION", 1)
    clipboard = _clipboard(monkeypatch, app_module)
    wmain.terminal_copy(terminal)
    assert clipboard.text == "screen body"


def test_terminal_copy_prefers_the_selection_over_the_screen(monkeypatch, app_module):
    monkeypatch.setattr(app_module.conf, "COPY_SCREEN_IF_NO_SELECTION", 1)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal(has_selection=True)
    clipboard = _clipboard(monkeypatch, app_module)

    wmain.terminal_copy(terminal)

    assert terminal.copied == [app_module.Vte.Format.TEXT]
    assert clipboard.text is None


def test_terminal_copy_paste_never_falls_back_to_screen(monkeypatch, app_module):
    """Pasting a whole screen back into the terminal is never the intent."""
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 76, raising=False)
    monkeypatch.setattr(app_module.conf, "COPY_SCREEN_IF_NO_SELECTION", 1)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal(has_selection=False)
    clipboard = _clipboard(monkeypatch, app_module)

    wmain.terminal_copy_paste(terminal)

    assert terminal.copied == []
    assert clipboard.text is None
    assert terminal.pasted == 1


# -- paste hygiene (#21) ----------------------------------------------------


@pytest.mark.parametrize(
    ("clipboard_text", "expected"),
    [
        ("echo hi\n", "echo hi"),
        ("echo hi\r\n", "echo hi"),
        ("echo hi\r", "echo hi"),
        ("echo hi", "echo hi"),
        ("line one\nline two\n", "line one\nline two"),
        ("trailing blank\n\n", "trailing blank"),
        ("crlf pair\r\n\r\n", "crlf pair"),
        ("", ""),
        (None, ""),
    ],
)
def test_paste_transform_strips_trailing_terminators(app_module, clipboard_text, expected):
    """A trailing newline is what turns a pasted prompt into a submitted one.

    Every terminator goes, not just one: VTE copies a line selection as "text\\n\\n",
    so a single-newline strip would still auto-submit the most common paste there is.
    """
    assert app_module.paste_transform(clipboard_text) == expected


def test_paste_transform_respects_disabled_option(monkeypatch, app_module):
    monkeypatch.setattr(app_module.conf, "PASTE_STRIP_TRAILING_NEWLINE", 0)

    assert app_module.paste_transform("echo hi\n") == "echo hi\n"


def test_paste_transform_single_line_joins_and_drops_blanks(app_module):
    text = "  first  \n\n   second\nthird   \n"

    assert app_module.paste_transform(text, single_line=True) == "first second third"


def test_paste_transform_single_line_ignores_strip_option(monkeypatch, app_module):
    """Joining already removes every newline, so the strip toggle cannot change it."""
    monkeypatch.setattr(app_module.conf, "PASTE_STRIP_TRAILING_NEWLINE", 0)

    assert app_module.paste_transform("a\nb\n", single_line=True) == "a b"


def test_paste_needs_confirmation_on_line_count(monkeypatch, app_module):
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_LINES", 3)
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_BYTES", 0)

    assert app_module.paste_needs_confirmation("a\nb\nc") is False
    assert app_module.paste_needs_confirmation("a\nb\nc\nd") is True


def test_paste_needs_confirmation_on_byte_count(monkeypatch, app_module):
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_LINES", 0)
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_BYTES", 8)

    assert app_module.paste_needs_confirmation("12345678") is False
    assert app_module.paste_needs_confirmation("123456789") is True
    # Multi-byte characters count as the bytes they occupy on the wire.
    assert app_module.paste_needs_confirmation("ñññññ") is True


def test_paste_needs_confirmation_thresholds_of_zero_disable_it(monkeypatch, app_module):
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_LINES", 0)
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_BYTES", 0)

    assert app_module.paste_needs_confirmation("a\n" * 5000) is False


def test_paste_preview_summarises_and_truncates(app_module):
    preview = app_module.paste_preview("\n".join(f"line {n}" for n in range(50)), max_lines=3)

    assert "50" in preview
    assert "line 0" in preview and "line 2" in preview
    assert "line 3" not in preview
    assert preview.endswith("…")


def test_terminal_paste_delivers_transformed_text(monkeypatch, app_module):
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_LINES", 0)
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_BYTES", 0)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    _clipboard(monkeypatch, app_module, "echo hi\n")

    wmain.terminal_paste(terminal)

    assert terminal.pasted_text == ["echo hi"]
    assert terminal.pasted == 0


def test_terminal_paste_single_line_joins(monkeypatch, app_module):
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_LINES", 0)
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_BYTES", 0)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    _clipboard(monkeypatch, app_module, "one\ntwo\n")

    wmain.terminal_paste(terminal, single_line=True)

    assert terminal.pasted_text == ["one two"]


def test_terminal_paste_confirms_large_paste_and_delivers_on_ok(monkeypatch, app_module):
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_LINES", 2)
    prompts = []
    monkeypatch.setattr(
        app_module,
        "msgconfirm",
        lambda text: prompts.append(text) or app_module.Gtk.ResponseType.OK,
    )
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    _clipboard(monkeypatch, app_module, "a\nb\nc\n")

    wmain.terminal_paste(terminal)

    assert len(prompts) == 1
    assert terminal.pasted_text == ["a\nb\nc"]


def test_terminal_paste_cancelled_confirmation_delivers_nothing(monkeypatch, app_module):
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_LINES", 2)
    monkeypatch.setattr(app_module, "msgconfirm", lambda _text: app_module.Gtk.ResponseType.CANCEL)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    _clipboard(monkeypatch, app_module, "a\nb\nc\n")

    wmain.terminal_paste(terminal)

    assert terminal.pasted_text == []
    assert terminal.pasted == 0


def test_terminal_paste_without_text_falls_back_to_vte(monkeypatch, app_module):
    """Non-text clipboard contents stay VTE's problem rather than being swallowed."""
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    _clipboard(monkeypatch, app_module, None)

    wmain.terminal_paste(terminal)

    assert terminal.pasted == 1
    assert terminal.pasted_text == []


def test_terminal_paste_of_only_a_newline_delivers_nothing(monkeypatch, app_module):
    """Stripping must not turn a lone newline into an unguarded paste_clipboard fallback."""
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    _clipboard(monkeypatch, app_module, "\n")

    wmain.terminal_paste(terminal)

    assert terminal.pasted == 0
    assert terminal.pasted_text == []


class NotebookAncestor:
    """terminal.get_parent().get_parent() is the notebook that owns the tabs."""

    def __init__(self, pages: int = 1):
        self.pages = pages

    def get_parent(self):
        return self

    def get_n_pages(self):
        return self.pages


# -- font zoom (#19) --------------------------------------------------------


class ScrollEvent:
    """Mirrors the Gdk.EventScroll surface on_terminal_scroll actually reads."""

    def __init__(self, direction, ctrl=True, deltas=None):
        self.direction = direction
        self.state = 1 if ctrl else 0  # conftest maps CONTROL_MASK to 1
        self._deltas = deltas

    def get_scroll_deltas(self):
        if self._deltas is None:
            return (False, 0.0, 0.0)
        return (True, *self._deltas)


def _terminal_signal_connections(app_module):
    source = Path(app_module.__file__).read_text()
    body = source.split("def addTab", 1)[1].split("\n    def ", 1)[0]
    return dict(re.findall(r'v\.connect\(\s*"([a-z_-]+)",\s*(?:self\.)?([A-Za-z_.]+)', body))


def test_terminal_signals_are_wired_at_creation(app_module):
    """A handler that exists but is never connected stays invisible until someone tries it."""
    connections = _terminal_signal_connections(app_module)

    assert connections.get("scroll-event") == "on_terminal_scroll"
    assert connections.get("increase-font-size") == "terminal_zoom_in"
    assert connections.get("decrease-font-size") == "terminal_zoom_out"
    # Pre-existing wiring, guarded here because this is the only place that checks it.
    assert connections.get("key_press_event") == "on_terminal_keypress"
    assert connections.get("button_press_event") == "on_terminal_click"
    assert connections.get("bell") == "on_terminal_bell"


def test_terminal_zoom_steps_and_resets(app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()

    assert wmain.terminal_zoom_in(terminal) > 1.0
    assert terminal.font_scale > 1.0
    wmain.terminal_zoom_out(terminal)
    assert terminal.font_scale == pytest.approx(1.0)

    wmain.terminal_zoom_in(terminal)
    assert wmain.terminal_zoom_reset(terminal) == 1.0
    assert terminal.font_scale == 1.0


def test_terminal_zoom_saturates_instead_of_running_away(app_module):
    """A held-down zoom key must not walk a scale VTE has stopped honouring."""
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()

    for _ in range(80):
        wmain.terminal_zoom_in(terminal)
    assert terminal.font_scale == shortcuts.FONT_SCALE_MAX

    for _ in range(120):
        wmain.terminal_zoom_out(terminal)
    assert terminal.font_scale == shortcuts.FONT_SCALE_MIN


def test_terminal_zoom_is_per_terminal_not_global(app_module):
    """set_font_scale is a widget property; a wide log must not shrink the next tab."""
    wmain = object.__new__(app_module.Wmain)
    zoomed, untouched = ClipboardTerminal(), ClipboardTerminal()

    wmain.terminal_zoom_in(zoomed)

    assert zoomed.font_scale > 1.0
    assert untouched.font_scale == 1.0


def test_ctrl_scroll_zooms_and_swallows_the_event(app_module):
    """Returning False as well would scroll the buffer while zooming it."""
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    direction = app_module.Gdk.ScrollDirection

    assert wmain.on_terminal_scroll(terminal, ScrollEvent(direction.UP)) is True
    assert terminal.font_scale > 1.0
    assert wmain.on_terminal_scroll(terminal, ScrollEvent(direction.DOWN)) is True
    assert terminal.font_scale == pytest.approx(1.0)


def test_plain_scroll_is_left_to_vte(app_module):
    """Without Ctrl the wheel belongs to the scrollback, untouched."""
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    direction = app_module.Gdk.ScrollDirection

    handled = wmain.on_terminal_scroll(terminal, ScrollEvent(direction.UP, ctrl=False))

    assert handled is False
    assert terminal.font_scale == 1.0


@pytest.mark.parametrize(
    ("dy", "grows"),
    [(-1.0, True), (1.0, False)],
)
def test_ctrl_smooth_scroll_zooms_by_delta_sign(app_module, dy, grows):
    """Smooth scroll reports upward movement as a negative delta."""
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    event = ScrollEvent(app_module.Gdk.ScrollDirection.SMOOTH, deltas=(0.0, dy))

    assert wmain.on_terminal_scroll(terminal, event) is True
    assert (terminal.font_scale > 1.0) is grows


def test_ctrl_smooth_scroll_without_usable_deltas_is_ignored(app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    direction = app_module.Gdk.ScrollDirection

    assert wmain.on_terminal_scroll(terminal, ScrollEvent(direction.SMOOTH)) is False
    assert (
        wmain.on_terminal_scroll(terminal, ScrollEvent(direction.SMOOTH, deltas=(0.0, 0.0)))
        is False
    )
    assert terminal.font_scale == 1.0


def test_sideways_ctrl_scroll_does_not_zoom(app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()

    handled = wmain.on_terminal_scroll(terminal, ScrollEvent(app_module.Gdk.ScrollDirection.LEFT))

    assert handled is False
    assert terminal.font_scale == 1.0


def test_zoom_commands_are_configurable_shortcuts(app_module):
    """Zoom rides the [shortcuts] table so its keys can be rebound like any other."""
    defaults = {command: key for command, _token, key in app_module.SHORTCUT_DEFAULTS}

    assert defaults["zoom_in"] == "CTRL+EQUAL"
    assert defaults["zoom_out"] == "CTRL+MINUS"
    assert defaults["zoom_reset"] == "CTRL+0"
    for command in ("zoom_in", "zoom_out", "zoom_reset"):
        assert command in app_module.TERMINAL_ACTIONS


def _context_menu_actions(app_module):
    source = Path(app_module.__file__).read_text()
    body = source.split("def createMenu", 1)[1].split("\n    def ", 1)[0]
    return set(re.findall(r'"app\.([a-z-]+)"', body))


def test_terminal_context_menu_offers_the_clipboard_actions(app_module):
    """Right-click is where paste is actually reached from, so it carries the same set."""
    actions = _context_menu_actions(app_module)

    assert {
        "copy",
        "paste",
        "paste-single-line",
        "copy-paste",
        "select-all",
        "copy-all",
    } <= actions


def _menu_item_assignments(app_module: types.ModuleType) -> dict[tuple[str, str], list[ast.Assign]]:
    """Each `self.<menu>.<item> = ...` in `createMenu`, by menu and item, in source order."""
    tree = ast.parse(inspect.getsource(app_module))
    wmain = next(
        node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Wmain"
    )
    create = next(
        node
        for node in wmain.body
        if isinstance(node, ast.FunctionDef) and node.name == "createMenu"
    )
    found: dict[tuple[str, str], list[ast.Assign]] = {}
    for node in ast.walk(create):
        if not isinstance(node, ast.Assign):
            continue
        for target in node.targets:
            if (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Attribute)
                and isinstance(target.value.value, ast.Name)
                and target.value.value.id == "self"
            ):
                found.setdefault((target.value.attr, target.attr), []).append(node)
    return found


def _label(assignment: ast.Assign) -> str | None:
    """The text of the `label=_("...")` an item is made with, if it is made with one."""
    call = assignment.value
    if not isinstance(call, ast.Call):
        return None
    for keyword in call.keywords:
        text = keyword.value
        if (
            keyword.arg == "label"
            and isinstance(text, ast.Call)
            and text.args
            and isinstance(text.args[0], ast.Constant)
        ):
            return str(text.args[0].value)
    return None


def test_every_item_createmenu_makes_has_an_attribute_of_its_own(
    app_module: types.ModuleType,
) -> None:
    """createMenu keeps each item of its menus as an attribute of the menu. Save buffer to
    file once took Select all's, so that `mnuSelect` named Save buffer to file and nothing
    named Select all (#549)."""
    assigned = _menu_item_assignments(app_module)

    assert {item: len(nodes) for item, nodes in assigned.items() if len(nodes) > 1} == {}
    assert _label(assigned["popupMenu", "mnuSelect"][0]) == "Select all"
    assert _label(assigned["popupMenu", "mnuSaveBuffer"][0]) == "Save buffer to file"


def test_the_tree_menu_offers_the_folder_commands(app_module):
    """Right-click on the tree is where folders are managed from."""
    source = Path(app_module.__file__).read_text()
    body = source.split("self.popupMenuFolder = Gtk.Menu()", 1)[1]
    body = body.split("self.popupMenuTab = Gtk.Menu()", 1)[0]

    assert {"new-folder", "rename-folder", "sort-folder"} <= set(
        re.findall(r'"app\.([a-z-]+)"', body)
    )


def test_right_click_paste_goes_through_the_policy(monkeypatch, app_module):
    """PASTE_ON_RIGHT_CLICK used to call paste_clipboard() and bypass every rule."""
    monkeypatch.setattr(app_module.conf, "PASTE_ON_RIGHT_CLICK", 1)
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_LINES", 0)
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_BYTES", 0)
    wmain = object.__new__(app_module.Wmain)
    split = types.SimpleNamespace(set_sensitive=lambda _v: None, set_visible=lambda _v: None)
    wmain.popupMenu = types.SimpleNamespace(mnuSplitH=split, mnuSplitV=split)
    terminal = ClipboardTerminal()
    terminal.get_parent = NotebookAncestor
    _clipboard(monkeypatch, app_module, "echo hi\n")

    wmain.on_terminal_click(terminal, _right_click_event(app_module))

    assert terminal.pasted_text == ["echo hi"]
    assert terminal.pasted == 0


def _right_click_event(app_module, state=0):
    """A button-3 press. `get_state()` returns the mask itself, as it does on the
    Gdk.EventButton a real handler receives -- unlike Gdk.Event, whose returns a tuple."""
    return types.SimpleNamespace(
        type=app_module.Gdk.EventType.BUTTON_PRESS,
        button=3,
        x=0,
        y=0,
        time=0,
        get_state=lambda: state,
    )


@pytest.mark.parametrize(
    ("paste_on_right_click", "ctrl", "opens_menu"),
    [(1, False, False), (1, True, True), (0, False, True), (0, True, True)],
)
def test_ctrl_right_click_opens_the_menu_even_while_right_click_pastes(
    monkeypatch, app_module, paste_on_right_click, ctrl, opens_menu
):
    """Right-click pastes by default, and nothing else opened the terminal's menu, so it
    could not be reached at all while the guide sent readers to it (#171)."""
    monkeypatch.setattr(app_module.conf, "PASTE_ON_RIGHT_CLICK", paste_on_right_click)
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_LINES", 0)
    monkeypatch.setattr(app_module.conf, "PASTE_CONFIRM_BYTES", 0)
    popped = []
    sensitive = types.SimpleNamespace(set_sensitive=lambda _v: None, set_visible=lambda _v: None)
    wmain = object.__new__(app_module.Wmain)
    wmain.popupMenu = types.SimpleNamespace(
        mnuCopy=sensitive,
        mnuSplitH=sensitive,
        mnuSplitV=sensitive,
        popup=lambda *args: popped.append(args),
        emit=lambda *_args: None,
    )
    terminal = ClipboardTerminal()
    terminal.get_parent = NotebookAncestor
    _clipboard(monkeypatch, app_module, "echo hi\n")
    state = app_module.Gdk.ModifierType.CONTROL_MASK if ctrl else 0

    assert wmain.on_terminal_click(terminal, _right_click_event(app_module, state)) is True

    assert bool(popped) is opens_menu
    assert terminal.pasted_text == ([] if opens_menu else ["echo hi"])


class BellTabLabel:
    def __init__(self, text="agy"):
        self.attention = None
        self.text = text

    def set_attention(self, value):
        self.attention = value

    def get_text(self):
        return f"  {self.text}  "


class BellNotebook:
    def __init__(self, label, current=0, page_index=1):
        self.label = label
        self.current = current
        self.page_index = page_index

    def get_tab_label(self, _page):
        return self.label

    def get_current_page(self):
        return self.current

    def page_num(self, _page):
        return self.page_index


class BellWindow:
    def __init__(self, active=True, application=None):
        self.active = active
        self.urgency = False
        self.application = application

    def is_active(self):
        return self.active

    def set_urgency_hint(self, value):
        self.urgency = value

    def get_application(self):
        return self.application


class BellApplication:
    def __init__(self):
        self.sent = []

    def send_notification(self, ident, notification):
        self.sent.append((ident, notification))


def _bell_setup(app_module, monkeypatch, *, window_active=True, showing=False, application=None):
    monkeypatch.setattr(app_module.conf, "BELL_MARK_TAB", 1)
    monkeypatch.setattr(app_module.conf, "BELL_NOTIFY", 0)
    label = BellTabLabel()
    notebook = BellNotebook(label, current=1 if showing else 0, page_index=1)
    page = types.SimpleNamespace(get_parent=lambda: notebook)
    terminal = types.SimpleNamespace(get_parent=lambda: page)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = BellWindow(active=window_active, application=application)
    return wmain, terminal, label, page


def test_bell_marks_a_background_tab(app_module, monkeypatch):
    wmain, terminal, label, _page = _bell_setup(app_module, monkeypatch, showing=False)

    wmain.on_terminal_bell(terminal)

    assert label.attention is True


def test_bell_leaves_the_tab_the_user_is_watching_alone(app_module, monkeypatch):
    wmain, terminal, label, _page = _bell_setup(
        app_module, monkeypatch, window_active=True, showing=True
    )

    wmain.on_terminal_bell(terminal)

    assert label.attention is None


def test_bell_marks_the_visible_tab_when_the_window_is_not_active(app_module, monkeypatch):
    wmain, terminal, label, _page = _bell_setup(
        app_module, monkeypatch, window_active=False, showing=True
    )

    wmain.on_terminal_bell(terminal)

    assert label.attention is True
    assert wmain.wMain.urgency is True


def test_bell_does_not_raise_the_urgency_hint_while_the_window_is_active(app_module, monkeypatch):
    wmain, terminal, _label, _page = _bell_setup(app_module, monkeypatch, window_active=True)

    wmain.on_terminal_bell(terminal)

    assert wmain.wMain.urgency is False


def test_bell_respects_the_mark_tab_preference(app_module, monkeypatch):
    wmain, terminal, label, _page = _bell_setup(app_module, monkeypatch)
    monkeypatch.setattr(app_module.conf, "BELL_MARK_TAB", 0)

    wmain.on_terminal_bell(terminal)

    assert label.attention is None


def test_bell_notifies_only_when_enabled_and_the_window_is_inactive(app_module, monkeypatch):
    application = BellApplication()

    wmain, terminal, _label, _page = _bell_setup(
        app_module, monkeypatch, window_active=False, application=application
    )
    wmain.on_terminal_bell(terminal)
    assert application.sent == []  # preference off

    monkeypatch.setattr(app_module.conf, "BELL_NOTIFY", 1)
    wmain.on_terminal_bell(terminal)
    assert len(application.sent) == 1
    assert application.sent[0][0] == "gcm-bell"

    # window back in front: nothing to notify about
    wmain.wMain.active = True
    wmain.on_terminal_bell(terminal)
    assert len(application.sent) == 1


def test_focusing_a_tab_clears_its_attention_mark(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "UPDATE_TITLE", 0)
    wmain, _terminal, label, page = _bell_setup(app_module, monkeypatch)
    label.attention = True

    # notebook switch-page delivers the page widget as `tab`
    wmain.on_tab_focus(object(), page)

    assert label.attention is False


def test_window_becoming_active_clears_the_urgency_hint(app_module):
    wmain = object.__new__(app_module.Wmain)
    window = BellWindow(active=True)
    window.urgency = True

    wmain.on_window_active_changed(window, None)

    assert window.urgency is False


# -- marking a tab when its output stops or its session ends (#208) ------------------


class QuietClock:
    """time.monotonic and GLib.timeout_add for app_module, driven by the test."""

    def __init__(self):
        self.now = 100.0
        self.timers: list = []

    def monotonic(self):
        return self.now

    def timeout_add(self, interval, callback, *args):
        self.timers.append((interval, callback, args))
        return len(self.timers)


def _quiet_setup(app_module, monkeypatch, *, window_active=True, showing=False, seconds=5):
    wmain, terminal, label, page = _bell_setup(
        app_module, monkeypatch, window_active=window_active, showing=showing
    )
    monkeypatch.setattr(app_module.conf, "QUIET_MARK_SECONDS", seconds)
    monkeypatch.setattr(app_module.conf, "ENDED_MARK_TAB", 1)
    clock = QuietClock()
    monkeypatch.setattr(app_module.time, "monotonic", clock.monotonic)
    monkeypatch.setattr(app_module.GLib, "timeout_add", clock.timeout_add)
    page.get_children = lambda: [terminal]
    return wmain, terminal, label, page, clock


def _output(wmain, terminal, clock, seconds, step=0.2):
    """Screen updates every `step` seconds for `seconds`, the way a spinner draws."""
    end = clock.now + seconds
    while clock.now <= end:
        wmain.on_terminal_contents_changed(terminal)
        clock.now += step
    clock.now -= step  # back to the last update


def _poll(clock, wmain, terminal, after):
    """Run the tab's quiet timer `after` seconds from now, as GLib would."""
    clock.now += after
    return wmain.check_quiet(terminal)


def test_output_that_stops_out_of_sight_marks_the_tab(app_module, monkeypatch):
    wmain, terminal, label, _page, clock = _quiet_setup(app_module, monkeypatch)
    _output(wmain, terminal, clock, 3)

    assert [interval for interval, _cb, _args in clock.timers] == [app_module.QUIET_POLL_MS]
    assert _poll(clock, wmain, terminal, 4.9) is True
    assert label.attention is None
    assert _poll(clock, wmain, terminal, 0.1) is False  # marked, and the timer ends
    assert label.attention is True
    assert terminal.quiet_timer is None


def test_the_quiet_timer_is_started_once_per_run(app_module, monkeypatch):
    """contents-changed fires on every redraw; a timer per redraw would pile up."""
    wmain, terminal, _label, _page, clock = _quiet_setup(app_module, monkeypatch)
    _output(wmain, terminal, clock, 3)

    assert len(clock.timers) == 1


def test_output_while_the_tab_is_watched_never_marks_it(app_module, monkeypatch):
    wmain, terminal, label, _page, clock = _quiet_setup(
        app_module, monkeypatch, window_active=True, showing=True
    )
    _output(wmain, terminal, clock, 3)

    assert clock.timers == []
    assert label.attention is None


def test_the_visible_tab_is_out_of_sight_while_gcm_is_not_the_active_window(
    app_module, monkeypatch
):
    wmain, terminal, label, _page, clock = _quiet_setup(
        app_module, monkeypatch, window_active=False, showing=True
    )
    _output(wmain, terminal, clock, 3)
    _poll(clock, wmain, terminal, 5)

    assert label.attention is True
    assert wmain.wMain.urgency is True


def test_a_single_burst_out_of_sight_does_not_mark_the_tab(app_module, monkeypatch):
    """One line of a log is not work finishing."""
    wmain, terminal, label, _page, clock = _quiet_setup(app_module, monkeypatch)
    wmain.on_terminal_contents_changed(terminal)

    assert _poll(clock, wmain, terminal, 5) is False
    assert label.attention is None


def test_quiet_marking_can_be_turned_off(app_module, monkeypatch):
    wmain, terminal, label, _page, clock = _quiet_setup(app_module, monkeypatch, seconds=0)
    _output(wmain, terminal, clock, 3)

    assert clock.timers == []
    assert label.attention is None


def test_turning_quiet_marking_off_ends_a_waiting_timer(app_module, monkeypatch):
    wmain, terminal, label, _page, clock = _quiet_setup(app_module, monkeypatch)
    _output(wmain, terminal, clock, 3)
    monkeypatch.setattr(app_module.conf, "QUIET_MARK_SECONDS", 0)

    assert _poll(clock, wmain, terminal, 60) is False
    assert label.attention is None


def test_a_changed_quiet_period_applies_to_a_tab_already_waiting(app_module, monkeypatch):
    """Preferences reach consoles already open: the timer reads conf each time."""
    wmain, terminal, label, _page, clock = _quiet_setup(app_module, monkeypatch)
    _output(wmain, terminal, clock, 3)
    monkeypatch.setattr(app_module.conf, "QUIET_MARK_SECONDS", 2)

    _poll(clock, wmain, terminal, 2)

    assert label.attention is True


def test_looking_at_the_tab_settles_what_it_was_doing_out_of_sight(app_module, monkeypatch):
    wmain, terminal, label, page, clock = _quiet_setup(app_module, monkeypatch)
    monkeypatch.setattr(app_module.conf, "UPDATE_TITLE", 0)
    _output(wmain, terminal, clock, 3)

    wmain.on_tab_focus(object(), page)  # looked, then switched away again

    assert _poll(clock, wmain, terminal, 5) is False
    assert label.attention is False


def test_a_closed_tab_ends_its_quiet_timer(app_module, monkeypatch):
    wmain, terminal, label, _page, clock = _quiet_setup(app_module, monkeypatch)
    _output(wmain, terminal, clock, 3)
    terminal.get_parent = lambda: None  # close_tab destroyed the page around it

    # At the next poll, not once the quiet period is up, when it would have ended anyway.
    assert _poll(clock, wmain, terminal, 0.5) is False
    assert terminal.quiet_timer is None
    assert label.attention is None


class EndedTab:
    """The tab label on_terminal_child_exited reports to, keeping each status it is given."""

    def __init__(self):
        self.statuses: list = []

    def mark_tab_as_closed(self, status=None):
        self.statuses.append(status)


def test_a_session_ending_out_of_sight_marks_the_tab(app_module, monkeypatch):
    wmain, terminal, label, _page, _clock = _quiet_setup(app_module, monkeypatch)
    tab = EndedTab()

    wmain.on_terminal_child_exited(terminal, tab, 0)

    assert tab.statuses == [0]
    assert label.attention is True


def test_a_session_ending_in_the_watched_tab_is_not_marked(app_module, monkeypatch):
    wmain, terminal, label, _page, _clock = _quiet_setup(
        app_module, monkeypatch, window_active=True, showing=True
    )

    wmain.on_terminal_child_exited(terminal, EndedTab(), 0)

    assert label.attention is None


def test_marking_a_session_that_ended_can_be_turned_off(app_module, monkeypatch):
    wmain, terminal, label, _page, _clock = _quiet_setup(app_module, monkeypatch)
    monkeypatch.setattr(app_module.conf, "ENDED_MARK_TAB", 0)

    wmain.on_terminal_child_exited(terminal, EndedTab(), 0)

    assert label.attention is None


def test_a_session_ending_settles_its_quiet_watch(app_module, monkeypatch):
    """The end is its own trigger; the output just before it must not mark again later."""
    wmain, terminal, label, _page, clock = _quiet_setup(app_module, monkeypatch)
    monkeypatch.setattr(app_module.conf, "ENDED_MARK_TAB", 0)
    _output(wmain, terminal, clock, 3)

    wmain.on_terminal_child_exited(terminal, EndedTab(), 0)

    assert _poll(clock, wmain, terminal, 5) is False
    assert label.attention is None


def test_every_trigger_can_raise_the_notification(app_module, monkeypatch):
    application = BellApplication()
    wmain, terminal, _label, _page, clock = _quiet_setup(
        app_module, monkeypatch, window_active=False
    )
    wmain.wMain.application = application
    monkeypatch.setattr(app_module.conf, "BELL_NOTIFY", 1)

    _output(wmain, terminal, clock, 3)
    _poll(clock, wmain, terminal, 5)
    wmain.on_terminal_child_exited(terminal, EndedTab(), 0)

    assert [ident for ident, _n in application.sent] == ["gcm-bell", "gcm-bell"]


def test_contents_changed_is_wired_to_the_quiet_watch(app_module):
    source = Path(app_module.__file__).read_text()
    body = source.split("def addTab", 1)[1].split("\n    def ", 1)[0]

    connect = next(line for line in body.splitlines() if '"contents-changed"' in line)
    assert "on_terminal_contents_changed" in connect, connect


# Two local tabs; the second is current, so the first is out of sight in its pane whether
# or not the X server lets the window be active -- under Xvfb it was.
_QUIET_MARK_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk, Vte
from gnome_connection_manager import app

app.conf.QUIET_MARK_SECONDS = 1
app.conf.ENDED_MARK_TAB = 1
app.conf.AUTO_CLOSE_TAB = 0

def pump(until, what, limit=20):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        if until():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for " + what)

def text(v):
    return v.get_text_format(Vte.Format.TEXT) or ""

app.conf.CHECK_UPDATES = False
app.wMain = app.Wmain(application=None)
nb = app.wMain.nbConsole
host = app.Host("Work", "local", "", "", "", "", "local")
app.wMain.addTab(nb, host)
page_a = nb.get_nth_page(nb.get_n_pages() - 1)
app.wMain.addTab(nb, host)
page_b = nb.get_nth_page(nb.get_n_pages() - 1)
va, vb = page_a.get_children()[0], page_b.get_children()[0]
label_a, label_b = nb.get_tab_label(page_a), nb.get_tab_label(page_b)
assert nb.get_current_page() == nb.page_num(page_b)
pump(lambda: text(va).strip() and text(vb).strip(), "both prompts")
pump(lambda: getattr(va, "quiet_timer", None) is None, "the prompt's own output to settle")
app.wMain.clear_tab_attention(page_a)

# $((i*11)) so the echoed command line cannot satisfy the wait; only its output can.
app.vte_feed(va, "for i in 1 2 3 4 5 6; do echo tick$((i*11)); sleep 0.3; done\\r")
pump(lambda: "tick66" in text(va), "the last tick")
last_tick = time.monotonic()
assert not label_a.needs_attention, "marked while its output was still running"
pump(lambda: label_a.needs_attention, "the quiet tab to be marked", limit=10)
waited = time.monotonic() - last_tick
assert waited >= 1.0, "marked %.2fs after the last tick, inside the quiet period" % waited
assert label_a.get_style_context().has_class("attention")
assert va.quiet_timer is None, "the timer outlived the mark"

app.wMain.clear_tab_attention(page_a)
app.vte_feed(va, "exit\\r")
pump(lambda: not label_a.is_active, "the first session to end")
assert label_a.needs_attention, "a session ending out of sight was not marked"

# Close the second tab while it waits, with a quiet period it cannot reach in time.
nb.set_current_page(nb.page_num(page_a))
app.vte_feed(vb, "for i in 1 2 3 4 5 6 7 8; do echo tock$((i*11)); sleep 0.3; done\\r")
pump(lambda: "tock33" in text(vb), "the second tab's output")
assert vb.quiet_watch.waiting
app.conf.QUIET_MARK_SECONDS = 30
label_b.close_tab(None)
# VTE emits child-exited as close_tab destroys the terminal, which settles the watch.
assert not vb.quiet_watch.waiting, "closing the tab left its watch running"
assert vb.get_parent() is None, "check_quiet reads a closed tab as one with no parent"
pump(lambda: vb.quiet_timer is None, "a closed tab's timer to end", limit=5)
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_a_tab_out_of_sight_is_marked_when_its_output_stops_against_real_gtk():
    """Mutation tested: with contents-changed not connected the quiet tab is never
    marked, and with the session end not marking the tab, or not settling its watch,
    the assertion for each fails.

    Removing `check_quiet`'s closed-tab branch does not fail it: closing the tab
    settles the watch through child-exited first. The unit test covers that branch."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _QUIET_MARK_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "Traceback" not in result.stderr, result.stderr[-2000:]
    assert "OK" in result.stdout


# GCM paints the server tree's stripes itself, into model column 3, and walks only into
# expanded folders, so opening or closing one has to paint them again (#257).
_ROW_STRIPES_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk
from gnome_connection_manager import app

app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False

def pump(seconds=0.3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

app.wMain = w = app.Wmain(application=None)
for folder, names in (("A", ["a1", "a2", "a3"]), ("B", ["b1", "b2"])):
    app.groups[folder] = [app.Host(folder, name, "", "", "", "") for name in names]
w.updateTree()
pump()
tree, model = w.treeServers, w.treeModel

def visible_rows():
    rows = []
    def walk(row):
        while row:
            rows.append((model[row][0], model[row][3]))
            if model.iter_has_child(row) and tree.row_expanded(model.get_path(row)):
                walk(model.iter_children(row))
            row = model.iter_next(row)
    walk(model.get_iter_first())
    return rows

def assert_striped(after):
    rows = visible_rows()
    same = [(a[0], b[0]) for a, b in zip(rows, rows[1:]) if a[1] == b[1]]
    assert not same, "after %s, adjacent rows share a colour: %s" % (after, rows)

assert_striped("updateTree")
folder_a = model.get_path(model.get_iter_first())
tree.collapse_row(folder_a)
pump()
assert_striped("collapsing A")
# A's hosts still hold the colours they were painted with before A closed, which no
# longer fit below the folder after it.
tree.expand_row(folder_a, False)
pump()
assert_striped("expanding A")

# A theme change, as far as the tree can tell: its background is no longer white.
css = Gtk.CssProvider()
css.load_from_data(b"treeview.view { background-color: #305070; }")
Gtk.StyleContext.add_provider_for_screen(
    Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER
)
pump()
style = tree.get_style_context()
background = app.color_to_hex(style.get_property("background-color", Gtk.StateFlags.NORMAL))
assert background != "#ffffff", "the background did not change"
assert visible_rows()[0][1] == background, (background, visible_rows())
assert_striped("the background changing")
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real tree view",
)
def test_the_server_tree_stripes_follow_its_folders_and_theme_against_real_gtk():
    """Mutation tested: with any one of the tree's row-collapsed, row-expanded and
    style-updated signals left out of the glade file, its step fails."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _ROW_STRIPES_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "Traceback" not in result.stderr, result.stderr[-2000:]
    assert "OK" in result.stdout


@pytest.mark.parametrize(
    ("background", "stripe"),
    [
        ("#ffffff", "#f1f1f1"),
        ("#2d2d2d", "#1f1f1f"),
        ("#1d1d1d", "#0f0f0f"),  # read as #fff while it lost a digit
        ("#102030", "#021222"),  # #21222, which GTK cannot read
        ("#0e0e0e", "#000000"),  # every component reaches 14: darker still
        ("#0d0d0d", "#1b1b1b"),
        ("#002b36", "#0e3944"),
        ("#000000", "#0e0e0e"),  # #-e-e-e, and black once held at 0
    ],
)
def test_the_second_stripe_is_lighter_only_where_darker_cannot_be(app_module, background, stripe):
    """#259. Darker is what every tree got before, so a theme it worked for looks the same."""
    red, green, blue = (int(background[i : i + 2], 16) / 255 for i in (1, 3, 5))

    rgba = types.SimpleNamespace(red=red, green=green, blue=blue)

    assert app_module.stripe_color(rgba) == stripe


# A tree whose theme is too dark for darker stripes (#259). The colours GCM puts in column
# 3 must be ones GTK reads, and the tree must draw them.
_DARK_STRIPES_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import cairo, gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0")
from gi.repository import Gdk, Gtk
from gnome_connection_manager import app

app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False

def pump(seconds=0.3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

app.wMain = w = app.Wmain(application=None)
app.groups["A"] = [app.Host("A", name, "", "", "", "") for name in ("a1", "a2", "a3")]
w.updateTree()
w.wMain.resize(900, 700)  # room for every row: without it the tree was 71 pixels tall
w.wMain.show_all()
pump()
tree, model = w.treeServers, w.treeModel
css = Gtk.CssProvider()
Gtk.StyleContext.add_provider_for_screen(
    Gdk.Screen.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_USER
)

def rows():
    found = []
    def walk(row):
        while row:
            found.append(row)
            if model.iter_has_child(row) and tree.row_expanded(model.get_path(row)):
                walk(model.iter_children(row))
            row = model.iter_next(row)
    walk(model.get_iter_first())
    return found

def drawn():
    # Drawn into an image rather than read from the screen, where another test's window
    # may cover it. Beside the right edge, clear of any text.
    tree.get_selection().unselect_all()
    width, height = tree.get_allocated_width(), tree.get_allocated_height()
    surface = cairo.ImageSurface(cairo.FORMAT_RGB24, width, height)
    tree.draw(cairo.Context(surface))
    surface.flush()
    data, stride = surface.get_data(), surface.get_stride()
    colours = []
    for row in rows():
        area = tree.get_background_area(model.get_path(row), tree.get_column(0))
        _x, y = tree.convert_bin_window_to_widget_coords(area.x, area.y)
        at = (y + area.height // 2) * stride + (width - 4) * 4
        blue, green, red = data[at : at + 3]
        colours.append("#%02x%02x%02x" % (red, green, blue))
    return colours

for background, stripe in (("#000000", "#0e0e0e"), ("#102030", "#021222"), ("#1d1d1d", "#0f0f0f")):
    css.load_from_data(("treeview.view { background-color: %s; }" % background).encode())
    pump()
    painted = [model[row][3] for row in rows()]
    assert painted == [background, stripe] * 2, (background, painted)
    assert drawn() == painted, (background, drawn())
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real tree view",
)
def test_a_dark_server_tree_still_draws_its_stripes_against_real_gtk():
    """Before #259 a #102030 tree's second stripe was #21222, which GTK warned it did not
    know as it drew each row, and a black tree's was #-e-e-e."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _DARK_STRIPES_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "Traceback" not in result.stderr, result.stderr[-2000:]
    assert "Don't know color" not in result.stderr, result.stderr[-2000:]
    assert "OK" in result.stdout


class LogHost:
    def __init__(self, group="", name="web-01", user="", host="", port=""):
        self.group = group
        self.name = name
        self.user = user
        self.host = host
        self.port = port


def test_session_file_for_wrapper_supplies_the_configured_log_path(
    app_module, monkeypatch, tmp_path
):
    """The wrapper's whole job after #139: turn conf.LOG_PATH into an argument.

    Asserted directly rather than inferred from a path, because the failure mode is the
    wrapper passing a stale or default root and the log landing somewhere else.
    """
    seen: dict[str, object] = {}

    def fake(terminal, log_path, claim):
        seen.update(log_path=log_path, claim=claim)
        return "sentinel"

    monkeypatch.setattr(app_module.logpaths, "session_stem_for", fake)
    monkeypatch.setattr(app_module.conf, "LOG_PATH", str(tmp_path / "logs"))

    assert app_module.session_file_for(types.SimpleNamespace(), ".raw") == "sentinel.raw"
    # The claim is the file asked for, so the one reserving the number is the one written.
    assert seen == {"log_path": str(tmp_path / "logs"), "claim": ".raw"}


def test_session_file_for_lands_under_the_configured_root(app_module, monkeypatch, tmp_path):
    """End to end through the wrapper, with no logpaths function patched out."""
    monkeypatch.setattr(app_module.conf, "LOG_PATH", str(tmp_path))
    terminal = type("T", (), {"host": LogHost(group="prod", name="web-01", user="deploy")})()

    path = app_module.session_file_for(terminal, ".log")

    assert path is not None
    assert Path(path).is_relative_to(tmp_path)
    assert Path(path).parent == tmp_path / "prod" / "web-01"
    assert Path(path).name.startswith("deploy-")


class LoggingTerminal:
    """Terminal surface set_terminal_logger touches. Only what Vte.Terminal really has."""

    def __init__(self, host):
        self.host = host
        self.connected = []

    def get_cursor_position(self):
        return (0, 0)

    def connect(self, signal, handler):
        self.connected.append(signal)
        return 1

    def disconnect(self, handler_id):
        self.connected.append(("disconnect", handler_id))

    def get_parent(self):  # must never be reached: the label is not the identity
        raise AssertionError("set_terminal_logger walked to the tab label")


def test_set_terminal_logger_names_the_log_from_the_host_not_the_tab(
    tmp_path, app_module, monkeypatch
):
    """The tab label is presentation; walking to it at all is the bug (#49)."""
    monkeypatch.setattr(app_module.conf, "LOG_PATH", str(tmp_path))
    monkeypatch.setattr(app_module.time, "strftime", lambda fmt: "20260823")
    wmain = object.__new__(app_module.Wmain)
    terminal = LoggingTerminal(
        LogHost(group="Home Tech/PVE/PVE1", name="pve1", user="root", host="10.0.0.9", port=22)
    )

    wmain.set_terminal_logger(terminal)
    terminal.log.close()

    written = list(tmp_path.rglob("*.log"))
    assert len(written) == 1
    assert written[0] == (
        tmp_path / "Home Tech" / "PVE" / "PVE1" / "pve1" / "root-20260823-001.log"
    )
    assert "pve1 (root@10.0.0.9:22)" in written[0].read_text()


def test_set_terminal_logger_falls_back_when_the_connection_never_set_a_host(
    tmp_path, app_module, monkeypatch
):
    """addTab now assigns v.host up front, but set_terminal_logger is reachable from the
    logging toggle too, so it still has to cope with a terminal that never got one."""
    monkeypatch.setattr(app_module.conf, "LOG_PATH", str(tmp_path))
    monkeypatch.setattr(app_module.time, "strftime", lambda fmt: "20260823")
    wmain = object.__new__(app_module.Wmain)
    terminal = LoggingTerminal(None)
    del terminal.host

    wmain.set_terminal_logger(terminal)
    terminal.log.close()

    written = list(tmp_path.rglob("*.log"))
    assert len(written) == 1
    assert written[0] == tmp_path / "session" / "session-20260823-001.log"


def test_set_terminal_logger_refuses_a_log_outside_the_log_path(tmp_path, app_module, monkeypatch):
    """Nothing written, the handler it connected let go, and the refusal said aloud."""
    said = []
    monkeypatch.setattr(app_module.conf, "LOG_PATH", str(tmp_path / "logs"))
    monkeypatch.setattr(app_module.logpaths, "sanitize_log_name", lambda title: title)
    monkeypatch.setattr(app_module, "msgbox", lambda text, *a, **k: said.append(text))
    wmain = object.__new__(app_module.Wmain)
    terminal = LoggingTerminal(LogHost(name="../escaped"))

    assert wmain.set_terminal_logger(terminal) is False
    assert not hasattr(terminal, "log")
    assert not hasattr(terminal, "log_handler_id")
    assert ("disconnect", 1) in terminal.connected
    assert said and str(tmp_path / "logs") in said[0]
    assert not list(tmp_path.rglob("*.log"))


def test_the_refusal_to_log_outside_the_log_path_names_the_folder_and_not_the_host(
    tmp_path, app_module, monkeypatch, caplog
):
    """A Host carries the stored password, and CodeQL taints every attribute read off one,
    its name included. So the line says which folder and nothing of the host, as
    loadConfig's says a count (#598). The box says the folder too."""
    monkeypatch.setattr(app_module.conf, "LOG_PATH", str(tmp_path / "logs"))
    monkeypatch.setattr(app_module.logpaths, "sanitize_log_name", lambda title: title)
    monkeypatch.setattr(app_module, "msgbox", lambda text, *a, **k: None)
    wmain = object.__new__(app_module.Wmain)
    terminal = LoggingTerminal(LogHost(name="../secret-host"))

    with caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
        assert wmain.set_terminal_logger(terminal) is False

    assert not hasattr(terminal, "log_handler_id")
    [record] = caplog.records
    assert str(tmp_path / "logs") in record.getMessage()
    assert "secret-host" not in caplog.text


# -- a session's files share one number (#200) ------------------------------


def logging_folder(tmp_path, app_module, monkeypatch, earlier=None):
    """1. Projects/pyproject-template as it was found, with `earlier` left by a session
    before this one."""
    monkeypatch.setattr(app_module.conf, "LOG_PATH", str(tmp_path))
    monkeypatch.setattr(app_module.time, "strftime", lambda fmt: "20260925")
    folder = tmp_path / "1. Projects" / "pyproject-template"
    folder.mkdir(parents=True)
    if earlier:
        (folder / f"session-20260925-001{earlier}").write_text("an earlier session\n")
    return folder, LoggingTerminal(LogHost(group="1. Projects", name="pyproject-template"))


def test_a_recording_takes_the_number_its_text_log_took(tmp_path, app_module, monkeypatch):
    """What was found: a session that was not recorded, then one that was, gave
    002.log beside 001.raw. The log opens with the tab and chose first; the recording
    opens at spawn and chose again, among .raw files only."""
    folder, terminal = logging_folder(tmp_path, app_module, monkeypatch, earlier=".log")
    wmain = object.__new__(app_module.Wmain)

    wmain.set_terminal_logger(terminal)
    terminal.log.close()

    assert Path(terminal.log.name) == folder / "session-20260925-002.log"
    assert app_module.session_file_for(terminal, ".raw") == str(folder / "session-20260925-002.raw")


def test_a_log_switched_on_mid_session_takes_the_recordings_number(
    tmp_path, app_module, monkeypatch
):
    """The other order: recording from the spawn, logging switched on from the menu later,
    after a day that began with a recording only. That gave 001.log beside 002.raw."""
    folder, terminal = logging_folder(tmp_path, app_module, monkeypatch, earlier=".raw")
    wmain = object.__new__(app_module.Wmain)
    raw = app_module.session_file_for(terminal, ".raw")
    Path(raw).write_bytes(b"what the relay wrote")

    wmain.set_terminal_logger(terminal)
    terminal.log.close()

    assert raw == str(folder / "session-20260925-002.raw")
    assert Path(terminal.log.name) == folder / "session-20260925-002.log"


def test_a_reconnect_keeps_the_tabs_number_and_a_new_tab_takes_the_next(
    tmp_path, app_module, monkeypatch
):
    """vte_run asks again on every spawn. Numbering afresh split one tab's recording
    across files while its log carried on in one; a number shared beyond the tab would
    put two sessions in one file."""
    folder, terminal = logging_folder(tmp_path, app_module, monkeypatch)
    first = app_module.session_file_for(terminal, ".raw")
    Path(first).write_bytes(b"first connection")

    assert app_module.session_file_for(terminal, ".raw") == first
    other = LoggingTerminal(terminal.host)
    assert app_module.session_file_for(other, ".raw") == str(folder / "session-20260925-002.raw")


# -- the number is reserved as it is chosen (#202) ------------------------------


def test_two_tabs_for_one_host_opened_together_take_two_numbers(tmp_path, app_module, monkeypatch):
    """Nothing written between the two, as when the relay has not started yet: it creates
    a recording about 35 ms after the spawn, and both tabs recorded into one 001.raw."""
    folder, first = logging_folder(tmp_path, app_module, monkeypatch)
    second = LoggingTerminal(first.host)

    paths = [app_module.session_file_for(t, ".raw") for t in (first, second)]

    assert paths == [
        str(folder / "session-20260925-001.raw"),
        str(folder / "session-20260925-002.raw"),
    ]


def test_a_new_log_is_not_mistaken_for_an_earlier_one(tmp_path, app_module, monkeypatch):
    """Choosing the number creates the log, empty. Read as an existing file, every new
    session announced it was appending to an earlier one and wrote its end marker."""
    said = []
    monkeypatch.setattr(app_module, "msgbox", lambda text, *a, **k: said.append(text))
    folder, terminal = logging_folder(tmp_path, app_module, monkeypatch)
    wmain = object.__new__(app_module.Wmain)

    wmain.set_terminal_logger(terminal)
    terminal.log.close()

    assert said == []
    assert (folder / "session-20260925-001.log").read_text().startswith("Session '")


def test_appending_to_an_earlier_log_is_still_announced(tmp_path, app_module, monkeypatch):
    """The last number is reused once all 999 are taken, and that log has a session in it."""
    said = []
    monkeypatch.setattr(app_module, "msgbox", lambda text, *a, **k: said.append(text))
    folder, terminal = logging_folder(tmp_path, app_module, monkeypatch)
    last = folder / "session-20260925-999.log"
    last.write_text("the 999th session\n")
    monkeypatch.setattr(
        app_module.logpaths, "next_session_stem", lambda prefix, claim: str(last)[:-4]
    )
    wmain = object.__new__(app_module.Wmain)

    wmain.set_terminal_logger(terminal)
    terminal.log.close()

    assert len(said) == 1 and str(last) in said[0]
    text = last.read_text()
    assert text.startswith("the 999th session\n\n\n=====")
    assert "Session '" in text.split("=====")[-1]


def test_the_last_number_without_a_log_of_its_own_opens_one_quietly(
    tmp_path, app_module, monkeypatch
):
    """Reused once all 999 are taken, the number may have a recording and no log. Its log
    is new, not an earlier one -- and not one that cannot be opened, which is what
    reading the size of a file that is not there would have made of it."""
    said = []
    monkeypatch.setattr(app_module, "msgbox", lambda text, *a, **k: said.append(text))
    folder, terminal = logging_folder(tmp_path, app_module, monkeypatch)
    (folder / "session-20260925-999.raw").write_bytes(b"a recording, and no log")
    monkeypatch.setattr(
        app_module.logpaths, "next_session_stem", lambda prefix, claim: f"{prefix}-999"
    )
    wmain = object.__new__(app_module.Wmain)

    assert wmain.set_terminal_logger(terminal) is True
    terminal.log.close()

    assert said == []
    assert (folder / "session-20260925-999.log").read_text().startswith("Session '")


def test_addtab_sets_the_host_before_it_starts_logging(app_module):
    """set_terminal_logger reads terminal.host to build the log path, so assigning
    v.host after the call sent every text log to <logs>/session/session-*.log --
    a real ssh session to a grouped host logged under the fallback name."""
    source = Path(app_module.__file__).read_text()
    body = source.split("def addTab", 1)[1].split("\n    def ", 1)[0]

    assert "v.host = host" in body
    assert body.index("v.host = host") < body.index("set_terminal_logger(v")


# addTab needs a real Gtk/Vte to run at all, so the ordering above is only half the
# story: it proves the statements are in the right order, not that a session actually
# lands in its host's directory. Drive the real thing in a subprocess and look at where
# the file came out. HOME is redirected so this can never touch a real ~/.gcm.
_ADDTAB_LOG_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from pathlib import Path
from gnome_connection_manager import app

logs = tempfile.mkdtemp()
app.conf.LOG_PATH = logs

app.conf.CHECK_UPDATES = False
app.wMain = app.Wmain(application=None)
# No host address, so this opens a local shell rather than reaching for the network.
# The group, name and user are what the log path is built from either way.
host = app.Host("Work/Projects", "uss3-linux-bastion", "", "", "admed")
host.log = True

app.wMain.addTab(app.wMain.nbConsole, host)
deadline = time.monotonic() + 3
while time.monotonic() < deadline:
    Gtk.main_iteration_do(False); time.sleep(0.005)

found = sorted(str(p.relative_to(logs)) for p in Path(logs).rglob("*.log"))
expected = ["Work/Projects/uss3-linux-bastion/admed-%s-001.log" % time.strftime("%Y%m%d")]
assert found == expected, "log landed at %r, expected %r" % (found, expected)
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_addtab_logs_into_the_host_directory_against_real_gtk():
    """The regression #111 actually produced: every session logged to <logs>/session/.

    Mutation tested -- with v.host assigned after set_terminal_logger this reports
    session/session-<date>-001.log, which is exactly what was found in the wild.
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _ADDTAB_LOG_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=90,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


# The same, for #200: a session that was not recorded, then one that was, gave 002.log
# beside 001.raw. The unit tests above stand in for the two call sites; this drives the
# real ones -- addTab opening the log, vte_run starting the relay that writes the
# recording, and vte_run again for a reconnect, as Reopen and Ctrl+N do.
_ADDTAB_RECORDING_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from pathlib import Path
from gnome_connection_manager import app

logs = Path(tempfile.mkdtemp())
app.conf.LOG_PATH = str(logs)
app.conf.RAW_SESSION_LOG = True
stem = "admed-" + time.strftime("%Y%m%d")
folder = logs / "Work" / "bastion"
folder.mkdir(parents=True)
(folder / (stem + "-001.log")).write_text("an earlier session, not recorded")

def pump(until, what):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        if until():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for " + what)

app.conf.CHECK_UPDATES = False
app.wMain = app.Wmain(application=None)
host = app.Host("Work", "bastion", "", "", "admed")
host.log = True
app.wMain.addTab(app.wMain.nbConsole, host)
nb = app.wMain.nbConsole
v = nb.get_nth_page(nb.get_n_pages() - 1).get_children()[0]
raw, log = Path(v.raw_path), folder / (stem + "-002.log")
timing = Path(app.timing_path_for(v.raw_path))

def accounted():
    counts = [int(line.split()[1]) for line in timing.read_text().splitlines() if line]
    return sum(counts) == raw.stat().st_size

def check_files(when):
    found = sorted(p.name for p in folder.iterdir())
    names = ("-001.log", "-002.log", "-002.raw", "-002.timing")
    expected = sorted(stem + suffix for suffix in names)
    assert found == expected, "%s: found %r, expected %r" % (when, found, expected)

exited = []
v.connect("child-exited", lambda *_: exited.append(True))
# $((6*7)) so the echoed command line cannot satisfy the wait; only its output can.
pump(lambda: raw.exists() and raw.stat().st_size > 0, "the relay to start recording")
app.vte_feed(v, "echo FIRST_$((6*7))\\r")
pump(lambda: b"FIRST_42" in raw.read_bytes(), "the first session's output")
check_files("once the session was recording")
app.vte_feed(v, "exit\\r")
pump(lambda: exited, "the first session to end")
recorded = raw.stat().st_size

app.vte_run(v, app.SHELL)
assert v.raw_path == str(raw), "the reconnect moved the recording to %s" % v.raw_path
pump(lambda: raw.stat().st_size > recorded, "the reconnected session")
app.vte_feed(v, "echo SECOND_$((6*7))\\r")
pump(lambda: b"SECOND_42" in raw.read_bytes() and accounted(), "the second session's output")
pump(lambda: v.log.flush() or "SECOND_42" in log.read_text(), "the text log to catch up")

check_files("after the reconnect")
data = raw.read_bytes()
assert data.index(b"FIRST_42") < data.index(b"SECOND_42"), "the recording lost a session"
text = log.read_text()
assert text.index("FIRST_42") < text.index("SECOND_42"), "the text log lost a session"
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_a_tabs_files_share_one_number_across_a_reconnect_against_real_gtk():
    """Mutation tested: with the recording numbered on its own again this reports
    002.log beside 001.raw, the listing #200 was filed from."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _ADDTAB_RECORDING_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


# #202: two tabs for one host, opened before either relay had created its recording,
# both chose 001 and recorded into one file. Opened the way the command line opens them.
_CLI_TWICE_RECORDING_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from pathlib import Path
from gnome_connection_manager import app

logs = Path(tempfile.mkdtemp())
app.conf.LOG_PATH = str(logs)
app.conf.RAW_SESSION_LOG = True
stem = "admed-" + time.strftime("%Y%m%d")
folder = logs / "Work" / "bastion"

def pump(until, what):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        if until():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for " + what)

app.conf.CHECK_UPDATES = False
app.wMain = app.Wmain(application=None)
host = app.Host("Work", "bastion", "", "", "admed")
host.log = False  # the log would reserve the number itself, before the spawn
app.groups["Work"] = [host]
nb = app.wMain.nbConsole
before = nb.get_n_pages()
# What `gnome-connection-manager Work/bastion Work/bastion` does once the window is up.
app.wMain.open_cli_targets(["Work/bastion", "Work/bastion"])
tabs = [nb.get_nth_page(i).get_children()[0] for i in range(before, nb.get_n_pages())]
assert len(tabs) == 2, "opened %d tabs" % len(tabs)
raws = [Path(t.raw_path) for t in tabs]
# Each terminal's own prompt, not the files: two tabs sharing one recording fill it as
# soon as either relay starts. And nothing is typed before then, because the relay's
# tty.setraw flushes input that arrived ahead of it.
pump(lambda: all(t.get_cursor_position()[0] > 0 for t in tabs), "both prompts")
pump(lambda: all(r.exists() and r.stat().st_size for r in raws), "both recordings")

found = sorted(p.name for p in folder.iterdir())
names = ("-001.raw", "-001.timing", "-002.raw", "-002.timing")
expected = sorted(stem + suffix for suffix in names)
assert found == expected, "found %r, expected %r" % (found, expected)
# $((6*7)) so the echoed command line cannot satisfy the wait; only its output can.
for n, t in enumerate(tabs):
    app.vte_feed(t, "echo TAB%d_$((6*7))\\r" % n)
pump(lambda: all(b"TAB%d_42" % n in r.read_bytes() for n, r in enumerate(raws)), "each tab")
for n, raw in enumerate(raws):
    assert b"TAB%d_42" % (1 - n) not in raw.read_bytes(), raw.name + " holds the other tab"
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_two_tabs_opened_together_record_apart_against_real_gtk():
    """Mutation tested: run against the code before the reservation, five times out of
    five it finds one 001.raw and 001.timing for the two tabs, what #202 was filed from."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _CLI_TWICE_RECORDING_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


def _clone_blocks(app_module):
    source = Path(app_module.__file__).read_text()
    return [
        source[m : m + 400]
        for m in (i for i in range(len(source)) if source.startswith("host = term.host.clone()", i))
    ]


def test_cloning_a_console_keeps_the_host_name(app_module):
    """Clone used to write the tab label into host.name, which then reached the logs."""
    blocks = _clone_blocks(app_module)

    assert len(blocks) == 2, f"expected both clone paths, found {len(blocks)}"
    for block in blocks:
        assert "host.name = tab.get_text()" not in block


class PlainTabLabel:
    """A tab label that is not a NotebookTabLabel, as the glade placeholders are."""

    def get_text(self):
        return "page 1"


def test_clearing_attention_tolerates_a_plain_tab_label(app_module, monkeypatch):
    """nbConsole ships placeholder pages whose labels are plain Gtk.Labels (#41)."""
    monkeypatch.setattr(app_module.conf, "UPDATE_TITLE", 0)
    notebook = BellNotebook(PlainTabLabel())
    page = types.SimpleNamespace(get_parent=lambda: notebook)
    wmain = object.__new__(app_module.Wmain)

    wmain.clear_tab_attention(page)  # must not raise


def test_bell_tolerates_a_plain_tab_label(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "BELL_MARK_TAB", 1)
    monkeypatch.setattr(app_module.conf, "BELL_NOTIFY", 0)
    notebook = BellNotebook(PlainTabLabel())
    page = types.SimpleNamespace(get_parent=lambda: notebook)
    terminal = types.SimpleNamespace(get_parent=lambda: page)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = BellWindow(active=False)

    wmain.on_terminal_bell(terminal)  # must not raise

    assert wmain.wMain.urgency is False


def test_tab_focus_still_updates_the_title_after_a_plain_label(app_module, monkeypatch):
    """The crash aborted on_tab_focus before it reached the title update."""
    monkeypatch.setattr(app_module.conf, "UPDATE_TITLE", 1)
    monkeypatch.setattr(app_module.conf, "APP_TITLE", "GCM")
    titles: list = []
    notebook = BellNotebook(PlainTabLabel())
    page = types.SimpleNamespace(get_parent=lambda: notebook)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = types.SimpleNamespace(set_title=titles.append)
    notebook.get_tab_label = lambda _p: PlainTabLabel()

    wmain.on_tab_focus(notebook, page)

    assert titles == ["GCM - page 1"]


def test_install_menubar_renders_the_model_into_the_layout(app_module, monkeypatch):
    """set_menubar() is inert for a plain GtkWindow, so the model must be rendered (#43)."""
    packed = {}

    class MenuBarStub:
        def __init__(self):
            self.children = []
            self.shown = False

        def get_children(self):
            return self.children

        def insert(self, item, position):
            self.children.insert(position, item)

        def show_all(self):
            self.shown = True

    class BoxStub:
        def pack_start(self, child, expand, fill, padding):
            packed["child"] = child

        def reorder_child(self, child, position):
            packed["position"] = position

    class MenuItemStubGtk:
        def __init__(self, label=None):
            self.label = label
            self.submenu = None

        def set_use_underline(self, value):
            pass

        def set_submenu(self, submenu):
            self.submenu = submenu

    menubar_widget = MenuBarStub()
    menubar_widget.children = [object(), object()]  # model items, Help last
    monkeypatch.setattr(
        app_module.Gtk,
        "MenuBar",
        types.SimpleNamespace(new_from_model=lambda model: menubar_widget),
        raising=False,
    )
    monkeypatch.setattr(app_module.Gtk, "MenuItem", MenuItemStubGtk, raising=False)
    monkeypatch.setattr(
        app_module.Gtk.Application,
        "get_default",
        lambda: types.SimpleNamespace(get_menubar=lambda: object()),
        raising=False,
    )

    wmain = object.__new__(app_module.Wmain)
    wmain.menuServers = object()
    wmain.get_widget = lambda name: BoxStub() if name == "mainBox" else None

    wmain.install_menubar()

    assert wmain.menubar is menubar_widget
    assert packed["child"] is menubar_widget
    assert packed["position"] == 0
    assert menubar_widget.shown is True
    # the host list is inserted before Help, which the model appends last
    hosts = menubar_widget.children[-2]
    assert isinstance(hosts, MenuItemStubGtk)
    assert hosts.submenu is wmain.menuServers


def test_install_menubar_is_inert_without_an_application(app_module, monkeypatch):
    monkeypatch.setattr(app_module.Gtk.Application, "get_default", lambda: None, raising=False)
    wmain = object.__new__(app_module.Wmain)
    wmain.menubar = None
    wmain.get_widget = lambda name: None

    wmain.install_menubar()

    assert wmain.menubar is None


def test_glade_no_longer_defines_a_menubar(app_module):
    """One menubar definition only; a second would silently shadow the model (#43)."""
    glade = Path(app_module.glade_dir) / "gnome-connection-manager.glade"
    assert "GtkMenuBar" not in glade.read_text()


def test_every_on_handler_is_connected(app_module):
    """An `on_*` method must be named in the glade file, whose handlers `connect_signals`
    connects by name, or be referenced in `src/`. Ten were left behind when the menus
    became application actions, and vulture skips every `on_*` name (#256). References
    are read from the syntax tree, so a comment does not count as one: the generator's
    `# -- Wmain.on_x {` markers hid two of the ten from a search of the text."""
    src = Path(app_module.__file__).resolve().parent
    glade = (Path(app_module.glade_dir) / "gnome-connection-manager.glade").read_text()
    named = set(re.findall(r'handler="(on_\w+)"', glade))
    defined: dict[str, str] = {}
    used: set[str] = set()
    for path in sorted(src.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name.startswith("on_"):
                    defined.setdefault(node.name, f"{path.name}:{node.lineno}")
            elif isinstance(node, ast.Attribute):
                used.add(node.attr)
            elif isinstance(node, ast.Name):
                used.add(node.id)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                used.add(node.value)
    unconnected = {name: where for name, where in defined.items() if name not in named | used}

    assert sorted(named - set(defined)) == [], "the glade file names a handler nothing defines"
    assert unconnected == {}


# The About dialog as Help -> About opens it. A GtkAboutDialog does not close itself on a
# response, so its Close button needs the response signal the glade file lost (#261).
_ABOUT_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk
from gnome_connection_manager import app

app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
app.wMain = w = app.Wmain(application=None)

def pump(seconds=0.3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

def about():
    w.on_acerca_de1_activate(None)
    pump()
    [dialog] = [window for window in Gtk.Window.list_toplevels()
                if Gtk.Buildable.get_name(window) == "wAbout" and window.get_visible()]
    return dialog

for way, close in (
    ("its Close button", lambda dialog: dialog.get_widget_for_response(
        Gtk.ResponseType.DELETE_EVENT).clicked()),
    ("Escape, which emits close", lambda dialog: dialog.emit("close")),
    ("the title bar's close button", lambda dialog: dialog.close()),
):
    dialog = about()
    close(dialog)
    pump()
    assert dialog not in Gtk.Window.list_toplevels(), "still open after " + way
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real dialog",
)
def test_the_about_dialog_closes_every_way_against_real_gtk():
    """Its Close button did nothing from df18e0a on, while Escape and the title bar's
    button closed it. Those destroy it twice now, from the response and from the delete
    event, which must be harmless."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _ABOUT_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "Traceback" not in result.stderr, result.stderr[-2000:]
    assert "CRITICAL" not in result.stderr, result.stderr[-2000:]
    assert "OK" in result.stdout


class StubLabel:
    def __init__(self):
        self.text = ""
        self.markup = None

    def set_text(self, text):
        self.text = text
        self.markup = None

    def get_text(self):
        return self.text

    def set_markup(self, markup):
        self.markup = markup


def _tab_label(app_module, title="  prod-web-01  "):
    tab = object.__new__(app_module.NotebookTabLabel)
    tab.title = title
    tab.terminal_title = ""
    tab.renamed = False
    tab.is_active = True
    tab.label = StubLabel()
    tab.label.set_text(title)
    tab.full_text = title.strip()
    tab.tooltips = []
    tab.set_tooltip_text = tab.tooltips.append
    return tab


def test_tab_get_text_returns_identity_not_the_rendered_title(app_module, monkeypatch):
    """Clone and cluster selection read get_text(); a program title must not decide those."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module)

    tab.set_terminal_title("npm run build")

    assert tab.label.get_text() == "  prod-web-01: npm run build  "
    assert tab.get_text() == "  prod-web-01  "


def test_tab_title_is_ignored_when_the_preference_is_off(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 0)
    tab = _tab_label(app_module)

    tab.set_terminal_title("npm run build")

    assert tab.label.get_text() == "  prod-web-01  "


@pytest.mark.parametrize("closed", [False, True])
def test_a_rerendered_tab_follows_the_title_setting_both_ways(app_module, monkeypatch, closed):
    """Preferences re-renders every tab on OK (#174), so the setting has to reach a tab
    in both directions from what it already stored -- and a session that has ended must
    stay greyed and struck through, which set_text alone would clear."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    monkeypatch.setattr(app_module.conf, "AUTO_CLOSE_TAB", 0)
    # Real GLib provides this; test_glib_really_provides_markup_escape_text checks.
    monkeypatch.setattr(app_module.GLib, "markup_escape_text", lambda t: t, raising=False)
    tab = _tab_label(app_module)
    tab.set_terminal_title("htop")
    if closed:
        tab.mark_tab_as_closed()

    def shown():
        if closed:
            assert tab.label.markup is not None and "strikethrough='true'" in tab.label.markup
            return re.sub(r"<[^>]+>", "", tab.label.markup)
        assert tab.label.markup is None
        return tab.label.get_text()

    assert shown() == "  prod-web-01: htop  "
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 0)
    tab.render_label()
    assert shown() == "  prod-web-01  "
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab.render_label()
    assert shown() == "  prod-web-01: htop  "


class PreferencesTerminal:
    """Records, in order, what Preferences sets on a terminal. The real Vte.Terminal has
    each of these methods (checked below)."""

    def __init__(self, host=None):
        self.host = host
        self.calls = []

    def set_word_char_exceptions(self, exceptions):
        self.calls.append(("word chars", exceptions))

    def set_scrollback_lines(self, lines):
        self.calls.append(("scrollback", lines))

    def set_colors(self, foreground, background, palette):
        spec = lambda colour: None if colour is None else colour.spec  # noqa: E731  # local to this method, and used only in the append below
        size = None if palette is None else len(palette)
        self.calls.append(("colours", spec(foreground), spec(background), size))

    def set_color_background(self, background):
        self.calls.append(("background", background.spec, round(background.alpha, 2)))

    def set_font(self, font):
        self.calls.append(("font", font))

    def set_audible_bell(self, audible):
        self.calls.append(("bell", audible))

    def set(self, name):
        return [call for call in self.calls if call[0] == name]


def test_preferences_terminal_fake_matches_real_vte():
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Vte", "2.91")
    from gi.repository import Vte

    for name in (
        "set_word_char_exceptions",
        "set_scrollback_lines",
        "set_colors",
        "set_color_background",
        "set_font",
        "set_audible_bell",
    ):
        assert hasattr(PreferencesTerminal, name), f"fake is missing {name}"
        assert hasattr(Vte.Terminal, name), f"Vte.Terminal has no {name}"


@pytest.fixture
def preferences(app_module, monkeypatch):
    """Preferences as a user might leave them, and a Wmain to apply them. Colours are
    parsed into records the fake can report, and a font description is its text."""
    for name, value in {
        "BUFFER_LINES": 123,
        "WORD_SEPARATORS": "-A-",
        "FONT_COLOR": "#FFFF00",
        "BACK_COLOR": "#0000FF",
        "FONT": "Monospace 21",
        "BELL_AUDIBLE": 0,
        "TRANSPARENCY": 0,
    }.items():
        monkeypatch.setattr(app_module.conf, name, value)
    monkeypatch.setattr(
        app_module, "parse_color_rgba", lambda spec: types.SimpleNamespace(spec=spec, alpha=1.0)
    )
    monkeypatch.setattr(app_module.Pango, "FontDescription", lambda text: text, raising=False)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = types.SimpleNamespace(transparency=False)
    return wmain


def test_preferences_reach_every_open_console(app_module, preferences):
    """addTab applied these only when it made a terminal, and a tab rendered the program's
    title only when the title changed (#174, #181). Two panes, as a split leaves."""
    terminal_class = type("Terminal", (PreferencesTerminal, app_module.Vte.Terminal), {})
    own = types.SimpleNamespace(font_color="#FFFFFF", back_color="#00AA00")
    rendered = []

    def console(name, host=None):
        terminal = terminal_class(host)
        page = types.SimpleNamespace(get_children=lambda: [terminal])
        label = types.SimpleNamespace(render_label=lambda: rendered.append(name))
        return terminal, types.SimpleNamespace(page=page, label=label)

    (first, one), (second, two), (third, three) = console("a"), console("b", own), console("c")
    preferences.open_console_groups = lambda: [("left", [one, two]), ("right", [three])]

    preferences.apply_settings_to_open_consoles()

    for terminal in (first, second, third):
        assert terminal.set("word chars") == [("word chars", "-A-")]
        assert terminal.set("scrollback") == [("scrollback", 123)]
        assert terminal.set("font") == [("font", "Monospace 21")]
        assert terminal.set("bell") == [("bell", False)]
    assert first.set("colours") == third.set("colours") == [("colours", "#FFFF00", "#0000FF", 16)]
    assert second.set("colours") == [("colours", "#FFFFFF", "#00AA00", 16)], "a host's own win"
    assert rendered == ["a", "b", "c"]


def test_default_colours_put_an_open_console_back_to_vte_s_own(
    app_module, preferences, monkeypatch
):
    """A new console with the default colours never had set_colors called. An open one has
    to be given None to get there: measured, that draws what a new terminal draws."""
    monkeypatch.setattr(app_module.conf, "FONT_COLOR", "")
    monkeypatch.setattr(app_module.conf, "BACK_COLOR", "")
    terminal = PreferencesTerminal()

    preferences.apply_preferences_to_terminal(terminal)

    assert terminal.set("colours") == [("colours", None, None, None)]


def test_a_host_needs_both_colours_to_keep_its_own(preferences):
    terminal = PreferencesTerminal(types.SimpleNamespace(font_color="#FFFFFF", back_color=""))

    preferences.apply_preferences_to_terminal(terminal)

    assert terminal.set("colours") == [("colours", "#FFFF00", "#0000FF", 16)]


@pytest.mark.parametrize(
    ("foreground", "background", "expected"),
    [("#FFFF00", "#0000FF", "#0000FF"), ("", "", "#000000")],
)
def test_transparency_goes_on_after_the_colours(
    app_module, preferences, monkeypatch, foreground, background, expected
):
    """set_colors resets the background's alpha -- measured -- so it has to come first."""
    monkeypatch.setattr(app_module.conf, "FONT_COLOR", foreground)
    monkeypatch.setattr(app_module.conf, "BACK_COLOR", background)
    monkeypatch.setattr(app_module.conf, "TRANSPARENCY", 30)
    preferences.wMain.transparency = True
    terminal = PreferencesTerminal()

    preferences.apply_preferences_to_terminal(terminal)

    names = [call[0] for call in terminal.calls]
    assert names.index("colours") < names.index("background")
    assert terminal.set("background") == [("background", expected, 0.7)]


def test_transparency_needs_a_screen_that_can_show_it(app_module, preferences, monkeypatch):
    monkeypatch.setattr(app_module.conf, "TRANSPARENCY", 30)
    terminal = PreferencesTerminal()

    preferences.apply_preferences_to_terminal(terminal)

    assert terminal.set("background") == []


def test_the_transparency_notice_is_in_the_users_language(app_module, monkeypatch, capsys):
    """With no compositor `update_visual` says why Preferences' Transparency does nothing,
    on stderr as GCM starts, and the line was English under every locale (#639).

    German is `app_module._`, so that the machine's own locale decides nothing. The fakes
    offer what the method calls of a window and its screen, and the next test holds them to
    GTK's own.
    """
    monkeypatch.setattr(app_module, "_", german_catalog().gettext)
    visuals: list[str] = []
    screen = types.SimpleNamespace(
        get_rgba_visual=lambda: None,
        is_composited=lambda: False,
        get_system_visual=lambda: "the system's visual",
    )
    window = types.SimpleNamespace(
        get_screen=lambda: screen, set_visual=visuals.append, transparency=None
    )
    wmain = types.SimpleNamespace(get_widget=lambda name: window)

    app_module.Wmain.update_visual(wmain)

    assert capsys.readouterr().err == german_text("System doesn't support transparency") + "\n"
    assert window.transparency is False
    assert visuals == ["the system's visual"]


def test_the_window_and_screen_fakes_match_real_gtk():
    """conftest stubs all of gi, so a fake could offer methods GTK does not have (#30, #41)."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gdk", "3.0")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gdk, Gtk

    for name in ("get_rgba_visual", "is_composited", "get_system_visual"):
        assert hasattr(Gdk.Screen, name), f"Gdk.Screen has no {name}"
    for name in ("get_screen", "set_visual"):
        assert hasattr(Gtk.Window, name), f"Gtk.Window has no {name}"


def test_the_default_font_is_monospace_and_stays_unwritten(app_module, preferences, monkeypatch):
    """addTab used to write "monospace" into conf.FONT when it was empty. Preferences
    treats the two alike, so reading it is enough."""
    monkeypatch.setattr(app_module.conf, "FONT", "")
    terminal = PreferencesTerminal()

    preferences.apply_preferences_to_terminal(terminal)

    assert terminal.set("font") == [("font", "monospace")]
    assert app_module.conf.FONT == ""


def test_addtab_sets_nothing_preferences_decides_itself(app_module):
    """One method sets these for a new console and an open one alike. A setter that
    addTab kept for itself would reach only the consoles opened after a change."""
    source = inspect.getsource(app_module.Wmain.addTab)

    assert "self.apply_preferences_to_terminal(v)" in source
    for setter in (
        "set_word_char_exceptions",
        "set_scrollback_lines",
        "set_colors",
        "set_color_background",
        "set_font(",
        "set_audible_bell",
    ):
        assert setter not in source, f"addTab calls {setter} itself"


# The fakes above record calls; this checks what real terminals end up with, through a
# real Wmain: a console opened before Preferences changes, one whose host has colours of
# its own, and one opened after. HOME is redirected so this can never touch a real ~/.gcm.
_PREFERENCES_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); os.environ["SHELL"] = "/bin/sh"; sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app

def pump(seconds=0.3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False); time.sleep(0.005)

app.conf.CHECK_UPDATES = False
app.wMain = wmain = app.Wmain(application=None)
wmain.wMain.show_all()

def open_console(host):
    wmain.addTab(wmain.nbConsole, host)
    pump()
    notebook = wmain.nbConsole
    return notebook.get_nth_page(notebook.get_n_pages() - 1).get_children()[0]

def look(term):
    return (
        term.get_font().to_string(),
        term.get_audible_bell(),
        term.get_word_char_exceptions(),
        term.get_color_background_for_draw().to_string(),
    )

own = app.Host("", "own colours")
own.font_color, own.back_color = "#FFFFFF", "#00AA00"
before, hosted = open_console("local"), open_console(own)
before.set_font_scale(2.0)

app.conf.FONT, app.conf.BELL_AUDIBLE, app.conf.WORD_SEPARATORS = "Monospace 21", 0, "-A-"
app.conf.FONT_COLOR, app.conf.BACK_COLOR = "#FFFF00", "#0000FF"
wmain.apply_settings_to_open_consoles()
pump()
after = open_console("local")

expected = ("Monospace 21", False, "-A-", "rgb(0,0,255)")
assert look(before) == expected, look(before)
assert look(after) == expected, look(after)
assert look(hosted) == ("Monospace 21", False, "-A-", "rgb(0,170,0)"), look(hosted)
assert before.get_font_scale() == 2.0, "the zoom must survive a new font"

app.conf.FONT_COLOR = app.conf.BACK_COLOR = ""
wmain.apply_settings_to_open_consoles()
pump()
fresh = open_console("local")
assert look(before)[3] == look(after)[3] == look(fresh)[3] == "rgb(0,0,0)", look(before)
assert look(hosted)[3] == "rgb(0,170,0)", look(hosted)
print("OK")
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real window")
def test_open_consoles_look_like_new_ones_after_preferences_against_real_gtk():
    """Font, colours, word separators and the bell reached only new consoles (#181)."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _PREFERENCES_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


# Split and Unsplit move a console into another notebook, and its tab label carries
# more than its text (#180). Only real notebooks show what survives the move, so drive
# a real Wmain in a subprocess. HOME is redirected so this can never touch a real ~/.gcm,
# and SHELL is one whose prompt sets no title of its own to race the test's.
_SPLIT_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); os.environ["SHELL"] = "/bin/sh"; sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app

def pump(seconds=0.3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False); time.sleep(0.005)

app.conf.TAB_TITLE_FROM_TERMINAL = 1
app.conf.AUTO_CLOSE_TAB = 0
app.conf.CHECK_UPDATES = False
app.wMain = wmain = app.Wmain(application=None)
wmain.wMain.show_all()

def open_console():
    wmain.addTab(wmain.nbConsole, "local")
    pump()
    notebook = wmain.nbConsole
    return notebook.get_nth_page(notebook.get_n_pages() - 1).get_children()[0]

def tab(term):
    page = term.get_parent()
    return page.get_parent().get_tab_label(page)

def look(term):
    page = term.get_parent()
    notebook, context = page.get_parent(), tab(term).get_style_context()
    return (
        tab(term).label.get_label(),
        tab(term).is_active,
        context.has_class("attention"),
        context.has_class("selected"),
        notebook.get_tab_reorderable(page) and notebook.get_tab_detachable(page),
    )

def split(term):
    page = term.get_parent()
    before = page.get_parent()
    before.set_current_page(before.page_num(page))
    wmain.wMain.set_focus(term)
    wmain.split_notebook(app.HSPLIT)
    pump()
    assert page.get_parent() is not before, "the split did not move the console"

def unsplit(term):
    wmain.on_btnUnsplit_clicked(None)
    pump()
    assert term.get_parent().get_parent() is wmain.nbConsole, "unsplit left it behind"

titled, renamed, ended, spare = (open_console() for _ in range(4))
titled.feed(b"\\x1b]0;TITLE\\x07")
tab(titled).set_selected(True)  # the cluster window's mark
tab(renamed).rename("mine")
tab(ended).mark_tab_as_closed()
pump()
STRUCK = "<span color='darkgray' strikethrough='true'>  local  </span>"

split(titled)
assert look(titled) == ("  local: TITLE  ", True, False, True, True), look(titled)
tab(titled).set_attention(True)  # the bell, in its own pane, while GCM is in the background
unsplit(titled)
assert look(titled) == ("  local: TITLE  ", True, True, True, True), look(titled)

split(renamed)
renamed.feed(b"\\x1b]0;LATER\\x07"); pump()
assert look(renamed)[0] == "  mine  ", look(renamed)
unsplit(renamed)
renamed.feed(b"\\x1b]0;LATER STILL\\x07"); pump()
assert look(renamed)[0] == "  mine  ", look(renamed)

split(ended)
assert look(ended)[:2] == (STRUCK, False), look(ended)
unsplit(ended)
assert look(ended)[:2] == (STRUCK, False), look(ended)
print("OK")
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real window")
def test_split_and_unsplit_keep_what_the_tab_shows_against_real_gtk():
    """A moved tab lost its program title, its rename, its ended state and its marks."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _SPLIT_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


# Dragging a tab into another pane is GTK's own notebook drag-and-drop rather than GCM
# code. Measured with real pointer input: the drop carries the same NotebookTabLabel
# across, still reorderable and detachable, and the tab keeps everything it was showing
# (#186). What GCM owns there are its page-added and page-removed handlers, which run on
# a drop like any other move. So this moves pages the way a drop does -- detach, then
# insert with the label they already had -- and checks the handlers leave the label
# alone. It does not re-check GTK's own drag: that needs synthetic pointer input, and
# python-xlib is not a dependency of this project.
_DRAG_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); os.environ["SHELL"] = "/bin/sh"; sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app

def pump(seconds=0.3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False); time.sleep(0.005)

app.conf.TAB_TITLE_FROM_TERMINAL = 1
app.conf.AUTO_CLOSE_TAB = 0
app.conf.CHECK_UPDATES = False
app.wMain = wmain = app.Wmain(application=None)
wmain.wMain.show_all()

def open_console():
    wmain.addTab(wmain.nbConsole, "local")
    pump()
    notebook = wmain.nbConsole
    return notebook.get_nth_page(notebook.get_n_pages() - 1).get_children()[0]

def tab(term):
    page = term.get_parent()
    return page.get_parent().get_tab_label(page)

def look(term):
    return (tab(term).label.get_label(), tab(term).is_active,
            tab(term).get_style_context().has_class("selected"))

def drop(term, notebook):
    page = term.get_parent()
    label = page.get_parent().get_tab_label(page)
    page.get_parent().detach_tab(page)
    notebook.append_page(page, label)
    pump()

titled, renamed, ended, pane = (open_console() for _ in range(4))
titled.feed(b"\\x1b]0;TITLE\\x07")
tab(titled).set_selected(True)  # the cluster window's mark
tab(renamed).rename("mine")
tab(ended).mark_tab_as_closed()
pump()

# A pane of its own to drop into.
page = pane.get_parent()
wmain.nbConsole.set_current_page(wmain.nbConsole.page_num(page))
wmain.wMain.set_focus(pane)
wmain.split_notebook(app.HSPLIT)
pump()
target = pane.get_parent().get_parent()
assert target is not wmain.nbConsole, "the split did not make a second notebook"

labels = {term: tab(term) for term in (titled, renamed, ended)}
for term in (titled, renamed, ended):
    drop(term, target)
    assert term.get_parent().get_parent() is target, "the page did not move"
    assert tab(term) is labels[term], "the label that arrived is not the one that left"

assert look(titled) == ("  local: TITLE  ", True, True), look(titled)
renamed.feed(b"\\x1b]0;LATER\\x07"); pump()
assert look(renamed)[0] == "  mine  ", look(renamed)
STRUCK = "<span color='darkgray' strikethrough='true'>  local  </span>"
assert look(ended)[:2] == (STRUCK, False), look(ended)
print("OK")
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real window")
def test_a_tab_moved_between_notebooks_keeps_its_label_against_real_gtk():
    """A dropped tab must arrive with the label it left with, state and all (#186)."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _DRAG_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


_TAB_CAP_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); os.environ["SHELL"] = "/bin/sh"; sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app
from gnome_connection_manager.utils import logpaths

def pump(seconds=0.3):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False); time.sleep(0.005)

app.conf.TAB_TITLE_FROM_TERMINAL = 1
app.conf.AUTO_CLOSE_TAB = 0
app.conf.CHECK_UPDATES = False
app.wMain = wmain = app.Wmain(application=None)
wmain.wMain.show_all()
wmain.wMain.resize(1400, 900)
pump()

notebook = wmain.nbConsole
def tab(index):
    return notebook.get_tab_label(notebook.get_nth_page(index))

# How many tabs of this width the strip holds. A scrolled-out tab keeps its old
# allocation rather than a zero one, so ask what a tab wants instead of what it got.
def fit():
    return notebook.get_allocation().width // tab(first).get_preferred_width()[1]

TITLE = "systemctl status postgresql on node 3"
FULL = "local: " + TITLE
first = notebook.get_n_pages()  # Wmain opens a console of its own before any of these
for _ in range(8):
    wmain.addTab(wmain.nbConsole, "local")
    pump(0.2)
    notebook.get_nth_page(notebook.get_n_pages() - 1).get_children()[0].feed(
        b"\\x1b]0;" + TITLE.encode() + b"\\x07"
    )
pump(0.6)

shown = tab(first).label.get_text()
assert shown == "  " + logpaths.truncate_tab_label(FULL) + "  ", repr(shown)
assert len(shown.strip()) == logpaths.TAB_LABEL_MAX, repr(shown)
assert shown.endswith("\u2026  "), repr(shown)

# The full text survives where there is room for it: the tooltip and the console list.
assert tab(first).get_tooltip_text() == FULL, repr(tab(first).get_tooltip_text())
assert tab(first).get_display_text() == FULL, repr(tab(first).get_display_text())
assert tab(first).get_text() == "  local  ", repr(tab(first).get_text())

capped = fit()

# Now render exactly as GCM did before #190 and count again.
app.truncate_tab_label = lambda text: text
for i in range(notebook.get_n_pages()):
    tab(i).render_label()
pump(0.6)
uncapped = fit()
assert tab(first).label.get_text() == "  " + FULL + "  ", repr(tab(first).label.get_text())
assert capped > uncapped, "the cap put no more tabs on the strip: %s vs %s" % (capped, uncapped)

# A long host name is cut the moment the tab is built, before any title arrives.
app.truncate_tab_label = logpaths.truncate_tab_label
LONG_HOST = "some-really-long-hostname.example.internal"
wmain.addTab(wmain.nbConsole, LONG_HOST)
pump(0.4)
built = tab(notebook.get_n_pages() - 1)
assert built.label.get_text() == "  " + logpaths.truncate_tab_label(LONG_HOST) + "  ", repr(
    built.label.get_text()
)
assert built.get_tooltip_text() == LONG_HOST, repr(built.get_tooltip_text())

# A short label is left exactly as it was -- no padding out to the cap.
app.conf.TAB_TITLE_FROM_TERMINAL = 0
short = tab(first)
short.render_label()
pump(0.2)
assert short.label.get_text() == "  local  ", repr(short.label.get_text())
assert short.get_tooltip_text() == "local", repr(short.get_tooltip_text())

print("OK", capped, uncapped)
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real window")
def test_a_long_tab_label_is_cut_and_puts_more_tabs_on_the_strip_against_real_gtk():
    """#190: the stub cannot show this -- it is a question of what GTK allocates."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _TAB_CAP_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=180,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


def test_set_terminal_title_sanitises_before_rendering(app_module, monkeypatch):
    """The label is fed straight into set_markup elsewhere, so it must arrive clean."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module, "  web-01  ")  # short, so the cap stays out of this

    tab.set_terminal_title("  bell\x07here   and\x1bescape  ")

    assert tab.terminal_title == "bellhere andescape"
    assert tab.label.get_text() == "  web-01: bellhere andescape  "


def test_set_terminal_title_truncates_before_rendering(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module)

    tab.set_terminal_title("y" * 300)

    assert len(tab.terminal_title) == logpaths.TAB_TITLE_MAX
    assert tab.label.get_text().endswith("…  ")


# -- the label is cut to fit the tab strip (#190) ---------------------------


def _rendered(tab):
    return tab.label.get_text()


def test_a_long_label_is_cut_for_the_strip_and_kept_in_the_tooltip(app_module, monkeypatch):
    """The tab is as wide as its text, so the neighbours pay for a long one."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module, "  prod-db-eu-west-1a  ")

    tab.set_terminal_title("systemctl status postgresql")

    full = "prod-db-eu-west-1a: systemctl status postgresql"
    assert _rendered(tab).strip() == logpaths.truncate_tab_label(full)
    assert len(_rendered(tab).strip()) == logpaths.TAB_LABEL_MAX
    assert _rendered(tab).endswith("…  ")
    assert tab.tooltips[-1] == full, "the tooltip is the only place the rest survives"
    assert tab.get_display_text() == full


def test_a_label_that_fits_is_not_touched(app_module, monkeypatch):
    """No padding out to the cap, and no ellipsis on a tab that was already short."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module, "  web-01  ")

    tab.set_terminal_title("htop")

    assert _rendered(tab) == "  web-01: htop  "
    assert tab.tooltips[-1] == "web-01: htop"


def test_a_long_host_name_alone_is_cut(app_module, monkeypatch):
    """The cap has to cover the name on its own, not only host-plus-title."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 0)
    name = "some-really-long-hostname.example.internal"
    tab = _tab_label(app_module, f"  {name}  ")

    tab.render_label()

    assert _rendered(tab).strip() == logpaths.truncate_tab_label(name)
    assert tab.tooltips[-1] == name


def test_a_long_rename_is_cut_on_the_tab_but_stays_the_identity(app_module, monkeypatch):
    """get_text() feeds clone, cluster consoles and move_page; it must stay whole."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module)

    tab.rename("a name far longer than any tab strip can show")

    assert tab.get_text() == "  a name far longer than any tab strip can show  "
    assert len(_rendered(tab).strip()) == logpaths.TAB_LABEL_MAX
    assert _rendered(tab).endswith("…  ")


def test_an_ended_session_is_cut_inside_its_markup(app_module, monkeypatch):
    """The struck-through branch renders separately, so it needs the cap of its own."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module, "  prod-db-eu-west-1a  ")
    tab.is_active = False
    # The gi stub's GLib returns a dummy for markup_escape_text, so catch what it is
    # handed: the point is that the cut text, not the whole label, is what gets escaped.
    escaped = []
    monkeypatch.setattr(
        app_module.GLib, "markup_escape_text", lambda text: escaped.append(text) or text
    )

    tab.set_terminal_title("systemctl status postgresql")

    assert escaped[-1].strip() == logpaths.truncate_tab_label(
        "prod-db-eu-west-1a: systemctl status postgresql"
    )
    assert escaped[-1].endswith("…  ")
    assert tab.label.markup.startswith("<span color='darkgray' strikethrough='true'>")
    assert tab.tooltips[-1] == "prod-db-eu-west-1a: systemctl status postgresql"


def test_closing_a_tab_asks_about_the_tab_not_the_cut_label(app_module, monkeypatch):
    """A confirmation quoting "prod-db-eu-…" names nothing the user recognises."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    monkeypatch.setattr(app_module.conf, "CONFIRM_ON_CLOSE_TAB", 1)
    tab = _tab_label(app_module, "  prod-db-eu-west-1a  ")
    tab.set_terminal_title("systemctl status postgresql")
    asked = []
    monkeypatch.setattr(app_module, "msgconfirm", lambda text: asked.append(text))
    tab.close_tab = lambda _widget: None

    app_module.NotebookTabLabel.on_close_tab(tab, None, None)

    assert asked and "prod-db-eu-west-1a" in asked[0]
    assert "…" not in asked[0]


def test_rename_offers_the_tab_name_not_the_cut_label(app_module, monkeypatch):
    """Prefilling with the drawn label would type the ellipsis back in as the name (#190)."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module, "  prod-db-eu-west-1a  ")
    tab.set_terminal_title("systemctl status postgresql")
    notebook = types.SimpleNamespace(
        emit=lambda *args: None, get_current_page=lambda: 0, get_nth_page=lambda _n: None
    )
    tab.get_parent = lambda: notebook
    offered = []
    monkeypatch.setattr(
        app_module, "inputbox", lambda *args, **kwargs: offered.append(args[2]) or None
    )
    wmain = object.__new__(app_module.Wmain)
    wmain.get_context_tab_label = lambda: tab
    wmain.window = None

    wmain.rename_console()

    assert offered == ["prod-db-eu-west-1a"]


def test_middle_click_close_asks_about_the_tab_not_the_cut_label(app_module, monkeypatch):
    """The other confirmation, on the other close path (#190)."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    monkeypatch.setattr(app_module.conf, "CONFIRM_ON_CLOSE_TAB_MIDDLE", 1)
    tab = _tab_label(app_module, "  prod-db-eu-west-1a  ")
    tab.set_terminal_title("systemctl status postgresql")
    tab.widget_ = object()
    closed: list = []
    tab.close_tab = closed.append
    asked = []
    monkeypatch.setattr(
        app_module, "msgconfirm", lambda text: asked.append(text) or app_module.Gtk.ResponseType.OK
    )
    event = types.SimpleNamespace(type=app_module.Gdk.EventType.BUTTON_PRESS, button=2)

    app_module.NotebookTabLabel.popupmenu(tab, None, event, tab.label)

    assert asked and "prod-db-eu-west-1a" in asked[0]
    assert "\u2026" not in asked[0]
    assert closed == [tab.widget_]


def test_manual_rename_becomes_identity_and_outranks_later_titles(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module)

    tab.rename("my session")
    assert tab.get_text() == "  my session  "

    tab.set_terminal_title("program tries again")

    assert tab.label.get_text() == "  my session  "
    assert tab.get_text() == "  my session  "


def test_an_empty_title_leaves_the_tab_alone(app_module, monkeypatch):
    """Programs clear the title on exit; that must not blank the tab."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    tab = _tab_label(app_module)

    tab.set_terminal_title("busy")
    tab.set_terminal_title("")

    assert tab.label.get_text() == "  prod-web-01  "


def test_closed_tab_markup_escapes_the_label(app_module, monkeypatch):
    """A label containing & failed set_markup outright before this; OSC titles make it reachable."""
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    monkeypatch.setattr(app_module.conf, "AUTO_CLOSE_TAB", 0)
    monkeypatch.setattr(
        app_module.GLib,
        "markup_escape_text",
        lambda t: t.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"),
        raising=False,
    )
    tab = _tab_label(app_module)
    tab.is_active = False
    tab.set_terminal_title("A & B <b>x</b>")

    tab.mark_tab_as_closed()

    assert "&amp;" in tab.label.markup
    assert "&lt;b&gt;" in tab.label.markup


# -- Close console: what happens to a tab when its session ends (#210) ----------------


class ClosingPage:
    """A tab's page, as close_tab uses it. The real Gtk.Widget has each (checked below)."""

    def __init__(self):
        self.parent = None
        self.destroyed = 0
        self.on_destroy = None

    def get_parent(self):
        return self.parent

    def destroy(self):
        self.destroyed += 1
        if self.on_destroy is not None:
            self.on_destroy()


class ClosingNotebook:
    """The notebook calls close_tab makes. The real Gtk.Notebook has each (checked below)."""

    def __init__(self, page):
        self.pages = [page]
        page.parent = self

    def page_num(self, page):
        return self.pages.index(page) if page in self.pages else -1

    def remove_page(self, index):
        self.pages.pop(index).parent = None


def test_closing_fakes_match_real_gtk():
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for name in ("get_parent", "destroy"):
        assert hasattr(ClosingPage, name), f"fake is missing {name}"
        assert hasattr(Gtk.Widget, name), f"Gtk.Widget has no {name}"
    for name in ("page_num", "remove_page"):
        assert hasattr(ClosingNotebook, name), f"fake is missing {name}"
        assert hasattr(Gtk.Notebook, name), f"Gtk.Notebook has no {name}"


def _closing_tab(app_module, monkeypatch, mode):
    monkeypatch.setattr(app_module.conf, "AUTO_CLOSE_TAB", mode)
    # Real GLib provides this; test_glib_really_provides_markup_escape_text checks.
    monkeypatch.setattr(app_module.GLib, "markup_escape_text", lambda t: t, raising=False)
    tab = _tab_label(app_module)
    tab.widget_ = ClosingPage()
    return tab, ClosingNotebook(tab.widget_)


# Close console is 0 Never, 1 Always, 2 Only on clean exit. The statuses are wait
# statuses, as child-exited reports them against VTE 0.76: 768 is `exit 3`, 9 a SIGKILL.
@pytest.mark.parametrize(
    ("mode", "status", "closes"),
    [
        (0, 0, False),
        (0, 768, False),
        (1, 0, True),
        (1, 768, True),
        (2, 0, True),
        (2, 768, False),
        (2, 9, False),
    ],
)
def test_close_console_decides_on_the_exit_status(app_module, monkeypatch, mode, status, closes):
    """Only on clean exit asked the terminal for the status, which VTE 2.91 cannot give,
    so it raised on every session end and never closed a tab (#210)."""
    tab, notebook = _closing_tab(app_module, monkeypatch, mode)
    page = tab.widget_

    tab.mark_tab_as_closed(status)

    assert (notebook.page_num(page) < 0) is closes
    assert page.destroyed == (1 if closes else 0)
    assert tab.is_active is False


def test_only_on_clean_exit_keeps_a_tab_whose_status_is_unknown(app_module, monkeypatch):
    tab, notebook = _closing_tab(app_module, monkeypatch, 2)

    tab.mark_tab_as_closed()

    assert notebook.page_num(tab.widget_) == 0


@pytest.mark.parametrize("mode", [0, 1, 2])
def test_closing_a_tab_survives_its_session_ending_inside_the_close(app_module, monkeypatch, mode):
    """VTE emits child-exited while close_tab destroys the terminal, after the page has
    left its notebook. With Close console on, that asked for the tab to be closed again,
    and close_tab read the missing notebook and raised (#210)."""
    tab, notebook = _closing_tab(app_module, monkeypatch, mode)
    page = tab.widget_
    # What VTE does as the terminal goes: the session ends, killed.
    page.on_destroy = lambda: tab.mark_tab_as_closed(9)

    tab.close_tab(page)

    assert notebook.page_num(page) < 0
    assert page.destroyed == 1


# Each mode and each way a session ends, in one process. A tab ends out of sight, so a
# session that ends in one left open is marked (#208).
_CLOSE_CONSOLE_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk, Vte
from gnome_connection_manager import app

app.conf.ENDED_MARK_TAB = 1

def pump(until, what, limit=20):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        if until():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for " + what)

def settle(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

app.conf.CHECK_UPDATES = False
app.wMain = app.Wmain(application=None)
nb = app.wMain.nbConsole
host = app.Host("Work", "local", "", "", "", "", "local")

def open_tab():
    app.wMain.addTab(nb, host)
    page = nb.get_nth_page(nb.get_n_pages() - 1)
    terminal = page.get_children()[0]
    pump(lambda: (terminal.get_text_format(Vte.Format.TEXT) or "").strip(), "a prompt")
    return page, nb.get_tab_label(page)

watched, _label = open_tab()
found = {}
for mode in (0, 1, 2):
    app.conf.AUTO_CLOSE_TAB = mode
    for end in ("close", "exit", "exit 3"):
        page, label = open_tab()
        nb.set_current_page(nb.page_num(watched))
        if end == "close":
            label.close_tab(None)
        else:
            app.vte_feed(page.get_children()[0], end + "\\r")
        pump(lambda: nb.page_num(page) < 0 or not label.is_active, "the session to end")
        settle(0.3)
        if nb.page_num(page) < 0:
            found[mode, end] = "closed"
        else:
            found[mode, end] = "marked" if getattr(label, "needs_attention", False) else "open"

expected = {
    (0, "close"): "closed", (0, "exit"): "marked", (0, "exit 3"): "marked",
    (1, "close"): "closed", (1, "exit"): "closed", (1, "exit 3"): "closed",
    (2, "close"): "closed", (2, "exit"): "closed", (2, "exit 3"): "marked",
}
assert found == expected, found
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_close_console_follows_each_mode_against_real_gtk():
    """Before #210, Only on clean exit left every tab open and unmarked, and Always and
    Only on clean exit raised whenever a tab was closed by hand. A handler that raises
    only prints its traceback, so stderr is checked as well as the outcome."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _CLOSE_CONSOLE_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "Traceback" not in result.stderr, result.stderr[-2000:]
    assert "OK" in result.stdout


# A host with a stored password runs through ssh.expect. Real ssh, against a port that
# does not answer, with no ssh configuration read, so the port is all that decides.
_FAILED_CONNECTION_SCRIPT = """
import os, sys, tempfile, time
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk, Vte
from gnome_connection_manager import app

app.conf.AUTO_CLOSE_TAB = 0

def pump(until, what, limit=30):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        if until():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for " + what)

def settle(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

app.conf.CHECK_UPDATES = False
app.wMain = app.Wmain(application=None)
nb = app.wMain.nbConsole
host = app.Host("Work", "unreachable", "", "127.0.0.1", "me", "not-a-password")
host.port, host.keep_alive = "1", "0"
host.extra_params = "-F /dev/null -o ConnectTimeout=2"
app.wMain.addTab(nb, host)
page = nb.get_nth_page(nb.get_n_pages() - 1)
v, label = page.get_children()[0], nb.get_tab_label(page)
assert v.command[0] == app.SSH_COMMAND, "not run through ssh.expect: %r" % (v.command[0],)
pump(lambda: not label.is_active, "the connection to fail")
settle(0.5)
shown = v.get_text_format(Vte.Format.TEXT) or ""
# Refused or timed out, depending on the machine; ssh starts both the same way.
assert "ssh: connect to host 127.0.0.1 port 1" in shown, "the tab shows %r" % shown.strip()
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_a_failed_connection_shows_why_in_its_tab_against_real_gtk():
    """A host with a stored password that could not connect left an empty tab: ssh.expect
    kept ssh's error off the screen, and no pattern of its own matched it (#212). The
    same host with no password runs ssh directly, which always showed it."""
    pytest.importorskip("gi", reason="PyGObject not available")
    for program in ("ssh", "expect"):
        if shutil.which(program) is None:
            pytest.skip(f"needs {program}")
    result = subprocess.run(
        [sys.executable, "-c", _FAILED_CONNECTION_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


# A first connection to a host with a stored password (#214, #216). ssh.expect runs a fake
# ssh that asks about the host's key and waits for an answer, prints a banner and asks for
# the password, opening the terminal and turning echo off first as ssh does. It reports what
# it was given rather than the password.
_FAKE_FIRST_CONNECTION = r"""#!/bin/sh
printf "The authenticity of host 'example.invalid (192.0.2.1)' can't be established.\n"
printf "ED25519 key fingerprint is SHA256:GCMTESTFINGERPRINT.\n"
printf "Are you sure you want to continue connecting (yes/no/[fingerprint])? "
read answer
printf "Warning: Permanently added 'example.invalid' (ED25519) to the list of known hosts.\n"
printf "GCM-TEST banner: authorised use only\n"
exec 3</dev/tty
stty -echo
printf "me@example.invalid's password: "
read pw <&3
stty echo
exec 3<&-
printf "\nWelcome (answer %s, password %s)\n" "$answer" \
    "$([ "$pw" = not-a-password ] && echo right || echo wrong)"
"""

_FIRST_CONNECTION_SCRIPT = """
import os, sys, tempfile, time
from pathlib import Path
fake = os.environ["GCM_TEST_FAKE_SSH"]
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk, Vte
from gnome_connection_manager import app

# The script as it ships, with only its ssh swapped for the fake.
text = Path(app.SSH_COMMAND).read_text()
assert text.count('"/usr/bin/ssh"') == 1
script = Path(tempfile.mkdtemp()) / "ssh.expect"
script.write_text(text.replace('"/usr/bin/ssh"', '"%s"' % fake))
script.chmod(0o755)
app.SSH_COMMAND = str(script)
app.conf.AUTO_CLOSE_TAB = 0

def pump(until, what, limit=30):
    deadline = time.monotonic() + limit
    while time.monotonic() < deadline:
        Gtk.main_iteration_do(False)
        if until():
            return
        time.sleep(0.005)
    raise AssertionError("timed out waiting for " + what)

app.conf.CHECK_UPDATES = False
app.wMain = app.Wmain(application=None)
nb = app.wMain.nbConsole
host = app.Host("Work", "first", "", "example.invalid", "me", "not-a-password")
host.port, host.keep_alive = "22", "0"
app.wMain.addTab(nb, host)
v = nb.get_nth_page(nb.get_n_pages() - 1).get_children()[0]

def whole():
    # Every row, not the visible ones: a tab can be two rows tall on Xvfb.
    text, _ = v.get_text_range_format(Vte.Format.TEXT, 0, 0, v.get_cursor_position()[1], 10000)
    return text or ""

pump(lambda: "(yes/no/[fingerprint])? " in whole(), "the host key question")
# The script used to answer at once (#216): a second is ample for an answer to show.
waited = time.monotonic() + 1
pump(lambda: time.monotonic() > waited, "a second to pass")
assert "Permanently added" not in whole(), whole()
app.vte_feed(v, "yes\\r")  # the user's answer
pump(lambda: "Welcome" in whole(), "the login to finish")
shown, at = whole(), 0
for part in (
    "The authenticity of host 'example.invalid (192.0.2.1)' can't be established.",
    "ED25519 key fingerprint is SHA256:GCMTESTFINGERPRINT.",
    "Are you sure you want to continue connecting (yes/no/[fingerprint])? yes",
    "Warning: Permanently added 'example.invalid' (ED25519) to the list of known hosts.",
    "GCM-TEST banner: authorised use only",
    "me@example.invalid's password:",
    "Welcome (answer yes, password right)",
):
    found = shown.find(part, at)
    assert found >= 0, "the tab lacks %r after %r: %r" % (part, shown[:at][-40:], shown)
    at = found + len(part)
assert "not-a-password" not in shown, shown
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_a_first_connection_leaves_the_host_key_to_the_user_against_real_gtk(tmp_path):
    """ssh.expect answered yes to an unknown host key itself, so a host with a stored
    password trusted any key and sent the password to its server (#216), and until #214
    showed none of it. A host without one runs ssh, which shows it all and waits for the
    user."""
    pytest.importorskip("gi", reason="PyGObject not available")
    if shutil.which("expect") is None:
        pytest.skip("needs expect")
    fake = tmp_path / "ssh"
    fake.write_text(_FAKE_FIRST_CONNECTION)
    fake.chmod(0o755)
    result = subprocess.run(
        [sys.executable, "-c", _FIRST_CONNECTION_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "GCM_TEST_FAKE_SSH": str(fake)},
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


def test_glib_really_provides_markup_escape_text():
    """The stub above would happily pass against a function that does not exist."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib

    assert GLib.markup_escape_text("A & B") == "A &amp; B"


class TitleTerminal(ClipboardTerminal):
    def __init__(self, title, label):
        super().__init__()
        self._title = title
        self._label = label

    def get_window_title(self):
        return self._title

    def get_parent(self):
        pane = types.SimpleNamespace()
        pane.get_parent = lambda: types.SimpleNamespace(get_tab_label=lambda _p: self._label)
        return pane


def test_on_terminal_title_changed_updates_the_tab(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    wmain = object.__new__(app_module.Wmain)
    tab = _tab_label(app_module)
    terminal = TitleTerminal("npm run build", tab)

    wmain.on_terminal_title_changed(terminal)

    assert tab.label.get_text() == "  prod-web-01: npm run build  "


def test_on_terminal_title_changed_tolerates_a_plain_tab_label(app_module):
    """Glade placeholder pages carry a label with no set_terminal_title."""
    wmain = object.__new__(app_module.Wmain)
    terminal = TitleTerminal("anything", PlainTabLabel())

    wmain.on_terminal_title_changed(terminal)  # must not raise


def test_window_title_changed_is_wired_at_creation(app_module):
    connections = _terminal_signal_connections(app_module)

    assert connections.get("window-title-changed") == "on_terminal_title_changed"


def test_a_program_set_title_cannot_reach_the_log_path(tmp_path, app_module, monkeypatch):
    """#18's headline risk: OSC titles are remote-controlled, and logging once read the label.

    Decoupled by #49, but this is the regression that would matter, so it is named.
    """
    monkeypatch.setattr(app_module.conf, "LOG_PATH", str(tmp_path))
    monkeypatch.setattr(app_module.conf, "TAB_TITLE_FROM_TERMINAL", 1)
    monkeypatch.setattr(app_module.time, "strftime", lambda fmt: "20260823")
    wmain = object.__new__(app_module.Wmain)

    tab = _tab_label(app_module, "  web-01  ")  # short: the point is the title reaching it
    tab.set_terminal_title("../../../../tmp/pwned")
    assert "pwned" in tab.label.get_text()  # the label really did take the title

    terminal = LoggingTerminal(LogHost(group="Work", name="web-01", user="root"))
    wmain.set_terminal_logger(terminal)
    terminal.log.close()

    written = list(tmp_path.rglob("*.log"))
    assert written == [tmp_path / "Work" / "web-01" / "root-20260823-001.log"]
    assert not list(tmp_path.parent.glob("pwned*"))


# -- dropping files onto a terminal (#22) -----------------------------------


@pytest.fixture
def _real_uri_decoding(monkeypatch, app_module):
    """conftest stubs GLib, so filename_from_uri would fall into the except branch."""
    from urllib.parse import unquote, urlparse

    def filename_from_uri(uri):
        parsed = urlparse(uri)
        return unquote(parsed.path), parsed.hostname

    monkeypatch.setattr(app_module.GLib, "filename_from_uri", filename_from_uri, raising=False)


@pytest.mark.parametrize(
    ("uri", "expected"),
    [
        ("file:///tmp/a.py", "/tmp/a.py"),
        ("file:///tmp/my%20notes.txt", "'/tmp/my notes.txt'"),
        ("file:///tmp/weird%3Bname%26here.txt", "'/tmp/weird;name&here.txt'"),
        ("https://example.com/x?a=1&b=2", "'https://example.com/x?a=1&b=2'"),
        ("sftp://host/path", "sftp://host/path"),
        ("  ", ""),
        ("", ""),
        (None, ""),
    ],
)
def test_uri_to_terminal_text(app_module, _real_uri_decoding, uri, expected):
    """Quoting matters: an unquoted space or & lands as several broken arguments."""
    assert app_module.uri_to_terminal_text(uri) == expected


def test_uris_to_terminal_text_joins_and_skips_blanks(app_module, _real_uri_decoding):
    text = app_module.uris_to_terminal_text(["file:///tmp/a.py", "", "file:///tmp/b%20c.py", None])

    assert text == "/tmp/a.py '/tmp/b c.py'"


def test_glib_really_decodes_file_uris():
    """The fixture above would pass against a GLib that has no such function."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib

    assert GLib.filename_from_uri("file:///tmp/my%20notes.txt")[0] == "/tmp/my notes.txt"


class DropTerminal:
    """The feed surface vte_feed uses. Vte.Terminal really has feed_child."""

    def __init__(self):
        self.fed = []

    def feed_child(self, data, *args):
        self.fed.append(data)


class DropData:
    def __init__(self, uris=None, text=None):
        self._uris = uris
        self._text = text

    def get_uris(self):
        return self._uris

    def get_text(self):
        return self._text


def _drop(app_module, monkeypatch, data):
    finished = []
    monkeypatch.setattr(
        app_module.Gtk,
        "drag_finish",
        lambda ctx, success, delete, t: finished.append(success),
        raising=False,
    )
    wmain = object.__new__(app_module.Wmain)
    terminal = DropTerminal()
    handled = wmain.on_terminal_drag_data_received(terminal, object(), 0, 0, data, 0, 0)
    return terminal, finished, handled


def test_dropping_files_inserts_quoted_paths(app_module, monkeypatch, _real_uri_decoding):
    terminal, finished, handled = _drop(
        app_module, monkeypatch, DropData(uris=["file:///tmp/a.py", "file:///tmp/b%20c.py"])
    )

    assert terminal.fed == [b"/tmp/a.py '/tmp/b c.py'"]
    assert finished == [True]
    assert handled is True


def test_dropped_paths_carry_no_trailing_newline(app_module, monkeypatch, _real_uri_decoding):
    """Same reasoning as paste hygiene: leave it at the prompt for review."""
    terminal, _finished, _handled = _drop(
        app_module, monkeypatch, DropData(uris=["file:///tmp/a.py"])
    )

    assert not terminal.fed[0].endswith(b"\n")


def test_dropping_plain_text_inserts_it_verbatim(app_module, monkeypatch):
    """A text drop is text, not a path, so it must not be shell-quoted."""
    terminal, finished, _handled = _drop(
        app_module, monkeypatch, DropData(text="some dragged words")
    )

    assert terminal.fed == [b"some dragged words"]
    assert finished == [True]


def test_an_empty_drop_feeds_nothing(app_module, monkeypatch):
    terminal, finished, _handled = _drop(app_module, monkeypatch, DropData())

    assert terminal.fed == []
    assert finished == [False]


def test_uri_drop_wins_over_text_when_both_are_offered(app_module, monkeypatch, _real_uri_decoding):
    """File managers offer both; the URI is the one that carries a usable path."""
    terminal, _finished, _handled = _drop(
        app_module,
        monkeypatch,
        DropData(uris=["file:///tmp/a.py"], text="file:///tmp/a.py"),
    )

    assert terminal.fed == [b"/tmp/a.py"]


def test_drag_targets_are_registered_at_creation(app_module):
    source = Path(app_module.__file__).read_text()
    body = source.split("def addTab", 1)[1].split("\n    def ", 1)[0]

    assert "drag_dest_add_uri_targets()" in body
    assert "drag_dest_add_text_targets()" in body
    connections = _terminal_signal_connections(app_module)
    assert connections.get("drag-data-received") == "on_terminal_drag_data_received"
    # A tab dropped on a console joins it (#407): the terminal takes the tab target, and
    # decides its own motion so that only a tab is ever offered MOVE.
    assert "TAB_DROP_TARGET" in body and "TAB_DROP_INFO" in body
    assert "Gtk.DestDefaults.DROP," in body
    assert connections.get("drag-motion") == "on_terminal_drag_motion"
    assert connections.get("drag-leave") == "on_terminal_drag_leave"


class TabDragContext:
    def __init__(self, *names):
        self._names = names

    def list_targets(self):
        return [types.SimpleNamespace(name=lambda n=n: n) for n in self._names]


class HighlightWidget:
    def __init__(self):
        self.lit = None

    def drag_highlight(self):
        self.lit = True

    def drag_unhighlight(self):
        self.lit = False


def _motion(app_module, monkeypatch, names, dragged):
    statuses = []
    monkeypatch.setattr(
        app_module.Gdk, "drag_status", lambda ctx, action, t: statuses.append(action)
    )
    monkeypatch.setattr(
        app_module.Gdk,
        "DragAction",
        types.SimpleNamespace(MOVE="move", COPY="copy"),
    )
    wmain = object.__new__(app_module.Wmain)
    wmain.dragged_tab = dragged
    widget = HighlightWidget()
    handled = wmain.on_terminal_drag_motion(widget, TabDragContext(*names), 0, 0, 5)
    assert handled is True
    return statuses, widget


def test_a_tab_over_a_terminal_is_offered_move(app_module, monkeypatch):
    statuses, widget = _motion(app_module, monkeypatch, ["GTK_NOTEBOOK_TAB"], object())

    assert statuses == ["move"]
    assert widget.lit is True


def test_a_tab_target_without_a_dragged_tab_is_refused(app_module, monkeypatch):
    statuses, widget = _motion(app_module, monkeypatch, ["GTK_NOTEBOOK_TAB"], None)

    assert statuses == [0]
    assert widget.lit is False


@pytest.mark.parametrize("names", [["text/uri-list"], ["UTF8_STRING", "text/plain"]])
def test_files_and_text_over_a_terminal_are_only_ever_copy(app_module, monkeypatch, names):
    """Whatever the source offers, a drag that is not a tab never gets MOVE."""
    statuses, _widget = _motion(app_module, monkeypatch, names, object())

    assert statuses == ["copy"]


def test_a_drag_of_something_else_over_a_terminal_gets_nothing(app_module, monkeypatch):
    statuses, widget = _motion(app_module, monkeypatch, ["application/x-other"], object())

    assert statuses == [0]
    assert widget.lit is False


def test_leaving_a_terminal_unhighlights_it(app_module):
    wmain = object.__new__(app_module.Wmain)
    widget = HighlightWidget()
    widget.lit = True

    wmain.on_terminal_drag_leave(widget, None, 0)

    assert widget.lit is False


class Parent:
    """A widget in a tree: a notebook has page_num, as the real one does."""

    def __init__(self, parent=None, notebook=False):
        self._parent = parent
        if notebook:
            self.page_num = lambda page: 0

    def get_parent(self):
        return self._parent


def _tab_drop(app_module, monkeypatch, dragged, target_notebook):
    finished, scheduled = [], []
    monkeypatch.setattr(
        app_module.Gtk, "drag_finish", lambda ctx, ok, delete, t: finished.append(ok)
    )
    monkeypatch.setattr(
        app_module.GLib, "idle_add", lambda callback, *args: scheduled.append((callback, args))
    )
    page = Parent(target_notebook)
    terminal = Parent(page)
    wmain = object.__new__(app_module.Wmain)
    wmain.dragged_tab = dragged
    handled = wmain.on_terminal_drag_data_received(
        terminal, object(), 0, 0, DropData(), app_module.TAB_DROP_INFO, 0
    )
    assert handled is True
    return wmain, finished, scheduled


def test_a_tab_dropped_on_another_notebooks_terminal_is_moved_there(app_module, monkeypatch):
    other = Parent(notebook=True)
    own = Parent(Parent(notebook=True))
    wmain, finished, scheduled = _tab_drop(app_module, monkeypatch, own, other)

    assert finished == [True]
    # Nothing is queued while the drag is on (#505): the join waits for drag-end.
    assert scheduled == []
    assert wmain.dragged_tab is own
    assert wmain.pending_join == (own, other)

    wmain.on_notebook_drag_end(Parent(notebook=True), None)

    assert wmain.pending_join is None
    assert scheduled == [(wmain.join_after_drop, (own, other))]
    wmain.on_notebook_drag_end(Parent(notebook=True), None)
    assert len(scheduled) == 1


def test_a_stale_drag_or_a_new_one_drops_the_pending_join(app_module, monkeypatch):
    other = Parent(notebook=True)
    own = Parent(Parent(notebook=True))
    wmain, _finished, scheduled = _tab_drop(app_module, monkeypatch, own, other)
    wmain.on_notebook_button_press(None, types.SimpleNamespace(button=1))
    assert wmain.pending_join is None
    wmain.on_notebook_drag_end(Parent(notebook=True), None)
    assert scheduled == []

    wmain, _finished, scheduled = _tab_drop(app_module, monkeypatch, own, other)
    nb = types.SimpleNamespace(
        get_nth_page=lambda n: own, get_current_page=lambda: 0, trace_number=1
    )
    wmain.on_notebook_drag_begin(nb, None)
    assert wmain.pending_join is None
    wmain.on_notebook_drag_end(nb, None)
    assert scheduled == []


def test_a_tab_dropped_on_its_own_notebook_stays(app_module, monkeypatch):
    notebook = Parent(notebook=True)
    dragged = Parent(notebook)
    wmain, finished, scheduled = _tab_drop(app_module, monkeypatch, dragged, notebook)

    assert finished == [True]
    assert scheduled == []
    assert wmain.pending_join is None


def test_a_tab_drop_with_no_dragged_tab_finishes_false(app_module, monkeypatch):
    _wmain, finished, scheduled = _tab_drop(app_module, monkeypatch, None, Parent(notebook=True))

    assert finished == [False]
    assert scheduled == []


def test_a_dropped_tab_joins_the_notebook_and_takes_the_keyboard(app_module, monkeypatch):
    calls = []
    wmain = object.__new__(app_module.Wmain)
    monkeypatch.setattr(
        app_module.Wmain,
        "move_page",
        lambda self, page, nb: calls.append(("move", page, nb)),
        raising=False,
    )
    monkeypatch.setattr(
        app_module.Wmain,
        "focus_console",
        lambda self, nb, page: calls.append(("focus", nb, page)),
        raising=False,
    )
    target = Parent(notebook=True)
    page = Parent(Parent(notebook=True))
    gone = Parent(None)

    assert wmain.join_after_drop(page, target) is False
    assert wmain.join_after_drop(gone, target) is False
    assert calls == [("move", page, target), ("focus", target, page)]


def test_the_terminal_drag_fakes_match_real_gtk():
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk

    assert hasattr(Gtk.Widget, "drag_highlight") and hasattr(Gtk.Widget, "drag_unhighlight")
    assert hasattr(Gtk.Notebook, "page_num")
    assert hasattr(Gdk.DragContext, "list_targets")
    assert hasattr(Gtk, "drag_finish") and hasattr(Gdk, "drag_status")


# -- a tab let go on the bar between a split's panes (#534) ------------------


class HandleWindow:
    """A paned's handle, a Gdk.Window: where it lies in the window the paned is drawn in,
    and where the pointer is in it, which `get_device_position` reports."""

    def __init__(self, left, top, width, height, pointer=(0, 0)):
        self.left, self.top, self.width, self.height = left, top, width, height
        self.pointer = pointer
        self.asked = []

    def get_position(self):
        return self.left, self.top

    def get_width(self):
        return self.width

    def get_height(self):
        return self.height

    def get_device_position(self, device):
        self.asked.append(device)
        return None, *self.pointer, 0


class SplitPaned:
    """The paned of a vertical split, as the drop handlers and split_notebook use it.

    899 by 631 at `origin`, with a handle 5 pixels tall across it, 315 down: the sizes
    measured under X11 in tests/test_console_window.py.
    """

    def __init__(self, origin=(0, 0), realized=True, pointer=(0, 0)):
        self.origin = origin
        left, top = origin
        self.handle = HandleWindow(left, top + 315, 899, 5, pointer) if realized else None
        self.dest = None
        self.handlers = {}
        self.children = []

    def get_handle_window(self):
        return self.handle

    def get_children(self):
        return list(self.children)

    def get_allocation(self):
        return types.SimpleNamespace(x=self.origin[0], y=self.origin[1], width=899, height=631)

    def drag_dest_set(self, flags, targets, actions):
        self.dest = (flags, targets, actions)

    def connect(self, signal, handler):
        self.handlers[signal] = handler

    def set_position(self, position):
        pass

    def set_wide_handle(self, wide):
        pass

    def add1(self, child):
        self.children.append(child)

    def add2(self, child):
        self.children.append(child)

    def show(self):
        pass

    def queue_draw(self):
        pass


def _split_drag(app_module, monkeypatch, dragged=True):
    """A Wmain with the drag calls recorded: (wmain, statuses, finished, scheduled).

    The tab dragged is one of a pane's notebook, as the drop handler asks it for its parent
    (#541): the Wmain has no console window, so it is the main window's."""
    statuses, finished, scheduled = [], [], []
    monkeypatch.setattr(
        app_module.Gdk, "drag_status", lambda ctx, action, t: statuses.append((ctx, action, t))
    )
    monkeypatch.setattr(app_module.Gdk, "DragAction", types.SimpleNamespace(MOVE="move"))
    monkeypatch.setattr(
        app_module.Gtk,
        "drag_finish",
        lambda ctx, ok, delete, t: finished.append((ctx, ok, delete, t)),
    )
    monkeypatch.setattr(
        app_module.GLib, "idle_add", lambda callback, *args: scheduled.append((callback, args))
    )
    wmain = object.__new__(app_module.Wmain)
    wmain.dragged_tab = Parent(Parent(notebook=True)) if dragged else None
    wmain.pending_join = None
    return wmain, statuses, finished, scheduled


ON_THE_BAR = (449, 317)
# Each of these is a drag the bar must leave to GTK: not a tab, no tab of ours dragged, a
# point off the handle (the handle is x 0..898 and y 315..319), and a paned with no handle yet.
LEFT_TO_GTK = {
    "another target": {"names": ("text/uri-list",)},
    "no tab dragged": {"dragged": False},
    "above the handle": {"at": (449, 314)},
    "below the handle": {"at": (449, 320)},
    "left of the paned": {"at": (-1, 317)},
    "right of the paned": {"at": (899, 317)},
    "no handle yet": {"realized": False},
}


@pytest.mark.parametrize("at", [ON_THE_BAR, (0, 315), (898, 319)])
def test_a_tab_over_a_splits_handle_is_offered_move(app_module, monkeypatch, at):
    wmain, statuses, finished, _ = _split_drag(app_module, monkeypatch)
    context = TabDragContext("GTK_NOTEBOOK_TAB")

    assert wmain.on_split_drag_motion(SplitPaned(), context, *at, 5) is True

    assert statuses == [(context, "move", 5)]
    assert finished == []


@pytest.mark.parametrize("case", LEFT_TO_GTK)
def test_anything_else_over_a_splits_paned_is_left_to_gtk(app_module, monkeypatch, case):
    """False sends GTK on up the tree, where nothing takes it: a window opens, as before."""
    kind = LEFT_TO_GTK[case]
    wmain, statuses, finished, _ = _split_drag(app_module, monkeypatch, kind.get("dragged", True))
    paned = SplitPaned(realized=kind.get("realized", True))
    context = TabDragContext(*kind.get("names", ("GTK_NOTEBOOK_TAB",)))
    at = kind.get("at", ON_THE_BAR)

    assert wmain.on_split_drag_motion(paned, context, *at, 5) is False
    assert wmain.on_split_drag_drop(paned, context, *at, 5) is False

    assert statuses == []
    assert finished == []


def test_the_point_is_taken_from_the_panes_allocation(app_module, monkeypatch):
    """A drop site hears the point relative to its allocation, and the handle is a window
    placed where the allocation is: so an allocation off the window's corner moves both."""
    wmain, statuses, _, _ = _split_drag(app_module, monkeypatch)
    context = TabDragContext("GTK_NOTEBOOK_TAB")
    paned = SplitPaned(origin=(7, 11))

    assert wmain.on_split_drag_motion(paned, context, 0, 315, 5) is True
    assert wmain.on_split_drag_motion(paned, context, 7, 326, 5) is False
    assert wmain.on_split_drag_motion(paned, context, 898, 319, 5) is True
    assert wmain.on_split_drag_motion(paned, context, 899, 319, 5) is False
    assert wmain.on_split_drag_motion(paned, context, 0, 320, 5) is False
    assert len(statuses) == 2


def test_a_tab_let_go_on_a_splits_handle_finishes_as_a_success_and_moves_nothing(
    app_module, monkeypatch
):
    wmain, statuses, finished, scheduled = _split_drag(app_module, monkeypatch)
    dragged = wmain.dragged_tab
    context = TabDragContext("GTK_NOTEBOOK_TAB")

    assert wmain.on_split_drag_drop(SplitPaned(), context, *ON_THE_BAR, 9) is True

    # Finished as a success, without asking the source to delete the tab.
    assert finished == [(context, True, False, 9)]
    assert statuses == []
    # Nothing is queued and nothing joins: the tab stays where it was.
    assert scheduled == []
    assert wmain.pending_join is None
    assert wmain.dragged_tab is dragged
    wmain.on_notebook_drag_end(Parent(notebook=True), None)
    assert scheduled == []


def test_a_tab_from_a_console_window_let_go_on_a_splits_handle_joins_the_pane_in_use(
    app_module, monkeypatch
):
    """The main window's tab stays (the test above); one from a console window joins the
    main window's pane in use, once the drag is over (#541, #505)."""
    wmain, statuses, finished, scheduled = _split_drag(app_module, monkeypatch)
    window, pane = Parent(notebook=True), Parent(notebook=True)
    page = Parent(window)
    wmain.dragged_tab = page
    wmain.console_windows = (types.SimpleNamespace(notebook=window),)
    wmain.main_notebook = lambda: pane
    context = TabDragContext("GTK_NOTEBOOK_TAB")

    assert wmain.on_split_drag_drop(SplitPaned(), context, *ON_THE_BAR, 9) is True

    # Finished as a success, so no window opens, and the join waits for drag-end.
    assert finished == [(context, True, False, 9)]
    assert statuses == []
    assert scheduled == []
    assert wmain.dragged_tab is page
    assert wmain.pending_join == (page, pane)

    wmain.on_notebook_drag_end(window, None)

    assert wmain.pending_join is None
    assert scheduled == [(wmain.join_after_drop, (page, pane))]
    wmain.on_notebook_drag_end(window, None)
    assert len(scheduled) == 1


def test_the_join_of_a_split_drop_is_set_before_the_drop_finishes(app_module, monkeypatch):
    """A `drag-end` that the finish brings at once must find the join (#541)."""
    wmain, _, _, scheduled = _split_drag(app_module, monkeypatch)
    window, pane = Parent(notebook=True), Parent(notebook=True)
    page = Parent(window)
    wmain.dragged_tab = page
    wmain.console_windows = (types.SimpleNamespace(notebook=window),)
    wmain.main_notebook = lambda: pane
    monkeypatch.setattr(
        app_module.Gtk, "drag_finish", lambda *_args: wmain.on_notebook_drag_end(window, None)
    )

    wmain.on_split_drag_drop(SplitPaned(), TabDragContext("GTK_NOTEBOOK_TAB"), *ON_THE_BAR, 9)

    assert scheduled == [(wmain.join_after_drop, (page, pane))]
    assert wmain.pending_join is None


def test_split_bar_join_names_the_pane_in_use_only_for_a_console_windows_tab(app_module):
    asked = []
    window, pane, main = (Parent(notebook=True) for _ in range(3))
    wmain = object.__new__(app_module.Wmain)
    wmain.console_windows = (types.SimpleNamespace(notebook=window),)
    wmain.main_notebook = lambda: asked.append("asked") or main

    # A console window's tab joins the pane in use.
    assert wmain.split_bar_join(Parent(window)) is main
    assert asked == ["asked"]
    # A tab of a pane of the main window stays, and the pane in use is not asked.
    del asked[:]
    assert wmain.split_bar_join(Parent(pane)) is None
    # A page with no parent has gone, and stays.
    assert wmain.split_bar_join(Parent()) is None
    assert asked == []


@pytest.mark.parametrize("direction", ["HSPLIT", "VSPLIT"])
def test_each_split_gives_its_paned_a_drop_site_for_a_tab(app_module, monkeypatch, direction):
    made = []

    def paned(kind):
        def make():
            made.append((kind, SplitPaned()))
            return made[-1][1]

        return make

    monkeypatch.setattr(app_module.Gtk, "HPaned", paned("h"), raising=False)
    monkeypatch.setattr(app_module.Gtk, "VPaned", paned("v"), raising=False)
    monkeypatch.setattr(
        app_module.Gtk, "TargetEntry", types.SimpleNamespace(new=lambda *args: args), raising=False
    )
    monkeypatch.setattr(
        app_module.Gtk, "TargetFlags", types.SimpleNamespace(SAME_APP="same-app"), raising=False
    )
    monkeypatch.setattr(app_module.Gdk, "DragAction", types.SimpleNamespace(MOVE="move"))
    parent = types.SimpleNamespace(remove=lambda child: None, add=lambda child: None)
    page = types.SimpleNamespace()
    notebook = types.SimpleNamespace(
        get_n_pages=lambda: 2,
        get_parent=lambda: parent,
        get_allocated_width=lambda: 800,
        get_allocated_height=lambda: 600,
        get_nth_page=lambda number: page,
        get_current_page=lambda: 0,
    )
    page.get_parent = lambda: notebook
    new_notebook = types.SimpleNamespace(show=lambda: None)
    wmain = object.__new__(app_module.Wmain)
    wmain.get_context_tab_widget = lambda: page
    wmain.console_window_of = lambda _notebook: None
    wmain.new_console_notebook = lambda: new_notebook
    wmain.move_page = lambda *_args: None
    wmain.on_tab_focus = lambda *_args: None

    wmain.split_notebook(getattr(app_module, direction))

    [(kind, split)] = made
    assert kind == ("h" if direction == "HSPLIT" else "v")
    # No defaults, so that GCM decides motion and drop; a tab of the application is what
    # the site takes.
    assert split.dest == (0, [("GTK_NOTEBOOK_TAB", "same-app", 407)], "move")
    assert split.handlers == {
        "drag-motion": wmain.on_split_drag_motion,
        "drag-drop": wmain.on_split_drag_drop,
    }
    assert split.children == [notebook, new_notebook]


def test_only_a_splits_paned_is_given_the_drop_site(app_module):
    """The bar between the server pane and the consoles takes no tab: a tab let go there
    still opens a window (#534). Nothing but split_notebook gives a paned the site."""
    tree = ast.parse(Path(app_module.__file__).read_text())
    callers = [
        function.name
        for function in ast.walk(tree)
        if isinstance(function, ast.FunctionDef)
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "watch_split_drops"
    ]

    assert callers == ["split_notebook"]


def test_the_split_drop_fakes_match_real_gtk():
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk

    for name in ("get_handle_window", "set_position", "set_wide_handle", "add1", "add2"):
        assert hasattr(SplitPaned, name) and hasattr(Gtk.Paned, name), name
    for name in ("get_allocation", "drag_dest_set", "connect", "show", "queue_draw"):
        assert hasattr(SplitPaned, name) and hasattr(Gtk.Widget, name), name
    for name in ("get_position", "get_width", "get_height"):
        assert hasattr(HandleWindow, name) and hasattr(Gdk.Window, name), name
    assert issubclass(Gtk.HPaned, Gtk.Paned) and issubclass(Gtk.VPaned, Gtk.Paned)
    assert hasattr(Gtk.TargetEntry, "new") and hasattr(Gtk.TargetFlags, "SAME_APP")
    assert hasattr(Gdk.DragAction, "MOVE")


def test_a_split_drag_is_traced_by_tab_and_never_by_console(app_module, monkeypatch, drag_trace):
    wmain, _, _, _ = _split_drag(app_module, monkeypatch)
    wmain.dragged_tab = _page("web01")
    wmain.dragged_tab.terminal = types.SimpleNamespace(screen="secret-text")
    context = TabDragContext("GTK_NOTEBOOK_TAB")

    wmain.on_split_drag_motion(SplitPaned(), context, *ON_THE_BAR, 5)
    wmain.on_split_drag_motion(SplitPaned(), context, 449, 100, 5)
    wmain.on_split_drag_drop(SplitPaned(), context, *ON_THE_BAR, 5)

    lines = drag_trace.getvalue().splitlines()
    assert len(lines) == 3
    assert "split drag-motion: web01 at 449,317, tab target True, tab dragged True, " in lines[0]
    assert lines[0].endswith("on handle True, taken True")
    assert "split drag-motion: web01 at 449,100, " in lines[1]
    assert lines[1].endswith("on handle False, taken False")
    assert "split drag-drop: web01 at 449,317, " in lines[2]
    assert lines[2].endswith("on handle True, taken True")
    assert "secret-text" not in drag_trace.getvalue()


def test_a_split_drop_that_joins_is_traced_by_tab_and_never_by_console(
    app_module, monkeypatch, drag_trace
):
    wmain, _, _, _ = _split_drag(app_module, monkeypatch)
    window, pane = Parent(notebook=True), Parent(notebook=True)
    pane.trace_number = 1
    page = _page("web01")
    page.get_parent = lambda: window
    page.terminal = types.SimpleNamespace(screen="secret-text")
    wmain.dragged_tab = page
    wmain.console_windows = (types.SimpleNamespace(notebook=window),)
    wmain.main_notebook = lambda: pane

    wmain.on_split_drag_drop(SplitPaned(), TabDragContext("GTK_NOTEBOOK_TAB"), *ON_THE_BAR, 5)

    lines = drag_trace.getvalue().splitlines()
    assert len(lines) == 2
    assert "split drag-drop: web01 at 449,317, " in lines[0]
    assert lines[0].endswith("on handle True, taken True")
    assert lines[1].endswith(
        "split drag-drop: join of web01 to notebook 1, the main window's pane in use, "
        "waits for drag-end"
    )
    assert "secret-text" not in drag_trace.getvalue()


# -- a quick flick onto a split's bar under Wayland (#534) --------------------


class PaneNotebook:
    """A console notebook as the walk for panes meets it: it ends the descent."""

    def __init__(self, pages=()):
        self.pages = list(pages)

    def get_children(self):
        return list(self.pages)


class UnderPointer:
    """The Gdk.Window under the pointer, which belongs to a toplevel."""

    def __init__(self, toplevel):
        self.toplevel = toplevel

    def get_toplevel(self):
        return self.toplevel


class FakePointer:
    """A Gdk.Device: the window it is over."""

    def __init__(self, under):
        self.under = under

    def get_window_at_position(self):
        return self.under, 7, 9


def _bars(app_module, monkeypatch, root, under="main", seat=True):
    """A Wmain whose consoles' side is `root`, with the pointer over `under`: the main
    window, another one ("other") or none. The pointer comes back too."""
    monkeypatch.setattr(app_module.Gtk, "Notebook", PaneNotebook)
    monkeypatch.setattr(app_module.Gtk, "Paned", SplitPaned)
    main = object()
    window = {"main": UnderPointer(main), "other": UnderPointer(object()), None: None}[under]
    pointer = FakePointer(window)
    found = types.SimpleNamespace(get_pointer=lambda: pointer) if seat else None
    display = types.SimpleNamespace(get_default_seat=lambda: found)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = types.SimpleNamespace(get_display=lambda: display, get_window=lambda: main)
    wmain.console_side = lambda: root
    return wmain, pointer


@pytest.mark.parametrize("at", [(449, 2), (0, 0), (898, 4)])
def test_the_pointer_over_a_splits_handle_is_on_a_bar(app_module, monkeypatch, at):
    paned = SplitPaned(pointer=at)
    wmain, pointer = _bars(app_module, monkeypatch, paned)

    assert wmain.pointer_on_split_bar() is True
    assert paned.handle.asked == [pointer]


@pytest.mark.parametrize("at", [(449, -1), (449, 5), (-1, 2), (899, 2), (449, 200)])
def test_the_pointer_beside_a_splits_handle_is_not_on_a_bar(app_module, monkeypatch, at):
    paned = SplitPaned(pointer=at)
    wmain, pointer = _bars(app_module, monkeypatch, paned)

    assert wmain.pointer_on_split_bar() is False
    assert paned.handle.asked == [pointer]


@pytest.mark.parametrize("under", ["other", None])
def test_the_pointer_over_another_window_or_none_is_asked_of_no_bar(app_module, monkeypatch, under):
    """Wayland works a window-relative position out from the pointer's focus surface, so a
    handle is asked only while the pointer is over the main window."""
    paned = SplitPaned(pointer=(449, 2))
    wmain, _ = _bars(app_module, monkeypatch, paned, under=under)

    assert wmain.pointer_on_split_bar() is False
    assert paned.handle.asked == []


def test_with_no_split_the_pointer_is_on_no_bar(app_module, monkeypatch):
    wmain, _ = _bars(app_module, monkeypatch, PaneNotebook())

    assert wmain.pointer_on_split_bar() is False


def test_with_no_seat_the_pointer_is_on_no_bar(app_module, monkeypatch):
    paned = SplitPaned(pointer=(449, 2))
    wmain, _ = _bars(app_module, monkeypatch, paned, seat=False)

    assert wmain.pointer_on_split_bar() is False
    assert paned.handle.asked == []


def test_every_splits_bar_is_asked_and_the_walk_stops_at_a_notebook(app_module, monkeypatch):
    """The outermost first; a paned inside a page is not a split's."""
    buried = SplitPaned(pointer=(449, 2))
    first = PaneNotebook([types.SimpleNamespace(get_children=lambda: [buried])])
    inner = SplitPaned(pointer=(30, 2))
    inner.children = [PaneNotebook(), PaneNotebook()]
    outer = SplitPaned(pointer=(449, 200))
    outer.children = [first, inner]
    wmain, pointer = _bars(app_module, monkeypatch, outer)

    assert wmain.collect_paneds(outer) == [outer, inner]
    assert wmain.pointer_on_split_bar() is True
    assert outer.handle.asked == [pointer] and inner.handle.asked == [pointer]
    assert buried.handle.asked == []


def test_a_paned_with_no_handle_yet_is_passed_over(app_module, monkeypatch):
    realized = SplitPaned(pointer=(10, 1))
    unrealized = SplitPaned(realized=False)
    unrealized.children = [PaneNotebook(), realized]
    wmain, _ = _bars(app_module, monkeypatch, unrealized)

    assert wmain.pointer_on_split_bar() is True


class Toplevel:
    """A toplevel Gdk.Window: where the pointer is in it, and who asked."""

    def __init__(self, pointer=(0, 0)):
        self.pointer = pointer
        self.asked = []

    def get_device_position(self, device):
        self.asked.append(device)
        return None, *self.pointer, 0


class PointerNotebook(PaneNotebook):
    """A console notebook as `notebook_under_pointer` measures it: its number, where it
    lies in its window, and its size. One that is not `reachable` is a widget
    `translate_coordinates` cannot take a place to."""

    def __init__(self, number, left, top, width, height, reachable=True):
        super().__init__()
        self.trace_number = number
        self.left, self.top, self.width, self.height = left, top, width, height
        self.reachable = reachable

    def get_allocated_width(self):
        return self.width

    def get_allocated_height(self):
        return self.height


class PointerWindow:
    """A Gtk.Window of GCM's: its Gdk.Window, and where its notebooks lie in it."""

    def __init__(self, toplevel, notebook=None, display=None):
        self.toplevel = toplevel
        self.notebook = notebook
        self.display = display

    def get_display(self):
        return self.display

    def get_window(self):
        return self.toplevel

    def translate_coordinates(self, widget, x, y):
        """As PyGObject answers it, measured under X11 in tests/test_console_window.py: the
        place in `widget` as (x, y), and None where it cannot take one."""
        if not widget.reachable:
            return None
        return x - widget.left, y - widget.top


# The main window has two panes right of the server pane, one above the other with a bar of
# 10 pixels between; a console window has its notebook below a search bar.
PANES = ((1, 200, 50, 800, 300), (2, 200, 360, 800, 300))
IN_WINDOW = (0, 40, 600, 400)


def _pointed(app_module, monkeypatch, over="main", at=(0, 0), seat=True):
    """A Wmain with two console windows, whose pointer is `at` in `over`: "main", "console
    1", "console 2", "other" (a window that is none of GCM's consoles) or None (no window).

    The notebooks are numbered 1 and 2 in the main window, and 3 and 4 in the console
    windows. Back: the wmain, the pointer, and each window's toplevel by name, which every
    one reports the pointer at `at` and records who asked.
    """
    monkeypatch.setattr(app_module.Gtk, "Notebook", PaneNotebook)
    toplevels = {name: Toplevel(at) for name in ("main", "console 1", "console 2", "other")}
    panes = SplitPaned()
    panes.children = [PointerNotebook(*layout) for layout in PANES]
    windows = tuple(
        PointerWindow(toplevels[f"console {n}"], PointerNotebook(n + 2, *IN_WINDOW)) for n in (1, 2)
    )
    pointer = FakePointer(None if over is None else UnderPointer(toplevels[over]))
    found = types.SimpleNamespace(get_pointer=lambda: pointer) if seat else None
    display = types.SimpleNamespace(get_default_seat=lambda: found)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = PointerWindow(toplevels["main"], display=display)
    wmain.console_windows = windows
    wmain.console_side = lambda: panes
    return wmain, pointer, toplevels


def _number(notebook):
    return None if notebook is None else notebook.trace_number


@pytest.mark.parametrize(
    ("at", "number"),
    [
        ((300, 100), 1),
        ((200, 50), 1),
        ((999, 349), 1),
        ((300, 360), 2),
        ((200, 360), 2),
        ((999, 659), 2),
        # A pixel beyond each edge, the bar between the panes, and the server pane.
        ((1000, 100), None),
        ((200, 49), None),
        ((199, 100), None),
        ((300, 350), None),
        ((300, 359), None),
        ((300, 660), None),
        ((100, 400), None),
    ],
)
def test_the_pointer_over_a_pane_is_over_its_notebook(app_module, monkeypatch, at, number):
    """A notebook is its whole allocation, from its first pixel to its last, strip and
    console alike (#538)."""
    wmain, pointer, toplevels = _pointed(app_module, monkeypatch, at=at)

    assert _number(wmain.notebook_under_pointer()) == number
    assert toplevels["main"].asked == [pointer]


@pytest.mark.parametrize(
    ("over", "at", "number"),
    [
        ("console 1", (10, 50), 3),
        ("console 1", (0, 40), 3),
        ("console 1", (599, 439), 3),
        ("console 2", (10, 50), 4),
        ("console 2", (599, 439), 4),
        ("console 1", (600, 50), None),
        ("console 1", (10, 440), None),
        ("console 1", (10, 39), None),
        ("console 2", (10, 39), None),
    ],
)
def test_the_pointer_over_a_console_window_is_over_its_notebook(
    app_module, monkeypatch, over, at, number
):
    """Each console window has its notebook, and the one the pointer is over is asked."""
    wmain, pointer, toplevels = _pointed(app_module, monkeypatch, over=over, at=at)

    assert _number(wmain.notebook_under_pointer()) == number
    assert toplevels[over].asked == [pointer]
    assert [top.asked for name, top in toplevels.items() if name != over] == [[], [], []]


@pytest.mark.parametrize("over", ["other", None])
def test_the_pointer_over_another_window_or_none_is_over_no_notebook(app_module, monkeypatch, over):
    """Wayland works a window-relative position out from the pointer's focus surface, so
    none is read unless the pointer is over a window that holds a console."""
    wmain, _, toplevels = _pointed(app_module, monkeypatch, over=over, at=(300, 100))

    assert wmain.notebook_under_pointer() is None
    assert [top.asked for top in toplevels.values()] == [[], [], [], []]


def test_with_no_seat_the_pointer_is_over_no_notebook(app_module, monkeypatch):
    wmain, _, toplevels = _pointed(app_module, monkeypatch, at=(300, 100), seat=False)

    assert wmain.notebook_under_pointer() is None
    assert [top.asked for top in toplevels.values()] == [[], [], [], []]


def test_a_notebook_that_cannot_be_reached_is_passed_over(app_module, monkeypatch):
    wmain, _, _ = _pointed(app_module, monkeypatch, at=(300, 400))
    first, second = wmain.console_side().children
    second.reachable = False

    assert wmain.notebook_under_pointer() is None
    second.reachable = True
    first.reachable = False
    assert wmain.notebook_under_pointer() is second


def test_the_notebooks_of_a_nested_split_are_asked(app_module, monkeypatch):
    """`console_side()` holds the panes a split made, nested as splitting nests them."""
    wmain, _, _ = _pointed(app_module, monkeypatch, at=(900, 500))
    inner = SplitPaned()
    inner.children = [
        PointerNotebook(2, 200, 360, 400, 300),
        PointerNotebook(3, 610, 360, 390, 300),
    ]
    outer = SplitPaned()
    outer.children = [PointerNotebook(1, 200, 50, 800, 300), inner]
    wmain.console_side = lambda: outer

    assert _number(wmain.notebook_under_pointer()) == 3


def _move_out(app_module, monkeypatch, on_bar, under="none", console=False):
    """A Wmain whose pointer checks answer `on_bar` and, for the notebook under the pointer,
    `under`: "none", "own" (the tab's notebook), "other" (a second notebook) or a function
    to call. And a tab that is still open: the wmain, the tab and the list of tabs moved to
    a window. `wmain.joined` has the (tab, notebook) pairs joined to a notebook, and
    `wmain.other` is the second notebook. Neither question reaches the real GDK.

    With `console`, the tab's notebook is a console window's and the main window's pane in
    use is `wmain.main` (#541); otherwise the tab is the main window's."""
    moved = []
    monkeypatch.setattr(
        app_module.Wmain,
        "move_to_new_window",
        lambda self, page: moved.append(page) or object(),
        raising=False,
    )
    wmain = object.__new__(app_module.Wmain)
    wmain.dragged_tab = None
    wmain.pointer_on_split_bar = on_bar
    own = PointerNotebook(1, 0, 0, 10, 10)
    wmain.other = PointerNotebook(2, 0, 0, 10, 10)
    answers = {"none": None, "own": own, "other": wmain.other}
    wmain.notebook_under_pointer = under if callable(under) else lambda: answers[under]
    wmain.joined = []
    wmain.join_after_drop = lambda page, notebook: wmain.joined.append((page, notebook)) or False
    page = _page("app01")
    page.get_parent = lambda: own
    if console:
        wmain.console_windows = (types.SimpleNamespace(notebook=own),)
        wmain.main = PointerNotebook(3, 0, 0, 10, 10)
        wmain.main_notebook = lambda: wmain.main
    return wmain, page, moved


def test_a_tab_stays_when_the_pointer_is_on_a_splits_bar(app_module, monkeypatch):
    wmain, page, moved = _move_out(app_module, monkeypatch, lambda: True)

    assert wmain.move_out_after_drag(page) is False

    assert moved == [] and wmain.joined == []


@pytest.mark.parametrize("under", ["own", "other", "none"])
def test_a_tab_from_a_console_window_joins_the_pane_in_use_when_the_pointer_is_on_a_bar(
    app_module, monkeypatch, under
):
    """What a drop there does (#541). The notebook under the pointer is not asked: the
    bar is no notebook's, and nothing it could answer changes the pane."""
    asked = []
    wmain, page, moved = _move_out(app_module, monkeypatch, lambda: True, under, console=True)
    answer = wmain.notebook_under_pointer
    wmain.notebook_under_pointer = lambda: asked.append(under) or answer()

    assert wmain.move_out_after_drag(page) is False

    assert wmain.joined == [(page, wmain.main)]
    assert moved == [] and asked == []


def test_a_tab_moves_out_when_the_pointer_is_not_on_a_bar(app_module, monkeypatch):
    wmain, page, moved = _move_out(app_module, monkeypatch, lambda: False)

    assert wmain.move_out_after_drag(page) is False

    assert moved == [page]


def test_a_tab_moves_out_when_the_pointer_cannot_be_read(app_module, monkeypatch):
    """What GDK knows of the pointer must not stop a tab moving out, as it did before."""

    def broken():
        raise RuntimeError("no pointer")

    wmain, page, moved = _move_out(app_module, monkeypatch, broken)

    assert wmain.move_out_after_drag(page) is False

    assert moved == [page]


def test_the_pointer_is_not_asked_about_a_tab_that_has_closed(app_module, monkeypatch):
    asked = []
    wmain, page, moved = _move_out(app_module, monkeypatch, lambda: asked.append("bar") or False)
    wmain.notebook_under_pointer = lambda: asked.append("notebook") or wmain.other
    page.get_parent = lambda: None

    assert wmain.move_out_after_drag(page) is False

    assert asked == [] and moved == [] and wmain.joined == []


def test_a_tab_stays_when_the_pointer_is_over_its_own_notebook(app_module, monkeypatch):
    """What a drop there would have done (#538): nothing moves, and no window opens."""
    wmain, page, moved = _move_out(app_module, monkeypatch, lambda: False, under="own")

    assert wmain.move_out_after_drag(page) is False

    assert moved == [] and wmain.joined == []


def test_a_tab_joins_the_notebook_the_pointer_is_over(app_module, monkeypatch):
    wmain, page, moved = _move_out(app_module, monkeypatch, lambda: False, under="other")

    assert wmain.move_out_after_drag(page) is False

    assert wmain.joined == [(page, wmain.other)]
    assert moved == []


def test_a_tab_moves_out_when_the_pointer_is_over_no_notebook(app_module, monkeypatch):
    wmain, page, moved = _move_out(app_module, monkeypatch, lambda: False, under="none")

    assert wmain.move_out_after_drag(page) is False

    assert moved == [page] and wmain.joined == []


def test_a_tab_moves_out_when_the_notebook_under_the_pointer_cannot_be_found(
    app_module, monkeypatch
):
    """As with the bar: what GDK knows of the pointer must not stop a tab moving out."""

    def broken():
        raise RuntimeError("no pointer")

    wmain, page, moved = _move_out(app_module, monkeypatch, lambda: False, under=broken)

    assert wmain.move_out_after_drag(page) is False

    assert moved == [page] and wmain.joined == []


def test_the_notebook_is_asked_when_the_bar_cannot_be_read(app_module, monkeypatch):
    """A bar that cannot be read counts as no bar, and the notebook decides."""

    def broken():
        raise RuntimeError("no pointer")

    wmain, page, moved = _move_out(app_module, monkeypatch, broken, under="other")

    assert wmain.move_out_after_drag(page) is False

    assert wmain.joined == [(page, wmain.other)] and moved == []


@pytest.mark.parametrize("under", ["own", "other", "none"])
def test_the_notebook_is_not_asked_when_the_pointer_is_on_a_bar(app_module, monkeypatch, under):
    asked = []
    wmain, page, moved = _move_out(app_module, monkeypatch, lambda: True, under=under)
    answer = wmain.notebook_under_pointer
    wmain.notebook_under_pointer = lambda: asked.append(under) or answer()

    assert wmain.move_out_after_drag(page) is False

    assert asked == [] and moved == [] and wmain.joined == []


@pytest.mark.parametrize(
    ("under", "read"),
    [
        ("main", "449,2 of 899x5, on a bar True"),
        ("other", "no bar read, on a bar False"),
        (None, "no bar read, on a bar False"),
    ],
)
def test_what_was_read_of_the_pointer_is_traced(app_module, monkeypatch, drag_trace, under, read):
    wmain, _ = _bars(app_module, monkeypatch, SplitPaned(pointer=(449, 2)), under=under)

    wmain.pointer_on_split_bar()

    word = under or "none"
    assert (
        f"pointer_on_split_bar: window under the pointer is {word}, {read}" in drag_trace.getvalue()
    )


def test_each_bar_read_is_traced_in_pixels(app_module, monkeypatch, drag_trace):
    inner = SplitPaned(pointer=(30, 7))
    outer = SplitPaned(pointer=(449, 200))
    outer.children = [PaneNotebook(), inner]
    wmain, _ = _bars(app_module, monkeypatch, outer)

    wmain.pointer_on_split_bar()

    assert "is main, 449,200 of 899x5; 30,7 of 899x5, on a bar False" in drag_trace.getvalue()


def test_a_tab_that_stays_is_traced_by_name_and_never_by_console(
    app_module, monkeypatch, drag_trace
):
    wmain, page, _ = _move_out(app_module, monkeypatch, lambda: True)
    page.terminal = types.SimpleNamespace(screen="secret-text")

    wmain.move_out_after_drag(page)

    text = drag_trace.getvalue()
    assert "move_out_after_drag: app01, drag is over" in text
    assert "move_out_after_drag: app01 stays, the pointer is on a bar" in text
    assert "secret-text" not in text


def test_a_tab_that_joins_from_a_bar_is_traced_by_name_and_never_by_console(
    app_module, monkeypatch, drag_trace
):
    wmain, page, _ = _move_out(app_module, monkeypatch, lambda: True, console=True)
    page.terminal = types.SimpleNamespace(screen="secret-text")

    wmain.move_out_after_drag(page)

    text = drag_trace.getvalue()
    assert "move_out_after_drag: app01, drag is over" in text
    assert (
        "move_out_after_drag: app01 joins notebook 3, the main window's pane in use, "
        "the pointer is on a bar"
    ) in text
    assert "stays" not in text
    assert "secret-text" not in text


@pytest.mark.parametrize(
    ("under", "said"),
    [
        ("own", "move_out_after_drag: app01 stays, the pointer is over its own notebook 1"),
        ("other", "move_out_after_drag: app01 joins notebook 2, which is under the pointer"),
        (
            "none",
            "move_out_after_drag: app01 moves to a window, the pointer is over no console notebook",
        ),
    ],
)
def test_a_tab_put_by_its_notebook_is_traced_by_name_and_never_by_console(
    app_module, monkeypatch, drag_trace, under, said
):
    wmain, page, _ = _move_out(app_module, monkeypatch, lambda: False, under=under)
    page.terminal = types.SimpleNamespace(screen="secret-text")

    wmain.move_out_after_drag(page)

    text = drag_trace.getvalue()
    assert "move_out_after_drag: app01, drag is over" in text
    assert said in text
    assert "on a bar" not in text
    assert "secret-text" not in text


@pytest.mark.parametrize(
    ("over", "at", "read"),
    [
        ("main", (300, 100), "window under the pointer is main, pointer at 300,100, notebook 1"),
        ("main", (300, 400), "window under the pointer is main, pointer at 300,400, notebook 2"),
        ("main", (300, 355), "window under the pointer is main, pointer at 300,355, notebook none"),
        (
            "console 2",
            (10, 50),
            "window under the pointer is console window 2, pointer at 10,50, notebook 4",
        ),
        ("other", (10, 50), "window under the pointer is other, no position read, notebook none"),
        (None, (10, 50), "window under the pointer is none, no position read, notebook none"),
    ],
)
def test_what_was_read_of_the_notebooks_is_traced(
    app_module, monkeypatch, drag_trace, over, at, read
):
    wmain, _, _ = _pointed(app_module, monkeypatch, over=over, at=at)
    for notebook in wmain.console_side().children:
        notebook.pages = [
            types.SimpleNamespace(terminal=types.SimpleNamespace(screen="secret-text"))
        ]

    wmain.notebook_under_pointer()

    text = drag_trace.getvalue()
    assert f"notebook_under_pointer: {read}" in text
    assert "secret-text" not in text


def test_the_pointer_fakes_match_real_gtk():
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk

    assert hasattr(HandleWindow, "get_device_position")
    assert hasattr(Gdk.Window, "get_device_position")
    assert hasattr(UnderPointer, "get_toplevel") and hasattr(Gdk.Window, "get_toplevel")
    assert hasattr(FakePointer, "get_window_at_position")
    assert hasattr(Gdk.Device, "get_window_at_position")
    assert hasattr(Gdk.Display, "get_default_seat") and hasattr(Gdk.Seat, "get_pointer")
    assert hasattr(Gtk.Widget, "get_display") and hasattr(Gtk.Widget, "get_window")
    for fake in (SplitPaned, PaneNotebook):
        assert hasattr(fake, "get_children")
    assert hasattr(Gtk.Container, "get_children")
    # What `notebook_under_pointer` asks of a toplevel, a window of GCM's and a notebook (#538).
    assert hasattr(Toplevel, "get_device_position")
    for name in ("get_display", "get_window", "translate_coordinates"):
        assert hasattr(PointerWindow, name) and hasattr(Gtk.Widget, name), name
    for name in ("get_allocated_width", "get_allocated_height"):
        assert hasattr(PointerNotebook, name) and hasattr(Gtk.Widget, name), name
    assert issubclass(Gtk.Notebook, Gtk.Container) and issubclass(Gtk.Window, Gtk.Container)


# -- file:line links (#23) --------------------------------------------------


@pytest.mark.parametrize(
    ("match", "expected"),
    [
        ("src/app.py:42", ("src/app.py", 42, 0)),
        ("src/app.py:42:7", ("src/app.py", 42, 7)),
        ("/abs/mod.rs:1234:56", ("/abs/mod.rs", 1234, 56)),
        ("  padded.py:3  ", ("padded.py", 3, 0)),
        ("no-line.py", None),
        ("", None),
        (None, None),
    ],
)
def test_parse_file_location(app_module, match, expected):
    assert app_module.parse_file_location(match) == expected


class LocationTerminal:
    def __init__(self, host=None, cwd_uri=None, pgid_cwd=None):
        self.host = host
        self._cwd_uri = cwd_uri
        self._pgid_cwd = pgid_cwd

    def get_current_directory_uri(self):
        return self._cwd_uri

    def get_pty(self):
        return types.SimpleNamespace(get_fd=lambda: 7) if self._pgid_cwd else None


def test_terminal_is_local_only_for_a_shell_session(app_module):
    """A path printed by a remote host does not exist here."""
    assert app_module.terminal_is_local(LocationTerminal(LogHost(name="local", host=""))) is True
    assert (
        app_module.terminal_is_local(LocationTerminal(LogHost(name="w", host="10.0.0.5"))) is False
    )
    assert app_module.terminal_is_local(LocationTerminal(None)) is False


def test_working_directory_prefers_osc7(app_module, monkeypatch, _real_uri_decoding):
    terminal = LocationTerminal(cwd_uri="file:///srv/from%20osc7", pgid_cwd="/other")
    monkeypatch.setattr(app_module.os, "tcgetpgrp", lambda fd: 123)
    monkeypatch.setattr(app_module.os, "readlink", lambda p: "/other")

    assert app_module.terminal_working_directory(terminal) == "/srv/from osc7"


def test_working_directory_falls_back_to_the_pty_process(app_module, monkeypatch):
    """Measured: bash emits no OSC 7 by default, so this is the path that actually runs."""
    terminal = LocationTerminal(cwd_uri=None, pgid_cwd="/srv/work")
    monkeypatch.setattr(app_module.os, "tcgetpgrp", lambda fd: 123)
    monkeypatch.setattr(app_module.os, "readlink", lambda p: "/srv/work")

    assert app_module.terminal_working_directory(terminal) == "/srv/work"


def test_working_directory_is_none_without_a_pty(app_module):
    assert app_module.terminal_working_directory(LocationTerminal()) is None


def test_build_editor_command_prefers_the_configured_template(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", "code --goto {file}:{line}:{col}")

    assert app_module.build_editor_command("/tmp/x.py", 42, 7) == [
        "code",
        "--goto",
        "/tmp/x.py:42:7",
    ]


def test_build_editor_command_uses_editor_with_the_plus_line_convention(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", "")
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setenv("EDITOR", "vim")

    assert app_module.build_editor_command("/tmp/x.py", 42, 7) == ["vim", "+42", "/tmp/x.py"]


def test_build_editor_command_falls_back_to_xdg_open(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", "")
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.delenv("EDITOR", raising=False)

    assert app_module.build_editor_command("/tmp/x.py", 42, 7) == ["xdg-open", "/tmp/x.py"]


# A folder of each kind that split the path wrongly, or lost a character of it, where the
# template was filled in before it was split (#683). `{archive}` and `-old` alone were never
# wrong, so each has a space as well.
FOLDERS_THAT_BROKE_A_PATH = [
    pytest.param("My Project", id="a-space"),
    pytest.param("it's", id="an-apostrophe"),
    pytest.param("a\\b", id="a-backslash"),
    pytest.param('Notes "old"', id="double-quotes"),
    pytest.param('13" screens', id="an-inch-mark"),
    pytest.param("two\nlines", id="a-newline"),
    pytest.param("{archive} 2024", id="braces"),
    pytest.param("-old stuff", id="a-leading-dash"),
]


@pytest.mark.parametrize("folder", FOLDERS_THAT_BROKE_A_PATH)
def test_build_editor_command_keeps_a_path_in_one_argument(app_module, monkeypatch, folder):
    """A space ended its argument, an apostrophe or a double quote opened a quote, and a
    backslash was lost, for the path went into the template before the split."""
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", "code --goto {file}:{line}:{col}")
    path = f"/home/me/{folder}/app.py"

    assert app_module.build_editor_command(path, 42, 7) == ["code", "--goto", f"{path}:42:7"]


def test_build_editor_command_keeps_a_path_in_one_argument_inside_the_templates_quotes(
    app_module, monkeypatch
):
    """The quotes people put round {file} to get round this bug: an apostrophe in the path
    still ended them."""
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", "code --goto '{file}':{line}")
    path = "/home/me/it's/app.py"

    assert app_module.build_editor_command(path, 42, 7) == ["code", "--goto", f"{path}:42"]


PLAIN_PATH = "/home/me/src/app.py"

# Templates that gave these arguments before the path stayed in one, for a path with nothing
# in it that the split read. Each still gives them.
TEMPLATES_THAT_WORKED = [
    pytest.param(
        "code --goto {file}:{line}:{col}",
        ["code", "--goto", f"{PLAIN_PATH}:42:7"],
        id="bare",
    ),
    pytest.param(
        "code --goto '{file}:{line}:{col}'",
        ["code", "--goto", f"{PLAIN_PATH}:42:7"],
        id="in-single-quotes",
    ),
    pytest.param(
        'code --goto "{file}:{line}:{col}"',
        ["code", "--goto", f"{PLAIN_PATH}:42:7"],
        id="in-double-quotes",
    ),
    pytest.param(
        "code --goto '{file}':{line}:{col}",
        ["code", "--goto", f"{PLAIN_PATH}:42:7"],
        id="quotes-round-the-file-alone",
    ),
    pytest.param("gvim +{line} {file}", ["gvim", "+42", PLAIN_PATH], id="plus-line"),
    pytest.param(
        "vim '+call cursor({line},{col})' {file}",
        ["vim", "+call cursor(42,7)", PLAIN_PATH],
        id="a-quoted-command",
    ),
    pytest.param(
        "ed --at={line:03d} {file}", ["ed", "--at=042", PLAIN_PATH], id="a-format-with-zeros"
    ),
    pytest.param(
        "ed --at={line:>05} {file}", ["ed", "--at=00042", PLAIN_PATH], id="a-format-aligned"
    ),
    pytest.param(
        "ed '--json={{\"line\": {line}}}' {file}",
        ["ed", '--json={"line": 42}', PLAIN_PATH],
        id="json-in-doubled-braces",
    ),
    pytest.param(
        "ed {{{file}}} {file}",
        ["ed", f"{{{PLAIN_PATH}}}", PLAIN_PATH],
        id="a-brace-round-the-path",
    ),
    pytest.param("ed ' two  spaces ' {file}", ["ed", " two  spaces ", PLAIN_PATH], id="spaces"),
    pytest.param("ed '' {file}", ["ed", "", PLAIN_PATH], id="an-empty-word"),
    pytest.param("ed a\\ b {file}", ["ed", "a b", PLAIN_PATH], id="an-escaped-space"),
    pytest.param(
        "ed\t{file}\n{line}", ["ed", PLAIN_PATH, "42"], id="a-tab-and-a-newline-between-words"
    ),
    pytest.param(
        "'/opt/My Editor/bin/ed' {file}:{line}",
        ["/opt/My Editor/bin/ed", f"{PLAIN_PATH}:42"],
        id="a-quoted-editor-path",
    ),
    pytest.param("ed {file!s} {line!s}", ["ed", PLAIN_PATH, "42"], id="the-str-conversion"),
    # The split used to take the quotes `!r` and `!a` put round the path off again.
    pytest.param("ed {file!r}:{line}", ["ed", f"{PLAIN_PATH}:42"], id="the-repr-conversion"),
    pytest.param("ed {file!a}", ["ed", PLAIN_PATH], id="the-ascii-conversion"),
    pytest.param(
        'sh -c "vi +{line} {file!r}"',
        ["sh", "-c", f"vi +42 '{PLAIN_PATH}'"],
        id="the-repr-conversion-in-a-script",
    ),
    pytest.param(
        'sh -c \'vi "+$1" "$2"\' sh {line} {file}',
        ["sh", "-c", 'vi "+$1" "$2"', "sh", "42", PLAIN_PATH],
        id="a-script-given-arguments",
    ),
]


@pytest.mark.parametrize(("template", "expected"), TEMPLATES_THAT_WORKED)
def test_build_editor_command_gives_a_template_that_worked_the_same_arguments(
    app_module, monkeypatch, template, expected
):
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", template)

    assert app_module.build_editor_command(PLAIN_PATH, 42, 7) == expected


def test_build_editor_command_keeps_the_arguments_of_an_editor_variable(app_module, monkeypatch):
    """Not affected by #683, which holds the path apart from what the variable says."""
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", "")
    monkeypatch.delenv("VISUAL", raising=False)
    monkeypatch.setenv("EDITOR", "emacsclient -n -a 'emacs -nw'")
    path = "/home/me/My Project/app.py"

    assert app_module.build_editor_command(path, 42, 7) == [
        "emacsclient",
        "-n",
        "-a",
        "emacs -nw",
        "+42",
        path,
    ]


@pytest.fixture
def _spawned(monkeypatch, app_module):
    calls = []
    monkeypatch.setattr(app_module.subprocess, "Popen", lambda cmd, *a, **k: calls.append(cmd))
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", "ed {file} {line}")
    return calls


def test_open_file_location_resolves_a_relative_path(tmp_path, app_module, monkeypatch, _spawned):
    (tmp_path / "app.py").write_text("x\n")
    terminal = LocationTerminal(LogHost(name="local", host=""), pgid_cwd=str(tmp_path))
    monkeypatch.setattr(app_module.os, "tcgetpgrp", lambda fd: 1)
    monkeypatch.setattr(app_module.os, "readlink", lambda p: str(tmp_path))

    assert app_module.Wmain.open_file_location(None, terminal, "app.py:42") is True
    assert _spawned == [["ed", str(tmp_path / "app.py"), "42"]]


def test_open_file_location_skips_remote_sessions(tmp_path, app_module, _spawned):
    (tmp_path / "app.py").write_text("x\n")
    terminal = LocationTerminal(LogHost(name="w", host="10.0.0.5"))

    result = app_module.Wmain.open_file_location(None, terminal, f"{tmp_path / 'app.py'}:42")

    assert result is False
    assert _spawned == []


def test_open_file_location_skips_a_path_that_does_not_exist(tmp_path, app_module, _spawned):
    terminal = LocationTerminal(LogHost(name="local", host=""))

    result = app_module.Wmain.open_file_location(None, terminal, f"{tmp_path / 'gone.py'}:42")

    assert result is False
    assert _spawned == []


def test_open_file_location_ignores_a_non_location_match(app_module, _spawned):
    terminal = LocationTerminal(LogHost(name="local", host=""))

    assert app_module.Wmain.open_file_location(None, terminal, "not-a-location") is False
    assert _spawned == []


@pytest.fixture
def _said(monkeypatch, app_module):
    """What `msgbox` is given, as (text, detail), with `_` the msgid whatever the locale."""
    said: list[tuple[str, str]] = []
    monkeypatch.setattr(app_module, "_", lambda text: text)
    monkeypatch.setattr(
        app_module, "msgbox", lambda text, parent=None, detail="": said.append((text, detail))
    )
    return said


EDITOR_COMMANDS_THAT_CANNOT_BE_READ = [
    pytest.param("code --goto '{file}:{line}", id="an-open-quote"),
    pytest.param("code {file} \\", id="a-trailing-backslash"),
    pytest.param("code --goto {file}:{line}:{column}", id="a-name-that-is-no-field"),
    pytest.param("code {file} {", id="a-lone-opening-brace"),
    pytest.param("code {file} }", id="a-lone-closing-brace"),
    pytest.param("code {}", id="no-name"),
    pytest.param("code {0}", id="a-number"),
    pytest.param("code {file.name}", id="a-part-of-the-file"),
    pytest.param("code {file[0]}", id="an-index-of-the-file"),
    pytest.param("code {line:{width}}", id="a-name-inside-a-format"),
    pytest.param("code {line:z}", id="a-format-the-line-cannot-take"),
]


@pytest.mark.parametrize("template", EDITOR_COMMANDS_THAT_CANNOT_BE_READ)
def test_open_file_location_says_so_where_the_template_cannot_be_read(
    tmp_path, app_module, monkeypatch, caplog, _spawned, _said, template
):
    """One message, with the template and what it can use; nothing is started, and the log
    gets a line with no traceback to print on standard error (#683)."""
    (tmp_path / "app.py").write_text("x\n")
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", template)
    terminal = LocationTerminal(LogHost(name="local", host=""))

    with caplog.at_level(logging.WARNING, logger="gnome_connection_manager"):
        result = app_module.Wmain.open_file_location(None, terminal, f"{tmp_path / 'app.py'}:42")

    assert result is False
    assert _spawned == []
    assert _said == [
        ("Cannot open the editor", f"Editor command: {template}\n\n{EDITOR_COMMAND_HELP}")
    ]
    [record] = caplog.records
    assert record.exc_info is None
    assert record.getMessage().startswith("The editor command cannot be read: ")
    assert "Traceback" not in caplog.text


@pytest.mark.parametrize(
    ("variables", "named"),
    [
        pytest.param({"VISUAL": 'vi "x', "EDITOR": "vim"}, "VISUAL", id="visual"),
        pytest.param(
            {"VISUAL": "", "EDITOR": 'vi "x'}, "EDITOR", id="editor-where-visual-is-empty"
        ),
        pytest.param({"EDITOR": 'vi "x'}, "EDITOR", id="editor-where-visual-is-not-set"),
    ],
)
def test_open_file_location_says_so_where_an_editor_variable_cannot_be_read(
    tmp_path, app_module, monkeypatch, _spawned, _said, variables, named
):
    """The variable that was read, and its value, as the template is named in its message."""
    (tmp_path / "app.py").write_text("x\n")
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", "")
    for variable in ("VISUAL", "EDITOR"):
        monkeypatch.delenv(variable, raising=False)
    for variable, value in variables.items():
        monkeypatch.setenv(variable, value)
    terminal = LocationTerminal(LogHost(name="local", host=""))

    result = app_module.Wmain.open_file_location(None, terminal, f"{tmp_path / 'app.py'}:42")

    assert result is False
    assert _spawned == []
    assert _said == [
        ("Cannot open the editor", f"${named}: {variables[named]}\n\n{EDITOR_COMMAND_HELP}")
    ]


def test_open_file_location_shows_an_argument_with_a_space_as_one_where_the_editor_will_not_start(
    tmp_path, app_module, monkeypatch, _said
):
    """The command joined with spaces read as two arguments for a path with a space (#683)."""
    folder = tmp_path / "My Project"
    folder.mkdir()
    (folder / "app.py").write_text("x\n")
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", "ed {file} {line}")

    def gone(command, *args, **kwargs):
        raise FileNotFoundError(command[0])

    monkeypatch.setattr(app_module.subprocess, "Popen", gone)
    terminal = LocationTerminal(LogHost(name="local", host=""))

    result = app_module.Wmain.open_file_location(None, terminal, f"{folder / 'app.py'}:42")

    assert result is False
    assert _said == [(f"Cannot open the editor\ned '{folder / 'app.py'}' 42", "")]


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="runs a #!/bin/sh script, which needs a POSIX shell and the executable bit",
)
def test_open_file_location_starts_a_real_editor_with_the_path_whole(
    tmp_path, app_module, monkeypatch, _said
):
    """A stand-in editor, a script that writes each argument it is given and a NUL after it,
    started by GCM for a file under a folder named with a space and an apostrophe (#683)."""
    marks = tmp_path / "arguments"
    editor = tmp_path / "editor"
    editor.write_text(
        f'#!/bin/sh\nfor argument in "$@"; do printf "%s\\0" "$argument"; done > "{marks}"\n'
    )
    editor.chmod(0o755)
    folder = tmp_path / "Ana's Project"
    folder.mkdir()
    (folder / "app.py").write_text("x\n")
    monkeypatch.setattr(
        app_module.conf,
        "EDITOR_COMMAND",
        f"{shlex.quote(str(editor))} --goto {{file}}:{{line}}:{{col}}",
    )
    # What a traceback prints is a relative path, found from the console's folder.
    monkeypatch.setattr(app_module, "terminal_working_directory", lambda terminal: str(folder))
    started: list[subprocess.Popen[bytes]] = []
    start = subprocess.Popen

    def popen(command, *args, **kwargs):
        started.append(start(command, *args, **kwargs))
        return started[-1]

    monkeypatch.setattr(app_module.subprocess, "Popen", popen)
    terminal = LocationTerminal(LogHost(name="local", host=""))

    assert app_module.Wmain.open_file_location(None, terminal, "app.py:42:7") is True

    [process] = started
    assert process.wait(timeout=30) == 0
    given = [os.fsdecode(argument) for argument in marks.read_bytes().split(b"\0")[:-1]]
    assert given == ["--goto", f"{folder / 'app.py'}:42:7"]
    assert _said == []


def test_file_pattern_is_registered_as_a_match(app_module):
    source = Path(app_module.__file__).read_text()
    body = source.split("def registerUrlRegexes", 1)[1].split("\n    def ", 1)[0]

    assert "urlregex.FILE_LINE" in body
    assert "terminal.tag_file" in body


class ClickTerminal:
    def __init__(self, match, tag, tag_file):
        self._match = match
        self._tag = tag
        self.tag_file = tag_file
        self.tag_url = "url"
        self.tag_email = "email"

    def match_check_event(self, event):
        return self._match, self._tag


def _ctrl_click_event(app_module):
    return types.SimpleNamespace(
        type=app_module.Gdk.EventType.BUTTON_PRESS,
        button=1,
        get_state=lambda: 1,  # conftest maps CONTROL_MASK to 1
    )


def test_ctrl_click_on_a_file_match_opens_it(app_module, monkeypatch):
    """Without this the match is registered, shows a pointer, and does nothing."""
    opened = []
    monkeypatch.setattr(
        app_module.Wmain,
        "open_file_location",
        lambda self, term, match: opened.append(match) or True,
        raising=False,
    )
    wmain = object.__new__(app_module.Wmain)
    terminal = ClickTerminal("src/app.py:42", "file", "file")

    assert wmain.on_terminal_click(terminal, _ctrl_click_event(app_module)) is True
    assert opened == ["src/app.py:42"]


def _ctrl_click(app_module, monkeypatch, match, tag, hyperlink=None):
    """What a Ctrl+click on `match` hands the browser, and what it hands the file handler."""
    opened = []
    browsed: list[str] = []
    monkeypatch.setattr(
        app_module.Wmain,
        "open_file_location",
        lambda self, term, match: opened.append(match),
        raising=False,
    )
    monkeypatch.setattr(app_module, "open_in_browser", browsed.append)

    def show_uri(*args):
        # As it does where GIO finds no browser, which is what a link hit (#232).
        raise RuntimeError("Operation not supported")

    monkeypatch.setattr(app_module.Gtk, "show_uri", show_uri, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = ClickTerminal(match, tag, "file")
    terminal.hyperlink_check_event = lambda e: hyperlink
    terminal.get_parent = lambda: types.SimpleNamespace(
        get_parent=lambda: types.SimpleNamespace(
            get_nth_page=lambda i: None, get_current_page=lambda: 0
        )
    )
    wmain.on_tab_focus = lambda *a: None

    wmain.on_terminal_click(terminal, _ctrl_click_event(app_module))
    return browsed, opened


def test_ctrl_click_on_a_url_does_not_go_to_the_file_handler(app_module, monkeypatch):
    browsed, opened = _ctrl_click(app_module, monkeypatch, "www.example.com", "url")

    assert opened == []
    assert browsed == ["http://www.example.com"]


@pytest.mark.parametrize(
    ("match", "tag", "hyperlink", "expected"),
    [
        ("https://example.test/page", "direct", None, "https://example.test/page"),
        ("www.example.test/path", "url", None, "http://www.example.test/path"),
        # mailto:, not mailto://: a URI parser reads what follows // as a user at a host,
        # and finds no address where mailto: keeps them.
        ("user@example.test", "email", None, "mailto:user@example.test"),
        ("mailto:user@example.test", "email", None, "mailto:user@example.test"),
        # The pattern takes the prefix in any case; open_in_browser lowers a scheme.
        ("MAILTO:user@example.test", "email", None, "MAILTO:user@example.test"),
        # A hyperlink a program printed with OSC 8, on text no pattern matches.
        (None, None, "https://osc8.example.test/x", "https://osc8.example.test/x"),
    ],
)
def test_ctrl_click_opens_a_link_through_xdg_open(
    app_module, monkeypatch, match, tag, hyperlink, expected
):
    """Through open_in_browser, never Gtk.show_uri, which raised under WSLg (#232).

    Measured with real Ctrl+clicks on each of these in a GCM terminal under Xvfb, with
    GIO finding no browser: Gtk.show_uri raised "Operation not supported" for every one
    and nothing opened, where xdg-open reached the browser, and the mail client for the
    addresses.
    """
    browsed, opened = _ctrl_click(app_module, monkeypatch, match, tag, hyperlink)

    assert browsed == [expected]
    assert opened == []


def test_ctrl_click_on_nothing_opens_nothing(app_module, monkeypatch):
    browsed, opened = _ctrl_click(app_module, monkeypatch, None, None)

    assert browsed == []
    assert opened == []


@pytest.mark.filterwarnings("ignore:Vte.Terminal.match_check is deprecated")
@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real terminal")
def test_file_line_pattern_matches_only_real_locations():
    """The pattern must require both an extension and a line number.

    Without the line number every bare word matches; without the extension "host:22"
    does. Checked against real PCRE2 through VTE, since that is what compiles it.
    """
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    gi.require_version("Vte", "2.91")
    from gi.repository import Gtk, Vte

    from gnome_connection_manager.utils import urlregex

    def settle(seconds=0.6):
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            while Gtk.events_pending():
                Gtk.main_iteration_do(False)
            time.sleep(0.01)

    window = Gtk.Window()
    terminal = Vte.Terminal()
    window.add(terminal)
    window.show_all()
    settle()  # the terminal has no grid until it is realised

    regex = Vte.Regex.new_for_match(
        urlregex.FILE_LINE, len(urlregex.FILE_LINE), urlregex.PCRE2_FLAGS
    )
    tag = terminal.match_add_regex(regex, 0)

    should_match = ["src/app.py:42", "src/app.py:42:7", "./rel/f.ts:10", "/abs/m.rs:1:2"]
    should_not = ["file.py", "host:22", "192.168.1.10:8080", "plain words", "app.py:"]
    for line in should_match + should_not:
        terminal.feed((line + "\r\n").encode())
    settle()

    def matched(row, text):
        for col in range(len(text)):
            found = terminal.match_check(col, row)
            if found and found[0] and found[1] == tag:
                return found[0]
        return None

    for row, text in enumerate(should_match):
        assert matched(row, text) == text, f"{text!r} should match"
    for offset, text in enumerate(should_not):
        row = len(should_match) + offset
        assert matched(row, text) is None, f"{text!r} should not match"

    window.destroy()


# -- buffer viewer (#24) ----------------------------------------------------


class BufferTerminal:
    """Rows numbered the way VTE 0.76 numbers them, each point measured (#179).

    Row numbers count from the start of the session and carry on once the oldest rows
    are dropped, so the rows held start at `first`, not 0. The cursor is reported in
    those numbers. The vertical adjustment is not: it runs from 0 to the number of rows
    held, counted down to the bottom of the screen. get_text_range_format answers every
    row it is asked for, and a row VTE does not hold, on either side, comes back as an
    empty line. `screen` is what get_text_format answers, per format.
    """

    def __init__(self, app_module, held=(), first=0, cursor=None, rows=24, top=None, screen=None):
        self._formats = app_module.Vte.Format
        self.held = list(held)
        self.first = first
        after = first + len(self.held)
        self.cursor = after - 1 if cursor is None else cursor
        self.rows = rows
        # The screen's top row. By default the screen ends with the last row held.
        self.top = max(first, after - rows) if top is None else top
        self.screen = screen or {}
        self.range_calls = []
        self.screen_calls = []
        self.selected = []

    def _name(self, fmt):
        return "html" if fmt == self._formats.HTML else "text"

    def get_cursor_position(self):
        return 0, self.cursor

    def get_row_count(self):
        return self.rows

    def get_vadjustment(self):
        upper = self.top + self.rows - self.first
        return types.SimpleNamespace(get_lower=lambda: 0, get_upper=lambda: upper)

    def get_text_range_format(self, fmt, srow, scol, erow, ecol):
        self.range_calls.append((self._name(fmt), srow, scol, erow, ecol))
        text = "".join(
            (self.held[row - self.first] if 0 <= row - self.first < len(self.held) else "") + "\n"
            for row in range(srow, erow)
        )
        return f"<pre>{text}</pre>" if self._name(fmt) == "html" else text

    def get_text_format(self, fmt):
        self.screen_calls.append(self._name(fmt))
        return self.screen.get(self._name(fmt), "")

    def select_all(self):
        self.selected.append("all")


def test_buffer_terminal_fake_matches_real_vte_api():
    """Guards against the fake offering methods Vte.Terminal lacks."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Vte", "2.91")
    from gi.repository import Vte

    for name in (
        "get_cursor_position",
        "get_row_count",
        "get_vadjustment",
        "get_text_range_format",
        "get_text_format",
        "select_all",
    ):
        assert hasattr(BufferTerminal, name), f"fake is missing {name}"
        assert hasattr(Vte.Terminal, name), f"Vte.Terminal has no {name}"


def test_buffer_text_fake_matches_real_gtk_api():
    """Guards against the fake buffer and its iterator offering methods GTK lacks, as the
    terminal's guard above does: a fake that offers what the real widget does not is how
    #30 and #41 shipped. `render_styled` now asks for `get_start_iter` and `apply_tag`, and
    moves its iterators with `set_offset` (#637)."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for fake, real in ((FakeTextBuffer, Gtk.TextBuffer), (FakeTextIter, Gtk.TextIter)):
        offered = [name for name in vars(fake) if not name.startswith("_")]
        assert offered, f"{fake.__name__} offers nothing to check"
        for name in offered:
            assert hasattr(real, name), f"{real.__name__} has no {name}"
    assert {"get_start_iter", "apply_tag"} <= set(vars(FakeTextBuffer))
    assert "set_offset" in vars(FakeTextIter)


# 12000 lines printed into a 10000-row buffer, as measured for #179: rows 0..2001 have
# been dropped, and the prompt is on row 12001, the bottom of a 46-row screen.
OVERFLOWED = [str(n) for n in range(2002, 12001)] + ["$"]


def test_buffer_text_reads_every_row_before_any_is_dropped(app_module):
    terminal = BufferTerminal(app_module, held=["a", "b", "c", ""])

    assert app_module.terminal_buffer_text(terminal) == "a\nb\nc"


def test_buffer_text_keeps_the_newest_rows_once_the_oldest_are_dropped(app_module):
    """The adjustment read 0..10000 with the cursor on row 12001. Taken as row numbers it
    gave 2002 empty lines, then 2002..9999, and nothing newer -- the screen included."""
    terminal = BufferTerminal(app_module, held=OVERFLOWED, first=2002, rows=46)

    assert app_module.terminal_buffer_text(terminal) == "\n".join(OVERFLOWED)


def test_buffer_text_keeps_rows_below_the_cursor(app_module):
    """A program drawing under its prompt -- an agent CLI's footer below its input box --
    leaves the cursor above the last row held."""
    held = OVERFLOWED + ["y", "z", ""]
    terminal = BufferTerminal(app_module, held=held, first=2002, cursor=12001, rows=46)

    assert app_module.terminal_buffer_text(terminal) == "\n".join(held).rstrip()


def test_buffer_text_starts_at_the_oldest_row_with_the_prompt_at_the_top(app_module):
    """After a clear the prompt is on the screen's top row, and the rows held begin up to
    a screen later than the cursor alone allows for. The empty lines VTE answers for the
    rows in between must not open the text."""
    cursor = 2002 + len(OVERFLOWED) - 1
    terminal = BufferTerminal(app_module, held=OVERFLOWED, first=2002, rows=46, top=cursor)

    assert app_module.terminal_buffer_text(terminal) == "\n".join(OVERFLOWED)


def test_buffer_html_reads_exactly_the_rows_the_text_does(app_module):
    """The styled viewer trims empty lines at the end but not at the start, so the HTML
    is read over the rows the text found, not over the window around them."""
    cursor = 2002 + len(OVERFLOWED) - 1
    terminal = BufferTerminal(app_module, held=OVERFLOWED, first=2002, rows=46, top=cursor)

    html = app_module.terminal_buffer_html(terminal)

    assert html == "<pre>" + "\n".join(OVERFLOWED) + "\n</pre>"
    assert terminal.range_calls[-1] == ("html", 2002, 0, 2002 + len(OVERFLOWED), 0)


def test_buffer_text_never_disturbs_the_selection(app_module):
    """select_all()+get_text_selected_full() would work, but destroys the user's selection."""
    terminal = BufferTerminal(app_module, held=OVERFLOWED, first=2002, rows=46)

    app_module.terminal_buffer_text(terminal)
    app_module.terminal_buffer_html(terminal)

    assert terminal.selected == []


def test_buffer_text_falls_back_to_the_visible_screen(app_module):
    """With nothing readable in the range, the visible screen is all there is."""
    terminal = BufferTerminal(app_module, held=["   ", "  ", ""], screen={"text": "ALT-0\nALT-1\n"})

    assert app_module.terminal_buffer_text(terminal) == "ALT-0\nALT-1"


def test_buffer_text_handles_a_tuple_return(app_module):
    """Older VTE returns (text, attrs) from the range call."""
    terminal = BufferTerminal(app_module, held=["x", "y"])
    terminal.get_text_range_format = lambda *a: ("x\ny\n", None)

    assert app_module.terminal_buffer_text(terminal) == "x\ny"


# -- the viewer must not go blank on the alternate screen (#107) -------------
#
# The range used to come back as empty rows on the alternate screen, and these fall
# throughs to the visible screen kept the viewer from going blank. The cause was #179:
# the range was asked for by the adjustment's numbers, which miss every row of the
# alternate screen. Asked for by the cursor's, the range holds that screen (the real-VTE
# test below). The fall through stays for a range with nothing readable in it.

# What VTE hands back for a range of empty rows: markup around nothing but newlines.
BLANK_ROWS_HTML = "<pre>\n\n\n\n</pre>"
ALT_SCREEN_HTML = '<pre><font color="#00C000">ALT row</font>\n</pre>'


def test_buffer_html_falls_back_to_the_visible_screen(app_module):
    """Its text twin falls through here too; without it the viewer rendered a
    full-screen application as a page of empty rows."""
    terminal = BufferTerminal(app_module, held=["", "", "", ""], screen={"html": ALT_SCREEN_HTML})

    assert app_module.terminal_buffer_html(terminal) == ALT_SCREEN_HTML


def test_buffer_html_keeps_the_range_when_it_carries_text(app_module):
    """The scrollback is the point of the viewer; the screen is only the fallback."""
    terminal = BufferTerminal(
        app_module, held=["scrollback line"], screen={"html": ALT_SCREEN_HTML}
    )

    assert app_module.terminal_buffer_html(terminal) == "<pre>scrollback line\n</pre>"
    assert terminal.screen_calls == [], "the screen must not be read when rows exist"


def test_buffer_html_and_text_agree_when_the_range_is_blank(app_module):
    """The two exports promise the same rows and differ only in attributes."""
    terminal = BufferTerminal(
        app_module,
        held=["", "", "", ""],
        screen={"html": ALT_SCREEN_HTML, "text": "ALT row\n"},
    )

    html = app_module.terminal_buffer_html(terminal)
    runs = app_module.vtehtml.parse_vte_html(html)

    assert app_module.vtehtml.plain_text(runs).strip() == (
        app_module.terminal_buffer_text(terminal).strip()
    )


def test_buffer_html_returns_none_when_nothing_has_text(app_module):
    """A genuinely empty terminal must still let the caller fall back to plain text."""
    terminal = BufferTerminal(app_module, held=["", "", "", ""], screen={"html": ""})

    assert app_module.terminal_buffer_html(terminal) is None


def test_buffer_html_handles_a_tuple_return(app_module):
    """Older VTE returns (text, attrs) from the range call."""
    terminal = BufferTerminal(app_module, held=["x"])
    terminal.get_text_range_format = lambda *a: ("<pre>x\n</pre>", None)

    assert app_module.terminal_buffer_html(terminal) == "<pre>x\n</pre>"


class FakeTextIter:
    """What render_styled asks of a Gtk.TextIter: to be moved to a character offset."""

    def __init__(self):
        self.offset = 0

    def set_offset(self, offset):
        self.offset = offset


class FakeTextBuffer:
    """Enough Gtk.TextBuffer for render_styled."""

    def __init__(self):
        self.text = ""
        self.applied = []

    def get_start_iter(self):
        return FakeTextIter()

    def apply_tag(self, tag, start, end):
        self.applied.append((tag, start.offset, end.offset))

    def get_end_iter(self):
        return len(self.text)

    def insert(self, _end, text):
        self.text += text

    def insert_with_tags(self, _end, text, _tag):
        self.text += text

    def get_bounds(self):
        return 0, len(self.text)

    def get_text(self, start, end, _include_hidden):
        return self.text[start:end]

    def get_iter_at_offset(self, offset):
        return offset

    def delete(self, start, _end):
        self.text = self.text[:start]

    def create_tag(self, *_args, **_kwargs):
        return object()


def _viewer_for(app_module, html):
    viewer = object.__new__(app_module.BufferViewer)
    viewer.terminal = object()
    viewer.buffer = FakeTextBuffer()
    viewer._style_tags = {}
    return viewer


def test_render_styled_reports_failure_for_rows_with_no_text(app_module, monkeypatch):
    """A grid of blank rows parses into one whitespace run, and a run list is truthy --
    so testing the list instead of its text let a blank render shadow the fallback."""
    monkeypatch.setattr(app_module, "terminal_buffer_html", lambda _t: BLANK_ROWS_HTML)
    viewer = _viewer_for(app_module, BLANK_ROWS_HTML)

    assert viewer.render_styled() is False
    assert viewer.buffer.text == "", "a failed render must leave nothing behind"


def test_render_styled_renders_an_export_that_has_text(app_module, monkeypatch):
    monkeypatch.setattr(app_module, "terminal_buffer_html", lambda _t: ALT_SCREEN_HTML)
    viewer = _viewer_for(app_module, ALT_SCREEN_HTML)

    assert viewer.render_styled() is True
    assert viewer.buffer.text == "ALT row"


def test_show_buffer_viewer_opens_a_window_for_the_terminal(app_module, monkeypatch):
    made = []

    class FakeViewer:
        def __init__(self, controller, terminal, title):
            made.append((terminal, title))

        def show_all(self):
            made.append("shown")

    monkeypatch.setattr(app_module, "BufferViewer", FakeViewer)
    wmain = object.__new__(app_module.Wmain)
    tab = _tab_label(app_module)
    terminal = TitleTerminal("t", tab)

    wmain.show_buffer_viewer(terminal)

    assert made[0][0] is terminal
    assert "prod-web-01" in made[0][1]
    assert "shown" in made


def test_show_buffer_viewer_ignores_a_missing_terminal(app_module):
    wmain = object.__new__(app_module.Wmain)

    assert wmain.show_buffer_viewer(None) is None


def test_view_buffer_is_a_configurable_shortcut_in_a_menu(app_module):
    defaults = {command: key for command, _token, key in app_module.SHORTCUT_DEFAULTS}

    assert defaults["view_buffer"] == "CTRL+SHIFT+F"
    assert app_module.TERMINAL_ACTIONS["view_buffer"] == "view-buffer"
    assert "view-buffer" in _context_menu_actions(app_module)


def test_show_snippet_picker_ignores_a_missing_terminal(app_module):
    wmain = object.__new__(app_module.Wmain)

    assert wmain.show_snippet_picker(None) is None


def test_the_snippets_shortcut_opens_the_picker(app_module, monkeypatch):
    """Where the key reaches the terminal rather than its accelerator (#240)."""
    opened = []
    monkeypatch.setattr(
        app_module.Wmain,
        "show_snippet_picker",
        lambda self, term: opened.append(term),
        raising=False,
    )
    monkeypatch.setattr(app_module, "get_key_name", lambda event: "CTRL+SHIFT+P")
    monkeypatch.setattr(app_module, "shortcuts", {"CTRL+SHIFT+P": app_module._SNIPPETS})
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()

    wmain.on_terminal_keypress(terminal, object())

    assert opened == [terminal]


def test_the_console_window_shortcut_moves_the_terminals_tab(app_module, monkeypatch):
    """Where the key reaches the terminal rather than its accelerator (#255)."""
    moved = []
    monkeypatch.setattr(
        app_module.Wmain,
        "toggle_console_window",
        lambda self, page: moved.append(page),
        raising=False,
    )
    monkeypatch.setattr(app_module, "get_key_name", lambda event: "CTRL+SHIFT+M")
    monkeypatch.setattr(app_module, "shortcuts", {"CTRL+SHIFT+M": app_module._CONSOLE_WINDOW})
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()
    page = object()
    terminal.get_parent = lambda: page

    wmain.on_terminal_keypress(terminal, object())

    assert moved == [page]


class DraggingNotebook:
    """A notebook a tab is dragged from. The real Gtk.Notebook has each (checked below)."""

    def __init__(self, pages, backend):
        self.pages = pages
        self.current = 0
        # GCM knows the backend by the display's type name, measured on sway as
        # GdkWaylandDisplay.
        self.display = types.SimpleNamespace(__gtype__=types.SimpleNamespace(name=backend))

    def get_current_page(self):
        return self.current

    def get_nth_page(self, number):
        return self.pages[number]

    def get_display(self):
        return self.display


def test_dragging_fakes_match_real_gtk():
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for name in ("get_current_page", "get_nth_page", "get_display"):
        assert hasattr(DraggingNotebook, name), f"fake is missing {name}"
        assert hasattr(Gtk.Notebook, name), f"Gtk.Notebook has no {name}"


def test_a_console_notebook_watches_its_tab_drags(app_module):
    """Every console notebook is wired by this, so none misses one of the four (#255)."""
    wmain = object.__new__(app_module.Wmain)
    connected = []
    notebook = types.SimpleNamespace(connect=lambda *args: connected.append(args))

    wmain.watch_tab_drags(notebook)

    assert isinstance(notebook.trace_number, int)
    other = types.SimpleNamespace(connect=lambda *args: None)
    wmain.watch_tab_drags(other)
    assert other.trace_number == notebook.trace_number + 1
    assert connected == [
        ("page-added", wmain.on_notebook_page_added),
        ("page-removed", wmain.on_notebook_page_removed),
        ("page-reordered", wmain.on_notebook_page_reordered),
        ("create-window", wmain.on_notebook_create_window),
        ("drag-begin", wmain.on_notebook_drag_begin),
        ("drag-failed", wmain.on_notebook_drag_failed),
        ("drag-end", wmain.on_notebook_drag_end),
        ("button-press-event", wmain.on_notebook_button_press),
        ("button-release-event", wmain.on_notebook_button_release),
        ("motion-notify-event", wmain.on_notebook_motion),
    ]


BUTTON1 = 256  # Gdk.ModifierType.BUTTON1_MASK in real GDK; the conftest stub lacks it.


def _pointer_wmain(app_module, monkeypatch):
    monkeypatch.setattr(app_module.Gdk.ModifierType, "BUTTON1_MASK", BUTTON1, raising=False)
    wmain = object.__new__(app_module.Wmain)
    wmain.dragged_tab = None
    return wmain


def test_pointer_fakes_match_real_gdk():
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk

    assert int(Gdk.ModifierType.BUTTON1_MASK) == BUTTON1
    assert hasattr(Gdk.EventMotion, "state")
    assert hasattr(Gdk.EventButton, "button")


@pytest.mark.parametrize(
    ("dragged", "state", "swallowed"),
    [
        (object(), BUTTON1, True),
        (object(), BUTTON1 | 1, True),  # with Ctrl as well
        (object(), 0, False),  # button 1 not held
        (object(), 1, False),
        (None, BUTTON1, False),  # no drag on: a reorder, or any other motion
        (None, 0, False),
    ],
)
def test_notebook_motion_is_swallowed_only_during_a_drag(
    app_module, monkeypatch, dragged, state, swallowed
):
    """GTK begins no second drag from the motion of the first (#401, #406)."""
    wmain = _pointer_wmain(app_module, monkeypatch)
    wmain.dragged_tab = dragged

    event = types.SimpleNamespace(state=state)

    assert wmain.on_notebook_motion(None, event) is swallowed


@pytest.mark.parametrize(("button", "cleared"), [(1, True), (2, False), (3, False)])
def test_notebook_button_press_ends_a_stale_drag_and_never_swallows(
    app_module, monkeypatch, button, cleared
):
    wmain = _pointer_wmain(app_module, monkeypatch)
    page = object()
    wmain.dragged_tab = page

    assert wmain.on_notebook_button_press(None, types.SimpleNamespace(button=button)) is False

    assert wmain.dragged_tab is (None if cleared else page)


def test_a_drag_swallows_motion_until_it_ends(app_module, monkeypatch):
    wmain = _pointer_wmain(app_module, monkeypatch)
    notebook = DraggingNotebook([object()], "GdkWaylandDisplay")
    motion = types.SimpleNamespace(state=BUTTON1)

    assert wmain.on_notebook_motion(notebook, motion) is False
    wmain.on_notebook_drag_begin(notebook, None)
    assert wmain.on_notebook_motion(notebook, motion) is True
    wmain.on_notebook_drag_end(notebook, None)
    assert wmain.on_notebook_motion(notebook, motion) is False


def test_a_drag_that_never_ended_does_not_block_the_next(app_module, monkeypatch):
    """The failure the press handler bounds: no drag-end, and every drag stays dead."""
    wmain = _pointer_wmain(app_module, monkeypatch)
    wmain.on_notebook_drag_begin(DraggingNotebook([object()], "GdkWaylandDisplay"), None)
    motion = types.SimpleNamespace(state=BUTTON1)
    assert wmain.on_notebook_motion(None, motion) is True

    wmain.on_notebook_button_press(None, types.SimpleNamespace(button=1))

    assert wmain.on_notebook_motion(None, motion) is False


# -- GTK's own drag, ended where GCM's is (#533) ------------------------------------------


class DragCancel:
    """`Gtk.drag_cancel` as the tests fake it: it takes the drag's context and nothing else,
    as the real function does (checked below). It records what GCM held when it was called,
    which is all that GTK's `drag-failed` and `drag-end` can find, whether they come before
    the call returns or after."""

    def __init__(self, wmain):
        self.wmain = wmain
        self.calls = []

    def __call__(self, context):
        wmain = self.wmain
        self.calls.append((context, wmain.dragged_tab, wmain.dragged_context, wmain.pending_join))


def _cancelling_wmain(app_module, monkeypatch):
    wmain = _pointer_wmain(app_module, monkeypatch)
    cancel = DragCancel(wmain)
    monkeypatch.setattr(app_module.Gtk, "drag_cancel", cancel)
    return wmain, cancel


def test_a_drag_keeps_its_context_until_it_ends(app_module, monkeypatch):
    wmain = _pointer_wmain(app_module, monkeypatch)
    notebook = DraggingNotebook([object()], "GdkWaylandDisplay")
    first, second = object(), object()
    assert wmain.dragged_context is None

    wmain.on_notebook_drag_begin(notebook, first)
    assert wmain.dragged_context is first

    # A drag begun while another is kept, as a stale one is, replaces it.
    wmain.on_notebook_drag_begin(notebook, second)
    assert wmain.dragged_context is second

    wmain.on_notebook_drag_end(notebook, second)
    assert wmain.dragged_context is None


def test_a_stale_press_cancels_the_drag_after_clearing_gcms_side(app_module, monkeypatch):
    """The cancel emits drag-failed and then drag-end, so GCM's side must be over by then."""
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    notebook = DraggingNotebook([object()], "GdkWaylandDisplay")
    context = object()
    wmain.on_notebook_drag_begin(notebook, context)
    wmain.pending_join = (object(), object())

    assert wmain.on_notebook_button_press(notebook, types.SimpleNamespace(button=1)) is False

    # Once, with the drag's own context, and with nothing of the drag left to find.
    assert cancel.calls == [(context, None, None, None)]
    assert wmain.dragged_tab is None
    assert wmain.dragged_context is None
    assert wmain.pending_join is None


def test_a_second_press_cancels_nothing_again(app_module, monkeypatch):
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    notebook = DraggingNotebook([object()], "GdkWaylandDisplay")
    wmain.on_notebook_drag_begin(notebook, object())

    wmain.on_notebook_button_press(notebook, types.SimpleNamespace(button=1))
    wmain.on_notebook_button_press(notebook, types.SimpleNamespace(button=1))

    assert len(cancel.calls) == 1


def test_a_press_with_no_drag_on_cancels_nothing(app_module, monkeypatch):
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    notebook = DraggingNotebook([object()], "GdkWaylandDisplay")

    wmain.on_notebook_button_press(notebook, types.SimpleNamespace(button=1))
    assert cancel.calls == []

    # And after a drag that ended.
    wmain.on_notebook_drag_begin(notebook, object())
    wmain.on_notebook_drag_end(notebook, None)
    wmain.on_notebook_button_press(notebook, types.SimpleNamespace(button=1))
    assert cancel.calls == []


def test_a_stale_drag_with_no_context_kept_is_ended_on_gcms_side_alone(app_module, monkeypatch):
    """The page set by hand, as `a-tab-reorders-after-a-drag-that-never-ended` sets it."""
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    wmain.dragged_tab = object()
    wmain.pending_join = (object(), object())

    assert wmain.on_notebook_button_press(None, types.SimpleNamespace(button=1)) is False

    assert cancel.calls == []
    assert wmain.dragged_tab is None
    assert wmain.pending_join is None


@pytest.mark.parametrize("button", [2, 3])
def test_another_button_neither_ends_a_drag_nor_cancels_it(app_module, monkeypatch, button):
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    page, context, join = object(), object(), (object(), object())
    wmain.dragged_tab, wmain.dragged_context, wmain.pending_join = page, context, join

    assert wmain.on_notebook_button_press(None, types.SimpleNamespace(button=button)) is False

    assert cancel.calls == []
    assert (wmain.dragged_tab, wmain.dragged_context, wmain.pending_join) == (page, context, join)


@pytest.mark.parametrize("handler", ["on_notebook_button_press", "on_notebook_button_release"])
def test_the_drag_failed_a_cancel_emits_opens_no_window(app_module, monkeypatch, handler):
    """Under Wayland an error moves the dragged tab out, and a cancel's is one (#533).

    GTK's `gtk_drag_cancel` has the source emit `drag-failed` with ERROR and then `drag-end`,
    as read from its source (3.24.41) and measured under X11 by `tests/test_console_window.py`.
    The fake does so inside the call. So the press, or the release that ends the drag
    sooner (#537), clears the tab first, or the cancel would open a window for a tab whose
    drag was never dropped anywhere.
    """
    results = types.SimpleNamespace(ERROR="error")
    monkeypatch.setattr(app_module.Gtk, "DragResult", results)
    scheduled = []
    monkeypatch.setattr(
        app_module.GLib, "idle_add", lambda callback, *args: scheduled.append((callback, args))
    )
    wmain = object.__new__(app_module.Wmain)
    notebook = DraggingNotebook([object()], "GdkWaylandDisplay")
    emitted = []

    def drag_cancel(context):
        emitted.append(("drag-failed", context))
        assert wmain.on_notebook_drag_failed(notebook, context, results.ERROR) is False
        emitted.append(("drag-end", context))
        wmain.on_notebook_drag_end(notebook, context)

    monkeypatch.setattr(app_module.Gtk, "drag_cancel", drag_cancel)
    context = object()
    wmain.on_notebook_drag_begin(notebook, context)

    getattr(wmain, handler)(notebook, types.SimpleNamespace(button=1))

    assert emitted == [("drag-failed", context), ("drag-end", context)]
    assert scheduled == []
    assert wmain.dragged_tab is None
    assert wmain.dragged_context is None


def test_the_drag_cancel_fake_matches_real_gtk():
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    gi.require_version("Gdk", "3.0")
    from gi.repository import Gdk, Gtk

    # A function of the Gtk namespace, not a method of a widget: PyGObject lists its one
    # argument, the drag's context, as it lists every function's.
    assert hasattr(Gtk, "drag_cancel") and hasattr(Gdk, "DragContext")
    assert Gtk.drag_cancel.__doc__ == "drag_cancel(context:Gdk.DragContext)"
    assert list(inspect.signature(DragCancel.__call__).parameters) == ["self", "context"]


# -- A release ends the drag it finds on, as the press does (#537) --------------------------


def test_a_release_cancels_the_drag_after_clearing_gcms_side(app_module, monkeypatch):
    """Under WSLg every drag the compositor never took had its button-1 release reach a
    notebook (#537). The cancel emits drag-failed and then drag-end, so GCM's side must be
    over by then."""
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    notebook = DraggingNotebook([object()], "GdkWaylandDisplay")
    context = object()
    wmain.on_notebook_drag_begin(notebook, context)
    wmain.pending_join = (object(), object())

    assert wmain.on_notebook_button_release(notebook, types.SimpleNamespace(button=1)) is False

    # Once, with the drag's own context, and with nothing of the drag left to find.
    assert cancel.calls == [(context, None, None, None)]
    assert wmain.dragged_tab is None
    assert wmain.dragged_context is None
    assert wmain.pending_join is None


def test_a_release_with_no_drag_on_cancels_nothing(app_module, monkeypatch):
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    notebook = DraggingNotebook([object()], "GdkWaylandDisplay")

    # A reorder within the strip, which begins no drag.
    assert wmain.on_notebook_button_release(notebook, types.SimpleNamespace(button=1)) is False
    assert cancel.calls == []

    # And after a drag that ended.
    wmain.on_notebook_drag_begin(notebook, object())
    wmain.on_notebook_drag_end(notebook, None)
    wmain.on_notebook_button_release(notebook, types.SimpleNamespace(button=1))
    assert cancel.calls == []


@pytest.mark.parametrize("button", [2, 3])
def test_another_buttons_release_neither_ends_a_drag_nor_cancels_it(
    app_module, monkeypatch, button
):
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    page, context, join = object(), object(), (object(), object())
    wmain.dragged_tab, wmain.dragged_context, wmain.pending_join = page, context, join

    assert wmain.on_notebook_button_release(None, types.SimpleNamespace(button=button)) is False

    assert cancel.calls == []
    assert (wmain.dragged_tab, wmain.dragged_context, wmain.pending_join) == (page, context, join)


def test_a_release_with_no_context_kept_ends_the_drag_on_gcms_side_alone(app_module, monkeypatch):
    """The page set by hand, as `a-tab-reorders-after-a-drag-that-never-ended` sets it."""
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    wmain.dragged_tab = object()
    wmain.pending_join = (object(), object())

    assert wmain.on_notebook_button_release(None, types.SimpleNamespace(button=1)) is False

    assert cancel.calls == []
    assert wmain.dragged_tab is None
    assert wmain.pending_join is None


def test_a_drag_a_release_ended_is_not_cancelled_again(app_module, monkeypatch):
    """A second release, or the press that starts the next click, finds no drag on."""
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    notebook = DraggingNotebook([object()], "GdkWaylandDisplay")
    wmain.on_notebook_drag_begin(notebook, object())

    wmain.on_notebook_button_release(notebook, types.SimpleNamespace(button=1))
    wmain.on_notebook_button_release(notebook, types.SimpleNamespace(button=1))
    # Cancelled at the release, before any press came.
    assert len(cancel.calls) == 1

    wmain.on_notebook_button_press(notebook, types.SimpleNamespace(button=1))
    assert len(cancel.calls) == 1


def _failed_drag(app_module, monkeypatch, backend, result):
    """Drag the first of two tabs, with the second showing by the end, and fail it so."""
    results = types.SimpleNamespace(ERROR="error", NO_TARGET="no-target")
    monkeypatch.setattr(app_module.Gtk, "DragResult", results)
    scheduled = []
    monkeypatch.setattr(
        app_module.GLib, "idle_add", lambda callback, *args: scheduled.append((callback, args))
    )
    wmain = object.__new__(app_module.Wmain)
    pages = [object(), object()]
    notebook = DraggingNotebook(pages, backend)
    wmain.on_notebook_drag_begin(notebook, None)
    notebook.current = 1
    assert wmain.on_notebook_drag_failed(notebook, None, getattr(results, result)) is False
    wmain.on_notebook_drag_end(notebook, None)
    assert wmain.dragged_tab is None
    return wmain, pages, scheduled


def test_a_tab_dropped_outside_under_wayland_moves_out(app_module, monkeypatch):
    """Wayland reports the drop as an error, and GTK puts the tab back (#255).

    The tab moved is the one dragged, not the one showing when the drag fails.
    """
    wmain, pages, scheduled = _failed_drag(app_module, monkeypatch, "GdkWaylandDisplay", "ERROR")

    assert scheduled == [(wmain.move_out_after_drag, (pages[0],))]


def test_a_failed_drag_under_x11_is_left_to_gtk(app_module, monkeypatch):
    _, _, scheduled = _failed_drag(app_module, monkeypatch, "GdkX11Display", "ERROR")

    assert scheduled == []


def test_a_drop_with_no_target_is_left_to_gtk(app_module, monkeypatch):
    """GTK opens a window for that itself, through create-window."""
    _, _, scheduled = _failed_drag(app_module, monkeypatch, "GdkWaylandDisplay", "NO_TARGET")

    assert scheduled == []


def test_a_tab_moves_out_after_its_drag_only_while_still_open(app_module, monkeypatch):
    moved = []
    monkeypatch.setattr(
        app_module.Wmain,
        "move_to_new_window",
        lambda self, page: moved.append(page) or object(),
        raising=False,
    )
    wmain = object.__new__(app_module.Wmain)
    wmain.pointer_on_split_bar = lambda: False  # asked only for a tab still open (#534)
    wmain.notebook_under_pointer = lambda: None  # and so is this (#538)
    still_open = types.SimpleNamespace(get_parent=lambda: object())
    closed = types.SimpleNamespace(get_parent=lambda: None)

    # From an idle, so once each.
    assert wmain.move_out_after_drag(still_open) is False
    assert wmain.move_out_after_drag(closed) is False
    assert moved == [still_open]


# conftest stubs gi across the whole session, so the real widget cannot be built in
# process -- BufferViewer would inherit a stub Gtk.Window. This runs in a clean
# interpreter, which is the only way to exercise the search against a real TextView.
_VIEWER_SCRIPT = """
import os, sys, tempfile
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app

class Snapshot:
    def get_vadjustment(self): return None
    def get_text_format(self, fmt): return "alpha needle\\nbeta\\ngamma needle\\ndelta\\n"

v = app.BufferViewer(None, Snapshot(), "test")
v.show_all()
for _ in range(50): Gtk.main_iteration_do(False)

assert v.get_all_text().splitlines() == ["alpha needle", "beta", "gamma needle", "delta"], v.get_all_text()
assert v.view.get_editable() is False
assert v.view.get_monospace() is True

v.search.set_text("needle")
assert v.on_search_changed(v.search) == 2
# the count is not proof the highlight was applied
probe = v.buffer.get_start_iter().forward_search("needle", Gtk.TextSearchFlags.CASE_INSENSITIVE, None)
assert probe is not None
assert probe[0].has_tag(v.match_tag), "matches must be highlighted, not just counted"

assert v.find(forward=True) is True
first = v.buffer.get_selection_bounds()[0].get_line()
assert v.find(forward=True) is True
second = v.buffer.get_selection_bounds()[0].get_line()
assert second > first, (first, second)
assert v.find(forward=True) is True
assert v.buffer.get_selection_bounds()[0].get_line() == first, "search must wrap"
assert v.find(forward=False) is True

v.search.set_text("absent")
assert v.find(forward=True) is False
assert v.on_search_changed(v.search) == 0

assert v.get_selected_text() != ""

# Copy Selection must copy the selection, not everything
from gi.repository import Gdk
clip = Gtk.Clipboard.get_default(Gdk.Display.get_default())
start = v.buffer.get_iter_at_line(1)
end = v.buffer.get_iter_at_line(2)
v.buffer.select_range(start, end)
v.on_copy_selection(None)
for _ in range(50): Gtk.main_iteration_do(False)
copied = clip.wait_for_text() or ""
assert copied.strip() == "beta", repr(copied)
assert copied != v.get_all_text()

v.destroy()
print("OK")
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real window")
def test_buffer_viewer_search_and_copy_against_real_gtk():
    """Search, wrap-around and read-only behaviour against a real Gtk.TextView."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _VIEWER_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


# The whole point of #107 is a viewer built on a terminal a full-screen application
# holds. Only a real Vte.Terminal has an alternate screen at all, so this is the check
# that would have caught it -- the in-process tests can only assert the shape of the
# fix, not that VTE behaves the way the fix assumes.
_ALT_SCREEN_SCRIPT = """
import os, sys, tempfile
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk, GLib, Vte
from gnome_connection_manager import app

term = Vte.Terminal(); term.set_scrollback_lines(1000); term.set_size(80, 24)
win = Gtk.Window(); win.set_default_size(700, 400); win.add(term); win.show_all()

def pump(ms=400):
    loop = GLib.MainLoop(); GLib.timeout_add(ms, lambda: (loop.quit(), False)[1]); loop.run()

pump(500)
for i in range(30):
    term.feed(("scrollback %d\\r\\n" % i).encode())
pump()
# Exactly what GitHub Copilot CLI sends on startup: alternate screen, then a clear.
term.feed(b"\\x1b[?1049h\\x1b[H\\x1b[2J")
term.feed(b"\\x1b[1;32mALT green row\\x1b[m\\r\\nALT plain row\\r\\n")
pump(500)

html = app.terminal_buffer_html(term)
assert html and "ALT green row" in html, repr(html)
v = app.BufferViewer(None, term, "alt")
v.show_all()
for _ in range(50): Gtk.main_iteration_do(False)

shown = v.get_all_text()
assert shown.strip(), "the viewer must not be blank on the alternate screen"
assert "ALT green row" in shown, repr(shown)
assert "ALT plain row" in shown, repr(shown)
# Colour survives the fallback, so the viewer stays styled rather than dropping to
# plain text -- get_text_format(HTML) carries attributes just as the range export does.
assert v._style_tags, "the styled path must have run, not the plain-text fallback"

v.destroy(); win.destroy()
print("OK")
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real window")
def test_buffer_viewer_shows_the_alternate_screen_against_real_vte():
    """A full-screen application leaves the range export blank; the viewer must not be."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _ALT_SCREEN_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


# The in-process tests describe how VTE numbers rows; this checks VTE still does. A
# 100-row buffer overflowed three times over, then the two layouts that leave the
# cursor short of the bottom of the screen (#179). What VTE holds is read the way Copy
# All reads it, which is exact and which the viewer must not use: it takes the selection.
_OVERFLOW_SCRIPT = """
import os, sys, tempfile
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk, GLib, Vte
from gnome_connection_manager import app

term = Vte.Terminal(); term.set_scrollback_lines(100); term.set_size(80, 24)
win = Gtk.Window(); win.set_default_size(700, 400); win.add(term); win.show_all()

def pump(ms=400):
    loop = GLib.MainLoop(); GLib.timeout_add(ms, lambda: (loop.quit(), False)[1]); loop.run()

def check(label):
    term.select_all()
    held = term.get_text_selected_full(Vte.Format.TEXT)[0].lstrip("\\n").rstrip()
    term.unselect_all()
    text = app.terminal_buffer_text(term)
    assert text == held, (label, text[:30], text[-30:], held[:30], held[-30:])
    html = app.terminal_buffer_html(term)
    styled = app.vtehtml.plain_text(app.vtehtml.parse_vte_html(html))
    assert styled.rstrip() == held, (label, styled[:30], held[:30])
    viewer = app.BufferViewer(None, term, label)
    viewer.show_all()
    for _ in range(50): Gtk.main_iteration_do(False)
    shown = viewer.get_all_text()
    viewer.destroy()
    assert shown.rstrip() == held, (label, shown[:30], held[:30])
    return held

pump(500)
term.feed("".join("%d\\r\\n" % n for n in range(1, 301)).encode())
pump()
held = check("overflowed")
assert held.split("\\n")[0] != "1" and held.endswith("300"), (held[:30], held[-30:])
term.feed(b"prompt\\r\\ny\\r\\nz\\r\\n\\x1b[3A")
pump()
assert check("rows below the cursor").endswith("z")
term.feed(b"\\x1b[H\\x1b[2Jtop")
pump()
assert check("prompt at the top").endswith("top")

win.destroy()
print("OK")
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real window")
def test_buffer_text_and_viewer_hold_what_vte_holds_after_overflow_against_real_vte():
    """View buffer and Save buffer lost the newest rows once the scrollback overflowed."""
    pytest.importorskip("gi", reason="PyGObject not available")
    result = subprocess.run(
        [sys.executable, "-c", _OVERFLOW_SCRIPT],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2000:]
    assert "OK" in result.stdout


def test_view_buffer_shortcut_opens_the_viewer(app_module, monkeypatch):
    """The shortcut is the discoverable route; without dispatch it is inert."""
    opened = []
    monkeypatch.setattr(
        app_module.Wmain,
        "show_buffer_viewer",
        lambda self, term: opened.append(term),
        raising=False,
    )
    monkeypatch.setattr(app_module, "get_key_name", lambda event: "CTRL+SHIFT+F")
    monkeypatch.setattr(app_module, "shortcuts", {"CTRL+SHIFT+F": app_module._VIEW_BUFFER})
    wmain = object.__new__(app_module.Wmain)
    terminal = ClipboardTerminal()

    wmain.on_terminal_keypress(terminal, object())

    assert opened == [terminal]


# -- a line the session ends on must still be written (#68) ------------------


def test_flush_writes_the_line_the_session_ends_on(monkeypatch, app_module):
    """The row guard means an unfinished line is never written otherwise."""
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 80, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("progress: 100%", row=0, col=14)

    assert wmain.flush_terminal_log(terminal) is True
    assert terminal.log.entries == ["progress: 100%"]
    assert terminal.log.flushes == 1


def test_flush_advances_the_checkpoint_so_it_cannot_double_write(monkeypatch, app_module):
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 80, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("progress: 100%", row=0, col=14)

    wmain.flush_terminal_log(terminal)

    assert wmain.flush_terminal_log(terminal) is False
    assert terminal.log.entries == ["progress: 100%"]


def test_flush_writes_nothing_when_the_cursor_has_not_moved(app_module):
    """A line already logged by on_contents_changed must not be written twice."""
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("already written", row=0, col=0)

    assert wmain.flush_terminal_log(terminal) is False
    assert terminal.log.entries == []


def test_flush_is_harmless_without_a_log(app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("x", row=0, col=3)
    del terminal.log

    assert wmain.flush_terminal_log(terminal) is False


def test_flush_is_harmless_before_logging_ever_started(app_module):
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("x", row=0, col=3)
    del terminal.last_logged_row

    assert wmain.flush_terminal_log(terminal) is False


def test_flush_writes_nothing_for_an_empty_range(monkeypatch, app_module):
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 80, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("", row=0, col=5)

    assert wmain.flush_terminal_log(terminal) is False
    assert terminal.log.entries == []


def test_disabling_logging_flushes_first(monkeypatch, app_module):
    """Disconnecting the handler without flushing loses the current line."""
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 80, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("tail of the session", row=0, col=19)
    terminal.log_handler_id = 7
    disconnected: list = []
    terminal.disconnect = disconnected.append

    wmain.set_terminal_logger(terminal, False)

    assert terminal.log.entries == ["tail of the session"]
    assert disconnected == [7]


def test_child_exit_flushes_and_marks_the_tab(monkeypatch, app_module):
    monkeypatch.setattr(app_module.Vte, "get_minor_version", lambda: 80, raising=False)
    wmain = object.__new__(app_module.Wmain)
    terminal = LogTerminal("last line", row=0, col=9)
    # In no notebook, so the session-ended mark (#208) has no tab to mark.
    terminal.get_parent = lambda: None
    tab = EndedTab()

    wmain.on_terminal_child_exited(terminal, tab, 768)

    assert terminal.log.entries == ["last line"]
    # The status VTE reported, which Close console decides on (#210): here `exit 3`.
    assert tab.statuses == [768]


def test_child_exit_is_wired_to_the_flushing_handler(app_module):
    """Connected through a lambda, since the handler needs the tab as well as the
    terminal, so the name check the other signals use cannot see it. The lambda must
    pass on the status the signal carries: dropping it is what left Close console
    asking the terminal for one, which VTE 2.91 cannot answer (#210)."""
    source = Path(app_module.__file__).read_text()
    body = source.split("def addTab", 1)[1].split("\n    def ", 1)[0]

    wiring = re.search(
        r'"child-exited",\s*lambda\s+\w+,\s*(\w+):\s*self\.on_terminal_child_exited\(v, tab, (\w+)\)',
        body,
    )
    assert wiring, "child-exited is not connected to on_terminal_child_exited with its status"
    assert wiring.group(1) == wiring.group(2), wiring.group(0)


def export_then_import(monkeypatch, tmp_path, app_module, exported_hosts, mangle=None, draw=None):
    """Export `exported_hosts`, optionally edit the file, then import it back.

    Returns the hosts that landed in `groups`. Mirrors the round trip in
    test_importar_servidores_loads_hosts; `mangle` takes and returns the file text, and
    `draw` stands in for the importer's updateTree, which otherwise does nothing.
    """
    filename = tmp_path / "hosts.ini"
    monkeypatch.setattr(app_module.conf, "VERSION", "1")
    monkeypatch.setattr(app_module, "show_open_dialog", lambda **_kwargs: str(filename))
    monkeypatch.setattr(app_module, "inputbox", lambda *_args, **_kwargs: "secretpw")
    monkeypatch.setattr(
        app_module, "msgconfirm", lambda *_args, **_kwargs: app_module.Gtk.ResponseType.OK
    )
    messages: list[str] = []
    monkeypatch.setattr(app_module, "msgbox", lambda text: messages.append(text))

    exporter = object.__new__(app_module.Wmain)
    exporter.window = object()
    exporter.wMain = object()
    monkeypatch.setattr(app_module, "groups", {"ops/prod": list(exported_hosts)})
    exporter.on_exportar_servidores1_activate(None)

    if mangle is not None:
        filename.write_text(mangle(filename.read_text()))

    importer = object.__new__(app_module.Wmain)
    importer.window = object()
    importer.wMain = object()
    importer.updateTree = draw or (lambda: None)
    # The import saves (#654), but not for real: that files the hosts in the folder tree, and
    # one of these tests is that the tree is still empty after the import.
    importer.writeConfig = lambda: None
    monkeypatch.setattr(app_module, "groups", {})
    importer.on_importar_servidores1_activate(None)

    assert messages == []
    return [host for hosts in app_module.groups.values() for host in hosts]


def test_an_exported_host_keeps_its_id_through_an_import(monkeypatch, tmp_path, app_module):
    host = make_host(app_module)

    imported = export_then_import(monkeypatch, tmp_path, app_module, [host])

    assert [h.id for h in imported] == [host.id]


def test_an_exported_host_keeps_its_tab_name_through_an_import(monkeypatch, tmp_path, app_module):
    """A host's own tab name (#349), placeholders as written."""
    named, plain = make_host(app_module), make_host(app_module)
    named.tab_name = "tpl {name} ({folder})"
    plain.name = "switch"

    imported = export_then_import(monkeypatch, tmp_path, app_module, [named, plain])

    assert {h.name: h.tab_name for h in imported} == {
        named.name: "tpl {name} ({folder})",
        "switch": "",
    }


def test_an_export_keeps_the_tab_colours_of_hosts_and_folders_through_an_import(
    monkeypatch, tmp_path, app_module
):
    """A host's own (#350), and its folder's, which the folder tree carries."""
    colored, plain = make_host(app_module), make_host(app_module)
    colored.tab_color = "#e01b24"
    plain.name = "switch"
    tree = FolderTree()
    tree.folders[tree.ensure_path("ops")].tab_color = "#3584e4"
    monkeypatch.setattr(app_module, "folders", tree)

    imported = export_then_import(monkeypatch, tmp_path, app_module, [colored, plain])

    assert {h.name: h.tab_color for h in imported} == {colored.name: "#e01b24", "switch": ""}
    assert {f.name: f.tab_color for f in app_module.folders.folders.values()} == {
        "ops": "#3584e4",
        "prod": "",
    }


def test_importing_a_file_with_a_repeated_id_separates_them(monkeypatch, tmp_path, app_module):
    """An export can be hand-edited or merged; nothing upstream would notice the repeat."""
    first, second = make_host(app_module), make_host(app_module)
    second.name = "switch"

    imported = export_then_import(
        monkeypatch,
        tmp_path,
        app_module,
        [first, second],
        mangle=lambda text: text.replace(f"id = {second.id}", f"id = {first.id}"),
    )

    assert len(imported) == 2
    assert len({h.id for h in imported}) == 2


def test_importing_a_hand_merged_export_keeps_every_host(monkeypatch, tmp_path, app_module):
    """Two exports pasted together repeat every section. Strict parsing refused that, and
    the import said only that the file was invalid (#161)."""
    first, second = make_host(app_module), make_host(app_module)
    second.name = "switch"

    imported = export_then_import(
        monkeypatch,
        tmp_path,
        app_module,
        [first, second],
        mangle=lambda text: text + "\n" + text.replace("name = switch", "name = firewall"),
    )

    assert sorted(h.name for h in imported) == sorted([first.name, "firewall", "switch"])


def test_a_folder_outlives_its_last_host(monkeypatch, app_module):
    """ADR-0002: folders are records, not a side effect of some host's path."""
    kept, moved = hosts_named(app_module, "ops/web", "ops/old/db")
    monkeypatch.setattr(app_module, "groups", {"ops": [kept], "ops/old": [moved]})
    app_module.sync_folders()

    app_module.groups["ops/old"].remove(moved)  # what on_btnDel_clicked does to a host
    app_module.sync_folders()

    tree = app_module.folders
    assert sorted(tree.path_for(folder_id) for folder_id in tree.folders) == ["ops", "ops/old"]
    assert list(app_module.groups) == ["ops"]


def test_an_export_carries_the_folder_tree_through_an_import(monkeypatch, tmp_path, app_module):
    host = make_host(app_module)

    imported = export_then_import(monkeypatch, tmp_path, app_module, [host])

    assert host.folder
    assert imported[0].folder == host.folder
    assert app_module.folders.path_for(host.folder) == host.group


def test_importing_an_export_from_before_adr_0002_builds_the_tree(
    monkeypatch, tmp_path, app_module
):
    def strip_folders(text):
        kept, in_folder = [], False
        for line in text.splitlines():
            if line.startswith("["):
                in_folder = line.startswith("[folder ")
            if not in_folder and not line.startswith("folder ="):
                kept.append(line)
        return "\n".join(kept) + "\n"

    host = make_host(app_module)
    imported = export_then_import(monkeypatch, tmp_path, app_module, [host], mangle=strip_folders)
    assert app_module.folders.folders == {}

    app_module.sync_folders()

    assert app_module.folders.path_for(imported[0].folder) == host.group


def test_an_import_renames_a_host_that_repeats_a_name_in_its_folder(
    monkeypatch, tmp_path, app_module
):
    """An export merged by hand can hold two hosts of one name in one folder (#351). The
    second's group reads `ops/ prod` here, which only filing it by its folder id makes
    `ops/prod`, so the two are compared once updateTree has filed them. The tree is then
    drawn again, with the new name."""
    first, second = make_host(app_module), make_host(app_module)
    first.host, second.host = "10.0.0.1", "10.0.0.2"
    reported, drawn = [], []
    monkeypatch.setattr(
        app_module.Wmain,
        "report_renamed_hosts",
        lambda _self, renamed: reported.append([(h.host, old) for h, old in renamed]),
    )

    def draw():
        app_module.sync_folders()
        drawn.append(sorted(h.name for hs in app_module.groups.values() for h in hs))

    def stale_group(text):
        line = "group = ops/prod"
        at = text.index(line, text.index(line) + 1)
        return text[:at] + "group = ops/ prod" + text[at + len(line) :]

    imported = export_then_import(
        monkeypatch, tmp_path, app_module, [first, second], mangle=stale_group, draw=draw
    )

    assert sorted((h.host, h.name) for h in imported) == [
        ("10.0.0.1", "router"),
        ("10.0.0.2", "router (2)"),
    ]
    assert reported == [[("10.0.0.2", "router")]]
    assert drawn == [["router", "router"], ["router", "router (2)"]]


# -- a password GCM could not read, through an export and an import (#598) ----------------


def host_called(
    app_module: types.ModuleType, name: str, password: str = "", unread_pass: str = ""
) -> Any:
    """A host with `password`, or with the stored `unread_pass` GCM could not read."""
    host = make_host(app_module)
    host.name, host.password, host.unread_pass = name, password, unread_pass
    return host


def exported_passwords(path: Path) -> dict[str, str]:
    """Each host's `pass` text in the file at `path`, by the host's name."""
    config = configparser.RawConfigParser()
    config.read(path)
    return {
        config.get(section, "name"): config.get(section, "pass")
        for section in config.sections()
        if section.startswith("host ")
    }


@pytest.fixture
def exchange(app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> Any:
    """A Wmain to export hosts from and import them into. `answer(path, password)` sets the
    file and the password its dialogs give. What its message boxes say is in `said`, and its
    warnings in `RefusalDialog.shown`."""
    monkeypatch.setattr(app_module.conf, "VERSION", "1")
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)
    monkeypatch.setattr(
        app_module, "msgconfirm", lambda *_args, **_kwargs: app_module.Gtk.ResponseType.OK
    )
    wmain = object.__new__(app_module.Wmain)
    wmain.window = wmain.wMain = object()
    wmain.updateTree = lambda: None
    wmain.writeConfig = lambda: None
    wmain.said = []
    monkeypatch.setattr(app_module, "msgbox", lambda text, *_args: wmain.said.append(text))

    def answer(path: Path, password: str) -> None:
        monkeypatch.setattr(app_module, "show_open_dialog", lambda **_kwargs: str(path))
        monkeypatch.setattr(app_module, "inputbox", lambda *_args, **_kwargs: password)

    wmain.answer = answer
    return wmain


def test_an_export_leaves_out_a_password_gcm_cannot_read_and_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, app_module: types.ModuleType, exchange: Any
) -> None:
    kept = crypto.encrypt("another", "topsecret")
    hosts = [
        host_called(app_module, "old", unread_pass=kept),
        host_called(app_module, "new", "s3cret"),
    ]
    monkeypatch.setattr(app_module, "groups", {"ops/prod": hosts})
    exchange.answer(tmp_path / "hosts.ini", "export-pw")

    exchange.on_exportar_servidores1_activate(None)

    written = exported_passwords(tmp_path / "hosts.ini")
    assert written["old"] == ""
    assert crypto.decrypt("export-pw", written["new"]) == "s3cret"
    assert kept not in (tmp_path / "hosts.ini").read_text()
    [dialog] = RefusalDialog.shown
    assert "no password for these hosts" in dialog.text
    assert dialog.detail.splitlines() == ["ops/prod/old"]
    assert hosts[0].unread_pass == kept
    assert exchange.said == []


def test_an_export_with_every_password_says_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, app_module: types.ModuleType, exchange: Any
) -> None:
    monkeypatch.setattr(
        app_module, "groups", {"ops/prod": [host_called(app_module, "new", "s3cret")]}
    )
    exchange.answer(tmp_path / "hosts.ini", "export-pw")

    exchange.on_exportar_servidores1_activate(None)

    assert (RefusalDialog.shown, exchange.said) == ([], [])


def test_an_export_that_cannot_be_written_says_only_that(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, app_module: types.ModuleType, exchange: Any
) -> None:
    monkeypatch.setattr(
        app_module, "groups", {"ops/prod": [host_called(app_module, "old", unread_pass="kept")]}
    )
    exchange.answer(tmp_path / "missing" / "hosts.ini", "export-pw")

    exchange.on_exportar_servidores1_activate(None)

    [said] = exchange.said
    assert said.startswith("Invalid file")
    assert RefusalDialog.shown == []


def test_an_import_with_another_password_changes_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, app_module: types.ModuleType, exchange: Any
) -> None:
    """The check of the password reads a text it cannot decrypt, and says so as the wrong one."""
    hosts = {"ops/prod": [host_called(app_module, "new", "s3cret")]}
    monkeypatch.setattr(app_module, "groups", hosts)
    exchange.answer(tmp_path / "hosts.ini", "export-pw")
    exchange.on_exportar_servidores1_activate(None)
    exchange.answer(tmp_path / "hosts.ini", "not-it")

    exchange.on_importar_servidores1_activate(None)

    assert exchange.said == ["Invalid password"]
    assert app_module.groups is hosts


def test_an_import_of_two_merged_exports_names_the_hosts_it_read_no_password_for(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, app_module: types.ModuleType, exchange: Any
) -> None:
    """Joined by hand, each host's password is encrypted with its own export's. The second
    file's were read as none, and the next save lost them."""
    first, second = tmp_path / "first.ini", tmp_path / "second.ini"
    for path, name in ((first, "one"), (second, "two")):
        hosts = [host_called(app_module, name, f"secret-{name}")]
        monkeypatch.setattr(app_module, "groups", {"ops/prod": hosts})
        exchange.answer(path, f"password-{name}")
        exchange.on_exportar_servidores1_activate(None)
    first.write_text(first.read_text() + "\n[host 1]" + second.read_text().split("[host 1]")[1])
    exchange.answer(first, "password-one")

    exchange.on_importar_servidores1_activate(None)

    got = {
        host.name: (host.password, host.unread_pass)
        for filed in app_module.groups.values()
        for host in filed
    }
    assert got == {"one": ("secret-one", ""), "two": ("", exported_passwords(second)["two"])}
    [dialog] = RefusalDialog.shown
    assert "ops/prod/two" in dialog.detail and "ops/prod/one" not in dialog.detail
    assert "the password you gave" in dialog.detail
    assert ".gcm.key" not in dialog.detail
    assert exchange.said == []


def test_an_import_whose_passwords_all_read_says_nothing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, app_module: types.ModuleType, exchange: Any
) -> None:
    monkeypatch.setattr(
        app_module, "groups", {"ops/prod": [host_called(app_module, "new", "s3cret")]}
    )
    exchange.answer(tmp_path / "hosts.ini", "export-pw")
    exchange.on_exportar_servidores1_activate(None)

    exchange.on_importar_servidores1_activate(None)

    assert (RefusalDialog.shown, exchange.said) == ([], [])
    [[host]] = app_module.groups.values()
    assert host.password == "s3cret"


def drawn_tree(app_module, monkeypatch, *specs):
    """A Wmain with `specs` (``group/name``) drawn, plus inputbox and msgbox captured."""
    made = hosts_named(app_module, *specs)
    groups: dict = {}
    for host in made:
        groups.setdefault(host.group, []).append(host)
    wmain = make_wmain_for_tree(app_module, monkeypatch, groups)
    wmain.updateTree()
    wmain.said = []
    monkeypatch.setattr(app_module, "msgbox", wmain.said.append)
    return wmain, made


def answer(monkeypatch, app_module, text):
    asked: list = []
    monkeypatch.setattr(
        app_module,
        "inputbox",
        lambda title, prompt, default="", **_kw: asked.append(default) or text,
    )
    return asked


def paths(app_module):
    return sorted(app_module.folders.path_for(f) for f in app_module.folders.folders)


@pytest.mark.parametrize(
    ("select", "expected"),
    [("prod", "ops/prod/staging"), ("web", "ops/prod/staging"), (None, "staging")],
)
def test_new_folder_goes_in_the_selected_folder_or_a_hosts_folder_or_the_top(
    monkeypatch, app_module, select, expected
):
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/prod/web")
    wmain.treeServers.selected = wmain.treeModel.find(select)[1] if select else None
    answer(monkeypatch, app_module, " staging ")

    wmain.new_folder()

    assert expected in paths(app_module)
    assert wmain.treeServers.cursor == wmain.treeModel.find("staging")[0]
    assert wmain.writes == 1


@pytest.mark.parametrize(("typed", "said"), [("a/b", "cannot contain /"), ("prod", "[prod]")])
def test_new_folder_explains_a_refused_name_and_changes_nothing(
    monkeypatch, app_module, typed, said
):
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/prod/web")
    wmain.treeServers.selected = wmain.treeModel.find("ops")[1]
    before = paths(app_module)
    answer(monkeypatch, app_module, typed)

    wmain.new_folder()

    assert paths(app_module) == before
    assert len(wmain.said) == 1 and said in wmain.said[0]
    assert wmain.writes == 0


@pytest.mark.parametrize("typed", [None, "", "   "])
def test_new_folder_cancelled_or_blank_does_nothing(monkeypatch, app_module, typed):
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/web")
    answer(monkeypatch, app_module, typed)

    wmain.new_folder()

    assert paths(app_module) == ["ops"]
    assert wmain.said == [] and wmain.writes == 0


def test_rename_moves_every_host_below_the_folder_with_it(monkeypatch, app_module):
    wmain, (web, db) = drawn_tree(app_module, monkeypatch, "ops/web", "ops/prod/db")
    wmain.treeServers.selected = wmain.treeModel.find("ops")[1]
    offered = answer(monkeypatch, app_module, "operations")

    wmain.rename_selected_folder()

    assert offered == ["ops"]
    assert (web.group, db.group) == ("operations", "operations/prod")
    assert sorted(app_module.groups) == ["operations", "operations/prod"]
    assert wmain.treeServers.cursor == wmain.treeModel.find("operations")[0]


def test_rename_refused_and_rename_of_a_host_row_do_nothing(monkeypatch, app_module):
    wmain, (web, _db) = drawn_tree(app_module, monkeypatch, "ops/web", "home/nas")
    wmain.treeServers.selected = wmain.treeModel.find("ops")[1]
    answer(monkeypatch, app_module, "home")

    wmain.rename_selected_folder()
    wmain.treeServers.selected = wmain.treeModel.find("web")[1]
    answer(monkeypatch, app_module, "renamed")
    wmain.rename_selected_folder()

    assert paths(app_module) == ["home", "ops"]
    assert len(wmain.said) == 1 and "[home]" in wmain.said[0]
    assert web.group == "ops"


def test_f2_renames_the_selected_folder(monkeypatch, app_module):
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/web")
    wmain.treeServers.selected = wmain.treeModel.find("ops")[1]
    answer(monkeypatch, app_module, "operations")
    monkeypatch.setattr(app_module.Gdk, "KEY_Delete", 1, raising=False)
    monkeypatch.setattr(app_module.Gdk, "KEY_F2", 2, raising=False)

    handled = wmain.on_treeServers_key_press(None, types.SimpleNamespace(keyval=2))

    assert handled is True
    assert paths(app_module) == ["operations"]


DROP = types.SimpleNamespace(
    BEFORE="before", AFTER="after", INTO_OR_BEFORE="into-before", INTO_OR_AFTER="into-after"
)


def aim(wmain, name, position):
    """Point the fake drag at the row called `name`, or at blank space for None."""
    wmain.treeServers.dest = None if name is None else (wmain.treeModel.find(name)[0], position)


@pytest.mark.parametrize(
    ("row", "position", "lands"),
    [
        ("prod", DROP.INTO_OR_BEFORE, ("ops/prod", None, False)),
        ("prod", DROP.INTO_OR_AFTER, ("ops/prod", None, False)),
        ("prod", DROP.BEFORE, ("ops", "prod", False)),
        ("prod", DROP.AFTER, ("ops", "prod", True)),
        ("ops", DROP.AFTER, ("", "ops", True)),
        ("web", DROP.BEFORE, ("ops/prod", "web", False)),
        ("web", DROP.AFTER, ("ops/prod", "web", True)),
        ("web", DROP.INTO_OR_AFTER, ("ops/prod", None, False)),
        (None, None, ("", None, False)),
    ],
)
def test_drop_target(monkeypatch, app_module, row, position, lands):
    """The edge of a row is a place beside it; the middle is its folder, or the host's."""
    monkeypatch.setattr(app_module.Gtk, "TreeViewDropPosition", DROP)
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/prod/web")
    aim(wmain, row, position)

    folder, beside, after = wmain.drop_target(0, 0)

    assert (app_module.folders.path_for(folder), beside and beside.name, after) == lands


def folder_id(app_module, path):
    return next(f for f in app_module.folders.folders if app_module.folders.path_for(f) == path)


def child_named(app_module, folder, name):
    """The host or folder called `name` directly inside `folder`, as the tree has it."""
    return next(c for c in app_module.folder_contents()[folder] if c.name == name)


@pytest.mark.parametrize(
    ("kind", "subject", "target", "refused"),
    [
        ("host", "web", ("ops/prod", None, False), "already there"),
        ("host", "web", ("ops/prod", "web", False), "already there"),
        ("host", "web", ("ops/prod", "db", True), "already there"),
        ("host", "web", ("ops/prod", "db", False), None),
        ("host", "web", ("", None, False), "hosts live in folders"),
        ("host", "web", ("home", None, False), "taken"),
        ("host", "web", ("ops", None, False), None),
        ("folder", "ops/prod", ("ops/prod", None, False), "cycle"),
        ("folder", "ops", ("ops/prod", None, False), "cycle"),
        ("folder", "ops", ("ops", "prod", False), "cycle"),
        ("folder", "ops/prod", ("ops", None, False), "already there"),
        ("folder", "home", ("ops/prod", None, False), None),
        ("folder", "home", ("ops/prod", "db", False), None),
        ("folder", "ops/prod", ("", None, False), None),
        ("folder", "home", ("", "ops", True), None),
        ("folder", "home", ("", "ops", False), "already there"),
    ],
)
def test_drop_refusal(monkeypatch, app_module, kind, subject, target, refused):
    """A spot that would leave everything where it is counts as already there."""
    wmain, made = drawn_tree(app_module, monkeypatch, "ops/prod/web", "ops/prod/db", "home/web")
    path, beside, after = target
    folder = folder_id(app_module, path) if path else app_module.ROOT_FOLDER
    spot = (folder, beside and child_named(app_module, folder, beside), after)
    item = ("host", made[0]) if kind == "host" else ("folder", folder_id(app_module, subject))

    assert wmain.drop_refusal(item, spot) == refused


class DragData:
    def __init__(self, payload=b""):
        self.payload = payload
        self.sent = None

    def get_target(self):
        return "GCM_TREE_ROW"

    def set(self, target, fmt, payload):
        self.sent = (target, fmt, payload)

    def get_data(self):
        return self.payload


def test_drag_data_names_the_dragged_row_by_id(monkeypatch, app_module):
    wmain, (web,) = drawn_tree(app_module, monkeypatch, "ops/web")
    data = DragData()

    wmain._drag_source_path = wmain.treeModel.find("web")[0]
    wmain.on_treeServers_drag_data_get(None, None, data, 0, 0)
    assert data.sent == ("GCM_TREE_ROW", 8, f"host:{web.id}".encode())

    wmain._drag_source_path = wmain.treeModel.find("ops")[0]
    wmain.on_treeServers_drag_data_get(None, None, data, 0, 0)
    assert data.sent[2] == f"folder:{web.folder}".encode()


def test_a_drag_carries_the_pressed_row_not_the_selection(monkeypatch, app_module):
    """Measured with real pointer input: a press on a folder's expander arrow starts a
    drag without selecting the folder, and the selection then held another row."""
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/prod/db", "home/nas")
    press = types.SimpleNamespace(type=app_module.Gdk.EventType.BUTTON_PRESS, button=1, x=5, y=9)
    wmain.treeServers.selected = wmain.treeModel.find("home")[1]

    wmain.treeServers.pressed = wmain.treeModel.find("prod")[0]
    wmain.on_tvServers_button_press_event(wmain.treeServers, press)
    assert wmain.dragged_tree_item() == ("folder", folder_id(app_module, "ops/prod"))

    wmain.treeServers.pressed = None
    wmain.on_tvServers_button_press_event(wmain.treeServers, press)
    assert wmain.dragged_tree_item() is None


@pytest.mark.parametrize("payload", [b"", b"host:nobody", b"folder:nothing", b"bogus"])
def test_a_drop_naming_nothing_known_is_ignored(monkeypatch, app_module, payload):
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/web")

    assert wmain.decode_dragged_item(payload) is None


def drag_recorders(monkeypatch, app_module):
    finished: list = []
    statuses: list = []
    monkeypatch.setattr(app_module.Gtk, "TreeViewDropPosition", DROP)
    monkeypatch.setattr(app_module.Gtk, "drag_finish", lambda *args: finished.append(args))
    monkeypatch.setattr(app_module.Gdk, "drag_status", lambda *args: statuses.append(args))
    return finished, statuses


def test_dropping_a_host_on_a_folder_refiles_it(monkeypatch, app_module):
    finished, _statuses = drag_recorders(monkeypatch, app_module)
    wmain, (web, _nas) = drawn_tree(app_module, monkeypatch, "ops/web", "home/nas")
    aim(wmain, "home", DROP.INTO_OR_BEFORE)

    wmain.on_treeServers_drag_data_received(
        wmain.treeServers, "ctx", 0, 0, DragData(f"host:{web.id}".encode()), 0, 7
    )

    assert web.group == "home"
    assert wmain.treeModel.shape() == [("home", ["nas", "web"]), ("ops", [])]
    assert finished == [("ctx", True, False, 7)]
    assert wmain.treeServers.stopped == ["drag-data-received"]
    assert wmain.writes == 1


def test_dropping_a_folder_moves_it_with_its_hosts(monkeypatch, app_module):
    finished, _statuses = drag_recorders(monkeypatch, app_module)
    wmain, (db, _nas) = drawn_tree(app_module, monkeypatch, "ops/prod/db", "home/nas")
    aim(wmain, "home", DROP.INTO_OR_AFTER)

    wmain.on_treeServers_drag_data_received(
        wmain.treeServers,
        "ctx",
        0,
        0,
        DragData(f"folder:{folder_id(app_module, 'ops/prod')}".encode()),
        0,
        7,
    )

    assert db.group == "home/prod"
    assert finished == [("ctx", True, False, 7)]


def test_a_refused_drop_changes_nothing_and_reports_failure(monkeypatch, app_module):
    finished, _statuses = drag_recorders(monkeypatch, app_module)
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/prod/db")
    aim(wmain, "prod", DROP.INTO_OR_BEFORE)
    ops = folder_id(app_module, "ops")

    wmain.on_treeServers_drag_data_received(
        wmain.treeServers, "ctx", 0, 0, DragData(f"folder:{ops}".encode()), 0, 7
    )

    assert paths(app_module) == ["ops", "ops/prod"]
    assert finished == [("ctx", False, False, 7)]
    assert wmain.writes == 0


def test_drag_motion_refuses_a_spot_itself_and_leaves_a_good_one_to_gtk(monkeypatch, app_module):
    _finished, statuses = drag_recorders(monkeypatch, app_module)
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/prod/db", "home/nas")
    wmain._drag_source_path = wmain.treeModel.find("ops")[0]

    aim(wmain, "prod", DROP.INTO_OR_BEFORE)
    assert wmain.on_treeServers_drag_motion(wmain.treeServers, "ctx", 0, 0, 7) is True
    assert statuses == [("ctx", 0, 7)]
    assert wmain.treeServers.dest_row == (None, DROP.BEFORE)

    aim(wmain, "home", DROP.INTO_OR_BEFORE)
    assert wmain.on_treeServers_drag_motion(wmain.treeServers, "ctx", 0, 0, 8) is False
    assert statuses == [("ctx", 0, 7)]


def drop_here(wmain, payload):
    """Deliver a drop of `payload` wherever aim() last pointed the fake drag."""
    wmain.on_treeServers_drag_data_received(
        wmain.treeServers, "ctx", 0, 0, DragData(payload.encode()), 0, 7
    )


def test_dropping_on_the_edge_of_a_row_puts_the_host_there(monkeypatch, app_module):
    finished, _statuses = drag_recorders(monkeypatch, app_module)
    wmain, (a, b, c) = drawn_tree(app_module, monkeypatch, "ops/a", "ops/b", "ops/c")
    aim(wmain, "a", DROP.BEFORE)

    drop_here(wmain, f"host:{c.id}")

    assert wmain.treeModel.shape() == [("ops", ["c", "a", "b"])]
    assert menu_shape(wmain.menuServers) == [("ops", ["c", "a", "b"])]
    assert [h.position for h in (a, b, c)] == [1, 2, 0]
    assert finished == [("ctx", True, False, 7)]
    assert wmain.writes == 1


def test_a_folder_can_be_placed_among_hosts(monkeypatch, app_module):
    drag_recorders(monkeypatch, app_module)
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/a", "ops/b", "ops/prod/db")
    aim(wmain, "a", DROP.AFTER)

    drop_here(wmain, f"folder:{folder_id(app_module, 'ops/prod')}")

    assert wmain.treeModel.shape() == [("ops", ["a", ("prod", ["db"]), "b"])]


@pytest.mark.parametrize(("arranged", "drawn"), [(False, ["a", "y", "z"]), (True, ["z", "y", "a"])])
def test_a_host_dropped_on_a_folder_goes_to_the_end_only_of_an_arranged_one(
    monkeypatch, app_module, arranged, drawn
):
    """Dropping on a folder is not arranging it: one in name order stays in name order."""
    drag_recorders(monkeypatch, app_module)
    wmain, (z, y, a) = drawn_tree(app_module, monkeypatch, "ops/z", "ops/y", "home/a")
    if arranged:
        z.position, y.position = 0, 1
        wmain.updateTree()
    aim(wmain, "ops", DROP.INTO_OR_AFTER)

    drop_here(wmain, f"host:{a.id}")

    assert wmain.treeModel.shape() == [("home", []), ("ops", drawn)]
    assert a.position == (2 if arranged else None)


def test_the_folder_a_host_leaves_closes_the_gap_or_goes_back_to_name_order(
    monkeypatch, app_module
):
    drag_recorders(monkeypatch, app_module)
    wmain, (a, b, c, _nas) = drawn_tree(
        app_module, monkeypatch, "ops/a", "ops/b", "ops/c", "home/nas"
    )
    c.position, a.position, b.position = 0, 1, 2
    wmain.updateTree()
    aim(wmain, "home", DROP.INTO_OR_BEFORE)

    drop_here(wmain, f"host:{a.id}")
    assert (c.position, b.position) == (0, 1)

    drop_here(wmain, f"host:{c.id}")
    assert b.position is None


def test_collapsed_folders_stay_collapsed_through_a_reorder(monkeypatch, app_module):
    """Collapse state is keyed by folder id, so moving rows around it changes nothing."""
    drag_recorders(monkeypatch, app_module)
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/prod/db", "ops/web", "home/nas")
    wmain.treeServers.collapse_row(wmain.treeModel.find("prod")[0])
    wmain.treeServers.collapse_row(wmain.treeModel.find("home")[0])
    aim(wmain, "ops", DROP.AFTER)

    drop_here(wmain, f"folder:{folder_id(app_module, 'home')}")

    assert [node.row[0] for node in wmain.treeModel.roots] == ["ops", "home"]
    collapsed = {wmain.treeModel.get_iter(p).row[0] for p in wmain.treeServers.collapsed}
    assert collapsed == {"prod", "home"}


@pytest.mark.parametrize("selected", ["ops", "y"])
def test_sort_by_name_hands_one_folder_back_to_name_order(monkeypatch, app_module, selected):
    """The selected folder, or a selected host's: its subfolders keep their own order."""
    wmain, (z, y, x, w) = drawn_tree(
        app_module, monkeypatch, "ops/z", "ops/y", "ops/sub/x", "ops/sub/w"
    )
    z.position, y.position = 0, 1
    app_module.folders.folders[folder_id(app_module, "ops/sub")].position = 2
    x.position, w.position = 0, 1
    wmain.updateTree()
    assert wmain.treeModel.shape() == [("ops", ["z", "y", ("sub", ["x", "w"])])]
    wmain.treeServers.selected = wmain.treeModel.find(selected)[1]

    wmain.sort_selected_folder()
    wmain.sort_selected_folder()

    assert wmain.treeModel.shape() == [("ops", [("sub", ["x", "w"]), "y", "z"])]
    assert wmain.writes == 1


@pytest.mark.parametrize(
    ("arranged", "drawn"),
    [
        (True, ["b", "b (copy)", "a", "b (backup)"]),
        (False, ["a", "b", "b (backup)", "b (copy)"]),
    ],
)
def test_a_duplicate_sits_after_its_original_only_in_an_arranged_folder(
    monkeypatch, app_module, arranged, drawn
):
    """In name order the copy sorts in like any new host -- here after `b (backup)`,
    which placing it beside its original would not have respected."""
    wmain, (a, b, backup) = drawn_tree(app_module, monkeypatch, "ops/a", "ops/b", "ops/b (backup)")
    if arranged:
        b.position, a.position, backup.position = 0, 1, 2
        wmain.updateTree()
    wmain.treeServers.selected = wmain.treeModel.find("b")[1]
    wmain._context_tree_path = None
    wmain.get_group = lambda _iter: "ops"

    wmain.duplicate_selected_host()

    assert wmain.treeModel.shape() == [("ops", drawn)]


def test_collapsed_folders_are_recorded_and_restored_by_id(monkeypatch, app_module):
    wmain, _made = drawn_tree(app_module, monkeypatch, "ops/prod/db", "home/nas")
    wmain.treeServers.collapse_row(wmain.treeModel.find("prod")[0])
    wmain.treeServers.collapse_row(wmain.treeModel.find("home")[0])
    recorded = wmain.get_collapsed_folder_ids()
    assert sorted(recorded) == sorted(
        [folder_id(app_module, "ops/prod"), folder_id(app_module, "home")]
    )

    # A new folder sorts ahead of both, so every row position shifts. Ids do not.
    app_module.folders.add(app_module.ROOT_FOLDER, "archive")
    wmain.updateTree()

    collapsed = {wmain.treeModel.get_iter(p).row[0] for p in wmain.treeServers.collapsed}
    assert collapsed == {"prod", "home"}


def test_the_first_start_after_upgrading_restores_row_positions(monkeypatch, app_module):
    monkeypatch.setattr(
        app_module.Gtk,
        "TreePath",
        types.SimpleNamespace(new_from_string=lambda s: FakeTreePath(int(i) for i in s.split(":"))),
    )
    monkeypatch.setattr(app_module.conf, "COLLAPSED_FOLDER_IDS", None)
    monkeypatch.setattr(app_module.conf, "COLLAPSED_FOLDERS", "1")
    made = hosts_named(app_module, "home/nas", "ops/web")
    wmain = make_wmain_for_tree(app_module, monkeypatch, {"home": [made[0]], "ops": [made[1]]})

    wmain.updateTree()

    assert wmain.treeServers.collapsed == {(1,)}
    assert app_module.conf.COLLAPSED_FOLDERS is None


def test_folder_fakes_offer_only_what_gtk_has():
    """The fakes above stand in for real widgets; a method the real class lacks would
    pass here and fail in the application (#30, #41)."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for name in (
        "clear",
        "append",
        "get_value",
        "set_value",
        "get_iter_first",
        "get_iter",
        "foreach",
    ):
        assert hasattr(RecordingTreeStore, name) and hasattr(Gtk.TreeStore, name), name
    for name in (
        "get_selection",
        "get_dest_row_at_pos",
        "get_path_at_pos",
        "set_drag_dest_row",
        "stop_emission_by_name",
        "expand_all",
        "collapse_row",
        "row_expanded",
        "expand_to_path",
        "set_cursor",
    ):
        assert hasattr(FolderTreeView, name) and hasattr(Gtk.TreeView, name), name
    for name in ("get_selected", "unselect_all"):
        assert hasattr(Gtk.TreeSelection, name), name
    for name in ("get_target", "set", "get_data"):
        assert hasattr(DragData, name) and hasattr(Gtk.SelectionData, name), name
    assert hasattr(Gtk.TreePath, "copy")


# -- a console is given six of the application's keys before they run (#419) -------------


class KeyWindow:
    """The window a key press reaches: what has the keyboard, and what is propagated to it."""

    def __init__(self, focus, handled=True):
        self.focus = focus
        self.handled = handled
        self.propagated = []

    def get_focus(self):
        return self.focus

    def propagate_key_event(self, event):
        self.propagated.append(event)
        return self.handled


def press_in_window(app_module, monkeypatch, focus, name, handled=True):
    """Press the key GCM names `name` with `focus` having the keyboard.

    Returns what `on_window_key_press` answered, and the window it was given.
    """
    monkeypatch.setattr(app_module, "get_key_name", lambda _event: name)
    window = KeyWindow(focus, handled)
    event = object()
    answered = object.__new__(app_module.Wmain).on_window_key_press(window, event)
    window.event = event
    return answered, window


@pytest.mark.parametrize("name", sorted(shortcuts.CONSOLE_FIRST_KEYS))
def test_a_console_is_given_a_fixed_accelerators_key_before_the_accelerator(
    app_module, monkeypatch, name
):
    """GTK runs an accelerator before the focused widget sees the key, which took Ctrl+E,
    Ctrl+R and Ctrl+Q from the program in a console. True ends the key press there, so the
    accelerator never runs."""
    terminal = app_module.Vte.Terminal()
    terminal.child_pid = 4242  # a program is running in it

    answered, window = press_in_window(app_module, monkeypatch, terminal, name)

    assert answered is True
    assert window.propagated == [window.event]


@pytest.mark.parametrize("name", sorted(shortcuts.CONSOLE_FIRST_KEYS))
def test_a_console_with_no_program_is_not_given_the_key_first(app_module, monkeypatch, name):
    """VTE takes the key and has nobody to give it to, so it goes on to the accelerator (#425)."""
    terminal = app_module.Vte.Terminal()
    terminal.child_pid = None

    answered, window = press_in_window(app_module, monkeypatch, terminal, name)

    assert answered is False
    assert window.propagated == []


def test_a_key_the_console_does_not_handle_goes_on_to_the_accelerator(app_module, monkeypatch):
    """False lets GTK carry on, to the accelerator, as it does for a VNC desktop."""
    terminal = app_module.Vte.Terminal()
    terminal.child_pid = 4242

    answered, window = press_in_window(app_module, monkeypatch, terminal, "CTRL+Q", handled=False)

    assert answered is False
    assert len(window.propagated) == 1


@pytest.mark.parametrize(
    "name", ["CTRL+SHIFT+S", "CTRL+SHIFT+H", "CTRL+SHIFT+U", "CTRL+COMMA", "CTRL+W", "F5", "A"]
)
def test_any_other_key_in_a_console_is_the_accelerators_to_run_first(app_module, monkeypatch, name):
    """The rest are GCM's [shortcuts], which `on_terminal_keypress` runs when the
    accelerator has not, and the fixed accelerators a console never gets first."""
    terminal = app_module.Vte.Terminal()

    answered, window = press_in_window(app_module, monkeypatch, terminal, name)

    assert answered is False
    assert window.propagated == []


@pytest.mark.parametrize("name", sorted(shortcuts.CONSOLE_FIRST_KEYS))
def test_with_the_keyboard_outside_a_console_the_accelerator_acts(app_module, monkeypatch, name):
    """The server tree, the search box and a tab without a terminal: Ctrl+E edits a host
    from the tree, and Ctrl+Q quits."""
    answered, window = press_in_window(app_module, monkeypatch, object(), name)

    assert answered is False
    assert window.propagated == []


def test_the_key_is_named_only_for_a_console(app_module, monkeypatch):
    """Anything else with the keyboard costs no name: the handler runs for every key."""

    def never_named(_event):
        raise AssertionError("named a key with the keyboard outside a console")

    monkeypatch.setattr(app_module, "get_key_name", never_named)
    window = KeyWindow(object())

    answered = object.__new__(app_module.Wmain).on_window_key_press(window, object())

    assert answered is False


# -- the key after a prefix key goes to the program (#452) ------------------------------


class PrefixWindow(KeyWindow):
    """A window whose propagated key records whether the shortcuts were being skipped."""

    def __init__(self, focus, handled=True):
        super().__init__(focus, handled)
        self.passing = []

    def propagate_key_event(self, event):
        self.passing.append(self.focus.prefix_passing)
        return super().propagate_key_event(event)


def prefix_console(app_module, monkeypatch, global_keys="CTRL+B", host_keys=None, pid=4242):
    """A console with a program, in a configuration whose prefix keys are given."""
    monkeypatch.setattr(app_module.conf, "PREFIX_KEYS", global_keys, raising=False)
    terminal = app_module.Vte.Terminal()
    terminal.child_pid = pid
    terminal.prefix_passing = False
    if host_keys is not None:
        host = app_module.Host("g", "n", "", "h", "u", "p", "", "22", "", "", "", "", "")
        host.prefix_keys = host_keys
        terminal.host = host
        monkeypatch.setattr(app_module, "groups", {"g": [host]}, raising=False)
    else:
        monkeypatch.setattr(app_module, "groups", {}, raising=False)
    return terminal


def press_keys(app_module, monkeypatch, terminal, *keys, handled=True):
    """Press each of `keys`, given as (GCM's name, GDK's name), in order, and answer each."""
    window = PrefixWindow(terminal, handled)
    wmain = object.__new__(app_module.Wmain)
    answers = []
    for name, keyval_name in keys:
        monkeypatch.setattr(app_module, "get_key_name", lambda _event, name=name: name)
        monkeypatch.setattr(app_module, "keyval_name_of", lambda _event, k=keyval_name: k)
        answers.append(wmain.on_window_key_press(window, object()))
    return answers, window


SAVE = ("CTRL+SHIFT+S", "S")
PREFIX = ("CTRL+B", "b")


def test_the_key_after_a_prefix_key_is_given_to_the_console_and_not_to_gcm(app_module, monkeypatch):
    terminal = prefix_console(app_module, monkeypatch)

    answers, window = press_keys(app_module, monkeypatch, terminal, PREFIX, SAVE)

    assert answers == [True, True]
    assert len(window.propagated) == 2
    # Both with the shortcuts skipped, and the skip is over when the key is.
    assert window.passing == [True, True]
    assert terminal.prefix_passing is False


def test_the_key_after_that_is_gcms_again(app_module, monkeypatch):
    terminal = prefix_console(app_module, monkeypatch)

    answers, window = press_keys(app_module, monkeypatch, terminal, PREFIX, SAVE, SAVE)

    assert answers == [True, True, False]
    assert len(window.propagated) == 2


def test_a_modifier_alone_after_a_prefix_key_keeps_the_pass(app_module, monkeypatch):
    terminal = prefix_console(app_module, monkeypatch)
    shift = ("CTRL+SHIFT", "Shift_L")

    answers, _window = press_keys(app_module, monkeypatch, terminal, PREFIX, shift, SAVE, SAVE)

    assert answers == [True, False, True, False]


def test_the_key_after_a_prefix_is_given_even_when_the_console_does_not_handle_it(
    app_module, monkeypatch
):
    """True, so the accelerator never runs on a key the program was to have."""
    terminal = prefix_console(app_module, monkeypatch)

    answers, _window = press_keys(
        app_module, monkeypatch, terminal, PREFIX, ("F11", "F11"), ("F11", "F11"), handled=False
    )

    assert answers == [True, True, False]


def test_with_no_prefix_key_named_nothing_is_given(app_module, monkeypatch):
    terminal = prefix_console(app_module, monkeypatch, global_keys="")

    answers, window = press_keys(app_module, monkeypatch, terminal, PREFIX, SAVE)

    assert answers == [False, False]
    assert window.propagated == []


def test_a_console_with_no_program_is_not_armed(app_module, monkeypatch):
    terminal = prefix_console(app_module, monkeypatch, pid=None)

    answers, window = press_keys(app_module, monkeypatch, terminal, PREFIX, SAVE)

    assert answers == [False, False]
    assert window.propagated == []
    assert terminal.prefix_armed is False


def test_a_console_whose_program_ended_after_the_prefix_is_disarmed(app_module, monkeypatch):
    terminal = prefix_console(app_module, monkeypatch)
    press_keys(app_module, monkeypatch, terminal, PREFIX)
    terminal.child_pid = None

    answers, _window = press_keys(app_module, monkeypatch, terminal, SAVE)

    assert answers == [False]
    terminal.child_pid = 4242
    answers, _window = press_keys(app_module, monkeypatch, terminal, SAVE)
    assert answers == [False]


def test_a_hosts_prefix_keys_add_to_the_global_ones(app_module, monkeypatch):
    terminal = prefix_console(app_module, monkeypatch, host_keys="CTRL+A")
    ctrl_a = ("CTRL+A", "a")

    answers, _window = press_keys(
        app_module, monkeypatch, terminal, ctrl_a, SAVE, PREFIX, SAVE, SAVE
    )

    assert answers == [True, True, True, True, False]


def test_a_hosts_prefix_keys_are_read_from_the_configuration_by_its_id(app_module, monkeypatch):
    """An edit in the host dialog reaches a tab already open, which keeps the old record."""
    terminal = prefix_console(app_module, monkeypatch, global_keys="", host_keys="")
    edited = terminal.host.clone()
    edited.id = terminal.host.id
    edited.prefix_keys = "CTRL+A"
    monkeypatch.setattr(app_module, "groups", {"g": [edited]}, raising=False)

    answers, _window = press_keys(app_module, monkeypatch, terminal, ("CTRL+A", "a"), SAVE)

    assert answers == [True, True]


def test_a_custom_key_is_still_typed_while_the_shortcuts_are_skipped(app_module, monkeypatch):
    """`[keys]` sequences are the program's text, so only [shortcuts] are skipped (#452)."""
    wmain = object.__new__(app_module.Wmain)
    fed: list[bytes] = []
    terminal = types.SimpleNamespace(prefix_passing=True, feed_child=fed.append)
    monkeypatch.setattr(app_module, "get_key_name", lambda _event: "CTRL+SHIFT+S")
    monkeypatch.setattr(app_module, "custom_keys", {"CTRL+SHIFT+S": b"x"})
    monkeypatch.setattr(app_module, "shortcuts", {})
    event = types.SimpleNamespace(keyval=0, state=0)

    assert wmain.on_terminal_keypress(terminal, event) is True
    assert fed == [b"x"]


def test_a_shortcut_is_skipped_while_the_key_is_the_programs(app_module, monkeypatch):
    wmain = object.__new__(app_module.Wmain)
    saved: list[object] = []
    wmain.show_save_buffer = saved.append
    wmain.hold_key = lambda _widget, _event: False
    monkeypatch.setattr(app_module, "get_key_name", lambda _event: "CTRL+SHIFT+S")
    monkeypatch.setattr(app_module, "shortcuts", {"CTRL+SHIFT+S": app_module._SAVE})
    event = types.SimpleNamespace(keyval=0, state=0)

    passing = types.SimpleNamespace(prefix_passing=True)
    assert wmain.on_terminal_keypress(passing, event) is False
    assert saved == []

    plain = types.SimpleNamespace(prefix_passing=False)
    assert wmain.on_terminal_keypress(plain, event) is True
    assert saved == [plain]


def test_a_vnc_desktop_with_the_keyboard_is_given_every_key(app_module, monkeypatch):
    """Unchanged (#234): the desktop gets GCM's shortcuts too, not only the six."""

    class Display:
        pass

    monkeypatch.setattr(app_module, "GtkVnc", types.SimpleNamespace(Display=Display))
    for name in ("CTRL+W", "CTRL+Q", "CTRL+SHIFT+S", "A"):
        answered, window = press_in_window(app_module, monkeypatch, Display(), name)

        assert answered is True, name
        assert window.propagated == [window.event]


def test_without_gtk_vnc_only_a_console_is_given_a_key_first(app_module, monkeypatch):
    monkeypatch.setattr(app_module, "GtkVnc", None)

    answered, window = press_in_window(app_module, monkeypatch, object(), "CTRL+W")

    assert answered is False
    assert window.propagated == []


def test_gtk_vnc_is_given_a_stored_password_of_spaces_alone(app_module, monkeypatch):
    """The host dialog saves one as it was typed (#634), so the viewer is given it as one: it
    asks only where the host has none."""
    kinds = types.SimpleNamespace(PASSWORD=1, USERNAME=2)
    monkeypatch.setattr(
        app_module, "GtkVnc", types.SimpleNamespace(DisplayCredential=kinds), raising=False
    )
    page = object.__new__(app_module.VncPage)
    page.host = make_host(app_module)
    page.ask = lambda *_args, **_kwargs: "asked"

    page.host.password = "   "
    assert page.credential(kinds.PASSWORD) == "   "
    page.host.password = ""
    assert page.credential(kinds.PASSWORD) == "asked"


def test_the_key_window_fake_offers_only_what_gtk_has():
    """The window above stands in for a real one; a method the real class lacks would pass
    here and fail in the application (#30, #41)."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    gi.require_version("Vte", "2.91")
    from gi.repository import Gtk, Vte

    for name in ("get_focus", "propagate_key_event"):
        assert hasattr(KeyWindow, name) and hasattr(Gtk.Window, name), name
    # What a console's focus is: GCM adds nothing to the class, it uses Vte's own.
    assert issubclass(Vte.Terminal, Gtk.Widget)


# --- GCM_TRACE's drag lines (#507) ---------------------------------------------------------


@pytest.fixture
def drag_trace():
    """Drag tracing on, written to a buffer, and off again after."""
    from gnome_connection_manager.utils import trace

    out = io.StringIO()
    trace.configure({"GCM_TRACE": "drag"}, stream=out)
    yield out
    trace.configure({})


class TracedNotebook(DraggingNotebook):
    def __init__(self, number, pages=(), backend="GdkX11Display"):
        super().__init__(list(pages), backend)
        self.trace_number = number


class ExplodingNotebook:
    @property
    def trace_number(self):
        raise RuntimeError("destroyed widget")


def _page(name):
    return types.SimpleNamespace(trace_name=name, get_parent=lambda: None)


def test_a_swallowed_motion_names_its_notebook_and_whether_it_is_the_source(
    app_module, monkeypatch, drag_trace
):
    wmain = _pointer_wmain(app_module, monkeypatch)
    wmain.dragged_tab = object()
    wmain.dragged_from = 1
    motion = types.SimpleNamespace(state=BUTTON1)

    assert wmain.on_notebook_motion(TracedNotebook(1), motion) is True
    assert wmain.on_notebook_motion(TracedNotebook(2), motion) is True
    assert wmain.on_notebook_motion(TracedNotebook(2), types.SimpleNamespace(state=0)) is False

    lines = drag_trace.getvalue().splitlines()
    assert len(lines) == 2
    assert "motion swallowed on notebook 1 (own drag source 1)" in lines[0]
    assert "motion swallowed on notebook 2 (other drag source 1)" in lines[1]


class RaisingHandler(logging.Handler):
    def emit(self, record):
        raise OSError("stderr closed")


@pytest.mark.parametrize("failing", ["handler", "notebook"])
@pytest.mark.parametrize(
    ("dragged", "state", "swallowed"),
    [(object(), BUTTON1, True), (object(), 0, False), (None, BUTTON1, False)],
)
def test_a_failing_trace_changes_no_result(
    app_module, monkeypatch, drag_trace, failing, dragged, state, swallowed
):
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    wmain.dragged_tab = dragged
    wmain.dragged_context = None if dragged is None else object()
    notebook = TracedNotebook(1)
    if failing == "handler":
        logger = logging.getLogger("gnome_connection_manager.drag")
        monkeypatch.setattr(logger, "handlers", [RaisingHandler()])
    else:
        notebook = ExplodingNotebook()

    assert wmain.on_notebook_motion(notebook, types.SimpleNamespace(state=state)) is swallowed
    # The release ends the drag that is on, and GTK's with it, trace or no trace (#537).
    assert wmain.on_notebook_button_release(notebook, types.SimpleNamespace(button=1)) is False
    assert wmain.dragged_tab is None
    assert len(cancel.calls) == (0 if dragged is None else 1)
    # And so does the press, for a drag whose release reached no notebook (#533).
    wmain.dragged_tab = dragged
    wmain.dragged_context = None if dragged is None else object()
    assert wmain.on_notebook_button_press(notebook, types.SimpleNamespace(button=1)) is False
    assert wmain.dragged_tab is None
    assert len(cancel.calls) == (0 if dragged is None else 2)


def test_a_release_is_logged_with_whether_a_drag_is_on(app_module, monkeypatch, drag_trace):
    """#537: each release that reaches a tab bar says whether a drag was on, and returns
    False so GtkNotebook still sees it. Another button's release ends nothing."""
    wmain = _pointer_wmain(app_module, monkeypatch)

    assert (
        wmain.on_notebook_button_release(TracedNotebook(2), types.SimpleNamespace(button=1))
        is False
    )
    wmain.dragged_tab = page = _page("web01")
    assert (
        wmain.on_notebook_button_release(TracedNotebook(3), types.SimpleNamespace(button=3))
        is False
    )
    assert wmain.dragged_tab is page
    assert (
        wmain.on_notebook_button_release(TracedNotebook(3), types.SimpleNamespace(button=1))
        is False
    )
    assert wmain.dragged_tab is None

    lines = drag_trace.getvalue().splitlines()
    assert len(lines) == 4, lines
    assert lines[0].endswith("button-release: button 1 on notebook 2, no drag on"), lines[0]
    assert lines[1].endswith("button-release: button 3 on notebook 3, drag of web01 on"), lines[1]
    assert lines[2].endswith("button-release: button 1 on notebook 3, drag of web01 on"), lines[2]
    # With no context kept, only GCM's side ended.
    assert lines[3].endswith(
        "stale drag ended at a release: web01, GTK's drag not cancelled, no context kept"
    ), lines[3]


def test_a_press_is_logged_and_a_stale_drag_it_ends_is_named(app_module, monkeypatch, drag_trace):
    wmain = _pointer_wmain(app_module, monkeypatch)
    wmain.dragged_tab = _page("web01")

    wmain.on_notebook_button_press(TracedNotebook(3), types.SimpleNamespace(button=1))
    wmain.on_notebook_button_press(TracedNotebook(3), types.SimpleNamespace(button=3))

    text = drag_trace.getvalue()
    assert "button-press: button 1 on notebook 3" in text
    assert "button-press: button 3 on notebook 3" in text
    assert text.count("stale drag ended: web01") == 1


def test_a_stale_drag_says_whether_gtks_drag_was_cancelled(app_module, monkeypatch, drag_trace):
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    wmain.dragged_tab, wmain.dragged_context = _page("web01"), object()

    wmain.on_notebook_button_press(TracedNotebook(3), types.SimpleNamespace(button=1))
    wmain.dragged_tab = _page("db02")  # a drag that kept no context
    wmain.on_notebook_button_press(TracedNotebook(3), types.SimpleNamespace(button=1))
    wmain.on_notebook_button_press(TracedNotebook(3), types.SimpleNamespace(button=1))

    lines = [line for line in drag_trace.getvalue().splitlines() if "stale drag ended" in line]
    assert len(lines) == 2
    assert lines[0].endswith("stale drag ended: web01, cancelling GTK's drag")
    assert lines[1].endswith("stale drag ended: db02, GTK's drag not cancelled, no context kept")
    assert len(cancel.calls) == 1


def test_a_stale_drag_a_release_ends_says_whether_gtks_drag_was_cancelled(
    app_module, monkeypatch, drag_trace
):
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    wmain.dragged_tab, wmain.dragged_context = _page("web01"), object()

    wmain.on_notebook_button_release(TracedNotebook(3), types.SimpleNamespace(button=1))
    wmain.dragged_tab = _page("db02")  # a drag that kept no context
    wmain.on_notebook_button_release(TracedNotebook(3), types.SimpleNamespace(button=1))
    wmain.on_notebook_button_release(TracedNotebook(3), types.SimpleNamespace(button=1))

    lines = [line for line in drag_trace.getvalue().splitlines() if "stale drag ended" in line]
    assert len(lines) == 2
    assert lines[0].endswith("stale drag ended at a release: web01, cancelling GTK's drag")
    assert lines[1].endswith(
        "stale drag ended at a release: db02, GTK's drag not cancelled, no context kept"
    )
    assert len(cancel.calls) == 1


def test_a_press_after_a_release_that_ended_a_drag_finds_none(app_module, monkeypatch, drag_trace):
    """Only the line the release wrote says a drag was ended: the press that follows it
    traces itself and nothing more, and the press's own words stay the press's (#537)."""
    wmain, cancel = _cancelling_wmain(app_module, monkeypatch)
    wmain.dragged_tab, wmain.dragged_context = _page("web01"), object()

    wmain.on_notebook_button_release(TracedNotebook(3), types.SimpleNamespace(button=1))
    wmain.on_notebook_button_press(TracedNotebook(3), types.SimpleNamespace(button=1))

    text = drag_trace.getvalue()
    assert text.count("stale drag ended at a release: web01") == 1
    assert "stale drag ended: " not in text
    assert "button-press: button 1 on notebook 3" in text
    assert len(cancel.calls) == 1


def _drag_that_gtk_cancels_under_wayland(app_module, monkeypatch):
    """A drag of `db01` begun on a Wayland notebook, with a `Gtk.drag_cancel` that makes the
    notebook emit what GTK's does, `drag-failed` with ERROR and then `drag-end`. The Wmain,
    the notebook, and what `GLib.idle_add` was asked to run."""
    results = types.SimpleNamespace(ERROR=types.SimpleNamespace(value_nick="error"))
    monkeypatch.setattr(app_module.Gtk, "DragResult", results)
    scheduled = []
    monkeypatch.setattr(
        app_module.GLib, "idle_add", lambda callback, *args: scheduled.append((callback, args))
    )
    wmain = object.__new__(app_module.Wmain)
    wmain.console_windows = ()
    wmain.collect_notebooks = lambda _widget: []
    wmain.console_side = lambda: None
    page = _page("db01")
    page.terminal = types.SimpleNamespace(screen="secret-text")
    notebook = TracedNotebook(2, [page], "GdkWaylandDisplay")

    def drag_cancel(context):
        wmain.on_notebook_drag_failed(notebook, context, results.ERROR)
        wmain.on_notebook_drag_end(notebook, context)

    monkeypatch.setattr(app_module.Gtk, "drag_cancel", drag_cancel)
    wmain.on_notebook_drag_begin(notebook, object())
    return wmain, notebook, scheduled


def test_a_stale_drag_is_logged_before_the_signals_of_its_cancel(
    app_module, monkeypatch, drag_trace
):
    """Read top to bottom, a trace shows the press, then the drag it found, then what the
    cancel made GTK emit: no window queued, and nothing of the console in any line."""
    wmain, notebook, scheduled = _drag_that_gtk_cancels_under_wayland(app_module, monkeypatch)

    wmain.on_notebook_button_press(notebook, types.SimpleNamespace(button=1))

    lines = drag_trace.getvalue().splitlines()
    wanted = (
        "drag-begin: db01 from notebook 2",
        "button-press: button 1 on notebook 2",
        "stale drag ended: db01, cancelling GTK's drag",
        "drag-failed: ?, result error, wayland True, move out queued False",
        "drag-end: ? on notebook 2",
    )
    at = [next(i for i, line in enumerate(lines) if text in line) for text in wanted]
    assert at == sorted(at) and len(set(at)) == len(wanted), lines
    assert [callback for callback, _ in scheduled] == [wmain.trace_tabs_after_drag]
    assert "secret-text" not in drag_trace.getvalue()


def test_a_drag_a_release_ends_is_logged_before_the_signals_of_its_cancel(
    app_module, monkeypatch, drag_trace
):
    """The same order for a release (#537): the release, then the drag it ended, in words
    the press's do not share, then what the cancel made GTK emit. No window is queued."""
    wmain, notebook, scheduled = _drag_that_gtk_cancels_under_wayland(app_module, monkeypatch)

    wmain.on_notebook_button_release(notebook, types.SimpleNamespace(button=1))

    written = drag_trace.getvalue()
    lines = written.splitlines()
    wanted = (
        "drag-begin: db01 from notebook 2",
        "button-release: button 1 on notebook 2, drag of db01 on",
        "stale drag ended at a release: db01, cancelling GTK's drag",
        "drag-failed: ?, result error, wayland True, move out queued False",
        "drag-end: ? on notebook 2",
    )
    at = [next(i for i, line in enumerate(lines) if text in line) for text in wanted]
    assert at == sorted(at) and len(set(at)) == len(wanted), lines
    assert [callback for callback, _ in scheduled] == [wmain.trace_tabs_after_drag]
    assert "stale drag ended: " not in written
    assert "secret-text" not in written


def test_begin_end_and_failed_are_logged(app_module, monkeypatch, drag_trace):
    results = types.SimpleNamespace(ERROR=types.SimpleNamespace(value_nick="error"))
    monkeypatch.setattr(app_module.Gtk, "DragResult", results)
    scheduled = []
    monkeypatch.setattr(
        app_module.GLib, "idle_add", lambda callback, *args: scheduled.append((callback, args))
    )
    wmain = object.__new__(app_module.Wmain)
    wmain.dragged_tab = None
    wmain.console_windows = ()
    wmain.collect_notebooks = lambda _widget: []
    wmain.console_side = lambda: None
    notebook = TracedNotebook(4, [_page("db01")], "GdkWaylandDisplay")

    wmain.on_notebook_drag_begin(notebook, None)
    wmain.on_notebook_drag_failed(notebook, None, results.ERROR)
    wmain.on_notebook_drag_end(notebook, None)

    text = drag_trace.getvalue()
    assert "drag-begin: db01 from notebook 4, place not read during a drag" in text
    assert "drag-failed: db01, result error, wayland True, move out queued True" in text
    assert "drag-end: db01 on notebook 4" in text
    assert [callback for callback, _ in scheduled] == [
        wmain.move_out_after_drag,
        wmain.trace_tabs_after_drag,
    ]


def test_no_idle_is_queued_when_drag_tracing_is_off(app_module, monkeypatch):
    scheduled = []
    monkeypatch.setattr(app_module.GLib, "idle_add", lambda *args: scheduled.append(args))
    wmain = object.__new__(app_module.Wmain)
    wmain.dragged_tab = None

    wmain.on_notebook_drag_end(TracedNotebook(1), None)

    assert scheduled == []


@pytest.mark.parametrize(("still_on", "word"), [(True, "STILL ON"), (False, "over")])
def test_the_moves_after_a_drop_say_whether_the_drag_is_still_on(
    app_module, monkeypatch, drag_trace, still_on, word
):
    wmain = object.__new__(app_module.Wmain)
    wmain.dragged_tab = object() if still_on else None
    # The page is closed, so neither question about the pointer is asked (#534, #538).
    wmain.pointer_on_split_bar = lambda: False
    wmain.notebook_under_pointer = lambda: None
    page = _page("app01")

    assert wmain.join_after_drop(page, TracedNotebook(2)) is False
    assert wmain.move_out_after_drag(page) is False

    text = drag_trace.getvalue()
    assert f"join_after_drop: app01 to notebook 2, drag is {word}" in text
    assert f"move_out_after_drag: app01, drag is {word}" in text


def test_a_join_logs_the_tab_and_never_the_console(app_module, monkeypatch, drag_trace):
    wmain = object.__new__(app_module.Wmain)
    wmain.dragged_tab = None
    page = _page("app01")
    page.terminal = types.SimpleNamespace(screen="secret-text")
    page.get_parent = lambda: object()
    wmain.move_page = lambda *_args: None
    wmain.focus_console = lambda *_args: None

    wmain.join_after_drop(page, TracedNotebook(2))

    assert "app01" in drag_trace.getvalue()
    assert "secret-text" not in drag_trace.getvalue()


class TabsNotebook(TracedNotebook):
    def __init__(self, number, pages, label_parent_ok=True):
        super().__init__(number, pages)
        self.label_parent_ok = label_parent_ok

    def get_n_pages(self):
        return len(self.pages)

    def get_tab_label(self, page):
        return types.SimpleNamespace(get_parent=lambda: self if self.label_parent_ok else None)


def test_the_tabs_after_a_drag_list_a_stray_label_and_wait_for_the_drag(app_module, drag_trace):
    wmain = object.__new__(app_module.Wmain)
    wmain.console_windows = ()
    first = TabsNotebook(1, [_page("a"), _page("b")])
    second = TabsNotebook(2, [_page("c")], label_parent_ok=False)
    wmain.collect_notebooks = lambda _widget: [first, second]
    wmain.console_side = lambda: None
    wmain.console_notebooks = lambda: [first, second]
    wmain.dragged_tab = object()

    assert wmain.trace_tabs_after_drag() is False
    assert drag_trace.getvalue() == ""

    wmain.dragged_tab = None
    assert wmain.trace_tabs_after_drag() is False

    text = drag_trace.getvalue()
    assert "notebook 1 (pane 1 of 2): a, b" in text
    assert "notebook 2 (pane 2 of 2): c" in text
    assert "stray labels: c" in text


def test_every_trace_note_in_app_passes_a_function():
    """A message built at the call site would run while the area is off (#507)."""
    source = Path(__file__).parent.parent / "src" / "gnome_connection_manager" / "app.py"
    calls = [
        node
        for node in ast.walk(ast.parse(source.read_text()))
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "note"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "trace"
    ]
    assert len(calls) >= 10
    assert all(len(c.args) == 2 and isinstance(c.args[1], ast.Lambda) for c in calls)

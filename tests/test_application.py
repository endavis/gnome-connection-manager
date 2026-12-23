"""Tests for GcmApplication action wrappers that don't require GTK windows."""

from __future__ import annotations

import inspect
import logging
import re
import signal
import types
from pathlib import Path

import pytest

from gnome_connection_manager.utils.shortcuts import parse_custom_keys


class TerminalStub:
    def __init__(self):
        self.copied = 0
        self.pasted = 0


class ControllerStub:
    def __init__(self):
        self.calls: list[tuple[str, object | None]] = []
        self.terminal = TerminalStub()

    def on_btnCluster_clicked(self, arg):
        self.calls.append(("cluster", arg))

    def on_importar_servidores1_activate(self, arg):
        self.calls.append(("import", arg))

    def on_exportar_servidores1_activate(self, arg):
        self.calls.append(("export", arg))

    def show_save_buffer(self, terminal):
        self.calls.append(("save-buffer", terminal))

    def get_target_terminal(self):
        self.calls.append(("target", None))
        return self.terminal

    def clear_context_terminal(self):
        self.calls.append(("clear", None))

    # Terminal helpers
    def terminal_copy(self, terminal):
        terminal.copied += 1
        self.calls.append(("copy", terminal))

    def terminal_paste(self, terminal, single_line: bool = False):
        terminal.pasted += 1
        self.calls.append(("paste-single-line" if single_line else "paste", terminal))

    def terminal_copy_paste(self, terminal):
        self.calls.append(("copy-paste", terminal))

    def terminal_select_all(self, terminal):
        self.calls.append(("select-all", terminal))

    def terminal_copy_all(self, terminal):
        self.calls.append(("copy-all", terminal))

    def terminal_zoom_in(self, terminal):
        self.calls.append(("zoom-in", terminal))

    def terminal_zoom_out(self, terminal):
        self.calls.append(("zoom-out", terminal))

    def terminal_zoom_reset(self, terminal):
        self.calls.append(("zoom-reset", terminal))

    def on_btnHSplit_clicked(self, arg):
        self.calls.append(("split-h", arg))

    def on_btnVSplit_clicked(self, arg):
        self.calls.append(("split-v", arg))

    def on_btnUnsplit_clicked(self, arg):
        self.calls.append(("unsplit", arg))

    def move_all_to_main_window(self):
        self.calls.append(("all-to-main-window", None))

    def on_btnSearchBack_clicked(self, arg):
        self.calls.append(("search-back", arg))

    def on_btnSearch_clicked(self, arg):
        self.calls.append(("search", arg))

    def on_btnDonate_clicked(self, arg):
        self.calls.append(("donate", arg))

    # The tab actions: the wrapper, and what it is given to run for the tab.
    def trigger_tab_action(self, action):
        self.calls.append(("tab-action", None))
        action()

    def reset_console(self):
        self.calls.append(("reset", None))

    def reset_and_clear_console(self):
        self.calls.append(("reset-and-clear", None))

    def clone_console(self):
        self.calls.append(("clone", None))

    def rename_console(self):
        self.calls.append(("rename", None))

    def reconnect_console(self):
        self.calls.append(("reconnect", None))

    def close_console(self):
        self.calls.append(("close", None))

    def move_console(self):
        self.calls.append(("move", None))


def test_application_cluster_action_invokes_controller(app_module):
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_cluster(None, None)

    assert ("cluster", None) in controller.calls


def test_application_import_export_actions_forward_calls(app_module):
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_import_hosts(None, None)
    app._on_action_export_hosts(None, None)

    assert ("import", None) in controller.calls
    assert ("export", None) in controller.calls


def test_application_copy_action_uses_target_terminal(app_module):
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_copy(None, None)

    assert controller.terminal.copied == 1
    assert ("clear", None) in controller.calls


def test_application_copy_action_no_terminal_still_clears(app_module):
    app = app_module.GcmApplication()

    class EmptyController(ControllerStub):
        def get_target_terminal(self):
            self.calls.append(("target", None))
            return None

    controller = EmptyController()
    app._controller = controller

    app._on_action_copy(None, None)

    assert controller.terminal.copied == 0
    assert controller.calls[-1] == ("clear", None)


def test_application_save_buffer_calls_show_and_clears(app_module):
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_save_buffer(None, None)

    assert ("save-buffer", controller.terminal) in controller.calls
    assert controller.calls[-1] == ("clear", None)


def test_application_select_copy_all_actions(app_module):
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_select_all(None, None)
    app._on_action_copy_all(None, None)

    assert ("select-all", controller.terminal) in controller.calls
    assert ("copy-all", controller.terminal) in controller.calls


def test_application_copy_paste_action_uses_target_terminal(app_module):
    """The one copy or paste action no test called (#256)."""
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_copy_paste(None, None)

    assert controller.calls == [
        ("target", None),
        ("copy-paste", controller.terminal),
        ("clear", None),
    ]


def test_application_copy_paste_action_no_terminal_still_clears(app_module):
    app = app_module.GcmApplication()

    class EmptyController(ControllerStub):
        def get_target_terminal(self):
            self.calls.append(("target", None))
            return None

    controller = EmptyController()
    app._controller = controller

    app._on_action_copy_paste(None, None)

    assert controller.calls == [("target", None), ("clear", None)]


def test_application_split_actions(app_module):
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_split_horizontal(None, None)
    app._on_action_split_vertical(None, None)
    app._on_action_unsplit(None, None)
    app._on_action_all_to_main_window(None, None)

    assert ("split-h", None) in controller.calls
    assert ("split-v", None) in controller.calls
    assert ("unsplit", None) in controller.calls
    assert ("all-to-main-window", None) in controller.calls


def test_application_paste_single_line_action_asks_for_a_join(app_module):
    """The menu entry is the only way to reach single-line paste (#21)."""
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_paste_single_line(None, None)

    assert ("paste-single-line", controller.terminal) in controller.calls
    assert ("paste", controller.terminal) not in controller.calls


def test_controller_stub_paste_matches_the_real_signature(app_module):
    """A stub that drifts from Wmain.terminal_paste hides real TypeErrors."""
    real = inspect.signature(app_module.Wmain.terminal_paste).parameters
    stub = inspect.signature(ControllerStub.terminal_paste).parameters

    assert list(real) == list(stub)


def test_controller_stub_move_all_matches_the_real_signature(app_module):
    """The stub answers the action as Wmain.move_all_to_main_window does (#404)."""
    real = inspect.signature(app_module.Wmain.move_all_to_main_window).parameters
    stub = inspect.signature(ControllerStub.move_all_to_main_window).parameters

    assert list(real) == list(stub)


@pytest.mark.parametrize(
    "name",
    [
        "trigger_tab_action",
        "reset_console",
        "reset_and_clear_console",
        "clone_console",
        "rename_console",
        "reconnect_console",
        "close_console",
        "move_console",
    ],
)
def test_controller_stub_tab_actions_match_the_real_signatures(app_module, name):
    """The stub's wrapper and tab actions take what the real ones take (#621)."""
    real = inspect.signature(getattr(app_module.Wmain, name)).parameters
    stub = inspect.signature(getattr(ControllerStub, name)).parameters

    assert list(real) == list(stub)


def test_application_search_and_donate_actions(app_module):
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_search_back(None, None)
    app._on_action_search_next(None, None)
    app._on_action_donate(None, None)

    assert ("search-back", None) in controller.calls
    assert ("search", None) in controller.calls
    assert ("donate", None) in controller.calls


@pytest.mark.parametrize(
    ("handler", "ran"),
    [
        ("_on_action_console_reset", "reset"),
        ("_on_action_console_reset_clear", "reset-and-clear"),
        ("_on_action_console_clone", "clone"),
        ("_on_action_console_rename", "rename"),
        ("_on_action_console_reconnect", "reconnect"),
        ("_on_action_console_window", "move"),
    ],
)
def test_application_console_actions(app_module, handler, ran):
    """Each runs its own method, and only through the wrapper, which picks the tab."""
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    getattr(app, handler)(None, None)

    assert controller.calls == [("tab-action", None), (ran, None)]


def test_terminal_actions_carry_no_hardcoded_accelerator(app_module, monkeypatch):
    """Their key comes from [shortcuts]; a fixed accelerator would shadow it (#3, #15)."""
    registered = _registered_accels(app_module, monkeypatch)

    for command, action in app_module.TERMINAL_ACTIONS.items():
        assert registered[action] is None, (
            f"app.{action} hardcodes an accelerator, which would shadow "
            f"the configurable '{command}' shortcut"
        )


def test_no_app_accelerator_collides_with_a_different_terminal_command(app_module, monkeypatch):
    """add-host held <Primary>n while [shortcuts] gave CTRL+N to console_reconnect."""
    registered = _registered_accels(app_module, monkeypatch)
    defaults = {key: command for command, _name, key in app_module.SHORTCUT_DEFAULTS}
    # `save` is not in TERMINAL_ACTIONS, but its default key is the Save Buffer
    # accelerator, so the key has one meaning and runs one command (#419).
    one_command = {("save", "save-buffer")}

    for action, accels in registered.items():
        for accel in accels or ():
            gcm_key = (
                accel.replace("<Primary>", "CTRL+")
                .replace("<Shift>", "SHIFT+")
                .replace("<Alt>", "ALT+")
                .upper()
            )
            command = defaults.get(gcm_key)
            if command is None:
                continue
            assert (command, action) in one_command or (
                app_module.TERMINAL_ACTIONS.get(command) == action
            ), (
                f"app.{action} claims {accel}, which [shortcuts] assigns to "
                f"'{command}' -- the terminal binding can never fire"
            )


def test_no_two_actions_share_an_accelerator(app_module, monkeypatch):
    """Duplicate accelerators silently disable the action registered second."""
    app = app_module.GcmApplication()
    registered: dict[str, list[str] | None] = {}

    def record(name, callback, accels=None, parameter_type=None):
        registered[name] = accels

    def record_stateful(name, initial_state, callback, accels=None):
        registered[name] = accels

    monkeypatch.setattr(
        app_module.Gtk.Application, "do_startup", lambda *_args: None, raising=False
    )
    monkeypatch.setattr(app, "_create_action", record)
    monkeypatch.setattr(app, "_create_stateful_action", record_stateful)
    monkeypatch.setattr(app, "_build_menus", lambda: None)

    app.do_startup()

    owners: dict[str, str] = {}
    for name, accels in registered.items():
        for accel in accels or ():
            assert accel not in owners, f"{accel} claimed by both {owners[accel]} and {name}"
            owners[accel] = name


def _registered_accels(app_module, monkeypatch):
    """Run do_startup with the action registration recorded instead of performed."""
    app = app_module.GcmApplication()
    registered: dict[str, list[str] | None] = {}

    def record(name, callback, accels=None, parameter_type=None):
        registered[name] = accels

    def record_stateful(name, initial_state, callback, accels=None):
        registered[name] = accels

    monkeypatch.setattr(
        app_module.Gtk.Application, "do_startup", lambda *_args: None, raising=False
    )
    monkeypatch.setattr(app, "_create_action", record)
    monkeypatch.setattr(app, "_create_stateful_action", record_stateful)
    monkeypatch.setattr(app, "_build_menus", lambda: None)
    app.do_startup()
    return registered


def _stub_gdk_keys(app_module, monkeypatch, known):
    """Minimal stand-in for the GDK calls shortcut_to_accel makes."""

    class Mods(int):
        def __or__(self, other):
            return Mods(int(self) | int(other))

    monkeypatch.setattr(app_module.Gdk, "ModifierType", Mods, raising=False)
    monkeypatch.setattr(app_module.Gdk, "KEY_VoidSymbol", 0xFFFFFF, raising=False)
    monkeypatch.setattr(
        app_module.Gdk, "keyval_from_name", lambda name: known.get(name, 0xFFFFFF), raising=False
    )
    monkeypatch.setattr(
        app_module.Gtk,
        "accelerator_name",
        lambda keyval, mods: f"{int(mods)}|{keyval}",
        raising=False,
    )


def test_shortcut_to_accel_collects_modifiers(app_module, monkeypatch):
    # conftest gives CTRL=1, SHIFT=2, ALT=4
    _stub_gdk_keys(app_module, monkeypatch, {"c": 99})

    assert app_module.shortcut_to_accel("CTRL+SHIFT+C") == "3|99"
    assert app_module.shortcut_to_accel("ctrl+shift+c") == "3|99"
    assert app_module.shortcut_to_accel("C") == "0|99"


def test_shortcut_to_accel_tries_capitalised_key_names(app_module, monkeypatch):
    """GCM stores key names upper-cased, but GDK knows them as Tab, Return, KP_Enter."""
    _stub_gdk_keys(app_module, monkeypatch, {"Tab": 65289, "KP_Enter": 65421})

    assert app_module.shortcut_to_accel("CTRL+TAB") == "1|65289"
    assert app_module.shortcut_to_accel("CTRL+KP_ENTER") == "1|65421"


def test_zoom_default_keys_resolve_to_accelerators(app_module, monkeypatch):
    """Keyvals measured off real GDK: equal=0x3d, minus=0x2d, 0=0x30 (#19)."""
    _stub_gdk_keys(app_module, monkeypatch, {"equal": 0x3D, "minus": 0x2D, "0": 0x30})
    defaults = {command: key for command, _token, key in app_module.SHORTCUT_DEFAULTS}

    assert app_module.shortcut_to_accel(defaults["zoom_in"]) == "1|61"
    assert app_module.shortcut_to_accel(defaults["zoom_out"]) == "1|45"
    assert app_module.shortcut_to_accel(defaults["zoom_reset"]) == "1|48"


def test_application_zoom_actions_reach_the_target_terminal(app_module):
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_zoom_in(None, None)
    app._on_action_zoom_out(None, None)
    app._on_action_zoom_reset(None, None)

    assert ("zoom-in", controller.terminal) in controller.calls
    assert ("zoom-out", controller.terminal) in controller.calls
    assert ("zoom-reset", controller.terminal) in controller.calls


def test_shortcut_to_accel_rejects_names_gdk_does_not_know(app_module, monkeypatch):
    """keyval_from_name reports VoidSymbol rather than 0, which is easy to miss."""
    _stub_gdk_keys(app_module, monkeypatch, {"c": 99})

    assert app_module.shortcut_to_accel("BOGUSKEY") is None
    assert app_module.shortcut_to_accel("") is None
    assert app_module.shortcut_to_accel(None) is None
    assert app_module.shortcut_to_accel("CTRL+") is None


def test_sync_shortcut_accels_follows_the_configured_shortcut(app_module, monkeypatch):
    applied = {}

    class ApplicationStub:
        def set_accels_for_action(self, action, accels):
            applied[action] = accels

    monkeypatch.setattr(
        app_module.Gtk.Application, "get_default", lambda: ApplicationStub(), raising=False
    )
    monkeypatch.setattr(app_module, "shortcut_to_accel", lambda key: f"<{key}>" if key else None)
    monkeypatch.setattr(app_module, "shortcuts", {"CTRL+ALT+Y": app_module._COPY})

    app_module.sync_shortcut_accels()

    assert applied["app.copy"] == ["<CTRL+ALT+Y>"]
    # unbound commands must be cleared, not left pointing at a stale key
    assert applied["app.paste"] == []


def test_sync_shortcut_accels_is_inert_without_an_application(app_module, monkeypatch):
    monkeypatch.setattr(app_module.Gtk.Application, "get_default", lambda: None, raising=False)

    app_module.sync_shortcut_accels()  # must not raise


def _menu_sources(app_module):
    source = Path(app_module.__file__).read_text()
    startup = source.split("def do_startup", 1)[1].split("def _create_action", 1)[0]
    actions = set(re.findall(r'_create_(?:stateful_)?action\(\s*\n?\s*"([a-z-]+)"', startup))
    menus = source.split("def _build_menus", 1)[1].split("\n    def ", 1)[0]
    reachable = set(re.findall(r'"app\.([a-z-]+)"', menus))
    return actions, reachable


def test_every_action_is_reachable_from_a_menu(app_module):
    """Menus are the discoverable surface; a command only on a key is invisible (#36)."""
    actions, reachable = _menu_sources(app_module)

    # send-snippet and unmount-folder are reached from menus built as GCM runs, of the
    # snippets and of what is mounted.
    expected = {"donate", "send-snippet", "unmount-folder"}
    unreachable = actions - reachable
    assert unreachable == expected, (
        f"unexpected actions missing from the menus: {sorted(unreachable - expected)}"
    )


def test_every_menu_entry_names_a_registered_action(app_module):
    """The other direction: an item bound to an action nobody registered is drawn greyed
    out with nothing to say why. Covers the popups too, which bind by set_action_name."""
    actions, _reachable = _menu_sources(app_module)
    named = set(re.findall(r'"app\.([a-z-]+)"', Path(app_module.__file__).read_text()))

    assert named - actions == set()


def test_donate_stays_out_of_the_menus(app_module):
    """Deliberately absent. Do not reintroduce it while completing the menus (#36)."""
    _actions, reachable = _menu_sources(app_module)

    assert "donate" not in reachable


def test_apply_menu_accels_labels_items_from_the_action_map(app_module, monkeypatch):
    class AccelLabel:
        def __init__(self):
            self.accel = None

        def set_accel(self, keyval, modifiers):
            self.accel = (keyval, modifiers)

    class MenuItem:
        def __init__(self, action, label):
            self._action = action
            self._label = label

        def get_action_name(self):
            return self._action

        def get_submenu(self):
            return None

        def get_children(self):
            return [self._label]

    class Menu:
        def __init__(self, items):
            self._items = items

        def get_children(self):
            return self._items

    class ApplicationStub:
        def get_accels_for_action(self, action):
            return {"app.copy": ["<Primary><Shift>c"]}.get(action, [])

    monkeypatch.setattr(app_module.Gtk, "AccelLabel", AccelLabel, raising=False)
    monkeypatch.setattr(app_module.Gtk, "accelerator_parse", lambda accel: (99, 3), raising=False)

    bound, unbound = AccelLabel(), AccelLabel()
    menu = Menu([MenuItem("app.copy", bound), MenuItem("app.console-rename", unbound)])

    app_module.apply_menu_accels(menu, ApplicationStub())

    assert bound.accel == (99, 3)
    # an unbound action must be cleared, not left showing a stale key
    assert unbound.accel == (0, 0)


def test_apply_menu_accels_is_inert_without_an_application(app_module, monkeypatch):
    monkeypatch.setattr(app_module.Gtk.Application, "get_default", lambda: None, raising=False)

    app_module.apply_menu_accels(object())  # must not raise


# -- custom key sequences must not shadow anything (#78) ---------------------


def test_reserved_accelerators_match_what_do_startup_registers(app_module):
    """The reserved list is what collision checks are made against, so it has to be real.

    Application accelerators are dispatched by GTK before the focused terminal sees the
    key, so a custom binding on one of them would silently never fire -- the failure mode
    behind #3 and #15. A console is given six of them first (#419), so a custom binding on
    one of those does fire there, and they are not reserved. The two are, between them,
    what do_startup registers, the toggles included, and no key is in both.
    """
    source = Path(app_module.__file__).read_text()
    startup = source.split("def do_startup", 1)[1].split("def _create_action", 1)[0]
    registered = set(
        re.findall(r'_create_(?:stateful_)?action\([^)]*?\["([^"]+)"\]', startup, re.S)
    )

    as_gcm_keys = {
        accel.replace("<Primary>", "CTRL+")
        .replace("<Shift>", "SHIFT+")
        .replace("<Alt>", "ALT+")
        .upper()
        for accel in registered
    }
    reserved = set(app_module.RESERVED_ACCELERATORS)

    assert reserved.isdisjoint(app_module.CONSOLE_FIRST_KEYS)
    assert reserved | app_module.CONSOLE_FIRST_KEYS == as_gcm_keys, (
        "RESERVED_ACCELERATORS and CONSOLE_FIRST_KEYS have drifted from the accelerators "
        "do_startup registers"
    )


def test_a_custom_key_on_an_application_accelerator_is_refused(app_module):
    """The terminal handler never runs for these, so the binding would be inert."""
    reserved = set(app_module.RESERVED_ACCELERATORS)
    assert "CTRL+SHIFT+U" in reserved, "cluster mode is an accelerator a console never gets first"

    accepted = parse_custom_keys({"CTRL+SHIFT+U": "\\n"}, reserved=reserved)

    assert accepted == {}


def test_a_custom_key_on_one_a_console_is_given_first_is_accepted(app_module):
    """The console gets Ctrl+R before the accelerator does, so a sequence on it is sent (#419)."""
    reserved = set(app_module.RESERVED_ACCELERATORS)

    accepted = parse_custom_keys({"CTRL+R": "\\x1b[A", "F9": "\\n"}, reserved=reserved)

    assert accepted == {"CTRL+R": b"\x1b[A", "F9": b"\n"}


class KeypressTerminal:
    def __init__(self):
        self.fed = []

    def feed_child(self, data, *args):
        self.fed.append(data)


def _key_event(name, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "get_key_name", lambda event: name)
    return object()


def test_a_custom_key_reaches_the_child(app_module, monkeypatch):
    monkeypatch.setattr(app_module, "custom_keys", {"SHIFT+RETURN": b"\n"})
    monkeypatch.setattr(app_module, "shortcuts", {})
    wmain = object.__new__(app_module.Wmain)
    terminal = KeypressTerminal()

    handled = wmain.on_terminal_keypress(
        terminal, _key_event("SHIFT+RETURN", app_module, monkeypatch)
    )

    assert handled is True, "the event must be consumed or VTE also sends its own encoding"
    assert terminal.fed == [b"\n"]


def test_a_shortcut_still_wins_over_a_custom_key(app_module, monkeypatch):
    """Covers a shortcut being rebound onto a key that already had a custom sequence."""
    copied = []
    monkeypatch.setattr(app_module, "custom_keys", {"CTRL+SHIFT+C": b"\n"})
    monkeypatch.setattr(app_module, "shortcuts", {"CTRL+SHIFT+C": app_module._COPY})
    monkeypatch.setattr(
        app_module.Wmain, "terminal_copy", lambda self, term: copied.append(term), raising=False
    )
    wmain = object.__new__(app_module.Wmain)
    terminal = KeypressTerminal()

    wmain.on_terminal_keypress(terminal, _key_event("CTRL+SHIFT+C", app_module, monkeypatch))

    assert terminal.fed == [], "the custom sequence must not be sent"
    assert copied == [terminal]


def test_an_unbound_key_is_left_alone(app_module, monkeypatch):
    monkeypatch.setattr(app_module, "custom_keys", {"SHIFT+RETURN": b"\n"})
    monkeypatch.setattr(app_module, "shortcuts", {})
    wmain = object.__new__(app_module.Wmain)
    terminal = KeypressTerminal()

    result = wmain.on_terminal_keypress(terminal, _key_event("SHIFT+TAB", app_module, monkeypatch))

    assert terminal.fed == []
    assert result is not True, "VTE must keep handling keys GCM has no binding for"


# -- closing a console is a tab action, whatever the tab holds (#95, #223) -----


def test_closing_a_console_is_a_tab_action(app_module):
    """Ctrl+W closes a tab, so it must reach a tab without a terminal too (#223)."""
    app = app_module.GcmApplication()
    controller = ControllerStub()
    app._controller = controller

    app._on_action_console_close(None, None)

    assert controller.calls == [("tab-action", None), ("close", None)]


class ClosingNotebook:
    def __init__(self, *pages):
        self.pages = list(pages)
        for page in pages:
            page.get_parent = lambda self=self: self

    def page_num(self, page):
        return self.pages.index(page) if page in self.pages else -1

    def remove_page(self, position):
        self.pages.pop(position)


class ClosingPage(types.SimpleNamespace):
    destroyed = False

    def destroy(self):
        self.destroyed = True


def test_closing_a_console_closes_the_tab_in_use_through_the_real_wiring(app_module):
    """The real wiring, not just the call shape.

    Close console once closed the tab of the terminal whose menu was last opened. Until some
    terminal's menu had been opened, Ctrl+W raised AttributeError and the console stayed
    open (#95). It now closes the context tab, which trigger_tab_action sets, and needs no
    terminal at all (#223). The page is destroyed too, which ends its session: only taken out
    of its notebook, it lived on, and its session with it.
    """
    controller = app_module.Wmain.__new__(app_module.Wmain)
    controller._context_tab_widget = None
    controller._context_terminal = None
    showing, other = ClosingPage(), ClosingPage()
    notebook = ClosingNotebook(other, showing)
    controller.page_in_use = lambda: showing

    app = app_module.GcmApplication()
    app._controller = controller
    app._on_action_console_close(None, None)

    assert notebook.pages == [other], "the tab in use was not closed"
    assert showing.destroyed and not other.destroyed, "the closed tab's page lived on"
    assert controller._context_tab_widget is None, "the context outlived the action"


# --- start_trace (#507) ---------------------------------------------------------------------


@pytest.fixture
def trace_spies(app_module, monkeypatch):
    from gnome_connection_manager.utils import trace

    calls: list[tuple[str, tuple]] = []
    monkeypatch.setattr(
        app_module.GLib,
        "unix_signal_add",
        lambda *args: calls.append(("unix_signal_add", args)),
        raising=False,
    )
    monkeypatch.setattr(
        app_module.faulthandler,
        "register",
        lambda *args, **kwargs: calls.append(("register", args)),
    )
    monkeypatch.setattr(app_module, "trace_environment", lambda _window: "environment test")
    yield calls
    trace.configure({})


def test_start_trace_with_no_variable_writes_and_installs_nothing(
    app_module, monkeypatch, trace_spies, capsys
):
    monkeypatch.delenv("GCM_TRACE", raising=False)

    app_module.configure_trace()
    app_module.start_trace(object(), object())

    assert trace_spies == []
    assert capsys.readouterr().err == ""


def test_start_trace_installs_both_signals_and_writes_one_environment_line(
    app_module, monkeypatch, trace_spies, capsys
):
    monkeypatch.setenv("GCM_TRACE", "drag,menu")
    controller = object()

    app_module.configure_trace()
    app_module.start_trace(controller, object())

    names = [name for name, _ in trace_spies]
    assert names == ["unix_signal_add", "register"]
    assert signal.SIGUSR1 in trace_spies[0][1]
    assert controller in trace_spies[0][1]
    assert trace_spies[1][1] == (signal.SIGUSR2,)
    assert capsys.readouterr().err.count("environment test") == 1


def test_an_unknown_area_is_reported_once_and_installs_nothing(
    app_module, monkeypatch, trace_spies, caplog
):
    monkeypatch.setenv("GCM_TRACE", "bogus")

    with caplog.at_level(logging.WARNING):
        app_module.configure_trace()
        app_module.start_trace(object(), object())

    warnings = [r for r in caplog.records if "bogus" in r.getMessage()]
    assert len(warnings) == 1
    assert trace_spies == []


def test_all_enables_every_area(app_module, monkeypatch, trace_spies):
    from gnome_connection_manager.utils import trace

    monkeypatch.setenv("GCM_TRACE", "all")

    app_module.configure_trace()
    app_module.start_trace(object(), object())

    assert all(trace.enabled(area) for area in trace.AREAS)


def test_a_mark_writes_the_label_then_the_tabs_and_stays_installed(
    app_module, monkeypatch, tmp_path, trace_spies, capsys
):
    monkeypatch.setenv("GCM_TRACE", "drag")
    monkeypatch.setattr(app_module, "CONFIG_DIR", str(tmp_path))
    (tmp_path / "trace-mark").write_text("after the drop\n")
    app_module.configure_trace()
    app_module.start_trace(object(), object())
    controller = types.SimpleNamespace(
        dragged_tab=None, trace_tabs=lambda check_labels: f"tabs checked {check_labels}"
    )

    assert app_module.write_trace_mark(controller) is True

    err = capsys.readouterr().err
    assert err.index("=== MARK after the drop ===") < err.index("tabs checked True")

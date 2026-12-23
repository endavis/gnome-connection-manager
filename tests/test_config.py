"""Tests covering configuration persistence helpers in app.py."""

from __future__ import annotations

import base64
import configparser
import errno
import logging
import os
import re
import types
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from gnome_connection_manager.utils import crypto, store
from tests.test_configfile import MODE_BITS, UMASKS, mode_of, umask

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator


def make_host(app_module):
    """Create a sample Host instance for config round-trips."""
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


def test_load_config_populates_conf_groups_and_shortcuts(tmp_path, app_module, monkeypatch):
    """Ensure loadConfig reads options, shortcuts, and host data."""
    config = configparser.RawConfigParser()
    config.add_section("options")
    config.set("options", "word-separators", "***")
    config.set("options", "buffer-lines", "4096")
    config.set("options", "startup-local", "false")
    config.set("options", "log-local", "true")
    config.set("options", "confirm-exit", "false")
    config.set("options", "font-color", "#010203")
    config.set("options", "back-color", "#030201")
    config.set("options", "term", "vt100")
    config.set("options", "transparency", "5")
    config.set("options", "paste-right-click", "false")
    config.set("options", "confirm-close-tab", "false")
    config.set("options", "confirm-close-tab-middle", "false")
    config.set("options", "check-updates", "false")
    config.set("options", "font", "Monospace 12")
    config.set("options", "donate", "true")
    config.set("options", "disable-hosts-stripes", "true")
    config.set("options", "auto-copy-selection", "true")
    config.set("options", "log-path", "/tmp/logs")
    config.set("options", "version", "99")
    config.set("options", "auto-close-tab", "2")
    config.set("options", "cycle-tabs", "false")
    config.set("options", "update-title", "true")
    config.set("options", "app-title", "Custom App")

    config.add_section("window")
    config.set("window", "collapsed-folders", "0,1")
    config.set("window", "left-panel-width", "222")
    config.set("window", "window-width", "800")
    config.set("window", "window-height", "600")
    config.set("window", "show-panel", "false")
    config.set("window", "show-toolbar", "false")

    config.add_section("shortcuts")
    config.set("shortcuts", "copy", "CTRL+ALT+C")
    config.set("shortcuts", "shortcut1", "ALT+R")
    config.set("shortcuts", "command1", "reboot\\nnow")

    config.add_section("host 1")
    config.set("host 1", "group", "ops/prod")
    config.set("host 1", "name", "router")
    config.set("host 1", "host", "router.example.com")
    config.set("host 1", "user", "netops")
    config.set("host 1", "pass", "plaintext")
    config.set("host 1", "description", "edge router")
    config.set("host 1", "private_key", "/home/netops/.ssh/id_rsa")
    config.set("host 1", "port", "2200")
    config.set("host 1", "tunnel", "L8080:localhost:80")
    config.set("host 1", "type", "ssh")
    config.set("host 1", "commands", "echo hello\\nrun-checks")
    config.set("host 1", "keepalive", "60")
    config.set("host 1", "font-color", "#111111")
    config.set("host 1", "back-color", "#222222")
    config.set("host 1", "x11", "true")
    config.set("host 1", "agent", "true")
    config.set("host 1", "compression", "true")
    config.set("host 1", "compression-level", "5")
    config.set("host 1", "extra_params", "-oStrictHostKeyChecking=no")
    config.set("host 1", "log", "true")
    config.set("host 1", "backspace-key", "1")
    config.set("host 1", "delete-key", "2")
    config.set("host 1", "term", "xterm-256color")

    config_path = tmp_path / "gcm.conf"
    with config_path.open("w") as handle:
        config.write(handle)

    monkeypatch.setattr(app_module, "CONFIG_FILE", str(config_path))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setattr(app_module, "snippets", [])
    monkeypatch.setattr(app_module.crypto, "decrypt", lambda _pwd, value, **_kw: value)

    wmain = object.__new__(app_module.Wmain)
    wmain.loadConfig()

    assert app_module.conf.WORD_SEPARATORS == "***"
    assert app_module.conf.BUFFER_LINES == 4096
    assert app_module.conf.CHECK_UPDATES is False
    assert app_module.conf.COLLAPSED_FOLDERS == "0,1"
    assert app_module.conf.APP_TITLE == "Custom App"

    assert "ops/prod" in app_module.groups
    host = app_module.groups["ops/prod"][0]
    assert host.name == "router"
    assert host.commands == "echo hello\nrun-checks"
    assert host.password == "plaintext"

    assert app_module.shortcuts["CTRL+ALT+C"] == app_module._COPY
    # The custom command is a snippet now, named by its first line, and its key sends it.
    [snippet] = app_module.snippets
    assert (snippet.name, snippet.text, snippet.key) == ("reboot", "reboot\nnow", "ALT+R")
    assert app_module.shortcuts["ALT+R"] is snippet


def test_write_config_persists_conf_window_hosts_and_shortcuts(tmp_path, app_module, monkeypatch):
    """Ensure writeConfig serializes runtime values back to disk."""
    config_file = tmp_path / "gcm.conf"
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(config_file))
    monkeypatch.setattr(app_module.crypto, "encrypt", lambda _pwd, value: value)

    conf = app_module.conf
    conf.WORD_SEPARATORS = "abc"
    conf.BUFFER_LINES = 2048
    conf.STARTUP_LOCAL = False
    conf.LOG_LOCAL = True
    conf.CONFIRM_ON_EXIT = False
    conf.FONT_COLOR = "#000001"
    conf.BACK_COLOR = "#010000"
    conf.TERM = "screen"
    conf.TRANSPARENCY = 7
    conf.PASTE_ON_RIGHT_CLICK = 0
    conf.CONFIRM_ON_CLOSE_TAB = False
    conf.CONFIRM_ON_CLOSE_TAB_MIDDLE = False
    conf.CHECK_UPDATES = False
    conf.FONT = "Monospace 10"
    conf.HIDE_DONATE = True
    conf.DISABLE_HOSTS_STRIPES = True
    conf.AUTO_COPY_SELECTION = True
    conf.LOG_PATH = "/tmp/custom-logs"
    conf.AUTO_CLOSE_TAB = 3
    conf.CYCLE_TABS = False
    conf.UPDATE_TITLE = True
    conf.APP_TITLE = "Persist Title"
    conf.SHOW_PANEL = False
    conf.SHOW_TOOLBAR = False
    conf.LEFT_PANEL_WIDTH = 444
    conf.WINDOW_WIDTH = 1024
    conf.WINDOW_HEIGHT = 768

    host = make_host(app_module)
    monkeypatch.setattr(app_module, "groups", {"ops/prod": [host]})
    snippet = app_module.snippetlib.Snippet("5e1ec7ed", "reboot", "reboot\nnow", "ALT+R")
    monkeypatch.setattr(app_module, "snippets", [snippet])
    monkeypatch.setattr(
        app_module,
        "shortcuts",
        {"CTRL+ALT+C": app_module._COPY, "ALT+R": snippet},
    )

    hp_stub = types.SimpleNamespace(get_position=lambda: 333)
    wmain = object.__new__(app_module.Wmain)
    wmain.hpMain = hp_stub
    wmain.wMain = types.SimpleNamespace(is_maximized=lambda: False)
    wmain.get_collapsed_nodes = lambda: ["0", "2"]
    wmain.get_collapsed_folder_ids = lambda: []

    wmain.writeConfig()

    cp = configparser.RawConfigParser()
    cp.read(config_file)

    assert cp.get("options", "word-separators") == "abc"
    assert cp.getint("options", "buffer-lines") == 2048
    assert cp.get("options", "font-color") == "#000001"
    assert cp.get("options", "term") == "screen"
    assert cp.get("options", "log-path") == "/tmp/custom-logs"
    assert cp.get("window", "collapsed-folders") == "0,2"
    assert cp.getint("window", "left-panel-width") == 333
    assert cp.getint("window", "window-width") == 1024
    assert cp.getboolean("window", "show-toolbar") is False

    assert cp.get("shortcuts", "copy") == "CTRL+ALT+C"
    # The snippet as a record, and as the custom command it was, for an older GCM.
    assert dict(cp.items("snippet 5e1ec7ed")) == {
        "name": "reboot",
        "text": '"reboot\\nnow"',
        "key": "ALT+R",
    }
    assert cp.get("shortcuts", "shortcut1") == "ALT+R"
    assert cp.get("shortcuts", "command1") == "reboot\\nnow"

    assert cp.has_section("host 1")
    assert cp.get("host 1", "group") == "ops/prod"
    assert cp.get("host 1", "name") == "router"
    assert cp.get("host 1", "host") == "router.example.com"
    assert cp.get("host 1", "pass") == "secret"
    assert cp.get("host 1", "commands") == "echo hello\\nrun-checks"


def _load_with(tmp_path, app_module, monkeypatch, options, window=None):
    """Run loadConfig against a gcm.conf built from `options`/`window`."""
    config = configparser.RawConfigParser()
    config.add_section("options")
    for key, value in options.items():
        config.set("options", key, value)
    config.add_section("window")
    for key, value in (window or {}).items():
        config.set("window", key, value)

    config_path = tmp_path / "gcm.conf"
    with config_path.open("w") as handle:
        config.write(handle)

    monkeypatch.setattr(app_module, "CONFIG_FILE", str(config_path))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})

    wmain = object.__new__(app_module.Wmain)
    wmain.loadConfig()
    return app_module.conf


def test_load_config_missing_option_still_applies_the_later_ones(tmp_path, app_module, monkeypatch):
    """A key absent from an older gcm.conf must not discard the keys after it."""
    conf = _load_with(
        tmp_path,
        app_module,
        monkeypatch,
        # "buffer-lines" deliberately omitted; everything below it is present
        {
            "word-separators": "***",
            "auto-copy-selection": "true",
            "log-path": "/tmp/custom-logs",
            "term": "xterm-kitty",
            "app-title": "Custom App",
        },
    )

    assert conf.BUFFER_LINES == 10000  # absent -> default
    assert conf.AUTO_COPY_SELECTION is True
    assert conf.LOG_PATH == "/tmp/custom-logs"
    assert conf.TERM == "xterm-kitty"
    assert conf.APP_TITLE == "Custom App"


def test_the_tab_name_template_is_kept_as_written(tmp_path, app_module, monkeypatch):
    """Free text, braces and a percent sign included (#348), and a gcm.conf from before it
    names tabs by name, as they were."""
    assert _load_with(tmp_path, app_module, monkeypatch, {"term": "xterm"}).TAB_NAME == "{name}"

    template = "[{type}] {folder}/{name} 100%"
    conf = _load_with(tmp_path, app_module, monkeypatch, {"tab-name": template})
    assert template == conf.TAB_NAME

    wmain = object.__new__(app_module.Wmain)
    wmain.hpMain = types.SimpleNamespace(get_position=lambda: 100)
    wmain.wMain = types.SimpleNamespace(is_maximized=lambda: False)
    wmain.get_collapsed_nodes = lambda: []
    wmain.get_collapsed_folder_ids = lambda: []
    monkeypatch.setattr(app_module, "snippets", [])
    wmain.writeConfig()

    written = configparser.RawConfigParser()
    written.read(tmp_path / "gcm.conf")
    assert written.get("options", "tab-name") == template


def test_prefix_keys_are_none_without_a_line_and_survive_a_save(tmp_path, app_module, monkeypatch):
    """#452: no prefix key by default, so a gcm.conf from before behaves as it did."""
    assert _load_with(tmp_path, app_module, monkeypatch, {"term": "xterm"}).PREFIX_KEYS == ""

    conf = _load_with(tmp_path, app_module, monkeypatch, {"prefix-keys": "CTRL+B,F5"})
    assert conf.PREFIX_KEYS == "CTRL+B,F5"

    wmain = object.__new__(app_module.Wmain)
    wmain.hpMain = types.SimpleNamespace(get_position=lambda: 100)
    wmain.wMain = types.SimpleNamespace(is_maximized=lambda: False)
    wmain.get_collapsed_nodes = lambda: []
    wmain.get_collapsed_folder_ids = lambda: []
    monkeypatch.setattr(app_module, "snippets", [])
    wmain.writeConfig()

    written = configparser.RawConfigParser()
    written.read(tmp_path / "gcm.conf")
    assert written.get("options", "prefix-keys") == "CTRL+B,F5"


def test_load_config_malformed_value_only_affects_its_own_option(tmp_path, app_module, monkeypatch):
    conf = _load_with(
        tmp_path,
        app_module,
        monkeypatch,
        {
            "buffer-lines": "not-a-number",
            "transparency": "also-not-a-number",
            "term": "xterm-kitty",
            "app-title": "Custom App",
        },
    )

    assert conf.BUFFER_LINES == 10000
    assert conf.TRANSPARENCY == 0
    assert conf.TERM == "xterm-kitty"
    assert conf.APP_TITLE == "Custom App"


def test_load_config_without_a_config_file_falls_back_to_defaults(
    tmp_path, app_module, monkeypatch
):
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(tmp_path / "absent.conf"))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})

    wmain = object.__new__(app_module.Wmain)
    wmain.loadConfig()

    default_title = app_module.app_name
    assert app_module.conf.BUFFER_LINES == 10000
    assert default_title == app_module.conf.APP_TITLE
    assert app_module.conf.SHOW_STATUS_BAR is False


def test_the_status_bar_is_off_by_default_and_a_missing_key_leaves_it_off(app_module, tmp_path):
    """#405: it takes a line of every window, so a gcm.conf with no key does not show it."""
    assert app_module.conf.SHOW_STATUS_BAR is False
    assert ("SHOW_STATUS_BAR", "options", "status-bar", bool) in app_module.CONFIG_OPTIONS


def test_config_options_table_matches_the_conf_defaults(app_module):
    """Every table entry must name a real conf attribute, and names must be unique."""
    seen = set()
    for attr, section, option, kind in app_module.CONFIG_OPTIONS:
        assert hasattr(app_module.conf, attr), f"conf has no attribute {attr}"
        assert section in ("options", "window"), f"{attr}: unexpected section {section}"
        assert kind in (str, int, bool), f"{attr}: unexpected type {kind}"
        assert (section, option) not in seen, f"duplicate entry for [{section}] {option}"
        seen.add((section, option))


def _written_options(app_module: types.ModuleType) -> set[tuple[str, str]]:
    """The (section, option) of each option a save writes, as `store.options_written` gives
    them for the settings as they are, a window that is not maximized and a key file with no
    problem, so that `version` is one of them."""
    window = store.WindowState([], [], 0, False)
    written = store.options_written(
        app_module.option_values(), window, title="t", version="1", key_problem=False
    )
    return {(section, option) for section, options in written.items() for option in options}


def test_config_options_table_covers_everything_write_config_persists(app_module):
    """Guards against an option being written but never read back (see #34)."""
    written = _written_options(app_module)
    known = {(section, option) for _attr, section, option, _kind in app_module.CONFIG_OPTIONS}

    # "version" is written as the running app version rather than from conf
    assert written - known == set(), f"written but never read: {sorted(written - known)}"


def test_write_config_persists_everything_the_table_reads(app_module):
    """The other direction. A save writes [options] and [window] afresh, so an option
    read but never written is dropped by the next save, and comes back as its default."""
    written = _written_options(app_module)
    known = {(section, option) for _attr, section, option, _kind in app_module.CONFIG_OPTIONS}

    assert known - written == set(), f"read but never written: {sorted(known - written)}"


def _load_with_keys(tmp_path, app_module, monkeypatch, keys, shortcuts=None):
    config = configparser.RawConfigParser()
    config.add_section("shortcuts")
    for command, key in (shortcuts or {"copy": "CTRL+SHIFT+C"}).items():
        config.set("shortcuts", command, key)
    if keys is not None:
        config.add_section("keys")
        for name, value in keys.items():
            config.set("keys", name, value)

    config_path = tmp_path / "gcm.conf"
    with config_path.open("w") as handle:
        config.write(handle)

    monkeypatch.setattr(app_module, "CONFIG_FILE", str(config_path))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setattr(app_module, "custom_keys", {})
    monkeypatch.setattr(app_module.crypto, "decrypt", lambda _pwd, value, **_kw: value)

    object.__new__(app_module.Wmain).loadConfig()
    return app_module.custom_keys


def test_load_config_reads_the_keys_section(tmp_path, app_module, monkeypatch):
    """Without this the section is silently inert -- the bindings simply never exist."""
    loaded = _load_with_keys(
        tmp_path, app_module, monkeypatch, {"SHIFT+RETURN": "\\n", "ALT+RETURN": "\\x1b\\r"}
    )

    assert loaded == {"SHIFT+RETURN": b"\n", "ALT+RETURN": b"\x1b\r"}


def test_load_config_refuses_a_key_a_shortcut_already_claims(tmp_path, app_module, monkeypatch):
    loaded = _load_with_keys(
        tmp_path,
        app_module,
        monkeypatch,
        {"CTRL+ALT+C": "\\n", "SHIFT+RETURN": "\\n"},
        shortcuts={"copy": "CTRL+ALT+C"},
    )

    assert "CTRL+ALT+C" not in loaded
    assert loaded == {"SHIFT+RETURN": b"\n"}


def test_load_config_refuses_a_key_an_application_accelerator_claims(
    tmp_path, app_module, monkeypatch
):
    """Ctrl+Shift+U is cluster mode, an accelerator a console is never given first."""
    loaded = _load_with_keys(tmp_path, app_module, monkeypatch, {"CTRL+SHIFT+U": "\\n"})

    assert loaded == {}


def test_load_config_accepts_a_key_a_console_is_given_first(tmp_path, app_module, monkeypatch):
    """The console gets Ctrl+Q before the accelerator does, so the sequence is sent there
    (#419), and so for the rest of the six."""
    keys = {"CTRL+Q": "\\n", "CTRL+R": "\\x1b[A", "F9": "x", "SHIFT+F9": "y"}

    loaded = _load_with_keys(tmp_path, app_module, monkeypatch, keys)

    assert loaded == {"CTRL+Q": b"\n", "CTRL+R": b"\x1b[A", "F9": b"x", "SHIFT+F9": b"y"}


def test_load_config_without_a_keys_section_is_fine(tmp_path, app_module, monkeypatch):
    assert _load_with_keys(tmp_path, app_module, monkeypatch, None) == {}


def write_minimal_hosts_config(tmp_path, entries):
    """A gcm.conf holding nothing but host sections.

    `entries` is one dict of extra keys per host; everything else is filled in so the
    sections parse. loadConfig tolerates the missing options/window/shortcuts sections.
    """
    config = configparser.RawConfigParser()
    for index, extra in enumerate(entries, 1):
        section = f"host {index}"
        config.add_section(section)
        config.set(section, "group", "ops")
        config.set(section, "name", f"router{index}")
        config.set(section, "host", f"router{index}.example.com")
        config.set(section, "user", "netops")
        config.set(section, "pass", "plaintext")
        for key, value in extra.items():
            config.set(section, key, value)
    config_path = tmp_path / "gcm.conf"
    with config_path.open("w") as handle:
        config.write(handle)
    return config_path


def load_hosts(app_module, monkeypatch, config_path):
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(config_path))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setattr(app_module.crypto, "decrypt", lambda _pwd, value, **_kw: value)
    object.__new__(app_module.Wmain).loadConfig()
    return [host for hosts in app_module.groups.values() for host in hosts]


def test_load_config_gives_ids_to_a_config_written_before_adr_0001(
    tmp_path, app_module, monkeypatch
):
    path = write_minimal_hosts_config(tmp_path, [{}, {}, {}])

    loaded = load_hosts(app_module, monkeypatch, path)

    assert len(loaded) == 3
    assert all(host.id for host in loaded)
    assert len({host.id for host in loaded}) == 3


def test_load_config_keeps_the_stored_ids(tmp_path, app_module, monkeypatch):
    path = write_minimal_hosts_config(tmp_path, [{"id": "aaaa1111"}, {"id": "bbbb2222"}])

    loaded = load_hosts(app_module, monkeypatch, path)

    assert sorted(host.id for host in loaded) == ["aaaa1111", "bbbb2222"]


def test_load_config_repairs_a_duplicate_id(tmp_path, app_module, monkeypatch):
    """gcm.conf is a text file people edit and merge; a repeat would alias two entries."""
    path = write_minimal_hosts_config(tmp_path, [{"id": "aaaa1111"}, {"id": "aaaa1111"}])

    loaded = load_hosts(app_module, monkeypatch, path)

    assert len({host.id for host in loaded}) == 2
    assert "aaaa1111" in {host.id for host in loaded}


def by_address(loaded):
    return sorted((host.host, host.name) for host in loaded)


def test_load_config_renames_a_host_that_repeats_a_name_in_its_folder(
    tmp_path, app_module, monkeypatch
):
    """A hand edit or a merge can give a folder two hosts of one name, which nothing GCM
    showed told apart (#351)."""
    path = write_minimal_hosts_config(
        tmp_path,
        [{"name": "ansible", "host": "10.0.0.1"}, {"name": "ansible", "host": "10.0.0.2"}],
    )

    loaded = load_hosts(app_module, monkeypatch, path)

    assert by_address(loaded) == [("10.0.0.1", "ansible"), ("10.0.0.2", "ansible (2)")]
    assert [(host.host, old) for host, old in app_module.renamed_hosts] == [("10.0.0.2", "ansible")]


def test_load_config_renames_a_repeat_that_merged_folders_bring_together(
    tmp_path, app_module, monkeypatch
):
    """repair merges two folders of one name, hosts and all, as the file loads (#351)."""
    path = write_minimal_hosts_config(
        tmp_path,
        [
            {"name": "ansible", "host": "10.0.0.1", "group": "infrafoundry", "folder": "f1"},
            {"name": "ansible", "host": "10.0.0.2", "group": "infrafoundry", "folder": "f2"},
        ],
    )
    with path.open("a") as handle:
        handle.write("\n[folder f1]\nname = infrafoundry\n\n[folder f2]\nname = infrafoundry\n")

    loaded = load_hosts(app_module, monkeypatch, path)

    assert sorted(app_module.folders.folders) == ["f1"]
    assert by_address(loaded) == [("10.0.0.1", "ansible"), ("10.0.0.2", "ansible (2)")]


def test_load_config_keeps_the_name_of_the_first_host_in_the_file(
    tmp_path, app_module, monkeypatch
):
    """`ops/ x` is the folder `ops/x` once filed, but `groups` is keyed by the group as
    read, so it lists the `ops/x` hosts first: the third host here before the second."""
    path = write_minimal_hosts_config(
        tmp_path,
        [
            {"name": "other", "host": "10.0.0.1", "group": "ops/x"},
            {"name": "ansible", "host": "10.0.0.2", "group": "ops/ x"},
            {"name": "ansible", "host": "10.0.0.3", "group": "ops/x"},
        ],
    )

    loaded = load_hosts(app_module, monkeypatch, path)

    assert by_address(loaded) == [
        ("10.0.0.1", "other"),
        ("10.0.0.2", "ansible"),
        ("10.0.0.3", "ansible (2)"),
    ]


def test_load_config_renames_nothing_where_no_name_repeats(tmp_path, app_module, monkeypatch):
    path = write_minimal_hosts_config(tmp_path, [{}, {}])
    monkeypatch.setattr(app_module, "renamed_hosts", ["from an earlier load"])

    loaded = load_hosts(app_module, monkeypatch, path)

    assert sorted(host.name for host in loaded) == ["router1", "router2"]
    assert app_module.renamed_hosts == []


def test_a_renamed_host_is_saved_under_its_new_name(tmp_path, app_module, monkeypatch):
    """The next save writes the new name, so the next load has nothing to rename (#351)."""
    path = write_minimal_hosts_config(
        tmp_path,
        [{"name": "ansible", "host": "10.0.0.1"}, {"name": "ansible", "host": "10.0.0.2"}],
    )
    load_hosts(app_module, monkeypatch, path)

    save_config(app_module)

    saved = saved_sections(path)
    assert sorted(
        (saved.get(section, "host"), saved.get(section, "name"))
        for section in saved.sections()
        if section.startswith("host ")
    ) == [("10.0.0.1", "ansible"), ("10.0.0.2", "ansible (2)")]
    load_hosts(app_module, monkeypatch, path)
    assert app_module.renamed_hosts == []


def test_write_config_persists_the_host_id(tmp_path, app_module, monkeypatch):
    config_file = tmp_path / "gcm.conf"
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(config_file))
    monkeypatch.setattr(app_module.crypto, "encrypt", lambda _pwd, value: value)
    host = make_host(app_module)
    monkeypatch.setattr(app_module, "groups", {"ops/prod": [host]})
    monkeypatch.setattr(app_module, "shortcuts", {})

    wmain = object.__new__(app_module.Wmain)
    wmain.hpMain = types.SimpleNamespace(get_position=lambda: 200)
    wmain.wMain = types.SimpleNamespace(is_maximized=lambda: False)
    wmain.get_collapsed_nodes = lambda: []
    wmain.get_collapsed_folder_ids = lambda: []
    wmain.writeConfig()

    written = configparser.RawConfigParser()
    written.read(config_file)
    assert written.get("host 1", "id") == host.id


def test_load_config_files_a_pre_adr_0002_config_under_folder_records(
    tmp_path, app_module, monkeypatch
):
    """The migration: no folder sections in, every host bound and no path changed."""
    path = write_minimal_hosts_config(
        tmp_path, [{"group": "Home/PVE"}, {"group": "Home/PVE/Nodes"}, {"group": "Work"}]
    )

    loaded = load_hosts(app_module, monkeypatch, path)

    tree = app_module.folders
    assert sorted(app_module.groups) == ["Home/PVE", "Home/PVE/Nodes", "Work"]
    assert all(host.folder in tree.folders for host in loaded)
    assert all(tree.path_for(host.folder) == host.group for host in loaded)
    assert len(tree.folders) == 4


def test_write_config_persists_the_folder_tree_and_reloads_it_unchanged(
    tmp_path, app_module, monkeypatch
):
    path = write_minimal_hosts_config(tmp_path, [{"group": "ops/prod"}, {"group": "ops"}])
    first = load_hosts(app_module, monkeypatch, path)
    bound = {host.name: host.folder for host in first}

    wmain = object.__new__(app_module.Wmain)
    wmain.hpMain = types.SimpleNamespace(get_position=lambda: 200)
    wmain.wMain = types.SimpleNamespace(is_maximized=lambda: False)
    wmain.get_collapsed_nodes = lambda: []
    wmain.get_collapsed_folder_ids = lambda: []
    wmain.writeConfig()

    written = configparser.RawConfigParser()
    written.read(path)
    assert sorted(s for s in written.sections() if s.startswith("folder ")) == sorted(
        f"folder {folder_id}" for folder_id in app_module.folders.folders
    )
    second = load_hosts(app_module, monkeypatch, path)
    assert {host.name: host.folder for host in second} == bound
    assert sorted(app_module.groups) == ["ops", "ops/prod"]


def save_config(app_module):
    wmain = object.__new__(app_module.Wmain)
    wmain.hpMain = types.SimpleNamespace(get_position=lambda: 200)
    wmain.wMain = types.SimpleNamespace(is_maximized=lambda: False)
    wmain.get_collapsed_nodes = lambda: []
    wmain.get_collapsed_folder_ids = lambda: []
    wmain.writeConfig()


def test_an_arranged_folder_keeps_its_order_through_a_save_and_reload(
    tmp_path, app_module, monkeypatch
):
    path = write_minimal_hosts_config(tmp_path, [{}, {}, {}])
    first = {host.name: host for host in load_hosts(app_module, monkeypatch, path)}
    for position, name in enumerate(["router3", "router1", "router2"]):
        first[name].position = position

    save_config(app_module)
    reloaded = load_hosts(app_module, monkeypatch, path)

    contents = app_module.folder_contents()[reloaded[0].folder]
    assert [host.name for host in contents] == ["router3", "router1", "router2"]


def test_a_hosts_commands_come_back_as_written_after_a_save(tmp_path, app_module, monkeypatch):
    """A backslash and an n in them came back from a save as a new line (#243)."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    [host] = load_hosts(app_module, monkeypatch, path)
    host.commands = "printf 'a\\nb\\n'\nsudo -i"

    save_config(app_module)
    [reloaded] = load_hosts(app_module, monkeypatch, path)

    assert reloaded.commands == "printf 'a\\nb\\n'\nsudo -i"


def test_an_empty_folder_survives_a_save_and_reload(tmp_path, app_module, monkeypatch):
    path = write_minimal_hosts_config(tmp_path, [{}])
    load_hosts(app_module, monkeypatch, path)
    app_module.folders.add(app_module.ROOT_FOLDER, "archive")

    save_config(app_module)
    load_hosts(app_module, monkeypatch, path)

    tree = app_module.folders
    assert sorted(tree.path_for(folder_id) for folder_id in tree.folders) == ["archive", "ops"]


def test_a_config_nobody_arranged_is_saved_without_positions(tmp_path, app_module, monkeypatch):
    """Ordering changes nothing in the file until someone uses it."""
    path = write_minimal_hosts_config(tmp_path, [{"group": "ops/prod"}, {}, {}])
    load_hosts(app_module, monkeypatch, path)

    save_config(app_module)

    written = configparser.RawConfigParser()
    written.read(path)
    assert not [s for s in written.sections() if written.has_option(s, "position")]


def test_load_config_lets_the_folder_record_win_over_a_stale_group(
    tmp_path, app_module, monkeypatch
):
    """ADR-0002: the group string is derived. Editing it by hand no longer moves a host."""
    path = write_minimal_hosts_config(tmp_path, [{"group": "elsewhere", "folder": "f1"}])
    with path.open("a") as handle:
        handle.write("\n[folder f1]\nname = ops\nparent = \n")

    loaded = load_hosts(app_module, monkeypatch, path)

    assert loaded[0].group == "ops"
    assert loaded[0].folder == "f1"
    assert list(app_module.groups) == ["ops"]


def test_renaming_a_folder_record_moves_every_host_below_it(tmp_path, app_module, monkeypatch):
    path = write_minimal_hosts_config(
        tmp_path, [{"group": "old", "folder": "f1"}, {"group": "old/sub", "folder": "f2"}]
    )
    with path.open("a") as handle:
        handle.write("\n[folder f1]\nname = new\n\n[folder f2]\nname = sub\nparent = f1\n")

    load_hosts(app_module, monkeypatch, path)

    assert sorted(app_module.groups) == ["new", "new/sub"]


def test_collapsed_folders_are_saved_by_id_beside_the_old_row_positions(
    tmp_path, app_module, monkeypatch
):
    """Ids for this build; positions stay for an older one, which raises on an id."""
    path = write_minimal_hosts_config(tmp_path, [{"group": "ops"}])
    load_hosts(app_module, monkeypatch, path)
    assert app_module.conf.COLLAPSED_FOLDER_IDS is None

    wmain = object.__new__(app_module.Wmain)
    wmain.hpMain = types.SimpleNamespace(get_position=lambda: 200)
    wmain.wMain = types.SimpleNamespace(is_maximized=lambda: False)
    wmain.get_collapsed_nodes = lambda: ["0"]
    wmain.get_collapsed_folder_ids = lambda: ["ab12cd34", "ef56ab78"]
    wmain.writeConfig()

    written = configparser.RawConfigParser()
    written.read(path)
    assert written.get("window", "collapsed-folders") == "0"
    assert written.get("window", "collapsed-folder-ids") == "ab12cd34,ef56ab78"
    load_hosts(app_module, monkeypatch, path)
    assert app_module.conf.COLLAPSED_FOLDER_IDS == "ab12cd34,ef56ab78"


# -- a gcm.conf that strict configparser refused (#161) ------------------------


def hand_merged(tmp_path, *copies):
    """gcm.conf as a hand merge leaves it: each copy's text, one after another.

    Each copy is a list of host entries, as write_minimal_hosts_config takes them, so
    every copy numbers its hosts from [host 1] -- which is what made the merge unreadable.
    """
    texts = []
    for index, entries in enumerate(copies):
        folder = tmp_path / f"copy{index}"
        folder.mkdir()
        texts.append(write_minimal_hosts_config(folder, entries).read_text())
    path = tmp_path / "gcm.conf"
    path.write_text("".join(texts))
    return path


def test_load_config_reads_a_hand_merged_config(tmp_path, app_module, monkeypatch):
    """Measured before the fix: DuplicateSectionError, and no window at all."""
    path = hand_merged(
        tmp_path,
        [{"id": "aaaa1111"}, {"id": "bbbb2222"}],
        [{"id": "aaaa1111"}, {"id": "cccc3333", "name": "switch"}],
    )

    loaded = load_hosts(app_module, monkeypatch, path)

    # the first host is in both copies verbatim; the second differs, so both are kept
    assert sorted(host.name for host in loaded) == ["router1", "router2", "switch"]
    assert sorted(host.id for host in loaded) == ["aaaa1111", "bbbb2222", "cccc3333"]


def test_load_config_files_hosts_by_group_when_a_folder_id_repeats(
    tmp_path, app_module, monkeypatch
):
    """One copy renamed the folder. The id cannot say which name a host meant; the group
    path saved beside it can."""
    path = hand_merged(
        tmp_path,
        [{"group": "ops", "folder": "f1"}],
        [{"group": "operations", "folder": "f1", "name": "switch"}],
    )
    text = path.read_text()
    first, second = text.split("[host 1]", 2)[1:]
    path.write_text(
        "[host 1]" + first + "[folder f1]\nname = ops\nparent =\n\n"
        "[host 1]" + second + "[folder f1]\nname = operations\nparent =\n"
    )

    loaded = {host.name: host for host in load_hosts(app_module, monkeypatch, path)}

    assert loaded["router1"].group == "ops"
    assert loaded["switch"].group == "operations"
    assert sorted(app_module.groups) == ["operations", "ops"]


UNREADABLE = "[host 1]\nname = web\nthis line has no equals sign\n"


def test_require_readable_config_refuses_on_stderr_without_a_display(
    tmp_path, app_module, monkeypatch, capsys
):
    """With no display there is nobody to click OK, so a dialog would be a hang."""
    path = tmp_path / "gcm.conf"
    path.write_text(UNREADABLE)
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(path))
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    with pytest.raises(SystemExit) as exit_info:
        app_module.require_readable_config()

    assert exit_info.value.code == 1
    said = capsys.readouterr().err
    assert "could not read its configuration file" in said
    assert str(path) in said
    assert "[line  3]" in said
    assert path.read_text() == UNREADABLE


class RefusalDialog:
    """Records a message dialog: require_readable_config's, and the notice of values that
    could not be read. Its methods are checked against the real Gtk.MessageDialog below."""

    shown: list = []

    def __init__(self, **kwargs):
        self.text = kwargs["text"]
        self.message_type = kwargs["message_type"]
        self.parent = kwargs.get("parent")
        self.detail = None

    def format_secondary_text(self, text):
        self.detail = text

    def run(self):
        RefusalDialog.shown.append(self)

    def destroy(self):
        pass


def test_require_readable_config_says_it_in_a_dialog_when_there_is_a_display(
    tmp_path, app_module, monkeypatch
):
    path = tmp_path / "gcm.conf"
    path.write_text(UNREADABLE)
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(path))
    monkeypatch.setenv("DISPLAY", ":99")
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)

    with pytest.raises(SystemExit) as exit_info:
        app_module.require_readable_config()

    assert exit_info.value.code == 1
    [dialog] = RefusalDialog.shown
    assert "could not read its configuration file" in dialog.text
    assert str(path) in dialog.detail
    assert "Nothing has been changed" in dialog.detail


def test_the_refusal_dialog_fake_matches_real_gtk():
    """conftest stubs all of gi, so the fake could offer methods GTK does not have."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for name in ("format_secondary_text", "run", "destroy"):
        assert hasattr(Gtk.MessageDialog, name), f"Gtk.MessageDialog has no {name}"


@pytest.mark.parametrize(
    "text",
    [None, "[host 1]\nname = web\n\n[host 1]\nname = db\n"],
    ids=["first run, no file", "a hand merge"],
)
def test_require_readable_config_lets_a_readable_file_through(
    tmp_path, app_module, monkeypatch, capsys, text
):
    path = tmp_path / "gcm.conf"
    if text is not None:
        path.write_text(text)
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(path))
    monkeypatch.delenv("DISPLAY", raising=False)
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)

    app_module.require_readable_config()

    assert capsys.readouterr().err == ""


def test_main_checks_the_config_before_the_application_exists(app_module, monkeypatch):
    """The empty start that overwrote the file on close needs a window to exist."""
    calls = []

    def refuse():
        calls.append("config")
        raise SystemExit(1)

    # Stubbed, so that the real one does not write SHELL into this process where it is unset.
    monkeypatch.setattr(app_module, "pass_shell_on", lambda environ: calls.append("shell"))
    monkeypatch.setattr(app_module, "require_expect", lambda: calls.append("expect"))
    monkeypatch.setattr(app_module, "require_readable_config", refuse)
    monkeypatch.setattr(app_module, "GcmApplication", lambda: calls.append("application"))

    with pytest.raises(SystemExit):
        app_module.main(["gcm"])

    assert calls == ["shell", "expect", "config"]


# -- what a save keeps of the file it replaces (#163) ----------------------------


def saved_sections(path):
    written = configparser.RawConfigParser()
    written.read(path)
    return written


def test_a_save_keeps_the_keys_section(tmp_path, app_module, monkeypatch):
    """[keys] is written by hand and never by GCM. Measured before the fix: the first save
    dropped it, so a binding lasted one session."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    with path.open("a") as handle:
        handle.write("\n[keys]\nSHIFT+RETURN = \\n\n")
    load_hosts(app_module, monkeypatch, path)

    save_config(app_module)
    load_hosts(app_module, monkeypatch, path)

    assert app_module.custom_keys == {"SHIFT+RETURN": b"\n"}


def test_a_save_keeps_a_keys_line_added_while_gcm_runs(tmp_path, app_module, monkeypatch):
    """The documented way in is editing gcm.conf by hand, and GCM may well be running. So a
    save reads what it carries from the file as it is then, not as it was at startup."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    load_hosts(app_module, monkeypatch, path)
    with path.open("a") as handle:
        handle.write("\n[keys]\nSHIFT+RETURN = \\n\n")

    save_config(app_module)

    assert dict(saved_sections(path).items("keys")) == {"shift+return": "\\n"}


def test_a_save_keeps_a_section_gcm_does_not_know(tmp_path, app_module, monkeypatch):
    path = write_minimal_hosts_config(tmp_path, [{}])
    with path.open("a") as handle:
        handle.write("\n[from-a-newer-gcm]\nsetting = on\n")
    load_hosts(app_module, monkeypatch, path)

    save_config(app_module)

    assert dict(saved_sections(path).items("from-a-newer-gcm")) == {"setting": "on"}


def test_a_save_keeps_an_option_of_a_host_gcm_does_not_know(tmp_path, app_module, monkeypatch):
    """One a newer GCM wrote. With a dot in its name it is a type's setting, kept since
    #228; one with none was never read into the host, so every save dropped it (#635). Saved
    twice, for the second reads what the first wrote."""
    unknown = {"future-flag": "yes", "ssh.future-setting": "1", "serial.speed": "9600"}
    path = write_minimal_hosts_config(tmp_path, [unknown])
    load_hosts(app_module, monkeypatch, path)

    save_config(app_module)
    load_hosts(app_module, monkeypatch, path)
    save_config(app_module)

    written = saved_sections(path)
    [section] = [name for name in written.sections() if name.startswith("host ")]
    stored = dict(written.items(section))
    assert {option: stored.get(option) for option in unknown} == unknown


def test_a_save_does_not_bring_back_a_host_or_folder_deleted_since_the_load(
    tmp_path, app_module, monkeypatch
):
    """Host and folder sections are records: one missing from memory was deleted."""
    path = write_minimal_hosts_config(tmp_path, [{"group": "ops"}, {"group": "old"}])
    load_hosts(app_module, monkeypatch, path)
    del app_module.groups["old"]  # what deleting its one host does
    [old] = [f for f in app_module.folders.folders if app_module.folders.path_for(f) == "old"]
    app_module.folders.remove(old)

    save_config(app_module)

    written = saved_sections(path)
    hosts = [written.get(s, "name") for s in written.sections() if s.startswith("host ")]
    folders = [written.get(s, "name") for s in written.sections() if s.startswith("folder ")]
    assert hosts == ["router1"]
    assert folders == ["ops"]


def test_a_second_save_starts_from_the_first(tmp_path, app_module, monkeypatch):
    """Every section a save writes, it must strip from the file first, or the next save
    finds it there and add_section refuses: every save after the first would fail."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    load_hosts(app_module, monkeypatch, path)
    save_config(app_module)
    first = saved_sections(path).sections()

    save_config(app_module)

    assert saved_sections(path).sections() == first


@pytest.mark.parametrize(
    "leftover",
    [lambda saved: saved, lambda saved: "[options]\nword-sep"],
    ids=["a complete copy", "cut off mid-line"],
)
def test_a_leftover_from_an_interrupted_save_does_not_stop_the_next(
    tmp_path, app_module, monkeypatch, leftover
):
    """Measured before the fix: writeConfig read gcm.conf.tmp first, so a leftover raised
    DuplicateSectionError or ParsingError on every save and nothing was saved again. Such a
    file, from an older GCM, is now neither read nor removed (#616)."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    load_hosts(app_module, monkeypatch, path)
    save_config(app_module)
    tmp = Path(f"{path}.tmp")
    left = leftover(path.read_text())
    tmp.write_text(left)
    monkeypatch.setattr(app_module.conf, "FONT", "Monospace 13")

    save_config(app_module)

    assert saved_sections(path).get("options", "font") == "Monospace 13"
    assert tmp.read_text() == left


# -- the modes of a save (#616) --------------------------------------------------


def save_into(app_module: Any, monkeypatch: pytest.MonkeyPatch, folder: Path) -> None:
    """The real `writeConfig`, with `folder` as GCM's own: it makes it where it is not there."""
    monkeypatch.setattr(
        app_module, "CONFIG_DIRECTORY", app_module.CONFIG_DIRECTORY._replace(path=folder)
    )
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(folder / "gcm.conf"))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setattr(app_module, "snippets", [])
    _wmain_that_saves(app_module).writeConfig()


def modes_after_a_save(
    app_module: Any,
    monkeypatch: pytest.MonkeyPatch,
    root: Path,
    prepare: Callable[[Path], None],
) -> dict[int, tuple[int, int]]:
    """Under each umask, `prepare` the folder and save: its mode, and gcm.conf's, after."""
    modes: dict[int, tuple[int, int]] = {}
    for mask in UMASKS:
        folder = root / f"{mask:03o}" / "gcm"
        prepare(folder)
        with umask(mask):
            save_into(app_module, monkeypatch, folder)
        modes[mask] = (mode_of(folder), mode_of(folder / "gcm.conf"))
    return modes


def no_folder_yet(folder: Path) -> None:
    pass


def a_folder_of_0755(folder: Path) -> None:
    folder.mkdir(parents=True)
    folder.chmod(0o755)


def a_folder_of_0755_and_a_gcm_conf_of_0664(folder: Path) -> None:
    a_folder_of_0755(folder)
    (folder / "gcm.conf").write_text("[options]\nfont = Monospace 13\n")
    (folder / "gcm.conf").chmod(0o664)


@MODE_BITS
@pytest.mark.parametrize(
    ("prepare", "expected"),
    [
        pytest.param(no_folder_yet, (0o700, 0o600), id="no folder yet"),
        pytest.param(a_folder_of_0755, (0o755, 0o600), id="a folder that is there"),
        pytest.param(
            a_folder_of_0755_and_a_gcm_conf_of_0664,
            (0o755, 0o600),
            id="a gcm.conf that is there",
        ),
    ],
)
def test_a_save_gives_gcm_conf_to_the_user_alone_and_a_new_folder_too(
    tmp_path: Path,
    app_module: Any,
    monkeypatch: pytest.MonkeyPatch,
    prepare: Callable[[Path], None],
    expected: tuple[int, int],
) -> None:
    """The folder and gcm.conf, under all four umasks in one comparison, as under 077 alone a
    folder and a file made with no mode of their own are 0700 and 0600 already. A folder that is
    there keeps its mode, and gcm.conf comes out the same whatever the one it replaces had."""
    modes = modes_after_a_save(app_module, monkeypatch, tmp_path, prepare)

    assert modes == dict.fromkeys(UMASKS, expected)


def test_a_save_keeps_a_file_it_cannot_read_aside_rather_than_write_over_it(
    tmp_path, app_module, monkeypatch, caplog
):
    """Broken by hand while GCM runs, say. Writing over it would lose whatever the edit
    meant, and main() refuses to start on such a file for the same reason (#161)."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    load_hosts(app_module, monkeypatch, path)
    broken = path.read_text() + "[keys]\nSHIFT+RETURN = \\n\na line with no equals sign\n"
    path.write_text(broken)

    with caplog.at_level(logging.WARNING, logger="gnome_connection_manager"):
        save_config(app_module)

    [aside] = tmp_path.glob("gcm.conf.unreadable-*")
    assert aside.read_text() == broken
    assert str(aside) in caplog.text
    assert saved_sections(path).get("host 1", "name") == "router1"


@MODE_BITS
def test_a_file_kept_aside_is_for_you_alone_before_it_is_renamed(
    tmp_path: Path, app_module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gcm.conf of mode 0664 that GCM cannot read is set aside as 0600, and was 0600 when
    it was renamed: a mode set after the rename would leave it wider under its new name."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    load_hosts(app_module, monkeypatch, path)
    broken = path.read_text() + "a line with no equals sign\n"
    path.write_text(broken)
    path.chmod(0o664)
    modes_when_renamed: list[int] = []
    real_replace = os.replace

    def replace_noting_the_mode(source: Any, target: Any) -> None:
        if Path(source) == path:
            modes_when_renamed.append(mode_of(Path(source)))
        real_replace(source, target)

    monkeypatch.setattr(os, "replace", replace_noting_the_mode)

    save_config(app_module)

    [aside] = tmp_path.glob("gcm.conf.unreadable-*")
    assert aside.read_text() == broken
    assert mode_of(aside) == 0o600
    assert modes_when_renamed == [0o600]


@MODE_BITS
def test_a_gcm_conf_that_is_a_symbolic_link_is_set_aside_as_the_link_it_is(
    tmp_path: Path, app_module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gcm.conf that is a symbolic link, as a dotfiles manager makes it, is renamed and not
    followed: what it points to keeps its mode, content and place."""
    dotfiles = tmp_path / "dotfiles"
    dotfiles.mkdir()
    target = write_minimal_hosts_config(dotfiles, [{}])
    path = tmp_path / "gcm.conf"
    path.symlink_to(target)
    load_hosts(app_module, monkeypatch, path)
    broken = target.read_text() + "a line with no equals sign\n"
    target.write_text(broken)
    target.chmod(0o664)

    save_config(app_module)

    [aside] = tmp_path.glob("gcm.conf.unreadable-*")
    assert aside.is_symlink()
    assert aside.resolve() == target.resolve()
    assert mode_of(target) == 0o664
    assert target.read_text() == broken
    assert path.is_file()
    assert not path.is_symlink()
    assert saved_sections(path).get("host 1", "name") == "router1"


def test_a_mode_that_cannot_be_changed_does_not_stop_a_file_being_set_aside(
    tmp_path: Path,
    app_module: Any,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The save goes on where the mode is refused: it says so once, sets the file aside whole
    and writes the new gcm.conf."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    load_hosts(app_module, monkeypatch, path)
    broken = path.read_text() + "a line with no equals sign\n"
    path.write_text(broken)

    refusal = PermissionError(errno.EPERM, os.strerror(errno.EPERM))

    def refuse(*_args: Any, **_kwargs: Any) -> None:
        raise refusal

    monkeypatch.setattr(os, "chmod", refuse)

    with caplog.at_level(logging.WARNING, logger="gnome_connection_manager"):
        save_config(app_module)

    [aside] = tmp_path.glob("gcm.conf.unreadable-*")
    assert aside.read_text() == broken
    assert saved_sections(path).get("host 1", "name") == "router1"
    said = [text for text in caplog.messages if "for you alone" in text]
    assert said == [f"Could not make gcm.conf for you alone: {refusal}"]


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_a_save_keeps_a_file_it_cannot_open_aside(tmp_path, app_module, monkeypatch):
    """Renaming needs the directory, not the file, so even this one can be kept."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    load_hosts(app_module, monkeypatch, path)
    before = path.read_text()
    path.chmod(0)

    save_config(app_module)

    [aside] = tmp_path.glob("gcm.conf.unreadable-*")
    aside.chmod(0o600)
    assert aside.read_text() == before
    assert saved_sections(path).get("host 1", "name") == "router1"


# -- values that cannot be read (#173) --------------------------------------------


def with_options(tmp_path, *lines):
    """A minimal gcm.conf with these lines in [options]."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    with path.open("a") as handle:
        handle.write("\n[options]\n" + "".join(f"{line}\n" for line in lines))
    return path


def test_a_value_gcm_cannot_read_survives_a_save(tmp_path, app_module, monkeypatch):
    """Measured before the fix: GCM used the default, said so only on stderr, and closing
    the window wrote the default over the line."""
    path = with_options(tmp_path, "paste-confirm-lines = 7 ; x", "bell-audible = maybe")
    load_hosts(app_module, monkeypatch, path)
    assert app_module.conf.PASTE_CONFIRM_LINES == 5

    save_config(app_module)
    save_config(app_module)

    saved = saved_sections(path)
    assert saved.get("options", "paste-confirm-lines") == "7 ; x"
    assert saved.get("options", "bell-audible") == "maybe"


def test_a_setting_changed_since_is_saved_as_changed(tmp_path, app_module, monkeypatch):
    """Preferences sets the value; that is the one to keep. And set back to the default
    afterwards, the default is saved rather than the old text coming back."""
    path = with_options(tmp_path, "paste-confirm-lines = 7 ; x")
    load_hosts(app_module, monkeypatch, path)

    app_module.conf.PASTE_CONFIRM_LINES = 9
    save_config(app_module)
    assert saved_sections(path).get("options", "paste-confirm-lines") == "9"

    app_module.conf.PASTE_CONFIRM_LINES = 5
    save_config(app_module)
    assert saved_sections(path).get("options", "paste-confirm-lines") == "5"


def test_an_unreadable_window_value_is_saved_as_the_window_is(tmp_path, app_module, monkeypatch):
    """[window] is GCM's record of its own window, not a setting anyone chose: a save
    writes what the window is now."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    with path.open("a") as handle:
        handle.write("\n[window]\nshow-panel = maybe\n")
    load_hosts(app_module, monkeypatch, path)

    save_config(app_module)

    assert app_module.unread_options == []
    assert saved_sections(path).getboolean("window", "show-panel") is True


def test_the_window_reports_each_value_it_could_not_read(tmp_path, app_module, monkeypatch):
    path = with_options(tmp_path, "paste-confirm-lines = 7 ; x", "bell-audible = maybe")
    load_hosts(app_module, monkeypatch, path)
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = object()

    assert wmain.report_unread_options() is False

    [dialog] = RefusalDialog.shown
    assert dialog.parent is wmain.wMain
    assert dialog.message_type == app_module.Gtk.MessageType.WARNING
    assert "could not be read" in dialog.text
    assert "paste-confirm-lines = 7 ; x  (expects a whole number)" in dialog.detail
    assert "bell-audible = maybe  (expects true or false)" in dialog.detail
    assert "Preferences" in dialog.detail


def test_the_window_says_nothing_when_every_value_reads(tmp_path, app_module, monkeypatch):
    load_hosts(app_module, monkeypatch, with_options(tmp_path, "paste-confirm-lines = 7"))
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)

    assert object.__new__(app_module.Wmain).report_unread_options() is False
    assert RefusalDialog.shown == []


def test_activation_reports_once(app_module, monkeypatch):
    """After the window and any tabs asked for are up; and only once, though activation
    can come again."""
    scheduled = []
    monkeypatch.setattr(app_module.GLib, "idle_add", lambda func, *args: scheduled.append(func))
    monkeypatch.setattr(app_module, "sync_shortcut_accels", lambda: None)
    application = app_module.GcmApplication()
    application._controller = types.SimpleNamespace(
        get_widget=lambda _name: None, report_unread_options=lambda: False
    )

    application.do_activate()
    application.do_activate()

    assert scheduled == [application._controller.report_unread_options]


def test_the_window_reports_each_host_it_renamed(app_module, monkeypatch):
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)
    host = make_host(app_module)
    host.group, host.name = "1. Projects/infrafoundry", "ansible (2)"
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = object()

    assert wmain.report_renamed_hosts([(host, "ansible")]) is False

    [dialog] = RefusalDialog.shown
    assert dialog.parent is wmain.wMain
    assert dialog.message_type == app_module.Gtk.MessageType.WARNING
    assert "renamed" in dialog.text
    assert "1. Projects/infrafoundry/ansible  →  ansible (2)" in dialog.detail
    assert "session logs" in dialog.detail


def test_activation_reports_the_renamed_hosts_once(app_module, monkeypatch):
    scheduled = []
    monkeypatch.setattr(
        app_module.GLib, "idle_add", lambda func, *args: scheduled.append((func, args))
    )
    monkeypatch.setattr(app_module, "sync_shortcut_accels", lambda: None)
    monkeypatch.setattr(app_module, "renamed_hosts", [(make_host(app_module), "ansible")])
    application = app_module.GcmApplication()
    application._controller = types.SimpleNamespace(
        get_widget=lambda _name: None,
        report_unread_options=lambda: False,
        report_renamed_hosts=lambda _renamed: False,
    )

    application.do_activate()
    application.do_activate()

    assert scheduled == [
        (application._controller.report_unread_options, ()),
        (application._controller.report_renamed_hosts, (app_module.renamed_hosts,)),
    ]


# -- a host gcm.conf has that cannot be read (#499) ---------------------------------


def without_pass_and_with_a_word(tmp_path):
    """Three hosts: the second has no `pass` line, the third a word for backspace-key."""
    path = write_minimal_hosts_config(tmp_path, [{}, {}, {"backspace-key": "auto"}])
    config = configparser.RawConfigParser()
    config.read(path)
    config.remove_option("host 2", "pass")
    with path.open("w") as handle:
        config.write(handle)
    return path


def test_the_error_for_a_refused_host_names_its_section_and_no_value(
    tmp_path, app_module, monkeypatch, caplog
):
    """The exception's text quotes the value it choked on, which may be a password (#511)."""
    path = write_minimal_hosts_config(tmp_path, [{"backspace-key": "hunter2-secret"}])
    with caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
        load_hosts(app_module, monkeypatch, path)

    records = [r for r in caplog.records if "Invalid entry" in r.getMessage()]
    assert len(records) == 1
    message = records[0].getMessage()
    assert "[host 1]" in message
    assert "NotAWholeNumber" in message
    assert "hunter2-secret" not in caplog.text


def test_the_error_for_an_unreadable_option_names_its_class_and_no_value(
    tmp_path, app_module, caplog
):
    """`int()` quotes what it was given; the log line must not (#522)."""
    config = configparser.RawConfigParser()
    config.add_section("options")
    config.set("options", "font-size", "hunter2")
    value, unread = app_module.configfile.read_option(config, "options", "font-size", int, 10)
    assert value == 10
    assert unread is not None
    with caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
        app_module.log_unread_option(unread)

    [message] = [r.getMessage() for r in caplog.records if "Invalid entry" in r.getMessage()]
    assert "[options] font-size: ValueError" in message
    assert "hunter2" not in caplog.text


def test_a_load_logs_each_unread_option_in_the_tables_order(
    tmp_path: Path,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """One line for each option the file gives a value that cannot be read, [window]'s too, in
    the order of CONFIG_OPTIONS and not the file's, naming the section, the option and the
    error's class and no value (#522). Only the two of [options] are kept to be put back by a
    save and told in the window: [window] is GCM's record of its own window (#173)."""
    path = with_options(tmp_path, "confirm-exit = maybe", "buffer-lines = hunter2")
    with path.open("a") as handle:
        handle.write("\n[window]\nleft-panel-width = wide\n")

    with caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
        load_hosts(app_module, monkeypatch, path)

    told = app_module._("Invalid entry in configuration file")
    assert [record.getMessage() for record in caplog.records] == [
        f"{told}: [options] buffer-lines: ValueError",
        f"{told}: [options] confirm-exit: ValueError",
        f"{told}: [window] left-panel-width: ValueError",
    ]
    for value in ("hunter2", "maybe", "wide"):
        assert value not in caplog.text
    assert [(each.section, each.option) for each in app_module.unread_options] == [
        ("options", "buffer-lines"),
        ("options", "confirm-exit"),
    ]


def test_the_dialog_for_a_word_in_a_number_names_the_option_and_no_value(
    tmp_path, app_module, monkeypatch
):
    load_hosts(
        app_module,
        monkeypatch,
        write_minimal_hosts_config(tmp_path, [{"backspace-key": "hunter2"}]),
    )
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = object()

    wmain.report_unread_hosts()

    [dialog] = RefusalDialog.shown
    assert "ops/router1  (the value of backspace-key is not a whole number)" in dialog.detail
    assert "hunter2" not in dialog.detail


def test_the_dialog_shows_any_other_error_as_its_class(app_module, monkeypatch):
    monkeypatch.setattr(
        app_module,
        "unread_hosts",
        [app_module.configfile.UnreadHost("host 4", {"name": "x"}, "AttributeError")],
    )
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = object()

    wmain.report_unread_hosts()

    [dialog] = RefusalDialog.shown
    assert "(AttributeError)" in dialog.detail


def test_a_host_gcm_cannot_read_survives_saves(tmp_path, app_module, monkeypatch):
    """Measured before the fix: the host was skipped with a line on stderr and the first
    save deleted its section, password and all."""
    path = without_pass_and_with_a_word(tmp_path)
    loaded = load_hosts(app_module, monkeypatch, path)
    assert [host.name for host in loaded] == ["router1"]
    assert [unread.section for unread in app_module.unread_hosts] == ["host 2", "host 3"]

    save_config(app_module)
    save_config(app_module)

    saved = saved_sections(path)
    assert saved.sections().count("host 1") == 1
    assert saved.get("host 1", "name") == "router1"
    assert saved.get("host 2", "name") == "router2"
    assert not saved.has_option("host 2", "pass")
    assert saved.get("host 2", "host") == "router2.example.com"
    assert saved.get("host 3", "name") == "router3"
    assert saved.get("host 3", "backspace-key") == "auto"
    assert saved.get("host 3", "pass") == "plaintext"


def test_a_save_after_a_reload_keeps_the_unread_host_once(tmp_path, app_module, monkeypatch):
    path = without_pass_and_with_a_word(tmp_path)
    load_hosts(app_module, monkeypatch, path)
    save_config(app_module)

    load_hosts(app_module, monkeypatch, path)
    save_config(app_module)

    saved = saved_sections(path)
    assert [s for s in saved.sections() if s.startswith("host ")] == ["host 1", "host 2", "host 3"]
    assert [unread.section for unread in app_module.unread_hosts] == ["host 2", "host 3"]


def test_an_unread_host_does_not_take_a_number_a_host_in_memory_needs(
    tmp_path, app_module, monkeypatch
):
    """Hosts in memory are numbered first; a repeated section is written as a plain number."""
    path = write_minimal_hosts_config(tmp_path, [{}, {}])
    with path.open("a") as handle:
        handle.write("\n[host 2]\ngroup = ops\nname = broken\n")
    loaded = load_hosts(app_module, monkeypatch, path)
    assert [host.name for host in loaded] == ["router1", "router2"]
    assert [unread.section for unread in app_module.unread_hosts] == ["host 2 (repeat)"]
    new = make_host(app_module)
    new.group, new.name = "ops", "added"
    app_module.groups["ops"].append(new)

    save_config(app_module)

    saved = saved_sections(path)
    assert [saved.get(s, "name") for s in ("host 1", "host 2", "host 3", "host 4")] == [
        "router1",
        "router2",
        "added",
        "broken",
    ]
    assert len(saved.sections()) == len(set(saved.sections()))


def test_a_corrected_host_loads_and_is_no_longer_carried(tmp_path, app_module, monkeypatch):
    path = without_pass_and_with_a_word(tmp_path)
    load_hosts(app_module, monkeypatch, path)
    save_config(app_module)
    config = configparser.RawConfigParser()
    config.read(path)
    config.set("host 2", "pass", "plaintext")
    config.set("host 3", "backspace-key", "0")
    with path.open("w") as handle:
        config.write(handle)

    loaded = load_hosts(app_module, monkeypatch, path)

    assert sorted(host.name for host in loaded) == ["router1", "router2", "router3"]
    assert app_module.unread_hosts == []


def test_the_window_reports_each_host_it_could_not_read(tmp_path, app_module, monkeypatch):
    load_hosts(app_module, monkeypatch, without_pass_and_with_a_word(tmp_path))
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = object()

    assert wmain.report_unread_hosts() is False

    [dialog] = RefusalDialog.shown
    assert dialog.parent is wmain.wMain
    assert dialog.message_type == app_module.Gtk.MessageType.WARNING
    assert "could not be read" in dialog.text
    assert "ops/router2  (the pass line is missing)" in dialog.detail
    assert "ops/router3" in dialog.detail
    assert "Preferences" not in dialog.detail


def test_the_window_says_nothing_when_every_host_reads(tmp_path, app_module, monkeypatch):
    load_hosts(app_module, monkeypatch, write_minimal_hosts_config(tmp_path, [{}]))
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)

    assert object.__new__(app_module.Wmain).report_unread_hosts() is False
    assert RefusalDialog.shown == []


def test_activation_reports_the_unread_hosts_once(app_module, monkeypatch):
    scheduled = []
    monkeypatch.setattr(app_module.GLib, "idle_add", lambda func, *args: scheduled.append(func))
    monkeypatch.setattr(app_module, "sync_shortcut_accels", lambda: None)
    monkeypatch.setattr(
        app_module, "unread_hosts", [app_module.configfile.UnreadHost("host 2", {}, "why")]
    )
    application = app_module.GcmApplication()
    application._controller = types.SimpleNamespace(
        get_widget=lambda _name: None,
        report_unread_options=lambda: False,
        report_unread_hosts=lambda: False,
    )

    application.do_activate()
    application.do_activate()

    assert scheduled == [
        application._controller.report_unread_options,
        application._controller.report_unread_hosts,
    ]


# -- a stored password gcm.conf has that cannot be read (#598) -----------------------


@pytest.fixture
def quick_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """PBKDF2 at one round: these tests are about which key reads a password, not about how
    slow one is to make. The cache holds a key by its secret and salt alone, so it is
    cleared on both sides of the change."""
    crypto._derive_key.cache_clear()
    monkeypatch.setattr(crypto, "_KDF_ITERATIONS", 1)
    yield
    crypto._derive_key.cache_clear()


def saved_passwords(path: Path) -> dict[str, str]:
    """Each saved host's `pass` text, by the host's name."""
    config = saved_sections(path)
    return {
        config.get(section, "name"): config.get(section, "pass")
        for section in config.sections()
        if section.startswith("host ")
    }


def config_with_passwords(
    tmp_path: Path, app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, *passwords: str
) -> Path:
    """gcm.conf as GCM saved it for `tester`, with the key `the key` and a host for each of
    `passwords`, named router1, router2 and so on."""
    path = tmp_path / "gcm.conf"
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(path))
    monkeypatch.setattr(app_module, "KEY_FILE", str(tmp_path / "keyfile"))
    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setattr(app_module, "folders", app_module.FolderTree())
    monkeypatch.setenv("USER", "tester")
    monkeypatch.setattr(app_module, "enc_passwd", "the key")
    filed = []
    for number, password in enumerate(passwords, 1):
        host = make_host(app_module)
        host.name, host.password = f"router{number}", password
        filed.append(host)
    monkeypatch.setattr(app_module, "groups", {"ops/prod": filed})
    save_config(app_module)
    return path


def started(app_module: types.ModuleType) -> dict[str, Any]:
    """The hosts as GCM reads them at its start: the key file first, then gcm.conf."""
    app_module.load_encryption_key()
    object.__new__(app_module.Wmain).loadConfig()
    return {host.name: host for filed in app_module.groups.values() for host in filed}


@pytest.mark.parametrize("wrong", ["no key file", "another key", "another login name"])
def test_a_password_gcm_cannot_read_is_saved_byte_for_byte(
    tmp_path: Path,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    quick_keys: None,
    wrong: str,
) -> None:
    """Read as "", each was encrypted afresh by every save: a password of one block, one of
    three, and none."""
    passwords = ["topsecret", "p" * 40, ""]
    path = config_with_passwords(tmp_path, app_module, monkeypatch, *passwords)
    before = saved_passwords(path)
    held = tmp_path / "keyfile"
    if wrong != "no key file":
        held.write_text("the key" if wrong == "another login name" else "another")
    if wrong == "another login name":
        monkeypatch.setenv("USER", "somebody")

    loaded = started(app_module)
    save_config(app_module)
    save_config(app_module)

    assert [host.password for host in loaded.values()] == ["", "", ""]
    assert saved_passwords(path) == before

    held.write_text("the key")
    monkeypatch.setenv("USER", "tester")
    assert [host.password for host in started(app_module).values()] == passwords


def test_what_another_key_reads_is_not_saved_over_the_password(
    tmp_path: Path,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    quick_keys: None,
) -> None:
    """A wrong key's reading ended in a 16, as 1 in 256 do. Taken by that byte alone for a
    password of no characters, it was saved over the text."""
    path = config_with_passwords(tmp_path, app_module, monkeypatch, "topsecret")
    salt, iv = b"s" * crypto._KDF_SALT_BYTES, b"i" * 16
    stream = next(crypto._generate_keystream(crypto._derive_key(b"testeranother", salt), iv))
    text = bytes(a ^ b for a, b in zip(b"abcdefghijklmno\x10", stream, strict=True))
    stored = crypto._KDF_PREFIX + base64.b64encode(salt + iv + text).decode("ascii")
    path.write_text(path.read_text().replace(saved_passwords(path)["router1"], stored))
    (tmp_path / "keyfile").write_text("another")

    started(app_module)
    save_config(app_module)

    assert saved_passwords(path) == {"router1": stored}


def test_an_xor_password_that_cannot_be_read_is_kept_once_the_version_says_aes(
    tmp_path: Path,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    quick_keys: None,
) -> None:
    """A save writes `version = 1`, so the next start reads the text as AES, which refuses
    it: it stays as it was, and the login name it was made with does not read it again."""
    path = write_minimal_hosts_config(tmp_path, [{}])
    path.write_text(re.sub(r"(?m)^pass = .*$", "pass = BhYcAhU=", path.read_text()))
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(path))
    monkeypatch.setattr(app_module, "KEY_FILE", str(tmp_path / "keyfile"))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setattr(app_module.conf, "VERSION", 0)
    for name in ("USER", "LOGNAME", "USERNAME"):
        monkeypatch.delenv(name, raising=False)

    [host] = started(app_module).values()
    save_config(app_module)

    assert (app_module.conf.VERSION, host.password) == (0, "")
    assert saved_sections(path).get("options", "version") == "1"

    monkeypatch.setenv("USER", "pw")  # the key that read "value" from this text as XOR
    [host] = started(app_module).values()
    save_config(app_module)

    assert (app_module.conf.VERSION, host.password) == ("1", "")
    assert list(saved_passwords(path).values()) == ["BhYcAhU="]


def test_a_load_logs_how_many_passwords_it_could_not_read_and_nothing_of_them(
    tmp_path: Path,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    quick_keys: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    path = config_with_passwords(tmp_path, app_module, monkeypatch, "topsecret", "other")

    with caplog.at_level("DEBUG", logger="gnome_connection_manager"):
        started(app_module)

    [said] = [r.getMessage() for r in caplog.records if "password" in r.getMessage()]
    assert "2 stored password(s)" in said
    for text in ("topsecret", "router1", *saved_passwords(path).values()):
        assert text not in caplog.text

    (tmp_path / "keyfile").write_text("the key")
    caplog.clear()
    started(app_module)
    assert "password" not in caplog.text


def unread_password_notice(
    app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> list[Any]:
    """What `report_unread_passwords` shows for the hosts GCM has now."""
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", RefusalDialog)
    wmain = object.__new__(app_module.Wmain)
    wmain.wMain = object()

    assert wmain.report_unread_passwords() is False

    for dialog in RefusalDialog.shown:
        assert dialog.parent is wmain.wMain
        assert dialog.message_type == app_module.Gtk.MessageType.WARNING
    return RefusalDialog.shown


def test_one_notice_names_the_hosts_whose_password_could_not_be_read(
    tmp_path: Path,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    quick_keys: None,
) -> None:
    path = config_with_passwords(tmp_path, app_module, monkeypatch, *["topsecret"] * 10)
    started(app_module)

    [dialog] = unread_password_notice(app_module, monkeypatch)

    named = [line for line in dialog.detail.splitlines() if line.startswith("ops/prod/")]
    assert named == [f"ops/prod/router{number}" for number in range(1, 11)]
    assert "(+" not in dialog.detail
    assert str(tmp_path / "keyfile") in dialog.detail
    for text in ("topsecret", *saved_passwords(path).values()):
        assert text not in dialog.text + dialog.detail


def test_the_notice_names_ten_hosts_and_counts_the_rest(
    tmp_path: Path,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    quick_keys: None,
) -> None:
    config_with_passwords(tmp_path, app_module, monkeypatch, *["topsecret"] * 12)
    started(app_module)

    [dialog] = unread_password_notice(app_module, monkeypatch)

    named = [line for line in dialog.detail.splitlines() if line.startswith("ops/prod/")]
    assert named == [f"ops/prod/router{number}" for number in range(1, 11)]
    assert "(+2)" in dialog.detail


def test_there_is_no_notice_when_every_password_reads(
    tmp_path: Path,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    quick_keys: None,
) -> None:
    config_with_passwords(tmp_path, app_module, monkeypatch, "topsecret", "")
    (tmp_path / "keyfile").write_text("the key")
    started(app_module)

    assert unread_password_notice(app_module, monkeypatch) == []


def test_activation_reports_the_unread_passwords_once_and_only_where_there_are_any(
    app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    scheduled: list = []
    monkeypatch.setattr(app_module.GLib, "idle_add", lambda func, *args: scheduled.append(func))
    monkeypatch.setattr(app_module, "sync_shortcut_accels", lambda: None)
    host = make_host(app_module)
    monkeypatch.setattr(app_module, "groups", {"ops": [host]})

    def activated() -> list[str]:
        application = app_module.GcmApplication()
        application._controller = types.SimpleNamespace(
            get_widget=lambda _name: None,
            report_unread_options=lambda: False,
            report_unread_passwords=lambda: False,
        )
        scheduled.clear()
        application.do_activate()
        application.do_activate()
        reports = application._controller
        return [name for func in scheduled for name, own in vars(reports).items() if own is func]

    assert activated() == ["report_unread_options"]
    host.unread_pass = "kept"
    assert activated() == ["report_unread_options", "report_unread_passwords"]


# -- a command without a key, and the keys a console is not taken from (#419) ---------


def _bound_commands(app_module):
    """Each command `shortcuts` binds, by name, with its key."""
    return {
        command[0]: key
        for key, command in app_module.shortcuts.items()
        if isinstance(command, list)
    }


def test_without_a_shortcuts_section_every_command_has_its_default_key(
    tmp_path, app_module, monkeypatch
):
    monkeypatch.setattr(app_module, "unbound_commands", set())
    _load_with(tmp_path, app_module, monkeypatch, {"term": "xterm"})

    bound = _bound_commands(app_module)
    for command, _name, key in app_module.SHORTCUT_DEFAULTS:
        assert bound[command] == key
    for number in range(1, 10):
        assert bound[f"console_{number}"] == f"ALT+{number}"
    assert app_module.unbound_commands == set()


def test_the_new_default_keys_are_on_ctrl_shift_and_leave_a_program_its_ctrl_keys(app_module):
    """Ctrl+S, F, G, H, N and W are readline's, and reach a console's program (#419)."""
    defaults = {command: key for command, _name, key in app_module.SHORTCUT_DEFAULTS}

    assert defaults["save"] == "CTRL+SHIFT+S"
    assert defaults["find"] == "CTRL+SHIFT+L"
    assert defaults["find_next"] == "CTRL+SHIFT+G"
    assert defaults["find_back"] == "CTRL+SHIFT+B"
    assert defaults["console_close"] == "CTRL+SHIFT+W"
    assert defaults["console_reconnect"] == "CTRL+SHIFT+R"
    taken = set(defaults.values())
    for letter in "SFGHNW":
        assert f"CTRL+{letter}" not in taken


def test_a_configuration_that_names_the_old_keys_keeps_them(tmp_path, app_module, monkeypatch):
    """Every save writes the key of each command, so a gcm.conf GCM has saved names the old
    ones, and keeps them: only a command with no line takes a new default (#419)."""
    old = {
        "save": "CTRL+S",
        "find": "CTRL+F",
        "find_next": "CTRL+G",
        "find_back": "CTRL+H",
        "console_close": "CTRL+W",
        "console_reconnect": "CTRL+N",
    }
    _load_with_keys(tmp_path, app_module, monkeypatch, None, shortcuts=old)

    assert app_module.shortcuts["CTRL+S"] == app_module._SAVE
    bound = _bound_commands(app_module)
    for command, key in old.items():
        assert bound[command] == key
    # the new key of a command with a line of its own is not bound
    for key in ("CTRL+SHIFT+S", "CTRL+SHIFT+L", "CTRL+SHIFT+G", "CTRL+SHIFT+W", "CTRL+SHIFT+R"):
        assert key not in app_module.shortcuts


def test_a_command_with_no_line_takes_its_new_default_beside_one_with_an_old_key(
    tmp_path, app_module, monkeypatch
):
    _load_with_keys(tmp_path, app_module, monkeypatch, None, shortcuts={"save": "CTRL+S"})

    bound = _bound_commands(app_module)
    assert bound["save"] == "CTRL+S"
    assert bound["find"] == "CTRL+SHIFT+L"
    assert bound["console_close"] == "CTRL+SHIFT+W"


def test_a_line_with_no_key_leaves_its_command_without_one(tmp_path, app_module, monkeypatch):
    """`save =` is no key, not no line: it is not read as the default, and not bound to the
    empty key, where two such commands would be one (#419)."""
    monkeypatch.setattr(app_module, "unbound_commands", set())
    _load_with_keys(
        tmp_path,
        app_module,
        monkeypatch,
        None,
        shortcuts={"save": "", "console_3": "", "copy": "CTRL+ALT+C"},
    )

    bound = _bound_commands(app_module)
    assert "save" not in bound
    assert "console_3" not in bound
    assert "" not in app_module.shortcuts
    for key in ("CTRL+S", "CTRL+SHIFT+S", "ALT+3"):
        assert key not in app_module.shortcuts, f"{key} is bound, as if the line were not there"
    assert bound["copy"] == "CTRL+ALT+C"
    assert bound["console_4"] == "ALT+4"
    assert app_module.unbound_commands == {"save", "console_3"}


def _wmain_that_saves(app_module):
    wmain = object.__new__(app_module.Wmain)
    wmain.hpMain = types.SimpleNamespace(get_position=lambda: 100)
    wmain.wMain = types.SimpleNamespace(is_maximized=lambda: False)
    wmain.get_collapsed_nodes = lambda: []
    wmain.get_collapsed_folder_ids = lambda: []
    return wmain


def test_a_save_writes_the_key_of_every_command(tmp_path, app_module, monkeypatch):
    """The premise of the new defaults reaching only a configuration with no line for a
    command: GCM writes each key it holds at every save (#419)."""
    _load_with(tmp_path, app_module, monkeypatch, {"term": "xterm"})
    monkeypatch.setattr(app_module, "snippets", [])

    _wmain_that_saves(app_module).writeConfig()

    written = configparser.RawConfigParser()
    written.read(tmp_path / "gcm.conf")
    for command, _name, key in app_module.SHORTCUT_DEFAULTS:
        assert written.get("shortcuts", command) == key
    for number in range(1, 10):
        assert written.get("shortcuts", f"console_{number}") == f"ALT+{number}"


def test_two_commands_without_a_key_are_written_and_read_back_without_one(
    tmp_path, app_module, monkeypatch
):
    """Both keep their line, `save =`, though a table keyed by the key holds one at most,
    and neither is given its default again at the next load (#419)."""
    _load_with(tmp_path, app_module, monkeypatch, {"term": "xterm"})
    monkeypatch.setattr(app_module, "snippets", [])
    monkeypatch.setattr(app_module, "shortcuts", {"CTRL+SHIFT+C": app_module._COPY})
    monkeypatch.setattr(app_module, "unbound_commands", {"save", "find", "console_2"})

    _wmain_that_saves(app_module).writeConfig()

    written = configparser.RawConfigParser()
    written.read(tmp_path / "gcm.conf")
    assert written.get("shortcuts", "copy") == "CTRL+SHIFT+C"
    for command in ("save", "find", "console_2"):
        assert written.get("shortcuts", command) == ""

    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setattr(app_module, "unbound_commands", set())
    object.__new__(app_module.Wmain).loadConfig()

    bound = _bound_commands(app_module)
    assert app_module.unbound_commands == {"save", "find", "console_2"}
    for command in app_module.unbound_commands:
        assert command not in bound
    assert "" not in app_module.shortcuts
    # a command the file did not name, because it was not written, is bound to its default
    assert bound["copy"] == "CTRL+SHIFT+C"
    assert bound["paste"] == "CTRL+SHIFT+V"


def test_a_command_that_is_bound_is_not_also_written_without_a_key(
    tmp_path, app_module, monkeypatch
):
    _load_with(tmp_path, app_module, monkeypatch, {"term": "xterm"})
    monkeypatch.setattr(app_module, "snippets", [])
    monkeypatch.setattr(app_module, "shortcuts", {"CTRL+SHIFT+C": app_module._COPY})
    monkeypatch.setattr(app_module, "unbound_commands", {"copy"})

    _wmain_that_saves(app_module).writeConfig()

    written = configparser.RawConfigParser()
    written.read(tmp_path / "gcm.conf")
    assert written.get("shortcuts", "copy") == "CTRL+SHIFT+C"

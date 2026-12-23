"""Tests for utils/store.py: gcm.conf's options, read and written as data (#629).

Nothing here takes `app_module` or the stub of `gi`: the module is pure of both, and the first
test holds it, and `keyfile` beside it, to that. What a save writes was a block of `cp.set`
calls in `Wmain.writeConfig`, in an order of its own that is not the table's: the golden test
holds each option where it was, as data and as the text a `RawConfigParser` gives for it.
"""

from __future__ import annotations

import ast
import collections
import configparser
import importlib.util
import io
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from gnome_connection_manager.utils import configfile, store

if TYPE_CHECKING:
    from collections.abc import Mapping

TITLE = "Gnome Connection Manager"

# What a save writes to [options], in the order it writes it: (conf attribute, option, value).
# The order and the pairs are `Wmain.writeConfig`'s from before #629, copied from its `cp.set`
# lines and not from CONFIG_OPTIONS, whose order is the one a load reads in. The values are
# none of `conf`'s defaults, and distinct wherever a kind has more than two: a bool can only
# differ from its default.
WRITTEN_OPTIONS: tuple[tuple[str, str, object], ...] = (
    ("WORD_SEPARATORS", "word-separators", "_.:"),
    ("BUFFER_LINES", "buffer-lines", 2500),
    ("STARTUP_LOCAL", "startup-local", False),
    ("LOG_LOCAL", "log-local", True),
    ("CONFIRM_ON_EXIT", "confirm-exit", False),
    ("FONT_COLOR", "font-color", "#ffffff"),
    ("BACK_COLOR", "back-color", "#101820"),
    ("TERM", "term", "xterm-256color"),
    ("TRANSPARENCY", "transparency", 30),
    ("PASTE_ON_RIGHT_CLICK", "paste-right-click", 0),
    ("CONFIRM_ON_CLOSE_TAB", "confirm-close-tab", False),
    ("CONFIRM_ON_CLOSE_TAB_MIDDLE", "confirm-close-tab-middle", 0),
    ("CHECK_UPDATES", "check-updates", False),
    ("FONT", "font", "Monospace 11"),
    ("HIDE_DONATE", "donate", True),
    ("DISABLE_HOSTS_STRIPES", "disable-hosts-stripes", True),
    ("AUTO_COPY_SELECTION", "auto-copy-selection", 1),
    ("BELL_MARK_TAB", "bell-mark-tab", 0),
    ("BELL_NOTIFY", "bell-notify", 1),
    ("BELL_AUDIBLE", "bell-audible", 0),
    ("QUIET_MARK_SECONDS", "quiet-mark-seconds", 9),
    ("ENDED_MARK_TAB", "ended-mark-tab", 0),
    ("RECONNECT_ATTEMPTS", "reconnect-attempts", 3),
    ("COPY_SCREEN_IF_NO_SELECTION", "copy-screen-if-no-selection", 1),
    ("PASTE_STRIP_TRAILING_NEWLINE", "paste-strip-trailing-newline", 0),
    ("PASTE_CONFIRM_LINES", "paste-confirm-lines", 12),
    ("PASTE_CONFIRM_BYTES", "paste-confirm-bytes", 4096),
    ("LOG_PATH", "log-path", "logs elsewhere"),
    ("VERSION", "version", "1"),
    ("AUTO_CLOSE_TAB", "auto-close-tab", 2),
    ("CYCLE_TABS", "cycle-tabs", False),
    ("UPDATE_TITLE", "update-title", 1),
    ("SHOW_STATUS_BAR", "status-bar", True),
    ("TAB_TITLE_FROM_TERMINAL", "tab-title-from-terminal", 0),
    ("TAB_NAME", "tab-name", "{group}: {name}"),
    ("PREFIX_KEYS", "prefix-keys", "CTRL+A"),
    ("EDITOR_COMMAND", "editor-command", "vim {path}"),
    ("OSC52_ENABLED", "osc52-clipboard", 1),
    ("RAW_SESSION_LOG", "raw-session-log", 1),
    ("APP_TITLE", "app-title", "Rack 7"),
    ("RDP_CLIENT", "rdp-client", "mstsc"),
)

# The window those below are saved from, and what [window] then holds. The first three of its
# values are the window's own, not `conf`'s.
WINDOW = store.WindowState(
    rows=("0", "2:1"), folders=("a1b2c3d4", "e5f6a7b8"), panel_width=240, maximized=False
)
WRITTEN_WINDOW: tuple[tuple[str, str, object], ...] = (
    ("COLLAPSED_FOLDERS", "collapsed-folders", "0,2:1"),
    ("COLLAPSED_FOLDER_IDS", "collapsed-folder-ids", "a1b2c3d4,e5f6a7b8"),
    ("LEFT_PANEL_WIDTH", "left-panel-width", 240),
    ("WINDOW_WIDTH", "window-width", 1024),
    ("WINDOW_HEIGHT", "window-height", 768),
    ("SHOW_PANEL", "show-panel", False),
    ("SHOW_TOOLBAR", "show-toolbar", False),
)

# What `conf` holds as a save is made. Of [window]'s values `window` decides three, and here
# `conf` holds what a load read for them: a save that took them from `values` would show it.
VALUES: dict[str, object] = {
    **{attr: value for attr, _option, value in WRITTEN_OPTIONS + WRITTEN_WINDOW},
    "COLLAPSED_FOLDERS": "read by the load",
    "COLLAPSED_FOLDER_IDS": "read by the load",
    "LEFT_PANEL_WIDTH": 7,
}

# A default for each attribute, none of them a value a file holds, so that a read that leaves
# an option alone must give back this very object. `conf` holds None for the folder ids until
# a build that files folders by id has saved.
DEFAULTS: dict[str, object] = {attr: f"default of {attr}" for attr, *_ in store.CONFIG_OPTIONS}
DEFAULTS["COLLAPSED_FOLDER_IDS"] = None


def parsed(text: str) -> configparser.RawConfigParser:
    """A gcm.conf as a load reads it."""
    return configfile.read_config(textwrap.dedent(text)).config


def written_by(
    values: Mapping[str, object] = VALUES,
    window: store.WindowState = WINDOW,
    *,
    title: str = TITLE,
    version: str = "1",
    key_problem: bool = False,
) -> dict[str, dict[str, str]]:
    """`options_written` with the arguments of a save, bar those a test gives."""
    return store.options_written(
        values, window, title=title, version=version, key_problem=key_problem
    )


def saved(
    values: Mapping[str, object] = VALUES,
    unread: list[configfile.Unread] | None = None,
    *,
    window: store.WindowState = WINDOW,
    key_problem: bool = False,
) -> tuple[configparser.RawConfigParser, list[configfile.Unread]]:
    """A save into a configuration of its own: what it holds, and the unread ones kept."""
    config = configparser.RawConfigParser()
    kept = store.write_options(
        config, values, window, unread or [], title=TITLE, version="1", key_problem=key_problem
    )
    return config, kept


def text_of(config: configparser.RawConfigParser) -> str:
    """What `config.write` gives for it, as a save's file would hold it."""
    buffer = io.StringIO()
    config.write(buffer)
    return buffer.getvalue()


# -- no gi (#629) -------------------------------------------------------------------------

MODULES = (
    "gnome_connection_manager.utils.keyfile",
    "gnome_connection_manager.utils.store",
    "gnome_connection_manager.utils.merge",
)

# `None` in sys.modules makes `import gi` raise. It runs in a process of its own: this one may
# hold the stub of tests/conftest.py, or the module already, and a child shows what the module
# imports on its own account and through what it imports.
IMPORT_WITHOUT_GI = textwrap.dedent("""
    import importlib
    import sys

    sys.modules["gi"] = None
    importlib.import_module(sys.argv[1])
""")


def imported_names(source: str) -> set[str]:
    """Every name an import in `source` brings in, wherever it stands: a function's body too."""
    names: set[str] = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            names.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.update(f"{node.module}.{alias.name}" for alias in node.names)
    return names


def reaches_gtk(name: str) -> bool:
    """Whether importing `name` reaches GTK: `gi` itself, or the module that imports it."""
    return (
        name.split(".")[0] == "gi"
        or name == "gnome_connection_manager.app"
        or name.startswith("gnome_connection_manager.app.")
    )


@pytest.mark.parametrize("module", MODULES)
def test_the_key_file_and_the_store_import_nothing_from_gi(module: str) -> None:
    """With `gi` out of reach each imports as it should, and neither has an import of `gi`
    or of `app` anywhere in its source, which importing does not run where a function holds it."""
    child = subprocess.run(
        [sys.executable, "-c", IMPORT_WITHOUT_GI, module],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert (child.returncode, child.stderr) == (0, "")

    spec = importlib.util.find_spec(module)
    assert spec is not None
    assert spec.origin is not None
    names = imported_names(Path(spec.origin).read_text(encoding="utf-8"))
    assert sorted(name for name in names if reaches_gtk(name)) == []


def test_the_walk_for_gi_sees_an_import_inside_a_function() -> None:
    source = textwrap.dedent("""
        import os
        from gnome_connection_manager.utils import configfile


        def late():
            import gi
            from gi.repository import Gtk
            from gnome_connection_manager import app
    """)

    assert sorted(name for name in imported_names(source) if reaches_gtk(name)) == [
        "gi",
        "gi.repository.Gtk",
        "gnome_connection_manager.app",
    ]


# -- the table ------------------------------------------------------------------------------


def test_the_table_names_each_setting_and_each_option_once() -> None:
    attributes = [attr for attr, _section, _option, _kind in store.CONFIG_OPTIONS]
    places = [(section, option) for _attr, section, option, _kind in store.CONFIG_OPTIONS]

    assert [name for name, count in collections.Counter(attributes).items() if count > 1] == []
    assert [place for place, count in collections.Counter(places).items() if count > 1] == []
    # `options_written` writes these two sections and no other, and a load reads these kinds.
    assert {section for section, _option in places} == {"options", "window"}
    assert {kind for _attr, _section, _option, kind in store.CONFIG_OPTIONS} == {str, int, bool}


# -- a load ---------------------------------------------------------------------------------


def test_options_are_read_as_their_kind_and_an_absent_one_keeps_its_default() -> None:
    config = parsed("""\
        [options]
        font = Monospace 11
        buffer-lines = 500
        confirm-exit = no

        [window]
        window-width = 640
        show-panel = false
        """)

    read = store.read_options(config, DEFAULTS, TITLE)

    given = {
        "FONT": "Monospace 11",
        "BUFFER_LINES": 500,
        "CONFIRM_ON_EXIT": False,
        "WINDOW_WIDTH": 640,
        "SHOW_PANEL": False,
    }
    assert {attr: read.values[attr] for attr in given} == given
    # `False == 0`, so the types are compared as well: a bool must not come back as an int.
    assert {attr: type(read.values[attr]) for attr in given} == {
        "FONT": str,
        "BUFFER_LINES": int,
        "CONFIRM_ON_EXIT": bool,
        "WINDOW_WIDTH": int,
        "SHOW_PANEL": bool,
    }
    for attr in DEFAULTS.keys() - given.keys():
        assert read.values[attr] is DEFAULTS[attr], attr
    assert (read.unread, read.settings) == ([], [])
    # None is `conf`'s own for the folder ids no save has written yet, and a load keeps it.
    assert read.values["COLLAPSED_FOLDER_IDS"] is None


def test_unread_options_come_back_in_the_tables_order_and_only_settings_are_kept() -> None:
    # The file lists them backwards, the window first: only the table's order can give theirs.
    config = parsed("""\
        [window]
        show-panel = sometimes
        window-width = wide

        [options]
        paste-confirm-lines = 7 ; x
        bell-audible = maybe
        """)

    read = store.read_options(config, DEFAULTS, TITLE)

    bell = configfile.Unread(
        "options", "bell-audible", "maybe", DEFAULTS["BELL_AUDIBLE"], "ValueError"
    )
    lines = configfile.Unread(
        "options", "paste-confirm-lines", "7 ; x", DEFAULTS["PASTE_CONFIRM_LINES"], "ValueError"
    )
    width = configfile.Unread(
        "window", "window-width", "wide", DEFAULTS["WINDOW_WIDTH"], "ValueError"
    )
    panel = configfile.Unread(
        "window", "show-panel", "sometimes", DEFAULTS["SHOW_PANEL"], "ValueError"
    )
    assert read.unread == [bell, lines, width, panel]
    # [window] is GCM's own record of the window: no one chose it, and a save writes what the
    # window is now.
    assert read.settings == [bell, lines]
    for attr in ("BELL_AUDIBLE", "PASTE_CONFIRM_LINES", "WINDOW_WIDTH", "SHOW_PANEL"):
        assert read.values[attr] is DEFAULTS[attr], attr


def test_an_empty_title_is_gcms_name() -> None:
    # (what the file says, `conf`'s default, the title)
    read_cases = [
        ("app-title = Rack 7", "Default", "Rack 7"),
        ("app-title =", "Default", TITLE),
        ("", "Default", "Default"),
        ("", "", TITLE),
    ]
    for line, default, expected in read_cases:
        config = parsed(f"[options]\n{line}\n")

        read = store.read_options(config, {**DEFAULTS, "APP_TITLE": default}, TITLE)

        assert read.values["APP_TITLE"] == expected, f"read {line!r} over {default!r}"

    for held, expected in (("Rack 7", "Rack 7"), ("", TITLE)):
        options = written_by({**VALUES, "APP_TITLE": held})["options"]

        assert options["app-title"] == expected, f"written for {held!r}"

        # And a save into a configuration writes that same text: the title it was given
        # reaches the table, as `written_by` gives it by hand.
        config, _kept = saved({**VALUES, "APP_TITLE": held})

        assert config.get("options", "app-title") == expected, f"saved for {held!r}"


# -- a save ---------------------------------------------------------------------------------


def test_a_save_writes_every_option_of_the_table_in_this_order() -> None:
    expected = {
        "options": {option: str(value) for _attr, option, value in WRITTEN_OPTIONS},
        "window": {option: str(value) for _attr, option, value in WRITTEN_WINDOW},
    }

    # As data. Dictionaries compare equal in any order, so the order is compared as well.
    written = written_by()
    assert written == expected
    assert [(section, list(options)) for section, options in written.items()] == [
        (section, list(options)) for section, options in expected.items()
    ]

    # As the text a configuration gives for it, which is the file's.
    config, kept = saved()
    assert kept == []
    assert text_of(config) == "".join(
        f"[{section}]\n"
        + "".join(f"{option} = {text}\n" for option, text in options.items())
        + "\n"
        for section, options in expected.items()
    )

    # And the pairs are the table's, which a load reads them by.
    pairs = {(attr, "options", option) for attr, option, _value in WRITTEN_OPTIONS} | {
        (attr, "window", option) for attr, option, _value in WRITTEN_WINDOW
    }
    assert pairs == {
        (attr, section, option) for attr, section, option, _kind in store.CONFIG_OPTIONS
    }


def test_each_option_is_written_from_the_attribute_the_table_names() -> None:
    """The golden test's bools cannot tell two options apart where both hold the same value.
    A value of the attribute's own name can, for each one at once."""
    named = {attr: f"<{attr}>" for attr, *_ in store.CONFIG_OPTIONS}

    written = written_by(named, version="<newest>")

    # What the window and the version decide is not `values`'.
    expected = {
        **named,
        "COLLAPSED_FOLDERS": "0,2:1",
        "COLLAPSED_FOLDER_IDS": "a1b2c3d4,e5f6a7b8",
        "LEFT_PANEL_WIDTH": "240",
        "VERSION": "<newest>",
    }
    assert {
        (attr, section, option): written[section][option]
        for attr, section, option, _kind in store.CONFIG_OPTIONS
    } == {
        (attr, section, option): expected[attr]
        for attr, section, option, _kind in store.CONFIG_OPTIONS
    }


@pytest.mark.parametrize(
    ("had", "key_problem", "written"),
    [
        pytest.param(0, False, True, id="no version in the file, a key"),
        pytest.param(0, True, False, id="no version in the file, no key"),
        pytest.param("1", False, True, id="a version in the file, a key"),
        pytest.param("1", True, True, id="a version in the file, no key"),
    ],
)
def test_the_version_is_left_out_only_for_a_file_without_one_while_there_is_no_key(
    had: object, key_problem: bool, written: bool
) -> None:
    options = written_by({**VALUES, "VERSION": had}, version="2", key_problem=key_problem)[
        "options"
    ]

    # The newest, never what the file had, and where it has always been: after the log path.
    assert options.get("version") == ("2" if written else None)
    assert list(options) == [
        option for _attr, option, _value in WRITTEN_OPTIONS if written or option != "version"
    ]


@pytest.mark.parametrize(
    ("maximized", "size"),
    [
        pytest.param(False, ("1024", "768"), id="as it is"),
        pytest.param(True, ("-1", "-1"), id="maximized"),
    ],
)
def test_a_maximized_window_is_saved_without_a_size(maximized: bool, size: tuple[str, str]) -> None:
    window = written_by(window=WINDOW._replace(maximized=maximized))["window"]

    assert (window["window-width"], window["window-height"]) == size
    # Nothing else of the window follows it.
    assert {
        option: text for option, text in window.items() if not option.startswith("window-")
    } == {
        option: str(value)
        for _attr, option, value in WRITTEN_WINDOW
        if not option.startswith("window-")
    }


def test_nothing_collapsed_is_written_as_empty_values() -> None:
    window = written_by(window=WINDOW._replace(rows=(), folders=()))["window"]

    assert (window["collapsed-folders"], window["collapsed-folder-ids"]) == ("", "")
    # One row has no comma to join it to.
    one = written_by(window=WINDOW._replace(rows=("3",), folders=("f00dbabe",)))["window"]
    assert (one["collapsed-folders"], one["collapsed-folder-ids"]) == ("3", "f00dbabe")


def test_what_is_written_reads_back_the_same() -> None:
    config, _kept = saved()

    read = store.read_options(configfile.read_config(text_of(config)).config, DEFAULTS, TITLE)

    assert (read.unread, read.settings) == ([], [])
    assert read.values == {attr: value for attr, _option, value in WRITTEN_OPTIONS + WRITTEN_WINDOW}
    # Each as its own kind, which `==` does not say of a bool that was written as 0 or 1.
    assert {attr: type(value) for attr, value in read.values.items()} == {
        attr: kind for attr, _section, _option, kind in store.CONFIG_OPTIONS
    }


def test_an_unread_text_is_put_back_until_its_setting_changes() -> None:
    lines = configfile.Unread("options", "paste-confirm-lines", "7 ; x", 5, "ValueError")
    bell = configfile.Unread("options", "bell-audible", "maybe", 1, "ValueError")
    held = {**VALUES, "PASTE_CONFIRM_LINES": 5, "BELL_AUDIBLE": 1}

    # Both settings hold what was used in place of the text: the text goes back over what the
    # save wrote, and the records stay for the save after.
    config, kept = saved(held, [lines, bell])
    assert config.get("options", "paste-confirm-lines") == "7 ; x"
    assert config.get("options", "bell-audible") == "maybe"
    assert kept == [lines, bell]

    # The bell was changed in Preferences: its value is the one to keep, and its record goes.
    config, kept = saved({**held, "BELL_AUDIBLE": 0}, kept)
    assert config.get("options", "paste-confirm-lines") == "7 ; x"
    assert config.get("options", "bell-audible") == "0"
    assert kept == [lines]

    # So is the other, and nothing is put back.
    config, kept = saved({**held, "BELL_AUDIBLE": 0, "PASTE_CONFIRM_LINES": 9}, kept)
    assert config.get("options", "paste-confirm-lines") == "9"
    assert kept == []

    # Set back to the default later it writes the default: the records are gone.
    config, kept = saved(held, kept)
    assert config.get("options", "paste-confirm-lines") == "5"
    assert config.get("options", "bell-audible") == "1"
    assert kept == []


@pytest.mark.parametrize("left", ["options", "window"])
def test_a_section_left_in_the_configuration_is_refused(left: str) -> None:
    """`configfile.unwritten` strips the sections a save writes. One it left is a section
    missing from `WRITTEN_SECTIONS`, and merging into it would hide that."""
    config = configparser.RawConfigParser()
    config.add_section(left)

    with pytest.raises(configparser.DuplicateSectionError, match=left):
        store.write_options(config, VALUES, WINDOW, [], title=TITLE, version="1", key_problem=False)


# -- the window as a load read it (#612) -------------------------------------------------------


def test_a_window_with_no_known_folders_leaves_the_folder_ids_out_and_an_empty_one_writes_them() -> (
    None
):
    """A file from before folder ids has only rows until the tree has been drawn once: written
    as empty ids, the next start would open every folder."""
    unknown = WINDOW._replace(folders=None)
    none_collapsed = WINDOW._replace(folders=[])

    assert "collapsed-folder-ids" not in written_by(window=unknown)["window"]
    assert written_by(window=none_collapsed)["window"]["collapsed-folder-ids"] == ""
    assert list(written_by(window=unknown)["window"]) == [
        "collapsed-folders",
        "left-panel-width",
        "window-width",
        "window-height",
        "show-panel",
        "show-toolbar",
    ]


def test_loaded_window_is_the_window_as_the_file_has_it() -> None:
    values = {
        **VALUES,
        "COLLAPSED_FOLDERS": "0,2:1",
        "COLLAPSED_FOLDER_IDS": "a1b2c3d4,e5f6a7b8",
        "LEFT_PANEL_WIDTH": 240,
        "WINDOW_WIDTH": -1,
        "WINDOW_HEIGHT": -1,
    }

    window = store.loaded_window(values)

    assert window == store.WindowState(
        rows=["0", "2:1"], folders=["a1b2c3d4", "e5f6a7b8"], panel_width=240, maximized=False
    )
    # Written back, what a load read is what the file held: a size of -1 stays -1.
    options = written_by(values, window)["window"]
    assert options["collapsed-folders"] == "0,2:1"
    assert options["collapsed-folder-ids"] == "a1b2c3d4,e5f6a7b8"
    assert (options["window-width"], options["window-height"]) == ("-1", "-1")


def test_loaded_window_of_a_file_from_before_folder_ids_has_no_folders() -> None:
    values = {**VALUES, "COLLAPSED_FOLDERS": "1", "COLLAPSED_FOLDER_IDS": None}

    window = store.loaded_window(values)

    assert (window.rows, window.folders) == (["1"], None)


@pytest.mark.parametrize("empty", ["", None])
def test_loaded_window_of_nothing_collapsed_has_no_rows(empty: str | None) -> None:
    values = {**VALUES, "COLLAPSED_FOLDERS": empty, "COLLAPSED_FOLDER_IDS": ""}

    window = store.loaded_window(values)

    assert list(window.rows) == []
    assert window.folders is not None
    assert list(window.folders) == []
    assert written_by(values, window)["window"]["collapsed-folders"] == ""


def test_loaded_window_keeps_the_size_a_file_has() -> None:
    values = {**VALUES, "WINDOW_WIDTH": 1280, "WINDOW_HEIGHT": 720}

    options = written_by(values, store.loaded_window(values))["window"]

    assert (options["window-width"], options["window-height"]) == ("1280", "720")

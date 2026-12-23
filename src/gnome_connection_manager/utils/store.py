"""gcm.conf's options, as plain data first and text second (#629).

So far this holds the options, `[options]` and `[window]`: what a load reads, `read_options`,
and what a save writes, `options_written` and `write_options`. A save's options are first
plain data, section by section and option by option, and only then text in a
`RawConfigParser`, so that what a save writes can be compared before it is written (the work
that follows, #612). Hosts, folders, shortcuts, snippets and import and export come into it in
the second part of #629.

`CONFIG_OPTIONS` is each option's place: the attribute of `conf` in app.py it fills, its
section and option, and the type it is read as. A load goes through it in its order. A save
writes the options in the order it always has, which is not the table's, so that no line of
gcm.conf moves; `tests/test_store.py` holds each where it is.

Pure of GTK and of configuration globals, as `configfile` is: the values and the window are
arguments, and nothing here shows a message. What could not be read comes back as data,
`OptionsRead.unread`, and its caller says so. So it is tested directly, with no `gi` stub.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, NamedTuple

from gnome_connection_manager.utils import configfile

if TYPE_CHECKING:
    import configparser
    from collections.abc import Mapping, Sequence

# Every option stored in gcm.conf: (conf attribute, section, option, type).
# Keep this in step with the `conf` defaults in app.py and with `options_written`.
CONFIG_OPTIONS: tuple[tuple[str, str, str, type], ...] = (
    ("WORD_SEPARATORS", "options", "word-separators", str),
    ("BUFFER_LINES", "options", "buffer-lines", int),
    ("CONFIRM_ON_EXIT", "options", "confirm-exit", bool),
    ("FONT_COLOR", "options", "font-color", str),
    ("BACK_COLOR", "options", "back-color", str),
    ("TRANSPARENCY", "options", "transparency", int),
    ("PASTE_ON_RIGHT_CLICK", "options", "paste-right-click", bool),
    ("CONFIRM_ON_CLOSE_TAB", "options", "confirm-close-tab", bool),
    ("CONFIRM_ON_CLOSE_TAB_MIDDLE", "options", "confirm-close-tab-middle", bool),
    ("CHECK_UPDATES", "options", "check-updates", bool),
    ("FONT", "options", "font", str),
    ("HIDE_DONATE", "options", "donate", bool),
    ("DISABLE_HOSTS_STRIPES", "options", "disable-hosts-stripes", bool),
    ("AUTO_COPY_SELECTION", "options", "auto-copy-selection", bool),
    ("BELL_MARK_TAB", "options", "bell-mark-tab", bool),
    ("BELL_NOTIFY", "options", "bell-notify", bool),
    ("BELL_AUDIBLE", "options", "bell-audible", bool),
    ("QUIET_MARK_SECONDS", "options", "quiet-mark-seconds", int),
    ("ENDED_MARK_TAB", "options", "ended-mark-tab", bool),
    ("RECONNECT_ATTEMPTS", "options", "reconnect-attempts", int),
    ("COPY_SCREEN_IF_NO_SELECTION", "options", "copy-screen-if-no-selection", bool),
    ("PASTE_STRIP_TRAILING_NEWLINE", "options", "paste-strip-trailing-newline", bool),
    ("PASTE_CONFIRM_LINES", "options", "paste-confirm-lines", int),
    ("PASTE_CONFIRM_BYTES", "options", "paste-confirm-bytes", int),
    ("LOG_PATH", "options", "log-path", str),
    ("LOG_LOCAL", "options", "log-local", bool),
    ("STARTUP_LOCAL", "options", "startup-local", bool),
    ("VERSION", "options", "version", str),
    ("AUTO_CLOSE_TAB", "options", "auto-close-tab", int),
    ("CYCLE_TABS", "options", "cycle-tabs", bool),
    ("TERM", "options", "term", str),
    ("UPDATE_TITLE", "options", "update-title", bool),
    ("SHOW_STATUS_BAR", "options", "status-bar", bool),
    ("TAB_TITLE_FROM_TERMINAL", "options", "tab-title-from-terminal", bool),
    ("TAB_NAME", "options", "tab-name", str),
    ("PREFIX_KEYS", "options", "prefix-keys", str),
    ("EDITOR_COMMAND", "options", "editor-command", str),
    ("OSC52_ENABLED", "options", "osc52-clipboard", bool),
    ("RAW_SESSION_LOG", "options", "raw-session-log", bool),
    ("APP_TITLE", "options", "app-title", str),
    ("RDP_CLIENT", "options", "rdp-client", str),
    ("COLLAPSED_FOLDERS", "window", "collapsed-folders", str),
    ("COLLAPSED_FOLDER_IDS", "window", "collapsed-folder-ids", str),
    ("LEFT_PANEL_WIDTH", "window", "left-panel-width", int),
    ("WINDOW_WIDTH", "window", "window-width", int),
    ("WINDOW_HEIGHT", "window", "window-height", int),
    ("SHOW_PANEL", "window", "show-panel", bool),
    ("SHOW_TOOLBAR", "window", "show-toolbar", bool),
)


class OptionsRead(NamedTuple):
    """What a load found among the options, each value under the name of its `conf` attribute."""

    values: dict[str, object]  # APP_TITLE is the file's, or the title where that is empty
    unread: list[configfile.Unread]  # every one that could not be read, in the table's order
    settings: list[configfile.Unread]  # those of [options] among them: a save keeps their text


class WindowState(NamedTuple):
    """What the window is now, which a save writes to [window] in place of what a load read.

    The caller reads it from the widgets: no `conf` attribute follows the rows the server tree
    has collapsed or the width of its panel as they change.
    """

    rows: Sequence[str]  # the collapsed rows, each as the tree's own path
    folders: Sequence[str]  # the ids of the collapsed folders
    panel_width: int
    maximized: bool  # saved as no size, -1, which the next start opens maximized


def read_options(
    config: configparser.RawConfigParser, defaults: Mapping[str, object], title: str
) -> OptionsRead:
    """Read each option of the table from `config`, degrading to its default rather than
    aborting its neighbours.

    Options are read individually so that a single absent or malformed entry cannot discard
    every setting after it, which would then be written back over the user's file on the next
    save. The malformed entry itself comes back as a `configfile.Unread` beside the default,
    so the save can keep it too (#173).

    `defaults` holds the value to use for each attribute of the table, and `title` stands in
    for an `app-title` that is empty.
    """
    values: dict[str, object] = {}
    unread: list[configfile.Unread] = []
    settings: list[configfile.Unread] = []
    for attr, section, option, kind in CONFIG_OPTIONS:
        value, problem = configfile.read_option(config, section, option, kind, defaults[attr])
        values[attr] = value
        if problem is not None:
            unread.append(problem)
            # Only [options] holds settings someone chose. [window] is GCM's own record of
            # the window, and a save writes what the window is now.
            if section == "options":
                settings.append(problem)
    values["APP_TITLE"] = values["APP_TITLE"] or title
    return OptionsRead(values, unread, settings)


def options_written(
    values: Mapping[str, object],
    window: WindowState,
    *,
    title: str,
    version: str,
    key_problem: bool,
) -> dict[str, dict[str, str]]:
    """Every option a save writes, as {section: {option: text}}, in the order it writes them.

    This is plain data: `write_options` puts it into a configuration, and until then it can
    be compared with what the file holds (#612). The order is not the table's but the one the
    options have always been written in, so that no line of gcm.conf moves. Each value is
    written as `str` makes it, as configparser's own `write` does, so `True`, `1` and `"1"`
    read back as before.

    `values` holds a value for each attribute of the table, as `read_options` gives them. Three
    of [window]'s are not read from it: the collapsed rows and folders and the width of the
    panel are `window`'s, as what `values` holds is what a load read, and the widgets have
    changed since. A maximized window is written with the size -1, which the next start reads
    as no size, and opens the window maximized. `title` is what an empty `app-title` is
    written as. `version` is the text written for `version`, the newest, never
    `values["VERSION"]`, which is what the file had (#601). `key_problem` is whether the key
    file gave no key (#599).
    """
    options: dict[str, object] = {
        "word-separators": values["WORD_SEPARATORS"],
        "buffer-lines": values["BUFFER_LINES"],
        "startup-local": values["STARTUP_LOCAL"],
        "log-local": values["LOG_LOCAL"],
        "confirm-exit": values["CONFIRM_ON_EXIT"],
        "font-color": values["FONT_COLOR"],
        "back-color": values["BACK_COLOR"],
        "term": values["TERM"],
        "transparency": values["TRANSPARENCY"],
        "paste-right-click": values["PASTE_ON_RIGHT_CLICK"],
        "confirm-close-tab": values["CONFIRM_ON_CLOSE_TAB"],
        "confirm-close-tab-middle": values["CONFIRM_ON_CLOSE_TAB_MIDDLE"],
        "check-updates": values["CHECK_UPDATES"],
        "font": values["FONT"],
        "donate": values["HIDE_DONATE"],
        "disable-hosts-stripes": values["DISABLE_HOSTS_STRIPES"],
        "auto-copy-selection": values["AUTO_COPY_SELECTION"],
        "bell-mark-tab": values["BELL_MARK_TAB"],
        "bell-notify": values["BELL_NOTIFY"],
        "bell-audible": values["BELL_AUDIBLE"],
        "quiet-mark-seconds": values["QUIET_MARK_SECONDS"],
        "ended-mark-tab": values["ENDED_MARK_TAB"],
        "reconnect-attempts": values["RECONNECT_ATTEMPTS"],
        "copy-screen-if-no-selection": values["COPY_SCREEN_IF_NO_SELECTION"],
        "paste-strip-trailing-newline": values["PASTE_STRIP_TRAILING_NEWLINE"],
        "paste-confirm-lines": values["PASTE_CONFIRM_LINES"],
        "paste-confirm-bytes": values["PASTE_CONFIRM_BYTES"],
        "log-path": values["LOG_PATH"],
    }
    # A file from before `version` keeps none while there is no key: each of its passwords
    # is written as it was read, XOR, and a `version` would have the next start read it as
    # AES (#599).
    if values["VERSION"] != 0 or not key_problem:
        options["version"] = version
    options |= {
        "auto-close-tab": values["AUTO_CLOSE_TAB"],
        "cycle-tabs": values["CYCLE_TABS"],
        "update-title": values["UPDATE_TITLE"],
        "status-bar": values["SHOW_STATUS_BAR"],
        "tab-title-from-terminal": values["TAB_TITLE_FROM_TERMINAL"],
        "tab-name": values["TAB_NAME"],
        "prefix-keys": values["PREFIX_KEYS"],
        "editor-command": values["EDITOR_COMMAND"],
        "osc52-clipboard": values["OSC52_ENABLED"],
        "raw-session-log": values["RAW_SESSION_LOG"],
        "app-title": values["APP_TITLE"] or title,
        "rdp-client": values["RDP_CLIENT"],
    }
    in_window: dict[str, object] = {
        "collapsed-folders": ",".join(window.rows),
        "collapsed-folder-ids": ",".join(window.folders),
        "left-panel-width": window.panel_width,
        "window-width": -1 if window.maximized else values["WINDOW_WIDTH"],
        "window-height": -1 if window.maximized else values["WINDOW_HEIGHT"],
        "show-panel": values["SHOW_PANEL"],
        "show-toolbar": values["SHOW_TOOLBAR"],
    }
    return {
        "options": {option: str(value) for option, value in options.items()},
        "window": {option: str(value) for option, value in in_window.items()},
    }


def write_options(
    config: configparser.RawConfigParser,
    values: Mapping[str, object],
    window: WindowState,
    unread: list[configfile.Unread],
    *,
    title: str,
    version: str,
    key_problem: bool,
) -> list[configfile.Unread]:
    """Write `options_written`'s options into `config`, and return the unread ones put back.

    `add_section` is the plain one, so a section left in `config` raises rather than being
    written into twice: `configfile.unwritten` strips the sections a save writes, and one it
    leaves is a section missing from `WRITTEN_SECTIONS`. `unread` is `OptionsRead.settings`
    from the load, or what the save before this one returned.
    """
    for section, texts in options_written(
        values, window, title=title, version=version, key_problem=key_problem
    ).items():
        config.add_section(section)
        for option, text in texts.items():
            config.set(section, option, text)
    # A value that could not be read stays as written while its setting still holds
    # the default used in its place, rather than the default replacing it (#173).
    current = {(section, option): values[attr] for attr, section, option, _kind in CONFIG_OPTIONS}
    return configfile.put_back_unread(config, unread, current)

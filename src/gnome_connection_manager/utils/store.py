"""gcm.conf, what a load reads from it and what a save writes to it, as plain data first and
text second (#629).

The store holds the options, `[options]` and `[window]`; the commands' keys and the snippets
that have one, `[shortcuts]` and `[snippet ...]`; and the hosts with the folders they are
filed under, `[host ...]` and `[folder ...]`. A load takes the file as `configfile` read it
and gives back what it found: `read_options`, `read_shortcuts` and `read_hosts`. A save is
first plain data, section by section and option by option: `options_written` for the options,
`records_written` for the rest, as `Records`. Only then is it text in a `RawConfigParser`,
`write_options` and `write_records`, so that what a save writes can be compared before it is
written, which `utils/merge.py` does (#612). An export of the hosts is the same under a password of
its own: `export_config` makes it from `server_records`, with a `[gcm]` section first that holds
the password backwards, encrypted with it. `open_export` checks the password of a file somebody
chose against that section, and `read_export` reads the rest.

`CONFIG_OPTIONS` is each option's place: the attribute of `conf` in app.py it fills, its
section and option, and the type it is read as. A load goes through it in its order. A save
writes the options in the order it always has, which is not the table's, so that no line of
gcm.conf moves; `tests/test_store.py` holds each where it is.

Pure of GTK and of configuration globals, as `configfile` is: the values and the window are
arguments, and nothing here shows a message or writes a log line. What could not be read comes
back as data, `OptionsRead.unread` and `HostsRead.sections`, and its caller says so. The
encryption of a password is an argument too, `encrypt`, which the caller gives the key to. So
it is tested directly, with no `gi` stub.
"""

from __future__ import annotations

import configparser
import re
from typing import TYPE_CHECKING, NamedTuple, cast

from gnome_connection_manager.utils import configfile, crypto
from gnome_connection_manager.utils import snippets as snippetlib
from gnome_connection_manager.utils.folders import FOLDER_OPTIONS, FolderTree, number, path_in
from gnome_connection_manager.utils.folders import SECTION_PREFIX as FOLDER_PREFIX
from gnome_connection_manager.utils.hosts import HostUtils, host_record, host_section, kept_pass
from gnome_connection_manager.utils.shortcuts import bound_key, parse_custom_keys
from gnome_connection_manager.utils.snippets import SNIPPET_OPTIONS

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
    from pathlib import Path

    from gnome_connection_manager.utils.folders import Folder
    from gnome_connection_manager.utils.hosts import Host
    from gnome_connection_manager.utils.snippets import Snippet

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
    has collapsed or the width of its panel as they change. Where a load has not yet drawn
    the tree, `loaded_window` gives it as the load read it instead (#612).
    """

    rows: Sequence[str]  # the collapsed rows, each as the tree's own path
    # The ids of the collapsed folders, or None where nothing knows them yet: a file from
    # before folder ids has only `rows` until the tree has been drawn once, and
    # `collapsed-folder-ids` is then left out, never written as empty, which the next start
    # would read as every folder open.
    folders: Sequence[str] | None
    panel_width: int
    maximized: bool  # saved as no size, -1, which the next start opens maximized


class Shortcuts(NamedTuple):
    """What a load found of the keys: what each key sends, and the commands with none."""

    # By key. A command is the very list the caller gave for it, never a copy: the rest of
    # GCM reads `command[0]` and tells it from a snippet by `isinstance(x, list)`.
    bound: dict[str, list[str] | Snippet]
    unbound: set[str]  # the commands whose line has nothing after the `=`
    snippets: list[Snippet]  # the whole library, a snippet with no key too
    keys: dict[str, bytes]  # [keys]: what each key feeds the terminal, bar those refused


class HostSection(NamedTuple):
    """A `[host ...]` section a load went through, and whether it could be read."""

    name: str
    options: int  # how many it holds, [DEFAULT]'s included, as the trace line of a refusal counts
    unread: configfile.UnreadHost | None  # why it was refused, None where it was read


class HostsRead(NamedTuple):
    """What a load found of the hosts and the folders they are filed under.

    The counts say what was repaired, and not which hosts: a `Host` carries the stored
    password, and CodeQL taints every attribute read off one, naming included, so the caller
    that logs them has only numbers.
    """

    groups: dict[str, list[Host]]  # by the folder's path, as `sync_folders` files them
    folders: FolderTree
    sections: list[HostSection]  # every `[host ...]`, in the file's order
    unread: list[configfile.UnreadHost]  # those among them that were refused, in that order
    stored: dict[str, str]  # each host's `pass` text as the file had it, by the id it has now
    reassigned: int  # hosts given a new id for repeating one
    unread_texts: int  # hosts whose stored `pass` text could not be read
    fixes: int  # problems repaired in the folder tree
    renamed: list[
        tuple[Host, str]
    ]  # hosts renamed for repeating a name in their folder, and the name each had


class Records(NamedTuple):
    """What a save writes of the folders, hosts, shortcuts and snippets, as plain data.

    Each record is `{option: text}`, in the order its section is written, and keyed by what
    names it. Nothing is encrypted yet: `hosts` holds the plain passwords, and `kept` the
    texts that are written as they are, in place of an encryption. A host has no `group` and
    no `commands-json` here, as they follow from the rest and `write_servers` makes them. So
    two saves can be compared before either is text (#612).
    """

    folders: dict[str, dict[str, str]]  # by folder id, as `FolderTree.records` gives them
    hosts: dict[str, dict[str, str]]  # as `host_record` gives them, `pass` the plain password
    kept: dict[str, str]  # the `pass` texts written as they are, by the host's key in `hosts`
    # {command: key}, "" for no key, in the order written. A snippet with a key stands in it as
    # `snippet <id>`, marking where its `shortcutN` and `commandN` pair is written, as no
    # command's name has a space.
    shortcuts: dict[str, str]
    snippets: dict[str, dict[str, str]]  # by snippet id, as `snippets.records` gives them


class State(NamedTuple):
    """Everything a save writes, as plain data: what two GCMs' files are compared by (#612).

    `options` is `{"options": {...}, "window": {...}}`, each option as the text it is written
    as, the unread ones that are put back included (`state_written`). `records` holds the
    passwords plain, and the texts written as they are in `Records.kept`. `read_state` gives
    the same shape for a file as it is, so that a save and a file can be compared option by
    option, which `utils/merge.py` does.
    """

    options: dict[str, dict[str, str]]
    records: Records


# Options a GCM wrote once and gave up on purpose, which a load still reads to carry over to
# what replaced them, as {kind of section: {option, ...}}, the kind being `options`, `window`,
# `shortcuts`, `folder` or `snippet`. A save must not write one back as an option it does not
# know (#668): `merge.carried_options` leaves these out. Empty: every name that any commit
# passed to `cp.set` for `[options]`, `[window]` or `[shortcuts]` is in the table or is a command
# today, bar `font-size`, which only a test wrote (#522). `tests/test_merge.py` holds each name
# put here to be one a load reads.
RETIRED: dict[str, frozenset[str]] = {}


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


def bind_snippet_keys(bound: dict[str, list[str] | Snippet], library: Iterable[Snippet]) -> None:
    """Put each snippet with a key into `bound`, a shortcuts table, under its key (#240).

    After the built-in commands, so that a snippet keeps a key one of them also has, as
    the custom command it replaced did.
    """
    for snippet in library:
        if snippet.key:
            bound[snippet.key] = snippet


def read_shortcuts(
    config: configparser.RawConfigParser,
    commands: Iterable[tuple[str, list[str], str]],
    reserved: Collection[str],
) -> Shortcuts:
    """Read what each key sends, from `[shortcuts]`, the snippets and `[keys]`.

    `commands` is each command with the list that names it and its default key, in the order
    their keys are written. A command is bound to the key gcm.conf gives it, else to its
    default. A line with nothing after the `=` gives it no key: it goes in `Shortcuts.unbound`
    instead, for `Shortcuts.bound`, keyed by the key, could not hold two such commands (#419).
    `reserved` is the accelerators GCM registers on the window itself, which a `[keys]` entry
    may not take, as it would never reach the terminal.
    """
    bound: dict[str, list[str] | Snippet] = {}
    unbound: set[str] = set()
    for command, name, default in commands:
        try:
            value: str | None = config.get("shortcuts", command)
        except (configparser.NoSectionError, configparser.NoOptionError):
            value = None
        key = bound_key(value, default)
        if key:
            bound[key] = name
        else:
            unbound.add(command)
    # Custom commands are snippets now, taken from [shortcuts] once (#240).
    library = snippetlib.load(config)
    library += snippetlib.migrate(config, library)
    snippetlib.drop_repeated_keys(library)
    bind_snippet_keys(bound, library)
    try:
        entries = dict(config.items("keys"))
    except configparser.NoSectionError:
        entries = {}  # pragma: no mutate -- parse_custom_keys reads None as no entries
    return Shortcuts(
        bound, unbound, library, parse_custom_keys(entries, set(bound) | set(reserved))
    )


def sync_folders(
    groups: dict[str, list[Host]], folders: FolderTree
) -> dict[str, list[Folder | Host]]:
    """Bind every host to a folder record, rebuild `groups` from the result, and return
    each folder's children in the order the tree draws them.

    Every edit to the host list -- the dialog, delete, duplicate, import, a drag --
    changes `groups` or a folder record and then calls updateTree, so doing this there
    keeps those callers simple. A folder whose last host has gone stays: folders are
    records now, not a side effect of some host's path. Positions are renumbered here
    too, so a host that left a folder leaves no gap and one that arrived without a
    position gets one -- see `number` for when a folder keeps positions at all.

    `groups` is changed in place, as the rest of GCM holds that very dictionary.
    """
    hosts = [host for group_hosts in groups.values() for host in group_hosts]
    folders.bind(hosts)
    groups.clear()
    for host in hosts:
        groups.setdefault(host.group, []).append(host)
    contents = folders.contents(hosts)
    for order in contents.values():
        number(order)
    return contents


def refile_ambiguous_hosts(groups: Mapping[str, list[Host]], ambiguous: Collection[str]) -> None:
    """Forget a folder id that named two folder records in the file (#161).

    The id cannot say which record a host meant, but the `group` path saved beside it
    can: with the id cleared, FolderTree.bind files the host by that path instead.
    """
    for hosts in groups.values():
        for host in hosts:
            if host.folder in ambiguous:
                host.folder = ""


class HostSections(NamedTuple):
    """What the loop over a file's `[host ...]` sections found (#612)."""

    hosts: list[Host]  # those that could be read, in the file's order
    texts: list[str]  # the `pass` text of each, as the file has it
    sections: list[HostSection]  # every section, in the file's order
    unread: list[configfile.UnreadHost]  # those that were refused, in that order


def read_host_sections(
    config: configparser.RawConfigParser, *, passphrase: str, also: str | None, legacy: bool
) -> HostSections:
    """Read each `[host ...]` section of `config`, as `read_hosts` and `read_state` both do.

    A section that cannot be read comes back as a `HostSection` with its `UnreadHost`, as the
    file has it, and the others go on. Nothing is repaired here: no id is made unique.
    """
    hosts: list[Host] = []
    texts: list[str] = []
    unread: list[configfile.UnreadHost] = []
    sections: list[HostSection] = []
    for section in config.sections():
        if not section.startswith(configfile.HOST_PREFIX):
            continue
        options = len(config.options(section))
        try:
            host = HostUtils.load_host_from_ini(
                config, section, passphrase, legacy=legacy, also=also
            )
            hosts.append(host)
            texts.append(config.get(section, "pass"))
            sections.append(HostSection(section, options, None))
        except (configparser.Error, ValueError, AttributeError) as error:
            # Only the error's class is kept, as its message may quote a value, a password
            # among them (#511, #513).
            refused = configfile.UnreadHost(
                section,
                {k: v for k, v in config.items(section) if k not in config.defaults()},
                type(error).__name__,
                getattr(error, "option", ""),
            )
            unread.append(refused)
            sections.append(HostSection(section, options, refused))
    return HostSections(hosts, texts, sections, unread)


def read_hosts(
    reading: configfile.Reading, *, passphrase: str, also: str | None, legacy: bool
) -> HostsRead:
    """Read every `[host ...]` section, file the hosts under their folders and repair what a
    hand merge leaves behind, which reads without loss.

    A section that cannot be read comes back as a `HostSection` with its `UnreadHost`, as the
    file has it, and the others go on: a save puts it back (#499). `passphrase` reads each
    host's password, and `also` is a second one tried where it does not (#599), as
    `HostUtils.load_host_from_ini` takes them. `legacy` is whether the file predates the v2
    format of a password, which for gcm.conf is `conf.VERSION == 0`.

    In this order, each step after the one before it: the repeated ids are told apart in the
    order of `groups`, and the hosts' `pass` texts are kept by the id each has then; hosts
    left with an unreadable one are counted; the folder ids that named two records are
    forgotten, the folder tree read and repaired, and the hosts filed in it; and last the
    names that repeat within a folder are told apart, in the file's order.
    """
    config = reading.config
    read, texts, sections, unread = read_host_sections(
        config, passphrase=passphrase, also=also, legacy=legacy
    )
    groups: dict[str, list[Host]] = {}
    for host in read:
        groups.setdefault(host.group, []).append(host)

    # Only now is the whole list known, so only now can a repeated id be seen. A
    # record with no id of its own already has one by this point -- Host mints it.
    reassigned = HostUtils.ensure_unique_ids(h for hs in groups.values() for h in hs)
    # By the id each host has now, once the repeated ones are told apart.
    stored = {host.id: text for host, text in zip(read, texts, strict=True)}

    unread_texts = sum(1 for filed in groups.values() for host in filed if host.unread_pass)

    refile_ambiguous_hosts(groups, reading.ambiguous_folders)
    # A config written before ADR-0002 has no folder sections: the tree starts empty
    # and sync_folders builds it from the hosts' group paths.
    folders, fixes = FolderTree.load(config)
    sync_folders(groups, folders)
    # Once every host is filed, so that the hosts of two folders repair merged are
    # compared together, and in the file's order, whose first keeps its name: `groups`
    # is keyed by the group read, which bind can overrule with the folder id (#351).
    renamed = HostUtils.ensure_unique_names(read)
    return HostsRead(
        groups,
        folders,
        sections,
        unread,
        stored,
        len(reassigned),
        unread_texts,
        len(fixes),
        renamed,
    )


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
    in_window: dict[str, object] = {"collapsed-folders": ",".join(window.rows)}
    if window.folders is not None:
        in_window["collapsed-folder-ids"] = ",".join(window.folders)
    in_window |= {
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


def server_records(
    groups: Mapping[str, Iterable[Host]],
    folders: FolderTree,
    *,
    stored: Mapping[str, str] | None = None,
    keep_unread: bool = True,
) -> Records:
    """The folders and the hosts as a save writes them, as data (#629): the folders as
    `FolderTree.records` gives them and each host as `host_record`, in the order of `groups`.

    A host is keyed by its id. Two hosts of one id are both kept, as writing both into a
    configuration lost neither: the second takes the key `configfile.free_name` finds, and its
    `id` option is what it was. Where a host's `pass` is a text written as it is and not the
    encryption of its password, `hosts.kept_pass` says which, and `Records.kept` holds it.

    `stored`, where given, is each host's `pass` text by its id. It is given while the key file
    gives no key, so that no password is encrypted under a key it does not hold: each host's
    `pass` line is then what the file had, or empty for a host with none, and a password typed
    in this session is not saved (#599). `keep_unread` False is an export's: it holds no text
    it could not read.
    """
    host_records: dict[str, dict[str, str]] = {}
    kept: dict[str, str] = {}
    taken: set[str] = set()
    for filed in groups.values():
        for host in filed:
            key = configfile.free_name(host.id, taken)
            taken.add(key)
            host_records[key] = host_record(host)
            text = kept_pass(
                host,
                keep_unread=keep_unread,
                stored=None if stored is None else stored.get(host.id, host.unread_pass),
            )
            if text is not None:
                kept[key] = text
    return Records(folders.records(), host_records, kept, {}, {})


def records_written(
    groups: Mapping[str, Iterable[Host]],
    folders: FolderTree,
    shortcuts: Mapping[str, list[str] | Snippet],
    unbound: Iterable[str],
    snippets: Iterable[Snippet],
    *,
    stored: Mapping[str, str] | None = None,
) -> Records:
    """Everything a save writes but the options, as data: `server_records`, and with it the
    `[shortcuts]` and the snippets (#629).

    `shortcuts` is the table of keys as `read_shortcuts` gives it, `unbound` the commands with
    no key, and `snippets` the library. Two snippets of one id raise `DuplicateSectionError`,
    as writing both did.
    """
    written: dict[str, str] = {}
    for key, bound in shortcuts.items():
        if isinstance(bound, list):
            written[bound[0]] = key
        else:
            # A snippet with a key, written as the custom command it was as well, for an older
            # GCM to read. migrate() knows the copy by its key (#240).
            written[snippetlib.SECTION_PREFIX + bound.id] = key
    # A command without a key as `<command> =`, which a load reads as no key, where no line at
    # all is its default (#419).
    for command in sorted(unbound):
        written.setdefault(command, "")
    return server_records(groups, folders, stored=stored)._replace(
        shortcuts=written, snippets=snippetlib.records(snippets)
    )


def shortcut_options(
    shortcuts: Mapping[str, str], snippets: Mapping[str, Mapping[str, str]]
) -> dict[str, str]:
    """The options of `[shortcuts]` as a save writes them, in order, from `Records.shortcuts`.

    A command is `<command> = <key>`. A snippet with a key, which `Records.shortcuts` marks as
    `snippet <id>`, is the pair an older GCM reads as a custom command: `shortcutN` with the key
    the entry has, and `commandN` with the text of the snippet's record in `snippets`, numbered
    from 1 in that order. The key is the entry's, not the snippet's record's, which joins a key
    written on two lines.
    """
    options: dict[str, str] = {}
    pair = 1
    for command, key in shortcuts.items():
        if command.startswith(snippetlib.SECTION_PREFIX):
            snippet = snippets[command[len(snippetlib.SECTION_PREFIX) :]]
            options[f"shortcut{pair}"] = key
            options[f"command{pair}"] = snippetlib.legacy_encode(snippetlib.decode(snippet["text"]))
            pair += 1
        else:
            options[command] = key
    return options


def write_servers(
    config: configparser.RawConfigParser, records: Records, encrypt: Callable[[str], str]
) -> None:
    """Write the folders and the hosts of `records` into `config`: `[folder <id>]` for each
    folder, then `[host N]` for each host from 1.

    The `group` of a host is the path of its folder in `records.folders`, as `path_for` gives
    it, so that no host is written with a group that disagrees with its folder. Its `pass` is
    the text in `records.kept` where there is one, and else `encrypt` of its password, which
    is asked once for each host that needs it, in order. `add_section` is the plain one, so a
    section left in `config` raises rather than being written into twice.
    """
    for folder_id, options in records.folders.items():
        section = FOLDER_PREFIX + folder_id
        config.add_section(section)
        for option, text in options.items():
            config.set(section, option, text)
    for host_number, (key, record) in enumerate(records.hosts.items(), 1):
        section = f"{configfile.HOST_PREFIX}{host_number}"
        config.add_section(section)
        stored = records.kept[key] if key in records.kept else encrypt(record["pass"])
        group = path_in(records.folders, record["folder"])
        for option, text in host_section(record, group=group, stored=stored).items():
            config.set(section, option, text)


def write_records(
    config: configparser.RawConfigParser,
    records: Records,
    unread: list[configfile.UnreadHost],
    encrypt: Callable[[str], str],
) -> None:
    """Write everything of `records` into `config`, in the order of a save: the folders and
    the hosts (`write_servers`), the hosts gcm.conf has that GCM could not read, `[shortcuts]`,
    and `[snippet <id>]` for each snippet.

    `unread` is `HostsRead.unread` from the load, kept as they are (#499): a save renumbers
    the hosts, so each goes after them, under the next free number. `add_section` is the plain
    one here too.
    """
    write_servers(config, records, encrypt)
    configfile.put_back_hosts(config, unread, len(records.hosts) + 1)
    config.add_section("shortcuts")
    for option, text in shortcut_options(records.shortcuts, records.snippets).items():
        # A command without a key comes last, and only one that no line has yet gets one: a
        # `[DEFAULT]` section naming the command gives `[shortcuts]` that option already, as
        # `has_option` counts it, and the line is left out as it always was (#419).
        if text == "" and config.has_option("shortcuts", option):
            continue
        config.set("shortcuts", option, text)
    for snippet_id, options in records.snippets.items():
        section = snippetlib.SECTION_PREFIX + snippet_id
        config.add_section(section)
        for option, text in options.items():
            config.set(section, option, text)


class OpenedExport(NamedTuple):
    """An export file that its password opens: the file as `configfile` read it, the password
    that opened it, and the one thing its `[gcm]` section says of it.

    Never logged or printed as a whole: `password` is in it."""

    reading: configfile.Reading
    # What opened the file, which the hosts' passwords are read with: the password given, or
    # with the line end an older GCM's prompt kept (#670), as the export was made with it.
    password: str
    legacy: bool  # its `[gcm]` text is XOR's, as only an export from before AES has (#601)


class ExportRead(NamedTuple):
    """What an export holds of the hosts and the folders, read and not yet taken over (#629).

    The hosts are not filed in the folders, and a name that repeats in a folder is not told
    apart: the import does both as it draws the tree, the names after the filing (#351), where
    `HostsRead` has both done. The count says what was repaired in the folders and not which
    folder, as `HostsRead`'s counts do.
    """

    groups: dict[str, list[Host]]  # by the `group` each host has in the file, as it is there
    folders: FolderTree  # read from the file, and repaired
    hosts: list[Host]  # in the file's order, which a repeated name is told apart in
    fixes: int  # problems repaired in the folder tree


def open_export(path: Path, password: str) -> OpenedExport:
    """Read the export at `path` and check `password` against its `[gcm]` section (#629).

    That section holds the password backwards, encrypted with it, in the format of the GCM that
    wrote the export, so reading it tells a wrong password from a right one and says which
    format the export is in. Raises `crypto.DecryptionError` where `password` is not the
    export's. A file that is no export raises another error: `configfile.UnreadableError`
    where it cannot be read, and a `configparser.Error` where it has no `[gcm]` section, or
    that section has no `gcm` option. The caller tells the first from the rest.

    An older GCM's prompt kept the line end that a pasted password brought, and an export made
    with it holds that in its password (#670). Where `password` does not read the file, it is
    tried once more with a line feed added: the prompt got a pasted CR LF as a line feed. It is
    no way round a wrong password: that is one more text and no other, and a wrong password
    stays wrong. `OpenedExport.password` is the one that opened the file, for `read_export` to
    read the hosts' passwords by.
    """
    reading = configfile.load(path)
    check = reading.config.get("gcm", "gcm")
    # By the export's own text: conf.VERSION is of the gcm.conf GCM started from, and says
    # nothing of this file (#601).
    try:
        legacy = crypto.export_is_legacy(password, check)
    except crypto.DecryptionError:
        password += "\n"
        legacy = crypto.export_is_legacy(password, check)
    return OpenedExport(reading, password, legacy)


def read_export(reading: configfile.Reading, password: str, *, legacy: bool) -> ExportRead:
    """Read every `[host ...]` section of an export and its folder tree (#629).

    `password` is the export's, as `OpenedExport.password` has it, which is not always the one
    typed (#670), and `legacy` what `open_export` found: `load_host_from_export` reads each
    host's password by them. A host that cannot be read refuses the whole file, its
    error passing through, where a load of gcm.conf puts the section aside and goes on
    (`read_hosts`): the import replaces the list, and has nowhere to keep it. A folder id that
    named two records is forgotten, as in a load, so that those hosts are filed by their path.

    A file merged by hand can repeat an id, and the repeats are told apart here, in the order
    of `groups`: the first keeps it. Nothing here files the hosts in the folders, or renames one
    that repeats a name in its folder, as `read_hosts` does: the import does both as it draws
    the tree (#351).
    """
    config = reading.config
    groups: dict[str, list[Host]] = {}
    read: list[Host] = []
    for section in config.sections():
        if not section.startswith(configfile.HOST_PREFIX):
            continue
        host = HostUtils.load_host_from_export(config, section, password, legacy=legacy)

        if host.group not in groups:
            groups[host.group] = []

        groups[host.group].append(host)
        read.append(host)
    refile_ambiguous_hosts(groups, reading.ambiguous_folders)
    folders, fixes = FolderTree.load(config)
    # The import replaces the whole list, so these ids only need to be unique
    # among themselves. Host mints one for any record that predates ADR-0001, so
    # what is left is an exported file hand-edited or merged into a repeat.
    HostUtils.ensure_unique_ids(h for hs in groups.values() for h in hs)
    return ExportRead(groups, folders, read, len(fixes))


def export_config(
    groups: dict[str, list[Host]],
    folders: FolderTree,
    password: str,
    encrypt: Callable[[str, str], str],
) -> configparser.RawConfigParser:
    """An export of `groups` and `folders` as a configuration, for the caller to write (#629):
    `[gcm]`, then `[folder <id>]` for each folder and `[host N]` for each host from 1.

    `[gcm]` holds `password` backwards, encrypted with it, which is what `open_export` checks.
    `encrypt(passphrase, text)` is asked for that first, and then for each host's password, in
    the order of `groups`, under `password`. A host whose stored password could not be read has
    none written: its text is not encrypted with `password`, and the export holds no text it
    could not read (`server_records` with `keep_unread` False).

    The hosts are filed in the folders first, by `sync_folders`, once the check is made, so each
    is written with the path of its folder. That changes `groups` and `folders` in place, as the
    rest of GCM holds those very objects.
    """
    config = configparser.RawConfigParser()
    config.add_section("gcm")
    config.set("gcm", "gcm", encrypt(password, password[::-1]))
    sync_folders(groups, folders)
    write_servers(
        config,
        server_records(groups, folders, keep_unread=False),
        lambda plain: encrypt(password, plain),
    )
    return config


# -- a save and a file, as the same data (#612) ---------------------------------------------

# A command of a custom command's, which a save writes beside each snippet that has a key, for
# an older GCM to read: `shortcutN` and `commandN`, never a command's name.
PAIR_OPTION = re.compile(r"(?:shortcut|command)[0-9]+")


def loaded_window(values: Mapping[str, object]) -> WindowState:
    """The window as a load read it, from `values` as `read_options` gives them (#612).

    For the save a load makes of what it made up, and for what a load would have saved, which
    a later save is compared with: neither may take the window from the widgets, as `loadConfig`
    runs before the tree is drawn, the window is maximized or sized, and the panel is set to its
    width. The collapsed rows and folders, the panel's width and the size are the file's, so a
    file with the size -1 keeps it, and the window is not maximized. A file from before folder
    ids has no `COLLAPSED_FOLDER_IDS`, and `WindowState.folders` is None then.
    """
    rows = values["COLLAPSED_FOLDERS"]
    ids = values["COLLAPSED_FOLDER_IDS"]
    return WindowState(
        rows=str(rows).split(",") if rows else [],
        folders=None if ids is None else (str(ids).split(",") if ids else []),
        panel_width=cast("int", values["LEFT_PANEL_WIDTH"]),
        maximized=False,
    )


def state_written(
    values: Mapping[str, object],
    window: WindowState,
    *,
    title: str,
    version: str,
    key_problem: bool,
    unread: list[configfile.Unread],
    groups: Mapping[str, Iterable[Host]],
    folders: FolderTree,
    shortcuts: Mapping[str, list[str] | Snippet],
    unbound: Iterable[str],
    snippets: Iterable[Snippet],
    stored: Mapping[str, str] | None = None,
) -> tuple[State, list[configfile.Unread]]:
    """What a save writes, as a `State`: `options_written` with the text of each unread option
    that `put_back_unread` puts back put in as data, and `records_written` (#612).

    The arguments are those of the two, and of `write_options`' `unread`. The list is the
    unread options still held, as `write_options` returns them. The data is the same as what
    `write_options` and `write_records` put into a configuration, so `write_state` writes it.
    """
    options = options_written(values, window, title=title, version=version, key_problem=key_problem)
    # As `write_options` has `put_back_unread` do it, a value that could not be read stays as
    # written while its setting still holds the default used in its place (#173).
    current = {(section, option): values[attr] for attr, section, option, _kind in CONFIG_OPTIONS}
    held: list[configfile.Unread] = []
    for record in unread:
        if current.get((record.section, record.option)) == record.used:
            options[record.section][record.option] = record.text
            held.append(record)
    records = records_written(groups, folders, shortcuts, unbound, snippets, stored=stored)
    return State(options, records), held


def write_state(
    config: configparser.RawConfigParser,
    state: State,
    unread_hosts: list[configfile.UnreadHost],
    encrypt: Callable[[str], str],
) -> None:
    """Write `state` into `config`: its options, then everything of `write_records` (#612).

    `unread_hosts` are the `[host N]` sections gcm.conf has that GCM could not read, which go
    after the hosts, as `write_records` has them go. The text is what `write_options` and
    `write_records` have always written, option by option. `add_section` is the plain one, so a
    section left in `config` raises rather than being written into twice.
    """
    for section, texts in state.options.items():
        config.add_section(section)
        for option, text in texts.items():
            config.set(section, option, text)
    write_records(config, state.records, unread_hosts, encrypt)


def own_options(config: configparser.RawConfigParser, section: str) -> dict[str, str]:
    """The options `section` of `config` sets itself, in the file's order, as text.

    `config.items` also gives what a section only inherits from `[DEFAULT]`, which a save
    would write into the section as if it had set it. An option the section sets to what
    `[DEFAULT]` holds is not told from that, and is left out, as a host's `unknown_options` are.
    """
    defaults = config.defaults()
    return {option: text for option, text in config.items(section) if defaults.get(option) != text}


def read_options_as_text(config: configparser.RawConfigParser) -> dict[str, dict[str, str]]:
    """`[options]` and `[window]` as they are: every option each sets, the unknown ones too."""
    return {
        section: own_options(config, section) if config.has_section(section) else {}
        for section in ("options", "window")
    }


def with_unknown_options(
    config: configparser.RawConfigParser,
    prefix: str,
    records: dict[str, dict[str, str]],
    known: Collection[str],
) -> None:
    """Add to each record of `records` the options its section sets that are not in `known`,
    as text: those a newer GCM may have written, which this one keeps (#668). `prefix` is the
    kind of section, and the id of a record is what follows it, stripped as the readers strip it.
    """
    for section in config.sections():
        record = records.get(section[len(prefix) :].strip()) if section.startswith(prefix) else None
        if record is None:
            continue
        for option, text in own_options(config, section).items():
            if option not in known:
                record[option] = text


def shortcuts_as_written(
    config: configparser.RawConfigParser, snippet_records: Mapping[str, Mapping[str, str]]
) -> dict[str, str]:
    """`[shortcuts]` of `config` as `Records.shortcuts` holds it, in the file's order: each
    option but the pairs of custom commands, and for each `shortcutN` the marker of the snippet
    that has its key, which a save writes it for, standing where that pair does. A snippet with
    a key whose pair the file lacks has its marker last. Two snippets of one key are told apart
    by their order, and a pair no snippet has is a command of an older GCM, which a load
    migrates and a save never writes (`snippets.migrate`).
    """
    unplaced = {
        snippet_id: record["key"]
        for snippet_id, record in snippet_records.items()
        if record.get("key")
    }
    found: dict[str, str] = {}
    own = own_options(config, "shortcuts") if config.has_section("shortcuts") else {}
    for option, text in own.items():
        if option.startswith("shortcut") and PAIR_OPTION.fullmatch(option):
            snippet_id = next((i for i, key in unplaced.items() if key == text), None)
            if snippet_id is not None:
                found[snippetlib.SECTION_PREFIX + snippet_id] = unplaced.pop(snippet_id)
        elif not PAIR_OPTION.fullmatch(option):
            found[option] = text
    for snippet_id, key in unplaced.items():
        found[snippetlib.SECTION_PREFIX + snippet_id] = key
    return found


def read_state(
    config: configparser.RawConfigParser,
    *,
    passphrase: str,
    also: str | None,
    legacy: bool,
    keyless: bool = False,
) -> tuple[State, list[configfile.UnreadHost]]:
    """A gcm.conf as it is, in the shape a save writes it: a `State`, and the host sections
    that `HostUtils.load_host_from_ini` refuses (#612).

    Nothing is repaired and no value is changed: no `ensure_unique_ids`, `sync_folders`,
    `ensure_unique_names` or `FolderTree.repair`, so what two GCMs wrote can be compared as
    they wrote it. Each record is made by the load's own readers, never read as raw options,
    as a raw `commands` is escaped twice and a folder with no `parent` would raise in
    `path_in`: a host by `HostUtils.load_host_from_ini`, `host_record` and `kept_pass`, a
    folder by `FolderTree.read`, a snippet by `snippets.load`. The key of a host is
    `configfile.free_name` of its id, as `server_records` has it. An option these do not know
    is added to its record as text: those of a folder or a snippet that are not in
    `FOLDER_OPTIONS` or `SNIPPET_OPTIONS`. `[options]` and `[window]` hold every option they set
    (`own_options`), the unknown ones too, and `[shortcuts]` what it sets bar the
    `shortcutN`/`commandN` pairs, which `snippets.load` reads. A host whose `folder` is empty
    or none of the file's keeps its `group`, as an option of its record, which `host_section`
    writes as it is.

    `passphrase`, `also` and `legacy` read the passwords, as for `read_hosts`: each file by
    its own `version`. `keyless` is that GCM has no key to encrypt with, `key_problem`: every
    host's `pass` is then a text written as it is, `Records.kept` holding the file's, as a
    save that has no key writes them.
    """
    tree = FolderTree.read(config)
    folder_records = tree.records()
    with_unknown_options(config, FOLDER_PREFIX, folder_records, FOLDER_OPTIONS)

    snippet_records = snippetlib.records(snippetlib.load(config))
    with_unknown_options(config, snippetlib.SECTION_PREFIX, snippet_records, SNIPPET_OPTIONS)

    shortcuts = shortcuts_as_written(config, snippet_records)

    read = read_host_sections(config, passphrase=passphrase, also=also, legacy=legacy)
    hosts: dict[str, dict[str, str]] = {}
    kept: dict[str, str] = {}
    taken: set[str] = set()
    for host, text in zip(read.hosts, read.texts, strict=True):
        key = configfile.free_name(host.id, taken)
        taken.add(key)
        record = host_record(host)
        if host.group and host.folder not in tree.folders:
            record["group"] = host.group
        hosts[key] = record
        stored = kept_pass(host, stored=text if keyless else None)
        if stored is not None:
            kept[key] = stored

    records = Records(folder_records, hosts, kept, shortcuts, snippet_records)
    return State(read_options_as_text(config), records), read.unread


def made_up(ours0: State, reading: configfile.Reading) -> bool:
    """Whether a load gave what it read something the file does not hold (#612).

    True where some id of a host, a folder or a snippet in `ours0` is not in the file `reading`
    parsed, as a host without an `id` is given one, a folder that a host's `group` named is made,
    a snippet made of a custom command is, and so is the second of two snippets whose sections
    differ only by a space, whose id is the first's (#702): those ids are random, so two GCMs
    started from one such file would make up different ones. Also true where
    `reading.kept_apart` is not 0: a repeated folder or snippet section was given a random id
    while the file was parsed.
    """
    if reading.kept_apart:
        return True
    config = reading.config

    def ids_of(prefix: str) -> set[str]:
        return {
            section[len(prefix) :].strip()
            for section in config.sections()
            if section.startswith(prefix)
        }

    host_ids = {
        config.get(section, "id", fallback="")
        for section in config.sections()
        if section.startswith(configfile.HOST_PREFIX)
    }
    records = ours0.records
    return (
        not {record["id"] for record in records.hosts.values()} <= host_ids
        or not records.folders.keys() <= ids_of(FOLDER_PREFIX)
        or not records.snippets.keys() <= ids_of(snippetlib.SECTION_PREFIX)
    )

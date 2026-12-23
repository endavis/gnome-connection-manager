"""The stored-host model and its INI serialization.

`Host` is the record behind one entry in the tree: connection details, tunnels, terminal
overrides, colors and command sequences. `HostUtils` reads and writes it to the
`configparser` object backing gcm.conf.

Pure by design, so it is tested directly rather than through the `gi` stub in
tests/conftest.py (#138). Two things stayed in app.py to make that possible, and both
are now arguments rather than hidden defaults: the passphrase, which `get_password()`
derives from a module global, and whether a stored value predates the v2 format, which
for gcm.conf is `conf.VERSION`. An export says it for itself, by its own texts, and
`load_host_from_export` reads a host out of one (#601).

Keep `Host.clone`, `host_record`, `load_host_from_ini`, `host_from_dialog` and the `Whost`
dialogs in step: adding an attribute means touching all five. Import and export go through
`host_record` and `load_host_from_ini`, so they follow. A connection type's own settings touch
none of them: all five carry `type_settings`, which holds each under the type's prefix (#228).
So do the options of a host's section that this GCM does not know, such as one a newer GCM
wrote: all five carry `unknown_options`, which `HOST_OPTIONS` tells from the host's own (#635).

The host dialog's OK is data first too (#630). `Whost` only reads its widgets, into
`DialogValues`, and shows what `host_from_dialog` gives back: the new `Host`, or the first
thing wrong with the values. What a host is made of, what an edit carries over from the host it
edits, and what is refused are decided here, so that each is tested without GTK.

A save is data first and text second (#629). `host_record` gives what people set as the
options a host's section holds, `kept_pass` says whether its `pass` text is written as it is,
and `host_section` makes what follows from them: the `group`, the `pass` text itself, and
`commands` in the form an older GCM reads, with `commands-json` beside it where that is
not the same text. `HostUtils.save_host_to_ini` puts the three into a configuration.

Every record carries an `id` (ADR-0001). It is the one attribute not derived from what the
user typed: identity used to be the `(group, name)` pair plus a section number that is
renumbered on every write, so nothing outside a record could refer to a host and still be
right after a rename.
"""

from __future__ import annotations

import configparser
import contextlib
import json
import secrets
from dataclasses import dataclass
from typing import TYPE_CHECKING

from gnome_connection_manager.utils import connections, crypto
from gnome_connection_manager.utils.folders import parse_position
from gnome_connection_manager.utils.shortcuts import format_prefix_keys, parse_prefix_keys

if TYPE_CHECKING:
    from collections.abc import Mapping

HOST_ID_BYTES = 4


def legacy_commands(text):
    """A host's commands as `commands` has always held them: each new line as `\\n`.

    A carriage return is written as one too. It ends a line when they are sent anyway, as
    `afterlogin.command_groups` splits them with `splitlines`. Written as it is, it ended its
    line in the file, which is read with universal newlines: measured, `uptime\\rwho` left
    gcm.conf unreadable, and `uptime\\rname = evil` set the host's name (#243).
    """
    return text.replace("\r\n", "\n").replace("\r", "\n").replace("\n", "\\n")


def read_legacy_commands(value):
    """A `commands` value as GCM has always read it, and so sent it. A backslash and an
    n in the text come back as a new line: the value cannot say which it held (#243).
    An older format still separated the lines with NULs."""
    return value.replace("\x00", "\n").replace("\\n", "\n")


def read_commands(stored, exact):
    """A host's commands from its `commands` value and its `commands-json` one (#243).

    The exact text is taken only while it still says what `commands` does. Measured with the
    save GCM had before #243, an older GCM rewrites `commands` unchanged and drops the
    other. But a hand edit can change `commands` alone, and then that is what the host sends.
    """
    if exact is not None:
        try:
            text = json.loads(exact)
        except ValueError:
            # Not "", which passes the check below only for a blank `commands`, and
            # configparser strips that to "", which reads as "" either way (#337).
            text = None  # pragma: no mutate
        if isinstance(text, str) and legacy_commands(text).strip() == stored.strip():
            return text
    return read_legacy_commands(stored)


def new_host_id():
    """Mint a host id: eight random hex characters.

    Random rather than sequential because GCM imports. `on_importar_servidores1_activate`
    replaces the whole host list from an exported config whose ids were minted in another
    install, so a counter would hand out values that are already in use here. Eight hex
    characters do not collide in practice across a config holding tens to hundreds of
    entries, and `ensure_unique_ids` catches it when they do (ADR-0001).
    """
    return secrets.token_hex(HOST_ID_BYTES)


def copy_name(name, taken):
    """The name Duplicate Host gives a copy of `name`: `<name> (copy)`, with ` (copy)`
    added again while the folder, whose names are `taken`, already has it (#351).

    It used to compare the name with each host in the folder once, in order, so after a
    copy was deleted, a later copy could be given a name the folder had.
    """
    copy = f"{name} (copy)"
    while copy in taken:
        copy = f"{copy} (copy)"
    return copy


# int(Vte.EraseBinding.AUTO), measured as 0 against VTE 2.91. Held as a plain int so
# this module needs no gi import; tests/test_hosts.py asserts it still matches the real
# enum, which is the check that catches the value drifting.
ERASE_BINDING_AUTO = 0

# Every option of a host's own: those `load_host_from_ini` reads and a save writes, which
# `host_record` and `host_section` make (#629), bar a connection type's settings, which have
# a dot (#228). One of neither is an option this GCM does not know, such as one a newer GCM
# wrote, and `Host.unknown_options` keeps it (#635). A new option of the host's goes in here,
# and two rules follow:
# - Left out, a load keeps it as an unknown one too, and a save then writes the text it read
#   over whatever was set since.
# - One that restates another is checked against it on load, as `read_commands` checks
#   `commands-json`. A GCM that does not know it keeps it as it is through an edit of the
#   other, and the two can part.
HOST_OPTIONS = frozenset(
    {
        "group",
        "name",
        "description",
        "host",
        "user",
        "pass",
        "private_key",
        "port",
        "tunnel",
        "type",
        "commands",
        "commands-json",
        "keepalive",
        "font-color",
        "back-color",
        "x11",
        "agent",
        "compression",
        "compression-level",
        "extra_params",
        "log",
        "backspace-key",
        "delete-key",
        "term",
        "commands-enabled",
        "id",
        "folder",
        "position",
        "before-command",
        "after-command",
        "tab-name",
        "prefix-keys",
        "tab-color",
    }
)


def is_type_setting(option):
    """Whether an option in a host's section is a connection type's own setting, saved as
    `<type>.<key>`. No other option of a host's holds a dot."""
    return "." in option


class Host:
    def __init__(self, *args):
        # Before the try: its bare except leaves every attribute after the failure
        # unset, and an id is the one attribute no consumer should have to test for.
        self.id = ""
        self.folder = ""
        self.position: int | None = None
        # The settings of a connection type's own, by the option name each is saved
        # under, as text (#228). Not an argument: `host_from_dialog`, a read and a clone set it.
        self.type_settings: dict[str, str] = {}
        # The options of the host's section that this GCM does not know and that have no dot,
        # such as one a newer GCM wrote, as the file has them (#635): kept as they are by an
        # edit, a copy, a save and an export. See HOST_OPTIONS. Not an argument either.
        self.unknown_options: dict[str, str] = {}
        # Commands run on this computer before connecting and after disconnecting (#238),
        # empty for none. Not arguments either, for the same reason.
        self.before_command = ""
        self.after_command = ""
        # What the host's tabs are called in place of Preferences' Tab name (#349), with
        # the same placeholders, and empty for that. Not an argument either.
        self.tab_name = ""
        # Prefix keys of the host's own, which add to Preferences' (#452): the key after one
        # goes to the console's program. Comma-separated, as utils/shortcuts.py reads them,
        # and empty for none. Not an argument either.
        self.prefix_keys = ""
        # The colour of the host's tabs in place of its folder's (#350), as written, and
        # empty for that; see utils/tabcolors.py. Not an argument either.
        self.tab_color = ""
        # The host's `pass` text as gcm.conf has it, where it could not be read, and empty
        # where it was (#598). `password` is "" then, so the host connects as one without. A
        # save writes the text back until a password is typed. Not an argument either.
        self.unread_pass = ""  # nosec B105  # empty: a new record has no unread text
        try:
            self.i = 0
            self.group = self.get_arg(args, None)
            self.name = self.get_arg(args, None)
            self.description = self.get_arg(args, None)
            self.host = self.get_arg(args, None)
            self.user = self.get_arg(args, None)
            self.password = self.get_arg(args, None)
            self.private_key = self.get_arg(args, None)
            self.port = self.get_arg(args, 22)
            self.tunnel = self.get_arg(args, "").split(",")
            self.type = self.get_arg(args, "ssh")
            self.commands = self.get_arg(args, None)
            self.keep_alive = self.get_arg(args, 0)
            self.font_color = self.get_arg(args, "")
            self.back_color = self.get_arg(args, "")
            self.x11 = self.get_arg(args, False)
            self.agent = self.get_arg(args, False)
            self.compression = self.get_arg(args, False)
            self.compressionLevel = self.get_arg(args, "")
            self.extra_params = self.get_arg(args, "")
            self.log = self.get_arg(args, False)
            self.backspace_key = self.get_arg(args, ERASE_BINDING_AUTO)
            self.delete_key = self.get_arg(args, ERASE_BINDING_AUTO)
            self.term = self.get_arg(args, "")
            # Positionally last before `id`: every caller passes the arguments
            # positionally, so a new attribute goes on the end. Defaults False so a Host
            # built with no commands is not described as running them.
            self.commands_enabled = self.get_arg(args, False)
            # After commands_enabled, for the same reason. Absent or empty means the
            # record predates ADR-0001 and is minted one below, which is the whole of the
            # migration: a config gets ids by being read, with no version bump.
            self.id = self.get_arg(args, "")
            # The id of the folder this host is filed under (ADR-0002); `group` is the
            # path derived from it. Empty until FolderTree.bind resolves `group`.
            self.folder = self.get_arg(args, "")
            # Last. Where it sits among that folder's children, or None for name order.
            self.position = self.get_arg(args, None)
        except (IndexError, ValueError, AttributeError):
            pass
        if not self.id:
            self.id = new_host_id()

    def get_arg(self, args, default):
        arg = args[self.i] if len(args) > self.i else default
        self.i += 1
        return arg

    def __repr__(self):
        return f"group=[{self.group}],\t name=[{self.name}],\t host=[{self.host}],\t type=[{self.type}]"

    def tunnel_as_string(self):
        return ",".join(self.tunnel)

    def clone(self):
        """A copy of this record as a separate entry.

        The id is deliberately not carried: a clone is a second host, and two entries
        sharing an id is the thing `ensure_unique_ids` exists to undo. The folder is: the
        copy is filed beside the original. The position is not, since two siblings cannot
        hold one place; a duplicate in the tree is placed by the caller. The settings of
        its type are, and the options this GCM does not know, each in a mapping of the
        copy's own.
        """
        copy = Host(
            self.group,
            self.name,
            self.description,
            self.host,
            self.user,
            self.password,
            self.private_key,
            self.port,
            self.tunnel_as_string(),
            self.type,
            self.commands,
            self.keep_alive,
            self.font_color,
            self.back_color,
            self.x11,
            self.agent,
            self.compression,
            self.compressionLevel,
            self.extra_params,
            self.log,
            self.backspace_key,
            self.delete_key,
            self.term,
            self.commands_enabled,
            "",
            self.folder,
        )
        copy.type_settings = dict(self.type_settings)
        copy.unknown_options = dict(self.unknown_options)
        copy.before_command = self.before_command
        copy.after_command = self.after_command
        copy.tab_name = self.tab_name
        copy.prefix_keys = self.prefix_keys
        copy.tab_color = self.tab_color
        copy.unread_pass = self.unread_pass
        return copy


def typed_password(text: str) -> str:
    """The password as it was typed (#634) into a field that holds `text`, which OK saves and
    the box that keeps an unreadable one goes by, and which the prompts that ask for one take
    their answer by: an export's, an import's and a VNC desktop's (#670).

    Spaces at its ends are the password's own, and so are spaces alone: the login is given
    them as they are. Only a line end at either end is left out: a pasted line brings its
    own into the field, and Enter typed there adds none, measured with GTK 3.24.52.
    """
    return text.strip("\r\n")


@dataclass(frozen=True)
class DialogValues:
    """What the host dialog's widgets hold when OK is pressed, as they hold it (#630): no text
    is stripped and nothing is checked, which `host_from_dialog` does.

    There is a field for each attribute of a host that a widget shows, and none has a default,
    so that a field added here is given wherever a `DialogValues` is made. An attribute the
    dialog does not show is not here: `EditedHost` carries it over from the host being edited.

    `type` is the one chosen, a blank one settled as ssh, since the dialog must know it to read
    that type's page, whose settings are `type_values`, by key. A type this GCM does not know
    is the host's own, as its box shows it until another is chosen (#669). A colour is "" where
    its box says the host has none of its own. `tunnels` is each row of Port forwarding as its
    text, in the order of the rows. `keep_unread_pass` is whether the box that keeps a password
    GCM could not read is ticked, and False for a host that has none (#598).
    """

    group: str
    name: str
    description: str
    host: str
    type: str
    type_values: dict[str, str | bool]
    user: str
    password: str
    keep_unread_pass: bool
    private_key: str
    port: str
    tunnels: tuple[str, ...]
    commands: str
    commands_enabled: bool
    keep_alive: str
    font_color: str
    back_color: str
    x11: bool
    agent: bool
    compression: bool
    compression_level: str
    extra_params: str
    log: bool
    backspace_key: int
    delete_key: int
    term: str
    before_command: str
    after_command: str
    tab_name: str
    tab_color: str
    prefix_keys: str


@dataclass(frozen=True)
class EditedHost:
    """What `host_from_dialog` keeps of the host the dialog edits (#630).

    OK makes a new `Host` and does not change the old one, so whatever no widget shows is lost
    unless it is carried over from here, as `DialogValues` carries what one does: the id, which
    an edit keeps or it would look like a new host (ADR-0001); the place among the folder's
    hosts, kept while the host stays in the folder `group` names; the host's type and the
    settings it kept, which `connections.edited_settings` replaces in part; the options this
    GCM does not know (#635); and the text of a password that could not be read (#598), kept
    while `DialogValues.keep_unread_pass` says so.

    The two mappings are the dialog's own copies, made as it was filled: the host made takes
    copies of its own, and these are not changed.
    """

    id: str
    group: str
    position: int | None
    type: str
    type_settings: Mapping[str, str]
    unknown_options: Mapping[str, str]
    unread_pass: str


def host_from_dialog(
    values: DialogValues, programs: connections.Programs, edited: EditedHost | None
) -> Host | str:
    """The host the dialog's OK makes of `values`, or what is wrong with them (#630).

    A message comes back as its msgid, marked with N_ as a connection type's `invalid` marks
    its own, which the dialog translates and shows. Only the first is told, and in this order:
    a blank group, name or address, then the connection type's own settings, then the port.

    A host of a type this GCM does not know (`connections.is_known`), such as one a newer GCM
    wrote, is asked only for a group and a name, as what it needs cannot be told here: its
    address and port are kept as they are, and so are its port forwards, whose page is hidden
    as a Telnet host's is. It is opened as Telnet, but its type and its settings stay (#669).

    `programs` says what the host would open in, and so which of its settings are greyed.
    `edited` is the host being edited, or None for a new one, which has an id of its own, no
    place among its folder's hosts yet, and only the settings its type's page holds.
    """
    group = values.group.strip()
    name = values.name.strip()
    address = values.host.strip()
    kind = connections.named(values.type)
    # `named` gives Telnet for a type it does not know, and Telnet's checks are not those of the
    # type the host is: a newer GCM's may need no address, or a port that is not a number.
    known = connections.is_known(values.type)
    needs_address = known and kind.remote and not kind.runs_without_address
    if group == "" or name == "" or (address == "" and needs_address):
        return connections.N_("Fields group, name and host are required")
    # A greyed setting is checked as if it held its default: only a hand edit gives it
    # a value this refuses, and greyed, it could not be corrected here (#285).
    ignored = kind.ignores(programs)
    problem = kind.invalid(
        {
            setting.key: setting.default
            if setting.key in ignored
            else values.type_values[setting.key]
            for setting in kind.settings
        }
    )
    if problem:
        return problem
    port = values.port.strip()
    # isdecimal, not isdigit: a superscript such as "²" is a digit that `int` refuses (#708).
    if known and not (port.isdecimal() and 1 <= int(port) <= 65535):
        return connections.N_("Invalid port")

    host = Host(
        group,
        name,
        values.description.strip(),
        address,
        values.user.strip(),
        typed_password(values.password),
        values.private_key.strip(),
        port,
        # Only SSH has port forwarding: the page is hidden for the others, and whatever it held
        # is not saved with them. A type this GCM does not know keeps it, as it keeps its port:
        # its page is hidden too, and what it held would be lost without a word (#669). In the
        # order of the rows (#708).
        ",".join(values.tunnels) if kind.ssh_options or not known else "",
        values.type,
        values.commands.strip(),
        values.keep_alive.strip(),
        values.font_color,
        values.back_color,
        values.x11,
        values.agent,
        values.compression,
        values.compression_level.strip(),
        values.extra_params,
        values.log,
        values.backspace_key,
        values.delete_key,
        values.term,
        values.commands_enabled,
        "" if edited is None else edited.id,
    )
    host.before_command = values.before_command.strip()
    host.after_command = values.after_command.strip() if kind.opens_tab else ""
    host.tab_name = values.tab_name.strip() if kind.opens_tab else ""
    # Saved whatever the type, as `term` is: a hidden page keeps what it holds (#277).
    host.prefix_keys = format_prefix_keys(parse_prefix_keys(values.prefix_keys))
    host.tab_color = values.tab_color if kind.opens_tab else ""
    if edited is None:
        host.type_settings = kind.stored_settings(values.type_values)
    else:
        # The chosen type's page replaces the settings of that type and of the type the host
        # had, and no others (#635): another type's page is hidden, and whatever it held is not
        # saved with this host, as Port forwarding is not for a type without it. What the
        # dialog does not show stays, as `edited_settings` says, whatever the type.
        host.type_settings = connections.edited_settings(
            edited.type_settings, connections.named(edited.type), kind, values.type_values
        )
        host.unknown_options = dict(edited.unknown_options)
        if values.keep_unread_pass:
            host.unread_pass = edited.unread_pass
        if group == edited.group:
            # Only while it stays in the same folder: a position means nothing elsewhere.
            host.position = edited.position
    return host


class NotAWholeNumber(ValueError):  # noqa: N818  # named for what is wrong, as the log and tests show it
    """An option that holds a whole number holds something else (#522).

    Carries the option's name and never the value: ``int()``'s own message quotes it.
    """

    def __init__(self, option: str) -> None:
        super().__init__(option)
        self.option = option


def whole_number(cp, section, option, default):
    """An option read as a whole number, or `default` when the file has none.

    Raises `NotAWholeNumber` from None, so that no traceback prints the value `int()` quoted (#522).
    """
    value = HostUtils.get_val(cp, section, option, default)
    try:
        return int(value)
    except ValueError:
        raise NotAWholeNumber(option) from None


def host_record(host: Host) -> dict[str, str]:
    """What people set on `host`, as the options its section holds, in the order a save writes
    them (#629): plain data, which `host_section` makes the section of and `save_host_to_ini`
    puts into a configuration.

    It holds neither `group`, which follows from the host's folder, nor `commands-json`, which
    follows from `commands`: `host_section` adds both. `pass` is the host's password as it is,
    which a save encrypts unless `kept_pass` gives its text, and `commands` is its text as it
    was typed. Those two are not made into text here: a hand-built host holds None for both,
    and a save has always failed on it (docs/PROBING.md), where `str()` would write the word
    None. Every other value is the text `RawConfigParser.write` makes of it, so `True` and
    `1` are written as they were.
    """
    record = {
        "name": str(host.name),
        "description": str(host.description),
        "host": str(host.host),
        "user": str(host.user),
        "pass": host.password,
        "private_key": str(host.private_key),
        "port": str(host.port),
        "tunnel": host.tunnel_as_string(),
        "type": str(host.type),
        "commands": host.commands,
        "keepalive": str(host.keep_alive),
        "font-color": str(host.font_color),
        "back-color": str(host.back_color),
        "x11": str(host.x11),
        "agent": str(host.agent),
        "compression": str(host.compression),
        "compression-level": str(host.compressionLevel),
        "extra_params": str(host.extra_params),
        "log": str(host.log),
        "backspace-key": str(host.backspace_key),
        "delete-key": str(host.delete_key),
        "term": str(host.term),
        "commands-enabled": str(host.commands_enabled),
        "id": str(host.id),
        "folder": str(host.folder),
    }
    if host.position is not None:
        record["position"] = str(host.position)
    for option, value in host.type_settings.items():
        record[option] = str(value)
    # Only when set, as a position is: a host without them carries no empty options.
    if host.before_command:
        record["before-command"] = str(host.before_command)
    if host.after_command:
        record["after-command"] = str(host.after_command)
    # Measured with v2.1.1, an older GCM reads a file holding it, names the host's tabs
    # by name, and leaves it out when it saves, with the host's other options as they
    # were, bar the password, which every save encrypts afresh (#349).
    if host.tab_name:
        record["tab-name"] = str(host.tab_name)
    # Only when set, like tab-name (#452); an older GCM ignores it, not measured.
    if host.prefix_keys:
        record["prefix-keys"] = str(host.prefix_keys)
    # v2.1.1 drops this the same way, measured (#350).
    if host.tab_color:
        record["tab-color"] = str(host.tab_color)
    # Last, as the file had them: none of these is an option this GCM writes above (#635).
    for option, value in host.unknown_options.items():
        record[option] = str(value)
    return record


def kept_pass(host: Host, *, keep_unread: bool = True, stored: str | None = None) -> str | None:
    """The `pass` text a save writes as it is, or None where it encrypts the host's password.

    A password that could not be read is written back as the file had it, until one is typed
    (#598). An export asks for `keep_unread` False, of `store.server_records`, and gets none:
    its passwords are encrypted with its own, and this text is not. `stored`, where given, is
    the `pass` line as it is, for a save while GCM has no key to encrypt with: the host's
    password is not used then (#599). The text may be empty, which is no reason to encrypt.
    """
    if stored is not None:
        return stored
    if host.unread_pass and not host.password:
        return host.unread_pass if keep_unread else ""
    return None


def host_section(record: Mapping[str, str], *, group: str, stored: str) -> dict[str, str]:
    """A host's section as a save writes it, made of its `record`: the options in the order of
    `host_record`, with what follows from them put in (#629).

    `group` comes first, then each option of `record`. `stored` is the `pass` text to write,
    which the caller has from `kept_pass` or has encrypted. `commands` is written in the form an
    older GCM reads, with `commands-json` after it where that form is not the same text.
    """
    section = {"group": group}
    for option, value in record.items():
        if option == "pass":
            section[option] = stored
        elif option == "commands":
            # As an older GCM reads them. Where that form would not read back as they are, a
            # backslash and an n or a carriage return coming back as a new line, or a space
            # stripped from an end, they are written exactly as well, for a GCM that knows to
            # read that first (#243). Under a name with no dot, as an option with one is a
            # connection type's setting.
            commands: str = legacy_commands(value)
            section[option] = commands
            if read_legacy_commands(commands.strip()) != value:
                section["commands-json"] = json.dumps(value, ensure_ascii=False)
        else:
            section[option] = value
    return section


class HostUtils:
    @staticmethod
    def get_val(cp, section, name, default):
        try:
            return (
                cp.get(section, name)
                if not isinstance(default, bool)
                else cp.getboolean(section, name)
            )
        except (configparser.NoSectionError, configparser.NoOptionError, ValueError):
            return default

    @staticmethod
    def load_host_from_ini(cp, section, pwd, *, legacy=False, also: str | None = None):
        """Read one host. `pwd` and `legacy` are the caller's to supply.

        They used to be defaulted here from `get_password()` and `conf.VERSION`, both of
        which live in app.py -- the two couplings that kept this out of utils/ (#138).
        `conf.VERSION` speaks for gcm.conf, whose hosts these are: an export's are read by
        `load_host_from_export`.

        `also` is a second passphrase, tried where `pwd` does not read the password: for one
        stored while GCM had no key file (#599). It reads AES only, never XOR, whose reading
        nothing checks.
        """
        group = cp.get(section, "group")
        name = cp.get(section, "name")
        host = cp.get(section, "host")
        user = cp.get(section, "user")
        stored = cp.get(section, "pass")
        # A text that cannot be read is kept as it is, and the host has no password meanwhile
        # (#598).
        unread = ""
        try:
            password = crypto.decrypt(pwd, stored, legacy=legacy)
        except crypto.DecryptionError:
            password, unread = "", stored
            if also is not None:
                with contextlib.suppress(crypto.DecryptionError):
                    password, unread = crypto.decrypt(also, stored), ""
        description = HostUtils.get_val(cp, section, "description", "")
        private_key = HostUtils.get_val(cp, section, "private_key", "")
        port = HostUtils.get_val(cp, section, "port", "22")
        tunnel = HostUtils.get_val(cp, section, "tunnel", "")
        ctype = HostUtils.get_val(cp, section, "type", "ssh")
        commands = read_commands(
            HostUtils.get_val(cp, section, "commands", ""),
            cp.get(section, "commands-json", fallback=None),
        )
        keepalive = HostUtils.get_val(cp, section, "keepalive", "")
        fcolor = HostUtils.get_val(cp, section, "font-color", "")
        bcolor = HostUtils.get_val(cp, section, "back-color", "")
        x11 = HostUtils.get_val(cp, section, "x11", False)
        agent = HostUtils.get_val(cp, section, "agent", False)
        compression = HostUtils.get_val(cp, section, "compression", False)
        compressionLevel = HostUtils.get_val(cp, section, "compression-level", "")
        extra_params = HostUtils.get_val(cp, section, "extra_params", "")
        log = HostUtils.get_val(cp, section, "log", False)
        backspace_key = whole_number(cp, section, "backspace-key", ERASE_BINDING_AUTO)
        delete_key = whole_number(cp, section, "delete-key", ERASE_BINDING_AUTO)
        term = HostUtils.get_val(cp, section, "term", "")
        # Written since #151. Before it the text was the flag -- the dialog cleared
        # `commands` when the box was unticked -- so an entry with no key predates the
        # split and its stored commands were being run.
        commands_enabled = HostUtils.get_val(cp, section, "commands-enabled", commands != "")
        # Absent before ADR-0001. Host() mints one when this is empty, so reading an old
        # config is the migration; the value lands in the file at the next write.
        host_id = HostUtils.get_val(cp, section, "id", "")
        # Absent before ADR-0002; FolderTree.bind resolves `group` for it instead.
        folder = HostUtils.get_val(cp, section, "folder", "")
        # Written only for a host in a folder the user has arranged.
        position = parse_position(cp.get(section, "position", fallback=None))
        h = Host(
            group,
            name,
            description,
            host,
            user,
            password,
            private_key,
            port,
            tunnel,
            ctype,
            commands,
            keepalive,
            fcolor,
            bcolor,
            x11,
            agent,
            compression,
            compressionLevel,
            extra_params,
            log,
            backspace_key,
            delete_key,
            term,
            commands_enabled,
            host_id,
            folder,
            position,
        )
        # Every type's, not only the host's own type's: a setting of a type this GCM does
        # not know, written by a newer one, survives being read and saved again here.
        h.type_settings = {
            option: value for option, value in cp.items(section) if is_type_setting(option)
        }
        # Every other option, which this GCM does not know, as the file has it (#635). Bar one
        # the host only inherits from [DEFAULT], which a save would write into the host's own
        # section, as if the host had set it. One the section sets to something else is its own.
        h.unknown_options = {
            option: value
            for option, value in cp.items(section)
            if option not in HOST_OPTIONS
            and not is_type_setting(option)
            and cp.defaults().get(option) != value
        }
        h.before_command = HostUtils.get_val(cp, section, "before-command", "")
        h.after_command = HostUtils.get_val(cp, section, "after-command", "")
        h.tab_name = HostUtils.get_val(cp, section, "tab-name", "")
        h.prefix_keys = HostUtils.get_val(cp, section, "prefix-keys", "")
        h.tab_color = HostUtils.get_val(cp, section, "tab-color", "")
        h.unread_pass = unread
        return h

    @staticmethod
    def load_host_from_export(
        cp: configparser.RawConfigParser, section: str, pwd: str, *, legacy: bool
    ) -> Host:
        """Read one host out of an export. `pwd` is the export's password, and `legacy` what
        its own text says, from `crypto.export_is_legacy` (#601).

        A password in the newest format is read by its prefix, which says what it is whatever
        the rest of the export holds: a file joined by hand from two exports of one password,
        one of them XOR, has both. Any other text is read by `legacy`. A text `pwd` does not
        read is kept as it is, and named, as `load_host_from_ini` does (#598).
        """
        marked = crypto.is_marked(cp.get(section, "pass", fallback=""))
        host: Host = HostUtils.load_host_from_ini(cp, section, pwd, legacy=legacy and not marked)
        return host

    @staticmethod
    def save_host_to_ini(
        cp, section, host, pwd, *, keep_unread: bool = True, stored: str | None = None
    ):
        """Write one host. `pwd` is the caller's to supply, as for load_host_from_ini.

        What calls it is the tools that make a gcm.conf of their own, `tools/sandbox.py` and
        `tools/screenshot.py`, and the tests. A save and an export write their hosts through
        `store.server_records` and `store.write_servers`, which come to the same text: an
        export asks for `keep_unread` False, and a save for `stored` where it has no key.

        A password that could not be read is written back as the file had it, until one is
        typed (#598). `keep_unread` False gets none: an export's passwords are encrypted with
        its own, and this text is not. `stored`, where given, is the `pass` line as it is, for a
        save while GCM has no key to encrypt with: `pwd` and the host's password are not used
        then (#599).

        The options are `host_record`'s and `host_section`'s, the text of `pass` is
        `kept_pass`'s, and `crypto.encrypt` is asked only where that gives none (#629).
        """
        group = host.group
        record = host_record(host)
        text = kept_pass(host, keep_unread=keep_unread, stored=stored)
        if text is None:
            text = crypto.encrypt(pwd, host.password)
        for option, value in host_section(record, group=group, stored=text).items():
            cp.set(section, option, value)

    @staticmethod
    def ensure_unique_ids(hosts):
        """Give every host a distinct id, reassigning the ones that collide.

        `Host` mints an id for any record that arrives without one, so a fresh read is
        already unique. This covers what a read cannot: gcm.conf is a text file people
        edit and merge by hand, and an imported export carries ids minted in another
        install. A repeated id would silently alias two entries the first time anything
        looked a host up by one.

        The first holder keeps the id and later ones are reassigned, so the outcome does
        not depend on how often this runs. Returns the hosts that were reassigned.
        """
        seen = set()
        reassigned = []
        for host in hosts:
            if not host.id or host.id in seen:
                host.id = new_host_id()
                while host.id in seen:
                    host.id = new_host_id()
                reassigned.append(host)
            seen.add(host.id)
        return reassigned

    @staticmethod
    def ensure_unique_names(hosts):
        """Rename each host whose folder already holds a host of its name (#351).

        No folder holds two hosts of one name, so that a folder path and a name always tell
        two hosts apart.

        The host dialog and a drag refuse a repeat. But gcm.conf is a text file people edit
        and merge by hand, an import brings in whatever its file holds, and
        `FolderTree.repair` merges two folders of one name with their hosts. The first host
        of a name keeps it, and each later one becomes `<name> (2)`, `<name> (3)` and so on:
        the lowest number no host in the folder has. A folder is a `group` here, so run this
        once the hosts are filed (`FolderTree.bind`), and give them in the order whose first
        should keep its name. Returns each host renamed, with the name it had.
        """
        hosts = list(hosts)
        taken: dict = {}
        for host in hosts:
            taken.setdefault(host.group, set()).add(host.name)
        seen: dict = {}
        renamed = []
        for host in hosts:
            names = seen.setdefault(host.group, set())
            if host.name in names:
                old = host.name
                number = 2
                while f"{old} ({number})" in taken[host.group]:
                    number += 1
                host.name = f"{old} ({number})"
                taken[host.group].add(host.name)
                renamed.append((host, old))
            names.add(host.name)
        return renamed

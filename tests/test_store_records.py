"""Tests for what utils/store.py reads and writes of hosts, folders, shortcuts and snippets (#629),
and for the record modules' halves of it: `hosts.host_record`, `FolderTree.records` and
`snippets.records`.

Nothing here takes `app_module` or the stub of `gi`: the modules are pure of both, which the
first test holds them to, so the weekly mutation run reaches every test of this file. A load
was a block of `Wmain.loadConfig` and `add_shortcut`, and a save one of `Wmain.writeConfig`,
`HostUtils.save_host_to_ini`, `FolderTree.save` and `snippets.save`. Every text and every order
below is copied from those lines as they were before #629, never from the new code, and was
run through them: these tests pass on the old code's own output. A save is compared whole,
as the text a `RawConfigParser` writes, with a fixed `encrypt`, so that no option can move
unseen.
"""

from __future__ import annotations

import configparser
import importlib.util
import subprocess
import sys
import textwrap
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest

from gnome_connection_manager.utils import configfile, connections, crypto, folders, hosts, store
from gnome_connection_manager.utils import snippets as snippetlib
from tests.test_hosts import (
    AFTER,
    BEFORE,
    EXACT,
    TAB_COLOR,
    TAB_NAME,
    attributes,
    make_host_unlike_the_defaults,
)
from tests.test_store import IMPORT_WITHOUT_GI, imported_names, reaches_gtk, text_of

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence


# -- builders -------------------------------------------------------------------------------


def encrypt_fixed(plain: str) -> str:
    """The `encrypt` a save is given, which `app.py` gives the key to. This one only marks what
    it was asked to encrypt, so that a test sees which texts were, and in what order."""
    return f"enc({plain})"


def reading_of(text: str) -> configfile.Reading:
    """A gcm.conf as `configfile.load` reads it, with the sections it kept apart."""
    return configfile.read_config(textwrap.dedent(text))


def tree_of(*each: folders.Folder) -> folders.FolderTree:
    tree = folders.FolderTree()
    tree.folders = {folder.id: folder for folder in each}
    return tree


def plain_host(
    name: str,
    host_id: str,
    *,
    group: str = "",
    folder: str = "",
    password: str = "",
    commands: str = "",
) -> hosts.Host:
    """A host of the defaults, bar its name, an address named for it, and the user root."""
    host = hosts.Host(
        group, name, "", f"{name}.example.com", "root", password, "", "22", "", "ssh", commands, "0"
    )
    host.id = host_id
    host.folder = folder
    return host


def grouped(*each: hosts.Host) -> dict[str, list[hosts.Host]]:
    """`groups` as `sync_folders` leaves it: each host under its group, in the order they come."""
    groups: dict[str, list[hosts.Host]] = {}
    for host in each:
        groups.setdefault(host.group, []).append(host)
    return groups


def section_text(section: str, pairs: Sequence[tuple[str, str]]) -> str:
    """What a `RawConfigParser` writes for a section holding these options, in this order."""
    return f"[{section}]\n" + "".join(f"{option} = {text}\n" for option, text in pairs) + "\n"


def written(
    records: store.Records,
    unread: list[configfile.UnreadHost] | None = None,
    encrypt: Callable[[str], str] = encrypt_fixed,
) -> configparser.RawConfigParser:
    """A save of `records` into a configuration of its own, as `writeConfig` makes it."""
    config = configparser.RawConfigParser()
    store.write_records(config, records, unread or [], encrypt)
    return config


class Tripwire(dict[str, Any]):
    """A mapping that fails the test where a walk through it goes round and round, which a
    ring of folders would make it do for ever where no guard stops it."""

    LIMIT = 40

    def __init__(self, *args: Any) -> None:
        super().__init__(*args)
        self.lookups = 0

    def _count(self) -> None:
        self.lookups += 1
        if self.lookups > self.LIMIT:
            raise AssertionError("the walk went round a ring and did not stop")

    def get(self, key: str, default: Any = None) -> Any:
        self._count()
        return super().get(key, default)

    def __getitem__(self, key: str) -> Any:
        self._count()
        return super().__getitem__(key)

    def __contains__(self, key: object) -> bool:
        self._count()
        return super().__contains__(key)


# -- no gi (#629) ---------------------------------------------------------------------------

RECORD_MODULES = (
    "gnome_connection_manager.utils.hosts",
    "gnome_connection_manager.utils.folders",
    "gnome_connection_manager.utils.snippets",
)


@pytest.mark.parametrize("module", RECORD_MODULES)
def test_the_record_modules_import_nothing_from_gi(module: str) -> None:
    """The store's own is held in tests/test_store.py. These are what it saves and loads
    through: with `gi` out of reach each imports as it should, and none has an import of `gi` or
    of `app` anywhere in its source, which importing does not run where a function holds it."""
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


# -- a host's record ------------------------------------------------------------------------

# `save_host_to_ini` was a `cp.set` for each of these, in this order, each from the attribute
# beside it: (option, attribute). `pass` and `commands` are the attribute as it is, and every
# other value is written as `str` makes it. A `group` came first, and a `commands-json` after
# `commands` where `commands` did not read back as it was.
OPTIONS_EVERY_HOST_HAS = (
    ("name", "name"),
    ("description", "description"),
    ("host", "host"),
    ("user", "user"),
    ("pass", "password"),
    ("private_key", "private_key"),
    ("port", "port"),
    ("tunnel", "tunnel"),
    ("type", "type"),
    ("commands", "commands"),
    ("keepalive", "keep_alive"),
    ("font-color", "font_color"),
    ("back-color", "back_color"),
    ("x11", "x11"),
    ("agent", "agent"),
    ("compression", "compression"),
    ("compression-level", "compressionLevel"),
    ("extra_params", "extra_params"),
    ("log", "log"),
    ("backspace-key", "backspace_key"),
    ("delete-key", "delete_key"),
    ("term", "term"),
    ("commands-enabled", "commands_enabled"),
    ("id", "id"),
    ("folder", "folder"),
)
# Then the `position`, where it is not None, and the settings of the host's type, and then these,
# each only where it is set.
OPTIONS_WHERE_SET = (
    ("before-command", "before_command"),
    ("after-command", "after_command"),
    ("tab-name", "tab_name"),
    ("prefix-keys", "prefix_keys"),
    ("tab-color", "tab_color"),
)
EVERY_HOST_HAS = [option for option, _attribute in OPTIONS_EVERY_HOST_HAS]


def test_each_option_is_made_from_the_attribute_it_is_named_for() -> None:
    """A value named for its attribute tells every attribute apart, where five of a host's flags
    hold the same True and swapping two of them would pass."""
    host = hosts.Host()
    for _option, attribute in OPTIONS_EVERY_HOST_HAS + OPTIONS_WHERE_SET + (("", "position"),):
        setattr(host, attribute, f"<{attribute}>")
    host.tunnel = ["<tunnel>"]
    host.type_settings = {"x.setting": "<setting>"}
    host.unknown_options = {"future": "<unknown>"}

    record = hosts.host_record(host)

    expected = (
        {option: f"<{attribute}>" for option, attribute in OPTIONS_EVERY_HOST_HAS}
        | {"position": "<position>", "x.setting": "<setting>"}
        | {option: f"<{attribute}>" for option, attribute in OPTIONS_WHERE_SET}
        | {"future": "<unknown>"}
    )
    assert record == expected
    # Dictionaries compare equal in any order, and the order is the file's.
    assert list(record) == list(expected)


def test_a_host_with_nothing_optional_set_has_exactly_the_options_every_host_has() -> None:
    host = plain_host("bare", "0badc0de")

    record = hosts.host_record(host)

    assert list(record) == EVERY_HOST_HAS
    assert record == {
        "name": "bare",
        "description": "",
        "host": "bare.example.com",
        "user": "root",
        "pass": "",
        "private_key": "",
        "port": "22",
        "tunnel": "",
        "type": "ssh",
        "commands": "",
        "keepalive": "0",
        "font-color": "",
        "back-color": "",
        "x11": "False",
        "agent": "False",
        "compression": "False",
        "compression-level": "",
        "extra_params": "",
        "log": "False",
        "backspace-key": "0",
        "delete-key": "0",
        "term": "",
        "commands-enabled": "False",
        "id": "0badc0de",
        "folder": "",
    }


@pytest.mark.parametrize(
    ("attribute", "value", "option", "text"),
    [
        pytest.param("position", 0, "position", "0", id="a position, which may be 0"),
        pytest.param("position", 12, "position", "12", id="a position"),
        pytest.param("before_command", BEFORE, "before-command", BEFORE, id="before"),
        pytest.param("after_command", AFTER, "after-command", AFTER, id="after"),
        pytest.param("tab_name", TAB_NAME, "tab-name", TAB_NAME, id="a tab name"),
        pytest.param("prefix_keys", "CTRL+A", "prefix-keys", "CTRL+A", id="a prefix key"),
        pytest.param("tab_color", TAB_COLOR, "tab-color", TAB_COLOR, id="a tab colour"),
    ],
)
def test_an_option_that_is_set_is_written_after_those_every_host_has(
    attribute: str, value: object, option: str, text: str
) -> None:
    host = plain_host("one", "0badc0de")
    setattr(host, attribute, value)

    record = hosts.host_record(host)

    assert list(record) == [*EVERY_HOST_HAS, option]
    assert record[option] == text


def test_pass_and_commands_are_the_hosts_as_they_are_and_the_rest_is_text() -> None:
    """A hand-built host, as addTab makes a local console's, holds None for both, and a save has
    always failed on it: `str()` would store the word None, and a save would then work."""
    host = hosts.Host("", "local")
    host.id = "0badc0de"

    record = hosts.host_record(host)

    assert (record["pass"], record["commands"]) == (None, None)
    assert {option: record[option] for option in ("port", "keepalive", "x11", "backspace-key")} == {
        "port": "22",
        "keepalive": "0",
        "x11": "False",
        "backspace-key": "0",
    }
    typed = plain_host("typed", "0badc0de", password="topsecret", commands="uptime\nwho")
    assert (hosts.host_record(typed)["pass"], hosts.host_record(typed)["commands"]) == (
        "topsecret",
        "uptime\nwho",
    )


@pytest.mark.parametrize(
    ("password", "unread", "keep_unread", "stored", "kept"),
    [
        pytest.param("typed", "", True, None, None, id="a password: encrypted"),
        pytest.param("", "", True, None, None, id="none and nothing unread: that is encrypted"),
        pytest.param("", "v2$bad", True, None, "v2$bad", id="unread, none typed: as it was"),
        pytest.param("", "v2$bad", False, None, "", id="unread, in an export: empty"),
        pytest.param("typed", "v2$bad", True, None, None, id="unread, one typed since: encrypted"),
        pytest.param("typed", "v2$bad", False, None, None, id="the same in an export"),
        pytest.param("typed", "", True, "enc-1", "enc-1", id="stored: as it is"),
        pytest.param("", "v2$bad", True, "enc-1", "enc-1", id="stored over an unread one"),
        pytest.param("typed", "", True, "", "", id="stored may be empty: no reason to encrypt"),
        pytest.param("", "v2$bad", False, "enc-1", "enc-1", id="stored in an export too"),
    ],
)
def test_which_pass_text_is_kept(
    password: str, unread: str, keep_unread: bool, stored: str | None, kept: str | None
) -> None:
    host = plain_host("one", "0badc0de", password=password)
    host.unread_pass = unread

    assert hosts.kept_pass(host, keep_unread=keep_unread, stored=stored) == kept


def test_kept_pass_keeps_an_unread_text_unless_told_otherwise() -> None:
    """`keep_unread` is True by default, as a save has it, and an export gives False."""
    host = plain_host("one", "0badc0de")
    host.unread_pass = "v2$bad"

    assert hosts.kept_pass(host) == "v2$bad"


@pytest.mark.parametrize(
    ("commands", "written_as", "exact"),
    [
        pytest.param("echo start\nrun-checks", "echo start\\nrun-checks", None, id="as it reads"),
        pytest.param("", "", None, id="none"),
        pytest.param("uptime", "uptime", None, id="one line"),
        pytest.param(
            EXACT,
            "printf 'a\\nb\\n'\\nsudo -i",
            "\"printf 'a\\\\nb\\\\n'\\nsudo -i\"",
            id="a backslash and an n, which reads back as a new line",
        ),
        pytest.param(
            "uptime\rwho",
            "uptime\\nwho",
            '"uptime\\rwho"',
            id="a carriage return, which reads back as a new line",
        ),
        pytest.param(
            "uptime\r\nwho",
            "uptime\\nwho",
            '"uptime\\r\\nwho"',
            id="a carriage return before a new line",
        ),
        pytest.param(
            "\tuptime ", "\tuptime ", '"\\tuptime "', id="a space and a tab, stripped on a read"
        ),
        pytest.param(
            "echo é\\nx",
            "echo é\\nx",
            '"echo é\\\\nx"',
            id="not ASCII, which stays as it is",
        ),
    ],
)
def test_commands_json_is_there_only_where_the_old_form_does_not_read_back(
    commands: str, written_as: str, exact: str | None
) -> None:
    record = {"name": "n", "pass": "plain", "commands": commands, "keepalive": "0"}

    section = hosts.host_section(record, group="g", stored="enc")

    assert section["commands"] == written_as
    assert section.get("commands-json") == exact
    # Right after `commands`, where an older GCM that rewrites `commands` leaves it alone.
    assert list(section) == [
        "group",
        "name",
        "pass",
        "commands",
        *(["commands-json"] if exact is not None else []),
        "keepalive",
    ]


def test_a_hosts_section_has_its_group_first_and_the_stored_text_for_its_password() -> None:
    record = {
        "name": "n",
        "pass": "plain",
        "commands": "",
        "id": "0badc0de",
        "x.setting": "z",
        "future": "f",
    }

    section = hosts.host_section(record, group="a/b", stored="enc(plain)")

    assert list(section.items()) == [
        ("group", "a/b"),
        ("name", "n"),
        ("pass", "enc(plain)"),
        ("commands", ""),
        ("id", "0badc0de"),
        ("x.setting", "z"),
        ("future", "f"),
    ]


# -- a host as it is saved ------------------------------------------------------------------

UNLIKE_ID = "c0ffee01"
# What `save_host_to_ini` wrote for `make_host_unlike_the_defaults()`, with this id, its
# password through `encrypt_fixed`, and the settings of its type after the position: one
# `cp.set` for each, as (option, text). The host is filed in folder ab12cd34, whose path is
# infra/core, and the `commands` hold a backslash and an n where its text had a new line.
UNLIKE_PAIRS = (
    ("group", "infra/core"),
    ("name", "primary"),
    ("description", "core router"),
    ("host", "router.example.com"),
    ("user", "netops"),
    ("pass", "enc(topsecret)"),
    ("private_key", "/home/netops/.ssh/id_rsa"),
    ("port", "2200"),
    ("tunnel", "L8080:localhost:80,L8443:localhost:443"),
    ("type", "telnet"),
    ("commands", "echo start\\nrun-checks"),
    ("keepalive", "30"),
    ("font-color", "#111111"),
    ("back-color", "#222222"),
    ("x11", "True"),
    ("agent", "True"),
    ("compression", "True"),
    ("compression-level", "5"),
    ("extra_params", "-oStrictHostKeyChecking=no"),
    ("log", "True"),
    ("backspace-key", "7"),
    ("delete-key", "8"),
    ("term", "xterm-256color"),
    ("commands-enabled", "True"),
    ("id", UNLIKE_ID),
    ("folder", "ab12cd34"),
    ("position", "3"),
    ("before-command", BEFORE),
    ("after-command", AFTER),
    ("tab-name", TAB_NAME),
    ("prefix-keys", "CTRL+A,CTRL+SHIFT+B"),
    ("tab-color", TAB_COLOR),
    ("future-flag", "100% {on}"),
)
# What each connection type keeps in `type_settings`: the types with none keep none, and each
# is written as `<type>.<key>` right after the position.
SETTINGS_OF_TYPE = {
    "rdp": {
        "rdp.display": "tab",
        "rdp.resize": "False",
        "rdp.size": "1920x1080",
        "rdp.scale": "150",
    },
    "command": {"command.line": "mosh {user}@{address}"},
}


def unlike_host(type_id: str) -> hosts.Host:
    host: hosts.Host = make_host_unlike_the_defaults()
    host.id = UNLIKE_ID
    host.type = type_id
    host.type_settings = dict(SETTINGS_OF_TYPE.get(type_id, {}))
    return host


def unlike_pairs(type_id: str) -> list[tuple[str, str]]:
    """`UNLIKE_PAIRS` for a host of this type: its name for `type`, its settings after `position`."""
    pairs: list[tuple[str, str]] = []
    for option, text in UNLIKE_PAIRS:
        pairs.append((option, type_id if option == "type" else text))
        if option == "position":
            pairs.extend(SETTINGS_OF_TYPE.get(type_id, {}).items())
    return pairs


def unlike_tree() -> folders.FolderTree:
    """The folders `make_host_unlike_the_defaults` is filed in: infra, and core inside it."""
    return tree_of(
        folders.Folder("11111111", "infra"), folders.Folder("ab12cd34", "core", "11111111")
    )


@pytest.mark.parametrize("kind", connections.CONNECTION_TYPES, ids=lambda kind: kind.id)
def test_a_host_is_saved_as_it_always_was(
    kind: connections.ConnectionType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Whole, for a host of each connection type: written into a section by
    `save_host_to_ini`, and written from the data a save makes of it."""
    monkeypatch.setattr(crypto, "encrypt", lambda _key, plain: encrypt_fixed(plain))
    host = unlike_host(kind.id)

    one = configparser.RawConfigParser()
    one.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(one, "host 1", host, "key")
    assert one.items("host 1") == unlike_pairs(kind.id)

    many = configparser.RawConfigParser()
    store.write_servers(many, store.server_records(grouped(host), unlike_tree()), encrypt_fixed)
    assert many.items("host 1") == unlike_pairs(kind.id)


@pytest.mark.parametrize(
    ("password", "unread", "keep_unread", "stored", "text", "asked"),
    [
        pytest.param("typed", "", True, None, "enc(typed)", ["typed"], id="a password"),
        pytest.param("", "", True, None, "enc()", [""], id="none: the empty one is encrypted"),
        pytest.param("", "v2$bad", True, None, "v2$bad", [], id="unread"),
        pytest.param("", "v2$bad", False, None, "", [], id="unread, in an export"),
        pytest.param("typed", "v2$bad", True, None, "enc(typed)", ["typed"], id="one typed since"),
        pytest.param("typed", "", True, "from-file", "from-file", [], id="stored"),
        pytest.param("typed", "", True, "", "", [], id="stored, and empty"),
    ],
)
def test_saving_one_host_asks_crypto_only_for_a_password_that_is_not_kept(
    monkeypatch: pytest.MonkeyPatch,
    password: str,
    unread: str,
    keep_unread: bool,
    stored: str | None,
    text: str,
    asked: list[str],
) -> None:
    calls: list[tuple[str, str]] = []

    def encrypt(key: str, plain: str) -> str:
        calls.append((key, plain))
        return encrypt_fixed(plain)

    monkeypatch.setattr(crypto, "encrypt", encrypt)
    host = plain_host("one", "0badc0de", password=password)
    host.unread_pass = unread
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(
        config, "host 1", host, "key", keep_unread=keep_unread, stored=stored
    )

    assert config.get("host 1", "pass") == text
    assert calls == [("key", plain) for plain in asked]


# -- folders and snippets as records ---------------------------------------------------------


def a_tree() -> folders.FolderTree:
    return tree_of(
        folders.Folder("a1b2c3d4", "infra", folders.ROOT, 0),
        folders.Folder("e5f6a7b8", "core", "a1b2c3d4", None, TAB_COLOR),
        folders.Folder("0badc0de", "web", folders.ROOT, 1, "#fff"),
        folders.Folder("deadbeef", "", folders.ROOT),
        folders.Folder("f00dbabe", "spare", "0badc0de", 0),
    )


# What `FolderTree.save` wrote for `a_tree()`, a `cp.set` for each: name and parent, then the
# position where it is not None, so a 0 too, then the tab colour where there is one.
FOLDER_PAIRS = {
    "a1b2c3d4": (("name", "infra"), ("parent", ""), ("position", "0")),
    "e5f6a7b8": (("name", "core"), ("parent", "a1b2c3d4"), ("tab-color", TAB_COLOR)),
    "0badc0de": (("name", "web"), ("parent", ""), ("position", "1"), ("tab-color", "#fff")),
    "deadbeef": (("name", ""), ("parent", "")),
    "f00dbabe": (("name", "spare"), ("parent", "0badc0de"), ("position", "0")),
}


def test_a_folders_record_holds_a_position_and_a_colour_only_where_they_are_set() -> None:
    records = a_tree().records()

    assert records == {folder_id: dict(pairs) for folder_id, pairs in FOLDER_PAIRS.items()}
    # Dictionaries compare equal in any order, and the order is the file's.
    assert list(records) == list(FOLDER_PAIRS)
    assert [list(options) for options in records.values()] == [
        [option for option, _text in pairs] for pairs in FOLDER_PAIRS.values()
    ]


def test_a_tree_is_saved_as_a_section_for_each_folder_in_its_order() -> None:
    config = configparser.RawConfigParser()

    a_tree().save(config)

    assert text_of(config) == "".join(
        section_text(f"folder {folder_id}", pairs) for folder_id, pairs in FOLDER_PAIRS.items()
    )


def test_a_tree_with_no_folders_has_no_records() -> None:
    assert folders.FolderTree().records() == {}


# Snippets: the name, key, folder and description on one line each, however they were written, and
# the text as a JSON string. One whose key, folder and description are blank has none of them.
RESTART = snippetlib.Snippet(
    "5a1b2c3d",
    "restart\nweb",
    'systemctl restart "web"\nsleep 1',
    "CTRL+K",
    "ops/web",
    "restart\nit",
)
BARE = snippetlib.Snippet("6b2c3d4e", "bare", "uptime")
BLANK = snippetlib.Snippet("7c3d4e5f", "blank", "é", " \n ", "\n", "  ")
SNIPPET_PAIRS = {
    "5a1b2c3d": (
        ("name", "restart web"),
        ("text", '"systemctl restart \\"web\\"\\nsleep 1"'),
        ("key", "CTRL+K"),
        ("folder", "ops/web"),
        ("description", "restart it"),
    ),
    "6b2c3d4e": (("name", "bare"), ("text", '"uptime"')),
    "7c3d4e5f": (("name", "blank"), ("text", '"é"')),
}


def test_a_snippets_record_holds_a_key_a_folder_and_a_description_only_where_they_are_set() -> None:
    records = snippetlib.records([RESTART, BARE, BLANK])

    assert records == {snippet_id: dict(pairs) for snippet_id, pairs in SNIPPET_PAIRS.items()}
    assert list(records) == list(SNIPPET_PAIRS)
    assert [list(options) for options in records.values()] == [
        [option for option, _text in pairs] for pairs in SNIPPET_PAIRS.values()
    ]


def test_a_library_is_saved_as_a_section_for_each_snippet_in_its_order() -> None:
    config = configparser.RawConfigParser()

    snippetlib.save(config, [RESTART, BARE, BLANK])

    assert text_of(config) == "".join(
        section_text(f"snippet {snippet_id}", pairs) for snippet_id, pairs in SNIPPET_PAIRS.items()
    )


def test_two_snippets_of_one_id_are_refused() -> None:
    """A mapping by id would lose one of them without a word, and a save writing both sections
    into a configuration raised."""
    twins = [snippetlib.Snippet("5a1b2c3d", "one", "a"), snippetlib.Snippet("5a1b2c3d", "two", "b")]

    with pytest.raises(configparser.DuplicateSectionError) as refused:
        snippetlib.records(twins)
    assert refused.value.section == "snippet 5a1b2c3d"
    with pytest.raises(configparser.DuplicateSectionError):
        snippetlib.save(configparser.RawConfigParser(), twins)
    with pytest.raises(configparser.DuplicateSectionError):
        store.records_written({}, tree_of(), {}, [], twins)


# -- a folder's path from records ------------------------------------------------------------


def test_a_path_from_records_is_the_trees_own() -> None:
    """Nested, a parent that names nothing, and rings, which `repair` would cut but a tree that
    skipped it holds: the walk stops where it has been, and both ways give the same path."""
    tree = tree_of(
        folders.Folder("a", "infra"),
        folders.Folder("b", "core", "a"),
        folders.Folder("c", "rack 4", "b"),
        folders.Folder("d", "orphan", "gone"),
        folders.Folder("r1", "ring one", "r2"),
        folders.Folder("r2", "ring two", "r1"),
        folders.Folder("s", "self", "s"),
    )
    paths = {
        "a": "infra",
        "b": "infra/core",
        "c": "infra/core/rack 4",
        "d": "orphan",
        "r1": "ring two/ring one",
        "r2": "ring one/ring two",
        "s": "self",
        "": "",
        "nowhere": "",
    }
    records = tree.records()

    for folder_id, path in paths.items():
        assert folders.path_in(Tripwire(records), folder_id) == path, folder_id
        walked = tree_of(*tree.folders.values())
        walked.folders = Tripwire(walked.folders)
        assert walked.path_for(folder_id) == path, folder_id


def test_a_path_from_records_is_made_of_the_names_it_was_given() -> None:
    """Not of a tree: the records alone say it, and a folder with no name is a segment."""
    records = {"a": {"name": "", "parent": ""}, "b": {"name": "x", "parent": "a"}}

    assert folders.path_in(records, "b") == "/x"


# -- a save: the data -------------------------------------------------------------------------

COPY, PASTE, FIND, SNIPPETS_COMMAND = ["copy"], ["paste"], ["find"], ["snippets"]
COPY_ALL, ZOOM_IN = ["copy_all"], ["zoom_in"]
# Each command with the list that names it and its default key, in the order their keys are
# written, as `SHORTCUT_DEFAULTS` holds them in app.py: five of them, one called `snippets`.
COMMANDS = (
    ("copy", COPY, "CTRL+SHIFT+C"),
    ("copy_all", COPY_ALL, "CTRL+SHIFT+A"),
    ("find", FIND, "CTRL+SHIFT+L"),
    ("snippets", SNIPPETS_COMMAND, "CTRL+SHIFT+P"),
    ("zoom_in", ZOOM_IN, "CTRL+EQUAL"),
)
# Two of what `RESERVED_ACCELERATORS` holds: the keys the window itself registers.
RESERVED = ("CTRL+SHIFT+H", "CTRL+COMMA")
INFRA, CORE, WEB = "a1b2c3d4", "e5f6a7b8", "0badc0de"


class Save(NamedTuple):
    """What `writeConfig` read of its globals: the arguments of `records_written`, and the
    hosts gcm.conf had that GCM could not read."""

    groups: dict[str, list[hosts.Host]]
    tree: folders.FolderTree
    shortcuts: dict[str, list[str] | snippetlib.Snippet]
    unbound: set[str]
    snippets: list[snippetlib.Snippet]
    unread: list[configfile.UnreadHost]


def a_save() -> Save:
    """Two groups, one of two hosts, and a host gcm.conf had and GCM could not read, as a load
    leaves them once `sync_folders` has run: folders and hosts arranged by hand keep a position,
    and a group a path of folders. The first host has a password, the second a text GCM could
    not read, and the third commands that only `commands-json` holds as they were. Two snippets
    have a key, which is also in `shortcuts`, and a command is both bound and without a key."""
    tree = tree_of(
        folders.Folder(INFRA, "infra", folders.ROOT, 1),
        folders.Folder(CORE, "core", INFRA, None, TAB_COLOR),
        folders.Folder(WEB, "web", folders.ROOT, 0),
    )
    router = plain_host("router", "10000001", group="infra/core", folder=CORE, password="topsecret")
    switch = plain_host("switch", "10000002", group="infra/core", folder=CORE)
    switch.unread_pass = "v2$not-a-password"
    www = plain_host("www", "10000003", group="web", folder=WEB, commands=EXACT)
    router.position, switch.position = 1, 0
    restart = snippetlib.Snippet("5a1b2c3d", "restart", "systemctl restart www", "CTRL+K")
    listing = snippetlib.Snippet(
        "6b2c3d4e", "list", "ls -l\ndf -h", "CTRL+J", "ops", "what is there"
    )
    spare = snippetlib.Snippet("7c3d4e5f", "spare", "uptime")
    return Save(
        grouped(router, switch, www),
        tree,
        {
            "CTRL+SHIFT+C": COPY,
            "CTRL+K": restart,
            "CTRL+SHIFT+P": SNIPPETS_COMMAND,
            "CTRL+J": listing,
        },
        {"zoom_in", "find", "copy_all", "copy"},
        [restart, listing, spare],
        [
            configfile.UnreadHost(
                "host 7", {"group": "infra", "name": "broken", "host": "h"}, "NoOptionError", "user"
            )
        ],
    )


def records_of(save: Save, stored: Mapping[str, str] | None = None) -> store.Records:
    return store.records_written(
        save.groups, save.tree, save.shortcuts, save.unbound, save.snippets, stored=stored
    )


# What `save_host_to_ini` wrote for `plain_host`, a `cp.set` for each, as (option, text): the
# host's name, address and id, and its `group`, `folder` and `pass`, are each host's own.
PLAIN_HOST = {
    "group": "",
    "name": "",
    "description": "",
    "host": "",
    "user": "root",
    "pass": "",
    "private_key": "",
    "port": "22",
    "tunnel": "",
    "type": "ssh",
    "commands": "",
    "keepalive": "0",
    "font-color": "",
    "back-color": "",
    "x11": "False",
    "agent": "False",
    "compression": "False",
    "compression-level": "",
    "extra_params": "",
    "log": "False",
    "backspace-key": "0",
    "delete-key": "0",
    "term": "",
    "commands-enabled": "False",
    "id": "",
    "folder": "",
}


def old_pairs(
    changes: dict[str, str], then: Sequence[tuple[str, str]] = ()
) -> list[tuple[str, str]]:
    """`PLAIN_HOST` with `changes` made, a `commands-json` after `commands` where `changes` has
    one, and `then` last."""
    pairs = []
    for option, text in PLAIN_HOST.items():
        pairs.append((option, changes.get(option, text)))
        if option == "commands" and "commands-json" in changes:
            pairs.append(("commands-json", changes["commands-json"]))
    return pairs + list(then)


# What `writeConfig` wrote of `a_save()`, section by section, with `encrypt_fixed`: the folders
# in the order of the tree, the hosts in the order of the groups numbered from 1, the host gcm.conf
# had and GCM could not read after them, then `[shortcuts]` in the order of the dictionary, each
# pair where its snippet is bound, the commands with no key by name, and the snippets.
SAVED = [
    (f"folder {INFRA}", [("name", "infra"), ("parent", ""), ("position", "1")]),
    (f"folder {CORE}", [("name", "core"), ("parent", INFRA), ("tab-color", TAB_COLOR)]),
    (f"folder {WEB}", [("name", "web"), ("parent", ""), ("position", "0")]),
    (
        "host 1",
        old_pairs(
            {
                "group": "infra/core",
                "name": "router",
                "host": "router.example.com",
                "pass": "enc(topsecret)",
                "id": "10000001",
                "folder": CORE,
            },
            [("position", "1")],
        ),
    ),
    (
        "host 2",
        old_pairs(
            {
                "group": "infra/core",
                "name": "switch",
                "host": "switch.example.com",
                "pass": "v2$not-a-password",
                "id": "10000002",
                "folder": CORE,
            },
            [("position", "0")],
        ),
    ),
    (
        "host 3",
        old_pairs(
            {
                "group": "web",
                "name": "www",
                "host": "www.example.com",
                "pass": "enc()",
                "commands": "printf 'a\\nb\\n'\\nsudo -i",
                "commands-json": "\"printf 'a\\\\nb\\\\n'\\nsudo -i\"",
                "id": "10000003",
                "folder": WEB,
            }
        ),
    ),
    ("host 4", [("group", "infra"), ("name", "broken"), ("host", "h")]),
    (
        "shortcuts",
        [
            ("copy", "CTRL+SHIFT+C"),
            ("shortcut1", "CTRL+K"),
            ("command1", "systemctl restart www"),
            ("snippets", "CTRL+SHIFT+P"),
            ("shortcut2", "CTRL+J"),
            ("command2", "ls -l\\ndf -h"),
            ("copy_all", ""),
            ("find", ""),
            ("zoom_in", ""),
        ],
    ),
    (
        "snippet 5a1b2c3d",
        [("name", "restart"), ("text", '"systemctl restart www"'), ("key", "CTRL+K")],
    ),
    (
        "snippet 6b2c3d4e",
        [
            ("name", "list"),
            ("text", '"ls -l\\ndf -h"'),
            ("key", "CTRL+J"),
            ("folder", "ops"),
            ("description", "what is there"),
        ],
    ),
    ("snippet 7c3d4e5f", [("name", "spare"), ("text", '"uptime"')]),
]


def test_a_save_writes_its_sections_in_this_order() -> None:
    save = a_save()

    config = written(records_of(save), save.unread)

    assert text_of(config) == "".join(section_text(name, pairs) for name, pairs in SAVED)
    assert config.sections() == [name for name, _pairs in SAVED]


def test_a_save_is_five_parts_and_the_servers_make_the_first_three() -> None:
    save = a_save()

    servers = store.server_records(save.groups, save.tree)
    records = records_of(save)

    assert store.Records._fields == ("folders", "hosts", "kept", "shortcuts", "snippets")
    assert (servers.shortcuts, servers.snippets) == ({}, {})
    assert (records.folders, records.hosts, records.kept) == (
        servers.folders,
        servers.hosts,
        servers.kept,
    )
    assert list(records.folders) == [INFRA, CORE, WEB]
    assert list(records.hosts) == ["10000001", "10000002", "10000003"]
    assert records.kept == {"10000002": "v2$not-a-password"}


def test_a_pair_stands_where_its_snippet_is_bound() -> None:
    """Among the commands, which is part of the bytes: a snippet that took a command's key sits
    where the command did. A command called `snippets` is no snippet. Those with no key come last,
    sorted, and none twice: a command that is bound as well keeps its key."""
    restart = snippetlib.Snippet("5a1b2c3d", "restart", "uptime", "CTRL+K")
    listing = snippetlib.Snippet("6b2c3d4e", "list", "ls", "CTRL+J")
    shortcuts: dict[str, list[str] | snippetlib.Snippet] = {
        "CTRL+SHIFT+C": COPY,
        "CTRL+K": restart,
        "CTRL+SHIFT+P": SNIPPETS_COMMAND,
        "CTRL+J": listing,
    }

    records = store.records_written(
        {}, tree_of(), shortcuts, ["zoom_in", "find", "copy", "zoom_in"], [restart, listing]
    )

    assert list(records.shortcuts.items()) == [
        ("copy", "CTRL+SHIFT+C"),
        ("snippet 5a1b2c3d", "CTRL+K"),
        ("snippets", "CTRL+SHIFT+P"),
        ("snippet 6b2c3d4e", "CTRL+J"),
        ("find", ""),
        ("zoom_in", ""),
    ]
    assert list(store.shortcut_options(records.shortcuts, records.snippets).items()) == [
        ("copy", "CTRL+SHIFT+C"),
        ("shortcut1", "CTRL+K"),
        ("command1", "uptime"),
        ("snippets", "CTRL+SHIFT+P"),
        ("shortcut2", "CTRL+J"),
        ("command2", "ls"),
        ("find", ""),
        ("zoom_in", ""),
    ]


def test_a_pairs_key_is_the_entrys_and_its_text_the_snippets_record() -> None:
    """The record joins a key written on two lines, as a snippet's key is one line; the pair does
    not, and writes the key `shortcuts` holds it under, as it always has."""
    held = snippetlib.Snippet("5a1b2c3d", "restart", "ls\ndf", "CTRL+K\nCTRL+L")

    records = store.records_written({}, tree_of(), {"CTRL+K\nCTRL+L": held}, [], [held])
    config = written(records)

    assert records.snippets["5a1b2c3d"]["key"] == "CTRL+K CTRL+L"
    assert config.get("snippet 5a1b2c3d", "key") == "CTRL+K CTRL+L"
    assert config.get("shortcuts", "shortcut1") == "CTRL+K\nCTRL+L"
    assert config.get("shortcuts", "command1") == "ls\\ndf"


def test_a_command_without_a_key_is_left_out_where_default_names_it() -> None:
    """A `[DEFAULT]` section naming a command gives `[shortcuts]` that option, as `has_option`
    counts it, so the `<command> =` line is left out where it names one and written where none
    does. A command with a key is written whatever `[DEFAULT]` holds."""
    records = store.records_written(
        {}, tree_of(), {"CTRL+SHIFT+C": COPY}, {"copy", "find", "zoom_in"}, []
    )

    plain = written(records)
    assert text_of(plain) == section_text(
        "shortcuts", [("copy", "CTRL+SHIFT+C"), ("find", ""), ("zoom_in", "")]
    )

    # `find` is the first command without a key, so the one after it shows that the line left
    # out is only that one's: a loop that stopped there would drop `zoom_in` too.
    config = configparser.RawConfigParser()
    config.set("DEFAULT", "copy", "from the defaults")
    config.set("DEFAULT", "find", "CTRL+F")
    store.write_records(config, records, [], encrypt_fixed)
    assert text_of(config) == (
        "[DEFAULT]\ncopy = from the defaults\nfind = CTRL+F\n\n"
        + section_text("shortcuts", [("copy", "CTRL+SHIFT+C"), ("zoom_in", "")])
    )


# -- a save: the hosts ------------------------------------------------------------------------


def test_only_a_password_that_is_not_kept_is_encrypted() -> None:
    """Once for each, in the order of the hosts, so that `get_password()` is asked for as many
    as before: a host with a text it keeps is not asked for, and one with no password is."""
    asked: list[str] = []

    def encrypt(plain: str) -> str:
        asked.append(plain)
        return encrypt_fixed(plain)

    typed = plain_host("typed", "00000001", password="pw-typed")
    unread = plain_host("unread", "00000002")
    unread.unread_pass = "v2$bad"
    blank = plain_host("blank", "00000003")
    later = plain_host("later", "00000004", password="pw-later")
    records = store.records_written(grouped(typed, unread, blank, later), tree_of(), {}, [], [])

    config = written(records, encrypt=encrypt)

    assert asked == ["pw-typed", "", "pw-later"]
    assert [config.get(f"host {number}", "pass") for number in (1, 2, 3, 4)] == [
        "enc(pw-typed)",
        "v2$bad",
        "enc()",
        "enc(pw-later)",
    ]


def test_with_no_key_each_pass_is_what_the_file_had_and_nothing_is_encrypted() -> None:
    """`stored` is None while there is a key, and a mapping while there is none, an empty one
    too: each host's `pass` is then its text there, else its unread text, else empty, and a
    password typed in this session is not saved (#599)."""
    typed = plain_host("typed", "00000001", password="pw-typed")
    unread = plain_host("unread", "00000002")
    unread.unread_pass = "v2$bad"
    filed = plain_host("filed", "00000003", password="pw-filed")
    groups = grouped(typed, unread, filed)

    def refuses(plain: str) -> str:
        raise AssertionError(f"asked to encrypt {plain!r} while there is no key")

    with_key = store.server_records(groups, tree_of(), stored=None)
    no_text = store.server_records(groups, tree_of(), stored={})
    some = store.server_records(groups, tree_of(), stored={"00000003": "from-the-file"})

    assert with_key.kept == {"00000002": "v2$bad"}
    assert no_text.kept == {"00000001": "", "00000002": "v2$bad", "00000003": ""}
    assert some.kept == {"00000001": "", "00000002": "v2$bad", "00000003": "from-the-file"}
    for records in (no_text, some):
        config = configparser.RawConfigParser()
        store.write_servers(config, records, refuses)
        assert [config.get(f"host {number}", "pass") for number in (1, 2, 3)] == [
            records.kept["00000001"],
            records.kept["00000002"],
            records.kept["00000003"],
        ]


def test_a_whole_save_hands_the_stored_texts_on() -> None:
    typed = plain_host("typed", "00000001", password="pw-typed")

    with_none = store.records_written(grouped(typed), tree_of(), {}, [], [])
    with_some = store.records_written(grouped(typed), tree_of(), {}, [], [], stored={})

    assert (with_none.kept, with_some.kept) == ({}, {"00000001": ""})


def test_an_exports_unread_passwords_are_kept_empty() -> None:
    unread = plain_host("unread", "00000002")
    unread.unread_pass = "v2$bad"

    export = store.server_records(grouped(unread), tree_of(), keep_unread=False)

    assert export.kept == {"00000002": ""}


def test_two_hosts_of_one_id_are_both_written() -> None:
    """The second is keyed by the next free name, which a host of that very id takes in its turn;
    each keeps its own `id` line, and its own kept text and stored one."""
    first = plain_host("first", "dup00000", password="one")
    second = plain_host("second", "dup00000", password="two")
    third = plain_host("third", "dup00000 2", password="three")
    second.unread_pass = "v2$bad"
    second.password = ""

    records = store.server_records(grouped(first, second, third), tree_of())

    assert list(records.hosts) == ["dup00000", "dup00000 2", "dup00000 2 2"]
    assert [record["name"] for record in records.hosts.values()] == ["first", "second", "third"]
    assert records.kept == {"dup00000 2": "v2$bad"}
    config = configparser.RawConfigParser()
    store.write_servers(config, records, encrypt_fixed)
    assert [
        (each, config.get(each, "name"), config.get(each, "id")) for each in config.sections()
    ] == [
        ("host 1", "first", "dup00000"),
        ("host 2", "second", "dup00000"),
        ("host 3", "third", "dup00000 2"),
    ]
    assert [config.get(f"host {number}", "pass") for number in (1, 2, 3)] == [
        "enc(one)",
        "v2$bad",
        "enc(three)",
    ]
    # With no key a text is the file's by the host's id, not by its key: two of an id have the one.
    stored = store.server_records(
        grouped(first, second, third), tree_of(), stored={"dup00000": "T"}
    )
    assert stored.kept == {"dup00000": "T", "dup00000 2": "T", "dup00000 2 2": ""}


def test_the_group_written_is_the_folders_path_whatever_the_host_holds() -> None:
    tree = tree_of(folders.Folder("a", "infra"), folders.Folder("b", "core", "a"))
    stale = plain_host("stale", "00000001", group="stale/group", folder="b")
    config = configparser.RawConfigParser()

    store.write_servers(config, store.server_records(grouped(stale), tree), encrypt_fixed)

    assert config.get("host 1", "group") == "infra/core"


@pytest.mark.parametrize(
    "left",
    ["folder 5a1b2c3d", "host 1", "host 2", "shortcuts", "snippet 6b2c3d4e"],
)
def test_a_section_left_in_the_configuration_is_refused(left: str) -> None:
    """`configfile.unwritten` strips the sections a save writes. One it left is a section
    missing from `WRITTEN_SECTIONS` or `RECORD_PREFIXES`, and merging into it would hide that."""
    snippet = snippetlib.Snippet("6b2c3d4e", "list", "ls", "CTRL+J")
    records = store.records_written(
        grouped(plain_host("one", "00000001")),
        tree_of(folders.Folder("5a1b2c3d", "infra")),
        {"CTRL+J": snippet},
        [],
        [snippet],
    )
    unread = [configfile.UnreadHost("host 9", {"name": "broken"}, "NoOptionError", "user")]
    config = configparser.RawConfigParser()
    config.add_section(left)

    with pytest.raises(configparser.DuplicateSectionError, match=left):
        store.write_records(config, records, unread, encrypt_fixed)


def host_sections(config: configparser.RawConfigParser) -> list[str]:
    return [each for each in config.sections() if each.startswith("host ")]


def test_refused_hosts_are_numbered_after_the_hosts_written() -> None:
    """From the number of hosts written, a repeated id's two included, and from 1 where there are none."""
    refused = [
        configfile.UnreadHost("host 9", {"name": "a"}, "NoOptionError", "user"),
        configfile.UnreadHost("host 3", {"name": "b"}, "NoOptionError", "user"),
    ]
    twins = grouped(plain_host("a", "dup00000"), plain_host("b", "dup00000"))

    after_two = written(store.server_records(twins, tree_of()), refused, encrypt_fixed)
    after_none = written(store.server_records({}, tree_of()), refused, encrypt_fixed)

    assert [(each, after_two.get(each, "name")) for each in host_sections(after_two)] == [
        ("host 1", "a"),
        ("host 2", "b"),
        ("host 3", "a"),
        ("host 4", "b"),
    ]
    assert [(each, after_none.get(each, "name")) for each in host_sections(after_none)] == [
        ("host 1", "a"),
        ("host 2", "b"),
    ]


# -- a save and a load ------------------------------------------------------------------------


def test_what_is_written_reads_back_the_same() -> None:
    """Through the real loaders, and the real encryption: the hosts, the folders, the keys and
    the snippets, and the host GCM could not read, which is still not read."""
    save = a_save()
    key = "round-trip-key"
    config = written(records_of(save), save.unread, lambda plain: crypto.encrypt(key, plain))
    reading = configfile.read_config(text_of(config))

    keys = store.read_shortcuts(reading.config, COMMANDS, RESERVED)
    read = store.read_hosts(reading, passphrase=key, also=None, legacy=False)

    originals = {host.id: host for filed in save.groups.values() for host in filed}
    loaded = {host.id: host for filed in read.groups.values() for host in filed}
    assert {host_id: attributes(host) for host_id, host in loaded.items()} == {
        host_id: attributes(host) for host_id, host in originals.items()
    }
    assert read.folders.records() == save.tree.records()
    assert dict(keys.bound) == dict(save.shortcuts)
    assert keys.unbound == {"copy_all", "find", "zoom_in"}
    assert keys.snippets == save.snippets
    assert [(each.section, each.reason, each.option) for each in read.unread] == [
        ("host 4", "NoOptionError", "user")
    ]
    assert read.unread[0].options == save.unread[0].options

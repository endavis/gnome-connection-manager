"""Tests for what `utils/store.py` reads when gcm.conf is loaded: the keys, the folders and
the hosts (#629).

`bind_snippet_keys`, `read_shortcuts`, `sync_folders`, `refile_ambiguous_hosts` and
`read_hosts` were `bind_snippet_keys`, `Wmain.add_shortcut`, `sync_folders`,
`refile_ambiguous_hosts` and the body of `Wmain.loadConfig` in app.py. Every expected value
here is what that code did with the same input, run against it at fe85872, and not read off
the store's own code; the one exception is the option count of a section that was read, which
the old code never made. The move changed no behaviour, so a test of it that is true of the
new code alone would show nothing.

Nothing here takes `app_module` or the stub of `gi`: the store is pure of both, so the weekly
mutation run reaches these tests. The passwords are real `crypto` at one round of PBKDF2, and
a minted id is counted rather than random, so that each value asserted is an exact one.
"""

from __future__ import annotations

import configparser
import textwrap
from typing import TYPE_CHECKING

import pytest

from gnome_connection_manager.utils import configfile, crypto, hosts, store
from gnome_connection_manager.utils.folders import Folder, FolderTree
from gnome_connection_manager.utils.hosts import Host
from gnome_connection_manager.utils.snippets import Snippet

if TYPE_CHECKING:
    from collections.abc import Iterator

PASSPHRASE = "the passphrase of this user"
# What a password was stored with while GCM had no key file (#599): read through `also`.
OTHER_PASSPHRASE = "the one used while GCM had no key file"


@pytest.fixture
def quick_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """PBKDF2 at one round: these tests are about which key reads a password, not about how
    slow one is to make. The cache holds a key by its secret and salt alone, so it is cleared
    on both sides of the change."""
    crypto._derive_key.cache_clear()
    monkeypatch.setattr(crypto, "_KDF_ITERATIONS", 1)
    yield
    crypto._derive_key.cache_clear()


@pytest.fixture
def minted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The ids `hosts.new_host_id` gave, which here count: minted-1, minted-2 and so on."""
    ids: list[str] = []

    def count() -> str:
        ids.append(f"minted-{len(ids) + 1}")
        return ids[-1]

    monkeypatch.setattr(hosts, "new_host_id", count)
    return ids


def parsed(text: str) -> configparser.RawConfigParser:
    """A gcm.conf as a load reads it."""
    return configfile.read_config(textwrap.dedent(text)).config


def a_table() -> list[tuple[str, list[str], str]]:
    """The commands of a load: each with the list that names it, and its default key."""
    return [
        ("save", ["save"], "CTRL+S"),
        ("open", ["open"], "CTRL+O"),
        ("find", ["find"], "CTRL+F"),
        ("tab", ["tab"], "CTRL+T"),
    ]


def names_in(table: list[tuple[str, list[str], str]]) -> dict[str, list[str]]:
    """The list that names each command of `table`."""
    return {command: name for command, name, _default in table}


# -- bind_snippet_keys ----------------------------------------------------------------------


def test_a_snippet_with_a_key_is_bound_under_it_and_one_without_is_left_out() -> None:
    keyed = Snippet("a1", "List", "ls -l", key="F6")
    unkeyed = Snippet("b2", "Who", "who")
    bound: dict[str, list[str] | Snippet] = {}

    store.bind_snippet_keys(bound, [keyed, unkeyed])

    assert list(bound) == ["F6"]
    assert bound["F6"] is keyed


def test_a_snippet_takes_the_key_of_a_command_with_its_value_and_its_place() -> None:
    save, open_, find = ["save"], ["open"], ["find"]
    bound: dict[str, list[str] | Snippet] = {"CTRL+S": save, "CTRL+O": open_, "CTRL+F": find}
    new = Snippet("a1", "Who", "who", key="F9")
    on_open = Snippet("b2", "Disk", "df -h", key="CTRL+O")

    store.bind_snippet_keys(bound, [new, on_open])

    # The command's place stays, which decides the order `[shortcuts]` is written in.
    assert list(bound) == ["CTRL+S", "CTRL+O", "CTRL+F", "F9"]
    assert bound["CTRL+O"] is on_open
    assert bound["F9"] is new
    assert bound["CTRL+S"] is save
    assert bound["CTRL+F"] is find


def test_of_two_snippets_on_one_key_the_later_in_the_library_is_bound() -> None:
    first = Snippet("a1", "List", "ls", key="F6")
    second = Snippet("b2", "Who", "who", key="F6")
    bound: dict[str, list[str] | Snippet] = {}

    store.bind_snippet_keys(bound, [first, second])

    assert bound == {"F6": second}
    assert bound["F6"] is second


# -- read_shortcuts -------------------------------------------------------------------------


def test_a_command_is_bound_to_the_very_list_it_is_given() -> None:
    table = a_table()
    names = names_in(table)

    read = store.read_shortcuts(parsed("[shortcuts]\nopen = F3\n"), table, set())

    assert list(read.bound) == ["CTRL+S", "F3", "CTRL+F", "CTRL+T"]
    # Not copies: the rest of GCM reads `command[0]` and tells a command from a snippet by
    # `isinstance(x, list)`, and holds these lists by name.
    assert read.bound["CTRL+S"] is names["save"]
    assert read.bound["F3"] is names["open"]
    assert read.bound["CTRL+F"] is names["find"]
    assert read.bound["CTRL+T"] is names["tab"]
    assert read.unbound == set()
    assert read.snippets == []
    assert read.keys == {}


def test_a_line_with_nothing_after_the_equals_gives_no_key_and_no_line_gives_the_default() -> None:
    table = a_table()
    names = names_in(table)
    config = parsed("""\
        [shortcuts]
        save =
        find =   F4
        """)

    read = store.read_shortcuts(config, table, set())

    # `save` has a line with no key, so it is unbound and has no default; `open` has no line
    # at all, so it has its default.
    assert read.unbound == {"save"}
    assert list(read.bound) == ["CTRL+O", "F4", "CTRL+T"]
    assert read.bound["CTRL+O"] is names["open"]
    assert read.bound["F4"] is names["find"]


def test_two_commands_on_one_key_the_later_wins_and_the_first_keeps_its_place() -> None:
    table = a_table()
    names = names_in(table)
    config = parsed("""\
        [shortcuts]
        save = F2
        find = F2
        """)

    read = store.read_shortcuts(config, table, set())

    assert list(read.bound) == ["F2", "CTRL+O", "CTRL+T"]
    assert read.bound["F2"] is names["find"]
    # `save` lost its key to `find` and is neither bound nor without one.
    assert read.unbound == set()


def test_a_missing_shortcuts_section_and_keys_section_are_no_error() -> None:
    table = a_table()

    read = store.read_shortcuts(configparser.RawConfigParser(), table, {"CTRL+Q"})

    assert list(read.bound) == ["CTRL+S", "CTRL+O", "CTRL+F", "CTRL+T"]
    assert (read.unbound, read.snippets, read.keys) == (set(), [], {})


def test_a_snippet_takes_the_key_of_a_command_after_the_commands_are_bound() -> None:
    table = a_table()
    names = names_in(table)
    config = parsed("""\
        [shortcuts]
        open = F3

        [snippet a1]
        name = Disk
        text = "df -h"
        key = F3

        [snippet b2]
        name = Who
        text = "who"
        key = F9

        [snippet c3]
        name = Nothing bound
        text = "true"
        """)

    read = store.read_shortcuts(config, table, set())

    disk, who, nothing = read.snippets
    assert [(s.id, s.name, s.text, s.key) for s in read.snippets] == [
        ("a1", "Disk", "df -h", "F3"),
        ("b2", "Who", "who", "F9"),
        ("c3", "Nothing bound", "true", ""),
    ]
    # `open` had F3 first; the snippet takes it, in `open`'s place, and `open` is no longer
    # in the table at all. A snippet bound first would have lost F3 to the command.
    assert list(read.bound) == ["CTRL+S", "F3", "CTRL+F", "CTRL+T", "F9"]
    assert read.bound["F3"] is disk
    assert read.bound["F9"] is who
    assert nothing not in read.bound.values()
    assert read.bound["CTRL+S"] is names["save"]
    assert read.unbound == set()


def test_the_library_is_the_snippets_of_the_file_then_the_commands_it_migrates() -> None:
    table = a_table()
    config = parsed(r"""
        [shortcuts]
        shortcut1 = F7
        command1 = echo one\ntwo
        shortcut2 = F8
        command2 = uptime
        shortcut3 = F6
        command3 = a command whose key a snippet has

        [snippet a1]
        name = List
        text = "ls -l"
        key = F6
        """)

    read = store.read_shortcuts(config, table, set())

    # A pair's snippet is named by its text's first line and has an id of its own.
    assert [(s.name, s.text, s.key) for s in read.snippets] == [
        ("List", "ls -l", "F6"),
        ("echo one", "echo one\ntwo", "F7"),
        ("uptime", "uptime", "F8"),
    ]
    assert len({s.id for s in read.snippets}) == 3
    assert read.snippets[0].id == "a1"
    assert list(read.bound)[-3:] == ["F6", "F7", "F8"]
    assert [read.bound[key] for key in ("F6", "F7", "F8")] == read.snippets


def test_of_two_pairs_on_one_key_the_later_is_migrated() -> None:
    config = parsed("""\
        [shortcuts]
        shortcut1 = F7
        command1 = first
        shortcut2 = F7
        command2 = second
        """)

    read = store.read_shortcuts(config, a_table(), set())

    assert [(s.text, s.key) for s in read.snippets] == [("second", "F7")]
    assert read.bound["F7"] is read.snippets[0]


def test_of_snippets_with_one_key_only_the_last_keeps_it() -> None:
    config = parsed("""\
        [snippet a1]
        name = One
        text = "1"
        key = F6

        [snippet b2]
        name = Two
        text = "2"
        key = F6

        [snippet c3]
        name = Three
        text = "3"
        key = F6

        [snippet d4]
        name = Four
        text = "4"
        key = F8
        """)

    read = store.read_shortcuts(config, a_table(), set())

    # The others stay in the library, with no key.
    assert [(s.id, s.key) for s in read.snippets] == [
        ("a1", ""),
        ("b2", ""),
        ("c3", "F6"),
        ("d4", "F8"),
    ]
    assert list(read.bound)[-2:] == ["F6", "F8"]
    assert read.bound["F6"] is read.snippets[2]
    assert read.bound["F8"] is read.snippets[3]


def test_a_keys_entry_on_a_bound_or_reserved_key_or_an_undecodable_one_is_left_out() -> None:
    config = parsed(r"""
        [shortcuts]
        open = F3

        [snippet a1]
        name = Disk
        text = "df -h"
        key = F9

        [keys]
        f3 = \x1bOQ
        f9 = \x1bOR
        ctrl+q = \x11
        f10 = \u20ac
        f11 = \x
        f5 =
        f4 = \x1bOS
        ctrl+f4 = a\tb
        """)

    read = store.read_shortcuts(config, a_table(), {"CTRL+Q", "F1"})

    # F3 is a command's, F9 a snippet's, CTRL+Q is reserved, `\u20ac` is no byte and `\x` no
    # escape, and F5 sends nothing. What is left is bytes, by the key's upper-cased name.
    assert read.keys == {"F4": b"\x1bOS", "CTRL+F4": b"a\tb"}


# -- sync_folders ---------------------------------------------------------------------------


def a_host(
    group: str, name: str, *, folder: str = "", position: int | None = None, host_id: str = ""
) -> Host:
    """A host with what a filing looks at: its group, folder, name and position."""
    return Host(
        group,
        name,
        "",
        f"{name}.example.com",
        "root",
        "",
        "",
        "22",
        "",
        "ssh",
        "",
        0,
        "",
        "",
        False,
        False,
        False,
        "",
        "",
        False,
        0,
        0,
        "",
        False,
        host_id,
        folder,
        position,
    )


def a_tree(*folders: tuple[str, str, str]) -> FolderTree:
    """A tree of (id, name, parent) records."""
    tree = FolderTree()
    for folder_id, name, parent in folders:
        tree.folders[folder_id] = Folder(folder_id, name, parent)
    return tree


def test_hosts_are_filed_by_their_folder_and_groups_is_rebuilt_in_place() -> None:
    tree = a_tree(("f1", "ops", ""), ("f2", "db", "f1"))
    in_folder = a_host("stale", "alpha", folder="f2")
    by_path = a_host("ops", "bravo")
    beside = a_host("ops", "charlie")
    groups = {"stale": [in_folder], "ops": [by_path, beside]}
    the_dictionary = groups

    contents = store.sync_folders(groups, tree)

    # The rest of GCM holds that very dictionary.
    assert groups is the_dictionary
    assert list(groups) == ["ops/db", "ops"]
    assert groups["ops/db"] == [in_folder]
    assert groups["ops"] == [by_path, beside]
    assert (in_folder.folder, in_folder.group) == ("f2", "ops/db")
    assert (by_path.folder, by_path.group) == ("f1", "ops")
    assert (beside.folder, beside.group) == ("f1", "ops")
    assert contents == {
        "": [tree.folders["f1"]],
        "f1": [tree.folders["f2"], by_path, beside],
        "f2": [in_folder],
    }


def test_the_folders_a_group_path_names_are_made_and_a_folder_left_empty_stays() -> None:
    tree = a_tree(("f1", "empty", ""))
    host = a_host("a/b", "alpha")
    groups = {"a/b": [host]}

    contents = store.sync_folders(groups, tree)

    assert sorted(folder.name for folder in tree.folders.values()) == ["a", "b", "empty"]
    assert groups == {"a/b": [host]}
    assert tree.path_for(host.folder) == "a/b"
    assert contents[host.folder] == [host]


def test_a_folder_that_keeps_positions_is_numbered_from_0_and_one_in_name_order_has_none() -> None:
    tree = a_tree(("f1", "arranged", ""), ("f2", "by name", ""))
    first = a_host("arranged", "zulu", folder="f1", position=0)
    far = a_host("arranged", "alpha", folder="f1", position=5)
    arrived = a_host("arranged", "mike", folder="f1")
    low = a_host("by name", "a", folder="f2", position=3)
    high = a_host("by name", "b", folder="f2", position=7)
    groups = {"arranged": [first, far, arrived], "by name": [low, high]}

    store.sync_folders(groups, tree)

    # zulu, alpha, mike is not name order, so it is kept, with no gap and a place for the host
    # that came with none. a, b is name order, so the folder goes back to sorting itself.
    assert [(h.name, h.position) for h in (first, far, arrived)] == [
        ("zulu", 0),
        ("alpha", 1),
        ("mike", 2),
    ]
    assert [(h.name, h.position) for h in (low, high)] == [("a", None), ("b", None)]


def test_an_ambiguous_folder_id_is_cleared_from_a_host_and_the_others_are_kept() -> None:
    one = a_host("a", "one", folder="x")
    two = a_host("a", "two", folder="y")
    three = a_host("b", "three", folder="x")
    four = a_host("b", "four", folder="")
    five = a_host("c", "five", folder="z")
    groups = {"a": [one, two], "b": [three, four], "c": [five]}

    store.refile_ambiguous_hosts(groups, frozenset({"x", "z"}))

    assert [h.folder for h in (one, two, three, four, five)] == ["", "y", "", "", ""]
    assert groups == {"a": [one, two], "b": [three, four], "c": [five]}


def test_no_ambiguous_folder_leaves_every_hosts_folder_as_it_is() -> None:
    one = a_host("a", "one", folder="x")
    groups = {"a": [one]}

    store.refile_ambiguous_hosts(groups, frozenset())

    assert one.folder == "x"


# -- read_hosts -----------------------------------------------------------------------------


def host_text(number: int, group: str, name: str, stored: str = "", **extra: str) -> str:
    """The text of a `[host N]` section: what a host cannot be read without, then `extra`."""
    options = {
        "group": group,
        "name": name,
        "host": f"{name}.example.com",
        "user": "root",
        "pass": stored,
        **extra,
    }
    lines = "".join(f"{option} = {value}\n" for option, value in options.items())
    return f"[host {number}]\n{lines}\n"


def read_text(text: str, *, also: str | None = None, legacy: bool = False) -> store.HostsRead:
    """`read_hosts` of a file's text, as `loadConfig` calls it."""
    return store.read_hosts(
        configfile.read_config(text), passphrase=PASSPHRASE, also=also, legacy=legacy
    )


def all_hosts(read: store.HostsRead) -> list[Host]:
    """Every host read, in the order `groups` holds them."""
    return [host for filed in read.groups.values() for host in filed]


def by_id(read: store.HostsRead) -> dict[str, Host]:
    return {host.id: host for host in all_hosts(read)}


def by_name(read: store.HostsRead) -> dict[str, Host]:
    return {host.name: host for host in all_hosts(read)}


def test_a_file_with_no_hosts_reads_as_nothing() -> None:
    read = read_text("[options]\nfont = Monospace 11\n")

    assert read.groups == {}
    assert read.folders.folders == {}
    assert read.sections == []
    assert read.unread == []
    assert read.stored == {}
    assert (read.reassigned, read.unread_texts, read.fixes, read.renamed) == (0, 0, 0, [])


def test_a_refused_host_comes_back_with_its_options_and_does_not_stop_the_others() -> None:
    read = read_text("""\
[DEFAULT]
shared = 1
spare = 2

[options]
font = Monospace 11

[host 1]
group = ops
name = alpha
host = alpha.example.com
user = root
pass =

[host 2]
group = ops
name = broken
user = root
pass = kept as it is
description = no address

[host 3]
group = ops
name = charlie
host = charlie.example.com
user = root
pass =
backspace-key = abc

[host 4]
group = ops
name = delta
host = delta.example.com
user = root
pass =
""")

    # Without [DEFAULT]'s options, which every section has; its reason is the error's class.
    no_address = configfile.UnreadHost(
        "host 2",
        {
            "group": "ops",
            "name": "broken",
            "user": "root",
            "pass": "kept as it is",
            "description": "no address",
        },
        "NoOptionError",
        "host",
    )
    not_a_number = configfile.UnreadHost(
        "host 3",
        {
            "group": "ops",
            "name": "charlie",
            "host": "charlie.example.com",
            "user": "root",
            "pass": "",
            "backspace-key": "abc",
        },
        "NotAWholeNumber",
        "backspace-key",
    )
    # In the file's order, each with the options it holds, [DEFAULT]'s two among them. The old
    # code counted them only for a refused section, in its trace line, and that count is
    # `len(options(section))` too: a section that was read has the same count now.
    assert read.sections == [
        store.HostSection("host 1", 7, None),
        store.HostSection("host 2", 7, no_address),
        store.HostSection("host 3", 8, not_a_number),
        store.HostSection("host 4", 7, None),
    ]
    assert read.unread == [no_address, not_a_number]
    assert [host.name for host in all_hosts(read)] == ["alpha", "delta"]
    assert list(read.groups) == ["ops"]
    # The refused sections have no host, so nothing of theirs is kept as a stored text.
    assert read.stored == {host.id: "" for host in all_hosts(read)}
    assert len(read.stored) == 2


def test_a_host_refused_for_an_error_that_names_no_option_has_none_to_report(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`NoOptionError` and `NotAWholeNumber`, in the test above, name the option at fault. A
    `ValueError` or an `AttributeError` does not, and the old `loadConfig` read that as an empty
    option, not as `None`."""
    real = hosts.HostUtils.load_host_from_ini

    def refuse_beta(
        config: configparser.RawConfigParser, section: str, passphrase: str, **rest: object
    ) -> Host:
        if config.get(section, "name") == "beta":
            raise ValueError("a value that is not a host")
        host: Host = real(config, section, passphrase, **rest)
        return host

    monkeypatch.setattr(hosts.HostUtils, "load_host_from_ini", staticmethod(refuse_beta))
    read = read_text(
        host_text(1, "ops", "alpha") + host_text(2, "ops", "beta") + host_text(3, "ops", "gamma")
    )

    beta = configfile.UnreadHost(
        "host 2",
        {
            "group": "ops",
            "name": "beta",
            "host": "beta.example.com",
            "user": "root",
            "pass": "",
        },
        "ValueError",
        "",
    )
    assert read.unread == [beta]
    assert read.sections[1] == store.HostSection("host 2", 5, beta)
    assert [host.name for host in all_hosts(read)] == ["alpha", "gamma"]


def test_a_repeated_id_stays_with_the_first_holder_in_the_order_of_groups_and_stored_follows(
    quick_keys: None, minted: list[str]
) -> None:
    texts = {name: crypto.encrypt(PASSPHRASE, f"pw-{name}") for name in ("a", "b", "c", "d")}
    # b, c and d repeat one id. The file has b first, but `groups` holds a, c, b and then d.
    read = read_text(
        host_text(1, "g1", "a", texts["a"], id="first")
        + host_text(2, "g2", "b", texts["b"], id="dup")
        + host_text(3, "g1", "c", texts["c"], id="dup")
        + host_text(4, "g2", "d", texts["d"], id="dup")
    )

    named = by_name(read)
    assert [host.name for host in all_hosts(read)] == ["a", "c", "b", "d"]
    assert (named["a"].id, named["c"].id, named["b"].id, named["d"].id) == (
        "first",
        "dup",
        "minted-1",
        "minted-2",
    )
    assert minted == ["minted-1", "minted-2"]
    assert read.reassigned == 2
    assert [named[name].password for name in "abcd"] == ["pw-a", "pw-b", "pw-c", "pw-d"]
    # By the id each host has now, each text as the file had it, in the file's order.
    assert read.stored == {
        "first": texts["a"],
        "minted-1": texts["b"],
        "dup": texts["c"],
        "minted-2": texts["d"],
    }
    assert list(read.stored) == ["first", "minted-1", "dup", "minted-2"]


def test_a_host_with_no_id_is_given_one_and_the_text_it_stored_is_kept_under_it(
    quick_keys: None, minted: list[str]
) -> None:
    text = crypto.encrypt(PASSPHRASE, "pw")
    without_id = host_text(1, "ops", "alpha", text)

    read = read_text(without_id)

    assert minted == ["minted-1"]
    assert [host.id for host in all_hosts(read)] == ["minted-1"]
    assert read.stored == {"minted-1": text}
    assert read.reassigned == 0


def test_names_repeated_in_a_folder_are_told_apart_in_the_files_order(minted: list[str]) -> None:
    # b and c are both `web` in `ops`. `groups` holds a, c and then b, the file b before c.
    read = read_text(
        "[folder f1]\nname = ops\nparent =\n\n"
        + host_text(1, "g1", "a", folder="f1", id="id-a")
        + host_text(2, "g2", "web", folder="f1", id="id-b")
        + host_text(3, "g1", "web", folder="f1", id="id-c")
    )

    named = by_id(read)
    assert list(read.groups) == ["ops"]
    assert [host.id for host in read.groups["ops"]] == ["id-a", "id-c", "id-b"]
    assert (named["id-a"].name, named["id-b"].name, named["id-c"].name) == ("a", "web", "web (2)")
    assert read.renamed == [(named["id-c"], "web")]
    assert minted == []


def test_the_folder_tree_is_read_repaired_and_the_repairs_are_counted() -> None:
    read = read_text(
        "[folder a1]\nname = ops\nparent =\n\n"
        "[folder b2]\nname = we/ird\nparent = a1\n\n"
        "[folder c3]\nname = lost\nparent = nowhere\n\n"
        + host_text(1, "ops/we/ird", "alpha", folder="b2", id="id-a")
    )

    assert read.fixes == 2
    assert {fid: (f.name, f.parent) for fid, f in read.folders.folders.items()} == {
        "a1": ("ops", ""),
        "b2": ("we_ird", "a1"),
        "c3": ("lost", ""),
    }
    # The host's own `group` is what its folder says now.
    assert list(read.groups) == ["ops/we_ird"]
    assert all_hosts(read)[0].folder == "b2"


def test_a_repeated_folder_id_files_its_hosts_by_their_group_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The second [folder f1] is read as a folder of its own, and `f1` is then ambiguous.
    monkeypatch.setattr(configfile, "new_folder_id", lambda taken=(): "f2")
    text = (
        "[folder f1]\nname = web\nparent =\n\n"
        "[folder f1]\nname = db\nparent =\n\n"
        + host_text(1, "db", "alpha", folder="f1", id="id-a")
        + host_text(2, "web", "bravo", folder="f1", id="id-b")
        + host_text(3, "stale", "charlie", folder="f2", id="id-c")
    )
    reading = configfile.read_config(text)
    assert reading.ambiguous_folders == frozenset({"f1"})

    read = store.read_hosts(reading, passphrase=PASSPHRASE, also=None, legacy=False)

    named = by_name(read)
    # alpha says f1, which could be either, and its group says db. charlie names f2 outright.
    assert (named["alpha"].folder, named["alpha"].group) == ("f2", "db")
    assert (named["bravo"].folder, named["bravo"].group) == ("f1", "web")
    assert (named["charlie"].folder, named["charlie"].group) == ("f2", "db")
    assert list(read.folders.folders) == ["f1", "f2"]
    assert read.fixes == 0


PASSWORD_TEXTS = ("plain", "garbled", "other", "xor", "none")


def password_file() -> tuple[str, dict[str, str]]:
    """A file of five hosts, each with its `pass` text of another kind, and those texts."""
    texts = {
        "plain": crypto.encrypt(PASSPHRASE, "secret"),
        "garbled": "not a stored password",
        "other": crypto.encrypt(OTHER_PASSPHRASE, "older"),
        "xor": crypto.encrypt_old(PASSPHRASE, "xor"),
        "none": "",
    }
    text = "".join(
        host_text(number, "ops", name, texts[name], id=name)
        for number, name in enumerate(PASSWORD_TEXTS, start=1)
    )
    return text, texts


# Each host's password, and the name of the text it could not read where it did not: by the
# passphrase and `legacy` alone, with `also`, and with the XOR a version 0 file holds.
PASSWORDS = [
    pytest.param(
        None,
        False,
        {
            "plain": ("secret", None),
            "garbled": ("", "garbled"),
            "other": ("", "other"),
            "xor": ("", "xor"),
            "none": ("", None),
        },
        3,
        id="the-passphrase-alone",
    ),
    pytest.param(
        OTHER_PASSPHRASE,
        False,
        {
            "plain": ("secret", None),
            "garbled": ("", "garbled"),
            "other": ("older", None),
            "xor": ("", "xor"),
            "none": ("", None),
        },
        2,
        id="also-reads-what-was-stored-without-a-key-file",
    ),
    pytest.param(
        None,
        True,
        {
            "plain": ("", "plain"),
            "garbled": ("", "garbled"),
            "other": ("", "other"),
            "xor": ("xor", None),
            "none": ("", None),
        },
        3,
        id="legacy-reads-xor-and-no-aes",
    ),
    pytest.param(
        OTHER_PASSPHRASE,
        True,
        {
            "plain": ("", "plain"),
            "garbled": ("", "garbled"),
            "other": ("older", None),
            "xor": ("xor", None),
            "none": ("", None),
        },
        2,
        id="both",
    ),
]


@pytest.mark.parametrize(("also", "legacy", "expected", "unread_texts"), PASSWORDS)
def test_also_and_legacy_reach_the_password_and_a_text_not_read_is_counted_and_kept(
    quick_keys: None,
    also: str | None,
    legacy: bool,
    expected: dict[str, tuple[str, str | None]],
    unread_texts: int,
) -> None:
    text, texts = password_file()

    read = read_text(text, also=also, legacy=legacy)

    named = by_name(read)
    assert {name: (host.password, host.unread_pass) for name, host in named.items()} == {
        name: (password, "" if kept is None else texts[kept])
        for name, (password, kept) in expected.items()
    }
    assert read.unread_texts == unread_texts
    # Each text as the file had it, a text that was not read and an empty one too.
    assert read.stored == texts
    assert list(read.stored) == list(PASSWORD_TEXTS)
    assert read.reassigned == 0

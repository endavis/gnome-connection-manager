"""Tests for utils/merge.py: what a save does where another GCM changed gcm.conf (#612, #668).

Two GCMs are built from the real readers a load goes through (`read_options`,
`read_shortcuts`, `read_hosts`, `state_written`, `merge.loaded`), over one file held as
`bytes`. A change is an edit of what a load fills in (a host's attributes, the folders, the
snippets, the options), and a save is the very `merge.prepare` the application calls, whose
config is rendered as `configfile.write` renders it and put back as the file. Every scenario
runs with either GCM saving first, and then both save once more with nothing changed, which
must leave the file as it is. Passwords are real `crypto` at one round of PBKDF2. An `OldGcm`
writes its whole list and never the mark, as a GCM from before the merge does, for the tests of
an older GCM beside a new one.

Nothing here takes `app_module` or the stub of `gi`: the module is pure of both, which
`tests/test_store.py` holds it to, so the weekly mutation run reaches this file.
"""

from __future__ import annotations

import base64
import configparser
import hashlib
import io
import itertools
import re
import textwrap
from typing import TYPE_CHECKING, Any

import pytest

from gnome_connection_manager.utils import (
    configfile,
    crypto,
    folders,
    hosts,
    keyfile,
    merge,
    store,
)
from gnome_connection_manager.utils import snippets as snippetlib

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterator

LOGIN = "tester"
KEY = "aes-the-key-of-these-tests"
TITLE = "Gnome Connection Manager"
# The commands of a load: each with the list that names it, and its default key.
COMMANDS = [
    ("save", ["save"], "CTRL+S"),
    ("open", ["open"], "CTRL+O"),
    ("find", ["find"], "CTRL+F"),
    ("tab", ["tab"], "CTRL+T"),
]
COMMAND_NAMES = [name for name, _list, _key in COMMANDS]
PAIR = re.compile(r"(?:shortcut|command)[0-9]+")


@pytest.fixture(autouse=True)
def quick_keys(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """PBKDF2 at one round, and the process's salt put back: these tests are about what a save
    writes, not about how slow a key is to make. The cache holds a key by its secret and salt
    alone, so it is cleared on both sides of the change."""
    crypto._derive_key.cache_clear()
    monkeypatch.setattr(crypto, "_KDF_ITERATIONS", 1)
    monkeypatch.setattr(crypto, "_process_salt", crypto._process_salt)
    yield
    crypto._derive_key.cache_clear()


# -- two GCMs and a file --------------------------------------------------------------------


class Disk:
    """gcm.conf: the bytes a save leaves, None where there is no file."""

    def __init__(self, raw: bytes | None = None) -> None:
        self.raw = raw

    def text(self) -> str:
        assert self.raw is not None
        return self.raw.decode("utf-8")


def default_values() -> dict[str, object]:
    """What `option_values()` holds before a file is read: each attribute of the table of its
    kind's empty value, as `conf` has them bar the three that are not."""
    values: dict[str, object] = {
        attr: kind() for attr, _section, _option, kind in store.CONFIG_OPTIONS
    }
    values["VERSION"] = 0
    values["COLLAPSED_FOLDER_IDS"] = None
    return values


def reading_keys(versioned: bool, keyless: bool = False) -> tuple[str, str | None]:
    return keyfile.reading_keys(LOGIN, "" if keyless else KEY, keyless, versioned)


class Gcm:
    """One GCM, as `loadConfig` and `writeConfig` leave it: the globals a load fills, a `Seen`
    and the calls a save makes. Each has a salt of its own, as a process does."""

    def __init__(self, disk: Disk, name: str = "gcm", *, keyless: bool = False) -> None:
        self.disk = disk
        self.name = name
        self.salt = hashlib.sha256(name.encode()).digest()[:16]
        self.keyless = keyless
        self.unread_hosts: list[configfile.UnreadHost] = []
        # A plain save writes the mark this gives where the file has none. Looked up as it is
        # called, so that a test can put another in `merge.new_mark`.
        self.make_mark: Callable[[], str] = lambda: merge.new_mark()
        self.load()

    # what a load does
    def load(self) -> None:
        raw = self.disk.raw
        reading = configfile.parse(raw or b"")
        config = reading.config
        read = store.read_options(config, default_values(), TITLE)
        self.values = dict(read.values)
        self.unread_options = read.settings
        keys = store.read_shortcuts(config, COMMANDS, set())
        self.shortcuts, self.unbound, self.snippets = keys.bound, keys.unbound, keys.snippets
        passphrase, also = reading_keys(self.values["VERSION"] != 0, self.keyless)
        found = store.read_hosts(
            reading, passphrase=passphrase, also=also, legacy=self.values["VERSION"] == 0
        )
        self.groups, self.folders = found.groups, found.folders
        self.unread_hosts, self.stored = found.unread, found.stored
        self.window = store.loaded_window(self.values)
        self.seen = merge.loaded(raw, self.written()[0], reading)

    def groups_hosts(self) -> Iterator[hosts.Host]:
        return (h for filed in self.groups.values() for h in filed)

    def written(self) -> tuple[store.State, list[configfile.Unread]]:
        store.sync_folders(self.groups, self.folders)
        return store.state_written(
            self.values,
            self.window,
            title=TITLE,
            version="1",
            key_problem=self.keyless,
            unread=self.unread_options,
            groups=self.groups,
            folders=self.folders,
            shortcuts=self.shortcuts,
            unbound=self.unbound,
            snippets=self.snippets,
            stored=self.stored if self.keyless else None,
        )

    # what a save does
    def encrypt(self, plain: str) -> str:
        crypto._process_salt = self.salt
        return crypto.encrypt(LOGIN + KEY, plain)

    def save(self) -> merge.Prepared:
        ours, held = self.written()
        raw = self.disk.raw
        current = configfile.parse(raw) if raw is not None and raw.strip() else None
        prepared = merge.prepare(
            self.seen,
            ours,
            current,
            raw,
            passphrases=lambda versioned: reading_keys(versioned, self.keyless),
            encrypt=self.encrypt,
            unread_hosts=self.unread_hosts,
            commands=COMMAND_NAMES,
            keyless=self.keyless,
            make_mark=self.make_mark,
        )
        buffer = io.StringIO()
        prepared.config.write(buffer)
        self.disk.raw = buffer.getvalue().encode("utf-8")
        self.seen = prepared.seen._replace(raw=self.disk.raw)
        self.unread_hosts = prepared.unread_hosts
        self.unread_options = held
        return prepared

    # changes
    def add_folder(self, name: str, parent: str = "", folder_id: str | None = None) -> str:
        folder_id = folder_id or f"F-{name}"
        self.folders.folders[folder_id] = folders.Folder(folder_id, name, parent)
        return folder_id

    def add_host(
        self,
        name: str,
        *,
        folder: str = "",
        password: str = "",
        host_id: str | None = None,
        **fields: Any,
    ) -> hosts.Host:
        path = self.folders.path_for(folder) if folder else ""
        host = hosts.Host(
            path, name, "", f"{name}.example.com", "root", password, "", "22", "", "ssh", "", "0"
        )
        host.id = host_id or f"id-{name}"
        host.folder = folder
        for field, value in fields.items():
            setattr(host, field, value)
        self.groups.setdefault(host.group, []).append(host)
        return host

    def host(self, name: str) -> hosts.Host:
        return next(h for filed in self.groups.values() for h in filed if h.name == name)

    def delete_host(self, name: str) -> None:
        gone = self.host(name)
        for filed in self.groups.values():
            if gone in filed:
                filed.remove(gone)

    def delete_folder(self, folder_id: str) -> None:
        """A folder and everything below it, its hosts too."""
        for doomed in self.folders.remove(folder_id):
            for filed in self.groups.values():
                filed[:] = [h for h in filed if h.folder != doomed]

    def place(self, name: str, beside: str, *, after: bool = False) -> None:
        """Move a host next to another in its folder, which renumbers the folder's positions."""
        contents = store.sync_folders(self.groups, self.folders)
        moved, neighbour = self.host(name), self.host(beside)
        folders.place(contents[moved.folder], moved, neighbour, after=after)

    def add_snippet(
        self, name: str, text: str, *, key: str = "", snippet_id: str | None = None
    ) -> snippetlib.Snippet:
        snippet = snippetlib.Snippet(snippet_id or f"S-{name}", name, text, key)
        self.snippets.append(snippet)
        self.rebind()
        return snippet

    def rebind(self) -> None:
        self.shortcuts = {k: v for k, v in self.shortcuts.items() if isinstance(v, list)}
        store.bind_snippet_keys(self.shortcuts, self.snippets)

    def snippet(self, name: str) -> snippetlib.Snippet:
        return next(s for s in self.snippets if s.name == name)

    def delete_snippet(self, name: str) -> None:
        self.snippets.remove(self.snippet(name))
        self.rebind()


class OldGcm(Gcm):
    """A GCM from before the merge: it writes everything it holds into the file as it stands
    less the sections a save writes, as the save of v2.3.0 does (its `carried_config`), and neither
    merges nor writes the mark, which `configfile.unwritten` leaves out with `[options]`.

    `unknown_options` are names this GCM does not know, as v2.1.1 does not know `tab-color`:
    what it writes lacks them, in each host and in `[options]` and `[window]`.
    """

    def __init__(
        self,
        disk: Disk,
        name: str = "old",
        *,
        unknown_options: Collection[str] = (),
        keyless: bool = False,
    ) -> None:
        self.unknown_options = frozenset(unknown_options)
        super().__init__(disk, name, keyless=keyless)

    def knows(self, options: dict[str, str]) -> dict[str, str]:
        return {name: text for name, text in options.items() if name not in self.unknown_options}

    def save(self) -> merge.Prepared:
        ours, held = self.written()
        records = ours.records
        ours = store.State(
            {section: self.knows(options) for section, options in ours.options.items()},
            store.Records(
                records.folders,
                {key: self.knows(record) for key, record in records.hosts.items()},
                records.kept,
                records.shortcuts,
                records.snippets,
            ),
        )
        raw = self.disk.raw
        current = configfile.parse(raw) if raw is not None and raw.strip() else None
        config = (
            configparser.RawConfigParser()
            if current is None
            else configfile.unwritten(current.config)
        )
        store.write_state(config, ours, self.unread_hosts, self.encrypt)
        buffer = io.StringIO()
        config.write(buffer)
        self.disk.raw = buffer.getvalue().encode("utf-8")
        self.unread_options = held
        return merge.Prepared(config, self.seen, self.unread_hosts, False)


def seeded(*, nested: bool = False) -> Disk:
    """A file one GCM wrote: two folders with two hosts each, and two snippets, one with a key.
    With `nested`, a folder `top` holds `mid`, which holds `deep`, and none holds a host."""
    disk = Disk()
    seed = Gcm(disk, "seed")
    web = seed.add_folder("web")
    db = seed.add_folder("db")
    if nested:
        seed.add_folder("deep", parent=seed.add_folder("mid", parent=seed.add_folder("top")))
    seed.add_host("alpha", folder=web, password="pw-alpha")
    seed.add_host("beta", folder=web, password="pw-beta")
    seed.add_host("gamma", folder=db, password="pw-gamma")
    seed.add_host("delta", folder=db, password="pw-delta")
    seed.add_snippet("List", "ls -l", key="F6")
    seed.add_snippet("Who", "who")
    seed.save()
    return disk


def pair(*, keyless: bool = False, nested: bool = False) -> tuple[Disk, Gcm, Gcm]:
    """The seeded file and two GCMs that have read it."""
    disk = seeded(nested=nested)
    return disk, Gcm(disk, "a", keyless=keyless), Gcm(disk, "b", keyless=keyless)


def in_order(first: str, a: Gcm, b: Gcm) -> None:
    """Both save, the one called `first` before the other."""
    for gcm in (a, b) if first == "a" else (b, a):
        gcm.save()


def readable(text: str) -> str:
    try:
        return crypto.decrypt(LOGIN + KEY, text)
    except crypto.DecryptionError:
        return "unreadable " + text


def snapshot(raw: bytes | None) -> dict[str, Any]:
    """A file as what it holds: each section by name, the hosts by id with the password read, so
    that an encryption which differs by its salt and IV does not tell two files apart, and the
    host numbers, which are renumbered by every save, are not looked at."""
    assert raw is not None
    config = configfile.parse(raw).config
    found: dict[str, Any] = {"hosts": {}}
    for section in config.sections():
        options = dict(config.items(section))
        if section.startswith(configfile.HOST_PREFIX):
            options["pass"] = readable(options["pass"])
            found["hosts"][options.get("id", section)] = options
        elif section == "shortcuts":
            # The pairs an older GCM reads are numbered in the order of whichever GCM saved
            # last, and mean the same in any order: a key and the text it sends.
            pairs = {k: v for k, v in options.items() if PAIR.fullmatch(k)}
            found["pairs"] = sorted(
                (pairs[f"shortcut{n}"], pairs[f"command{n}"]) for n in range(1, len(pairs) // 2 + 1)
            )
            found[section] = {k: v for k, v in options.items() if k not in pairs}
        else:
            found[section] = options
    return found


def host_names(snap: dict[str, Any]) -> list[str]:
    return sorted(host["name"] for host in snap["hosts"].values())


def settle(disk: Disk, *gcms: Gcm) -> dict[str, Any]:
    """Every GCM saves once more with nothing changed: the file must stay as it is."""
    before = snapshot(disk.raw)
    for gcm in gcms:
        gcm.save()
    assert snapshot(disk.raw) == before
    return before


def salts(raw: bytes | None) -> set[bytes]:
    """The salt of each AES password in the file."""
    assert raw is not None
    config = configfile.parse(raw).config
    found = set()
    for section in config.sections():
        if section.startswith(configfile.HOST_PREFIX):
            text = config.get(section, "pass")
            if crypto.is_marked(text):
                found.add(base64.b64decode(text[len("v2$") :])[:16])
    return found


def loaded_again(disk: Disk) -> Gcm:
    """A GCM that starts from the file as it stands: what a load makes of it."""
    return Gcm(disk, "later")


# -- the harness is what it says ------------------------------------------------------------


def test_what_a_file_holds_is_what_a_load_would_write() -> None:
    """The first claim of everything below: `read_state` reads a file in the shape a save writes,
    so that the two compare option by option."""
    disk = seeded()
    gcm = Gcm(disk, "a")
    ours, _held = gcm.written()
    theirs, refused = store.read_state(
        configfile.parse(disk.raw or b"").config,
        passphrase=LOGIN + KEY,
        also=LOGIN,
        legacy=False,
    )
    assert refused == []
    # What the file holds beyond what a load would write is the mark, which a save writes by
    # itself and `store.State` does not hold: the file's `[options]` has it, this GCM's does not.
    in_file = {section: dict(options) for section, options in theirs.options.items()}
    assert in_file["options"].pop(merge.MARK) == gcm.seen.mark
    assert gcm.seen.mark is not None
    assert merge.MARK not in ours.options["options"]
    assert in_file == ours.options
    assert theirs.records == ours.records
    assert gcm.seen.ours0 == ours
    assert gcm.seen.made_up is False
    assert host_names(snapshot(disk.raw)) == ["alpha", "beta", "delta", "gamma"]


def test_a_gcm_that_changed_nothing_saves_the_file_as_it_is() -> None:
    disk, a, _b = pair()
    before = snapshot(disk.raw)

    prepared = a.save()

    assert prepared.merged is False
    assert snapshot(disk.raw) == before


def test_each_gcm_has_a_salt_of_its_own() -> None:
    disk, a, b = pair()
    a.save()
    only_a = salts(disk.raw)
    b.save()
    assert len(only_a) == 1
    assert salts(disk.raw) == {b.salt}


# -- a host added in each, and other changes that do not meet -------------------------------


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_host_added_in_each_stays(first: str) -> None:
    disk, a, b = pair()
    a.add_host("epsilon", folder="F-web", password="pw-e")
    b.add_host("zeta", folder="F-db", password="pw-z")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert host_names(snap) == ["alpha", "beta", "delta", "epsilon", "gamma", "zeta"]
    assert snap["hosts"]["id-epsilon"]["pass"] == "pw-e"
    assert snap["hosts"]["id-zeta"]["pass"] == "pw-z"
    assert snap["hosts"]["id-zeta"]["group"] == "db"


@pytest.mark.parametrize("first", ["a", "b"])
def test_two_fields_of_one_host_changed_one_in_each_both_stay(first: str) -> None:
    disk, a, b = pair()
    a.host("alpha").description = "from a"
    b.host("alpha").user = "bob"

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert snap["hosts"]["id-alpha"]["description"] == "from a"
    assert snap["hosts"]["id-alpha"]["user"] == "bob"
    assert snap["hosts"]["id-alpha"]["pass"] == "pw-alpha"


@pytest.mark.parametrize(("first", "wins"), [("a", "b.example"), ("b", "a.example")])
def test_the_same_field_changed_in_both_keeps_the_later_save(first: str, wins: str) -> None:
    disk, a, b = pair()
    a.host("alpha").host = "a.example"
    b.host("alpha").host = "b.example"

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert snap["hosts"]["id-alpha"]["host"] == wins


@pytest.mark.parametrize("first", ["a", "b"])
def test_an_edit_wins_over_a_deletion(first: str) -> None:
    disk, a, b = pair()
    a.delete_host("beta")
    b.host("beta").description = "kept by an edit"

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert host_names(snap) == ["alpha", "beta", "delta", "gamma"]
    assert snap["hosts"]["id-beta"]["description"] == "kept by an edit"


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_reordering_does_not_bring_back_a_deleted_host(first: str) -> None:
    """Moving one host renumbers its neighbours, which is no edit of them."""
    disk, a, b = pair()
    a.delete_host("beta")
    b.place("alpha", "beta", after=True)

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert host_names(snap) == ["alpha", "delta", "gamma"]


@pytest.mark.parametrize("first", ["a", "b"])
def test_two_reorderings_lose_no_host(first: str) -> None:
    disk, a, b = pair()
    a.place("alpha", "beta", after=True)
    b.place("gamma", "delta", after=True)

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert host_names(snap) == ["alpha", "beta", "delta", "gamma"]
    later = loaded_again(disk)
    assert sorted(h.name for filed in later.groups.values() for h in filed) == host_names(snap)


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_folder_renamed_and_a_host_added_to_it(first: str) -> None:
    disk, a, b = pair()
    a.folders.rename("F-web", "www")
    b.add_host("epsilon", folder="F-web", password="pw-e")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert snap["folder F-web"]["name"] == "www"
    assert snap["hosts"]["id-epsilon"]["folder"] == "F-web"
    # The group follows from the folders as merged, never from what either GCM held.
    assert snap["hosts"]["id-epsilon"]["group"] == "www"
    assert snap["hosts"]["id-alpha"]["group"] == "www"


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_folder_deleted_and_a_host_added_to_it_stays_with_its_host(first: str) -> None:
    disk, a, b = pair()
    a.delete_folder("F-db")
    b.add_host("epsilon", folder="F-db", password="pw-e")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert "folder F-db" in snap
    assert host_names(snap) == ["alpha", "beta", "epsilon"]
    assert snap["hosts"]["id-epsilon"]["group"] == "db"


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_snippet_with_a_key_in_each_stays_with_its_pair(first: str) -> None:
    disk, a, b = pair()
    a.add_snippet("Disk", "df -h", key="F7")
    b.add_snippet("Mem", "free -m", key="F8")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    snippets = {s["name"]: s for name, s in snap.items() if name.startswith("snippet ")}
    assert sorted(snippets) == ["Disk", "List", "Mem", "Who"]
    assert [snippets[n].get("key") for n in ("Disk", "List", "Mem", "Who")] == [
        "F7",
        "F6",
        "F8",
        None,
    ]
    assert snap["pairs"] == [("F6", "ls -l"), ("F7", "df -h"), ("F8", "free -m")]


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_password_changed_in_one_and_another_field_of_that_host_in_the_other(first: str) -> None:
    disk, a, b = pair()
    a.host("alpha").password = "new-secret"
    b.host("alpha").description = "from b"

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert snap["hosts"]["id-alpha"]["pass"] == "new-secret"
    assert snap["hosts"]["id-alpha"]["description"] == "from b"
    assert snap["hosts"]["id-beta"]["pass"] == "pw-beta"


@pytest.mark.parametrize("first", ["a", "b"])
def test_two_saves_in_turn_leave_one_salt_in_the_file(first: str) -> None:
    disk, a, b = pair()
    a.host("alpha").description = "from a"
    b.host("beta").description = "from b"

    in_order(first, a, b)

    assert salts(disk.raw) == {(b if first == "a" else a).salt}
    settle(disk, a, b)
    assert len(salts(disk.raw)) == 1


@pytest.mark.parametrize("first", ["a", "b"])
def test_an_option_changed_in_each_section_of_the_options(first: str) -> None:
    disk, a, b = pair()
    a.values["FONT"] = "Mono 12"
    b.values["BUFFER_LINES"] = 4000
    b.window = b.window._replace(panel_width=321)

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert snap["options"]["font"] == "Mono 12"
    assert snap["options"]["buffer-lines"] == "4000"
    assert snap["window"]["left-panel-width"] == "321"


@pytest.mark.parametrize("first", ["a", "b"])
def test_an_import_replaces_the_list_but_keeps_a_host_added_there(first: str) -> None:
    """Every host this GCM had is deleted here, and the ones the import brings are added."""
    disk, a, b = pair()
    for name in ("alpha", "beta", "gamma", "delta"):
        a.delete_host(name)
    a.add_host("imported", folder="F-web", password="pw-i")
    b.add_host("epsilon", folder="F-web", password="pw-e")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert host_names(snap) == ["epsilon", "imported"]


# -- passwords neither GCM can read ----------------------------------------------------------

FOREIGN = "the key of somebody else"


def seeded_unreadable() -> Disk:
    """The seeded file, where gamma's and delta's passwords are texts nobody here can read."""
    disk = Disk()
    seed = Gcm(disk, "seed")
    web = seed.add_folder("web")
    db = seed.add_folder("db")
    seed.add_host("alpha", folder=web, password="pw-alpha")
    seed.add_host("gamma", folder=db)
    seed.add_host("delta", folder=db)
    for name in ("gamma", "delta"):
        host = seed.host(name)
        host.unread_pass = crypto.encrypt(FOREIGN, f"pw-{name}")
    seed.save()
    return disk


def pass_text(disk: Disk, name: str) -> str:
    config = configfile.parse(disk.raw or b"").config
    return next(
        config.get(s, "pass")
        for s in config.sections()
        if s.startswith(configfile.HOST_PREFIX) and config.get(s, "name") == name
    )


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_password_nobody_can_read_that_changed_there_is_not_written_over(first: str) -> None:
    """Two texts that read as no password are not equal for it: the one the other GCM wrote
    stays, and the old one, which this GCM still holds, does not replace it."""
    disk = seeded_unreadable()
    a, b = Gcm(disk, "a"), Gcm(disk, "b")
    assert a.host("gamma").password == ""
    newer = crypto.encrypt("another key still", "newer")
    old_gamma = pass_text(disk, "gamma")
    # Another GCM, which holds the key to gamma's text, writes a new one.
    disk.raw = (disk.raw or b"").replace(old_gamma.encode(), newer.encode())
    a.host("alpha").description = "changed in a"
    b.host("alpha").user = "bob"

    in_order(first, a, b)

    assert pass_text(disk, "gamma") == newer
    assert pass_text(disk, "delta") == b.host("delta").unread_pass
    snap = settle(disk, a, b)
    assert snap["hosts"]["id-gamma"]["pass"] == "unreadable " + newer


def test_a_password_nobody_can_read_is_kept_as_it_is_by_a_save_that_merges() -> None:
    disk = seeded_unreadable()
    a, b = Gcm(disk, "a"), Gcm(disk, "b")
    kept = pass_text(disk, "gamma")
    b.host("alpha").description = "from b"
    b.save()
    a.host("alpha").user = "bob"

    prepared = a.save()

    assert prepared.merged is True
    assert pass_text(disk, "gamma") == kept
    assert pass_text(disk, "delta") == a.host("delta").unread_pass


@pytest.mark.parametrize("first", ["keyed", "keyless"])
def test_while_there_is_no_key_a_text_the_other_gcm_wrote_stays(first: str) -> None:
    """With no key every `pass` is a text written as it is, so a password the GCM with the key
    changed stays where it is, and nothing this one holds writes over it."""
    disk = seeded()
    keyless = Gcm(disk, "keyless", keyless=True)
    keyed = Gcm(disk, "keyed")
    keyed.host("alpha").password = "new-secret"
    keyless.values["FONT"] = "Mono 12"

    for gcm in (keyed, keyless) if first == "keyed" else (keyless, keyed):
        gcm.save()

    snap = settle(disk, keyed)
    assert snap["hosts"]["id-alpha"]["pass"] == "new-secret"
    assert snap["hosts"]["id-beta"]["pass"] == "pw-beta"
    assert snap["options"]["font"] == "Mono 12"


def test_while_there_is_no_key_the_version_the_other_gcm_wrote_stays() -> None:
    """`version` says how the passwords are written, and `theirs` wrote them: kept with them."""
    disk = seeded()
    keyless = Gcm(disk, "keyless", keyless=True)
    keyless.values["FONT"] = "Mono 12"
    text = disk.text().replace("version = 1\n", "version = 2\n")
    assert "version = 2" in text
    disk.raw = text.encode()

    keyless.save()

    assert snapshot(disk.raw)["options"]["version"] == "2"
    assert snapshot(disk.raw)["options"]["font"] == "Mono 12"


def test_the_version_is_ours_while_there_is_a_key() -> None:
    disk, a, _b = pair()
    a.values["FONT"] = "Mono 12"
    disk.raw = disk.text().replace("version = 1\n", "version = 2\n").encode()

    a.save()

    assert snapshot(disk.raw)["options"]["version"] == "1"


def test_a_file_is_read_by_its_own_version() -> None:
    """After a start on a file with no `version`, `conf.VERSION` stays 0 all session: the file
    another GCM writes now has one, and a file an older GCM writes does not, each its own."""
    disk, a, _b = pair()
    xor = "\n".join(line for line in disk.text().split("\n") if not line.startswith("version = "))
    texts = {name: f"pw-{name}" for name in ("alpha", "beta", "gamma", "delta")}
    config = configfile.parse(xor.encode()).config
    for section in config.sections():
        if section.startswith(configfile.HOST_PREFIX):
            plain = texts[config.get(section, "name")]
            old = crypto.encrypt_old(reading_keys(False)[0], plain)
            xor = xor.replace(config.get(section, "pass"), old)
    assert "version" not in xor
    disk.raw = xor.encode()
    a.host("alpha").description = "from a"

    prepared = a.save()

    assert prepared.merged is True
    snap = snapshot(disk.raw)
    assert snap["options"]["version"] == "1"
    assert {h["name"]: h["pass"] for h in snap["hosts"].values()} == texts
    assert snap["hosts"]["id-alpha"]["description"] == "from a"


# -- options this GCM does not know (#668) ---------------------------------------------------

UNKNOWN = {
    "options": "future-option",
    "window": "future-window",
    "shortcuts": "future-shortcut",
    "folder F-web": "future-folder",
    "snippet S-List": "future-snippet",
}


def with_unknown_options(disk: Disk) -> None:
    """The seeded file as a newer GCM would have written it: an option of its own in each kind
    of section this GCM writes."""
    text = disk.text()
    for section, option in UNKNOWN.items():
        assert f"[{section}]\n" in text
        text = text.replace(f"[{section}]\n", f"[{section}]\n{option} = {option}-value\n", 1)
    disk.raw = text.encode()


def unknown_options_of(snap: dict[str, Any]) -> dict[str, str | None]:
    return {section: snap.get(section, {}).get(option) for section, option in UNKNOWN.items()}


STAY = {section: f"{option}-value" for section, option in UNKNOWN.items()}


def test_an_option_no_gcm_here_knows_stays_through_a_save_of_one_gcm_alone() -> None:
    disk, a, _b = pair()
    with_unknown_options(disk)
    a = Gcm(disk, "a")
    a.values["FONT"] = "Mono 12"

    prepared = a.save()

    assert prepared.merged is False
    assert unknown_options_of(snapshot(disk.raw)) == STAY
    assert snapshot(disk.raw)["options"]["font"] == "Mono 12"


@pytest.mark.parametrize("first", ["a", "b"])
def test_an_option_no_gcm_here_knows_stays_through_a_merge(first: str) -> None:
    disk, _a, _b = pair()
    with_unknown_options(disk)
    a, b = Gcm(disk, "a"), Gcm(disk, "b")
    a.values["FONT"] = "Mono 12"
    b.host("alpha").description = "from b"

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert unknown_options_of(snap) == STAY
    assert snap["options"]["font"] == "Mono 12"
    assert snap["hosts"]["id-alpha"]["description"] == "from b"


def test_an_option_the_other_gcm_added_stays_and_one_it_dropped_goes() -> None:
    """Rule 4: where nothing here knows an option the file's value stands, so an option the
    other GCM added is kept and one it dropped, as an older GCM does, is dropped as an edit."""
    disk, _a, _b = pair()
    with_unknown_options(disk)
    a = Gcm(disk, "a")
    a.values["FONT"] = "Mono 12"
    disk.raw = (
        disk.text()
        .replace("future-option = future-option-value\n", "")
        .replace("[window]\n", "[window]\nanother-window = 1\n", 1)
        .encode()
    )

    a.save()

    snap = snapshot(disk.raw)
    assert "future-option" not in snap["options"]
    assert snap["window"]["another-window"] == "1"
    assert snap["window"]["future-window"] == "future-window-value"


@pytest.mark.parametrize("merging", [False, True])
def test_the_unknown_options_of_a_deleted_folder_and_snippet_go_with_it(merging: bool) -> None:
    disk, _a, _b = pair()
    with_unknown_options(disk)
    a, b = Gcm(disk, "a"), Gcm(disk, "b")
    a.delete_folder("F-web")
    a.delete_snippet("List")
    if merging:
        b.values["FONT"] = "Mono 12"
        b.save()

    a.save()

    snap = snapshot(disk.raw)
    assert "folder F-web" not in snap
    assert "snippet S-List" not in snap
    assert snap["options"]["future-option"] == "future-option-value"
    assert snap["shortcuts"]["future-shortcut"] == "future-shortcut-value"


def test_an_option_a_save_leaves_out_on_purpose_does_not_come_back() -> None:
    """A folder's `position` and `tab-color`, and a snippet's `key`, `folder` and `description`,
    are written only where set. They are options this GCM knows, so one cleared stays cleared."""
    disk = Disk()
    seed = Gcm(disk, "seed")
    web = seed.add_folder("web")
    seed.folders.folders[web].tab_color = "#aabbcc"
    seed.add_host("alpha", folder=web)
    seed.add_host("beta", folder=web)
    seed.place("beta", "alpha")
    seed.add_snippet("List", "ls", key="F6")
    seed.snippet("List").folder = "tools"
    seed.snippet("List").description = "lists"
    seed.save()
    assert "tab-color" in disk.text()
    assert "position" in disk.text()
    a = Gcm(disk, "a")

    a.folders.folders[web].tab_color = ""
    a.host("beta").position = None
    a.snippet("List").key = ""
    a.snippet("List").folder = ""
    a.snippet("List").description = ""
    a.rebind()
    a.save()

    snap = snapshot(disk.raw)
    assert "tab-color" not in snap["folder F-web"]
    assert set(snap["snippet S-List"]) == {"name", "text"}


def test_an_option_a_save_leaves_out_stays_out_where_the_save_merges() -> None:
    disk = Disk()
    seed = Gcm(disk, "seed")
    web = seed.add_folder("web")
    seed.folders.folders[web].tab_color = "#aabbcc"
    seed.add_host("alpha", folder=web)
    seed.add_snippet("List", "ls", key="F6")
    seed.save()
    a, b = Gcm(disk, "a"), Gcm(disk, "b")
    a.folders.folders[web].tab_color = ""
    a.snippet("List").key = ""
    a.rebind()
    b.values["FONT"] = "Mono 12"
    b.save()

    a.save()

    snap = snapshot(disk.raw)
    assert "tab-color" not in snap["folder F-web"]
    assert "key" not in snap["snippet S-List"]
    assert snap["options"]["font"] == "Mono 12"


def test_an_option_only_inherited_from_default_is_not_carried() -> None:
    config = configfile.parse(b"[DEFAULT]\nmystery = 1\n[options]\nfont = x\nown = 2\n").config

    carried = merge.carried_options(config, COMMAND_NAMES)

    assert carried == {"options": {"own": "2"}}


def test_a_command_whose_key_a_snippet_has_gets_no_line_and_is_not_carried_back() -> None:
    """The snippet takes the key `open` has by default, so the save writes no line for `open`.
    The file's old `open` line is a command this GCM knows, not an option it does not."""
    disk = Disk()
    seed = Gcm(disk, "seed")
    seed.add_snippet("Open", "xdg-open .", key="CTRL+O")
    seed.save()
    assert "open =" not in disk.text()
    disk.raw = disk.text().replace("[shortcuts]\n", "[shortcuts]\nopen = CTRL+O\n", 1).encode()
    a = Gcm(disk, "a")
    a.values["FONT"] = "Mono 12"

    a.save()

    assert "open" not in snapshot(disk.raw)["shortcuts"]
    assert merge.carried_options(configfile.parse(disk.raw).config, COMMAND_NAMES) == {}


def test_what_a_save_writes_by_choice_is_never_carried() -> None:
    config = configfile.parse(
        b"[shortcuts]\nsave = CTRL+S\nshortcut1 = F6\ncommand1 = ls\nshortcut12 = F7\n"
        b"command12 = who\nmine = CTRL+M\n"
    ).config

    assert merge.carried_options(config, COMMAND_NAMES) == {"shortcuts": {"mine": "CTRL+M"}}


def test_a_section_a_save_did_not_write_takes_no_carried_option() -> None:
    new = configparser.RawConfigParser()
    new.add_section("folder F1")
    new.set("folder F1", "name", "web")

    merge.carry(new, {"folder F1": {"extra": "1"}, "folder F2": {"extra": "2"}})

    assert dict(new.items("folder F1")) == {"name": "web", "extra": "1"}
    assert new.sections() == ["folder F1"]


def test_carry_leaves_an_option_the_save_wrote_as_it_is() -> None:
    new = configparser.RawConfigParser()
    new.add_section("options")
    new.set("options", "font", "mine")

    merge.carry(new, {"options": {"font": "theirs", "extra": "1"}})

    assert dict(new.items("options")) == {"font": "mine", "extra": "1"}


def test_each_retired_name_is_one_a_load_reads() -> None:
    """An option GCM gave up on purpose is not carried, which is only right while a load still
    reads it: otherwise it would be an option nothing knows, and be kept for ever."""
    reads = {
        "options": {
            option for _a, section, option, _k in store.CONFIG_OPTIONS if section == "options"
        },
        "window": {
            option for _a, section, option, _k in store.CONFIG_OPTIONS if section == "window"
        },
        "shortcuts": set(COMMAND_NAMES),
        "folder": set(folders.FOLDER_OPTIONS),
        "snippet": set(snippetlib.SNIPPET_OPTIONS),
    }
    for kind, names in store.RETIRED.items():
        assert kind in reads
        assert names <= reads[kind]


# -- what two sets of changes make together, read by the load as a hand merge is -------------


def names_in(gcm: Gcm) -> list[str]:
    return sorted(h.name for filed in gcm.groups.values() for h in filed)


@pytest.mark.parametrize("first", ["a", "b"])
def test_two_folders_of_one_path_are_one_folder_after_the_load_with_every_host(first: str) -> None:
    disk, a, b = pair()
    a.add_host("from-a", folder=a.add_folder("new", folder_id="F-new-a"))
    b.add_host("from-b", folder=b.add_folder("new", folder_id="F-new-b"))

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert {"folder F-new-a", "folder F-new-b"} <= set(snap)
    later = loaded_again(disk)
    assert sorted(h.name for h in later.groups["new"]) == ["from-a", "from-b"]
    assert sorted(f.name for f in later.folders.folders.values()) == ["db", "new", "web"]


@pytest.mark.parametrize("first", ["a", "b"])
def test_two_hosts_of_one_name_in_one_folder_are_told_apart_by_the_load(first: str) -> None:
    disk, a, b = pair()
    a.add_host("dup", folder="F-web", host_id="id-dup-a")
    b.add_host("dup", folder="F-web", host_id="id-dup-b")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert sorted(h["name"] for h in snap["hosts"].values()).count("dup") == 2
    later = loaded_again(disk)
    assert [n for n in names_in(later) if n.startswith("dup")] == ["dup", "dup (2)"]


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_ring_of_folders_is_cut_by_the_load_with_nothing_lost(first: str) -> None:
    disk, a, b = pair()
    a.folders.move("F-web", "F-db")
    b.folders.move("F-db", "F-web")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert (snap["folder F-web"]["parent"], snap["folder F-db"]["parent"]) == ("F-db", "F-web")
    later = loaded_again(disk)
    assert names_in(later) == ["alpha", "beta", "delta", "gamma"]
    assert set(later.folders.folders) == {"F-web", "F-db"}


@pytest.mark.parametrize("first", ["a", "b"])
def test_positions_that_repeat_or_leave_gaps_are_numbered_again_by_the_load(first: str) -> None:
    disk, a, b = pair()
    a.place("alpha", "beta", after=True)
    b.add_host("zeta", folder="F-web")
    b.place("zeta", "alpha")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert host_names(snap) == ["alpha", "beta", "delta", "gamma", "zeta"]
    later = loaded_again(disk)
    order = [h.name for h in later.folders.contents(list(later.groups_hosts()))["F-web"]]
    assert sorted(order) == ["alpha", "beta", "zeta"]
    positions = [h.position for h in later.folders.contents(list(later.groups_hosts()))["F-web"]]
    assert positions == [0, 1, 2]


@pytest.mark.parametrize("first", ["a", "b"])
def test_two_snippets_with_one_key_are_both_kept_and_one_keeps_it(first: str) -> None:
    disk, a, b = pair()
    a.add_snippet("X", "xx", key="F9")
    b.add_snippet("Y", "yy", key="F9")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert snap["snippet S-X"]["key"] == snap["snippet S-Y"]["key"] == "F9"
    later = loaded_again(disk)
    assert sorted(s.name for s in later.snippets) == ["List", "Who", "X", "Y"]
    assert sorted(s.name for s in later.snippets if s.key == "F9") in (["X"], ["Y"])


@pytest.mark.parametrize("first", ["a", "b"])
def test_two_commands_with_one_key_are_both_written(first: str) -> None:
    disk, a, b = pair()
    del a.shortcuts["CTRL+O"]
    a.shortcuts["F9"] = ["open"]
    del b.shortcuts["CTRL+F"]
    b.shortcuts["F9"] = ["find"]

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert (snap["shortcuts"]["open"], snap["shortcuts"]["find"]) == ("F9", "F9")
    loaded_again(disk)


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_command_and_a_snippet_with_one_key(first: str) -> None:
    disk, a, b = pair()
    del a.shortcuts["CTRL+O"]
    a.shortcuts["F9"] = ["open"]
    b.add_snippet("X", "xx", key="F9")

    in_order(first, a, b)

    snap = settle(disk, a, b)
    assert snap["shortcuts"]["open"] == "F9"
    assert snap["snippet S-X"]["key"] == "F9"
    later = loaded_again(disk)
    assert later.shortcuts["F9"].name == "X"


def an_older_gcms_file(disk: Disk) -> None:
    """The file as a GCM from before folders saves it: hosts with a `group` and no `folder`,
    and no folder sections."""
    text = re.sub(r"^folder = .*\n", "", disk.text(), flags=re.MULTILINE)
    text = re.sub(r"\[folder [^\]]+\]\n(?:[^\[\n].*\n)*\n?", "", text)
    assert "[folder " not in text
    assert "\nfolder = " not in text
    disk.raw = text.encode()


def test_a_host_of_theirs_with_no_folder_keeps_its_group() -> None:
    disk, a, _b = pair()
    an_older_gcms_file(disk)
    a.host("alpha").description = "from a"

    prepared = a.save()

    assert prepared.merged is True
    snap = snapshot(disk.raw)
    assert (snap["hosts"]["id-alpha"]["folder"], snap["hosts"]["id-alpha"]["group"]) == ("", "web")
    assert snap["hosts"]["id-alpha"]["description"] == "from a"
    assert "folder F-web" not in snap
    later = loaded_again(disk)
    assert sorted(h.name for h in later.groups["web"]) == ["alpha", "beta"]


def test_a_file_where_no_host_has_an_id_is_saved_plainly_and_each_host_is_there_once() -> None:
    disk, a, _b = pair()
    disk.raw = re.sub(r"^id = .*\n", "", disk.text(), flags=re.MULTILINE).encode()
    a.host("alpha").description = "from a"

    prepared = a.save()

    assert prepared.merged is False
    snap = snapshot(disk.raw)
    assert host_names(snap) == ["alpha", "beta", "delta", "gamma"]
    assert snap["hosts"]["id-alpha"]["description"] == "from a"


def two_gcms_on_a_file_without_ids() -> tuple[Disk, Gcm, Gcm]:
    disk = seeded()
    disk.raw = re.sub(r"^id = .*\n", "", disk.text(), flags=re.MULTILINE).encode()
    return disk, Gcm(disk, "a"), Gcm(disk, "b")


@pytest.mark.parametrize("first", ["a", "b"])
def test_two_loads_of_a_file_without_ids_leave_each_host_once(first: str) -> None:
    """Each makes up ids of its own, so a merge would write every host twice: a load that made
    something up saves plainly, and the other does the same after it."""
    disk, a, b = two_gcms_on_a_file_without_ids()
    assert a.seen.made_up is True
    assert b.seen.made_up is True

    in_order(first, a, b)

    snap = snapshot(disk.raw)
    assert host_names(snap) == ["alpha", "beta", "delta", "gamma"]
    assert len(snap["hosts"]) == 4
    assert (a if first == "b" else b).seen.made_up is False


def test_what_a_load_makes_up_is_not_merged_with_a_file_that_has_ids_by_now() -> None:
    disk = seeded()
    text = re.sub(r"^id = id-alpha\n", "", disk.text(), flags=re.MULTILINE)
    disk.raw = text.encode()
    a = Gcm(disk, "a")
    assert a.seen.made_up is True
    a.host("beta").description = "from a"

    prepared = a.save()

    assert prepared.merged is False
    assert host_names(snapshot(disk.raw)) == ["alpha", "beta", "delta", "gamma"]
    assert a.seen.made_up is False


def a_hand_written_host(name: str, *, host_id: str | None = None, extra: str = "") -> str:
    ident = f"id = {host_id}\n" if host_id else ""
    return f"\n[host 77]\ngroup = web\nname = {name}\nhost = {name}.example.com\nuser = root\npass =\n{ident}{extra}"


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_host_of_theirs_with_no_id_and_one_with_a_repeated_id_both_stay(first: str) -> None:
    disk, a, b = pair()
    disk.raw = (
        disk.text() + a_hand_written_host("noid") + a_hand_written_host("twin", host_id="id-alpha")
    ).encode()
    a.host("beta").description = "from a"
    b.values["FONT"] = "Mono 12"

    in_order(first, a, b)

    names = [h["name"] for h in snapshot_hosts(disk)]
    assert sorted(names) == ["alpha", "beta", "delta", "gamma", "noid", "twin"]
    assert snapshot(disk.raw)["options"]["font"] == "Mono 12"


def snapshot_hosts(disk: Disk) -> list[dict[str, str]]:
    config = configfile.parse(disk.raw or b"").config
    return [
        dict(config.items(s)) for s in config.sections() if s.startswith(configfile.HOST_PREFIX)
    ]


REFUSED = "backspace-key = not a number\n"


def count_named(disk: Disk, name: str) -> int:
    return sum(1 for h in snapshot_hosts(disk) if h["name"] == name)


@pytest.mark.parametrize("first", ["a", "b"])
def test_a_refused_section_is_written_once_by_a_save_that_merges(first: str) -> None:
    disk, _a, _b = pair()
    disk.raw = (
        disk.text() + a_hand_written_host("broken", host_id="id-broken", extra=REFUSED)
    ).encode()
    a, b = Gcm(disk, "a"), Gcm(disk, "b")
    assert [u.label for u in a.unread_hosts] == ["web/broken"]
    a.host("beta").description = "from a"
    b.host("alpha").description = "from b"

    in_order(first, a, b)

    assert count_named(disk, "broken") == 1
    assert [u.label for u in a.unread_hosts] == ["web/broken"]
    assert host_names(snapshot(disk.raw)).count("beta") == 1
    settle(disk, a, b)
    assert count_named(disk, "broken") == 1


def test_a_refused_section_is_written_once_by_a_plain_save() -> None:
    disk, _a, _b = pair()
    disk.raw = (
        disk.text() + a_hand_written_host("broken", host_id="id-broken", extra=REFUSED)
    ).encode()
    a = Gcm(disk, "a")
    a.host("beta").description = "from a"

    prepared = a.save()

    assert prepared.merged is False
    assert count_named(disk, "broken") == 1


def break_alpha(disk: Disk) -> None:
    """Another GCM's save leaves alpha's section as one this GCM cannot read."""
    config = configfile.parse(disk.raw or b"").config
    section = next(
        s
        for s in config.sections()
        if s.startswith(configfile.HOST_PREFIX) and config.get(s, "name") == "alpha"
    )
    config.set(section, "backspace-key", "not a number")
    buffer = io.StringIO()
    config.write(buffer)
    disk.raw = buffer.getvalue().encode("utf-8")


def test_a_refused_section_with_the_id_of_a_host_changed_here_is_not_written() -> None:
    disk, a, _b = pair()
    break_alpha(disk)
    a.host("alpha").description = "changed here"

    a.save()

    assert count_named(disk, "alpha") == 1
    assert snapshot(disk.raw)["hosts"]["id-alpha"]["description"] == "changed here"
    # The host as this GCM holds it, not the section it could not read.
    assert snapshot(disk.raw)["hosts"]["id-alpha"]["backspace-key"] == "0"
    assert a.unread_hosts == []


def test_a_refused_section_with_the_id_of_a_host_not_changed_here_is_written_and_the_host_is_not() -> (
    None
):
    disk, a, _b = pair()
    break_alpha(disk)
    a.host("beta").description = "changed here"

    a.save()

    assert count_named(disk, "alpha") == 1
    assert snapshot(disk.raw)["hosts"]["id-alpha"]["backspace-key"] == "not a number"
    assert [u.section for u in a.unread_hosts] == ["host 1"]
    assert a.seen.merging is True
    # And it stays once, however often this GCM saves with nothing changed.
    a.save()
    a.save()
    assert count_named(disk, "alpha") == 1


# -- the plain path and the merge path ---------------------------------------------------------


def test_one_gcm_alone_never_calls_the_merge(monkeypatch: pytest.MonkeyPatch) -> None:
    disk, a, _b = pair()

    def refuse(*args: object, **kwargs: object) -> merge.Merged:
        raise AssertionError("merge ran on the plain path")

    monkeypatch.setattr(merge, "merge", refuse)
    a.host("alpha").description = "from a"
    assert a.save().merged is False
    a.host("alpha").description = "again"
    assert a.save().merged is False
    assert snapshot(disk.raw)["hosts"]["id-alpha"]["description"] == "again"


def test_a_file_another_gcm_changed_is_merged_and_the_merge_runs_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disk, a, b = pair()
    calls: list[int] = []
    real = merge.merge

    def spy(*args: Any, **kwargs: Any) -> merge.Merged:
        calls.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(merge, "merge", spy)
    b.host("alpha").description = "from b"
    b.save()
    assert calls == []

    assert a.save().merged is True
    assert calls == [1]


@pytest.mark.parametrize("starting", ["no file", "an empty file", "a blank file"])
def test_no_file_or_an_empty_one_is_written_whole_and_never_taken_for_every_host_deleted(
    starting: str,
) -> None:
    disk, a, _b = pair()
    disk.raw = {"no file": None, "an empty file": b"", "a blank file": b"\n \n"}[starting]
    a.host("alpha").description = "from a"

    prepared = a.save()

    assert prepared.merged is False
    assert host_names(snapshot(disk.raw)) == ["alpha", "beta", "delta", "gamma"]


def test_a_gcm_without_a_seen_saves_as_it_always_did() -> None:
    disk, a, _b = pair()
    a.seen = None  # type: ignore[assignment]  # a save with no load before it
    disk.raw = disk.text().replace("pw", "pw", 1).encode()
    a.host("alpha").description = "from a"

    prepared = a.save()

    assert prepared.merged is False
    assert prepared.seen.ours0 == a.written()[0]
    assert snapshot(disk.raw)["hosts"]["id-alpha"]["description"] == "from a"


def test_after_a_save_kept_something_of_theirs_every_later_save_merges() -> None:
    disk, a, b = pair()
    b.host("beta").description = "from b"
    b.save()

    assert a.save().merged is True
    assert a.seen.merging is True
    # The file is what this GCM wrote and read last, and still it merges: memory does not hold
    # what was kept, so writing it plainly would undo it.
    again = a.save()
    assert again.merged is True
    assert snapshot(disk.raw)["hosts"]["id-beta"]["description"] == "from b"


def test_a_merge_that_kept_nothing_of_theirs_leaves_the_next_save_plain() -> None:
    disk, a, b = pair()
    b.host("beta").description = "from b"
    b.save()
    a.host("beta").description = "from a"

    assert a.save().merged is True
    # Theirs was overwritten by this GCM's own change: memory has everything the file holds.
    assert a.seen.merging is False
    assert a.save().merged is False
    assert snapshot(disk.raw)["hosts"]["id-beta"]["description"] == "from a"


def test_a_save_that_kept_theirs_does_not_undo_it_the_next_time() -> None:
    """`base` moves only for what this save wrote: after the first save `ours == ours0` and
    `theirs == base` for what was kept, and the second would write the old value back."""
    disk, a, b = pair()
    b.host("beta").description = "from b"
    b.values["FONT"] = "Mono 12"
    b.save()

    a.save()
    a.save()
    a.save()

    snap = snapshot(disk.raw)
    assert snap["hosts"]["id-beta"]["description"] == "from b"
    assert snap["options"]["font"] == "Mono 12"
    # What it keeps as the file's value is the old one, as nothing of the file's was written.
    assert a.seen.base is not None
    assert a.seen.base.records.hosts["id-beta"]["description"] == ""
    assert a.seen.base.options["options"]["font"] == ""


def test_the_base_moves_for_what_this_save_wrote() -> None:
    disk, a, b = pair()
    b.host("beta").description = "from b"
    b.save()
    a.host("alpha").user = "bob"
    a.values["FONT"] = "Mono 12"

    a.save()

    assert a.seen.base is not None
    assert a.seen.base.records.hosts["id-alpha"]["user"] == "bob"
    assert a.seen.base.options["options"]["font"] == "Mono 12"
    assert a.seen.base.records.hosts["id-beta"]["description"] == ""


def test_a_record_kept_whole_from_theirs_stays_out_of_the_base_and_a_dropped_one_leaves_it() -> (
    None
):
    disk, a, b = pair()
    b.add_host("epsilon", folder="F-web", password="pw-e")
    b.delete_host("beta")
    b.save()

    a.save()

    assert a.seen.base is not None
    assert "id-epsilon" not in a.seen.base.records.hosts
    assert "id-beta" in a.seen.base.records.hosts
    assert host_names(snapshot(disk.raw)) == ["alpha", "delta", "epsilon", "gamma"]


def test_a_merge_changes_none_of_the_states_it_is_given() -> None:
    disk, a, b = pair()
    b.add_host("epsilon", folder="F-web", password="pw-e")
    b.host("alpha").description = "from b"
    b.save()
    a.host("alpha").user = "bob"
    a.delete_host("beta")
    ours, _held = a.written()
    seen = a.seen
    before = (copy_of(ours), copy_of(seen.ours0), copy_of(seen.base))

    merge.prepare(
        seen,
        ours,
        configfile.parse(disk.raw or b""),
        disk.raw,
        passphrases=lambda versioned: reading_keys(versioned),
        encrypt=a.encrypt,
        unread_hosts=[],
        commands=COMMAND_NAMES,
    )

    assert (ours, seen.ours0, seen.base) == (before[0], before[1], before[2])


def copy_of(state: store.State | None) -> store.State | None:
    if state is None:
        return None
    records = state.records
    return store.State(
        {section: dict(texts) for section, texts in state.options.items()},
        store.Records(
            {k: dict(v) for k, v in records.folders.items()},
            {k: dict(v) for k, v in records.hosts.items()},
            dict(records.kept),
            dict(records.shortcuts),
            {k: dict(v) for k, v in records.snippets.items()},
        ),
    )


# -- made up (#612) ------------------------------------------------------------------------------


def a_load_of(text: str) -> Gcm:
    return Gcm(Disk(text.encode()), "x")


def test_a_load_that_made_nothing_up_is_not_made_up() -> None:
    disk, a, _b = pair()
    assert a.seen.made_up is False


@pytest.mark.parametrize(
    "text",
    [
        # A host with no id is given one.
        "[host 1]\ngroup =\nname = n\nhost = h\nuser = u\npass =\n",
        # A host filed by its group, in a file with no folders: the folder is made.
        "[host 1]\ngroup = a/b\nname = n\nhost = h\nuser = u\npass =\nid = h1\n",
        # A custom command becomes a snippet.
        "[shortcuts]\nshortcut1 = F5\ncommand1 = ls\n",
        # A repeated folder section is given an id while the file is parsed.
        "[folder f1]\nname = a\nparent =\n\n[folder f1]\nname = b\nparent =\n",
        # And a repeated snippet section.
        '[snippet s1]\nname = a\ntext = "a"\n\n[snippet s1]\nname = b\ntext = "b"\n',
        # A snippet whose section differs by a space from another's has its id, so it is given
        # another (#702).
        "[snippet a]\nname = one\ntext = ls\n\n[snippet a ]\nname = two\ntext = who\n",
    ],
)
def test_a_load_that_gave_the_file_what_it_does_not_hold_is_made_up(text: str) -> None:
    assert a_load_of(text).seen.made_up is True


def test_a_repeated_host_id_is_made_up_and_a_verbatim_repeat_is_not() -> None:
    twice = "[host 1]\ngroup =\nname = n\nhost = h\nuser = u\npass =\nid = same\n"
    other = "\n[host 2]\ngroup =\nname = m\nhost = h\nuser = u\npass =\nid = same\n"
    folder = "[folder f1]\nname = a\nparent =\n"
    assert (
        a_load_of(
            folder + twice.replace("group =", "group = a") + other.replace("group =", "group = a")
        ).seen.made_up
        is True
    )
    copy = "\n[folder f1]\nname = a\nparent =\n"
    assert a_load_of(folder + copy).seen.made_up is False


def test_loaded_is_what_a_load_hands_the_application() -> None:
    disk, a, _b = pair()
    reading = configfile.parse(disk.raw or b"")
    ours0, _held = a.written()

    seen = merge.loaded(disk.raw, ours0, reading)

    # The mark the file holds, which a save wrote, and no load of its own: this is the load.
    mark = merge.mark_of(reading.config)
    assert mark is not None
    assert seen == merge.Seen(disk.raw, ours0, None, False, False, mark, None)
    assert seen.start() == merge.Anchor(disk.raw, ours0, None)
    # A file with no mark, as an older GCM leaves it, has none.
    assert merge.loaded(None, ours0, configfile.parse(b"")).mark is None


# -- the store's side of it: a state written, and a file read as one -------------------------


def a_state_written(gcm: Gcm) -> tuple[store.State, list[configfile.Unread]]:
    return gcm.written()


def test_a_state_is_written_as_the_options_and_the_records_were_before_it() -> None:
    """`write_state` puts into a configuration what `write_options` and `write_records` did."""
    disk, a, _b = pair()
    a.values["FONT"] = "Mono 12"
    state, held = a.written()

    old = configparser.RawConfigParser()
    store.write_options(
        old, a.values, a.window, a.unread_options, title=TITLE, version="1", key_problem=False
    )
    store.write_records(old, state.records, [], a.encrypt)
    new = configparser.RawConfigParser()
    store.write_state(new, state, [], a.encrypt)

    assert held == []
    assert {s: dict(new.items(s)) for s in new.sections() if not s.startswith("host ")} == {
        s: dict(old.items(s)) for s in old.sections() if not s.startswith("host ")
    }
    assert new.sections() == old.sections()


def test_an_unread_option_is_put_back_in_the_state_while_its_setting_holds_the_default() -> None:
    disk, a, _b = pair()
    unread = configfile.Unread("options", "buffer-lines", "lots", 0, "ValueError")
    moved = configfile.Unread("options", "font", "a font", "was this", "ValueError")
    a.values["BUFFER_LINES"] = 0

    state, held = store.state_written(
        a.values,
        a.window,
        title=TITLE,
        version="1",
        key_problem=False,
        unread=[unread, moved],
        groups=a.groups,
        folders=a.folders,
        shortcuts=a.shortcuts,
        unbound=a.unbound,
        snippets=a.snippets,
    )

    assert state.options["options"]["buffer-lines"] == "lots"
    assert held == [unread]
    assert state.options["options"]["font"] != "a font"
    assert list(state.options["options"]).index("buffer-lines") == 1


def test_a_state_read_from_a_file_with_trouble_in_it_is_the_file_as_it_is() -> None:
    """No id is made unique, no folder repaired, no name told apart, and no value changed."""
    text = textwrap.dedent("""\
        [options]
        font = Mono 11
        mystery = 7

        [window]
        left-panel-width = 100
        mystery-window = 8

        [folder a]
        name = web
        parent =
        flavour = mint

        [folder b]
        name = web
        parent = nowhere

        [folder c]
        name = loop
        parent = d

        [folder d]
        name = loop2
        parent = c

        [host 1]
        group = web
        name = same
        host = h1
        user = u
        pass =
        id = twin
        folder = a

        [host 2]
        group = web
        name = same
        host = h2
        user = u
        pass =
        id = twin
        folder = a

        [host 3]
        group = elsewhere/deeper
        name = unfiled
        host = h3
        user = u
        pass =
        id = h3
        folder = missing

        [host 4]
        group =
        name = broken
        host = h4
        user = u
        pass =
        id = h4
        backspace-key = x

        [shortcuts]
        save = F1
        open =
        mine = CTRL+M
        shortcut1 = F6
        command1 = ls

        [snippet s1]
        name = List
        text = "ls"
        key = F6
        mood = calm
        """)
    config = configfile.parse(text.encode()).config

    state, refused = store.read_state(config, passphrase="x", also=None, legacy=False)

    records = state.records
    assert state.options["options"] == {"font": "Mono 11", "mystery": "7"}
    assert state.options["window"] == {"left-panel-width": "100", "mystery-window": "8"}
    assert records.folders["a"] == {"name": "web", "parent": "", "flavour": "mint"}
    assert records.folders["b"] == {"name": "web", "parent": "nowhere"}
    assert (records.folders["c"]["parent"], records.folders["d"]["parent"]) == ("d", "c")
    assert list(records.hosts) == ["twin", "twin 2", "h3"]
    assert [records.hosts[k]["name"] for k in records.hosts] == ["same", "same", "unfiled"]
    assert [records.hosts[k]["id"] for k in records.hosts] == ["twin", "twin", "h3"]
    # A host whose folder is none of the file's keeps the group it was written under.
    assert records.hosts["h3"]["group"] == "elsewhere/deeper"
    assert "group" not in records.hosts["twin"]
    assert [r.section for r in refused] == ["host 4"]
    assert records.shortcuts == {"save": "F1", "open": "", "mine": "CTRL+M", "snippet s1": "F6"}
    assert records.snippets["s1"] == {"name": "List", "text": '"ls"', "key": "F6", "mood": "calm"}


def test_a_state_read_leaves_out_what_a_section_only_inherits() -> None:
    config = configfile.parse(
        b"[DEFAULT]\nfont = inherited\ndeep = 1\n[options]\nbuffer-lines = 5\nfont = inherited\n"
        b"[folder a]\nname = web\nparent =\n"
    ).config

    state, _refused = store.read_state(config, passphrase="x", also=None, legacy=False)

    assert state.options["options"] == {"buffer-lines": "5"}
    assert state.records.folders == {"a": {"name": "web", "parent": ""}}
    assert store.own_options(config, "options") == {"buffer-lines": "5"}


def test_a_state_read_of_a_file_with_no_sections_is_empty() -> None:
    state, refused = store.read_state(
        configfile.parse(b"").config, passphrase="x", also=None, legacy=False
    )

    assert (state.options, refused) == ({"options": {}, "window": {}}, [])
    assert state.records == store.Records({}, {}, {}, {}, {})


def test_a_password_is_read_by_the_key_it_is_given_and_a_text_nobody_reads_is_kept() -> None:
    disk, a, _b = pair()
    config = configfile.parse(disk.raw or b"").config

    keyed, _ = store.read_state(config, passphrase=LOGIN + KEY, also=LOGIN, legacy=False)
    wrong, _ = store.read_state(config, passphrase="wrong key", also=None, legacy=False)
    keyless, _ = store.read_state(
        config, passphrase="wrong key", also=None, legacy=False, keyless=True
    )

    assert {k: r["pass"] for k, r in keyed.records.hosts.items()} == {
        "id-alpha": "pw-alpha",
        "id-beta": "pw-beta",
        "id-gamma": "pw-gamma",
        "id-delta": "pw-delta",
    }
    assert keyed.records.kept == {}
    assert {r["pass"] for r in wrong.records.hosts.values()} == {""}
    assert set(wrong.records.kept) == set(wrong.records.hosts)
    assert wrong.records.kept == keyless.records.kept
    # With no key every host's text is written as it is: the readable ones too.
    readable_keyless, _ = store.read_state(
        config, passphrase=LOGIN + KEY, also=None, legacy=False, keyless=True
    )
    assert set(readable_keyless.records.kept) == set(keyed.records.hosts)
    assert readable_keyless.records.hosts == keyed.records.hosts


def test_the_pairs_of_custom_commands_are_not_options_and_a_snippet_with_a_key_is_a_marker() -> (
    None
):
    """A pair is read by `read_shortcuts` as a command to migrate, at a load, with an id made
    up then: `read_state` takes the snippets the file holds, and no pair is an option of its."""
    config = configfile.parse(
        b"[shortcuts]\nsave = CTRL+S\nshortcut1 = F6\ncommand1 = ls -l\n"
        b'[snippet s1]\nname = Who\ntext = "who"\nkey = F7\n'
    ).config

    state, _refused = store.read_state(config, passphrase="x", also=None, legacy=False)

    assert state.records.shortcuts == {"save": "CTRL+S", "snippet s1": "F7"}
    assert list(state.records.snippets) == ["s1"]


def test_two_snippets_of_one_id_are_two_records_with_ids_of_their_own() -> None:
    """What `snippets.load` gives, `read_state` keys: the first keeps the id and the second has
    one of its own, so that a file with both can be read, merged and saved (#702)."""
    config = configfile.parse(
        b'[snippet a]\nname = x\ntext = "x"\n[snippet  a]\nname = y\ntext = "y"\n'
    ).config

    state, _refused = store.read_state(config, passphrase="x", also=None, legacy=False)

    first, second = state.records.snippets
    assert first == "a"
    assert second != "a"
    assert [record["name"] for record in state.records.snippets.values()] == ["x", "y"]


def snippet_names(disk: Disk) -> dict[str, str]:
    """The name of each snippet the file holds, by the name of its section."""
    return {
        section: options["name"]
        for section, options in snapshot(disk.raw).items()
        if section.startswith("snippet ")
    }


def test_a_second_snippet_of_one_id_added_while_gcm_runs_is_kept_with_an_id_of_its_own() -> None:
    """Another GCM, or a hand edit, adds a section whose name differs from a snippet's by a
    space. The merge reads it as a snippet of the file's that this GCM has not seen, and keeps
    it, and the next save finds it where it was written: neither changes its id (#702)."""
    disk, a, _b = pair()
    disk.raw = disk.text().encode() + b'\n[snippet  S-Who]\nname = twin\ntext = "twin"\n'
    a.host("alpha").description = "from a"

    prepared = a.save()

    assert prepared.merged is True
    assert snapshot(disk.raw)["hosts"]["id-alpha"]["description"] == "from a"
    names = snippet_names(disk)
    assert sorted(names.values()) == ["List", "Who", "twin"]
    assert names["snippet S-Who"] == "Who"
    assert "snippet  S-Who" not in names
    a.save()
    assert snippet_names(disk) == names


def test_a_save_whose_base_cannot_be_read_is_saved_as_it_was() -> None:
    """The one error a merge still gives way on (`configfile.UnreadableError`): the bytes this
    GCM read or wrote last cannot be read again, so nothing says what anybody changed. A GCM
    never writes such bytes, so the test makes them."""
    disk, a, _b = pair()
    a.seen = a.seen._replace(raw=b"a line of no section\n")
    a.host("alpha").description = "from a"

    prepared = a.save()

    assert prepared.merged is False
    assert snapshot(disk.raw)["hosts"]["id-alpha"]["description"] == "from a"


def test_made_up_names_the_ids_the_file_does_not_hold() -> None:
    disk, a, _b = pair()
    reading = configfile.parse(disk.raw or b"")
    ours0 = a.seen.ours0
    assert store.made_up(ours0, reading) is False

    for kind, key in (("hosts", "id-alpha"), ("folders", "F-web"), ("snippets", "S-List")):
        records = ours0.records
        mine = getattr(records, kind)
        changed = {**mine, "an id the file has not": mine[key]}
        if kind == "hosts":
            changed["an id the file has not"] = {**mine[key], "id": "an id the file has not"}
        made = ours0._replace(records=records._replace(**{kind: changed}))
        assert store.made_up(made, reading) is True


def test_made_up_where_the_parse_gave_a_repeated_section_an_id() -> None:
    reading = configfile.parse(
        b"[folder f1]\nname = a\nparent =\n[folder f1]\nname = b\nparent =\n"
    )
    assert reading.kept_apart == 1
    empty = merge_empty()

    assert store.made_up(empty, reading) is True
    assert store.made_up(empty, configfile.parse(b"")) is False


def merge_empty() -> store.State:
    return store.State({"options": {}, "window": {}}, store.Records({}, {}, {}, {}, {}))


# -- what a load changes, and what the merge then writes ---------------------------------------


def test_what_a_load_renumbered_is_written_as_a_save_always_wrote_it() -> None:
    """A load numbers positions again, so `ours0` is not what the file holds. Nobody else
    touched them, so rule 2 writes this GCM's numbers, as a plain save does, and the base takes
    what was written."""
    disk = Disk()
    seed = Gcm(disk, "seed")
    web = seed.add_folder("web")
    seed.add_host("alpha", folder=web)
    seed.add_host("beta", folder=web)
    seed.place("beta", "alpha")
    seed.save()
    text = (
        disk.text()
        .replace("position = 0\n", "position = 5\n")
        .replace("position = 1\n", "position = 9\n")
    )
    assert "position = 5" in text
    disk.raw = text.encode()
    a = Gcm(disk, "a")
    # Another tool changes an option and leaves the numbers as they are.
    disk.raw = disk.text().replace("font = \n", "font = Mono 9\n").encode()
    assert "font = Mono 9" in disk.text()

    prepared = a.save()

    assert prepared.merged is True
    snap = snapshot(disk.raw)
    assert (snap["hosts"]["id-beta"]["position"], snap["hosts"]["id-alpha"]["position"]) == (
        "0",
        "1",
    )
    assert snap["options"]["font"] == "Mono 9"
    assert a.seen.base is not None
    assert a.seen.base.records.hosts["id-beta"]["position"] == "0"


def test_an_option_removed_here_is_removed_from_the_base_too() -> None:
    disk, a, b = pair()
    a.snippet("List").key = ""
    a.rebind()
    b.values["FONT"] = "Mono 12"
    b.save()

    a.save()

    assert "key" not in snapshot(disk.raw)["snippet S-List"]
    assert a.seen.base is not None
    assert "key" not in a.seen.base.records.snippets["S-List"]


def test_an_option_kept_from_theirs_that_nothing_here_knows_stays_out_of_the_base() -> None:
    disk, a, b = pair()
    disk.raw = disk.text().replace("[options]\n", "[options]\nfuture-option = 1\n", 1).encode()
    b.values["FONT"] = "Mono 12"
    a.host("alpha").description = "from a"

    a.save()

    assert snapshot(disk.raw)["options"]["future-option"] == "1"
    assert a.seen.base is not None
    assert "future-option" not in a.seen.base.options["options"]


def test_the_rows_of_the_tree_are_this_gcms_whatever_the_other_saved() -> None:
    """`collapsed-folders` is the rows of the tree this GCM draws, for an older GCM to read: it
    is never merged, so the other GCM's rows do not replace them, and a base takes what is written."""
    disk, a, b = pair()
    b.window = b.window._replace(rows=["1"])
    b.save()
    a.host("alpha").description = "from a"

    a.save()
    assert snapshot(disk.raw)["window"]["collapsed-folders"] == ""
    b.values["FONT"] = "Mono 12"
    b.save()
    a.window = a.window._replace(rows=["0"])
    a.save()

    assert snapshot(disk.raw)["window"]["collapsed-folders"] == "0"
    assert a.seen.base is not None
    assert a.seen.base.options["window"]["collapsed-folders"] == "0"


def test_a_folder_deleted_with_the_folders_below_it_stays_for_a_host_added_deep_in_it() -> None:
    """Each folder a written host or folder is filed under is put back, and the parent of one put
    back is filed under another, so it goes on until the chain is whole."""
    disk, a, b = pair(nested=True)
    a.delete_folder("F-top")
    b.add_host("epsilon", folder="F-deep", password="pw-e")

    a.save()
    b.save()

    snap = settle(disk, a, b)
    assert {"folder F-top", "folder F-mid", "folder F-deep"} <= set(snap)
    assert snap["hosts"]["id-epsilon"]["group"] == "top/mid/deep"


def test_a_folder_deleted_with_the_folders_below_it_stays_for_a_host_added_there() -> None:
    disk, a, b = pair(nested=True)
    a.delete_folder("F-top")
    b.add_host("epsilon", folder="F-deep", password="pw-e")

    b.save()
    a.save()

    snap = settle(disk, a, b)
    assert {"folder F-top", "folder F-mid", "folder F-deep"} <= set(snap)
    assert snap["hosts"]["id-epsilon"]["group"] == "top/mid/deep"


def test_two_folders_put_back_for_two_hosts_both_come_back() -> None:
    disk, a, b = pair()
    a.delete_folder("F-web")
    a.delete_folder("F-db")
    b.add_host("epsilon", folder="F-web", password="pw-e")
    b.add_host("zeta", folder="F-db", password="pw-z")

    a.save()
    b.save()

    snap = snapshot(disk.raw)
    assert {"folder F-web", "folder F-db"} <= set(snap)
    assert host_names(snap) == ["epsilon", "zeta"]


def test_a_host_takes_the_group_of_its_folder_once_it_is_filed_under_one_again() -> None:
    """The group a host of `theirs` kept has no folder to follow: where this GCM files the host
    under a folder, the group is the folder's, not the one the other GCM wrote."""
    disk, a, _b = pair()
    an_older_gcms_file(disk)
    a.host("alpha").description = "from a"
    a.save()
    alpha = a.host("alpha")
    alpha.folder, alpha.group = "F-db", "db"

    a.save()

    snap = snapshot(disk.raw)
    assert (snap["hosts"]["id-alpha"]["folder"], snap["hosts"]["id-alpha"]["group"]) == (
        "F-db",
        "db",
    )
    assert "folder F-db" in snap


def test_a_password_stored_with_the_login_alone_is_read_by_the_second_key() -> None:
    """A text stored while there was no key file reads with the login name and no key (#599),
    for `theirs` and the base as for this GCM's own load: another text of the same password is
    no change of it."""
    disk, a, _b = pair()
    old = pass_text(disk, "gamma")
    disk.raw = (disk.raw or b"").replace(old.encode(), crypto.encrypt(LOGIN, "pw-gamma").encode())
    a = Gcm(disk, "a")
    assert a.host("gamma").password == "pw-gamma"
    again = crypto.encrypt(LOGIN, "pw-gamma")
    disk.raw = (disk.raw or b"").replace(pass_text(disk, "gamma").encode(), again.encode())
    a.host("beta").description = "from a"

    prepared = a.save()

    assert prepared.merged is True
    assert snapshot(disk.raw)["hosts"]["id-gamma"]["pass"] == "pw-gamma"


def test_while_there_is_no_key_a_text_this_gcm_could_read_is_still_written_as_it_is() -> None:
    disk = seeded()
    old = pass_text(disk, "gamma")
    stored = crypto.encrypt(LOGIN, "pw-gamma")
    disk.raw = (disk.raw or b"").replace(old.encode(), stored.encode())
    keyless = Gcm(disk, "keyless", keyless=True)
    assert keyless.host("gamma").password == "pw-gamma"
    disk.raw = disk.text().replace("font = \n", "font = Mono 9\n").encode()
    keyless.host("alpha").description = "from keyless"

    keyless.save()

    assert pass_text(disk, "gamma") == stored
    assert snapshot(disk.raw)["options"]["font"] == "Mono 9"


def test_while_there_is_no_key_a_text_the_other_gcm_changed_is_kept_as_it_is_too() -> None:
    """`theirs` and the base are read with each text kept, as this GCM's own load does, though
    this GCM could read the text: the password it holds would be encrypted anew, not written as
    the other GCM wrote it."""
    disk = seeded()
    old = pass_text(disk, "gamma")
    disk.raw = (disk.raw or b"").replace(old.encode(), crypto.encrypt(LOGIN, "pw-gamma").encode())
    keyless = Gcm(disk, "keyless", keyless=True)
    assert keyless.host("gamma").password == "pw-gamma"
    changed = crypto.encrypt(LOGIN, "changed-there")
    disk.raw = (disk.raw or b"").replace(pass_text(disk, "gamma").encode(), changed.encode())
    keyless.host("alpha").description = "from keyless"

    prepared = keyless.save()

    assert prepared.merged is True
    assert pass_text(disk, "gamma") == changed


def test_the_file_this_gcm_loaded_is_read_with_each_text_kept_while_there_is_no_key() -> None:
    """The base made from the old file is read as `theirs` is. A text this GCM holds that is not
    the file's, though it has not changed it, is then no change there, since the file's text is
    the base's: it stays what this GCM holds."""
    disk = seeded()
    old = pass_text(disk, "gamma")
    disk.raw = (disk.raw or b"").replace(old.encode(), crypto.encrypt(LOGIN, "pw-gamma").encode())
    keyless = Gcm(disk, "keyless", keyless=True)
    keyless.stored["id-gamma"] = "held-here"
    keyless.seen = keyless.seen._replace(ours0=keyless.written()[0])
    disk.raw = disk.text().replace("font = \n", "font = Mono 9\n").encode()

    prepared = keyless.save()

    assert prepared.merged is True
    assert pass_text(disk, "gamma") == "held-here"


def test_of_two_refused_sections_each_is_kept_by_its_own_rule() -> None:
    disk, a, _b = pair()
    break_alpha(disk)
    config = configfile.parse(disk.raw or b"").config
    section = next(
        s for s in config.sections() if s.startswith("host ") and config.get(s, "name") == "beta"
    )
    config.set(section, "backspace-key", "not a number")
    buffer = io.StringIO()
    config.write(buffer)
    disk.raw = buffer.getvalue().encode()
    a.host("alpha").description = "changed here"

    a.save()

    assert count_named(disk, "alpha") == 1
    assert count_named(disk, "beta") == 1
    assert snapshot(disk.raw)["hosts"]["id-alpha"]["description"] == "changed here"
    assert snapshot(disk.raw)["hosts"]["id-beta"]["backspace-key"] == "not a number"
    assert [u.options["name"] for u in a.unread_hosts] == ["beta"]


def test_a_gcm_that_began_with_no_file_merges_with_the_file_another_made() -> None:
    disk = Disk()
    a, b = Gcm(disk, "a"), Gcm(disk, "b")
    a.add_host("from-a", password="pw-a")
    b.add_host("from-b", password="pw-b")
    b.save()
    assert a.seen.raw is None

    prepared = a.save()

    assert prepared.merged is True
    snap = snapshot(disk.raw)
    assert host_names(snap) == ["from-a", "from-b"]
    assert settle(disk, a, b) == snap


def test_the_seen_a_save_leaves_is_what_the_caller_adopts_once_the_file_is_written() -> None:
    disk, a, b = pair()
    b.host("alpha").description = "from b"
    b.save()
    raw = disk.raw
    a.host("beta").description = "from a"
    ours, _held = a.written()
    old = a.seen

    merged = merge.prepare(
        old,
        ours,
        configfile.parse(raw or b""),
        raw,
        passphrases=reading_keys,
        encrypt=a.encrypt,
        unread_hosts=[],
        commands=COMMAND_NAMES,
    )
    plain = merge.prepare(
        None,
        ours,
        configfile.parse(raw or b""),
        raw,
        passphrases=reading_keys,
        encrypt=a.encrypt,
        unread_hosts=[],
        commands=COMMAND_NAMES,
    )

    mark = merge.mark_of(configfile.parse(raw or b"").config)
    assert mark is not None
    assert merged.merged is True
    assert merged.seen.raw == raw
    assert merged.seen.ours0 is ours
    assert merged.seen.base is not None
    assert (merged.seen.merging, merged.seen.made_up) == (True, False)
    # The file's mark, which the merge kept, and the load this GCM started from, with the base
    # that the merge read.
    assert merged.seen.mark == mark
    assert merged.seen.load is not None
    assert (merged.seen.load.raw, merged.seen.load.ours0) == (old.raw, old.ours0)
    assert merged.seen.load.base is not None
    assert plain.merged is False
    # A plain save writes the file's own mark, and is the load of the file it leaves.
    assert plain.seen == merge.Seen(raw, ours, None, False, False, mark, None)
    assert plain.unread_hosts == []
    snap = {h["name"]: h for h in snapshot_of(merged.config)}
    assert snap["alpha"]["description"] == "from b"
    assert snap["beta"]["description"] == "from a"
    assert snap["alpha"]["pass"].startswith("v2$")


def snapshot_of(config: configparser.RawConfigParser) -> list[dict[str, str]]:
    buffer = io.StringIO()
    config.write(buffer)
    return list(snapshot_hosts(Disk(buffer.getvalue().encode())))


def test_a_blank_file_is_never_taken_for_every_host_deleted_even_where_it_was_parsed() -> None:
    disk, a, _b = pair()
    ours, _held = a.written()

    prepared = merge.prepare(
        a.seen,
        ours,
        configfile.parse(b"\n \n"),
        b"\n \n",
        passphrases=reading_keys,
        encrypt=a.encrypt,
        unread_hosts=[],
        commands=COMMAND_NAMES,
    )

    assert prepared.merged is False
    assert len(prepared.config.sections()) == len(merge_free_sections(ours))


def merge_free_sections(state: store.State) -> list[str]:
    records = state.records
    return [
        *state.options,
        *(f"folder {i}" for i in records.folders),
        *(f"host {n}" for n, _ in enumerate(records.hosts, 1)),
        "shortcuts",
        *(f"snippet {i}" for i in records.snippets),
    ]


def test_a_retired_option_is_not_carried_though_no_save_writes_it(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """An option GCM gave up on purpose, which a load still reads to carry over, would be kept
    for ever as one nothing knows if it were carried."""
    monkeypatch.setattr(
        store,
        "RETIRED",
        {
            "options": frozenset({"old-option"}),
            "window": frozenset({"old-window"}),
            "shortcuts": frozenset({"old-shortcut"}),
            "folder": frozenset({"old-folder"}),
            "snippet": frozenset({"old-snippet"}),
        },
    )
    config = configfile.parse(
        b"[options]\nold-option = 1\nnew-option = 1\n[window]\nold-window = 1\n"
        b"[shortcuts]\nold-shortcut = F1\n[folder f]\nname = x\nold-folder = 1\n"
        b'[snippet s]\ntext = "x"\nold-snippet = 1\nnew-snippet = 1\n'
    ).config

    assert merge.carried_options(config, COMMAND_NAMES) == {
        "options": {"new-option": "1"},
        "snippet s": {"new-snippet": "1"},
    }


# -- merge itself, on states made by hand ------------------------------------------------------


def a_state(
    *,
    options: dict[str, str] | None = None,
    window: dict[str, str] | None = None,
    folders_: dict[str, dict[str, str]] | None = None,
    hosts_: dict[str, dict[str, str]] | None = None,
    kept: dict[str, str] | None = None,
    shortcuts: dict[str, str] | None = None,
    snippets: dict[str, dict[str, str]] | None = None,
) -> store.State:
    return store.State(
        {"options": dict(options or {}), "window": dict(window or {})},
        store.Records(folders_ or {}, hosts_ or {}, kept or {}, shortcuts or {}, snippets or {}),
    )


def a_host(name: str, folder: str = "", password: str = "") -> dict[str, str]:
    return {"name": name, "folder": folder, "pass": password}


def a_folder(name: str, parent: str = "", **more: str) -> dict[str, str]:
    return {"name": name, "parent": parent, **more}


def test_a_record_both_have_that_base_and_ours0_lack_takes_what_is_here_and_adds_what_is_there() -> (
    None
):
    ours = a_state(hosts_={"h": {**a_host("here"), "user": "u"}})
    theirs = a_state(hosts_={"h": {**a_host("there"), "extra": "x"}})

    merged = merge.merge(a_state(), a_state(), ours, theirs, commands=[])

    assert merged.state.records.hosts["h"] == {
        "name": "here",
        "folder": "",
        "pass": "",
        "user": "u",
        "extra": "x",
    }
    assert merged.state.options == {"options": {}, "window": {}}


def test_a_state_with_no_sections_at_all_is_merged_as_an_empty_one() -> None:
    bare = store.State({}, store.Records({}, {}, {}, {}, {}))

    merged = merge.merge(bare, bare, bare, bare, commands=[])

    assert merged.state.options == {"options": {}, "window": {}}


def test_the_version_is_ours_unless_there_is_no_key() -> None:
    base = a_state(options={"version": "1"})
    ours = a_state(options={"version": "1"})
    theirs = a_state(options={"version": "2"})

    with_key = merge.merge(base, base, ours, theirs, commands=[])
    no_key = merge.merge(base, base, ours, theirs, commands=[], keyless=True)

    assert with_key.state.options["options"]["version"] == "1"
    assert no_key.state.options["options"]["version"] == "2"


@pytest.mark.parametrize(
    ("ours", "theirs", "ours0", "base", "expected"),
    [
        # Ours first: it is what this GCM still holds, unchanged since it was read.
        ("o", None, "o", "b", "o"),
        # Then theirs, as the file has it: the base's record, which nobody edited since.
        (None, "t", "z", "t", "t"),
        # Then what this GCM read, and then what it knew of the file.
        (None, None, "z", "b", "z"),
        (None, None, None, "b", "b"),
    ],
)
def test_a_folder_a_kept_host_is_filed_under_comes_back_from_the_first_that_has_it(
    ours: str | None, theirs: str | None, ours0: str | None, base: str | None, expected: str
) -> None:
    """In the order ours, theirs, ours0, base. Each source gives the folder a name of its own
    where the rules above leave a record to be put back and not a record kept whole."""

    def with_folder(name: str | None, *, host: bool = False) -> store.State:
        return a_state(
            folders_={} if name is None else {"F": a_folder(name)},
            hosts_={"h": a_host("h", "F")} if host else {},
        )

    merged = merge.merge(
        with_folder(base),
        with_folder(ours0),
        with_folder(ours),
        with_folder(theirs, host=True),
        commands=[],
    )

    assert merged.state.records.folders["F"]["name"] == expected
    # Only a folder put back from ours is a record the base then holds as written.
    assert merged.base.records.folders.get("F", {}).get("name") == (
        expected if ours is not None else base
    )


def test_a_folder_put_back_from_ours_is_a_record_the_base_holds_as_written() -> None:
    old = a_folder("F", "", position="3")
    here = a_folder("F", "", position="5")
    ours = a_state(folders_={"F": here}, hosts_={"h": a_host("h", "F")})
    ours0 = a_state(folders_={"F": old})
    base = a_state(folders_={"F": old})

    merged = merge.merge(base, ours0, ours, a_state(), commands=[])

    assert merged.state.records.folders["F"] == here
    assert merged.base.records.folders["F"] == here


def test_the_commands_are_merged_and_the_markers_made_again_from_the_snippets() -> None:
    snip = {"name": "S", "text": '"x"', "key": "F6"}
    base = a_state(shortcuts={"save": "CTRL+S", "open": "CTRL+O"})
    ours = a_state(
        shortcuts={"save": "CTRL+S", "open": "CTRL+O", "snippet s": "F6"}, snippets={"s": snip}
    )
    theirs = a_state(shortcuts={"save": "F2", "open": "CTRL+O"})

    merged = merge.merge(base, base, ours, theirs, commands=["save", "open"])

    assert merged.state.records.shortcuts == {"save": "F2", "open": "CTRL+O", "snippet s": "F6"}


def test_a_command_with_no_line_here_is_not_an_option_nothing_here_knows() -> None:
    """A snippet took the key of `open`, so no line is written for it here. A line the other
    GCM has for it is a command's, merged by the rules: ours stands where nothing changed."""
    base = a_state(shortcuts={"open": "CTRL+O"})
    ours = a_state(shortcuts={})
    theirs = a_state(shortcuts={"open": "CTRL+O"})

    nothing = a_state()
    kept = merge.merge(base, nothing, ours, theirs, commands=["open"])
    unknown = merge.merge(base, nothing, ours, theirs, commands=[])

    assert "open" not in kept.state.records.shortcuts
    assert unknown.state.records.shortcuts == {"open": "CTRL+O"}


@pytest.mark.parametrize(
    ("commands", "snippets", "theirs", "ours", "expected"),
    [
        # The file's order first, a marker where the file writes its pair.
        (
            {"save": "CTRL+S", "find": "CTRL+F", "open": ""},
            {"s1": {"key": "F6"}, "s2": {}},
            ["save", "snippet s1", "find", "open"],
            ["save", "find", "open"],
            ["save", "snippet s1", "find", "open"],
        ),
        # Then what only this GCM has, in its order: a marker it made, a command it bound.
        (
            {"save": "CTRL+S", "mine": "CTRL+M"},
            {"s1": {"key": "F6"}},
            ["save"],
            ["save", "snippet s1", "mine"],
            ["save", "snippet s1", "mine"],
        ),
        # What is in both stands where the file has it.
        (
            {"save": "CTRL+S"},
            {"s1": {"key": "F6"}},
            ["snippet s1", "save"],
            ["save", "snippet s1"],
            ["snippet s1", "save"],
        ),
        # A command dropped is gone from the order, and so is the marker of a snippet without a key.
        ({"save": "CTRL+S"}, {"s1": {}}, ["open", "save", "snippet s1"], ["save"], ["save"]),
        # What neither order has comes last, as a marker the file has no pair for.
        ({"save": "CTRL+S"}, {"s1": {"key": "F6"}}, ["save"], ["save"], ["save", "snippet s1"]),
    ],
)
def test_the_order_of_shortcuts_is_the_files_and_then_what_only_ours_has(
    commands: dict[str, str],
    snippets: dict[str, dict[str, str]],
    theirs: list[str],
    ours: list[str],
    expected: list[str],
) -> None:
    written = merge.shortcuts_of(
        commands, snippets, dict.fromkeys(theirs, "x"), dict.fromkeys(ours, "x")
    )

    assert list(written) == expected
    assert written["snippet s1" if "snippet s1" in expected else "save"] in ("F6", "CTRL+S")


# -- the order of what is written (#612) --------------------------------------------------------


def order_of(raw: bytes | None) -> dict[str, list[Any]]:
    """The sequence of what a file holds, by kind: the ids of its hosts, folders and snippets
    as its sections come, and what `[shortcuts]` holds, option by option."""
    config = configfile.parse(raw or b"").config

    def ids(prefix: str) -> list[str]:
        return [s[len(prefix) :] for s in config.sections() if s.startswith(prefix)]

    return {
        "hosts": [config.get(s, "id") for s in config.sections() if s.startswith("host ")],
        "folders": ids("folder "),
        "snippets": ids("snippet "),
        "shortcuts": list(config.items("shortcuts")),
    }


def test_two_gcms_saving_in_turn_leave_the_order_of_the_file_as_it_is() -> None:
    """Each puts its own records first, if it is let: six saves in turn then gave three orders,
    with the same content. What is in the file stays where the file has it, and what a GCM adds
    follows, so that after both have added the sequence does not move again."""
    disk, a, b = pair()
    a.add_host("epsilon", folder=a.add_folder("fa"), password="pw-e")
    b.add_host("zeta", folder=b.add_folder("fb"), password="pw-z")
    a.add_snippet("Sa", "aa", key="F7")
    b.add_snippet("Sb", "bb", key="F8")
    sequences = []

    for gcm in (a, b, a, b, a, b, a):
        gcm.save()
        sequences.append(order_of(disk.raw))

    assert sequences[1:] == [sequences[1]] * 6
    final = sequences[-1]
    assert sorted(final["hosts"]) == [
        "id-alpha",
        "id-beta",
        "id-delta",
        "id-epsilon",
        "id-gamma",
        "id-zeta",
    ]
    assert sorted(final["folders"]) == ["F-db", "F-fa", "F-fb", "F-web"]
    assert sorted(final["snippets"]) == ["S-List", "S-Sa", "S-Sb", "S-Who"]
    assert [k for k, _v in final["shortcuts"] if k.startswith("shortcut")] == [
        "shortcut1",
        "shortcut2",
        "shortcut3",
    ]
    # The seed's own order is where the file had it, and each GCM's records follow it.
    assert final["hosts"][:4] == ["id-alpha", "id-beta", "id-gamma", "id-delta"]
    assert snapshot(disk.raw) == settle(disk, a, b)


def test_what_this_gcm_added_follows_what_the_file_has_in_the_file_s_order() -> None:
    disk, a, b = pair()
    b.add_host("zeta", folder="F-db", password="pw-z")
    b.delete_host("alpha")
    b.save()
    a.add_host("epsilon", folder="F-web", password="pw-e")
    a.add_folder("fa")

    a.save()

    # The file's hosts in its order, beta before gamma before delta before zeta, then a's own.
    assert order_of(disk.raw)["hosts"] == [
        "id-beta",
        "id-gamma",
        "id-delta",
        "id-zeta",
        "id-epsilon",
    ]
    assert order_of(disk.raw)["folders"] == ["F-web", "F-db", "F-fa"]


def test_a_folder_put_back_takes_its_place_in_the_file_s_order() -> None:
    disk, a, b = pair()
    a.delete_folder("F-web")
    b.add_host("epsilon", folder="F-web", password="pw-e")
    b.save()

    a.save()

    assert order_of(disk.raw)["folders"] == ["F-web", "F-db"]


def test_the_options_of_a_record_keep_this_gcms_order_and_then_the_files() -> None:
    ours = a_state(hosts_={"h": {"name": "n", "folder": "", "pass": ""}})
    theirs = a_state(hosts_={"h": {"zz-extra": "1", "pass": "", "name": "n", "folder": ""}})

    merged = merge.merge(a_state(), a_state(), ours, theirs, commands=[])

    assert list(merged.state.records.hosts["h"]) == ["name", "folder", "pass", "zz-extra"]


def test_a_marker_stands_where_the_file_writes_its_pair() -> None:
    config = configfile.parse(
        b"[shortcuts]\nsave = CTRL+S\nshortcut1 = F6\ncommand1 = ls\nopen =\n"
        b"shortcut2 = F7\ncommand2 = who\nfind = CTRL+F\nshortcut3 = F9\ncommand3 = an older gcm's\n"
        b'[snippet a]\nname = A\ntext = "ls"\nkey = F6\n[snippet b]\nname = B\ntext = "who"\nkey = F7\n'
        b'[snippet c]\nname = C\ntext = "c"\nkey = F5\n'
    ).config

    state, _refused = store.read_state(config, passphrase="x", also=None, legacy=False)

    # The pair of an older GCM's command, which no snippet has the key of, is no option and no marker.
    assert list(state.records.shortcuts.items()) == [
        ("save", "CTRL+S"),
        ("snippet a", "F6"),
        ("open", ""),
        ("snippet b", "F7"),
        ("find", "CTRL+F"),
        ("snippet c", "F5"),
    ]


def test_two_snippets_of_one_key_each_have_the_marker_of_a_pair() -> None:
    config = configfile.parse(
        b"[shortcuts]\nshortcut1 = F6\ncommand1 = a\nshortcut2 = F6\ncommand2 = b\n"
        b'[snippet a]\nname = A\ntext = "a"\nkey = F6\n[snippet b]\nname = B\ntext = "b"\nkey = F6\n'
    ).config

    state, _refused = store.read_state(config, passphrase="x", also=None, legacy=False)

    assert list(state.records.shortcuts) == ["snippet a", "snippet b"]


# -- the base, and what it holds as the file had it ----------------------------------------------


def test_an_option_removed_both_here_and_there_is_forgotten_by_the_base() -> None:
    """The next time it is added, by whoever, its value is a change and not what the base holds."""
    base = a_state(
        options={"font": "x", "term": "t"},
        snippets={"s": {"name": "S", "text": '"x"', "key": "F6"}},
    )
    ours0 = a_state(
        options={"font": "x"},
        snippets={"s": {"name": "S", "text": '"x"', "key": "F6", "folder": "f"}},
    )
    ours = a_state(options={}, snippets={"s": {"name": "S", "text": '"x"'}})
    theirs = a_state(options={}, snippets={"s": {"name": "S", "text": '"x"'}})

    merged = merge.merge(base, ours0, ours, theirs, commands=[])

    assert "font" not in merged.state.options["options"]
    assert "font" not in merged.base.options["options"]
    # The base had no `folder`, which ours0 did and ours does not: nothing to forget, and no error.
    assert merged.base.records.snippets["s"] == {"name": "S", "text": '"x"'}
    assert merged.base.options["options"] == {"term": "t"}


def test_an_empty_app_title_is_written_as_the_title_by_a_save_that_merges() -> None:
    """A load puts the title where the file has none, so `ours0` is not what the file holds, and
    where nobody else touched that option rule 2 writes this GCM's, as a plain save does."""
    disk = seeded()
    disk.raw = re.sub(r"^app-title = .*$", "app-title = ", disk.text(), flags=re.MULTILINE).encode()
    assert "app-title = \n" in disk.text()
    a = Gcm(disk, "a")
    disk.raw = disk.text().replace("font = \n", "font = Mono 9\n").encode()

    a.save()

    assert snapshot(disk.raw)["options"]["app-title"] == TITLE
    assert snapshot(disk.raw)["options"]["font"] == "Mono 9"


def test_the_base_holds_a_password_as_this_gcm_wrote_it_or_as_the_file_had_it() -> None:
    disk, a, b = pair()
    a.host("alpha").password = "new-secret"
    b.host("beta").password = "from-b"
    b.save()

    a.save()

    assert a.seen.base is not None
    hosts_ = a.seen.base.records.hosts
    assert hosts_["id-alpha"]["pass"] == "new-secret"
    # Kept from theirs, so the base keeps what the file had before.
    assert hosts_["id-beta"]["pass"] == "pw-beta"
    assert snapshot(disk.raw)["hosts"]["id-beta"]["pass"] == "from-b"


def test_a_host_the_base_holds_only_in_part_is_left_out_of_it() -> None:
    mine = store.Records({}, {"a": {"name": "a", "pass": "x"}}, {}, {}, {})
    views = {
        "none": {"name": "n"},
        "other": {"name": "o", "pass": "plain:zzz"},
        "a": {"name": "a", "pass": merge.pass_unit(mine, "a")},
    }

    hosts_, kept = merge.hosts_from(views, mine)

    assert hosts_ == {"a": {"name": "a", "pass": "x"}}
    assert kept == {}


def test_a_password_taken_from_theirs_keeps_in_the_base_the_one_the_base_held() -> None:
    """Where this GCM's own is not the base's though it has not changed it, as one a load made
    can be, the base keeps what it held, which only the base can give back."""
    base = a_state(hosts_={"h": a_host("h", password="in-the-file")})
    ours = a_state(hosts_={"h": a_host("h", password="as-loaded")})
    theirs = a_state(hosts_={"h": a_host("h", password="from-there")})

    merged = merge.merge(base, ours, ours, theirs, commands=[])

    assert merged.state.records.hosts["h"]["pass"] == "from-there"
    assert merged.base.records.hosts["h"]["pass"] == "in-the-file"


def test_a_host_is_viewed_with_the_password_a_save_would_write_as_its_pass() -> None:
    records = store.Records(
        {},
        {"h": {"name": "h", "pass": "typed"}, "k": {"name": "k", "pass": ""}},
        {"k": "t"},
        {},
        {},
    )

    assert merge.host_view(records, "h") == {"name": "h", "pass": merge.pass_unit(records, "h")}
    assert merge.host_view(records, "k") == {"name": "k", "pass": merge.pass_unit(records, "k")}


def test_a_merge_encrypts_each_password_anew_with_this_gcms_salt() -> None:
    disk, a, b = pair()
    b.host("alpha").description = "from b"
    b.save()
    ours, _held = a.written()

    prepared = merge.prepare(
        a.seen,
        ours,
        configfile.parse(disk.raw or b""),
        disk.raw,
        passphrases=reading_keys,
        encrypt=a.encrypt,
        unread_hosts=[],
        commands=COMMAND_NAMES,
    )

    buffer = io.StringIO()
    prepared.config.write(buffer)
    assert salts(buffer.getvalue().encode()) == {a.salt}


def test_a_folder_the_load_repaired_away_stays_away_where_the_save_merges() -> None:
    """Two folders of one path read as one, and the load files the hosts of both under it. The
    file still has both until a save: the one the load dropped was deleted here."""
    disk = Disk(
        b"[options]\nversion = 1\nfont =\n\n"
        b"[folder F1]\nname = dup\nparent =\n\n[folder F2]\nname = dup\nparent =\n\n"
        b"[host 1]\ngroup = dup\nname = h1\nhost = h\nuser = u\npass =\nid = h1\nfolder = F1\n\n"
        b"[host 2]\ngroup = dup\nname = h2\nhost = h\nuser = u\npass =\nid = h2\nfolder = F2\n\n"
    )
    a = Gcm(disk, "a")
    assert a.seen.made_up is False
    assert set(a.folders.folders) == {"F1"}
    disk.raw = disk.text().replace("font =\n", "font = Mono 9\n").encode()

    prepared = a.save()

    snap = snapshot(disk.raw)
    assert prepared.merged is True
    assert "folder F2" not in snap
    assert {h["folder"] for h in snap["hosts"].values()} == {"F1"}
    assert snap["options"]["font"] == "Mono 9"


def test_a_host_filed_under_a_folder_nobody_has_is_kept_as_it_is_for_the_load_to_file() -> None:
    """The folder cannot be put back from anywhere, and the host stays: a load files a host whose
    folder names nothing by its group, as it does for a file merged by hand."""
    theirs = a_state(hosts_={"h": {**a_host("h", "ghost"), "group": "a/b"}})

    merged = merge.merge(a_state(), a_state(), a_state(), theirs, commands=[])

    assert merged.state.records.hosts["h"]["folder"] == "ghost"
    assert merged.state.records.hosts["h"]["group"] == "a/b"
    assert merged.state.records.folders == {}


# -- an older GCM beside a new one (#612) -----------------------------------------------------
#
# An older GCM writes its whole list as it closes, and in `[options]` only the names it knows, so
# its save leaves out the mark. A new GCM that saves after it must keep everything it holds and
# what the older one added or changed, and lose no more than `main` does, which wrote its whole
# list too: where the older one closes last, what the new one saved is gone, as it is on `main`.


def names(disk: Disk) -> list[str]:
    return host_names(snapshot(disk.raw))


def host_field(disk: Disk, name: str, option: str) -> str:
    """An option of the one host called `name`, "" where it has none."""
    found = [h for h in snapshot_hosts(disk) if h["name"] == name]
    assert len(found) == 1, f"{name} is in the file {len(found)} times"
    return found[0].get(option, "")


def mark_in(disk: Disk) -> str | None:
    return merge.mark_of(configfile.parse(disk.raw or b"").config)


def without_the_mark(disk: Disk) -> None:
    """The file as an older GCM leaves it, or as one from before the mark was."""
    disk.raw = re.sub(rf"^{merge.MARK} = .*\n", "", disk.text(), flags=re.MULTILINE).encode()


def an_older_pair(*, unknown_options: Collection[str] = ()) -> tuple[Disk, Gcm, OldGcm]:
    """The seeded file, a new GCM and an older one, both loaded from it."""
    disk = seeded()
    return disk, Gcm(disk, "new"), OldGcm(disk, "old", unknown_options=unknown_options)


def a_coloured_file() -> Disk:
    """The seeded file with a colour on beta's tab, as a GCM that knows `tab-color` leaves it."""
    disk = seeded()
    colour = Gcm(disk, "colour")
    colour.host("beta").tab_color = "#ff0000"
    colour.save()
    return disk


def test_an_older_gcm_writes_the_list_it_holds_without_the_mark_and_without_what_it_does_not_know() -> (
    None
):
    disk = a_coloured_file()
    assert mark_in(disk) is not None
    old = OldGcm(disk, "old", unknown_options={"tab-color", "font", "show-toolbar"})

    old.save()

    snap = snapshot(disk.raw)
    assert mark_in(disk) is None
    assert host_names(snap) == ["alpha", "beta", "delta", "gamma"]
    assert "tab-color" not in snap["hosts"]["id-beta"]
    assert "font" not in snap["options"]
    assert "show-toolbar" not in snap["window"]
    # What it knows, it writes.
    assert snap["options"]["buffer-lines"] == "0"
    assert snap["hosts"]["id-beta"]["name"] == "beta"


def test_a_new_gcm_that_saves_after_the_older_one_keeps_what_it_holds() -> None:
    """The design's fault, as the orchestrator found it: the new GCM adds a host and edits
    another and saves, the older one closes with its whole list, and the new one closes.
    `main` keeps both, as it saves last, and so must this."""
    disk, new, old = an_older_pair()
    new.add_host("fresh", folder="F-web", password="pw-fresh")
    new.host("alpha").description = "edited in the new one"
    new.save()
    old.save()
    # The older one saved last: what the new one saved is gone, as it is on `main`.
    assert names(disk) == ["alpha", "beta", "delta", "gamma"]
    assert host_field(disk, "alpha", "description") == ""

    prepared = new.save()

    assert prepared.merged is True
    assert names(disk) == ["alpha", "beta", "delta", "fresh", "gamma"]
    assert len(snapshot_hosts(disk)) == 5
    assert snapshot(disk.raw)["hosts"]["id-fresh"]["pass"] == "pw-fresh"
    assert host_field(disk, "alpha", "description") == "edited in the new one"


def test_a_new_gcm_that_saves_after_the_older_one_closed_first_keeps_what_it_holds() -> None:
    """And a host the older one deleted comes back, as on `main`, where this GCM holds it."""
    disk, new, old = an_older_pair()
    new.add_host("fresh", folder="F-web", password="pw-fresh")
    new.host("alpha").description = "edited in the new one"
    old.delete_host("delta")
    old.save()
    assert "delta" not in names(disk)

    new.save()

    assert names(disk) == ["alpha", "beta", "delta", "fresh", "gamma"]
    assert len(snapshot_hosts(disk)) == 5
    assert host_field(disk, "alpha", "description") == "edited in the new one"


def test_where_the_older_gcm_saves_last_what_the_new_one_saved_is_gone_as_on_main() -> None:
    disk, new, old = an_older_pair()
    new.add_host("fresh", folder="F-web")
    new.host("alpha").description = "edited in the new one"
    new.save()

    old.save()

    assert names(disk) == ["alpha", "beta", "delta", "gamma"]
    assert host_field(disk, "alpha", "description") == ""


@pytest.mark.parametrize("order", ["on", "non"])
def test_what_the_older_gcm_added_or_changed_stays_beside_what_the_new_one_adds_and_edits(
    order: str,
) -> None:
    disk, new, old = an_older_pair()
    old.add_host("from-old", folder="F-db", password="pw-old")
    old.host("beta").description = "changed by the older one"
    old.host("gamma").user = "older-user"
    new.add_host("fresh", folder="F-web", password="pw-fresh")
    new.host("alpha").description = "edited in the new one"

    for who in order:
        {"o": old, "n": new}[who].save()

    snap = snapshot(disk.raw)
    assert host_names(snap) == ["alpha", "beta", "delta", "fresh", "from-old", "gamma"]
    assert len(snapshot_hosts(disk)) == 6
    assert snap["hosts"]["id-from-old"]["pass"] == "pw-old"
    assert snap["hosts"]["id-fresh"]["pass"] == "pw-fresh"
    assert host_field(disk, "beta", "description") == "changed by the older one"
    assert host_field(disk, "gamma", "user") == "older-user"
    assert host_field(disk, "alpha", "description") == "edited in the new one"


@pytest.mark.parametrize("order", ["".join(p) for p in itertools.permutations("12o")])
def test_a_host_added_in_each_of_two_new_gcms_and_an_older_one_is_in_the_file_once_each(
    order: str,
) -> None:
    disk = seeded()
    gcms: dict[str, Gcm] = {
        "1": Gcm(disk, "new1"),
        "2": Gcm(disk, "new2"),
        "o": OldGcm(disk, "old"),
    }
    for key, gcm in gcms.items():
        gcm.add_host(f"from-{key}", folder="F-web", password=f"pw-{key}")

    for key in order:
        gcms[key].save()
    for key in "12":
        gcms[key].save()

    snap = snapshot(disk.raw)
    assert host_names(snap) == ["alpha", "beta", "delta", "from-1", "from-2", "from-o", "gamma"]
    assert len(snapshot_hosts(disk)) == 7
    assert [snap["hosts"][f"id-from-{key}"]["pass"] for key in "12o"] == ["pw-1", "pw-2", "pw-o"]
    settle(disk, gcms["1"], gcms["2"])


def the_older_gcm_closes_between_two_saves_of_a_new_one_and_a_third_loads_after_it() -> Disk:
    """new2 saves a host, the older one closes (without it, and without the mark), a third GCM
    loads what it left and saves another host, and new2 saves."""
    disk = seeded()
    new2, old = Gcm(disk, "new2"), OldGcm(disk, "old")
    new2.add_host("x", folder="F-web", password="pw-x")
    new2.save()
    old.save()
    third = Gcm(disk, "third")
    third.add_host("y", folder="F-web", password="pw-y")
    third.save()
    new2.save()
    return disk


def test_what_a_new_gcm_saved_stays_where_the_older_one_closed_and_a_third_gcm_saved_after_it() -> (
    None
):
    disk = the_older_gcm_closes_between_two_saves_of_a_new_one_and_a_third_loads_after_it()

    assert names(disk) == ["alpha", "beta", "delta", "gamma", "x", "y"]
    assert len(snapshot_hosts(disk)) == 6


def test_a_mark_that_was_always_the_same_would_lose_what_the_older_gcm_dropped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Why the mark is a random token: the third GCM writes a mark of its own where the older
    one dropped it, and where that were the one new2 holds, new2 would take its own host for one
    deleted there, as the file would follow its last save by the mark."""
    monkeypatch.setattr(merge, "new_mark", lambda: "True")

    disk = the_older_gcm_closes_between_two_saves_of_a_new_one_and_a_third_loads_after_it()

    assert names(disk) == ["alpha", "beta", "delta", "gamma", "y"]


def test_a_setting_changed_here_and_a_colour_the_older_gcm_does_not_know_both_stay() -> None:
    disk, new, old = an_older_pair(unknown_options={"tab-color"})
    new.values["FONT"] = "Mono 12"
    new.host("alpha").tab_color = "#ff0000"
    new.save()
    old.save()
    assert snapshot(disk.raw)["options"]["font"] == ""
    assert host_field(disk, "alpha", "tab-color") == ""

    new.save()

    assert snapshot(disk.raw)["options"]["font"] == "Mono 12"
    assert host_field(disk, "alpha", "tab-color") == "#ff0000"


def test_a_colour_and_the_settings_the_older_gcm_does_not_know_are_put_back_unchanged_here() -> (
    None
):
    """Nothing changed in the new GCM: what the older one leaves out of the file, because it does
    not know the name, is still what this GCM holds, and is written again."""
    disk = a_coloured_file()
    again = Gcm(disk, "again")
    again.values["FONT"] = "Mono 9"
    again.save()
    new = Gcm(disk, "new")
    old = OldGcm(disk, "old", unknown_options={"tab-color", "font", "show-toolbar"})
    old.save()
    snap = snapshot(disk.raw)
    assert "font" not in snap["options"]
    assert "show-toolbar" not in snap["window"]
    assert host_field(disk, "beta", "tab-color") == ""

    new.save()

    snap = snapshot(disk.raw)
    assert snap["options"]["font"] == "Mono 9"
    assert snap["window"]["show-toolbar"] == "False"
    assert host_field(disk, "beta", "tab-color") == "#ff0000"
    assert mark_in(disk) is None


def test_a_host_deleted_in_the_new_gcm_does_not_come_back_where_the_older_one_wrote_it() -> None:
    disk, new, old = an_older_pair()
    new.delete_host("beta")
    new.save()
    old.save()
    assert "beta" in names(disk)

    new.save()

    assert names(disk) == ["alpha", "delta", "gamma"]


def test_a_host_deleted_in_the_new_gcm_and_edited_by_the_older_one_stays_as_edited() -> None:
    disk, new, old = an_older_pair()
    old.host("beta").description = "edited by the older one"
    new.delete_host("beta")
    new.save()
    old.save()

    new.save()

    assert names(disk) == ["alpha", "beta", "delta", "gamma"]
    assert host_field(disk, "beta", "description") == "edited by the older one"


def test_a_host_the_older_gcm_deleted_comes_back_as_it_does_on_main() -> None:
    disk, new, old = an_older_pair()
    old.delete_host("beta")
    old.save()
    assert "beta" not in names(disk)

    new.save()

    assert names(disk) == ["alpha", "beta", "delta", "gamma"]


def test_a_coloured_host_deleted_in_the_new_gcm_stays_deleted_where_the_older_one_writes_it() -> (
    None
):
    """The older one writes the host as it was, less the colour it does not know: that is no edit
    of it, and the host must not come back."""
    disk = a_coloured_file()
    new = Gcm(disk, "new")
    old = OldGcm(disk, "old", unknown_options={"tab-color"})
    new.delete_host("beta")
    new.save()
    old.save()
    assert host_field(disk, "beta", "name") == "beta"
    assert host_field(disk, "beta", "tab-color") == ""

    new.save()

    assert names(disk) == ["alpha", "delta", "gamma"]


def test_a_coloured_host_deleted_in_the_new_gcm_and_edited_by_the_older_one_stays_without_it() -> (
    None
):
    disk = a_coloured_file()
    new = Gcm(disk, "new")
    old = OldGcm(disk, "old", unknown_options={"tab-color"})
    old.host("beta").description = "edited by the older one"
    new.delete_host("beta")
    new.save()
    old.save()

    new.save()

    assert names(disk) == ["alpha", "beta", "delta", "gamma"]
    assert host_field(disk, "beta", "description") == "edited by the older one"
    assert host_field(disk, "beta", "tab-color") == ""


def test_where_no_older_gcm_has_written_an_option_taken_away_is_an_edit_that_beats_a_deletion() -> (
    None
):
    disk = a_coloured_file()
    a, b = Gcm(disk, "a"), Gcm(disk, "b")
    b.host("beta").tab_color = ""
    b.save()
    a.delete_host("beta")

    prepared = a.save()

    assert prepared.merged is True
    assert names(disk) == ["alpha", "beta", "delta", "gamma"]
    assert host_field(disk, "beta", "tab-color") == ""


def test_a_refused_host_section_whose_id_this_gcm_holds_is_written_once_where_an_older_gcm_wrote() -> (
    None
):
    disk = seeded()
    new = Gcm(disk, "new")
    break_alpha(disk)
    old = OldGcm(disk, "old")
    assert [u.options["name"] for u in old.unread_hosts] == ["alpha"]
    old.save()
    assert count_named(disk, "alpha") == 1
    new.host("beta").description = "changed here"

    new.save()

    assert count_named(disk, "alpha") == 1
    assert names(disk) == ["alpha", "beta", "delta", "gamma"]
    assert snapshot(disk.raw)["hosts"]["id-alpha"].get("backspace-key") != "not a number"
    assert host_field(disk, "beta", "description") == "changed here"
    assert new.unread_hosts == []


# -- the mark ---------------------------------------------------------------------------------


def parsed(text: str) -> configparser.RawConfigParser:
    return configfile.parse(text.encode()).config


def test_a_plain_save_writes_the_files_own_mark_where_it_has_one_and_makes_one_where_not() -> None:
    made: list[str] = []

    def make() -> str:
        made.append(f"made-{len(made) + 1}")
        return made[-1]

    disk = Disk()
    a = Gcm(disk, "a")
    a.make_mark = make
    a.add_host("h")
    a.save()
    assert mark_in(disk) == "made-1"
    assert a.seen.mark == "made-1"

    a.host("h").description = "again"
    a.save()
    assert mark_in(disk) == "made-1"
    assert made == ["made-1"]

    without_the_mark(disk)
    b = Gcm(disk, "b")
    b.make_mark = make
    b.save()
    assert mark_in(disk) == "made-2"
    assert b.seen.mark == "made-2"


def test_a_save_that_merges_keeps_the_files_mark_and_writes_none_where_the_file_has_none() -> None:
    disk, a, b = pair()
    mark = mark_in(disk)
    assert mark is not None
    b.host("alpha").description = "from b"
    b.save()
    a.host("beta").description = "from a"

    assert a.save().merged is True
    assert mark_in(disk) == mark
    assert a.seen.mark == mark

    disk, new, old = an_older_pair()
    old.save()
    new.host("beta").description = "from new"

    assert new.save().merged is True
    assert mark_in(disk) is None
    assert new.seen.mark is None


def test_a_plain_save_writes_the_mark_as_the_last_option_after_the_ones_it_carries() -> None:
    disk = seeded()
    disk.raw = re.sub(
        rf"^({merge.MARK} = .*\n)", r"\1new-option = 1\n", disk.text(), flags=re.MULTILINE
    ).encode()
    gcm = Gcm(disk, "a")

    gcm.save()

    options = configfile.parse(disk.raw).config.options("options")
    assert "new-option" in options
    assert options[-1] == merge.MARK


def test_a_save_that_merges_has_the_load_the_merge_started_from() -> None:
    disk, a, b = pair()
    first = a.seen.start()
    b.host("alpha").description = "from b"
    b.save()
    a.host("beta").description = "from a"

    a.save()

    assert a.seen.load is not None
    assert (a.seen.load.raw, a.seen.load.ours0) == (first.raw, first.ours0)
    assert a.seen.load.base is not None


def test_a_new_mark_is_a_random_token() -> None:
    marks = {merge.new_mark() for _ in range(5)}

    assert len(marks) == 5
    assert all(re.fullmatch("[0-9a-f]{16}", mark) for mark in marks)


def test_mark_of_is_the_value_of_the_options_section_and_none_where_there_is_none() -> None:
    assert merge.mark_of(parsed("")) is None
    assert merge.mark_of(parsed("[options]\nfont = x\n")) is None
    assert merge.mark_of(parsed(f"[options]\n{merge.MARK} =\n")) is None
    assert merge.mark_of(parsed(f"[options]\n{merge.MARK} = abc\n")) == "abc"
    # Another section's, and one a section only inherits from [DEFAULT], is not the file's.
    assert merge.mark_of(parsed(f"[window]\n{merge.MARK} = abc\n")) is None
    assert merge.mark_of(parsed(f"[DEFAULT]\n{merge.MARK} = abc\n[options]\nfont = x\n")) is None


def test_a_file_follows_a_gcm_that_wrote_it_or_holds_the_mark_it_read_or_wrote() -> None:
    seen = merge.Seen(b"the file", a_state(), None, False, False, "m1", None)
    same = parsed(f"[options]\n{merge.MARK} = m1\n")
    other = parsed(f"[options]\n{merge.MARK} = m2\n")
    none = parsed("[options]\nfont = x\n")

    assert merge.follows(seen, none, b"the file") is True
    assert merge.follows(seen, same, b"another file") is True
    assert merge.follows(seen, other, b"another file") is False
    assert merge.follows(seen, none, b"another file") is False
    # No mark here and none there is not a mark that is the same.
    unmarked = seen._replace(mark=None)
    assert merge.follows(unmarked, none, b"another file") is False
    assert merge.follows(unmarked, parsed(""), b"another file") is False


# -- where a merge starts from ----------------------------------------------------------------


def test_a_seen_starts_from_its_own_fields_where_it_is_the_load_and_from_its_load_where_not() -> (
    None
):
    base = a_state(options={"font": "x"})
    seen = merge.Seen(b"raw", a_state(), base, True, False, "m", None)
    assert seen.start() == merge.Anchor(b"raw", a_state(), base)

    load = merge.Anchor(b"first", a_state(options={"font": "y"}), None)
    assert seen._replace(load=load).start() is load


def test_the_load_stays_the_same_over_the_saves_of_a_gcm() -> None:
    disk, a, b = pair()
    first = a.seen.start()
    assert a.seen.load is None
    a.host("alpha").description = "one"

    a.save()
    assert a.save().merged is False
    assert a.seen.start() == first

    b.host("beta").description = "from b"
    b.save()
    a.host("alpha").description = "two"
    assert a.save().merged is True
    assert a.seen.start().raw == first.raw
    assert a.seen.start().ours0 == first.ours0


def test_a_load_that_made_ids_up_is_the_save_that_gave_the_file_them() -> None:
    disk, a, _b = two_gcms_on_a_file_without_ids()
    assert a.seen.made_up is True

    a.save()

    assert a.seen.made_up is False
    assert a.seen.load is None
    assert a.seen.start() == merge.Anchor(disk.raw, a.seen.ours0, None)
    assert a.seen.start().raw is not None
    assert b"id = " in a.seen.start().raw


def test_the_base_of_the_load_is_read_once_after_an_older_gcms_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    disk, new, old = an_older_pair()
    reads: list[int] = []
    real = merge.read_file

    def counting(*args: Any, **kwargs: Any) -> Any:
        reads.append(1)
        return real(*args, **kwargs)

    monkeypatch.setattr(merge, "read_file", counting)
    old.save()
    new.host("alpha").description = "one"

    new.save()

    # The file, and the base of the load, which the new `Seen` keeps.
    assert len(reads) == 2
    assert new.seen.load is not None
    assert new.seen.load.base is not None
    load = new.seen.load
    old.save()
    new.host("alpha").description = "two"

    new.save()

    assert len(reads) == 3
    assert new.seen.load == load
    assert host_field(disk, "alpha", "description") == "two"


def test_a_gcm_that_began_with_no_file_starts_the_merge_from_nothing_beside_an_older_one() -> None:
    disk = Disk()
    new, old = Gcm(disk, "new"), OldGcm(disk, "old")
    new.add_host("from-new", password="pw-new")
    old.add_host("from-old", password="pw-old")
    old.save()

    new.save()

    assert names(disk) == ["from-new", "from-old"]


# -- the rules, on states made by hand ---------------------------------------------------------


@pytest.mark.parametrize(
    ("ours", "ours0", "base", "theirs", "known", "older", "expected"),
    [
        # Unchanged here, known, and the file lacks it: an older GCM left it out.
        ("v", "v", "v", None, True, True, ("v", False)),
        # Beside a GCM that merges that is a deletion there.
        ("v", "v", "v", None, True, False, (None, True)),
        # Changed here, or in the file: the rules as before.
        ("n", "v", "v", None, True, True, ("n", False)),
        ("v", "v", "v", "t", True, True, ("t", True)),
        ("v", "v", "v", "v", True, True, ("v", False)),
        # Nothing here knows it: the file's, whether it holds it or not.
        (None, None, "v", None, False, True, (None, True)),
        (None, None, None, "t", False, True, ("t", True)),
    ],
)
def test_pick_writes_what_the_file_of_an_older_gcm_lacks_from_here(
    ours: str | None,
    ours0: str | None,
    base: str | None,
    theirs: str | None,
    known: bool,
    older: bool,
    expected: tuple[str | None, bool],
) -> None:
    assert merge.pick(ours, ours0, base, theirs, known=known, older=older) == expected


def test_edited_ignores_the_position_and_counts_a_missing_option_unless_told_not_to() -> None:
    was = {"name": "h", "tab-color": "#fff", "position": "1"}

    assert merge.edited({"name": "h", "tab-color": "#fff", "position": "9"}, was) is False
    assert merge.edited({"name": "h", "position": "1"}, was) is True
    assert merge.edited({"name": "h", "position": "1"}, was, missing_counts=False) is False
    # An option the old copy lacks, or another value, is an edit either way.
    assert merge.edited({**was, "user": "u"}, was, missing_counts=False) is True
    assert merge.edited({**was, "tab-color": "#000"}, was, missing_counts=False) is True


def test_a_record_deleted_here_that_the_older_gcm_has_less_of_is_not_edited_there() -> None:
    coloured = {"name": "h", "tab-color": "#fff"}
    base = {"h": coloured}

    older, _kept, _taken = merge.merge_kind(
        base, base, {}, {"h": {"name": "h"}}, known=None, older=True
    )
    merging, _kept, _taken = merge.merge_kind(base, base, {}, {"h": {"name": "h"}}, known=None)
    edited_there, _kept, _taken = merge.merge_kind(
        base, base, {}, {"h": {"name": "other"}}, known=None, older=True
    )

    assert older == {}
    assert merging == {"h": {"name": "h"}}
    assert edited_there == {"h": {"name": "other"}}


def test_a_record_only_here_is_written_whole_where_an_older_gcm_wrote_whoever_deleted_it() -> None:
    record = {"name": "h"}
    base = {"h": record}

    older, kept, _taken = merge.merge_kind(base, base, base, {}, known=None, older=True)
    merging, _dropped, _taken = merge.merge_kind(base, base, base, {}, known=None)

    assert older == {"h": record}
    assert kept == {"h": record}
    assert merging == {}


FILE_LACKS = [
    pytest.param(
        {"options": {"font": "Mono 9"}},
        {},
        lambda s: s.options["options"].get("font"),
        "Mono 9",
        id="an option",
    ),
    pytest.param(
        {"window": {"show-toolbar": "True"}},
        {},
        lambda s: s.options["window"].get("show-toolbar"),
        "True",
        id="an option of the window",
    ),
    pytest.param(
        {"folders_": {"f": a_folder("f")}},
        {},
        lambda s: s.records.folders.get("f"),
        a_folder("f"),
        id="a folder",
    ),
    pytest.param(
        {"folders_": {"f": a_folder("f", **{"tab-color": "#fff"})}},
        {"folders_": {"f": a_folder("f")}},
        lambda s: s.records.folders["f"].get("tab-color"),
        "#fff",
        id="an option of a folder",
    ),
    pytest.param(
        {"hosts_": {"h": a_host("h")}},
        {},
        lambda s: s.records.hosts.get("h"),
        a_host("h"),
        id="a host",
    ),
    pytest.param(
        {"hosts_": {"h": {**a_host("h"), "tab-color": "#fff"}}},
        {"hosts_": {"h": a_host("h")}},
        lambda s: s.records.hosts["h"].get("tab-color"),
        "#fff",
        id="an option of a host",
    ),
    pytest.param(
        {"snippets": {"s": {"name": "s", "text": "x"}}},
        {},
        lambda s: s.records.snippets.get("s"),
        {"name": "s", "text": "x"},
        id="a snippet",
    ),
    pytest.param(
        {"snippets": {"s": {"name": "s", "text": "x", "key": "F1"}}},
        {"snippets": {"s": {"name": "s", "text": "x"}}},
        lambda s: s.records.snippets["s"].get("key"),
        "F1",
        id="an option of a snippet",
    ),
    pytest.param(
        {"shortcuts": {"save": "CTRL+S"}},
        {},
        lambda s: s.records.shortcuts.get("save"),
        "CTRL+S",
        id="the key of a command",
    ),
]


@pytest.mark.parametrize(("held", "file", "read", "value"), FILE_LACKS)
def test_what_an_older_gcms_list_lacks_is_written_from_here_in_each_kind(
    held: dict[str, Any], file: dict[str, Any], read: Callable[[store.State], object], value: object
) -> None:
    ours = a_state(**held)
    theirs = a_state(**file)

    older = merge.merge(ours, ours, ours, theirs, commands=["save"], older=True)
    merging = merge.merge(ours, ours, ours, theirs, commands=["save"])

    assert read(older.state) == value
    # Beside a GCM that merges it was deleted there.
    assert read(merging.state) != value


def test_a_merge_that_kept_nothing_of_theirs_is_not_merging() -> None:
    before = a_state(hosts_={"h": a_host("h")})
    ours = a_state(hosts_={"h": a_host("renamed")})

    merged = merge.merge(before, before, ours, before, commands=[])

    assert merged.state == ours
    assert merged.merging is False


def test_the_mark_of_the_file_is_no_sign_of_theirs_but_the_same_name_elsewhere_is() -> None:
    """`merged-saves` in `[options]` is the file's own line, which every merge writes: it is not
    something of theirs that was kept. In `[window]` it is an option nothing here knows, kept as
    any is, and the next save must merge so as not to lose it."""
    before = a_state()
    marked = a_state(options={merge.MARK: "token"})
    assert merge.merge(before, before, before, marked, commands=[]).merging is False
    odd = a_state(window={merge.MARK: "token"})
    merged = merge.merge(before, before, before, odd, commands=[])
    assert merged.state.options["window"] == {merge.MARK: "token"}
    assert merged.merging is True


def test_pick_and_merge_record_take_the_file_for_a_gcm_that_merges_unless_told_otherwise() -> None:
    assert merge.pick("v", "v", "v", None, known=True) == (None, True)
    assert merge.pick("v", "v", "v", None, known=True, older=True) == ("v", False)
    held = {"a": "v"}
    assert merge.merge_record(held, held, held, {}, known=None)[0] == {}
    assert merge.merge_record(held, held, held, {}, known=None, older=True)[0] == held


def test_a_host_added_and_deleted_here_after_an_older_gcms_file_is_gone_at_the_next_save() -> None:
    """The file is as this GCM wrote it, and it has kept what the older one added, so the next
    save merges, from the last save and not from the load: a host added here since the load
    and deleted here is not one that was added there."""
    disk, new, old = an_older_pair()
    old.add_host("from-old", folder="F-db")
    old.save()
    new.add_host("h", folder="F-web")
    assert new.save().merged is True
    assert new.seen.merging is True
    assert "h" in names(disk)
    new.delete_host("h")

    new.save()

    assert names(disk) == ["alpha", "beta", "delta", "from-old", "gamma"]


def test_an_option_called_like_the_mark_is_carried_from_any_section_but_options() -> None:
    config = parsed(
        f"[options]\n{merge.MARK} = m\nother = 1\n[window]\n{merge.MARK} = w\nodd = 2\n"
    )

    carried = merge.carried_options(config, COMMAND_NAMES)

    assert carried == {"options": {"other": "1"}, "window": {merge.MARK: "w", "odd": "2"}}

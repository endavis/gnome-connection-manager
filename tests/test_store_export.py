"""Tests for what utils/store.py reads and writes of an export of the hosts (#629).

`open_export`, `read_export` and `export_config` were the bodies of
`Wmain.on_importar_servidores1_activate` and `Wmain.on_exportar_servidores1_activate` in app.py.
Every expected value here is what that code did with the same input, run against it at 5ab34d9
with `crypto.encrypt` replaced by `marked`, and not read off the store's own code: an export is
read by the next GCM, and by the one that wrote it, so what it holds must not move.

Nothing here takes `app_module` or the stub of `gi`: the store is pure of both, so the weekly
mutation run reaches these tests. The fixtures of tests/fixtures/exports/ are read with the
real encryption, which is what they were made with. Where a test asks what an export holds and
not how it is encrypted, `marked` stands in for `encrypt`, so that each text shows what it was
made of.
"""

from __future__ import annotations

import configparser
from pathlib import Path

import pytest

from gnome_connection_manager.utils import configfile, crypto, folders, hosts, store
from tests.test_hosts import attributes, make_host_unlike_the_defaults
from tests.test_store import text_of
from tests.test_store_load import host_text
from tests.test_store_records import grouped, old_pairs, plain_host, section_text, tree_of

FIXTURES = Path(__file__).parent / "fixtures" / "exports"
PASSWORD = "export-pw"

# Group, name and password of each host in a fixture, in the order the export lists them: the
# `HOSTS` of tests/helpers/write_old_export.py, which made them, and of tests/test_export_import.py.
HOSTS = (
    ("ops/prod", "web", "s3cret"),
    ("ops/prod", "db", "p" * 40),
    ("ops/prod", "block", "0123456789abcdef"),
    ("home", "nas", "contraseña"),
    ("home", "none", ""),
)

# Each fixture, with whether its `[gcm]` text is XOR's: only the first writer's was. The three
# AES files before 058bdd7 took a block's bytes by rows (#650), and 058bdd7 and 4a163fe wrote
# AES with no prefix.
IS_XOR = {
    "xor.ini": True,
    "aes-6f77fb1.ini": False,
    "aes-1a46e26.ini": False,
    "aes-7c3a1a7.ini": False,
    "aes-058bdd7.ini": False,
    "aes-4a163fe.ini": False,
    "v2.ini": False,
}
FORMATS = pytest.mark.parametrize("name", list(IS_XOR))

OPS, PROD, HOME = "a1b2c3d4", "e5f6a7b8", "c9d0e1f2"


# -- builders -------------------------------------------------------------------------------


def marked(passphrase: str, text: str) -> str:
    """The `encrypt` an export is given, which `app.py` passes as its own: this only marks what
    it was asked to encrypt, and under which password, so that a test sees both."""
    return f"enc[{passphrase}]({text})"


class Asked:
    """A `marked` that notes each call: the password, the text, and whether the tree held a
    folder when it was asked, which says whether the hosts had been filed by then."""

    def __init__(self, tree: folders.FolderTree) -> None:
        self.tree = tree
        self.calls: list[tuple[str, str, bool]] = []

    def __call__(self, passphrase: str, text: str) -> str:
        self.calls.append((passphrase, text, bool(self.tree.folders)))
        return marked(passphrase, text)


@pytest.fixture
def minted(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The ids `hosts.new_host_id` gave, which here count: minted-1, minted-2 and so on."""
    ids: list[str] = []

    def count() -> str:
        ids.append(f"minted-{len(ids) + 1}")
        return ids[-1]

    monkeypatch.setattr(hosts, "new_host_id", count)
    return ids


@pytest.fixture
def made_folders(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The ids `folders.new_folder_id` gave, which here count: made-1, made-2 and so on."""
    ids: list[str] = []

    def count(taken: object = ()) -> str:
        ids.append(f"made-{len(ids) + 1}")
        return ids[-1]

    monkeypatch.setattr(folders, "new_folder_id", count)
    return ids


def a_list() -> tuple[dict[str, list[hosts.Host]], folders.FolderTree]:
    """The folders `ops`, with a colour, `ops/prod` and `home`. In `ops/prod` a host with a
    password and one whose stored password GCM could not read, in `home` one with a password
    that is not ASCII. Filed as `sync_folders` leaves them, and made afresh by each call, as an
    export changes what it is given."""
    tree = tree_of(
        folders.Folder(OPS, "ops", folders.ROOT, None, "#3584e4"),
        folders.Folder(PROD, "prod", OPS),
        folders.Folder(HOME, "home"),
    )
    web = plain_host("web", "id-web", group="ops/prod", folder=PROD, password="s3cret")
    old = plain_host("old", "id-old", group="ops/prod", folder=PROD)
    old.unread_pass = "v2$stored-with-another-key"
    nas = plain_host("nas", "id-nas", group="home", folder=HOME, password="contraseña")
    return grouped(web, old, nas), tree


def read_of(text: str, *, legacy: bool = False) -> store.ExportRead:
    """`read_export` of a file's text, as an import calls it with the export's password."""
    return store.read_export(configfile.read_config(text), PASSWORD, legacy=legacy)


def passes(config: configparser.RawConfigParser) -> dict[str, str]:
    """The `pass` text of each host an export holds, by the host's name."""
    return {
        config.get(section, "name"): config.get(section, "pass")
        for section in config.sections()
        if section.startswith("host ")
    }


def exported_and_read(
    path: Path,
    groups: dict[str, list[hosts.Host]],
    tree: folders.FolderTree,
    password: str = PASSWORD,
) -> store.ExportRead:
    """An export of the list, made with the real encryption and written to `path`, and then read
    as an import reads it: opened with `password`, and read with what that found."""
    config = store.export_config(groups, tree, password, crypto.encrypt)
    path.write_text(text_of(config), encoding="utf-8")
    opened = store.open_export(path, password)
    assert opened.legacy is False
    return store.read_export(opened.reading, password, legacy=opened.legacy)


# -- the export: what it holds --------------------------------------------------------------

# What the old export wrote of `a_list()` with `marked`: `[gcm]` first, then a section for each
# folder in the tree's order, then `[host N]` for each host from 1 in the order of the groups.
# The host GCM could not read has an empty `pass`: its text is not under the export's password.
EXPORTED = [
    ("gcm", [("gcm", "enc[export-pw](wp-tropxe)")]),
    (f"folder {OPS}", [("name", "ops"), ("parent", ""), ("tab-color", "#3584e4")]),
    (f"folder {PROD}", [("name", "prod"), ("parent", OPS)]),
    (f"folder {HOME}", [("name", "home"), ("parent", "")]),
    (
        "host 1",
        old_pairs(
            {
                "group": "ops/prod",
                "name": "web",
                "host": "web.example.com",
                "pass": "enc[export-pw](s3cret)",
                "id": "id-web",
                "folder": PROD,
            }
        ),
    ),
    (
        "host 2",
        old_pairs(
            {
                "group": "ops/prod",
                "name": "old",
                "host": "old.example.com",
                "pass": "",
                "id": "id-old",
                "folder": PROD,
            }
        ),
    ),
    (
        "host 3",
        old_pairs(
            {
                "group": "home",
                "name": "nas",
                "host": "nas.example.com",
                "pass": "enc[export-pw](contraseña)",
                "id": "id-nas",
                "folder": HOME,
            }
        ),
    ),
]


def test_an_export_holds_the_check_the_folders_and_the_hosts_and_nothing_else() -> None:
    groups, tree = a_list()

    config = store.export_config(groups, tree, PASSWORD, marked)

    assert text_of(config) == "".join(section_text(name, pairs) for name, pairs in EXPORTED)
    assert config.sections() == [name for name, _pairs in EXPORTED]


def test_an_export_asks_encrypt_for_the_check_first_and_then_each_host_in_order() -> None:
    """The check is the export's password backwards, and is asked before the hosts are filed in
    their folders, as the old export did; then each password, in the order of the groups. A host
    whose stored password could not be read is not asked for, and one that has none is: an empty
    password is encrypted, as GCM writes it, and a typed one beside an unread text is too."""
    unfiled = {
        "ops": [
            plain_host("typed", "id-1", group="ops", password="s3cret"),
            plain_host("unread", "id-2", group="ops"),
            plain_host("bare", "id-3", group="ops"),
        ],
        "home": [plain_host("both", "id-4", group="home", password="typed")],
    }
    unfiled["ops"][1].unread_pass = "v2$stored"
    unfiled["home"][0].unread_pass = "v2$older"
    tree = folders.FolderTree()
    asked = Asked(tree)

    config = store.export_config(unfiled, tree, PASSWORD, asked)

    assert asked.calls == [
        (PASSWORD, "wp-tropxe", False),
        (PASSWORD, "s3cret", True),
        (PASSWORD, "", True),
        (PASSWORD, "typed", True),
    ]
    assert passes(config) == {
        "typed": "enc[export-pw](s3cret)",
        "unread": "",
        "bare": "enc[export-pw]()",
        "both": "enc[export-pw](typed)",
    }


def test_the_group_an_export_writes_is_the_hosts_folders_path(made_folders: list[str]) -> None:
    """A host's own group text is not what the export writes. One filed by its folder is written
    with that folder's path, and one with no folder is filed by its group, which makes the
    folders it names. `groups` and `folders` are changed in place, as `sync_folders` changes
    them, and the export is of the list as filed."""
    tree = tree_of(folders.Folder(OPS, "ops"), folders.Folder(PROD, "prod", OPS))
    fresh = plain_host("fresh", "id-fresh", group="ops/prod/new")
    stale = plain_host("stale", "id-stale", group="somewhere/else", folder=PROD)
    groups = grouped(fresh, stale)
    assert list(groups) == ["ops/prod/new", "somewhere/else"]

    config = store.export_config(groups, tree, PASSWORD, marked)

    assert made_folders == ["made-1"]
    assert list(groups) == ["ops/prod/new", "ops/prod"]
    assert groups == {"ops/prod/new": [fresh], "ops/prod": [stale]}
    assert list(tree.folders) == [OPS, PROD, "made-1"]
    assert (fresh.folder, fresh.group) == ("made-1", "ops/prod/new")
    assert (stale.folder, stale.group) == (PROD, "ops/prod")
    assert text_of(config) == "".join(
        section_text(name, pairs)
        for name, pairs in [
            ("gcm", [("gcm", "enc[export-pw](wp-tropxe)")]),
            (f"folder {OPS}", [("name", "ops"), ("parent", "")]),
            (f"folder {PROD}", [("name", "prod"), ("parent", OPS)]),
            ("folder made-1", [("name", "new"), ("parent", PROD)]),
            (
                "host 1",
                old_pairs(
                    {
                        "group": "ops/prod/new",
                        "name": "fresh",
                        "host": "fresh.example.com",
                        "pass": "enc[export-pw]()",
                        "id": "id-fresh",
                        "folder": "made-1",
                    }
                ),
            ),
            (
                "host 2",
                old_pairs(
                    {
                        "group": "ops/prod",
                        "name": "stale",
                        "host": "stale.example.com",
                        "pass": "enc[export-pw]()",
                        "id": "id-stale",
                        "folder": PROD,
                    }
                ),
            ),
        ]
    )


def test_an_export_of_no_hosts_holds_the_check_and_the_folders() -> None:
    tree = tree_of(folders.Folder(HOME, "home"))

    config = store.export_config({}, tree, PASSWORD, marked)

    assert text_of(config) == "".join(
        section_text(name, pairs)
        for name, pairs in [
            ("gcm", [("gcm", "enc[export-pw](wp-tropxe)")]),
            (f"folder {HOME}", [("name", "home"), ("parent", "")]),
        ]
    )


# -- the export, and the import that reads it back --------------------------------------------


@pytest.mark.parametrize("password", [PASSWORD, "", "contraseña ñandú"])
def test_an_export_reads_back_the_same(tmp_path: Path, password: str) -> None:
    """Through the real encryption and the real readers: every attribute of each host, a
    password that is not ASCII or has spaces at both ends or is empty among them, and the
    folders, under any password, the empty one too."""
    tree = tree_of(folders.Folder(OPS, "infra", folders.ROOT, None, "#3584e4"))
    made = []
    for number, (name, secret) in enumerate(
        (("primary", " top secret "), ("second", "contraseña"), ("third", "")), 1
    ):
        host = make_host_unlike_the_defaults()
        host.name, host.password, host.id = name, secret, f"ab12cd3{number}"
        host.folder, host.position = "", None
        made.append(host)
    groups = grouped(*made)

    read = exported_and_read(tmp_path / "hosts.ini", groups, tree, password)

    assert [host.password for host in read.hosts] == [" top secret ", "contraseña", ""]
    assert {host.id: attributes(host) for host in read.hosts} == {
        host.id: attributes(host) for host in made
    }
    assert list(read.groups) == ["infra/core"]
    assert read.folders.records() == tree.records()
    assert read.fixes == 0


@pytest.mark.parametrize("password", ["s3cret", " s3cret ", "   "])
def test_a_password_keeps_its_spaces_through_an_export_and_an_import(
    tmp_path: Path, password: str
) -> None:
    """Neither configparser, which strips a value's ends, nor the cipher's padding takes a
    space off a password, and an export writes each under the export's own (#634, #601)."""
    host = plain_host("web", "id-web", group="ops", password=password)

    read = exported_and_read(tmp_path / "hosts.ini", grouped(host), folders.FolderTree())

    assert [(each.password, each.unread_pass) for each in read.hosts] == [(password, "")]


def test_an_export_gets_no_password_where_one_could_not_be_read(tmp_path: Path) -> None:
    """Not the text, which is not encrypted with the export's password, nor an empty one
    encrypted, which reads as a host that has none (#598). A password typed since is exported,
    and the host keeps the text it could not read."""
    stored = crypto.encrypt("another", "topsecret")
    unread = plain_host("old", "id-old", group="ops")
    unread.unread_pass = stored
    typed = plain_host("new", "id-new", group="ops", password="typed")
    typed.unread_pass = stored
    groups = grouped(unread, typed)

    config = store.export_config(groups, folders.FolderTree(), PASSWORD, crypto.encrypt)

    written = passes(config)
    assert written["old"] == ""
    assert crypto.decrypt(PASSWORD, written["new"]) == "typed"
    assert stored not in text_of(config)
    assert (unread.unread_pass, typed.unread_pass) == (stored, stored)
    path = tmp_path / "hosts.ini"
    path.write_text(text_of(config), encoding="utf-8")
    opened = store.open_export(path, PASSWORD)
    read = store.read_export(opened.reading, PASSWORD, legacy=opened.legacy)
    assert [(h.name, h.password, h.unread_pass) for h in read.hosts] == [
        ("old", "", ""),
        ("new", "typed", ""),
    ]


# -- opening an export ----------------------------------------------------------------------


@FORMATS
def test_each_format_of_export_says_whether_it_is_xor(name: str) -> None:
    """By its own `[gcm]` text, and not by `conf.VERSION`, which says nothing of the file (#601):
    only the first writer's is XOR, and an AES one is none of them, with or without a prefix and
    whichever way its blocks were taken."""
    opened = store.open_export(FIXTURES / name, PASSWORD)

    assert opened.legacy is IS_XOR[name]
    assert opened.reading.config.sections()[0] == "gcm"
    assert [s for s in opened.reading.config.sections() if s.startswith("host ")] == [
        f"host {number}" for number in range(1, 6)
    ]


@FORMATS
@pytest.mark.parametrize("given", ["not-it", ""], ids=["another password", "no password"])
def test_a_password_that_is_not_the_exports_is_refused_in_every_format(
    name: str, given: str
) -> None:
    with pytest.raises(crypto.DecryptionError):
        store.open_export(FIXTURES / name, given)


@pytest.mark.parametrize(
    ("text", "refused"),
    [
        ("[options]\nfont = Monospace 11\n", configparser.NoSectionError),
        ("[gcm]\nother = x\n", configparser.NoOptionError),
        ("stray = a line before the first section\n[gcm]\ngcm = x\n", configfile.UnreadableError),
        (None, configparser.NoSectionError),
    ],
    ids=["no gcm section", "no gcm option", "a line before the first section", "no file"],
)
def test_a_file_that_is_no_export_is_told_apart_from_a_wrong_password(
    tmp_path: Path, text: str | None, refused: type[Exception]
) -> None:
    """What the import says depends on which: "Invalid password" for a wrong one, and for a file
    that is no export "Invalid file", with the error's text. So each raises what it always did,
    and none of these raises the wrong password's error. A file that does not exist is an empty
    one."""
    path = tmp_path / "hosts.ini"
    if text is not None:
        path.write_text(text, encoding="utf-8")

    with pytest.raises(refused) as raised:
        store.open_export(path, PASSWORD)

    assert type(raised.value) is refused
    assert not isinstance(raised.value, crypto.DecryptionError)


# -- reading an export ----------------------------------------------------------------------


@FORMATS
def test_every_format_of_export_is_read_with_the_passwords_of_its_hosts(name: str) -> None:
    opened = store.open_export(FIXTURES / name, PASSWORD)

    read = store.read_export(opened.reading, PASSWORD, legacy=opened.legacy)

    assert [(h.group, h.name, h.password, h.unread_pass) for h in read.hosts] == [
        (group, host, secret, "") for group, host, secret in HOSTS
    ]
    assert list(read.groups) == ["ops/prod", "home"]
    assert read.fixes == 0


def test_the_hosts_come_by_group_and_in_the_files_order() -> None:
    read = read_of(
        host_text(1, "ops/web", "alpha", id="id-a")
        + host_text(2, "home", "bravo", id="id-b")
        + host_text(3, "ops/web", "charlie", id="id-c")
        + host_text(4, "home", "delta", id="id-d")
    )

    assert {group: [h.name for h in filed] for group, filed in read.groups.items()} == {
        "ops/web": ["alpha", "charlie"],
        "home": ["bravo", "delta"],
    }
    assert list(read.groups) == ["ops/web", "home"]
    assert [h.name for h in read.hosts] == ["alpha", "bravo", "charlie", "delta"]
    assert read.hosts[0] is read.groups["ops/web"][0]
    assert read.hosts[3] is read.groups["home"][1]


def test_only_the_host_sections_are_hosts() -> None:
    read = read_of(
        "[gcm]\ngcm = x\n\n"
        "[options]\nfont = Monospace 11\n\n"
        "[folder f1]\nname = ops\nparent =\n\n"
        "[hosting]\nname = not a host\n\n"
        + host_text(1, "ops", "alpha", id="id-a")
        + "[snippet s1]\nname = not a host\n"
    )

    assert [h.name for h in read.hosts] == ["alpha"]


def test_an_id_that_repeats_is_told_apart_in_the_order_of_the_groups(minted: list[str]) -> None:
    """The first holder in `groups` keeps it. That is not the file's order: `second` is above
    `third` in the file, and `third` is in the group `read_hosts` meets first."""
    read = read_of(
        host_text(1, "b", "first", id="id-1")
        + host_text(2, "a", "second", id="same")
        + host_text(3, "b", "third", id="same")
    )

    named = {h.name: h for h in read.hosts}
    assert (named["first"].id, named["third"].id, named["second"].id) == (
        "id-1",
        "same",
        "minted-1",
    )
    assert minted == ["minted-1"]


def test_ids_that_are_distinct_are_left_alone(minted: list[str]) -> None:
    read = read_of(host_text(1, "a", "first", id="id-1") + host_text(2, "a", "second", id="id-2"))

    assert [h.id for h in read.hosts] == ["id-1", "id-2"]
    assert minted == []


def test_an_import_of_two_exports_joined_by_hand_reads_each_password_by_its_prefix() -> None:
    """The check says XOR, and a host of the newest format is read as it is: its prefix says
    what it is. The check says AES, and a host in XOR is a text the export's password does not
    read, which is kept and named (#601, #598)."""
    xor, newest = crypto.encrypt_old(PASSWORD, "from-xor"), crypto.encrypt(PASSWORD, "from-v2")
    text = host_text(1, "ops", "old", xor, id="id-1")
    text += host_text(2, "ops", "new", newest, id="id-2")

    as_xor = {h.name: (h.password, h.unread_pass) for h in read_of(text, legacy=True).hosts}
    as_aes = {h.name: (h.password, h.unread_pass) for h in read_of(text, legacy=False).hosts}

    assert as_xor == {"old": ("from-xor", ""), "new": ("from-v2", "")}
    assert as_aes == {"old": ("", xor), "new": ("from-v2", "")}


def test_a_folder_id_that_names_two_folders_files_its_hosts_by_their_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The second `[folder f1]` is read as a folder of its own, and `f1` is then ambiguous: a
    host that names it is given none, and filed by its group where the import files them."""
    monkeypatch.setattr(configfile, "new_folder_id", lambda taken=(): "f2")
    text = (
        "[gcm]\ngcm = x\n\n"
        "[folder f1]\nname = web\nparent =\n\n"
        "[folder f1]\nname = db\nparent =\n\n"
        + host_text(1, "db", "alpha", folder="f1", id="id-a")
        + host_text(2, "web", "bravo", folder="f1", id="id-b")
        + host_text(3, "stale", "charlie", folder="f2", id="id-c")
    )
    reading = configfile.read_config(text)
    assert reading.ambiguous_folders == frozenset({"f1"})

    read = store.read_export(reading, PASSWORD, legacy=False)

    assert [(h.name, h.folder, h.group) for h in read.hosts] == [
        ("alpha", "", "db"),
        ("bravo", "", "web"),
        ("charlie", "f2", "stale"),
    ]
    assert list(read.folders.folders) == ["f1", "f2"]
    store.sync_folders(read.groups, read.folders)
    assert [(h.name, h.folder, h.group) for h in read.hosts] == [
        ("alpha", "f2", "db"),
        ("bravo", "f1", "web"),
        ("charlie", "f2", "db"),
    ]


def test_the_read_counts_the_repairs_of_the_folder_tree() -> None:
    read = read_of(
        "[folder a1]\nname = ops\nparent =\n\n"
        "[folder b2]\nname = we/ird\nparent = a1\n\n"
        "[folder c3]\nname = lost\nparent = nowhere\n\n" + host_text(1, "ops/we/ird", "alpha")
    )

    assert read.fixes == 2
    assert {fid: (f.name, f.parent) for fid, f in read.folders.folders.items()} == {
        "a1": ("ops", ""),
        "b2": ("we_ird", "a1"),
        "c3": ("lost", ""),
    }


def test_a_file_with_nothing_repaired_counts_none() -> None:
    read = read_of("[folder a1]\nname = ops\nparent =\n\n" + host_text(1, "ops", "alpha"))

    assert read.fixes == 0


def test_the_hosts_are_not_filed_in_the_folders_the_file_gives_them() -> None:
    """The import draws the tree, which files the hosts, and `updateTree` is what makes a folder
    for a file with none: until then the tree is empty, and a host keeps the group and the
    folder the file gave it, whatever the folders say."""
    bare = read_of(host_text(1, "ops", "router", id="id-a"))
    named = read_of(
        "[folder f1]\nname = ops\nparent =\n\n" + host_text(1, "stale", "router", folder="f1")
    )

    assert bare.folders.folders == {}
    assert [(h.folder, h.group) for h in bare.hosts] == [("", "ops")]
    assert [(h.folder, h.group) for h in named.hosts] == [("f1", "stale")]
    assert list(named.groups) == ["stale"]
    assert list(named.folders.folders) == ["f1"]


def test_a_name_repeated_in_a_folder_is_left_for_the_import_to_tell_apart() -> None:
    """Told apart once the hosts are filed, and in the file's order, which the import does after
    it has drawn the tree once (#351)."""
    read = read_of(
        host_text(1, "ops", "router", id="id-a") + host_text(2, "ops", "router", id="id-b")
    )

    assert [h.name for h in read.hosts] == ["router", "router"]


@pytest.mark.parametrize(
    ("broken", "refused"),
    [
        ("[host 2]\ngroup = ops\nname = broken\nhost = h\npass =\n\n", configparser.NoOptionError),
        (host_text(2, "ops", "broken", **{"backspace-key": "hunter2"}), hosts.NotAWholeNumber),
    ],
    ids=["no user", "a word for a number"],
)
def test_a_host_that_cannot_be_read_refuses_the_whole_file(
    broken: str, refused: type[Exception]
) -> None:
    """Where a load of gcm.conf puts the section aside and goes on, an import replaces the
    list, and has nowhere to keep it: the error passes through, whichever host it was."""
    text = host_text(1, "ops", "fine", id="id-a") + broken + host_text(3, "ops", "also", id="id-c")

    with pytest.raises(refused):
        read_of(text)


def test_opening_an_export_reads_none_of_its_hosts(tmp_path: Path) -> None:
    """The import asks "Server list will be overwritten, continue?" between the two: a file whose
    password is right and whose host cannot be read is asked about, and then refused. So the
    password is checked without reading a host, and only the read refuses the file."""
    path = tmp_path / "hosts.ini"
    check = crypto.encrypt(PASSWORD, PASSWORD[::-1])
    path.write_text(
        f"[gcm]\ngcm = {check}\n\n[host 1]\ngroup = ops\nname = broken\nhost = h\npass =\n",
        encoding="utf-8",
    )

    opened = store.open_export(path, PASSWORD)

    assert opened.legacy is False
    with pytest.raises(configparser.NoOptionError):
        store.read_export(opened.reading, PASSWORD, legacy=opened.legacy)


# -- an export made with a line end in its password (#670) ----------------------------------


def exported_with(path: Path, password: str) -> None:
    """An export of `a_list()` under `password`, written to `path` as an older GCM wrote one
    where its prompt kept the line end a pasted password brought: `password` holds it."""
    groups, tree = a_list()
    config = store.export_config(groups, tree, password, crypto.encrypt)
    path.write_text(text_of(config), encoding="utf-8")


def test_an_export_made_with_a_line_end_in_its_password_opens_with_the_password_alone(
    tmp_path: Path,
) -> None:
    """The prompt no longer takes the line end in, so nobody can type it: the password is tried
    once more with a line feed added, and the hosts are read with the one that opened the file."""
    path = tmp_path / "hosts.ini"
    exported_with(path, "s3cret\n")

    opened = store.open_export(path, "s3cret")

    assert opened.password == "s3cret\n"
    assert opened.legacy is False
    read = store.read_export(opened.reading, opened.password, legacy=opened.legacy)
    assert {host.name: (host.password, host.unread_pass) for host in read.hosts} == {
        "web": ("s3cret", ""),
        "old": ("", ""),
        "nas": ("contraseña", ""),
    }


def test_an_export_made_without_a_line_end_is_opened_with_the_password_as_typed(
    tmp_path: Path,
) -> None:
    path = tmp_path / "hosts.ini"
    exported_with(path, "s3cret")

    opened = store.open_export(path, "s3cret")

    assert opened.password == "s3cret"


@pytest.mark.parametrize("made_with", ["s3cret", "s3cret\n"], ids=["without", "with a line end"])
@pytest.mark.parametrize(
    "given",
    ["S3cret", "s3cre", "", " s3cret", "s3cret ", "s3cret\r\n"],
    ids=["case", "a character short", "none", "a space before", "a space after", "CR LF"],
)
def test_a_wrong_password_stays_wrong_whether_or_not_the_export_was_made_with_a_line_end(
    tmp_path: Path, made_with: str, given: str
) -> None:
    """The second try is no way round a wrong password: it adds one line feed to what was given
    and tries nothing else, so a password is the export's with the line feed or without it, and
    no other."""
    path = tmp_path / "hosts.ini"
    exported_with(path, made_with)

    with pytest.raises(crypto.DecryptionError):
        store.open_export(path, given)

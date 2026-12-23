"""An export imports by the format its own texts show, and what it imports is saved (#601, #654).

The import used to read an export as XOR where `conf.VERSION` was 0, and as AES otherwise. That
number says what the gcm.conf GCM started from held, and a GCM that started with none holds 0
until it is started again, since a save does not change it. So a GCM just installed refused every
export from a GCM in use, with "Invalid password" for the right one, and a GCM in use refused an
export from before AES. And the import was not saved, so the list was lost where GCM ended
without saving: killed, or crashed, before the next change.

Seven files under tests/fixtures/exports/ are an export of each writer, each written by the real
export of a commit, as tests/helpers/write_old_export.py says: `xor.ini` by the export of 6f77fb1
(1.2.0) with its own `encrypt_old` in place of its AES, `aes-6f77fb1.ini`, `aes-1a46e26.ini` and
`aes-7c3a1a7.ini` by the AES of 1.2.0, of 1.2.1 and of a build before 058bdd7, which took a
block's bytes by rows (#650), `aes-058bdd7.ini` and `aes-4a163fe.ini` by the two writers of AES
without a prefix, and `v2.ini` by 3cc0826, of the newest format. Each holds the five hosts in
`HOSTS`, under the password `export-pw`.

The tests go through the real `on_importar_servidores1_activate`, and through the real
`on_exportar_servidores1_activate` where one needs the export of a GCM in use, with the
dialogs they draw recorded and the real `writeConfig` as GCM saves.

An export is written whole or not at all (#616). It reads no `<name>.tmp` beside the file chosen:
a leftover there stopped an export with nothing said, or was carried into it. A failure shows one
message with the reason and leaves the folder as it was, an earlier export of that name included.

`test_an_export_comes_back_in_a_new_gcm_against_real_gtk` draws the real GTK too: three GCMs,
each a real application in a process of its own, one in use that exports, one just installed
that imports, and a third that starts on what the second saved. A person's part, the file
chooser, the password box and the messages, is done by a timer in each process.
"""

from __future__ import annotations

import base64
import configparser
import json
import logging
import os
import signal
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from gnome_connection_manager.utils import crypto
from gnome_connection_manager.utils.hosts import HostUtils
from tests.test_config import RefusalDialog, _wmain_that_saves, make_host, saved_sections, started
from tests.test_configfile import MODE_BITS, UMASKS, mode_of, umask
from tests.test_connections import glib_complaints
from tests.test_failed_save import (
    CAUSES,
    FAILED,
    Message,
    allow_the_folder,
    listing,
    refuse_the_folder,
)
from tests.test_hosts import attributes, make_host_unlike_the_defaults

if TYPE_CHECKING:
    import types
    from collections.abc import Callable

FIXTURES = Path(__file__).parent / "fixtures" / "exports"
PASSWORD = "export-pw"

# Group, name and password of each host in a fixture, in the order the export lists them: the
# same as `HOSTS` in tests/helpers/write_old_export.py, which made them.
HOSTS = [
    ("ops/prod", "web", "s3cret"),
    ("ops/prod", "db", "p" * 40),
    ("ops/prod", "block", "0123456789abcdef"),
    ("home", "nas", "contraseña"),
    ("home", "none", ""),
]

# What GCM holds of each host once a fixture is imported, by the host's name: where it is, its
# description, address, user and port, its password, and the text of one it could not read.
EXPECTED = {
    name: (group, f"the {name} host", f"{name}.example.com", f"user-{name}", "22", password, "")
    for group, name, password in HOSTS
}

# Each fixture by the format of its `[gcm]` text: the newest has a prefix, the five of AES without
# one are 32 bytes, an IV and a block, and XOR's is the 9 bytes of the password. Three of those
# five are AES by rows, which 1.2.0, 1.2.1 and a build before 058bdd7 wrote (#650).
FIXTURE_FILES = {
    "xor": "xor.ini",
    "aes-6f77fb1": "aes-6f77fb1.ini",
    "aes-1a46e26": "aes-1a46e26.ini",
    "aes-7c3a1a7": "aes-7c3a1a7.ini",
    "aes-058bdd7": "aes-058bdd7.ini",
    "aes-4a163fe": "aes-4a163fe.ini",
    "v2": "v2.ini",
}
BY_ROWS = ["aes-6f77fb1", "aes-1a46e26", "aes-7c3a1a7"]

# The two values `conf.VERSION` has: 0 where GCM started with no gcm.conf, and for as long as
# it runs, and the string "1" that a saved one holds.
VERSIONS = pytest.mark.parametrize(
    "version", [0, "1"], ids=["started with no gcm.conf", "started with a saved gcm.conf"]
)
FORMATS = pytest.mark.parametrize("export_file", list(FIXTURE_FILES))


def held(app_module: types.ModuleType) -> dict[str, tuple[str, ...]]:
    """Each host GCM holds, by its name: what `EXPECTED` has for it."""
    return {
        host.name: (
            host.group,
            host.description,
            host.host,
            host.user,
            host.port,
            host.password,
            host.unread_pass,
        )
        for filed in app_module.groups.values()
        for host in filed
    }


class Session:
    """A Wmain that exports and imports through its real handlers, and saves as GCM saves.

    Its dialogs are `Message`s, answered OK, and the file and the password they ask for are
    what `answer` sets. `told` is what GCM said besides its questions, in order, and `asked`
    its questions.
    """

    def __init__(self, app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> None:
        self.app = app_module
        self.monkeypatch = monkeypatch
        wmain = _wmain_that_saves(app_module)
        wmain.window = object()
        # The tree is drawn by filing the hosts, as the real one begins by doing.
        wmain.updateTree = app_module.sync_folders
        self.wmain: Any = wmain
        self.config = Path(app_module.CONFIG_FILE)

    def answer(self, path: Path | None, password: str | None) -> None:
        self.monkeypatch.setattr(
            self.app, "show_open_dialog", lambda **_kwargs: None if path is None else str(path)
        )
        self.monkeypatch.setattr(self.app, "inputbox", lambda *_args, **_kwargs: password)

    def export(self, path: Path, password: str) -> None:
        self.answer(path, password)
        self.wmain.on_exportar_servidores1_activate(None)

    def import_(self, path: Path | None, password: str | None) -> None:
        self.answer(path, password)
        self.wmain.on_importar_servidores1_activate(None)

    def dialogs(self, *, question: bool) -> list[Message]:
        asking = self.app.Gtk.MessageType.QUESTION
        return [
            shown for shown in RefusalDialog.shown if (shown.message_type == asking) is question
        ]

    @property
    def told(self) -> list[str]:
        return [dialog.text for dialog in self.dialogs(question=False)]

    @property
    def asked(self) -> list[str]:
        return [dialog.text for dialog in self.dialogs(question=True)]

    def say(self, text: str) -> str:
        """What GCM says for `text`, in the locale the test runs in."""
        translated: str = self.app._(text)
        return translated


@pytest.fixture
def session(app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> Session:
    """A GCM in use: its key made and held, and no list yet."""
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(Message, "answer", app_module.Gtk.ResponseType.OK)
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", Message)
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "folders", app_module.FolderTree())
    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setenv("USER", "tester")
    monkeypatch.setattr(app_module, "enc_passwd", "the key")
    Path(app_module.KEY_FILE).parent.mkdir(parents=True)
    Path(app_module.KEY_FILE).write_text("the key")
    return Session(app_module, monkeypatch)


def a_list_in_use(app_module: types.ModuleType, session: Session) -> bytes:
    """GCM in use has a list of its own, saved: that list's gcm.conf, as it is now."""
    app_module.groups["ops/prod"] = [make_host(app_module)]
    session.wmain.writeConfig()
    return session.config.read_bytes()


# -- the fixtures -----------------------------------------------------------------------


@FORMATS
def test_each_fixture_holds_the_hosts_the_tests_expect_in_the_format_it_is_named_for(
    export_file: str,
) -> None:
    """A fixture written again by tests/helpers/write_old_export.py is still what these tests
    are about: an export of that format, with those hosts."""
    config = saved_sections(FIXTURES / FIXTURE_FILES[export_file])

    listed = [
        (config.get(each, "group"), config.get(each, "name"))
        for each in config.sections()
        if each.startswith("host ")
    ]
    assert listed == [(group, name) for group, name, _password in HOSTS]
    check = config.get("gcm", "gcm")
    if export_file == "v2":
        assert check.startswith(crypto._KDF_PREFIX)
    else:
        assert not check.startswith(crypto._KDF_PREFIX)
        assert len(base64.b64decode(check)) == (9 if export_file == "xor" else 32)


# -- an export of every format, whatever GCM started from (#601) ------------------------


@VERSIONS
@FORMATS
def test_an_export_of_any_format_imports_whatever_gcm_started_from(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    export_file: str,
    version: int | str,
) -> None:
    """Before #601 the format came from `conf.VERSION`: the XOR file imported only from 0, and
    the AES files GCM read then only from "1", each said "Invalid password" from the other.
    Every file here is read from either, the AES by rows of 1.2.0, 1.2.1 and a build before
    058bdd7 since #650."""
    monkeypatch.setattr(app_module.conf, "VERSION", version)

    session.import_(FIXTURES / FIXTURE_FILES[export_file], PASSWORD)

    assert session.told == []
    assert session.asked == [session.say("Server list will be overwritten, continue?")]
    assert held(app_module) == EXPECTED


@VERSIONS
@pytest.mark.parametrize("given", ["not-it", ""], ids=["another password", "no password"])
@FORMATS
def test_a_password_that_is_not_the_exports_is_refused_whatever_gcm_started_from(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    export_file: str,
    given: str,
    version: int | str,
) -> None:
    """Said once and alone, with the list as it was and nothing saved. None of the four formats,
    XOR, AES by rows, AES without a prefix and the newest, is read with a password it was not
    made with."""
    monkeypatch.setattr(app_module.conf, "VERSION", version)
    mine = {"ops/prod": [make_host(app_module)]}
    monkeypatch.setattr(app_module, "groups", mine)

    session.import_(FIXTURES / FIXTURE_FILES[export_file], given)

    assert session.told == [session.say("Invalid password")]
    assert session.asked == []
    assert app_module.groups is mine
    assert not session.config.exists()


def bare_aes(secret: str, text: str) -> str:
    """`text` as AES without a prefix, under `secret`, with an IV that is always the same, so
    that what another key reads of it does not change from one run to the next."""
    assert len(text) < 16
    iv = b"i" * 16
    key = crypto._password_to_key(secret)
    padded = crypto._pkcs7_pad(text.encode("utf-8"))
    stream = next(crypto._generate_keystream(key, iv))
    body = bytes(a ^ b for a, b in zip(padded, stream, strict=True))
    return base64.b64encode(iv + body).decode("ascii")


def export_with(check: str, stored: str) -> str:
    """An export of one host, `web`, with `check` for its `[gcm]` text and `stored` for its
    password."""
    lines = [
        "[gcm]",
        f"gcm = {check}",
        "",
        "[host 1]",
        "group = ops",
        "name = web",
        "host = web.example.com",
        "user = root",
        f"pass = {stored}",
        "",
    ]
    return "\n".join(lines)


@VERSIONS
def test_an_export_of_the_newest_format_made_with_no_password_opens_with_none(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    version: int | str,
) -> None:
    """The newest format needs no password to be made: its key is the empty one."""
    monkeypatch.setattr(app_module.conf, "VERSION", version)
    path = tmp_path / "hosts.ini"
    path.write_text(export_with(crypto.encrypt("", ""), crypto.encrypt("", "s3cret")))

    session.import_(path, "")

    assert session.told == []
    assert held(app_module) == {"web": ("ops", "", "web.example.com", "root", "22", "s3cret", "")}


@VERSIONS
@pytest.mark.parametrize("format_", ["AES without a prefix", "XOR"])
def test_an_old_export_made_with_no_password_opens_and_names_the_passwords_it_cannot_read(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    format_: str,
    version: int | str,
) -> None:
    """Before a54bad0 (#138) an empty password stood for the exporter's own key, so the check
    of the export is of the empty one and each host's password is not. XOR wrote no check at
    all for an empty key. The hosts are kept as they are, and named."""
    monkeypatch.setattr(app_module.conf, "VERSION", version)
    own_key = "testerthe key"
    if format_ == "XOR":
        check, stored = "", crypto.encrypt_old(own_key, "s3cret")
    else:
        check, stored = bare_aes("", ""), bare_aes(own_key, "s3cret")
        assert crypto.decrypt(own_key, stored) == "s3cret"
    path = tmp_path / "old.ini"
    path.write_text(export_with(check, stored))

    session.import_(path, "")

    assert session.told == [
        session.say(
            "Some stored passwords could not be read, so GCM connects to these hosts without one."
        )
    ]
    [host] = [each for filed in app_module.groups.values() for each in filed]
    assert (host.name, host.password, host.unread_pass) == ("web", "", stored)


def test_an_export_made_with_a_pasted_line_end_in_its_password_imports_with_the_password_alone(
    session: Session, app_module: types.ModuleType, tmp_path: Path
) -> None:
    """An older GCM's prompt kept the line end a pasted password brought, which dots hide, and
    the export holds it. The prompt leaves it out now (#670), so the password alone is what is
    typed, and the host's password is read with the one that opened the file: with the one typed
    it would be kept unread and named."""
    path = tmp_path / "hosts.ini"
    made_with = "s3cret\n"
    path.write_text(
        export_with(
            crypto.encrypt(made_with, made_with[::-1]), crypto.encrypt(made_with, "hunter2")
        )
    )

    session.import_(path, "s3cret")

    assert session.told == []
    assert session.asked == [session.say("Server list will be overwritten, continue?")]
    assert held(app_module) == {"web": ("ops", "", "web.example.com", "root", "22", "hunter2", "")}


# -- the import is saved, once it is complete (#654) ------------------------------------


@VERSIONS
def test_an_import_is_in_gcm_conf_at_once_with_its_passwords_encrypted_for_this_gcm(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    version: int | str,
) -> None:
    """GCM killed before the next change lost the import, and the old list was back. The file
    is a GCM's own, its passwords in its own key and not the export's: a GCM started from it
    reads them."""
    monkeypatch.setattr(app_module.conf, "VERSION", version)
    passwords = {name: password for _group, name, password in HOSTS}

    session.import_(FIXTURES / "v2.ini", PASSWORD)

    written = saved_sections(session.config)
    assert sorted(
        written.get(each, "name") for each in written.sections() if each.startswith("host ")
    ) == sorted(EXPECTED)
    assert {name: host.password for name, host in started(app_module).items()} == passwords


@VERSIONS
@pytest.mark.parametrize("export_file", BY_ROWS)
def test_an_export_of_aes_by_rows_is_saved_with_every_password_in_the_newest_format(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    export_file: str,
    version: int | str,
) -> None:
    """What 1.2.0, 1.2.1 and a build before 058bdd7 wrote is read at the import, and the save
    that follows it writes each password as GCM does now, behind `v2$`: the host with none
    too (#650)."""
    monkeypatch.setattr(app_module.conf, "VERSION", version)
    passwords = {name: password for _group, name, password in HOSTS}

    session.import_(FIXTURES / FIXTURE_FILES[export_file], PASSWORD)

    written = saved_sections(session.config)
    stored = {
        written.get(each, "name"): written.get(each, "pass")
        for each in written.sections()
        if each.startswith("host ")
    }
    assert sorted(stored) == sorted(EXPECTED)
    assert {name for name, text in stored.items() if not crypto.is_marked(text)} == set()
    assert {name: host.password for name, host in started(app_module).items()} == passwords


# A host that repeats the name of the first, with another address and no id, and a password
# that is not the export's: it is renamed, and its password is one GCM cannot read.
REPEATED_HOST = """
[host 6]
group = ops/prod
name = web
host = 10.9.9.9
user = other
pass = {stored}
"""


def with_a_repeated_name(tmp_path: Path) -> Path:
    """v2.ini and a host that repeats a name in it, and has the password of another export."""
    path = tmp_path / "repeated.ini"
    text = (FIXTURES / "v2.ini").read_text()
    path.write_text(text + REPEATED_HOST.format(stored=crypto.encrypt("another-export", "oops")))
    return path


@VERSIONS
def test_the_import_is_saved_before_the_messages_that_wait_to_be_answered(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    version: int | str,
) -> None:
    """A message is modal, so GCM killed while one is up lost the import. Each is shown with
    gcm.conf as it will be left, the renamed host in it: the save follows the rename, and
    comes before both."""
    shown_with: list[bytes | None] = []

    class Reading(Message):
        def run(self) -> object:
            if self.message_type != app_module.Gtk.MessageType.QUESTION:
                shown_with.append(session.config.read_bytes() if session.config.exists() else None)
            return super().run()

    monkeypatch.setattr(app_module.Gtk, "MessageDialog", Reading)
    monkeypatch.setattr(app_module.conf, "VERSION", version)

    session.import_(with_a_repeated_name(tmp_path), PASSWORD)

    assert session.told == [
        session.say(
            "Some hosts had the name of another host in their folder, so GCM renamed them."
        ),
        session.say(
            "Some stored passwords could not be read, so GCM connects to these hosts without one."
        ),
    ]
    final = session.config.read_bytes()
    assert shown_with == [final, final]
    assert b"name = web (2)" in final


@VERSIONS
@pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="a folder's mode bits are POSIX behaviour, and root is not bound by them",
)
def test_a_save_that_fails_is_told_first_and_the_hosts_stay_in_gcm(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    version: int | str,
) -> None:
    """The import is in the window, and the person is told at once that it is not saved,
    before the messages about the hosts it holds."""
    folder = Path(app_module.CONFIG_DIR)
    monkeypatch.setattr(app_module.conf, "VERSION", version)
    path = with_a_repeated_name(tmp_path)

    refuse_the_folder(folder)
    try:
        session.import_(path, PASSWORD)
    finally:
        allow_the_folder(folder)

    [failed, *others] = session.dialogs(question=False)
    assert failed.text == session.say(FAILED)
    file, reason, _blank, _advice = failed.detail.split("\n")
    assert file == app_module.CONFIG_FILE
    assert "Permission denied" in reason
    assert len(others) == 2
    assert sorted(held(app_module)) == sorted([*EXPECTED, "web (2)"])
    assert not session.config.exists()


# -- an import that is refused or cancelled changes nothing -----------------------------


def edited(tmp_path: Path, old: str, new: str) -> Path:
    """A copy of v2.ini with its first `old` replaced by `new`, which it must have had."""
    text = (FIXTURES / "v2.ini").read_text()
    changed = text.replace(old, new, 1)
    assert changed != text, f"{old!r} is not in v2.ini"
    path = tmp_path / "edited.ini"
    path.write_text(changed)
    return path


@pytest.mark.parametrize(
    "refusal",
    [
        "no file chosen",
        "no password given",
        "another password",
        "the question cancelled",
        "no [gcm] section",
        "a host without a user",
    ],
)
def test_an_import_that_is_refused_or_cancelled_changes_and_saves_nothing(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    refusal: str,
) -> None:
    """Each refusal the import has, at its own step. None leaves a list that is half the old
    and half the new, or saves one: gcm.conf is as it was, byte for byte, and so is the list."""
    monkeypatch.setattr(app_module.conf, "VERSION", "1")
    before = a_list_in_use(app_module, session)
    mine, names = app_module.groups, held(app_module)
    path: Path | None = FIXTURES / "v2.ini"
    password: str | None = PASSWORD
    if refusal == "no file chosen":
        path = None
    elif refusal == "no password given":
        password = None
    elif refusal == "another password":
        password = "not-it"
    elif refusal == "the question cancelled":
        monkeypatch.setattr(Message, "answer", app_module.Gtk.ResponseType.CANCEL)
    elif refusal == "no [gcm] section":
        path = edited(tmp_path, "[gcm]", "[other]")
    else:
        path = edited(tmp_path, "user = user-web\n", "")

    session.import_(path, password)

    assert session.config.read_bytes() == before
    assert app_module.groups is mine
    assert held(app_module) == names
    question = session.say("Server list will be overwritten, continue?")
    if refusal in ("no file chosen", "no password given"):
        assert (session.told, session.asked) == ([], [])
    elif refusal == "another password":
        assert (session.told, session.asked) == ([session.say("Invalid password")], [])
    elif refusal == "the question cancelled":
        assert (session.told, session.asked) == ([], [question])
    else:
        [said] = session.told
        assert said.startswith(session.say("Invalid file"))
        assert session.asked == ([] if refusal == "no [gcm] section" else [question])


# -- the folder tree an import repairs is counted in the log ----------------------------


@pytest.mark.parametrize(
    ("slashed", "logged"),
    [
        ([], []),
        (["prod"], ["Repaired 1 problem(s) in the folder tree"]),
        (["prod", "home"], ["Repaired 2 problem(s) in the folder tree"]),
    ],
    ids=["a clean export", "one folder with a / in its name", "two of them"],
)
def test_an_import_logs_how_many_problems_it_repaired_in_the_folder_tree(
    session: Session,
    app_module: types.ModuleType,
    caplog: pytest.LogCaptureFixture,
    tmp_path: Path,
    slashed: list[str],
    logged: list[str],
) -> None:
    """A `/` in a folder's name is repaired as the folders are read, and the log says how many
    problems that was: one warning, with the count, and none where nothing needed repair. A load
    of gcm.conf says it too, and tests/test_trace_areas.py holds that line; the import is the
    other place that reads the folders, and nothing held its line until #629 moved the read."""
    text = (FIXTURES / "v2.ini").read_text()
    for name in slashed:
        line = f"name = {name}\n"
        assert text.count(line) == 1, f"{line!r} is not one line of v2.ini"
        text = text.replace(line, f"name = {name[:2]}/{name[2:]}\n")
    path = tmp_path / "slashed.ini"
    path.write_text(text)

    with caplog.at_level(logging.WARNING, logger="gnome_connection_manager"):
        session.import_(path, PASSWORD)

    assert caplog.messages == logged
    assert session.told == []
    assert sorted(held(app_module)) == sorted(EXPECTED)


# -- a GCM just installed, and the export of one in use ---------------------------------


def three_hosts() -> list[Any]:
    """Hosts that differ from the defaults in every attribute, with a password that is not
    ASCII, one with spaces at both ends and in the middle, and one with none, filed in no
    folder yet and in no place."""
    made = []
    for number, (name, password) in enumerate(
        (("primary", " top secret "), ("second", "contraseña"), ("third", "")), 1
    ):
        host = make_host_unlike_the_defaults()
        host.name, host.password, host.id = name, password, f"ab12cd3{number}"
        host.folder, host.position = "", None
        made.append(host)
    return made


def test_an_export_comes_back_in_a_new_gcm(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """The three GCMs of the report. One in use exports. One just installed, with no gcm.conf
    and `conf.VERSION` 0 as `Wmain.__init__` leaves them, imports. A third starts on what the
    second saved. The third holds what the first did, every attribute of every host, with
    passwords that the first and the second encrypt in keys of their own."""
    monkeypatch.setattr(app_module.conf, "VERSION", "1")
    made = three_hosts()
    monkeypatch.setattr(app_module, "groups", {"infra/core": made})
    session.export(tmp_path / "hosts.ini", PASSWORD)
    sent = {host.name: attributes(host) for host in made}
    assert [host.password for host in made] == [" top secret ", "contraseña", ""]

    Path(app_module.KEY_FILE).unlink()
    monkeypatch.setattr(app_module, "enc_passwd", "")
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "folders", app_module.FolderTree())
    monkeypatch.setattr(app_module.conf, "VERSION", 0)
    app_module.initialise_encyption_key()
    session.import_(tmp_path / "hosts.ini", PASSWORD)

    assert session.told == []
    assert app_module.conf.VERSION == 0
    imported = {host.name: attributes(host) for each in app_module.groups.values() for host in each}
    assert imported == sent
    third = started(app_module)
    assert {name: attributes(host) for name, host in third.items()} == sent


# -- an export, written whole or not at all (#616) --------------------------------------


@pytest.fixture
def export_folder(tmp_path: Path) -> Path:
    """A folder of the test's own to export into: `tmp_path` holds the HOME GCM saves under."""
    folder = tmp_path / "exports"
    folder.mkdir()
    return folder


@pytest.fixture
def three(
    session: Session, app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> list[Any]:
    """The three hosts GCM holds, which an export of it lists."""
    made = three_hosts()
    monkeypatch.setattr(app_module, "groups", {"infra/core": made})
    return made


def exported_names(path: Path) -> list[str]:
    """The name of each host an export holds, in its order."""
    written = saved_sections(path)
    return [written.get(each, "name") for each in written.sections() if each.startswith("host ")]


def exported_once(session: Session, folder: Path) -> tuple[Path, dict[str, bytes]]:
    """An export in `folder`, and what `folder` holds with it there: what an export of the same
    name that fails must leave as it is."""
    target = folder / "hosts.ini"
    session.export(target, PASSWORD)
    assert session.told == []
    kept = listing(folder)
    assert list(kept) == ["hosts.ini"]
    return target, kept


def said_invalid(session: Session, message: str) -> bool:
    """Whether `message` is the one an export that fails shows: "Invalid file", and the reason."""
    return message.startswith(f"{session.say('Invalid file')}: ")


# What lies beside the export's name as `<name>.tmp` when it is made: another export, which has
# a `[gcm]` section of its own, and a file of the user's own, which has a host in it.
LEFTOVERS = {
    "another export": (FIXTURES / "v2.ini").read_bytes(),
    "a file of the user's own": b"[notes]\nabout = mine\n\n[host 9]\nname = stranger\n",
}


@pytest.mark.parametrize("leftover", list(LEFTOVERS))
def test_a_file_named_for_the_export_with_tmp_after_it_is_neither_read_nor_touched(
    session: Session, three: list[Any], export_folder: Path, leftover: str
) -> None:
    """An export starts from nothing. It read that file first: another export there repeated
    the `[gcm]` section, which stopped the export with nothing said, and a file of the user's own
    had its hosts carried into the export. Now nothing is said, the export holds only the hosts
    GCM holds, and that file is as it was."""
    target = export_folder / "hosts.ini"
    left = export_folder / "hosts.ini.tmp"
    left.write_bytes(LEFTOVERS[leftover])

    session.export(target, PASSWORD)

    assert (session.told, session.asked) == ([], [])
    assert exported_names(target) == [host.name for host in three]
    assert left.read_bytes() == LEFTOVERS[leftover]
    assert sorted(listing(export_folder)) == ["hosts.ini", "hosts.ini.tmp"]


@pytest.mark.parametrize(("cause", "put_right"), CAUSES)
def test_an_export_that_cannot_be_written_says_why_and_leaves_the_folder_as_it_was(
    session: Session,
    three: list[Any],
    export_folder: Path,
    cause: Callable[[Path], int],
    put_right: Callable[[Path], None],
) -> None:
    """One message with the reason, an earlier export of that name as it was, and no file of
    the failed one beside it. A folder GCM may not write in refuses the file at once. A disk
    that takes no byte refuses it once it is made, which is where a cut-short file was left."""
    target, kept = exported_once(session, export_folder)

    code = cause(export_folder)
    try:
        session.export(target, PASSWORD)
    finally:
        put_right(export_folder)

    [message] = session.told
    assert said_invalid(session, message)
    assert os.strerror(code) in message
    assert listing(export_folder) == kept


def test_a_character_the_encoding_lacks_is_a_failed_export_too(
    session: Session, three: list[Any], export_folder: Path
) -> None:
    """A lone surrogate is how Python keeps a byte of a name that is not text, and no encoding
    has it. Its error is a UnicodeError, which is no OSError: the export raised it, and showed
    no message."""
    target, kept = exported_once(session, export_folder)
    three[0].description = "name\udce9"

    session.export(target, PASSWORD)

    [message] = session.told
    assert said_invalid(session, message)
    assert "can't encode" in message
    assert listing(export_folder) == kept


def test_an_export_that_cannot_take_the_name_of_a_folder_leaves_it_as_it_was(
    session: Session, three: list[Any], export_folder: Path
) -> None:
    """The file is whole before it is given the name, and a folder has that name: the rename
    is refused, with the file made for the export already written, and it is not left."""
    target = export_folder / "hosts.ini"
    target.mkdir()
    kept = listing(export_folder)
    assert kept == {"hosts.ini/": b""}

    session.export(target, PASSWORD)

    [message] = session.told
    assert said_invalid(session, message)
    assert listing(export_folder) == kept


def test_a_fault_of_gcms_own_in_an_export_is_shown_by_its_class_alone_and_raised(
    session: Session,
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    three: list[Any],
    export_folder: Path,
) -> None:
    """Its text could quote a stored value, so only its class is said (#522), and the fault is
    raised on for its traceback. An earlier export is as it was."""

    def broken(*_args: object, **_kwargs: object) -> None:
        raise KeyError("topsecret")

    target, kept = exported_once(session, export_folder)
    monkeypatch.setattr(app_module.store, "export_config", broken)

    with pytest.raises(KeyError):
        session.export(target, PASSWORD)

    [message] = session.told
    assert message == f"{session.say('Invalid file')}: KeyError"
    assert "topsecret" not in message
    assert listing(export_folder) == kept


@pytest.mark.skipif(
    sys.platform == "win32", reason="`os.pathconf` and its limit on a name are POSIX behaviour"
)
def test_an_export_may_have_the_longest_name_the_folder_allows(
    session: Session, three: list[Any], export_folder: Path
) -> None:
    """The file made for an export has a name of its own, so the export's name is not lengthened
    by `.tmp`: one at the folder's limit is exported, where that name and `.tmp` was too long."""
    longest = os.pathconf(export_folder, "PC_NAME_MAX")
    target = export_folder / ("h" * (longest - len(".ini")) + ".ini")
    assert len(target.name) == longest

    session.export(target, PASSWORD)

    assert session.told == []
    assert list(listing(export_folder)) == [target.name]
    assert exported_names(target) == [host.name for host in three]


@MODE_BITS
def test_an_export_has_the_mode_a_file_the_user_saves_has(
    session: Session, three: list[Any], export_folder: Path
) -> None:
    """The umask decides, as for a file saved from any program, since the user chooses where
    it goes. Each umask exports over the export the one before made, whose mode decides
    nothing, and the result is the mode of a new file: 0o666 less the umask."""
    target = export_folder / "hosts.ini"
    modes = {}
    for mask in UMASKS:
        with umask(mask):
            session.export(target, PASSWORD)
        modes[oct(mask)] = oct(mode_of(target))

    assert session.told == []
    assert modes == {oct(mask): oct(0o666 & ~mask) for mask in UMASKS}


# -- the same three GCMs, as real GTK in processes of their own -------------------------

REPO = Path(__file__).resolve().parents[1]

# The text of the key file the first GCM is given, and the login name each GCM runs under:
# `get_password` joins them into what that GCM's stored passwords are encrypted with.
KEY = "0123456789abcdef0123456789abcdef"
LOGIN = "tester"

# What the second GCM shows, as app.py has it in English: a scenario runs in C.UTF-8, which GCM
# never translates.
OVERWRITE = "Server list will be overwritten, continue?"
RENAMED = "Some hosts had the name of another host in their folder, so GCM renamed them."

# A host added to the export by hand, with the name of the export's first and another address,
# and no id of its own: the import renames it, and says so.
REPEATING = """
[host 4]
group = infra/core
name = primary
host = 10.9.9.9
user = other
pass =
"""

# One GCM of the scenario, `job` saying which. What a person does is done here: the file chooser,
# the password box and each message are found among the toplevels and answered, each window once,
# by a timer that runs through their modal loops. Each GCM prints one line last, what it holds.
_SCENARIO = r"""
import json, os, signal, sys
from pathlib import Path
job = json.loads(sys.argv[1])
sys.argv = ["gcm"]
import gi
gi.require_version("Gdk", "3.0"); gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import GLib, Gtk
from gnome_connection_manager import app

assert app.CONFIG_DIR.startswith(os.environ["HOME"]), app.CONFIG_DIR
app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
app.configpaths.ensure(Path(app.CONFIG_DIR))
application = app.GcmApplication()
export = Path(job["export"])
shown, chosen, answered = [], [], []

def met(window, seen):
    return any(window is each for each in seen)

def report():
    hosts = {}
    for filed in app.groups.values():
        for host in filed:
            hosts[host.name] = {name: value for name, value in vars(host).items() if name != "i"}
    folders = sorted(app.folders.path_for(each) for each in app.folders.folders)
    facts = {"version": app.conf.VERSION, "hosts": hosts, "folders": folders, "shown": shown}
    print(json.dumps(facts), flush=True)

def choose(window):
    # The file is given once, and the chooser answered once it holds it (#675). One that opens a
    # file takes it only when its folder is loaded, which it shows by holding the first entry:
    # given a file before that, GTK loads the folder a second time and can forget the file. One
    # that saves is told its folder again: with the name alone, it lost most answers so early.
    if not met(window, chosen):
        if window.get_action() == Gtk.FileChooserAction.SAVE:
            chosen.append(window)
            window.set_current_folder(str(export.parent))
            window.set_current_name(export.name)
        elif window.get_filename():
            chosen.append(window)
            window.set_filename(str(export))
    elif window.get_filename() == str(export):
        answered.append(window)
        window.response(Gtk.ResponseType.OK)

def answer():
    for window in Gtk.Window.list_toplevels():
        if not window.get_visible() or met(window, answered):
            continue
        if isinstance(window, Gtk.FileChooserDialog):
            choose(window)
        elif isinstance(window, app.EntryDialog):
            answered.append(window)
            window.entry.set_text(job["password"])
            window.click(None)
        elif isinstance(window, Gtk.MessageDialog):
            answered.append(window)
            kind = window.get_property("message-type")
            shown.append([kind.value_nick, window.get_property("text")])
            if job["kill"] and kind != Gtk.MessageType.QUESTION:
                report()
                os.kill(os.getpid(), signal.SIGKILL)
            window.response(Gtk.ResponseType.OK)
    return True

def act():
    # A message shown at startup is taken first: its modal loop runs this callback before the
    # timer has seen the message, measured.
    answer()
    if job["action"]:
        # The chooser opens where its file is, so that it never leaves a folder while GTK's path bar
        # still asks for the home button's icon: the button is gone when the answer comes, and GTK
        # prints a critical message or ends the process with an assertion of its own (#675).
        # Import and Export open in `lastPath` of the main window, or the home folder if unset.
        application._controller.wMain.lastPath = str(export.parent)
        application.activate_action(job["action"], None)
    report()
    application.activate_action("quit", None)
    return False

def started(_application):
    GLib.idle_add(act)

def stuck():
    for window in Gtk.Window.list_toplevels():
        if window.get_visible():
            held = window.get_filename() if isinstance(window, Gtk.FileChooserDialog) else None
            print("after 30 s:", type(window).__name__, window.get_title(), held, file=sys.stderr)
    os._exit(7)

application.connect_after("activate", started)
GLib.timeout_add(100, answer)
GLib.timeout_add_seconds(30, stuck)
raise SystemExit(application.run(["gcm"]))
"""


def a_gcm_in_use(home: Path, hosts: list[Any]) -> None:
    """The configuration of a GCM in use: its key, and a gcm.conf of its version holding `hosts`,
    each password encrypted with the login name and the key, as `get_password` joins them."""
    folder = home / ".config" / "gcm"
    folder.mkdir(parents=True)
    key = folder / ".gcm.key"
    key.write_text(KEY)
    key.chmod(0o600)
    config = configparser.RawConfigParser()
    config.add_section("options")
    config.set("options", "version", "1")
    for number, host in enumerate(hosts, 1):
        section = f"host {number}"
        config.add_section(section)
        HostUtils.save_host_to_ini(config, section, host, LOGIN + KEY)
    with (folder / "gcm.conf").open("w", encoding="utf-8") as written:
        config.write(written)


def run_a_gcm(
    who: str, home: Path, export: Path, action: str | None, *, kill: bool = False
) -> dict[str, Any]:
    """One GCM of the scenario, in a process of its own on `home`, and what it printed last.

    It activates `action`, an action of the application, where there is one, answers what GCM
    draws, and quits. `kill` has it end itself by SIGKILL as the first message that is no
    question is on the screen, and quit by no means. A run that ends otherwise than it should,
    by its own guard or on a traceback, fails here, as `who` ran it.
    """
    job = {"action": action, "export": str(export), "password": PASSWORD, "kill": kill}
    env = {**os.environ, "HOME": str(home), "USER": LOGIN, "LC_ALL": "C.UTF-8"}
    env.pop("XDG_CONFIG_HOME", None)
    result = subprocess.run(
        [sys.executable, "-c", _SCENARIO, json.dumps(job)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        cwd=REPO,
        timeout=120,
        env=env,
    )
    ended = -int(signal.SIGKILL) if kill else 0
    assert result.returncode == ended, f"{who}: {result.stderr[-3000:]}"
    assert "Traceback" not in result.stderr, f"{who}: {result.stderr[-3000:]}"
    assert glib_complaints(result.stderr) == [], who
    assert result.stdout.strip(), f"{who} printed nothing: {result.stderr[-3000:]}"
    facts: dict[str, Any] = json.loads(result.stdout.splitlines()[-1])
    return facts


def assert_holds(held: dict[str, Any], wanted: dict[str, Any], who: str) -> None:
    """`who` holds the hosts `wanted`, host by host and attribute by attribute."""
    assert sorted(held) == sorted(wanted), who
    for name, each in wanted.items():
        assert sorted(held[name]) == sorted(each), f"{who}: the attributes of {name}"
        for attribute, value in each.items():
            assert held[name][attribute] == value, f"{who}: {name}.{attribute}"


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real dialog")
@pytest.mark.skipif(
    sys.platform == "win32", reason="the scenario ends a process by SIGKILL, a POSIX signal"
)
@pytest.mark.parametrize("ending", ["answered", "killed"])
def test_an_export_comes_back_in_a_new_gcm_against_real_gtk(ending: str, tmp_path: Path) -> None:
    """One GCM in use exports, one just installed imports, and a third starts on what the
    second saved: each a real GcmApplication in a process of its own, with a home of its own.

    The first starts on a gcm.conf of version 1 with three hosts, and exports them to a file
    it is given by the real file chooser, under a password typed in the real password box. The
    second has no gcm.conf and no key, so `Wmain.__init__` makes its key and `conf.VERSION` is
    0, which a save does not change. It imports the file. The third holds what the first
    did: every attribute of every host, a password with a character that is not ASCII and an
    empty one among them, stored now under the second's key.

    In `killed` the file also holds a host that repeats a name, which the import renames. The
    second GCM is ended by SIGKILL as that message is on the screen, and nothing quit it, so
    the third holds the import only if the import itself was saved before the message (#654).
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    killed = ending == "killed"
    made = three_hosts()
    exported = tmp_path / "hosts.ini"
    in_use, new = tmp_path / "first", tmp_path / "second"
    a_gcm_in_use(in_use, made)
    new.mkdir()

    first = run_a_gcm("first GCM", in_use, exported, "export-hosts")
    assert exported.is_file()
    if killed:
        exported.write_text(exported.read_text(encoding="utf-8") + REPEATING, encoding="utf-8")
    second = run_a_gcm("second GCM", new, exported, "import-hosts", kill=killed)
    third = run_a_gcm("third GCM", new, exported, None)

    # The first read what the test wrote, each host as it was made, filed in one folder it made.
    sent = {host.name: attributes(host) for host in made}
    assert {name: {**each, "folder": ""} for name, each in first["hosts"].items()} == sent
    folder_ids = {each["folder"] for each in first["hosts"].values()}
    assert len(folder_ids) == 1 and "" not in folder_ids
    assert first["folders"] == ["infra", "infra/core"]
    assert (first["version"], first["shown"]) == ("1", [])

    # The second asked its one question and, where the file held a host to rename, said so. It
    # made a key of its own, and held what the first did bar that host: every attribute, the
    # folder's id too.
    asked = [["question", OVERWRITE]]
    assert second["shown"] == ([*asked, ["warning", RENAMED]] if killed else asked)
    assert second["version"] == 0, "a save does not change it"
    assert (new / ".config" / "gcm" / ".gcm.key").read_text() != KEY
    held = dict(second["hosts"])
    if killed:
        assert "primary (2)" in held, sorted(held)
        renamed = held.pop("primary (2)")
        assert (renamed["group"], renamed["host"], renamed["user"], renamed["password"]) == (
            "infra/core",
            "10.9.9.9",
            "other",
            "",
        )
    assert_holds(held, first["hosts"], "the second GCM")
    assert second["folders"] == first["folders"]

    # The third started on what the second saved, and holds exactly what it printed.
    assert_holds(third["hosts"], second["hosts"], "the third GCM")
    assert (third["version"], third["folders"], third["shown"]) == ("1", first["folders"], [])
    passwords = {name: each["password"] for name, each in third["hosts"].items() if name in sent}
    assert passwords == {"primary": " top secret ", "second": "contraseña", "third": ""}

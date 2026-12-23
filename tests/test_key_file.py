"""The key file: made where there is none, and never written to where there is one (#599).

A stored password is encrypted with the login name and the key file's text, so GCM reads back
what it wrote only while that text is in the key file. A start used to write a new key over the
one that was there where gcm.conf was absent or had no `version`, and to make none where it had
one.

`start` runs the real `Wmain.__init__` as far as the key file and gcm.conf, and `save` the real
`writeConfig`, through `try_save`. Calling `start` again is the start after a GCM that was
killed. The last test runs the real GcmApplication, four times, each in a process of its own.

This file is what `app.py` does with the key file: its globals, its start and its saves. The
key file's own code, `utils/keyfile.py`, is tested without GTK, a name with one underscore
fewer, in `tests/test_keyfile.py`.
"""

from __future__ import annotations

import configparser
import errno
import io
import logging
import os
import sys
import types
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

import pytest

from gnome_connection_manager.utils import crypto
from gnome_connection_manager.utils.hosts import Host, HostUtils
from tests.test_config import (
    RefusalDialog,
    _wmain_that_saves,
    make_host,
    quick_keys,  # noqa: F401  # a fixture, which pytest finds by its name
    saved_passwords,
    saved_sections,
)
from tests.test_export_import import LOGIN, a_gcm_in_use, run_a_gcm
from tests.test_failed_save import Message

if TYPE_CHECKING:
    from collections.abc import Callable

KEY = "0123456789abcdef0123456789abcdef"
# Two longer than the login name, so that the key has a part in how XOR reads them, and one that
# is empty, which no passphrase reads differently.
PASSWORDS = ["hunter2 hunter2", "contraseña hunter2", ""]
POSIX = pytest.mark.skipif(
    sys.platform == "win32", reason="the key file's mode bits and hard links are POSIX behaviour"
)
LINKS = pytest.mark.skipif(
    sys.platform == "win32", reason="a symbolic link is POSIX behaviour: Windows needs a privilege"
)
CANNOT_BE_READ = pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="a file's mode bits are POSIX behaviour, and root is not bound by them",
)


@pytest.fixture
def app(
    app_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    quick_keys: None,  # noqa: F811  # asks for the fixture imported above
) -> types.ModuleType:
    """GCM's module, with a configuration folder that is empty as yet, and the messages it draws
    kept in `RefusalDialog.shown`."""
    monkeypatch.setenv("USER", LOGIN)
    monkeypatch.setattr(RefusalDialog, "shown", [])
    monkeypatch.setattr(app_module.Gtk, "MessageDialog", Message)
    Path(app_module.CONFIG_DIR).mkdir(parents=True)
    return app_module


def write_conf(app: types.ModuleType, texts: list[str], version: str | None = "1") -> Path:
    """gcm.conf with a host for each `pass` text, web1, web2 and so on. A `version` of None is a
    file from before GCM wrote one, whose passwords are XOR's."""
    path = Path(app.CONFIG_FILE)
    lines = ["[options]", *([f"version = {version}"] if version else [])]
    for number, text in enumerate(texts, 1):
        lines += [f"[host {number}]", "group = work", f"name = web{number}", "host = web.example"]
        lines += ["user = tester", f"id = 0000000{number}", f"pass = {text}"]
    path.write_text("\n".join(lines) + "\n")
    return path


def start(app: types.ModuleType, monkeypatch: pytest.MonkeyPatch) -> dict[str, Any]:
    """A start of GCM: the real `Wmain.__init__` as far as the key file and gcm.conf, and the
    hosts it read, by name. A second call is the start after a GCM that was killed: nothing
    saved, and `conf.VERSION` 0 until gcm.conf says otherwise, as in a new process."""

    def past() -> NoReturn:
        raise SystemExit

    part = types.SimpleNamespace(attach_to_widget=lambda *_: None, connect=lambda *_: None)
    monkeypatch.setattr(app.conf, "VERSION", 0)
    monkeypatch.setattr(app.GladeComponent, "__init__", lambda *_args, **_kwargs: None)
    monkeypatch.setattr(app.Gtk, "Settings", types.SimpleNamespace(get_default=past))
    wmain = object.__new__(app.Wmain)
    wmain.initLeftPane = wmain.loadConfig
    wmain.createMenu = lambda: None
    wmain.popupMenu = wmain.popupMenuFolder = wmain.popupMenuTab = part
    wmain.get_widget = lambda _name: part
    with pytest.raises(SystemExit):
        app.Wmain.__init__(wmain)
    return {host.name: host for filed in app.groups.values() for host in filed}


def passwords(hosts: dict[str, Any]) -> list[str]:
    """The password each host holds, in the order GCM read them."""
    return [host.password for host in hosts.values()]


def save(app: types.ModuleType) -> str | None:
    """A save, as every caller makes it: None where it worked, else what is told of it."""
    failure: str | None = app.try_save(_wmain_that_saves(app))
    return failure


def as_it_is(path: Path) -> tuple[int, int, bytes | None]:
    """What is at `path`: its type and mode, its time, and its bytes where they can be read. A
    link's are its own."""
    stat = path.lstat()
    readable = path.is_file() and os.access(path, os.R_OK)
    return stat.st_mode, stat.st_mtime_ns, path.read_bytes() if readable else None


def beside(app: types.ModuleType) -> list[str]:
    """The names in the configuration folder."""
    return sorted(each.name for each in Path(app.CONFIG_DIR).iterdir())


def full(*_args: object, **_kwargs: object) -> NoReturn:
    """What a full disk does to a write."""
    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def decrypted_with_the_key(app: types.ModuleType, texts: list[str]) -> list[str]:
    """`texts`, stored passwords, read with the login name and the key file's text."""
    held = LOGIN + Path(app.KEY_FILE).read_text()
    return [crypto.decrypt(held, each) for each in texts]


# -- a key file that is there is not written to, and one that is not there is made ----------


@POSIX
@pytest.mark.parametrize("conf", ["no gcm.conf", "gcm.conf without version"])
def test_a_start_leaves_the_key_file_that_is_there_as_it_is(
    app: types.ModuleType, monkeypatch: pytest.MonkeyPatch, conf: str
) -> None:
    """Its bytes, its mode and its time: a key longer than 32 characters was only partly written
    over, and one of mode 0644 kept that mode, so the file and the key GCM held parted."""
    key = Path(app.KEY_FILE)
    key.write_text(KEY + "-and-more")
    key.chmod(0o644)
    os.utime(key, ns=(10**18, 10**18))
    before = as_it_is(key)
    if conf != "no gcm.conf":
        write_conf(app, [crypto.encrypt_old(LOGIN + KEY + "-and-more", PASSWORDS[0])], None)

    start(app, monkeypatch)

    assert as_it_is(key) == before
    assert app.enc_passwd == KEY + "-and-more"
    assert save(app) is None
    assert as_it_is(key) == before


@POSIX
def test_a_start_makes_the_key_file_whatever_version_gcm_conf_has(
    app: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A gcm.conf with a version used to get no key file at all, and each save then stored its
    passwords with no key."""
    write_conf(app, [])

    start(app, monkeypatch)

    key = Path(app.KEY_FILE)
    assert key.stat().st_mode & 0o777 == 0o600
    assert key.read_text() == app.enc_passwd
    assert len(app.enc_passwd) == 32 and app.enc_passwd.startswith("aes-")
    assert beside(app) == [".gcm.key", "gcm.conf"]


def test_the_second_of_two_gcms_that_start_together_takes_the_key_of_the_first(
    app: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first makes its key between the second's look for one and its `os.link`: the link
    is patched to put the first's key there, not a second process. The second's link finds the
    name in use, and the second takes the first's key, as every password it stores is then
    under the key the file holds."""
    link = os.link

    def later(*args: Any, **kwargs: Any) -> None:
        Path(app.KEY_FILE).write_text(KEY)
        link(*args, **kwargs)

    monkeypatch.setattr(os, "link", later)

    start(app, monkeypatch)

    assert Path(app.KEY_FILE).read_text() == app.enc_passwd == KEY
    assert beside(app) == [".gcm.key"]


@POSIX
@pytest.mark.parametrize("links", ["hard links", "no hard links"])
def test_a_key_that_cannot_be_written_whole_leaves_no_key_file(
    app: types.ModuleType, monkeypatch: pytest.MonkeyPatch, links: str
) -> None:
    """A full disk leaves neither half a key nor a file of its own beside it, with hard links
    and on a file system that has none, where the key file is made in place. A key file that is
    there afterwards is taken as it is."""
    if links == "no hard links":
        monkeypatch.setattr(os, "link", full)
    fails_at = 1 if links == "hard links" else 2
    synced: list[int] = []
    sync = os.fsync

    def fills_up(handle: int) -> None:
        synced.append(handle)
        if len(synced) == fails_at:
            full()
        sync(handle)

    with monkeypatch.context() as disk:
        disk.setattr(os, "fsync", fills_up)
        with pytest.raises(OSError, match="No space left"):
            app.initialise_encyption_key()
    assert beside(app) == []

    app.initialise_encyption_key()
    key = Path(app.KEY_FILE)
    assert key.read_text() == app.enc_passwd != ""
    assert key.stat().st_mode & 0o777 == 0o600
    assert beside(app) == [".gcm.key"]
    before = as_it_is(key)

    app.enc_passwd = ""
    app.initialise_encyption_key()
    assert as_it_is(key) == before
    assert app.enc_passwd == key.read_text()


# -- a password stored without the key, or with another, is read as it can be ----------------


@pytest.mark.parametrize("key_file", ["no key file", "a key file"])
def test_xor_passwords_read_the_same_at_each_start_until_a_save(
    app: types.ModuleType, monkeypatch: pytest.MonkeyPatch, key_file: str
) -> None:
    """XOR cannot tell a wrong key from a password. With no key file, a GCM killed after it made
    its key would read the next start's texts with that key, and store what came of it."""
    key = KEY if key_file == "a key file" else ""
    if key:
        Path(app.KEY_FILE).write_text(key)
    texts = [crypto.encrypt_old(LOGIN + key, each) for each in PASSWORDS]
    path = write_conf(app, texts, None)
    before = path.read_bytes()

    for _killed in range(3):
        assert passwords(start(app, monkeypatch)) == PASSWORDS
    assert path.read_bytes() == before

    # A save that fails once there is a key leaves the same gcm.conf to the next start.
    with monkeypatch.context() as disk:
        disk.setattr(app.configparser.RawConfigParser, "write", full)
        assert "No space left" in (save(app) or "")
    assert passwords(start(app, monkeypatch)) == PASSWORDS

    assert save(app) is None
    assert saved_sections(path).get("options", "version") == "1"
    assert decrypted_with_the_key(app, list(saved_passwords(path).values())) == PASSWORDS
    assert passwords(start(app, monkeypatch)) == PASSWORDS


def test_a_password_stored_without_a_key_is_read_until_a_save_puts_it_under_the_key(
    app: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A GCM that found no key file stored its passwords without one. Those are read, at every
    start until a save stores them under the key. A text under another key stays unread and is
    kept as it is."""
    other = crypto.encrypt(LOGIN + "another key", "hunter2")
    path = write_conf(app, [*(crypto.encrypt(LOGIN, each) for each in PASSWORDS), other])

    for _killed in range(2):
        hosts = start(app, monkeypatch)
        assert passwords(hosts) == [*PASSWORDS, ""]
        assert [host.unread_pass for host in hosts.values()] == ["", "", "", other]

    assert save(app) is None
    *under_the_key, kept = saved_passwords(path).values()
    assert decrypted_with_the_key(app, under_the_key) == PASSWORDS
    assert kept == other


def as_read(config: configparser.RawConfigParser) -> configparser.RawConfigParser:
    """`config` as a file holds it and a start reads it: every value text."""
    text = io.StringIO()
    config.write(text)
    text.seek(0)
    read = configparser.RawConfigParser()
    read.read_file(text)
    return read


def host_in(
    password: str, passphrase: str, *, xor: bool = False
) -> tuple[configparser.RawConfigParser, str]:
    """A gcm.conf of one host with `password` stored under `passphrase`, in XOR's format where
    `xor` is set, and the `pass` text."""
    host = Host("work", "router", "", "web.example", LOGIN, password, "", "22", "")
    host.commands = ""
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    HostUtils.save_host_to_ini(config, "host 1", host, passphrase)
    if xor:
        config.set("host 1", "pass", crypto.encrypt_old(passphrase, password))
    config = as_read(config)
    return config, config.get("host 1", "pass")


def test_a_second_passphrase_reads_what_the_first_does_not(
    quick_keys: None,  # noqa: F811  # asks for the fixture imported above
) -> None:
    config, stored = host_in("hunter2", LOGIN)
    with_the_key = LOGIN + KEY

    read = HostUtils.load_host_from_ini(config, "host 1", with_the_key, also=LOGIN)
    assert (read.password, read.unread_pass) == ("hunter2", "")

    for also in (None, LOGIN + "another key"):
        unread = HostUtils.load_host_from_ini(config, "host 1", with_the_key, also=also)
        assert (unread.password, unread.unread_pass) == ("", stored)

    # It reads the newest format and never XOR: the first passphrase is refused as empty, and
    # XOR under the second would read the password.
    old, text = host_in("hunter2", LOGIN, xor=True)
    refused = HostUtils.load_host_from_ini(old, "host 1", "", legacy=True, also=LOGIN)
    assert (refused.password, refused.unread_pass) == ("", text)


def test_a_host_is_saved_with_the_pass_line_it_is_given_and_nothing_encrypted(
    quick_keys: None,  # noqa: F811  # asks for the fixture imported above
) -> None:
    config, _stored = host_in("hunter2", LOGIN)
    host = HostUtils.load_host_from_ini(config, "host 1", LOGIN)
    saved = configparser.RawConfigParser()
    saved.add_section("host 1")

    for given in ("kept as it was", ""):
        HostUtils.save_host_to_ini(saved, "host 1", host, LOGIN + KEY, stored=given)
        assert saved.get("host 1", "pass") == given

    HostUtils.save_host_to_ini(saved, "host 1", host, LOGIN + KEY)
    assert crypto.decrypt(LOGIN + KEY, saved.get("host 1", "pass")) == "hunter2"


# -- a key file that is there and gives no key ----------------------------------------------


def a_folder(key: Path) -> str:
    """The key file's name taken by a folder."""
    key.mkdir()
    return os.strerror(errno.EISDIR)


def unreadable(key: Path) -> str:
    """A key file that nobody may read."""
    key.write_text(KEY)
    key.chmod(0)
    return os.strerror(errno.EACCES)


def empty(key: Path) -> str:
    """An empty key file."""
    key.write_text("")
    return "The file is empty"


def no_text(key: Path) -> str:
    """A key file that is not UTF-8 text."""
    key.write_bytes(b"\xff\xfe\x00\x81")
    return "The file is not text"


def a_link_to_nothing(key: Path) -> str:
    """The key file's name taken by a link to a file that is not there."""
    key.symlink_to(key.with_name("not there"))
    return os.strerror(errno.ENOENT)


NO_KEY_FROM = [
    pytest.param(a_folder, id="a folder"),
    pytest.param(unreadable, id="a file nobody may read", marks=CANNOT_BE_READ),
    pytest.param(empty, id="an empty file"),
    pytest.param(no_text, id="a file that is not text"),
    pytest.param(a_link_to_nothing, id="a link to nothing", marks=LINKS),
]


@pytest.mark.parametrize("version", ["1", None], ids=["aes", "xor"])
@pytest.mark.parametrize("made", NO_KEY_FROM)
def test_a_key_file_that_gives_no_key_is_told_once_and_nothing_stored_changes(
    app: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    made: Callable[[Path], str],
    version: str | None,
) -> None:
    """GCM goes on without a key and stores no password: one message, from the real
    `do_activate`, and each stored text as it was, however often GCM saves. A password typed
    works until GCM closes. Put right, the key file reads what was stored under it again."""
    key = Path(app.KEY_FILE)
    why = app._(made(key))
    before = as_it_is(key)
    encrypt = crypto.encrypt if version else crypto.encrypt_old
    texts = [encrypt(LOGIN, "hunter2 hunter2"), encrypt(LOGIN + KEY, "hunter2 hunter2")]
    path = write_conf(app, texts, version)

    hosts = start(app, monkeypatch)
    # XOR says nothing of a wrong key, so neither of its two is read here.
    assert passwords(hosts) == ["hunter2 hunter2" if version else "", ""]

    monkeypatch.setattr(app, "sync_shortcut_accels", lambda: None)
    monkeypatch.setattr(app.GLib, "idle_add", lambda func, *args: func(*args))
    application = app.GcmApplication()
    application._controller = _wmain_that_saves(app)
    application._controller.get_widget = lambda _name: None
    application.do_activate()
    [told] = RefusalDialog.shown
    assert told.text == app._("GCM cannot use its key file, so it cannot store passwords.")
    assert told.detail.startswith(f"{key}\n{why}\n\n")

    # A copy, a new host and a password typed over a stored one, then two saves.
    copy, new = hosts["web2"].clone(), make_host(app)
    copy.name, new.group, new.password = "copy", "work", "typed-here"
    app.groups["work"] += [copy, new]
    hosts["web2"].password, hosts["web2"].unread_pass = "typed-here", ""
    for _each in range(2):
        assert save(app) is None
        assert list(saved_passwords(path).values()) == [*texts, texts[1], ""]
    assert len(RefusalDialog.shown) == 1
    assert as_it_is(key) == before

    # The key file put right: what was stored under it is read again.
    if made is a_folder:
        key.rmdir()
    else:
        key.unlink()
    key.write_text(KEY)
    hosts = start(app, monkeypatch)
    assert hosts["web2"].password == hosts["copy"].password == "hunter2 hunter2"


def test_a_save_makes_the_key_that_the_start_could_not(
    app: types.ModuleType, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    """Where the start could not make the key, it only logs that, and a save tries again before
    it writes anything. Where that fails too, gcm.conf is as it was: no password is stored
    under a key that the key file does not hold. The next save that can makes the key."""
    path = write_conf(app, [crypto.encrypt(LOGIN, each) for each in PASSWORDS])
    before = path.read_bytes()

    with monkeypatch.context() as disk:
        disk.setattr(app.tempfile, "mkstemp", full)
        with caplog.at_level(logging.WARNING, logger="gnome_connection_manager"):
            assert passwords(start(app, disk)) == PASSWORDS
        assert "Could not make the key file: [Errno 28]" in caplog.text
        assert RefusalDialog.shown == []
        assert "No space left" in (save(app) or "")
    assert path.read_bytes() == before
    assert beside(app) == ["gcm.conf"]

    assert save(app) is None
    assert decrypted_with_the_key(app, list(saved_passwords(path).values())) == PASSWORDS


def test_a_file_without_a_key_that_turns_up_leaves_the_key_to_the_next_save(
    app: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty key file turns up between a save's look for one and its `os.link`, which is
    patched to put it there. The link finds the name in use and the file is read, as one that
    gives a key is, and this one gives none. So the save fails with the link's error and
    gcm.conf as it was, nothing is written into the file, and `key_missing` stays set: no
    password is stored under a key the key file does not hold. Once the file is gone the next
    save makes the key."""
    path = write_conf(app, [crypto.encrypt(LOGIN, each) for each in PASSWORDS])
    before = path.read_bytes()
    key = Path(app.KEY_FILE)
    with monkeypatch.context() as disk:
        disk.setattr(app.tempfile, "mkstemp", full)
        assert passwords(start(app, monkeypatch)) == PASSWORDS
    assert (app.key_missing, app.enc_passwd, app.key_problem) == (True, "", "")
    assert beside(app) == ["gcm.conf"]

    link = os.link
    refused: list[OSError] = []

    def turns_up(*args: Any, **kwargs: Any) -> None:
        key.write_text("")
        try:
            link(*args, **kwargs)
        except OSError as error:
            refused.append(error)
            raise

    with monkeypatch.context() as between:
        between.setattr(os, "link", turns_up)
        failure = save(app)

    [error] = refused
    assert isinstance(error, FileExistsError)
    assert failure == f"{app.CONFIG_FILE}\n{error}"
    assert (app.key_missing, app.enc_passwd, app.key_problem) == (True, "", "")
    assert path.read_bytes() == before
    assert key.read_bytes() == b""
    assert beside(app) == [".gcm.key", "gcm.conf"]

    key.unlink()
    assert save(app) is None
    assert (app.key_missing, app.key_problem) == (False, "")
    assert key.read_text() == app.enc_passwd
    assert len(app.enc_passwd) == 32 and app.enc_passwd.startswith("aes-")
    assert beside(app) == [".gcm.key", "gcm.conf"]
    assert decrypted_with_the_key(app, list(saved_passwords(path).values())) == PASSWORDS


@pytest.mark.parametrize(
    "held",
    [(KEY, False, ""), ("", True, ""), ("", False, "The file is empty")],
    ids=["a key", "no key file", "a key file that gives no key"],
)
def test_a_key_that_cannot_be_made_leaves_the_key_missing_whatever_was_held(
    app: types.ModuleType, held: tuple[str, bool, str]
) -> None:
    """A file that gives no key is in the way, so `initialise_encyption_key` raises. Whichever
    of the three globals held something when it was called, they say afterwards that the key is
    missing and nothing else: the next save tries again, and the file is as it was."""
    key = Path(app.KEY_FILE)
    key.write_text("")
    app.enc_passwd, app.key_missing, app.key_problem = held

    with pytest.raises(FileExistsError):
        app.initialise_encyption_key()

    assert (app.enc_passwd, app.key_missing, app.key_problem) == ("", True, "")
    assert beside(app) == [".gcm.key"]
    assert key.read_bytes() == b""


# -- the whole of it, in processes of their own ---------------------------------------------


@POSIX
@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real window")
def test_the_key_file_outlives_gcm_conf_against_real_gtk(tmp_path: Path) -> None:
    """The issue's steps, each GCM a real GcmApplication in a process of its own with a home of
    its own: a key and a gcm.conf holding a host with a password. Started, the key file is as
    it was, and so with gcm.conf moved aside and with it put back, when the password is read
    again. With the key file emptied, GCM says so once, and keeps the password as it is.

    No `quick_keys`: these processes derive each key at the full count, and so must the
    texts they read."""
    host = Host("work", "router", "", "web.example", LOGIN, "hunter2 hunter2", "", "22", "")
    host.commands = ""
    home = tmp_path / "in-use"
    a_gcm_in_use(home, [host])
    folder = home / ".config" / "gcm"
    key, path, aside = folder / ".gcm.key", folder / "gcm.conf", folder / "aside"
    before = as_it_is(key)

    def run(who: str) -> tuple[dict[str, str], list[list[str]]]:
        facts = run_a_gcm(who, home, tmp_path / "unused", None)
        return {name: each["password"] for name, each in facts["hosts"].items()}, facts["shown"]

    assert run("with gcm.conf") == ({"router": "hunter2 hunter2"}, [])
    assert as_it_is(key) == before

    path.rename(aside)
    assert run("without gcm.conf") == ({}, [])
    assert as_it_is(key) == before

    aside.replace(path)
    assert run("with gcm.conf again") == ({"router": "hunter2 hunter2"}, [])
    assert as_it_is(key) == before

    stored = saved_passwords(path)
    key.write_text("")
    held, shown = run("with an empty key file")
    assert held == {"router": ""}
    assert shown == [["error", "GCM cannot use its key file, so it cannot store passwords."]]
    assert (key.read_text(), saved_passwords(path)) == ("", stored)

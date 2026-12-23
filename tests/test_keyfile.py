"""Tests for utils/keyfile.py: the key file read, and made whole where there is none (#599).

`tests/test_key_file.py` tests the same code through `app.py`: the real start and save of
`Wmain`, with GCM's module under the `gi` stub. These call the module on its own, with no
`app_module` and no stub, so that the weekly mutation run reaches them (#326). They cover each
branch of `read`, of `make_key_file` with hard links and on a file system with none, of
`initialise` and of `reading_keys`.

A test that makes `os.link` or `os.fsync` fail, or watches them, patches the `os` module
itself, as the older file does: the module calls both through it.
"""

from __future__ import annotations

import contextlib
import errno
import locale
import os
import re
import secrets
import sys
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING, Any, NoReturn

import pytest

from gnome_connection_manager.utils import keyfile
from gnome_connection_manager.utils.keyfile import Flaw, KeyRead

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

KEY = "aes-0123456789abcdefghijklmnopqr"
# The key of another GCM, made while this one was looking.
OTHER = "aes-the-key-another-gcm-made-first"
# A key a person typed or pasted into the file: nothing GCM makes, but nothing GCM refuses.
NOT_ASCII = "clavé-ñ-鍵"
# What a key `new_key` makes looks like: the prefix and 28 characters of the URL-safe alphabet.
MADE_KEY = re.compile(r"aes-[A-Za-z0-9_-]{28}")
LOGIN = "tester"
POSIX = pytest.mark.skipif(
    sys.platform == "win32", reason="the key file's mode bits and hard links are POSIX behaviour"
)
LINKS = pytest.mark.skipif(
    sys.platform == "win32", reason="a symbolic link is POSIX behaviour: Windows needs a privilege"
)
A_FOLDER = pytest.mark.skipif(
    sys.platform == "win32", reason="the message expected for opening a folder is POSIX's (EISDIR)"
)
CANNOT_BE_READ = pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="a file's mode bits are POSIX behaviour, and root is not bound by them",
)


@contextlib.contextmanager
def umask(value: int) -> Iterator[None]:
    """Set the process's umask for the block, and put the old one back. With 0 the mode of a
    file is the one the code gave it, whatever the umask a developer's shell has."""
    old = os.umask(value)
    try:
        yield
    finally:
        os.umask(old)


@contextlib.contextmanager
def c_locale() -> Iterator[None]:
    """Make the process's locale the C one for the block, and put the old one back. Where the
    system's encoding is UTF-8, `open` then reads and writes ASCII unless it is told its encoding.
    (Under Python's UTF-8 mode, `PYTHONUTF8=1` or no `LANG` at all, `open` is UTF-8 whatever the
    locale, and a test using this cannot tell the two apart, though it passes.)"""
    old = locale.setlocale(locale.LC_CTYPE)
    locale.setlocale(locale.LC_CTYPE, "C")
    try:
        yield
    finally:
        locale.setlocale(locale.LC_CTYPE, old)


def as_it_is(path: Path) -> tuple[int, int, bytes | None]:
    """What is at `path`: its type and mode, its time, and its bytes where they can be read. A
    link's are its own."""
    stat = path.lstat()
    readable = path.is_file() and os.access(path, os.R_OK)
    return stat.st_mode, stat.st_mtime_ns, path.read_bytes() if readable else None


def beside(folder: Path) -> list[str]:
    """The names in `folder`."""
    return sorted(each.name for each in folder.iterdir())


def set_fields(found: KeyRead) -> list[str]:
    """The names of the fields of `found` that are set: there is exactly one."""
    return [name for name, value in found._asdict().items() if value]


def full(*_args: object, **_kwargs: object) -> NoReturn:
    """What a full disk does to a write."""
    raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


def no_links(*_args: object, **_kwargs: object) -> NoReturn:
    """What a file system without hard links does to `os.link`: an OSError that does not say
    the name is in use."""
    raise OSError(errno.EPERM, os.strerror(errno.EPERM))


def in_use(*_args: object, **_kwargs: object) -> NoReturn:
    """What `os.link` says where the name is in use."""
    raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST))


# -- a key file that is there and gives no key, each made and the reason it is told with ------


def a_folder(path: Path) -> str | Flaw:
    """The key file's name taken by a folder."""
    path.mkdir()
    return os.strerror(errno.EISDIR)


def unreadable(path: Path) -> str | Flaw:
    """A key file that nobody may read."""
    path.write_text(KEY)
    path.chmod(0)
    return os.strerror(errno.EACCES)


def empty(path: Path) -> str | Flaw:
    """An empty key file."""
    path.write_text("")
    return Flaw.EMPTY


def no_text(path: Path) -> str | Flaw:
    """A key file that is not UTF-8 text."""
    path.write_bytes(b"\xff\xfe\x00\x81")
    return Flaw.NOT_TEXT


def a_link_to_nothing(path: Path) -> str | Flaw:
    """The key file's name taken by a link to a file that is not there."""
    path.symlink_to(path.with_name("not there"))
    return os.strerror(errno.ENOENT)


NO_KEY_FROM = [
    pytest.param(a_folder, id="a folder", marks=A_FOLDER),
    pytest.param(unreadable, id="a file nobody may read", marks=CANNOT_BE_READ),
    pytest.param(empty, id="an empty file"),
    pytest.param(no_text, id="a file that is not text"),
    pytest.param(a_link_to_nothing, id="a link to nothing", marks=LINKS),
]


# -- read -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [KEY, KEY + "\n", NOT_ASCII],
    ids=["a key", "a key and a final newline", "a key that is not ASCII"],
)
def test_a_key_file_is_read_whole(tmp_path: Path, text: str) -> None:
    """The text as it is, a final newline included: every stored password was encrypted with
    the file's text, so a key read with its newline cut would read none of them."""
    path = tmp_path / ".gcm.key"
    path.write_text(text, encoding="utf-8")

    found = keyfile.read(path)

    assert found == KeyRead(text, False, "")
    assert set_fields(found) == ["text"]


def test_a_key_file_is_read_as_utf_8_whatever_the_locale(tmp_path: Path) -> None:
    """The key is what every stored password was encrypted with, so a key read under another
    encoding than the one it was written in would read none of them: where the system's encoding
    is not UTF-8, a key that is not ASCII is still the text that was written."""
    path = tmp_path / ".gcm.key"
    path.write_bytes(NOT_ASCII.encode("utf-8"))

    with c_locale():
        found = keyfile.read(path)

    assert found == KeyRead(NOT_ASCII, False, "")


def test_a_missing_key_file_is_told_from_one_that_gives_no_key(tmp_path: Path) -> None:
    """Nothing at the name, or no folder for it either: the file is `missing`, so GCM makes
    one, and nothing is made here. A name that is in use is never `missing`, as the next test
    shows: no key file can be made there."""
    path = tmp_path / ".gcm.key"

    found = keyfile.read(path)
    assert found == KeyRead("", True, "")
    assert set_fields(found) == ["missing"]

    assert keyfile.read(tmp_path / "no folder" / ".gcm.key") == KeyRead("", True, "")
    assert beside(tmp_path) == []


@pytest.mark.parametrize("made", NO_KEY_FROM)
def test_a_key_file_that_gives_no_key_says_why(
    tmp_path: Path, made: Callable[[Path], str | Flaw]
) -> None:
    """Only `problem` is set, and it is the system's words for what it did where it has some,
    and a `Flaw` where it has none: an empty file is there, so nothing is written into it, and
    one that is not text has no key to give. A link to nothing is not `missing` either: the name
    is in use, and no key file can be made there."""
    path = tmp_path / ".gcm.key"
    why = made(path)

    found = keyfile.read(path)

    assert found == KeyRead("", False, why)
    assert set_fields(found) == ["problem"]


def test_an_error_with_no_system_text_is_told_as_it_is(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An OSError that carries no `strerror` is told by its own text, so `problem` is never left
    empty: a read with no key, no `missing` and no `problem` would pass for a key file that is
    fine."""
    path = tmp_path / ".gcm.key"
    path.write_text(KEY)

    def refuses(*_args: object, **_kwargs: object) -> NoReturn:
        raise OSError("the system gave no words")

    with monkeypatch.context() as patched:
        patched.setattr(Path, "open", refuses)
        found = keyfile.read(path)

    assert found == KeyRead("", False, "the system gave no words")


# -- new_key ----------------------------------------------------------------------------------


def test_a_new_key_has_32_characters_and_the_prefix(monkeypatch: pytest.MonkeyPatch) -> None:
    """32 characters, as a GCM up to 2.3.0 writes: where gcm.conf has no `version` it writes its
    own over the key file in place, and a longer key would stay half there. Two keys differ, and
    the random part comes from `secrets`, asked for 21 bytes, not from `random`."""
    keys = [keyfile.new_key() for _each in range(50)]

    assert all(MADE_KEY.fullmatch(each) for each in keys)
    assert {len(each) for each in keys} == {32}
    assert len(set(keys)) == len(keys)

    asked: list[int] = []

    def token(size: int) -> str:
        asked.append(size)
        return "x" * 28

    monkeypatch.setattr(secrets, "token_urlsafe", token)
    assert keyfile.new_key() == "aes-" + "x" * 28
    assert asked == [21]


# -- write_key and make_key_file -------------------------------------------------------------


def test_a_key_is_written_down_to_the_disk_and_its_handle_is_closed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The key has reached the file when it is synced, and it is the handle's own file that is
    synced; the handle is closed afterwards, so a caller that opened it has none left to close."""
    path = tmp_path / "key"
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    synced: list[tuple[int, int]] = []
    real_sync = os.fsync

    def sync(descriptor: int) -> None:
        synced.append((descriptor, os.fstat(descriptor).st_size))
        real_sync(descriptor)

    monkeypatch.setattr(os, "fsync", sync)

    keyfile.write_key(handle, KEY)

    assert synced == [(handle, len(KEY.encode()))]
    assert path.read_bytes() == KEY.encode()
    with pytest.raises(OSError) as closed:
        os.fstat(handle)
    assert closed.value.errno == errno.EBADF


def test_a_key_is_written_as_utf_8_whatever_the_locale(tmp_path: Path) -> None:
    """The bytes of the file are the key's UTF-8, where the system's encoding is not UTF-8: a
    write that took the system's would fail on a key that is not ASCII, or write what a read
    as UTF-8 would not give back."""
    path = tmp_path / "key"
    handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)

    with c_locale():
        keyfile.write_key(handle, NOT_ASCII)

    assert path.read_bytes() == NOT_ASCII.encode("utf-8")


@POSIX
@pytest.mark.parametrize("links", ["hard links", "no hard links"])
def test_the_key_file_is_made_whole_for_the_user_alone(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, links: str
) -> None:
    """The key goes to a file of its own beside the key file, whole and synced, and only then
    does `os.link` give that file the key file's name. On a file system with no hard links the
    key file is made where it stands instead, and synced there. Either way it holds the key and
    nothing else, and is mode 0600, which under a umask of 0 is the mode the code gave it. No
    file of the attempt is left."""
    path = tmp_path / ".gcm.key"
    events: list[tuple[str, Any]] = []
    own_files: list[str] = []
    whole_when_linked: list[bytes] = []
    real_link, real_sync, real_mkstemp = os.link, os.fsync, tempfile.mkstemp

    def mkstemp(*args: Any, **kwargs: Any) -> tuple[int, str]:
        handle, name = real_mkstemp(*args, **kwargs)
        own_files.append(name)
        return handle, name

    def link(source: str, target: Path) -> None:
        events.append(("link", (source, target)))
        whole_when_linked.append(Path(source).read_bytes())
        if links == "no hard links":
            no_links()
        real_link(source, target)

    def sync(handle: int) -> None:
        # What has reached the file when it is synced: a key still in a buffer is not on the disk.
        events.append(("fsync", os.fstat(handle).st_size))
        real_sync(handle)

    monkeypatch.setattr(tempfile, "mkstemp", mkstemp)
    monkeypatch.setattr(os, "link", link)
    monkeypatch.setattr(os, "fsync", sync)

    with umask(0):
        keyfile.make_key_file(path, KEY)

    [own] = own_files
    size = len(KEY.encode())
    assert Path(own).parent == tmp_path
    assert Path(own).name.startswith(".gcm.key.")
    assert events == [
        ("fsync", size),
        ("link", (own, path)),
        *([("fsync", size)] if links == "no hard links" else []),
    ]
    assert whole_when_linked == [KEY.encode()]
    assert path.read_bytes() == KEY.encode()
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.stat().st_nlink == 1
    assert beside(tmp_path) == [".gcm.key"]


@POSIX
def test_the_folder_is_made_for_the_user_alone_where_it_is_not_there(tmp_path: Path) -> None:
    """main() makes the configuration folder, but a key file made without it must not fail for
    want of one (#118): the folder is made, for the user alone."""
    folder = tmp_path / "gcm"

    with umask(0):
        keyfile.make_key_file(folder / ".gcm.key", KEY)

    assert folder.stat().st_mode & 0o777 == 0o700
    assert beside(folder) == [".gcm.key"]


@POSIX
@pytest.mark.parametrize("links", ["hard links", "no hard links"])
def test_a_key_file_that_is_there_is_never_written_to(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, links: str
) -> None:
    """Its bytes, its mode and its time stay, with hard links and without: a key longer than 32
    characters was only partly written over, and one of mode 0644 kept that mode, so the file
    and the key GCM held parted. Where the key file is made in place, O_EXCL finds the name in
    use too, and a failed write's unlink is not for a file that was never ours: it would take
    the key that is there."""
    path = tmp_path / ".gcm.key"
    path.write_text(KEY + "-and-more")
    path.chmod(0o644)
    os.utime(path, ns=(10**18, 10**18))
    before = as_it_is(path)
    if links == "no hard links":
        monkeypatch.setattr(os, "link", no_links)

    with pytest.raises(FileExistsError):
        keyfile.make_key_file(path, OTHER)

    assert as_it_is(path) == before
    assert beside(tmp_path) == [".gcm.key"]


def test_a_name_in_use_ends_the_attempt_and_is_not_taken_in_place(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`os.link` says the name is in use, though the file that was there is gone by now: the
    attempt ends there. The key file is made in place only where `os.link` fails for another
    reason, a file system that cannot link, as a file made so is not whole when it appears."""
    monkeypatch.setattr(os, "link", in_use)

    with pytest.raises(FileExistsError):
        keyfile.make_key_file(tmp_path / ".gcm.key", KEY)

    assert beside(tmp_path) == []


@pytest.mark.parametrize("links", ["hard links", "no hard links"])
def test_a_write_that_fails_leaves_no_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, links: str
) -> None:
    """A full disk leaves neither half a key nor a file of its own beside it, with hard links
    and on a file system that has none, where the key file is made in place and a failed write
    removes it. A key file that is made afterwards is made whole: nothing was left in the way."""
    path = tmp_path / ".gcm.key"
    if links == "no hard links":
        monkeypatch.setattr(os, "link", no_links)
    fails_at = 1 if links == "hard links" else 2
    synced: list[int] = []
    real_sync = os.fsync

    def fills_up(handle: int) -> None:
        synced.append(handle)
        if len(synced) == fails_at:
            full()
        real_sync(handle)

    with monkeypatch.context() as disk:
        disk.setattr(os, "fsync", fills_up)
        with pytest.raises(OSError) as failed:
            keyfile.make_key_file(path, KEY)
    assert failed.value.errno == errno.ENOSPC
    assert len(synced) == fails_at
    assert beside(tmp_path) == []

    keyfile.make_key_file(path, KEY)
    assert path.read_text() == KEY
    assert beside(tmp_path) == [".gcm.key"]


def test_no_key_file_is_made_where_no_file_of_its_own_can_be(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Where the disk has no room for the file the key is written to first, the OSError is the
    caller's, and there is nothing to clean up: no key file, and none beside it."""
    monkeypatch.setattr(tempfile, "mkstemp", full)

    with pytest.raises(OSError) as failed:
        keyfile.make_key_file(tmp_path / ".gcm.key", KEY)

    assert failed.value.errno == errno.ENOSPC
    assert beside(tmp_path) == []


# -- initialise -------------------------------------------------------------------------------


def test_initialise_makes_the_key_file_and_gives_its_key(tmp_path: Path) -> None:
    """The key it gives is the one in the file, and the folder is made where it is not there."""
    path = tmp_path / "gcm" / ".gcm.key"

    found = keyfile.initialise(path)

    assert found == KeyRead(path.read_text(), False, "")
    assert MADE_KEY.fullmatch(found.text)
    assert beside(path.parent) == [".gcm.key"]


@pytest.mark.parametrize("links", ["hard links", "no hard links"])
def test_initialise_takes_the_key_another_gcm_made_between(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, links: str
) -> None:
    """The other GCM makes its key between this one's look for one and its `os.link`: the link
    is patched to put the other's key there, not a second process. The name is in use, and this
    GCM takes that key, as every password it stores is then under the key the file holds. Where
    there are no hard links the key file is made in place, and O_EXCL finds the name in use."""
    path = tmp_path / ".gcm.key"
    real_link = os.link

    def later(source: str, target: Path) -> None:
        path.write_text(OTHER)
        if links == "no hard links":
            no_links()
        real_link(source, target)

    monkeypatch.setattr(os, "link", later)

    found = keyfile.initialise(path)

    assert found == KeyRead(OTHER, False, "")
    assert path.read_text() == OTHER
    assert beside(tmp_path) == [".gcm.key"]


@pytest.mark.parametrize("made", NO_KEY_FROM)
def test_initialise_raises_where_the_file_that_turned_up_gives_no_key(
    tmp_path: Path, made: Callable[[Path], str | Flaw]
) -> None:
    """The name is in use, so no key file is made, and the file there gives no key to take: the
    FileExistsError is the caller's, who keeps its key missing, and tries again at the next
    save. The file that is there is as it was, and nothing of the attempt is left beside it."""
    path = tmp_path / ".gcm.key"
    made(path)
    before = as_it_is(path)

    with pytest.raises(FileExistsError):
        keyfile.initialise(path)

    assert as_it_is(path) == before
    assert beside(tmp_path) == [".gcm.key"]


def test_initialise_raises_where_the_file_that_turned_up_is_gone_again(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The other GCM's file was there for the link and is gone for the read: a file that is
    missing gives no key either, so the FileExistsError is raised, and no key file is made."""
    monkeypatch.setattr(os, "link", in_use)

    with pytest.raises(FileExistsError):
        keyfile.initialise(tmp_path / ".gcm.key")

    assert beside(tmp_path) == []


# -- reading_keys -----------------------------------------------------------------------------

# A key that does not begin with the prefix, as none of a GCM up to 2.3.0's does, and holds it
# inside: that tells `startswith` from `in`.
OLDER = "0123aes-456789abcdefghijklmnopqr"


@pytest.mark.parametrize(
    ("key", "problem", "versioned", "read_with"),
    [
        pytest.param(KEY, False, True, (LOGIN + KEY, LOGIN), id="a version and a key"),
        pytest.param("", False, True, (LOGIN, None), id="a version and no key"),
        pytest.param(
            "", True, True, (LOGIN, None), id="a version and a key file that gives no key"
        ),
        pytest.param("", True, False, ("", None), id="no version and a key file that gives no key"),
        pytest.param(KEY, False, False, (LOGIN, None), id="no version and an aes- key"),
        pytest.param(OLDER, False, False, (LOGIN + OLDER, None), id="no version and an older key"),
        pytest.param("", False, False, (LOGIN, None), id="no version and no key"),
    ],
)
def test_what_a_password_is_read_with(
    key: str, problem: bool, versioned: bool, read_with: tuple[str, str | None]
) -> None:
    """The passphrase a stored text is read with, and the second to try where that does not
    read it. A text of a gcm.conf with a version is AES: the login name and the key, then the
    login name alone for a password stored while there was no key. One of a gcm.conf with none
    is XOR, which has one reading: the login name beside a key GCM made, whose prefix says XOR
    was stored before it, and the login name and the key beside any other. A key file that gives
    no key reads nothing of XOR, and the version decides before it does."""
    assert keyfile.reading_keys(LOGIN, key, problem, versioned) == read_with

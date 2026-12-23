"""The key file, `.gcm.key`: read, and made where there is none (#599).

A stored password is encrypted with the login name and the key file's text, so GCM reads back
what it wrote only while that text is in the key file. So a key file that is there is never
written to, and one that is not is made whole or not at all (`make_key_file`).

`read` writes nothing, not even to make a file, and says what it found as a `KeyRead`: the
file's text, that there is no file, or why the file that is there gives no key. `initialise`
makes the file where there is none, and takes the key of another GCM that made one first.
`reading_keys` says what a stored password is read with, from the key and gcm.conf's version.

Pure of GTK and of configuration globals: the path, the login name and the version are
arguments, and nothing here shows a message, so the branches are tested directly
(tests/test_keyfile.py), and through `app.py` too (tests/test_key_file.py). `app.py` keeps the
key it has loaded, in `enc_passwd`, `key_missing` and `key_problem`, and says a `Flaw` in words.
"""

from __future__ import annotations

import enum
import os
import secrets
import tempfile
from pathlib import Path
from typing import NamedTuple

from gnome_connection_manager.utils import configpaths

# What `KeyRead.text` is where the key file gives no key.
NO_KEY = ""
# A key GCM makes begins with this, and no key a GCM up to 2.3.0 made does: see `reading_keys`.
AES_KEY_PREFIX = "aes-"


class Flaw(enum.Enum):
    """Why a key file that is there gives no key, where the system has no words for it.

    `app.py` says each in the user's language: nothing here shows a message.
    """

    NOT_TEXT = enum.auto()
    EMPTY = enum.auto()


class KeyRead(NamedTuple):
    """What `read` found of the key file (#599), and exactly one of the three fields is set:
    `text`, the key file's text; `missing`, where there is no key file, so one is to be made; or
    `problem`, why the key file that is there gives no key, as the system says it or as a `Flaw`.
    """

    text: str = NO_KEY
    missing: bool = False
    problem: str | Flaw = ""


def read(path: Path) -> KeyRead:
    """Read the key file at `path`. It writes nothing: not to the file, and not to make one (#599).

    An empty file gives no key: it is there, so GCM writes nothing into it, and no password is
    stored under an empty key.
    """
    try:
        with path.open(encoding="utf-8") as f:
            text = f.read()
    except FileNotFoundError as error:
        # `open` finds no file behind a link to nothing either, but the name is in use there:
        # no key file can be made, and none can be read.
        if not path.is_symlink():
            return KeyRead(missing=True)
        return KeyRead(problem=str(error.strerror))
    except OSError as error:
        return KeyRead(problem=str(error.strerror or error))
    except UnicodeError:
        return KeyRead(problem=Flaw.NOT_TEXT)
    if not text:
        return KeyRead(problem=Flaw.EMPTY)
    return KeyRead(text)


def write_key(handle: int, key: str) -> None:
    """Write `key` into the open file `handle`, down to the disk, and close it."""
    with os.fdopen(handle, "w", encoding="utf-8") as f:
        f.write(key)
        f.flush()
        os.fsync(f.fileno())


def make_key_file(path: Path, key: str) -> None:
    """Make the key file at `path` holding `key`, where there is none, whole or not at all (#599).

    The key is written to a file of its own in the same folder, mode 0600, and `os.link` gives
    that file the key file's name too. It fails where the name is in use, so a key file that is
    there is never written to, and the name never holds half a key. A FileExistsError says that
    the name is in use, and any other OSError that no key file can be made.
    """
    # See `Wmain.writeConfig` in app.py: the directory is main()'s job, but this must not
    # depend on it (#118).
    folder = configpaths.ensure(path.parent)
    handle, name = tempfile.mkstemp(prefix=".gcm.key.", dir=folder)
    try:
        write_key(handle, key)
        try:
            os.link(name, path)
        except FileExistsError:
            raise
        except OSError:
            # A file system without hard links: the key file is made where it stands instead,
            # and O_EXCL keeps it from a name in use. A write that fails removes it again.
            handle = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                write_key(handle, key)
            except OSError:
                path.unlink()
                raise
    finally:
        Path(name).unlink()


def new_key() -> str:
    """A key for a new key file: `AES_KEY_PREFIX` and 28 characters that no one can guess."""
    # `secrets`, not `random`, whose numbers follow from a seed taken from the clock (bandit
    # B311). The key is 32 characters, as a GCM up to 2.3.0 writes: where gcm.conf has no
    # `version` it writes its own over the key file in place, and leaves a longer key half there.
    return AES_KEY_PREFIX + secrets.token_urlsafe(21)


def initialise(path: Path) -> KeyRead:
    """Make the key file at `path` where there is none, and say its key (#599).

    Where another GCM made one since the caller looked, `os.link` finds the name in use, and
    that GCM's key is what comes back. Where no key can be had it raises an OSError: the folder
    or the disk refuses the file, or a file that gives no key has turned up. The caller's key is
    still missing then, and the next save tries again and says why where it cannot.
    """
    key = new_key()
    try:
        make_key_file(path, key)
    except FileExistsError:
        found = read(path)
        if not found.text:
            raise
        return found
    return KeyRead(key)


def reading_keys(login: str, key: str, problem: bool, versioned: bool) -> tuple[str, str | None]:
    """What a password of gcm.conf is read with, and what is tried where that does not read it.

    `login` is the login name, `key` the key file's text, `problem` that the key file is there
    and gives no key, and `versioned` that gcm.conf has a `version`.

    A password is stored with the login name and the key. One stored while there was no key file
    has the login name and no key, and that is the second try, for AES only: its reading tells
    a wrong passphrase (#599).

    An XOR text, from a gcm.conf with no `version`, has one reading, as nothing tells a wrong
    one from a password. A key that begins with AES_KEY_PREFIX was made by a GCM that never
    writes XOR, so XOR beside it was stored before that key was made, while there was no key
    file, and the login name reads it. Beside any other key the login name and the key read it,
    as they always did. Where the key file gives no key, "" reads nothing, and each text stays
    as it is.
    """
    if versioned:
        return login + key, (login if key else None)
    if problem:
        return "", None
    return (login if key.startswith(AES_KEY_PREFIX) else login + key), None

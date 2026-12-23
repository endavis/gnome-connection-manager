"""Reading and writing gcm.conf: leniently where that loses nothing, and not at all where it would.

configparser's strict mode refuses a file with a repeated section or a repeated key. That
is what merging two copies of gcm.conf by hand produces -- both number their hosts from
``[host 1]`` -- and until #161 GCM met it by coming up with no window and no message.
Both can be read without losing anything:

- a repeated ``[host N]`` is another host. Host sections are positional and renumbered on
  every write, so the repeat is simply given a free name.
- a repeated ``[folder <id>]`` is another folder, given a fresh id. A host naming that id
  cannot say which of the two it meant, so the id is reported as ambiguous and the caller
  files such hosts by the ``group`` path each one also carries.
- a repeated ``[snippet <id>]`` is another snippet, given a fresh id. Nothing names a
  snippet by its id, so nothing is ambiguous.
- a repeat of either that is a verbatim copy of one already read is dropped.
- a repeated singleton section -- ``[options]``, ``[window]`` -- merges into the first,
  and a repeated key keeps its later value, as configparser's lenient mode does.

Anything else configparser refuses -- a stray line, text before the first section -- and
a file that cannot be decoded or opened raise `UnreadableError`, saying where. Dropping
such a line would lose whatever it was meant to say, and starting without the file is
worse: GCM writes its host list over the file when the window closes.

A save starts from the file too (#163): `unwritten` strips the sections a save writes from
memory and leaves the rest -- [keys], which people write by hand -- to be carried across.

`write` gives a save or an export its name only once the file is whole (#616), so a write that
fails leaves the earlier file as it was. It neither reads nor touches any other file: a
`gcm.conf.tmp` or a `<name>.tmp` that an older GCM left behind stays as it is.

A save keeps the bytes it read and wrote, to know the file again by, and merges what another
GCM changed into what this one has (#612). So `load` is `read_bytes` and then `parse`, which a
save calls apart, `write` returns the bytes it wrote, and `locked` is the lock a save does all
three under: `flock` on the folder, which it goes on without where it cannot have it.

The text is UTF-8 (#662). `write` always writes it so, where an older GCM wrote the locale's
encoding, and `load` reads it so first. A file that as a whole is not valid UTF-8 is read as a
whole in the locale's encoding instead, as an older GCM wrote it under a locale that is not
UTF-8: never one line in one encoding and the next in the other, since a short word in EUC-KR
can be valid UTF-8 by chance and a whole file hardly. Where neither reads it, the refusal
names the line of the first byte that is not UTF-8.

An option whose value cannot be read comes back from `read_option` with the default and an
`Unread` record of what the file said. Until #173 the next save wrote that default over the
line, so the value was gone from the file with only a line on stderr to say so;
`put_back_unread` writes the text back instead, for as long as the setting still holds the
value used in its place.

A host section HostUtils.load_host_from_ini refuses (#499) is kept the same way:
`store.read_hosts` records it as an `UnreadHost`, and `put_back_hosts` writes it after the
hosts in memory, under the next free number, with every option as the file had it. A save
renumbers the hosts, so the section cannot stay where it was.

A host's password HostUtils.load_host_from_ini cannot read (#598) is kept by its `Host`, as
an unread section is by `UnreadHost`: the host stays in the list, with no password, and holds
the `pass` text as the file had it. `store.write_servers` writes it back, by
`hosts.kept_pass`, until a password is typed.

Pure of GTK and of configuration globals, so it is tested directly.
"""

from __future__ import annotations

import configparser
import contextlib
import io
import locale
import os
import secrets
import time
from typing import TYPE_CHECKING, NamedTuple

from gnome_connection_manager.utils.folders import SECTION_PREFIX as FOLDER_PREFIX
from gnome_connection_manager.utils.folders import new_folder_id
from gnome_connection_manager.utils.snippets import SECTION_PREFIX as SNIPPET_PREFIX
from gnome_connection_manager.utils.snippets import new_snippet_id

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path
    from types import ModuleType

HOST_PREFIX = "host "

# Sections a save writes from memory. Host, folder and snippet sections are records,
# renumbered or re-keyed on every save, so one missing from memory was deleted and must
# not come back from the file; the others are written in full. A section a save adds
# belongs here, or the next save finds it carried over from the file and add_section
# refuses it; a new kind of record belongs in RECORD_PREFIXES, or a deleted one comes back.
WRITTEN_SECTIONS = frozenset({"options", "window", "shortcuts"})
RECORD_PREFIXES = (HOST_PREFIX, FOLDER_PREFIX, SNIPPET_PREFIX)


class UnreadableError(Exception):
    """gcm.conf exists but cannot be read in full. The message says where."""


class Reading(NamedTuple):
    config: configparser.RawConfigParser
    kept_apart: int  # repeated host, folder or snippet sections kept as records of their own
    dropped: int  # repeats that were verbatim copies
    ambiguous_folders: frozenset[str]  # folder ids that named more than one record


class Unread(NamedTuple):
    """An option the file gives a value that cannot be read, and the value used instead."""

    section: str
    option: str
    text: str  # the value as the file has it
    used: object  # the default read_option returned in its place
    reason: str  # the error's class name: its text may quote the value (#522)


class UnreadHost(NamedTuple):
    """A ``[host N]`` section HostUtils.load_host_from_ini refused, as the file has it."""

    section: str
    options: dict[str, str]
    reason: str  # the error's class name: its text may quote a value (#522)
    option: str = ""  # the option at fault, where the code knows it

    @property
    def label(self) -> str:
        """What names the host in a notice: its group and name, else its section."""
        name = self.options.get("name", "").strip()
        group = self.options.get("group", "").strip()
        if name:
            return f"{group}/{name}" if group else name
        return self.section


def header(line: str) -> str | None:
    """The section a line opens, matched as configparser matches it, or None.

    Only a line starting with ``[`` counts. configparser also takes an indented one as a
    header when it does not continue a value; GCM never writes one, so a repeat of that
    kind is left to merge rather than guessed at.
    """
    if not line.startswith("["):
        return None
    match = configparser.RawConfigParser.SECTCRE.match(line.strip())
    return match.group("header") if match else None


def free_name(name: str, taken: set[str]) -> str:
    candidate, count = name, 1
    while candidate in taken:
        count += 1
        candidate = f"{name} {count}"
    return candidate


# The default only names a parse error's file, and every caller passes the path (#337).
def read_config(text: str, source: str = "<gcm.conf>") -> Reading:  # pragma: no mutate
    """Parse gcm.conf's text, keeping repeated host, folder and snippet sections apart.

    Raises configparser.Error for anything the lenient parser still refuses.
    """
    # Split where configparser splits, on newlines alone: str.splitlines also breaks at a
    # form feed or U+2028, which can sit inside a pasted value.
    lines = text.split("\n")
    names = [header(line) for line in lines]
    taken = {name for name in names if name is not None}
    seen: set[str] = set()
    renamed: dict[str, str] = {}
    for index, name in enumerate(names):
        if name is None:
            continue
        if name not in seen:
            seen.add(name)
            continue
        if name.startswith(HOST_PREFIX):
            new = free_name(f"{name} (repeat)", taken)
        elif name.startswith(FOLDER_PREFIX):
            ids = {n[len(FOLDER_PREFIX) :].strip() for n in taken if n.startswith(FOLDER_PREFIX)}
            new = FOLDER_PREFIX + new_folder_id(ids)
        elif name.startswith(SNIPPET_PREFIX):
            ids = {n[len(SNIPPET_PREFIX) :].strip() for n in taken if n.startswith(SNIPPET_PREFIX)}
            new = SNIPPET_PREFIX + new_snippet_id(ids)
        else:
            continue
        taken.add(new)
        renamed[new] = name
        lines[index] = f"[{new}]"

    config = configparser.RawConfigParser(strict=False)
    config.read_string("\n".join(lines), source)

    kept_apart = dropped = 0
    ambiguous: set[str] = set()
    copies: dict[str, list[dict[str, str]]] = {}
    for new, name in renamed.items():
        read = copies.setdefault(name, [dict(config.items(name))])
        content = dict(config.items(new))
        if content in read:
            config.remove_section(new)
            dropped += 1
            continue
        read.append(content)
        kept_apart += 1
        if name.startswith(FOLDER_PREFIX):
            ambiguous.add(name[len(FOLDER_PREFIX) :].strip())
    return Reading(config, kept_apart, dropped, frozenset(ambiguous))


def decode_text(raw: bytes) -> str:
    """The text of a file's bytes: UTF-8, else the whole of it in the locale's encoding (#662).

    An older GCM wrote the locale's encoding, so a file saved under a locale that is not UTF-8
    is in that, and one saved under UTF-8 is not. The whole file is read in the locale's
    encoding, never a line of it: a short word in EUC-KR can be valid UTF-8 by chance, a whole
    file hardly. That encoding is `locale.getencoding()`, which ignores Python's UTF-8 mode: a
    file an older GCM wrote there is in the locale's, and this one may run in that mode where
    it did not. A line ends as `open` reads it: a CR LF and a lone CR are each a newline.

    Where the locale's encoding cannot read the whole file either, is UTF-8 or ASCII, or is a
    name Python has no codec for, there is no other reading, and the UnicodeDecodeError raised
    is the UTF-8 one, which names the first byte that is not UTF-8.
    """
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        try:
            text = raw.decode(locale.getencoding())
        except (LookupError, UnicodeDecodeError):
            raise error from None
    return text.replace("\r\n", "\n").replace("\r", "\n")


def read_bytes(path: Path) -> bytes | None:
    """The bytes of the file at `path`, None where there is no file.

    Raises UnreadableError, naming the file, where it exists and cannot be opened (#161).
    """
    try:
        return path.read_bytes()
    except FileNotFoundError:
        return None
    except OSError as error:
        raise UnreadableError(f"{path}: {error.strerror or error}") from error


def parse(raw: bytes, source: str = "<gcm.conf>") -> Reading:
    """Read gcm.conf's bytes: UTF-8, or else the whole file in the locale's encoding, as an
    older GCM wrote it there (`decode_text`, #662). `source` names the file in a refusal.

    Raises UnreadableError, naming the file and where possible the line, where the bytes cannot
    be read in full. For bytes that neither encoding reads, the line is that of the first byte
    that is not UTF-8.
    """
    try:
        text = decode_text(raw)
    except UnicodeDecodeError as error:
        line = error.object[: error.start].count(b"\n") + 1
        raise UnreadableError(f"{source}: line {line} is not valid {error.encoding}") from error
    try:
        return read_config(text, source)
    except configparser.Error as error:
        raise UnreadableError(str(error)) from error


def load(path: Path) -> Reading:
    """Read gcm.conf at `path`: `read_bytes` and then `parse`, which say what they refuse. A
    file that does not exist is an empty configuration.

    A save reads the bytes itself, to keep them (#612), and parses them as this does.
    """
    raw = read_bytes(path)
    return parse(b"" if raw is None else raw, str(path))


def write(path: Path, config: configparser.RawConfigParser, mode: int) -> bytes:
    """Write `config` to `path`, whole or not at all, in a new file of `mode` less the umask.
    Returns the bytes it wrote, which are the file's.

    The text is rendered once, into memory, and so the bytes returned are those on disk: a save
    keeps them, to know the file again by (#612). The file is written beside `path` under a name
    of its own, never one that is taken, and down to the disk, and only then gets `path`'s name.
    So where this raises, the file at `path` is as it was and no other file is left (#616). The
    text is UTF-8, whatever the locale, which `load` reads first (#662): a character it cannot
    hold raises `UnicodeEncodeError` before any file is made.
    """
    buffer = io.StringIO()
    config.write(buffer)
    data = buffer.getvalue().encode("utf-8")
    temporary = path.parent / f".gcm-{secrets.token_hex(8)}.tmp"
    # Before the `try`, so that a file that has the name already is not written or removed.
    handle = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
    except BaseException:
        with contextlib.suppress(OSError):  # so that the first failure is the one told
            temporary.unlink()
        raise
    return data


# How long `locked` tries for the lock, and how long it waits between two tries.
LOCK_WAIT = 2.0  # pragma: no mutate -- how long a save waits, never what it writes
LOCK_POLL = 0.01  # pragma: no mutate -- how often a save asks again


def flock_module() -> ModuleType | None:
    """The `fcntl` module, None where the platform has none (Windows)."""
    try:
        import fcntl
    except ImportError:
        return None
    return fcntl


def take_lock(fcntl: ModuleType, handle: int, wait: float) -> bool:
    """`flock` on `handle`, asked again until `wait` seconds have passed. Whether it is held.

    Only a lock another open file description holds is waited for. Any other refusal, as a file
    system that has no `flock`, is final at once: it would be refused again.
    """
    deadline = time.monotonic() + wait
    while True:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= deadline:
                return False
            time.sleep(LOCK_POLL)
        except OSError:
            return False
        else:
            return True


def acquire(directory: Path, wait: float) -> tuple[int | None, bool]:
    """The folder opened, None where it cannot be, and whether `flock` on it is held."""
    fcntl = flock_module()
    if fcntl is None:
        return None, False
    try:
        handle = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
    except OSError:
        return None, False
    try:
        return handle, take_lock(fcntl, handle, wait)
    except BaseException:
        os.close(handle)
        raise


@contextlib.contextmanager
def locked(directory: Path, wait: float = LOCK_WAIT) -> Iterator[bool]:
    """Hold an exclusive lock on `directory`, the folder gcm.conf is in, for the block, and say
    whether it is held (#612).

    A save reads gcm.conf, merges what another GCM wrote into what this one has, and writes it,
    and two of them doing that together would each merge into what the other was about to
    replace. The lock is `flock` on the folder itself: no file is made, so none is left behind
    by a GCM that is killed, and the lock goes with the process that holds it. It is asked for
    until `wait` seconds have passed, so that a GCM that is stopped, with the lock, does not
    freeze this one; and every refusal is False, with the block run as if no lock were there:
    a platform with no `fcntl`, a folder that cannot be opened or a file system that has no
    `flock`, and the time. A save goes on without the lock rather than not at all.

    The lock is the open file description's: another `os.open` of the folder, in this process or
    another, does not share it.
    """
    handle, held = acquire(directory, wait)
    try:
        yield held
    finally:
        if handle is not None:
            os.close(handle)


def unwritten(config: configparser.RawConfigParser) -> configparser.RawConfigParser:
    """Strip from `config` the sections a save writes, leaving what it carries across.

    What is left is [keys], which GCM reads and never writes because people write it by
    hand (#163), and any section GCM does not know. [DEFAULT] stays as well: configparser
    keeps it apart from the sections.
    """
    for section in config.sections():
        if section in WRITTEN_SECTIONS or section.startswith(RECORD_PREFIXES):
            config.remove_section(section)
    return config


def read_option(
    config: configparser.RawConfigParser, section: str, option: str, kind: type, default: object
) -> tuple[object, Unread | None]:
    """One option's value, read as `kind`, and an `Unread` if the file's value cannot be.

    An absent option is not unread: a file written before the option existed simply has
    none, and takes the default without comment. A `str` option always reads.
    """
    try:
        if kind is bool:
            return config.getboolean(section, option), None
        if kind is int:
            return config.getint(section, option), None
        return config.get(section, option), None
    except (configparser.NoSectionError, configparser.NoOptionError):
        return default, None
    except (configparser.Error, ValueError) as error:
        return default, Unread(
            section, option, config.get(section, option), default, type(error).__name__
        )


def put_back_unread(
    config: configparser.RawConfigParser,
    unread: list[Unread],
    current: dict[tuple[str, str], object],
) -> list[Unread]:
    """Write each unread option's text back over the value a save put in its place, while
    the setting still holds the value used instead of it, and return those put back.

    `current` maps (section, option) to the setting's value now. One that has moved on
    was changed since -- in Preferences, say -- and that value is the one to keep; its
    record is dropped, so setting it back to the default later writes the default.
    """
    kept = []
    for record in unread:
        if current.get((record.section, record.option)) == record.used:
            config.set(record.section, record.option, record.text)
            kept.append(record)
    return kept


def put_back_hosts(
    config: configparser.RawConfigParser, hosts: list[UnreadHost], first: int
) -> int:
    """Write each refused host as ``[host N]``, numbered from `first`, with its options
    as the file had them. Returns the next free number."""
    number = first
    for host in hosts:
        section = f"{HOST_PREFIX}{number}"
        config.add_section(section)
        for option, value in host.options.items():
            config.set(section, option, value)
        number += 1
    return number


def aside_path(path: Path, stamp: str) -> Path:
    """A free name beside `path` for a copy of it that must not be written over."""
    candidate = path.with_name(f"{path.name}.unreadable-{stamp}")
    count = 1
    while candidate.exists():
        count += 1
        candidate = path.with_name(f"{path.name}.unreadable-{stamp}-{count}")
    return candidate

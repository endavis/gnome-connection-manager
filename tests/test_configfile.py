"""Tests for utils/configfile.py: reading gcm.conf leniently where that loses nothing (#161).

Measured before the module existed: a hand merge of two copies of gcm.conf repeats
sections, strict configparser refused it, and GCM came up with no window and the reason
only on stderr. A file it could not open was worse -- configparser skipped it, GCM
started empty, and closing the window wrote that empty list over the file.

`write` (#616) is held to its word: after any failure the file at the path is as it was and no
other file is left, for an interrupt as much as an error.

The text is UTF-8 (#662): `load` reads UTF-8 first and else the whole file in the locale's
encoding, which a test stands for by patching `locale.getencoding`.
"""

from __future__ import annotations

import configparser
import contextlib
import errno
import locale
import os
import secrets
import sys
import threading
from pathlib import Path
from textwrap import dedent
from typing import TYPE_CHECKING, TextIO

import pytest

from gnome_connection_manager.utils import configfile
from gnome_connection_manager.utils.folders import SECTION_PREFIX as FOLDER_PREFIX
from gnome_connection_manager.utils.snippets import SECTION_PREFIX as SNIPPET_PREFIX

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

# The umasks a file's mode is held to: the usual ones, and 077. A test of a mode compares the
# results under all four at once, as under 077 a file made by `open` comes out 0600 as well.
UMASKS = (0o002, 0o022, 0o027, 0o077)
MODE_BITS = pytest.mark.skipif(
    sys.platform == "win32" or os.geteuid() == 0,
    reason="mode bits are POSIX behaviour, and root is not bound by them",
)


@contextlib.contextmanager
def umask(value: int) -> Iterator[None]:
    """Set the process's umask for the block, and put the old one back."""
    old = os.umask(value)
    try:
        yield
    finally:
        os.umask(old)


def mode_of(path: Path) -> int:
    return path.stat().st_mode & 0o777


def sections(reading):
    config = reading.config
    return {name: dict(config.items(name)) for name in config.sections()}


def test_a_file_without_repeats_reads_as_configparser_reads_it():
    text = dedent("""\
        [options]
        font = Monospace 11

        [host 1]
        name = web
        description = first line
          second line

        [folder a1]
        name = ops
        parent =
        """)
    strict = configparser.RawConfigParser()
    strict.read_string(text)

    reading = configfile.read_config(text)

    assert sections(reading) == {name: dict(strict.items(name)) for name in strict.sections()}
    assert (reading.kept_apart, reading.dropped, reading.ambiguous_folders) == (0, 0, frozenset())


def test_a_repeated_host_section_is_kept_as_another_host():
    """Both copies number their hosts from [host 1], so a merge repeats the header."""
    text = "[host 1]\nname = web\n\n[host 1]\nname = db\n"

    reading = configfile.read_config(text)

    hosts = sections(reading)
    assert hosts["host 1"] == {"name": "web"}
    assert sorted(host["name"] for host in hosts.values()) == ["db", "web"]
    # loadConfig reads a section as a host by this prefix alone
    assert all(name.startswith(configfile.HOST_PREFIX) for name in hosts)
    assert (reading.kept_apart, reading.dropped) == (1, 0)


def test_a_verbatim_repeat_is_dropped():
    reading = configfile.read_config("[host 1]\nname = web\n\n[host 1]\nname = web\n")

    assert sections(reading) == {"host 1": {"name": "web"}}
    assert (reading.kept_apart, reading.dropped) == (0, 1)


def test_a_repeat_matching_any_earlier_copy_is_dropped():
    """Three copies merged: the third repeats the second, not the first."""
    text = "[host 1]\nname = web\n\n[host 1]\nname = db\n\n[host 1]\nname = db\n"

    reading = configfile.read_config(text)

    assert sorted(host["name"] for host in sections(reading).values()) == ["db", "web"]
    assert (reading.kept_apart, reading.dropped) == (1, 1)


def test_a_kept_repeat_takes_a_name_nothing_else_uses():
    text = "[host 1]\nname = web\n\n[host 1 (repeat)]\nname = mail\n\n[host 1]\nname = db\n"

    reading = configfile.read_config(text)

    assert sorted(host["name"] for host in sections(reading).values()) == ["db", "mail", "web"]


def test_every_copy_is_counted():
    host = "[host 1]\nname = web\n"

    verbatim = configfile.read_config(host * 3)
    differing = configfile.read_config("".join(f"[host 1]\nname = web{n}\n" for n in range(3)))

    assert (verbatim.kept_apart, verbatim.dropped) == (0, 2)
    assert (differing.kept_apart, differing.dropped) == (2, 0)


def test_four_copies_of_a_host_are_each_kept_as_a_host():
    """Each takes the next free name. The read runs on a thread of its own, so that one
    that never finds a free name fails here rather than hanging the suite."""
    text = "".join(f"[host 1]\nname = web{n}\n" for n in range(4))
    read = []
    reading = threading.Thread(
        target=lambda: read.append(configfile.read_config(text)), daemon=True
    )

    reading.start()
    reading.join(5)

    assert len(read) == 1
    assert sorted(
        dict(read[0].config.items(name))["name"] for name in read[0].config.sections()
    ) == [
        "web0",
        "web1",
        "web2",
        "web3",
    ]


def test_a_repeated_folder_is_kept_under_a_fresh_id_and_the_id_reported():
    """A folder renamed in one copy and not the other: both names survive."""
    text = dedent("""\
        [folder a1]
        name = ops
        parent =

        [folder a1]
        name = operations
        parent =
        """)

    reading = configfile.read_config(text)

    folders = sections(reading)
    assert folders["folder a1"]["name"] == "ops"
    assert sorted(folder["name"] for folder in folders.values()) == ["operations", "ops"]
    assert all(name.startswith(FOLDER_PREFIX) for name in folders)
    # a host naming a1 cannot say which of the two it meant
    assert reading.ambiguous_folders == {"a1"}


def test_a_verbatim_repeated_folder_is_dropped_and_its_id_still_means_one_folder():
    text = "[folder a1]\nname = ops\nparent =\n\n[folder a1]\nname = ops\nparent =\n"

    reading = configfile.read_config(text)

    assert list(sections(reading)) == ["folder a1"]
    assert reading.ambiguous_folders == frozenset()


def test_a_repeated_snippet_is_kept_under_a_fresh_id():
    """A snippet edited in one copy and not the other: both texts survive (#240)."""
    text = dedent("""\
        [snippet 5e1ec7ed]
        name = disk
        text = "df -h"

        [snippet 5e1ec7ed]
        name = disk
        text = "df -hT"
        """)

    reading = configfile.read_config(text)

    snippets = sections(reading)
    assert snippets["snippet 5e1ec7ed"]["text"] == '"df -h"'
    assert sorted(snippet["text"] for snippet in snippets.values()) == ['"df -h"', '"df -hT"']
    assert all(name.startswith(SNIPPET_PREFIX) for name in snippets)
    assert reading.kept_apart == 1
    # Nothing names a snippet by its id, so nothing is ambiguous.
    assert reading.ambiguous_folders == frozenset()


def test_a_verbatim_repeated_snippet_is_dropped():
    text = '[snippet 5e1ec7ed]\nname = disk\ntext = "df -h"\n' * 2

    reading = configfile.read_config(text)

    assert list(sections(reading)) == ["snippet 5e1ec7ed"]
    assert reading.dropped == 1


def test_a_repeated_singleton_section_merges_and_a_repeated_key_keeps_the_later_value():
    text = dedent("""\
        [options]
        font = Monospace 11
        buffer-lines = 2000

        [options]
        font = Monospace 13
        word-separators = -
        """)

    reading = configfile.read_config(text)

    assert sections(reading) == {
        "options": {"font": "Monospace 13", "buffer-lines": "2000", "word-separators": "-"}
    }
    assert (reading.kept_apart, reading.dropped) == (0, 0)


def test_a_repeated_key_within_a_host_keeps_the_later_value():
    reading = configfile.read_config("[host 1]\nname = web\nname = db\n")

    assert sections(reading) == {"host 1": {"name": "db"}}


def test_an_indented_header_inside_a_value_is_left_to_the_value():
    """configparser reads an indented line after a key as more of its value."""
    reading = configfile.read_config("[host 1]\nname = web\ndescription = see\n  [host 1]\n")

    assert sections(reading) == {"host 1": {"name": "web", "description": "see\n[host 1]"}}
    assert (reading.kept_apart, reading.dropped) == (0, 0)


@pytest.mark.parametrize("separator", ["\x0c", "\u2028"])
def test_only_a_newline_ends_a_line(separator):
    """str.splitlines also breaks at these, and configparser does not: a value holding one
    followed by a header-shaped fragment must reach configparser untouched."""
    reading = configfile.read_config(f"[host 1]\nname = web{separator}[host 1]\n")

    assert sections(reading) == {"host 1": {"name": f"web{separator}[host 1]"}}


@pytest.mark.parametrize(
    ("text", "error"),
    [
        ("[host 1]\nname = web\nthis line has no equals sign\n", configparser.ParsingError),
        ("name = web\n[host 1]\n", configparser.MissingSectionHeaderError),
    ],
    ids=["stray line", "text before the first section"],
)
def test_a_line_configparser_cannot_place_is_still_refused(text, error):
    """Dropping it would lose whatever it was meant to say."""
    with pytest.raises(error):
        configfile.read_config(text)


def test_load_reads_a_file_as_gcm_writes_it(tmp_path):
    path = tmp_path / "gcm.conf"
    path.write_text("[host 1]\nname = wéb\n", encoding="utf-8")

    assert sections(configfile.load(path)) == {"host 1": {"name": "wéb"}}


def test_load_treats_a_missing_file_as_an_empty_configuration(tmp_path):
    """The first run has no gcm.conf, and that is not an error."""
    assert configfile.load(tmp_path / "gcm.conf").config.sections() == []


def test_load_names_the_file_and_line_configparser_refused(tmp_path):
    path = tmp_path / "gcm.conf"
    path.write_text("[host 1]\nname = web\nstray\n")

    with pytest.raises(configfile.UnreadableError) as refused:
        configfile.load(path)

    assert str(path) in str(refused.value)
    assert "[line  3]" in str(refused.value)


def test_load_names_the_line_it_cannot_decode(tmp_path, monkeypatch):
    """Under a UTF-8 locale, where there is no other reading to try: under ISO-8859-1 the
    name would read, so the test does not leave the locale to the machine it runs on (#662)."""
    monkeypatch.setattr(locale, "getencoding", lambda: "UTF-8")
    path = tmp_path / "gcm.conf"
    path.write_bytes(b"[host 1]\nname = web\n\n[host 2]\nname = M\xfcnchen\n")

    with pytest.raises(configfile.UnreadableError, match="line 5 is not valid") as refused:
        configfile.load(path)

    assert str(path) in str(refused.value)


def test_load_refuses_a_path_it_cannot_open(tmp_path):
    """configparser skipped such a file without a word (#161). A directory stands in for
    one, since it cannot be opened even by root."""
    path = tmp_path / "gcm.conf"
    path.mkdir()

    with pytest.raises(configfile.UnreadableError) as refused:
        configfile.load(path)

    assert str(refused.value) == f"{path}: Is a directory"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads a file whatever its mode")
def test_load_refuses_a_file_without_read_permission(tmp_path):
    """The case measured in #161: GCM started empty and wrote that over the file."""
    path = tmp_path / "gcm.conf"
    path.write_text("[host 1]\nname = web\n")
    path.chmod(0)
    try:
        with pytest.raises(configfile.UnreadableError, match="Permission denied"):
            configfile.load(path)
    finally:
        path.chmod(0o600)


# -- the text is UTF-8, else the whole file is the locale's encoding (#662) ------------------

# Line 2 of each file holds its text. An older GCM wrote the locale's encoding, so ISO-8859-1 and
# EUC-KR are files it wrote under a locale of that encoding, and UTF-8 one it wrote under a UTF-8
# locale, which is what GCM writes now. Patching `locale.getencoding` changes what `load` takes
# for the locale's encoding and nothing of what `open` does, which C reads, so a write under
# each locale is `tests/test_utf8_files.py`'s: it starts a process under a real one.
FILES = {
    "UTF-8": "[host 1]\nname = Müller\n".encode(),  # `encode`'s own default is UTF-8
    "ISO-8859-1": "[host 1]\nname = Grün\n".encode("iso-8859-1"),
    "EUC-KR": "[host 1]\nname = 서버\n".encode("euc-kr"),
}
# ISO-8859-1 reads any byte, so under it a file in EUC-KR reads as other text. No code can tell
# the two apart, and an older GCM read it so under that locale.
KOREAN_AS_LATIN_1 = "서버".encode("euc-kr").decode("iso-8859-1")
# The file's name as `load` reads it under the locale's encoding, None where it refuses the file.
READINGS: list[tuple[str, str, str | None]] = [
    ("UTF-8", "UTF-8", "Müller"),
    ("UTF-8", "ISO-8859-1", "Müller"),
    ("UTF-8", "EUC-KR", "Müller"),
    ("UTF-8", "ANSI_X3.4-1968", "Müller"),
    ("ISO-8859-1", "UTF-8", None),
    ("ISO-8859-1", "ISO-8859-1", "Grün"),
    ("ISO-8859-1", "EUC-KR", None),
    ("ISO-8859-1", "ANSI_X3.4-1968", None),
    ("EUC-KR", "UTF-8", None),
    ("EUC-KR", "ISO-8859-1", KOREAN_AS_LATIN_1),
    ("EUC-KR", "EUC-KR", "서버"),
    ("EUC-KR", "ANSI_X3.4-1968", None),
]


def refusal_of(path: Path) -> str:
    """What `load` says of a file it refuses."""
    with pytest.raises(configfile.UnreadableError) as refused:
        configfile.load(path)
    return str(refused.value)


@pytest.mark.parametrize(
    ("file", "encoding", "name"),
    READINGS,
    ids=[f"{file} file, {encoding} locale" for file, encoding, _ in READINGS],
)
def test_load_reads_utf_8_first_and_else_the_whole_file_in_the_locales_encoding(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, file: str, encoding: str, name: str | None
) -> None:
    monkeypatch.setattr(locale, "getencoding", lambda: encoding)
    path = tmp_path / "gcm.conf"
    path.write_bytes(FILES[file])

    if name is None:
        assert refusal_of(path) == f"{path}: line 2 is not valid utf-8"
    else:
        assert sections(configfile.load(path)) == {"host 1": {"name": name}}


@pytest.mark.parametrize("encoding", ["UTF-8", "EUC-KR"])
def test_a_file_neither_reading_takes_is_refused_at_its_first_byte_that_is_not_utf_8(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, encoding: str
) -> None:
    """UTF-8 fails on line 2, at the Korean name, and EUC-KR on line 4, at the 0xff bytes. The
    message is the UTF-8 one under both, as it was before the fallback."""
    raw = b"[host 1]\nname = " + "서버".encode("euc-kr") + b"\nport = 22\ndescription = \xff\xff\n"
    with pytest.raises(UnicodeDecodeError) as euc_kr:
        raw.decode("euc-kr")
    assert euc_kr.value.object[: euc_kr.value.start].count(b"\n") + 1 == 4
    monkeypatch.setattr(locale, "getencoding", lambda: encoding)
    path = tmp_path / "gcm.conf"
    path.write_bytes(raw)

    assert refusal_of(path) == f"{path}: line 2 is not valid utf-8"


@pytest.mark.parametrize("encoding", ["utf-8", "utf8", "UTF8", "no-such-codec"])
def test_a_locale_that_has_no_other_reading_refuses_the_file_as_it_did(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, encoding: str
) -> None:
    """UTF-8 as a locale may spell it, and a name Python has no codec for: the refusal is the
    UTF-8 one, not a LookupError from the codec."""
    monkeypatch.setattr(locale, "getencoding", lambda: encoding)
    path = tmp_path / "gcm.conf"
    path.write_bytes(FILES["ISO-8859-1"])

    assert refusal_of(path) == f"{path}: line 2 is not valid utf-8"


def test_the_locales_encoding_is_not_what_utf_8_mode_makes_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """In Python's UTF-8 mode `locale.getpreferredencoding(False)` says UTF-8 whatever the
    locale, and `open` takes UTF-8. A file an older GCM wrote under ISO-8859-1 is in ISO-8859-1
    all the same, and `locale.getencoding` still says so. The mode is faked by patching, as it
    is set when Python starts."""
    monkeypatch.setattr(locale, "getencoding", lambda: "ISO-8859-1")
    monkeypatch.setattr(locale, "getpreferredencoding", lambda do_setlocale=True: "utf-8")
    path = tmp_path / "gcm.conf"
    path.write_bytes(FILES["ISO-8859-1"])

    assert sections(configfile.load(path)) == {"host 1": {"name": "Grün"}}


def test_the_whole_file_is_read_in_the_locales_encoding_never_a_line_of_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """책, a Korean word, is valid UTF-8 by chance as EUC-KR bytes and then reads as å. The other
    line is not, so the file is not UTF-8, and 책 is the word that was written."""
    raw = "[host 1]\nname = 책\ndescription = 서버\n".encode("euc-kr")
    assert "책".encode("euc-kr").decode("utf-8") == "å"
    with pytest.raises(UnicodeDecodeError):
        raw.decode("utf-8")
    monkeypatch.setattr(locale, "getencoding", lambda: "EUC-KR")
    path = tmp_path / "gcm.conf"
    path.write_bytes(raw)

    assert sections(configfile.load(path)) == {"host 1": {"name": "책", "description": "서버"}}


@pytest.mark.parametrize("newline", ["\r\n", "\r"], ids=["CR LF", "CR"])
@pytest.mark.parametrize(
    ("encoding", "locale_encoding"),
    [("utf-8", "UTF-8"), ("iso-8859-1", "ISO-8859-1")],
    ids=["read as UTF-8", "read in the locale's"],
)
def test_load_reads_the_line_ends_that_open_reads(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    newline: str,
    encoding: str,
    locale_encoding: str,
) -> None:
    """As `read_text` did: a CR LF and a lone CR are a newline, and a refusal names the line the
    file has, not one for each byte of its line end."""
    monkeypatch.setattr(locale, "getencoding", lambda: locale_encoding)
    path = tmp_path / "gcm.conf"
    path.write_bytes("[host 1]\nname = Grün\nport = 22\n".replace("\n", newline).encode(encoding))

    assert sections(configfile.load(path)) == {"host 1": {"name": "Grün", "port": "22"}}

    path.write_bytes("[host 1]\nname = Grün\nstray\n".replace("\n", newline).encode(encoding))

    assert "[line  3]" in refusal_of(path)


# -- writing a file whole or not at all (#616) ---------------------------------------

EARLIER = "[options]\nfont = what the file held before\n\n"
TEXT = "[options]\nfont = Monospace 11\n\n[host 1]\nname = wéb\n\n"


def a_config() -> configparser.RawConfigParser:
    config = configparser.RawConfigParser()
    config.read_string(TEXT)
    return config


def files_in(folder: Path) -> dict[str, bytes]:
    """Each file in `folder` with what it holds: one comparison says which files there are, and
    that none of them changed."""
    return {entry.name: entry.read_bytes() for entry in sorted(folder.iterdir())}


def test_write_makes_a_file_that_load_reads_back(tmp_path: Path) -> None:
    path = tmp_path / "gcm.conf"

    configfile.write(path, a_config(), 0o600)

    assert path.read_text(encoding="utf-8") == TEXT
    assert sections(configfile.load(path)) == {
        "options": {"font": "Monospace 11"},
        "host 1": {"name": "wéb"},
    }
    assert sorted(tmp_path.iterdir()) == [path]


@pytest.mark.parametrize("encoding", ["UTF-8", "ISO-8859-1", "EUC-KR", "ANSI_X3.4-1968"])
def test_write_makes_the_same_utf_8_file_whatever_the_locale_says(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, encoding: str
) -> None:
    """A control, not the fix's test: where no encoding is named `open` takes it in C, which no
    patch of Python's `locale` reaches, so only a process under a real locale tells the old
    `write` from the new (`tests/test_utf8_files.py`). This holds `write` off a fix that follows
    `locale.getencoding` itself: ISO-8859-1 writes é as one byte, and EUC-KR and ASCII cannot."""
    monkeypatch.setattr(locale, "getencoding", lambda: encoding)
    path = tmp_path / "gcm.conf"

    configfile.write(path, a_config(), 0o600)

    assert path.read_bytes() == TEXT.encode("utf-8")


def test_write_replaces_a_file_that_is_there_whole(tmp_path: Path) -> None:
    path = tmp_path / "gcm.conf"
    path.write_text(EARLIER * 3)  # longer than what replaces it

    configfile.write(path, a_config(), 0o600)

    assert path.read_text(encoding="utf-8") == TEXT
    assert sorted(tmp_path.iterdir()) == [path]


@MODE_BITS
@pytest.mark.parametrize("mode", [0o600, 0o666], ids=["0600", "0666"])
def test_write_makes_the_file_with_its_mode_less_the_umask_and_never_wider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode: int
) -> None:
    """Under all four umasks in one comparison, as under 077 alone a file made as `open` makes
    it comes out 0600 as well. The file is looked at as `os.open` makes it and again as the text
    goes in, so one made wider and changed after is seen."""
    seen: list[int] = []
    real_open = os.open

    def open_and_look(path: str | Path, flags: int, *args: int) -> int:
        handle = real_open(path, flags, *args)
        if Path(path).name.startswith(".gcm-"):
            seen.append(os.fstat(handle).st_mode & 0o777)
        return handle

    config = a_config()
    real_write = config.write

    def write_and_look(file: TextIO) -> None:
        seen.append(os.fstat(file.fileno()).st_mode & 0o777)
        real_write(file)

    monkeypatch.setattr(os, "open", open_and_look)
    monkeypatch.setattr(config, "write", write_and_look)

    results: dict[int, tuple[int, ...]] = {}
    for mask in UMASKS:
        folder = tmp_path / f"{mask:03o}"
        folder.mkdir()
        path = folder / "gcm.conf"
        path.write_text(EARLIER)
        path.chmod(0o660)  # not the mode that comes out, whatever the umask
        seen.clear()
        with umask(mask):
            configfile.write(path, config, mode)
        results[mask] = (*seen, mode_of(path))

    assert results == {mask: (mode & ~mask,) * 3 for mask in UMASKS}


def test_write_gives_the_name_only_once_the_whole_text_is_on_disk(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "gcm.conf"
    path.write_text(EARLIER)
    real_fsync = os.fsync
    synced: list[dict[str, str]] = []

    def look_then_sync(handle: int) -> None:
        synced.append(
            {entry.name: entry.read_text(encoding="utf-8") for entry in tmp_path.iterdir()}
        )
        real_fsync(handle)

    monkeypatch.setattr(os, "fsync", look_then_sync)

    configfile.write(path, a_config(), 0o600)

    assert len(synced) == 1
    [during] = synced
    [temporary] = [name for name in during if name != "gcm.conf"]
    assert during == {"gcm.conf": EARLIER, temporary: TEXT}
    assert path.read_text(encoding="utf-8") == TEXT
    assert sorted(tmp_path.iterdir()) == [path]


def test_write_never_writes_to_or_removes_a_file_that_has_the_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The name is drawn at random, so it is made to come out the one already there."""
    monkeypatch.setattr(secrets, "token_hex", lambda size: "0" * (2 * size))
    path = tmp_path / "gcm.conf"
    path.write_text(EARLIER)
    taken = tmp_path / ".gcm-0000000000000000.tmp"
    taken.write_text("a file that is there already")
    before = files_in(tmp_path)

    with pytest.raises(FileExistsError):
        configfile.write(path, a_config(), 0o600)

    assert files_in(tmp_path) == before


@pytest.mark.parametrize("name", ["gcm.conf", "servers.gcm"])
def test_write_neither_reads_nor_touches_the_leftover_of_an_older_gcm(
    tmp_path: Path, name: str
) -> None:
    """A save wrote `gcm.conf.tmp` and an export `<name>.tmp` first, and an interrupted one left
    it. Another export's text is the case that stopped an export altogether (#616)."""
    path = tmp_path / name
    leftover = tmp_path / f"{name}.tmp"
    left = "[gcm]\ngcm = another export\n\n[host 1]\nname = another\n\n"
    leftover.write_text(left)

    configfile.write(path, a_config(), 0o600)

    assert path.read_text(encoding="utf-8") == TEXT
    assert leftover.read_text() == left
    assert sorted(entry.name for entry in tmp_path.iterdir()) == sorted([name, f"{name}.tmp"])


FAULTS = [
    pytest.param(lambda: OSError(errno.EIO, "the disk refuses the bytes"), id="OSError"),
    pytest.param(KeyboardInterrupt, id="KeyboardInterrupt"),
]


@pytest.mark.parametrize("make_fault", FAULTS)
@pytest.mark.parametrize("where", ["config.write", "os.fsync", "Path.replace"])
def test_a_write_that_fails_leaves_the_earlier_file_and_no_other(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    where: str,
    make_fault: Callable[[], BaseException],
) -> None:
    """An interrupt as much as an error: the file written beside the path goes with either."""
    path = tmp_path / "gcm.conf"
    path.write_text(EARLIER)
    before = files_in(tmp_path)
    fault = make_fault()
    config = a_config()

    def fail(*args: object, **kwargs: object) -> None:
        raise fault

    def write_half_and_fail(file: TextIO) -> None:
        file.write("[options]\nfont = Mono")  # the text cut short
        raise fault

    if where == "config.write":
        monkeypatch.setattr(config, "write", write_half_and_fail)
    elif where == "os.fsync":
        monkeypatch.setattr(os, "fsync", fail)
    else:
        monkeypatch.setattr(Path, "replace", fail)

    with pytest.raises(type(fault)) as raised:
        configfile.write(path, config, 0o600)

    assert raised.value is fault
    assert files_in(tmp_path) == before


def test_a_clean_up_that_fails_too_does_not_hide_the_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "gcm.conf"
    path.write_text(EARLIER)
    before = files_in(tmp_path)
    first = OSError(errno.EIO, "the disk refuses the file")

    def lose_the_file_and_fail(handle: int) -> None:
        [temporary] = [entry for entry in tmp_path.iterdir() if entry != path]
        temporary.unlink()  # so that the clean-up has no file to remove
        raise first

    monkeypatch.setattr(os, "fsync", lose_the_file_and_fail)

    with pytest.raises(OSError) as raised:
        configfile.write(path, a_config(), 0o600)

    assert raised.value is first
    assert files_in(tmp_path) == before


def test_a_character_the_encoding_lacks_is_a_failed_write_too(tmp_path: Path) -> None:
    """No fake: a lone surrogate is a character that no encoding holds."""
    path = tmp_path / "gcm.conf"
    path.write_text(EARLIER)
    before = files_in(tmp_path)
    config = a_config()
    config.set("host 1", "name", "\udc80")

    with pytest.raises(UnicodeEncodeError):
        configfile.write(path, config, 0o600)

    assert files_in(tmp_path) == before


# -- what a save carries across (#163) -------------------------------------------


def test_unwritten_leaves_only_what_a_save_does_not_write():
    """[keys] is written by hand and never by GCM, so the first save used to drop it."""
    text = dedent("""\
        [DEFAULT]
        shared = 1

        [options]
        font = Monospace 11

        [window]
        show-panel = True

        [shortcuts]
        ctrl+shift+b = copy_all

        [folder a1]
        name = ops
        parent =

        [host 1]
        name = web

        [host 1 (repeat)]
        name = db

        [snippet 5e1ec7ed]
        name = disk
        text = "df -h"

        [keys]
        shift+return = \\n

        [from-a-newer-gcm]
        setting = on
        """)

    config = configfile.unwritten(configfile.read_config(text).config)

    assert config.sections() == ["keys", "from-a-newer-gcm"]
    assert config.defaults() == {"shared": "1"}


def test_every_section_a_save_writes_is_one_unwritten_strips():
    """A section a save writes and does not strip first is in the file at the next save,
    and add_section refuses it, so every save after the first would fail."""
    for section in configfile.WRITTEN_SECTIONS:
        config = configfile.read_config(f"[{section}]\nkey = value\n").config
        assert configfile.unwritten(config).sections() == []


def test_aside_path_never_names_a_file_that_exists(tmp_path):
    path = tmp_path / "gcm.conf"

    first = configfile.aside_path(path, "20260921-120000")
    first.write_text("kept")
    second = configfile.aside_path(path, "20260921-120000")
    second.write_text("kept too")
    third = configfile.aside_path(path, "20260921-120000")

    assert first.name == "gcm.conf.unreadable-20260921-120000"
    assert second.name == "gcm.conf.unreadable-20260921-120000-2"
    assert third.name == "gcm.conf.unreadable-20260921-120000-3"


# -- values that cannot be read (#173) --------------------------------------------


def options(text):
    return configfile.read_config(f"[options]\n{text}").config


@pytest.mark.parametrize(
    ("line", "kind", "default"),
    [("bell-audible = maybe", bool, 1), ("paste-confirm-lines = 7 ; x", int, 5)],
)
def test_read_option_reports_a_value_it_cannot_read(line, kind, default):
    """`;` after a value is part of it, so `7 ; x` is no number: the guide's own paste
    example produced exactly this until #169."""
    option, text = (part.strip() for part in line.split("=", 1))

    value, unread = configfile.read_option(options(line), "options", option, kind, default)

    assert value == default
    assert unread is not None
    assert (unread.section, unread.option, unread.text, unread.used) == (
        "options",
        option,
        text,
        default,
    )
    assert unread.reason == "ValueError"
    assert text not in unread.reason, "the class only, never the value (#522)"


@pytest.mark.parametrize(
    ("line", "kind", "expected"),
    [
        ("bell-audible = false", bool, False),
        ("buffer-lines = 500", int, 500),
        ("term = vt100", str, "vt100"),
    ],
)
def test_read_option_reads_a_good_value(line, kind, expected):
    option = line.split("=", 1)[0].strip()

    assert configfile.read_option(options(line), "options", option, kind, None) == (expected, None)


def test_read_option_takes_an_absent_option_silently():
    """A file written before an option existed has no line for it: not an error."""
    config = options("buffer-lines = 500\n")

    assert configfile.read_option(config, "options", "bell-audible", bool, 1) == (1, None)
    assert configfile.read_option(config, "window", "show-panel", bool, 1) == (1, None)


def test_put_back_unread_keeps_the_text_while_the_setting_holds_the_default():
    """What a save wrote in the line's place is the default, since that is what GCM has
    been using; the text goes back over it."""
    config = options("paste-confirm-lines = 5\n")
    unread = configfile.Unread("options", "paste-confirm-lines", "7 ; x", 5, "why")

    kept = configfile.put_back_unread(config, [unread], {("options", "paste-confirm-lines"): 5})

    assert config.get("options", "paste-confirm-lines") == "7 ; x"
    assert kept == [unread]


def test_put_back_unread_leaves_a_setting_changed_since():
    """Changed in Preferences, the setting has a value of its own, which the save has just
    written. The record goes, so a later change back to the default writes the default."""
    config = options("paste-confirm-lines = 9\n")
    unread = configfile.Unread("options", "paste-confirm-lines", "7 ; x", 5, "why")

    kept = configfile.put_back_unread(config, [unread], {("options", "paste-confirm-lines"): 9})

    assert config.get("options", "paste-confirm-lines") == "9"
    assert kept == []


# -- a host section that could not be read (#499) ---------------------------------------


def test_put_back_hosts_numbers_from_the_first_free_one_with_the_options_as_read():
    config = configparser.RawConfigParser()
    hosts = [
        configfile.UnreadHost("host 2", {"name": "db", "backspace-key": "auto"}, "why"),
        configfile.UnreadHost("host 3 (repeat)", {"name": "app"}, "why"),
    ]

    following = configfile.put_back_hosts(config, hosts, 4)

    assert following == 6
    assert config.sections() == ["host 4", "host 5"]
    assert dict(config.items("host 4")) == {"name": "db", "backspace-key": "auto"}
    assert dict(config.items("host 5")) == {"name": "app"}


def test_put_back_hosts_with_none_writes_nothing():
    config = configparser.RawConfigParser()

    assert configfile.put_back_hosts(config, [], 3) == 3
    assert config.sections() == []


@pytest.mark.parametrize(
    ("options", "label"),
    [
        ({"group": "ops", "name": "db"}, "ops/db"),
        ({"name": "db"}, "db"),
        ({"group": "ops"}, "host 2"),
        ({}, "host 2"),
    ],
)
def test_an_unread_host_is_named_by_group_and_name_else_by_section(options, label):
    assert configfile.UnreadHost("host 2", options, "why").label == label

"""Tests for utils/logpaths.py, exercised directly rather than through app.py.

Moved out of tests/test_wmain.py with the code (#139): these are pure path and string
decisions and had no business being reached through a 3,000-line widget test file that
stubs all of `gi`.
"""

from __future__ import annotations

import datetime
import subprocess
import sys
import time
import types
from collections import Counter
from pathlib import Path

import pytest

from gnome_connection_manager.utils import logpaths


class LogHost:
    def __init__(self, group="", name="web-01", user="", host="", port=""):
        self.group = group
        self.name = name
        self.user = user
        self.host = host
        self.port = port


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("router", "router"),
        ("  local  ", "local"),
        ("my   host", "my host"),
        # a title set by whatever runs in the terminal, via OSC 0
        ("../../../../tmp/pwned", "tmp_pwned"),
        ("claude - ~/src/app (3 tools)", "claude - ~_src_app (3 tools)"),
        ('a/b\\c:d*e?f"g<h>i|j', "a_b_c_d_e_f_g_h_i_j"),
        (".hidden", "hidden"),
        ("..", "session"),
        ("", "session"),
        ("   ", "session"),
        # BEL and ESC must not survive into a file someone will later cat
        ("tab\x07\x1b[31mred", "tab_[31mred"),
    ],
)
def test_sanitize_log_name(title, expected):
    assert logpaths.sanitize_log_name(title) == expected


def test_sanitize_log_name_caps_the_length():
    name = logpaths.sanitize_log_name("x" * 500)

    assert name == "x" * logpaths.LOG_NAME_MAX


def test_build_log_prefix_keeps_a_traversing_name_inside_the_log_directory(tmp_path):
    prefix = logpaths.build_log_prefix(tmp_path, "", "../../../../tmp/pwned", "", "20260823")

    assert prefix is not None
    assert prefix.parent.parent == tmp_path
    assert prefix.parent.name == "tmp_pwned"
    assert prefix.name == "session-20260823"


def test_build_log_prefix_refuses_a_path_that_escapes(tmp_path, monkeypatch):
    """The containment check must hold even if sanitising ever lets something through."""
    monkeypatch.setattr(logpaths, "sanitize_log_name", lambda title: title)

    assert logpaths.build_log_prefix(tmp_path, "", "../escaped", "", "20260823") is None


def test_build_log_prefix_expands_a_user_relative_log_dir(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))

    prefix = logpaths.build_log_prefix("~/logs", "", "router", "", "20260823")

    assert prefix == tmp_path / "logs" / "router" / "session-20260823"


# -- log paths follow the host entry (#49) ----------------------------------


def test_build_log_prefix_mirrors_the_host_tree(tmp_path):
    """Nested groups become nested directories, since host.group is already a path."""
    prefix = logpaths.build_log_prefix(
        tmp_path, "Home Tech/OPNsense/OPNA/endavis", "OPNA-TS", "root", "20260823"
    )

    assert prefix == (
        tmp_path / "Home Tech" / "OPNsense" / "OPNA" / "endavis" / "OPNA-TS" / "root-20260823"
    )


def test_build_log_prefix_falls_back_when_no_user_is_set(tmp_path):
    """Deliberately the fallback name, not the host name again: the parent directory
    already carries the identity, so repeating it would give tmpl/tmpl-20260823."""
    prefix = logpaths.build_log_prefix(tmp_path, "1. Projects", "tmpl", "", "20260823")

    assert prefix == tmp_path / "1. Projects" / "tmpl" / "session-20260823"
    assert prefix.name != "tmpl-20260823"


def test_build_log_prefix_puts_an_ungrouped_host_at_the_top_level(tmp_path):
    """Local consoles arrive as Host("", "local"), so nothing above them moves."""
    prefix = logpaths.build_log_prefix(tmp_path, "", "local", "", "20260823")

    assert prefix == tmp_path / "local" / "session-20260823"


# -- a session's files share one number (#200) --------------------------------


def test_next_session_stem_takes_the_first_number_no_session_file_uses(tmp_path):
    prefix = tmp_path / "web-01-20260823"
    for taken in ("001.log", "002.raw", "003.timing"):
        (tmp_path / f"web-01-20260823-{taken}").write_text("x")

    assert logpaths.next_session_stem(prefix, ".log") == f"{prefix}-004"


# Spelled out rather than read from SESSION_SUFFIXES: parametrized over the constant, a
# mutant that dropped ".raw" from it dropped the case that would have caught it.
@pytest.mark.parametrize("left_behind", [".log", ".raw", ".timing"])
def test_next_session_stem_skips_a_number_any_earlier_file_holds(tmp_path, left_behind):
    """Numbered per suffix, a day that began without recording gave the next session
    002.log beside 001.raw -- and a day that began with only a recording, the reverse."""
    prefix = tmp_path / "session-20260925"
    (tmp_path / f"session-20260925-001{left_behind}").write_text("x")

    assert logpaths.next_session_stem(prefix, ".raw") == f"{prefix}-002"


def test_next_session_stem_falls_back_to_the_last_when_exhausted(tmp_path, monkeypatch):
    """Refusing to log because 999 sessions happened today would be worse."""
    monkeypatch.setattr(logpaths.Path, "exists", lambda self: True)

    assert logpaths.next_session_stem(tmp_path / "busy-20260823", ".raw") == (
        f"{tmp_path / 'busy-20260823'}-999"
    )


# -- the number is reserved as it is chosen (#202) ------------------------------


def test_next_session_stem_reserves_the_number_it_chooses(tmp_path):
    """The relay creates a recording about 35 ms after the spawn. Until something is on
    disk, the next tab for the same host chooses the same number."""
    prefix = tmp_path / "session-20260925"

    first = logpaths.next_session_stem(prefix, ".raw")

    assert Path(first + ".raw").read_bytes() == b"", "the reservation is an empty file"
    assert logpaths.next_session_stem(prefix, ".raw") == f"{prefix}-002"


def test_next_session_stem_yields_a_number_taken_after_it_looked(tmp_path, monkeypatch):
    """GCM is not a unique application, so another instance can create the file between
    the check and the create. That instance keeps the number, and its file is left as it
    was -- not truncated, not appended to."""
    prefix = tmp_path / "session-20260925"
    theirs = tmp_path / "session-20260925-001.raw"
    theirs.write_bytes(b"another instance's session")
    # Every check finds nothing, as if each file appeared just after it was looked for.
    monkeypatch.setattr(logpaths.Path, "exists", lambda self: False)

    assert logpaths.next_session_stem(prefix, ".raw") == f"{prefix}-002"
    assert theirs.read_bytes() == b"another instance's session"


def test_next_session_stem_leaves_an_unwritable_directory_to_the_caller(tmp_path, monkeypatch):
    """The caller's own open fails the same way and reports it where it always has; the
    number is still returned, so that report names the file it could not write."""

    def refuse(self, *args, **kwargs):
        raise PermissionError(13, "Permission denied", str(self))

    monkeypatch.setattr(logpaths.Path, "touch", refuse)

    assert logpaths.next_session_stem(tmp_path / "ro-20260925", ".log") == (
        f"{tmp_path / 'ro-20260925'}-001"
    )


# -- another instance's claim on a different file of the number (#204) ---------


def test_next_session_stem_backs_out_of_a_number_claimed_through_another_file(
    tmp_path, monkeypatch
):
    """Another instance created the .log between the check and this one's create of the
    .raw. Both creates succeed, so only looking again finds it. The number is theirs:
    this claim is removed, their file is left as it was, and the next number is taken."""
    prefix = tmp_path / "session-20260925"
    theirs = tmp_path / "session-20260925-001.log"
    theirs.write_text("another instance's session\n")
    real_exists = logpaths.Path.exists
    looked = set()

    def exists(self):
        # The first look misses their file, as if it appeared just after.
        if self == theirs and self not in looked:
            looked.add(self)
            return False
        return real_exists(self)

    monkeypatch.setattr(logpaths.Path, "exists", exists)

    assert logpaths.next_session_stem(prefix, ".raw") == f"{prefix}-002"
    assert sorted(p.name for p in tmp_path.iterdir()) == [
        "session-20260925-001.log",
        "session-20260925-002.raw",
    ]
    assert theirs.read_text() == "another instance's session\n"


# Each allocates as a separate GCM would. The start is a shared deadline, slept towards
# and then spun on, so the allocations overlap rather than run one process after another.
_ALLOCATE = """
import sys, time
from pathlib import Path
from gnome_connection_manager.utils import logpaths
prefix, start, claim = Path(sys.argv[1]), float(sys.argv[2]), sys.argv[3]
time.sleep(max(0.0, start - time.time() - 0.05))
while time.time() < start:
    pass
for _ in range(100):
    print(logpaths.next_session_stem(prefix, claim))
"""


def test_instances_allocating_at_once_never_share_a_number(tmp_path):
    """GCM is not a unique application, so instances can choose numbers in one directory
    at the same moment. Half of these claim a .log and half a .raw, the case the exclusive
    create alone left open: measured without the second look, 56 to 79 numbers in 600
    went to two processes (#204)."""
    prefix = tmp_path / "session-20260925"
    start = time.time() + 1.0
    workers = [
        subprocess.Popen(
            [sys.executable, "-c", _ALLOCATE, str(prefix), str(start), claim],
            stdout=subprocess.PIPE,
            text=True,
        )
        for claim in (".log", ".raw", ".log", ".raw")
    ]
    stems = [stem for worker in workers for stem in worker.communicate(timeout=120)[0].split()]

    assert [worker.returncode for worker in workers] == [0, 0, 0, 0]
    assert len(stems) == 400
    assert sorted(stem for stem, n in Counter(stems).items() if n > 1) == []


def test_session_stem_for_lays_the_session_out_under_its_host(tmp_path, monkeypatch):
    monkeypatch.setattr(logpaths.time, "strftime", lambda fmt: "20260823")
    terminal = types.SimpleNamespace(host=LogHost(group="Work", name="web-01", user="root"))

    stem = logpaths.session_stem_for(terminal, tmp_path, ".log")

    assert stem == str(tmp_path / "Work" / "web-01" / "root-20260823-001")
    assert sorted(p.name for p in (tmp_path / "Work" / "web-01").iterdir()) == [
        "root-20260823-001.log"
    ]


def test_session_stem_for_refuses_a_path_that_escapes(tmp_path, monkeypatch):
    """None rather than a path, and nothing created on the way to refusing."""
    monkeypatch.setattr(logpaths, "sanitize_log_name", lambda title: title)
    terminal = types.SimpleNamespace(host=LogHost(name="../escaped"))

    assert logpaths.session_stem_for(terminal, tmp_path / "logs", ".raw") is None
    assert not (tmp_path / "escaped").exists()


@pytest.mark.parametrize(
    ("host", "below"),
    [
        pytest.param(
            LogHost(group="Home Tech/OPNsense", name="OPNA/TS", user="root"),
            ("Home Tech", "OPNsense", "OPNA_TS"),
            id="in nested folders, a name with a slash",
        ),
        pytest.param(LogHost(group="", name="local"), ("local",), id="in no folder"),
        pytest.param(None, ("session",), id="no host at all"),
    ],
)
def test_session_folder_is_where_session_stem_for_puts_the_hosts_files(
    tmp_path: Path, host: LogHost | None, below: tuple[str, ...]
) -> None:
    """The folder asked about is the one the session then writes in, and asking makes
    nothing: the folder is there once a session has made it (#591)."""
    asked = logpaths.session_folder(host, tmp_path)

    assert asked == tmp_path.joinpath(*below)
    assert list(tmp_path.iterdir()) == []
    stem = logpaths.session_stem_for(types.SimpleNamespace(host=host), tmp_path, ".log")
    assert stem is not None
    assert Path(stem).parent == asked
    assert asked.is_dir()


def test_session_folder_expands_a_user_relative_log_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As a session's file is: the folder is under the home the `~` stands for."""
    monkeypatch.setenv("HOME", str(tmp_path))

    assert logpaths.session_folder(LogHost(name="router"), "~/logs") == (
        tmp_path / "logs" / "router"
    )


def test_session_folder_is_none_where_the_name_would_escape(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """As `session_stem_for` refuses it, with the sanitizer patched as the test of
    `build_log_prefix` does, and nothing made on the way to refusing."""
    monkeypatch.setattr(logpaths, "sanitize_log_name", lambda title: title)

    assert logpaths.session_folder(LogHost(name="../escaped"), tmp_path / "logs") is None
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    ("group", "expected"),
    [
        ("prod/eu-west", ["prod", "eu-west"]),
        ("a//b/./c", ["a", "b", "c"]),
        ("../../etc", ["etc"]),
        ("", []),
        (None, []),
        ("...", []),
    ],
)
def test_sanitize_log_segments(group, expected):
    """Dots and blanks are dropped before sanitising -- sanitize_log_name would turn
    ".." into the fallback name and litter the tree with bogus directories."""
    assert logpaths.sanitize_log_segments(group) == expected


def test_sanitize_log_segments_does_not_flatten_the_separator():
    """Sanitising the whole path at once would collapse it: / is in the unsafe set."""
    assert logpaths.sanitize_log_name("prod/eu-west") == "prod_eu-west"
    assert logpaths.sanitize_log_segments("prod/eu-west") == ["prod", "eu-west"]


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        (
            LogHost(name="OPNA-TS", user="root", host="10.0.0.4", port=22),
            "OPNA-TS (root@10.0.0.4:22)",
        ),
        (LogHost(name="web-01", user="", host="10.0.0.5", port=22), "web-01 (10.0.0.5:22)"),
        (
            LogHost(name="web-01", user="deploy", host="10.0.0.5", port=""),
            "web-01 (deploy@10.0.0.5)",
        ),
        (LogHost(name="local", host=""), "local"),
    ],
)
def test_describe_log_session(host, expected):
    """Provenance lives inside the file so it survives the log being moved."""
    assert logpaths.describe_log_session(host) == expected


# -- tab titles from window-title-changed (#18) -----------------------------


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("npm run build", "npm run build"),
        ("  spaced   out  ", "spaced out"),
        ("bell\x07and\x1bescape", "bellandescape"),
        ("", ""),
        (None, ""),
    ],
)
def test_sanitize_tab_title(raw, expected):
    """Titles arrive over OSC from whatever runs in the terminal, including a remote host."""
    assert logpaths.sanitize_tab_title(raw) == expected


def test_sanitize_tab_title_truncates():
    out = logpaths.sanitize_tab_title("y" * 300)

    assert len(out) == logpaths.TAB_TITLE_MAX
    assert out.endswith("…")


# -- the whole label, cut to what a tab strip can show (#190) ---------------


@pytest.mark.parametrize(
    "raw",
    [
        "web-01",
        "web-01: npm run build",
        "z" * logpaths.TAB_LABEL_MAX,
        "",
        None,
    ],
)
def test_truncate_tab_label_leaves_what_already_fits(raw):
    """Including the label that is exactly the cap: a cut there would be gratuitous."""
    assert logpaths.truncate_tab_label(raw) == (raw or "")


def test_truncate_tab_label_cuts_what_does_not_fit():
    out = logpaths.truncate_tab_label("y" * 300)

    assert len(out) == logpaths.TAB_LABEL_MAX
    assert out.endswith("…")


def test_truncate_tab_label_does_not_leave_a_dangling_space():
    """A cut that lands mid-gap would render as "name …"."""
    out = logpaths.truncate_tab_label("a" * 28 + "  tail")

    assert out == "a" * 28 + "…"


def test_the_label_cap_is_tighter_than_the_title_cap():
    """sanitize_tab_title bounds one untrusted title; this bounds the whole label."""
    assert logpaths.TAB_LABEL_MAX < logpaths.TAB_TITLE_MAX


# -- the edges of each rule (#337) ---------------------------------------------


def test_sanitize_log_name_keeps_letters_at_its_ends():
    """Only spaces, dots and underscores go from the ends."""
    assert logpaths.sanitize_log_name("X server X") == "X server X"


def test_sanitize_log_name_drops_a_dot_the_length_cap_leaves_at_its_end():
    """Trailing dots break on Windows, wherever the cut falls."""
    assert logpaths.sanitize_log_name("a" * 78 + "X.tail") == "a" * 78 + "X"


def test_sanitize_tab_title_shows_a_title_of_exactly_the_cap_whole():
    title = "y" * logpaths.TAB_TITLE_MAX

    assert logpaths.sanitize_tab_title(title) == title


def test_sanitize_tab_title_leaves_no_space_before_the_ellipsis():
    """The cut falls just after the third word here."""
    title = " ".join(["twelve-chars"] * 5)

    assert logpaths.sanitize_tab_title(title) == "twelve-chars twelve-chars twelve-chars…"


def test_next_session_stem_numbers_no_more_than_999_sessions_a_day(tmp_path, monkeypatch):
    """The name holds three digits, so a thousandth session shares the 999th's files."""
    monkeypatch.setattr(logpaths.Path, "exists", lambda self: "-1000" not in self.name)

    assert logpaths.next_session_stem(tmp_path / "busy-20260823", ".raw") == (
        f"{tmp_path / 'busy-20260823'}-999"
    )


def test_next_session_stem_moves_on_when_its_claim_will_not_be_backed_out_of(tmp_path, monkeypatch):
    """As in the test above, another instance took the number through the .log. This
    claim is gone already, say, and the next number is still taken."""
    prefix = tmp_path / "session-20260925"
    theirs = tmp_path / "session-20260925-001.log"
    theirs.write_text("another instance's session\n")
    real_exists = logpaths.Path.exists
    looked = set()

    def exists(self):
        if self == theirs and self not in looked:
            looked.add(self)
            return False
        return real_exists(self)

    def gone(self, *args, **kwargs):
        raise FileNotFoundError(2, "No such file or directory", str(self))

    monkeypatch.setattr(logpaths.Path, "exists", exists)
    monkeypatch.setattr(logpaths.Path, "unlink", gone)

    assert logpaths.next_session_stem(prefix, ".raw") == f"{prefix}-002"


def test_session_stem_for_dates_the_session_in_eight_digits(tmp_path):
    """<user>-<YYYYMMDD>-<NNN>, by the day it starts, either side of a midnight."""
    terminal = types.SimpleNamespace(host=LogHost(name="web-01", user="root"))
    days = {f"{datetime.date.today():%Y%m%d}"}

    stem = logpaths.session_stem_for(terminal, tmp_path, ".log")

    days.add(f"{datetime.date.today():%Y%m%d}")
    assert Path(stem).name in {f"root-{day}-001" for day in days}


@pytest.mark.parametrize(
    ("host", "expected"),
    [
        (None, "session"),
        (types.SimpleNamespace(name="web-01"), "web-01"),
        (types.SimpleNamespace(name="web-01", host="10.0.0.5"), "web-01 (10.0.0.5)"),
    ],
)
def test_describe_log_session_reads_what_a_host_lacks_as_empty(host, expected):
    """A terminal with no host, or a host holding only some of its attributes."""
    assert logpaths.describe_log_session(host) == expected

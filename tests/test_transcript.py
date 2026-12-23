"""Rebuilding a readable transcript from a raw recording (#70).

The numbers quoted here were measured by replaying real recordings -- made through
`relay.py` itself -- through a hidden `Vte.Terminal`. They are what the heuristics in
`utils/transcript.py` were tuned against, so they are worth keeping honest.
"""

from __future__ import annotations

import inspect
import json
import os
import random
import re
import subprocess
import sys
import types
from collections import Counter
from itertools import pairwise
from pathlib import Path
from typing import Any, NoReturn

import pytest

from gnome_connection_manager.utils.transcript import (
    FRAME_GAP,
    SWITCHES,
    AltScreenScanner,
    ScreenTracker,
    Transcript,
    coalesce,
    read_writes,
    screen_replaced,
    scroll_shift,
    split_at_erases,
    unreprinted,
)
from tests.test_connections import glib_complaints

# -- restoring the writes a recording was made with ---------------------------


def write_recording(tmp_path, writes, timing=True):
    raw = tmp_path / "s.raw"
    raw.write_bytes(b"".join(chunk for _, chunk in writes))
    sidecar = tmp_path / "s.timing"
    if timing:
        sidecar.write_text("".join(f"{delay:.6f} {len(chunk)}\n" for delay, chunk in writes))
    return str(raw), str(sidecar)


def test_read_writes_restores_the_original_chunks(tmp_path):
    """The boundaries are what separate one frame from the next."""
    writes = [(0.0, b"frame one"), (0.05, b"frame two"), (0.05, b"frame three")]

    assert read_writes(*write_recording(tmp_path, writes)) == writes


def test_read_writes_without_timing_gives_one_undelimited_chunk(tmp_path):
    """A pre-#75 recording has no sidecar, and its boundaries are not recoverable."""
    raw, sidecar = write_recording(tmp_path, [(0.0, b"ab"), (0.1, b"cd")], timing=False)

    assert read_writes(raw, sidecar) == [(0.0, b"abcd")]


def test_read_writes_keeps_bytes_a_truncated_sidecar_never_accounted_for(tmp_path):
    """A cut-short timing file should cost boundaries, not content."""
    raw, sidecar = write_recording(tmp_path, [(0.0, b"aa"), (0.1, b"bbbb")])
    (tmp_path / "s.timing").write_text("0.000000 2\n")

    assert read_writes(raw, sidecar) == [(0.0, b"aa"), (0.0, b"bbbb")]


# -- a frame is a burst of writes, not one write ------------------------------


def test_coalesce_merges_a_burst_into_the_frame_it_drew():
    """Sampling per write catches screens half drawn; the pause is the frame boundary."""
    writes = [(0.0, b"top"), (0.0001, b"body"), (0.05, b"next"), (0.0002, b"more")]

    assert coalesce(writes) == [b"topbody", b"nextmore"]


def test_coalesce_keeps_writes_the_application_paused_between():
    writes = [(0.0, b"one"), (0.05, b"two"), (0.05, b"three")]

    assert coalesce(writes) == [b"one", b"two", b"three"]


# -- which screen the stream is on --------------------------------------------


def test_scanner_starts_each_run_with_the_sequence_that_switched_to_it():
    """Leaving the alternate screen destroys it, so the switch must not be fed early.

    The last frame has to be taken in the gap between two runs, while the terminal
    still holds the outgoing screen. Measured, taking it after feeding the switch lost
    the final 10 of 20 content lines.
    """
    scanner = AltScreenScanner()

    runs = scanner.split(b"shell\x1b[?1049hALT\x1b[?1049lback")

    assert runs == [
        (b"shell", False),
        (b"\x1b[?1049hALT", True),
        (b"\x1b[?1049lback", False),
    ]


def test_scanner_sees_a_switch_split_across_two_writes():
    """A sequence straddling a write boundary is still a switch."""
    scanner = AltScreenScanner()

    first = scanner.split(b"before\x1b[?10")
    second = scanner.split(b"49hafter")

    assert first == [(b"before", False)]
    assert second == [(b"\x1b[?1049hafter", True)]
    assert scanner.alternate is True


def test_scanner_holds_nothing_back_that_cannot_become_a_switch():
    scanner = AltScreenScanner()

    assert scanner.split(b"plain output\n") == [(b"plain output\n", False)]
    assert scanner.close() == []


@pytest.mark.parametrize("sequence", [b"\x1b[?1049h", b"\x1b[?1047h", b"\x1b[?47h"])
def test_scanner_knows_the_older_switch_sequences_too(sequence):
    """Pagers and vim still send `?47`/`?1047`."""
    scanner = AltScreenScanner()

    scanner.split(b"x" + sequence + b"y")

    assert scanner.alternate is True


def test_scanner_ignores_a_switch_to_the_screen_it_is_already_on():
    scanner = AltScreenScanner()

    runs = scanner.split(b"a\x1b[?1049hb\x1b[?1049hc")

    assert runs == [(b"a", False), (b"\x1b[?1049hb\x1b[?1049hc", True)]


# -- the heuristic: what a new frame actually added ---------------------------

HEADER = "== VIEWER =="


def viewer(first, status):
    """A frame shaped like a real full-screen application: fixed title, live status."""
    body = [f"content line {n:02d}" for n in range(first, first + 4)]
    return [HEADER, *body, status]


def test_scroll_shift_finds_the_band_that_moved_not_the_whole_screen():
    """A title stays put and a status line changes; only the middle scrolls.

    Taking the whole screen instead emits the title once per frame -- the header is
    what a whole-screen shift reports as having scrolled away, rather than the content
    line that actually did.
    """
    before = viewer(1, "tick 000")
    after = viewer(2, "tick 001")

    assert scroll_shift(before, after) == (1, 1)


def test_scroll_shift_reports_nothing_when_only_a_status_line_changed():
    """A clock differing between frames is not new content."""
    before = viewer(1, "tick 000")
    after = viewer(1, "tick 001")

    assert scroll_shift(before, after) is None


def test_scroll_shift_handles_more_than_one_line_at_a_time():
    """Two frames can land in one write, so the shift is not always one row."""
    assert scroll_shift(viewer(1, "a"), viewer(3, "b")) == (2, 1)


def test_scroll_shift_will_not_invent_a_scroll_from_one_matching_line():
    """One line matching by chance is not a shift, and acting on it emits fiction.

    Here nothing scrolled -- the screen was replaced -- but `match` happens to land two
    rows up. Taking that as evidence reports a two-line scroll and emits `p` and `q`,
    which were never scrolled past, and prevents the page-turn rule that would have
    recovered the screen properly.
    """
    before = ["p", "q", "match", "r"]
    after = ["match", "s", "t", "u"]

    assert scroll_shift(before, after) is None
    assert scroll_shift(before, after, min_band=1) == (2, 0), "without the guard, fiction"


def test_scroll_shift_will_not_take_blank_rows_as_evidence():
    """Blank rows match at every shift, so a near-empty screen must not look scrolled."""
    before = ["only line", "", "", ""]
    after = ["", "", "", ""]

    assert scroll_shift(before, after) is None


def test_scroll_shift_ignores_a_frame_that_is_still_being_drawn():
    """A half-drawn frame is a prefix of the one that completes it, not a scroll."""
    complete = viewer(1, "tick 000")
    partial = complete[:-1] + [""]

    assert scroll_shift(partial, complete) is None


# -- the page turn, where emitting nothing costs real content -----------------


def test_screen_replaced_recognises_a_pager_turning_a_page():
    """Measured against `less`: overlap 0.00 and 0.08 on the two page turns."""
    before = [f"pager line {n:02d}" for n in range(1, 9)]
    after = [f"pager line {n:02d}" for n in range(20, 28)]

    assert screen_replaced(before, after) is True


def test_screen_replaced_is_false_for_a_frame_completing():
    """Measured overlap 1.00 -- a half-drawn frame is a subset, never a new screen."""
    complete = [f"line {n}" for n in range(1, 9)]
    partial = complete[:5] + ["", "", ""]

    assert screen_replaced(partial, complete) is False


def test_screen_replaced_is_false_while_a_screen_is_being_torn_down():
    """Leaving the alternate screen blanks it; that is not a page of content."""
    assert screen_replaced([f"line {n}" for n in range(6)], ["", "", ""]) is False


def test_screen_replaced_needs_real_text_on_both_sides():
    """Two lines changing is a redraw, not a screenful being replaced."""
    assert screen_replaced(["a", "b"], ["c", "d"]) is False


# -- the tracker, end to end --------------------------------------------------


def test_tracker_emits_only_what_scrolled_out_of_the_band():
    tracker = ScreenTracker()

    tracker.feed(viewer(1, "tick 000"))
    scrolled = tracker.feed(viewer(2, "tick 001"))

    assert scrolled == ["content line 01"]


def test_tracker_emits_nothing_for_a_frame_that_only_ticked():
    tracker = ScreenTracker()

    tracker.feed(viewer(1, "tick 000"))

    assert tracker.feed(viewer(1, "tick 001")) == []


def test_tracker_emits_the_outgoing_page_when_a_screen_is_replaced():
    tracker = ScreenTracker()
    first = [f"pager line {n:02d}" for n in range(1, 9)]

    tracker.feed(first)
    turned = tracker.feed([f"pager line {n:02d}" for n in range(20, 28)])

    assert turned == first


def test_tracker_flush_closes_the_record_with_what_is_still_displayed():
    """A screen that never scrolled has been transcribed by nothing else."""
    tracker = ScreenTracker()
    tracker.feed([HEADER, "content line 01", "", ""])

    assert tracker.flush() == [HEADER, "content line 01"]


def test_a_viewer_scrolling_past_gives_each_line_once_in_order():
    """The measured shape of the whole feature: 20 content lines, once each, in order.

    The spike this issue opened with emitted 96 lines for 20 lines of content.
    """
    tracker, out = ScreenTracker(), []
    for first in range(1, 18):
        out += tracker.feed(viewer(first, f"tick {first:03d}"))
    out += tracker.flush()

    content = [line for line in out if line.startswith("content line")]
    assert content == [f"content line {n:02d}" for n in range(1, 21)]


# -- a frame with no text, which is not a page (#363) -------------------------


def test_tracker_passes_over_a_frame_with_no_text():
    """A program can blank its page before it leaves the alternate screen, as xterm-r6's
    rmcup does. Taken for the last frame, the blank lost the page."""
    tracker = ScreenTracker()
    page = [f"pager line {n:02d}" for n in range(1, 9)]
    tracker.feed(page)

    assert tracker.feed(["", "  ", ""]) == []
    assert tracker.flush() == page


def test_tracker_compares_a_page_after_a_blank_with_the_page_before_it():
    """Neither side of a blank holds the text a page turned needs, so compared with the
    blank, the page before it was never emitted."""
    tracker = ScreenTracker()
    first = [f"pager line {n:02d}" for n in range(1, 9)]
    tracker.feed(first)
    tracker.feed([""] * 8)

    assert tracker.feed([f"pager line {n:02d}" for n in range(20, 28)]) == first


def test_tracker_gives_a_page_drawn_again_after_a_blank_once():
    tracker, out = ScreenTracker(), []
    page = [f"pager line {n:02d}" for n in range(1, 9)]
    for frame in (page, [""] * 8, page):
        out += tracker.feed(frame)
    out += tracker.flush()

    assert out == page


def test_a_viewer_blanked_once_it_has_scrolled_gives_each_line_once_in_order():
    tracker, out = ScreenTracker(), []
    for first in range(1, 18):
        out += tracker.feed(viewer(first, f"tick {first:03d}"))
    out += tracker.feed([""] * 6)
    out += tracker.flush()

    content = [line for line in out if line.startswith("content line")]
    assert content == [f"content line {n:02d}" for n in range(1, 21)]


def test_tracker_ends_with_a_last_frame_that_has_any_text():
    """Only a frame with no text at all is passed over, not one with a line on it."""
    tracker = ScreenTracker()
    tracker.feed([f"pager line {n:02d}" for n in range(1, 9)])
    tracker.feed(["bye", "", ""])

    assert tracker.flush() == ["bye"]


# -- assembling the result ----------------------------------------------------


def test_transcript_collapses_the_blank_rows_a_screen_grid_brings():
    out = Transcript()

    out.extend(["alpha", "", "", ""])
    out.extend(["", "", "beta"])

    assert out.lines == ["alpha", "", "beta"]


def test_transcript_drops_the_blank_rows_at_both_ends():
    out = Transcript()

    out.extend(["", "", "only line", "", ""])

    assert out.lines == ["only line"]


def test_transcript_text_ends_with_a_newline():
    out = Transcript()
    out.extend(["a", "b"])

    assert out.text() == "a\nb\n"


def test_transcript_of_nothing_is_empty_not_a_bare_newline():
    assert Transcript().text() == ""


# -- the edges of each decision (#337) ----------------------------------------


def test_read_writes_passes_over_entries_that_account_for_no_bytes(tmp_path):
    """A count of nothing, or one past the end of the recording, cuts nothing. The
    entries after it, a one-byte write among them, still cut where they say."""
    raw = tmp_path / "s.raw"
    raw.write_bytes(b"abcdef")
    sidecar = tmp_path / "s.timing"
    sidecar.write_text("0.5 2\n0.1 0\n0.2 1\n0.3 3\n0.4 4\n")

    assert read_writes(str(raw), str(sidecar)) == [(0.5, b"ab"), (0.2, b"c"), (0.3, b"def")]


def test_read_writes_skips_a_garbled_line_of_the_sidecar(tmp_path):
    """One that is no `delay count` pair, in bytes no UTF-8 holds, costs that line alone."""
    raw = tmp_path / "s.raw"
    raw.write_bytes(b"abcd")
    sidecar = tmp_path / "s.timing"
    sidecar.write_bytes(b"0.1 2\n\xff\xfe\n0.2 2\n")

    assert read_writes(str(raw), str(sidecar)) == [(0.1, b"ab"), (0.2, b"cd")]


def test_coalesce_starts_a_frame_at_a_pause_of_exactly_the_gap():
    """Under the gap is the same frame, and the gap itself is not under it."""
    assert coalesce([(0.0, b"one"), (0.05, b"two")], gap=0.05) == [b"one", b"two"]


def test_scanner_cuts_a_chunk_that_leaves_the_alternate_screen_and_comes_back():
    """As a shell escape from vim does, with output before each switch."""
    scanner = AltScreenScanner()
    scanner.split(b"\x1b[?1049h")

    runs = scanner.split(b"vim screen\x1b[?1049lshell output\x1b[?1049hvim again")

    assert runs == [
        (b"vim screen", True),
        (b"\x1b[?1049lshell output", False),
        (b"\x1b[?1049hvim again", True),
    ]


def test_scanner_passes_over_a_switch_to_its_own_screen_and_sees_the_next():
    scanner = AltScreenScanner()

    runs = scanner.split(b"a\x1b[?1049lb\x1b[?1049hc")

    assert runs == [(b"a\x1b[?1049lb", False), (b"\x1b[?1049hc", True)]


@pytest.mark.parametrize(
    ("sequence", "cut"),
    [
        (sequence, cut)
        for sequence in (b"\x1b[?1049h", b"\x1b[?47h")
        for cut in range(1, len(sequence))
    ],
)
def test_scanner_sees_a_switch_split_after_any_of_its_bytes(sequence, cut):
    """A part of `?47`'s too, which is held though the whole one is not (#340)."""
    scanner = AltScreenScanner()

    first = scanner.split(b"before" + sequence[:cut])
    second = scanner.split(sequence[cut:] + b"after")

    assert first == [(b"before", False)]
    assert second == [(sequence + b"after", True)]


@pytest.mark.parametrize(
    "sequence",
    [b"\x1b[?1049h", b"\x1b[?1047h", b"\x1b[?47h", b"\x1b[?1049l", b"\x1b[?1047l", b"\x1b[?47l"],
)
def test_scanner_holds_back_no_switch_that_ends_a_chunk_whole(sequence):
    """Only a part of one, which the next chunk could finish. A whole `?47` one is as
    short as a part of `?1049`'s, and it used to be held until the next chunk (#340)."""
    leaving = sequence.endswith(b"l")
    scanner = AltScreenScanner()
    if leaving:
        scanner.split(b"\x1b[?1049h")

    assert scanner.split(b"text" + sequence) == [(b"text", leaving), (sequence, not leaving)]
    assert scanner.close() == []


def test_scanner_close_hands_back_what_it_held_once():
    scanner = AltScreenScanner()
    scanner.split(b"x\x1b[?10")

    assert scanner.close() == [(b"\x1b[?10", False)]
    assert scanner.close() == []


def test_scroll_shift_is_no_scroll_for_a_frame_that_changed_only_its_clock():
    """Though its rows repeat, so that a shift of two matches two of them as well."""
    before = ["a", "b", "a", "b", "clock 1"]
    after = ["a", "b", "a", "b", "clock 2"]

    assert scroll_shift(before, after) is None


def test_scroll_shift_will_not_take_blank_rows_matching_at_a_shift_as_evidence():
    """At a shift of one here only blank rows match, and they match at every shift."""
    assert scroll_shift(["x", "", "", "y"], ["", "", "z", "w"]) is None


def test_scroll_shift_takes_the_smaller_of_two_shifts_that_match_as_well():
    """It emits fewer lines, and over-emitting is what makes a transcript useless."""
    before = ["a", "b", "c", "a", "b", "c"]
    after = ["b", "c", "X", "b", "c", "Y"]

    assert scroll_shift(before, after) == (1, 0)


@pytest.mark.parametrize(
    ("before", "after", "found"),
    [
        # Two runs of two text rows each: the first.
        (
            ["p0", "p1", "p2", "q0", "q1", "q2"],
            ["p1", "p2", "zz", "q1", "q2", "ww"],
            (1, 0),
        ),
        # As many text rows, and a blank one between them: the longer.
        (
            ["p0", "p1", "p2", "q0", "q1", "", "q2", "r"],
            ["p1", "p2", "zz", "q1", "", "q2", "ww", "vv"],
            (1, 3),
        ),
        # Three text rows against one and three blank rows: the one with more text.
        (
            ["p0", "p1", "p2", "p3", "q0", "q1", "", "", "", "r"],
            ["p1", "p2", "p3", "zz", "q1", "", "", "", "ww", "vv"],
            (1, 0),
        ),
    ],
)
def test_scroll_shift_trusts_the_run_with_most_text_then_most_rows_then_the_first(
    before, after, found
):
    assert scroll_shift(before, after) == found


def test_screen_replaced_counts_three_lines_on_each_side_as_a_screen():
    """Two are a redraw (above); three are the fewest that make a page."""
    assert screen_replaced(["a", "b", "c"], ["d", "e", "f"]) is True


def test_screen_replaced_lets_a_quarter_of_the_lines_stay():
    assert screen_replaced(["a", "b", "c", "kept"], ["d", "e", "f", "kept"]) is True


@pytest.mark.parametrize(
    ("tracker", "scrolled"), [(ScreenTracker(), ["l1"]), (ScreenTracker(3), [])]
)
def test_the_trackers_least_band_reaches_the_search_for_a_shift(tracker, scrolled):
    """Two text rows are band enough by default, and not when it asks for three."""
    tracker.feed(["l1", "l2", "l3", "status 1"])

    assert tracker.feed(["l2", "l3", "l4", "status 2"]) == scrolled


def test_the_tracker_keeps_an_indented_line_as_it_was_drawn():
    """Its indent, not the blanks a screen row ends with."""
    tracker = ScreenTracker()
    tracker.feed(["    indented   ", "l2", "l3", "status 1"])

    assert tracker.feed(["l2", "l3", "l4", "status 2"]) == ["    indented"]


def test_a_transcript_keeps_an_indented_line_as_it_was_drawn():
    out = Transcript()

    out.extend(["    code();   "])

    assert out.lines == ["    code();"]


# -- what clear and reset erase (#362) ------------------------------------------


def test_an_erase_of_the_scrollback_starts_a_piece_of_its_own():
    """ED 3, as `clear` sends it after going home and clearing the screen, and RIS, as
    `reset` sends it."""
    assert split_at_erases(b"one\r\n\x1b[H\x1b[2J\x1b[3Jtwo\r\n\x1bcthree") == [
        b"one\r\n\x1b[H\x1b[2J",
        b"\x1b[3Jtwo\r\n",
        b"\x1bcthree",
    ]


def test_splitting_at_erases_leaves_no_piece_empty():
    assert split_at_erases(b"\x1b[3J\x1b[3Jx") == [b"\x1b[3J", b"\x1b[3Jx"]
    assert split_at_erases(b"") == []


def test_splitting_at_erases_passes_over_sequences_only_like_one():
    """A cursor position, ED 2, an ED with another number, and the `\\e[c` that asks
    the terminal what it is."""
    data = b"\x1b[3;1H\x1b[2J\x1b[13J\x1b[c"

    assert split_at_erases(data) == [data]


def wordy(first, last, per_line=5):
    """The words w000 and on, from `first` to before `last`, as lines of `per_line`."""
    words = [f"w{n:03d}" for n in range(first, last)]
    return [" ".join(words[at : at + per_line]) for at in range(0, len(words), per_line)]


def boxed(lines, width):
    """`lines` in a box `width` wide between its sides."""
    return [
        "╭" + "─" * width + "╮",
        *(f"│ {line:<{width - 2}} │" for line in lines),
        "╰" + "─" * width + "╯",
    ]


def test_what_an_erase_took_is_kept_when_nothing_follows():
    assert unreprinted(wordy(0, 30), []) == wordy(0, 30)


class Unread(list[str]):
    """Lines that fail a test when anything reads them."""

    def __iter__(self) -> NoReturn:
        raise AssertionError("the lines were read")

    def __len__(self) -> NoReturn:
        raise AssertionError("the lines were counted")


@pytest.mark.parametrize("following", [[], ["$ one"], wordy(0, 30), boxed(wordy(0, 30), 40)])
def test_nothing_erased_leaves_nothing_to_keep_whatever_follows(following: list[str]) -> None:
    assert unreprinted([], following) == []


def test_what_follows_is_not_read_when_nothing_was_erased() -> None:
    """A read of the scrollback that follows no erase is most of them, and finding the
    words of all that follows cost about half a second of a recording of 30 MB (#613)."""
    assert unreprinted([], Unread(wordy(0, 30))) == []


def test_a_redraw_begins_with_twenty_words_of_what_was_erased():
    """Fewer could be any short output printed again."""
    erased = wordy(0, 30)

    assert unreprinted(erased, wordy(0, 19)) == erased
    assert unreprinted(erased, wordy(0, 20)) == wordy(20, 30)


def test_output_that_begins_with_something_else_is_no_redraw():
    """Even when its first word is one that was erased."""
    erased = wordy(0, 30)

    assert unreprinted(erased, ["w000 and then new output", *erased]) == erased


def test_a_word_is_printed_again_only_in_a_run_of_five():
    """Four words in a row could come from any sentence."""
    erased = [*wordy(0, 20), "a b c d e"]

    assert unreprinted(erased, [*wordy(0, 20), "x a b c d"]) == ["a b c d e"]
    assert unreprinted(erased, [*wordy(0, 20), "x a b c d e"]) == []


def test_a_redraw_at_another_width_is_the_same_words():
    """Wrapped elsewhere, in a box of another size: measured, Gemini CLI clears and
    prints its screen again when its terminal is resized."""
    assert unreprinted(boxed(wordy(0, 30, 6), 40), boxed(wordy(0, 30, 4), 30)) == []


def test_what_was_printed_before_a_redraw_is_kept():
    """The redraw here is the last twenty words erased."""
    erased = ["$ cd project", "$ tool", *wordy(0, 20)]

    assert unreprinted(erased, wordy(0, 20)) == ["$ cd project", "$ tool"]


def test_what_came_before_a_redraw_is_kept_even_where_the_redraw_prints_it():
    erased = ["$ echo a b c d e", "a b c d e", *wordy(0, 20)]

    assert unreprinted(erased, [*wordy(0, 20), "a b c d e"]) == erased[:2]


def test_the_line_a_redraw_begins_in_is_kept_with_the_border_below_it():
    """Kept for what is on it before the redraw begins, and the border with it."""
    erased = ["x w000 w001 w002 w003 w004", "────", *wordy(5, 30)]

    assert unreprinted(erased, wordy(0, 30)) == erased[:2]


def test_what_a_redraw_leaves_out_is_kept():
    """Measured, a later redraw of Gemini CLI's trust dialog hid three of its lines."""
    erased = [*wordy(0, 20), *wordy(100, 115)]
    shown = [*wordy(0, 20), *wordy(100, 105), *wordy(110, 115)]

    assert unreprinted(erased, shown) == wordy(105, 110)


def test_a_redraw_is_found_however_many_copies_each_side_holds():
    """Measured, Gemini CLI printed its screen twice after some of its clears, once at
    each width, and its dialog once, below the second. Matched in one stretch from where
    it begins, a redraw stopped where the copies parted, and the rest stayed."""
    screen, dialog = wordy(0, 25), wordy(100, 115)

    assert unreprinted([*screen, *dialog], [*screen, *screen, *dialog]) == []
    assert unreprinted([*screen, *screen, *dialog], [*screen, *dialog]) == []


def test_lines_without_words_go_with_the_screen_they_are_drawn_around():
    """A logo drawn in blocks above it, and a border below it."""
    logo = ["▝▜▄ ▗█▀", ""]
    erased = ["$ tool", *logo, *wordy(0, 30), "╰──╯"]

    assert unreprinted(erased, [*logo, *wordy(0, 30)]) == ["$ tool"]


def test_a_box_that_is_kept_keeps_its_borders():
    """Its top border follows a line that goes, and stays with the box."""
    box = boxed(["kept words"], 20)

    assert unreprinted([*wordy(0, 20), "", *box], wordy(0, 20)) == ["", *box]


def test_what_came_between_output_and_the_same_output_again_is_kept():
    """Output printed again after `clear` cannot be told from a redraw, and its first
    copy goes. What came between the two copies does not."""
    notes = wordy(0, 20)
    erased = ["$ cat notes", *notes, "$ make", "make: nothing to do", "$ clear"]

    assert unreprinted(erased, ["$ cat notes", *notes, "$"]) == erased[-3:]


# -- the replayer, and how the application reaches a recording ----------------


def test_the_replayer_keeps_alternate_screen_frames_apart(tmp_path, app_module):
    """Alternate-screen frames must go in one at a time; primary ones need not.

    Feeding alternate-screen frames together makes VTE coalesce them and lose the ones
    in between. The primary screen has scrollback, so its runs merge into one feed --
    measured lossless at 30 of 30 lines, and it is what keeps a session with no
    full-screen application from paying VTE's per-frame tick for nothing.
    """
    writes = [
        (0.0, b"shell one\r\n"),
        (0.05, b"shell two\r\n"),
        (0.05, b"\x1b[?1049hframe A"),
        (0.05, b"frame B"),
        (0.05, b"frame C"),
        (0.05, b"\x1b[?1049lback"),
    ]
    raw, timing = write_recording(tmp_path, writes)

    runs = app_module.TranscriptReplayer._plan(raw, timing)

    screens = [alternate for _, alternate in runs]
    assert screens == [False, True, True, True, False]
    assert runs[0][0] == b"shell one\r\nshell two\r\n", "primary runs merge into one feed"
    assert runs[1][0].startswith(b"\x1b[?1049h")
    assert runs[4][0].startswith(b"\x1b[?1049l")


@pytest.mark.parametrize(
    ("on", "off"),
    [
        (b"\x1b[?1049h", b"\x1b[?1049l"),
        (b"\x1b[?1047h", b"\x1b[?1047l"),
        (b"\x1b[?47h", b"\x1b[?47l"),
    ],
)
def test_the_replayer_feeds_a_switch_that_ends_a_frame_with_the_next(tmp_path, app_module, on, off):
    """Not on its own, to be sampled before anything is drawn.

    The screen then shows what it held before, and VTE does not clear it for `?47h`.
    Measured, an earlier session's last page was there, and the tracker took it for a
    page turned and transcribed it again (#340).
    """
    writes = [
        (0.0, b"$ less\r\n" + on),
        (0.05, b"page 1"),
        (0.05, b"page 2" + off),
        (0.05, b"$ "),
    ]
    raw, timing = write_recording(tmp_path, writes)

    runs = app_module.TranscriptReplayer._plan(raw, timing)

    assert runs == [
        (b"$ less\r\n", False),
        (on + b"page 1", True),
        (b"page 2", True),
        (off + b"$ ", False),
    ]


def test_the_replayer_joins_a_lone_switch_only_to_an_alternate_run_after_it(tmp_path, app_module):
    """A primary run after it stays apart, and so does an alternate run after a primary
    one that is only a switch: either way, the two are on different screens."""
    writes = [(0.0, b"\x1b[?47l"), (0.05, b"\x1b[?47h"), (0.05, b"\x1b[?47l$ ")]
    raw, timing = write_recording(tmp_path, writes)

    runs = app_module.TranscriptReplayer._plan(raw, timing)

    assert runs == [(b"\x1b[?47l", False), (b"\x1b[?47h", True), (b"\x1b[?47l$ ", False)]


def test_the_replayer_cuts_a_primary_run_before_each_erase(tmp_path, app_module):
    """So that what each drops is read before it goes in (#362). Not an alternate-screen
    frame: that screen has no scrollback to drop."""
    writes = [
        (0.0, b"one\r\n" + CLEAR + b"two\r\n"),
        (0.05, b"\x1b[?1049hx\x1b[3Jy"),
        (0.05, b"\x1b[?1049l\x1bcz"),
    ]
    raw, timing = write_recording(tmp_path, writes)

    runs = app_module.TranscriptReplayer._plan(raw, timing)

    assert runs == [
        (b"one\r\n\x1b[H\x1b[2J", False),
        (b"\x1b[3Jtwo\r\n", False),
        (b"\x1b[?1049hx\x1b[3Jy", True),
        (b"\x1b[?1049l", False),
        (b"\x1bcz", False),
    ]


# -- a long recording is prepared in time that grows with its size (#613) --------------
#
# `coalesce` and `TranscriptReplayer._plan` added each write, and each run, to the bytes they
# had gathered, and each such addition copies all of them. They now gather the pieces and
# join them once, so these tests hold two things: that every recording is planned as it was,
# against the code as it was, and that what is copied by adding stays within what the
# recording holds. Neither asserts a time, which would only be flaky.


def old_coalesce(writes: list[tuple[float, bytes]], gap: float = FRAME_GAP) -> list[bytes]:
    """`coalesce` as it was before #613, which added each write to the frame so far."""
    frames: list[bytes] = []
    for delay, chunk in writes:
        if frames and delay < gap:
            frames[-1] += chunk
        else:
            frames.append(chunk)
    return frames


# What the scanner below reads as globals of its module, copied with it so that it is the code as it
# was and not a rewrite of it: its sequences, each with the screen it selects, and the longest.
_MARKERS = (
    (b"\x1b[?1049h", True),
    (b"\x1b[?1047h", True),
    (b"\x1b[?47h", True),
    (b"\x1b[?1049l", False),
    (b"\x1b[?1047l", False),
    (b"\x1b[?47l", False),
)
_LONGEST = max(len(sequence) for sequence, _ in _MARKERS)


class OldAltScreenScanner:
    """`AltScreenScanner` as it was before #647, copied whole: `split` looked for each of the six
    switches again from the same place after every one it found, so that the time it took
    grew with the size of its chunk times the number of switches in it.

    Cuts a stream into runs that stay on one screen, tagged with which screen.

    The switch has to be seen *before* it is fed to the terminal. Leaving the
    alternate screen destroys everything on it, so a replayer that feeds the whole
    chunk and then looks has already lost the last frame -- measured, that dropped the
    final 10 of 20 content lines. Each switch sequence therefore begins the run it
    switches into, which leaves the caller a moment, between two runs, when the
    terminal still holds the outgoing screen.

    Reading this from the bytes rather than from VTE is deliberate: it is exact, and
    VTE offers no signal for it.
    """

    def __init__(self) -> None:
        self.alternate = False
        self._pending = b""

    def split(self, chunk: bytes) -> list[tuple[bytes, bool]]:
        """Cut `chunk` into `(bytes, alternate)` runs, each on a single screen.

        A switch sequence straddling two writes is still caught: a trailing partial
        one is held back and reconsidered with the next chunk.
        """
        window = self._pending + chunk
        self._pending = b""
        runs: list[tuple[bytes, bool]] = []
        start = search = 0
        while True:
            found: tuple[int, int, bool] | None = None
            for sequence, screen in _MARKERS:
                at = window.find(sequence, search)
                if at != -1 and (found is None or at < found[0]):
                    found = (at, len(sequence), screen)
            if found is None:
                break
            at, length, screen = found
            search = at + length
            if screen == self.alternate:
                continue  # already there; not a switch
            runs.append((window[start:at], self.alternate))
            self.alternate = screen
            start = at
        rest = window[start:]
        held = self._partial_marker(rest)
        if held:
            self._pending = rest[len(rest) - held :]
            rest = rest[: len(rest) - held]
        runs.append((rest, self.alternate))
        return [(data, screen) for data, screen in runs if data]

    def close(self) -> list[tuple[bytes, bool]]:
        """Any held-back bytes, once there is nothing left to disambiguate them."""
        pending, self._pending = self._pending, b""
        return [(pending, self.alternate)] if pending else []

    @staticmethod
    def _partial_marker(data: bytes) -> int:
        """How many trailing bytes could still turn into a switch sequence.

        Only a tail shorter than a switch it starts. One as long is that switch, whole,
        and belongs to this chunk's runs: a whole `?47` one, as short as a part of
        `?1049`'s, used to be held back for the next chunk (#340).
        """
        for length in range(min(_LONGEST, len(data)), 0, -1):
            tail = data[len(data) - length :]
            if any(
                sequence.startswith(tail) and length < len(sequence) for sequence, _ in _MARKERS
            ):
                return length
        return 0


def old_plan(raw_path: str, timing_path: str) -> list[tuple[bytes, bool]]:
    """`TranscriptReplayer._plan` as it was before #613, which added each primary run to the
    one before it, and before #647, which made the scanner search a chunk once."""
    scanner = OldAltScreenScanner()
    runs: list[tuple[bytes, bool]] = []
    for frame in old_coalesce(read_writes(raw_path, timing_path)):
        runs += scanner.split(frame)
    runs += scanner.close()
    merged: list[tuple[bytes, bool]] = []
    for data, alternate in runs:
        if merged and not alternate and not merged[-1][1]:
            merged[-1] = (merged[-1][0] + data, False)
        elif merged and alternate and merged[-1][1] and merged[-1][0] in SWITCHES:
            merged[-1] = (merged[-1][0] + data, True)
        else:
            merged.append((data, alternate))
    return [
        (piece, alternate)
        for data, alternate in merged
        for piece in ([data] if alternate else split_at_erases(data))
    ]


# The recordings below are random but seeded, and not a Hypothesis property test: Hypothesis
# is a development dependency that no test of GCM's imports, `--strict-markers` is on with no
# `property` marker registered, and there is no settings profile, so a property test would
# first need all that, which is no part of #613. A failure names its seed.
SEEDS = range(300)
SWITCH_WRITES = [
    b"\x1b[?1049h",
    b"\x1b[?1049l",
    b"\x1b[?1047h",
    b"\x1b[?1047l",
    b"\x1b[?47h",
    b"\x1b[?47l",
]
# What a write is made of: a switch, text, an erase, or part of a switch or an erase, which a
# write ends with and the next, a frame later or the same one, begins with the rest of.
FRAGMENTS = [
    *SWITCH_WRITES,
    b"text ",
    b"more text\r\n",
    b"\r\n",
    b"\x1b[3J",
    b"\x1bc",
    b"\x1b[H\x1b[2J",
    b"\x1b",
    b"\x1b[?10",
    b"49h",
    b"\x1b[?4",
    b"7l",
    b"\x1b[3",
    b"J",
]
# Well under the gap between frames, just under it, at it, and over it. The sidecar keeps six
# decimals, which these are, so what is read back is what was written.
DELAYS = [0.0, 0.0001, 0.007999, 0.008, 0.05, 0.05]


def random_writes(seed: int) -> list[tuple[float, bytes]]:
    """A recording of up to 40 writes, three in ten a switch of their own, as `seed` makes it."""
    chance = random.Random(seed)
    writes: list[tuple[float, bytes]] = []
    for _ in range(chance.randint(1, 40)):
        if chance.random() < 0.3:
            chunk = chance.choice(SWITCH_WRITES)
        else:
            chunk = b"".join(chance.choice(FRAGMENTS) for _ in range(chance.randint(0, 4)))
        writes.append((chance.choice(DELAYS), chunk))
    return writes


def merge_cases(writes: list[tuple[float, bytes]]) -> dict[str, int]:
    """How often `writes` give the plan's merge each case it has, in the runs it is cut into."""
    scanner = AltScreenScanner()
    runs: list[tuple[bytes, bool]] = []
    for frame in old_coalesce(writes):
        runs += scanner.split(frame)
    runs += scanner.close()
    return {
        "a lone switch before an alternate run": sum(
            1 for (first, was), (_, now) in pairwise(runs) if was and now and first in SWITCHES
        ),
        "a primary run after another": sum(
            1 for (_, was), (_, now) in pairwise(runs) if not was and not now
        ),
        "an erase cutting a primary run": sum(
            len(split_at_erases(data)) - 1 for data, alternate in runs if not alternate
        ),
    }


def test_the_random_recordings_give_the_plan_every_case_it_merges() -> None:
    """Else the tests below could pass for a merge that was wrong in one of them."""
    seen: Counter[str] = Counter()
    for seed in SEEDS:
        seen.update(merge_cases(random_writes(seed)))

    assert min(seen.values()) >= 50, seen


def test_coalesce_makes_the_frames_it_made_before_it_joined_each_burst_once() -> None:
    assert coalesce([]) == old_coalesce([]) == []
    for seed in SEEDS:
        writes = random_writes(seed)
        for gap in (FRAME_GAP, 0.05):
            assert coalesce(writes, gap) == old_coalesce(writes, gap), f"seed {seed}, gap {gap}"


def test_the_replayer_plans_a_recording_as_it_did_before_it_joined_runs_once(
    tmp_path: Path, app_module: types.ModuleType
) -> None:
    """The same runs as the old code's, and whatever it did, none of the recording is lost
    and no run is empty."""
    for seed in SEEDS:
        writes = random_writes(seed)
        raw, timing = write_recording(tmp_path, writes)

        runs = app_module.TranscriptReplayer._plan(raw, timing)

        assert runs == old_plan(raw, timing), f"seed {seed}"
        assert b"".join(data for data, _ in runs) == Path(raw).read_bytes(), f"seed {seed}"
        assert all(data for data, _ in runs), f"seed {seed}"


def test_the_replayer_plans_each_replayed_scenario_as_it_did_before(
    tmp_path: Path, app_module: types.ModuleType
) -> None:
    """Every recording the replays below are made from, each write a frame of its own."""
    for scenarios in (REPLAYED, ERASED, BLANKED):
        for name, (writes, _) in scenarios.items():
            raw, timing = write_recording(tmp_path, [(0.05, chunk) for chunk in writes])

            assert app_module.TranscriptReplayer._plan(raw, timing) == old_plan(raw, timing), name


def counting_bytes() -> tuple[type[bytes], list[int]]:
    """A `bytes` that counts what adding it to another copies, and the count, in a list.

    `+` makes a new object of both sides, which copies the size of both. Joining copies
    each piece once and is not counted: the old code added to what it had gathered and the
    new code does not, which is the difference between the two.
    """
    copied = [0]

    class Counted(bytes):
        def __add__(self, other: Any) -> bytes:
            copied[0] += len(self) + len(other)
            return bytes(self) + bytes(other)

        def __radd__(self, other: Any) -> bytes:
            copied[0] += len(other) + len(self)
            return bytes(other) + bytes(self)

    return Counted, copied


@pytest.mark.parametrize("count", [2000, 4000])
def test_coalesce_copies_no_more_than_the_burst_it_joins(count: int) -> None:
    """Adding each write to the burst copies it all each time, so what is copied grows with
    the square of the burst; joined once, none of it is added (#613). Two sizes, to show
    that what is copied does not grow faster than the burst."""
    counted, copied = counting_bytes()
    writes = [(0.0001, counted(b"x" * 100)) for _ in range(count)]

    frames = coalesce(writes)

    assert frames == [b"x" * 100 * count]
    assert copied[0] <= 100 * count


@pytest.mark.parametrize("count", [1000, 2000])
def test_the_replayer_copies_no_more_than_the_recording_it_plans(
    tmp_path: Path, app_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    """Primary runs are joined once, where a stretch of them ends. What is still added is a
    switch that is a frame of its own, to the frame after it: here the start of each of three
    cycles of the alternate screen, between stretches of `count` writes, each a frame and a
    run. Two sizes, to show that what is copied does not grow faster than the recording."""
    counted, copied = counting_bytes()

    class CountedScanner(AltScreenScanner):
        """Hands on the runs it cuts as the counted bytes."""

        def split(self, chunk: bytes) -> list[tuple[bytes, bool]]:
            return [(counted(data), alternate) for data, alternate in super().split(chunk)]

        def close(self) -> list[tuple[bytes, bool]]:
            return [(counted(data), alternate) for data, alternate in super().close()]

    cycle = [(0.05, b"\x1b[?1049h"), (0.05, b"a frame"), (0.05, b"\x1b[?1049l")]
    writes: list[tuple[float, bytes]] = []
    for part in range(3):
        writes += [(0.05, b"line %d.%05d\r\n" % (part, n)) for n in range(count)]
        writes += cycle
    raw, timing = write_recording(tmp_path, writes)
    expected = old_plan(raw, timing)
    monkeypatch.setattr(app_module.transcript, "AltScreenScanner", CountedScanner)

    runs = app_module.TranscriptReplayer._plan(raw, timing)

    assert runs == expected
    assert copied[0] <= Path(raw).stat().st_size


# -- a burst with many switches is searched once (#647) ---------------------------------------
#
# `AltScreenScanner.split` looked for each of the six switches again from the same place after
# every one it found, and each of them with no more in the burst read to the end of it, so that
# Save Transcript held the window for a time that grew with the burst's size times the number of
# switches in it. It now searches once for all six. These tests hold two things: that every stream
# is cut as `OldAltScreenScanner` cut it, and that what `bytes.find` reads stays within what the
# burst holds. Neither asserts a time, which would only be flaky.

ANY_SWITCH = re.compile(b"|".join(re.escape(sequence) for sequence in SWITCH_WRITES))


def assert_scanners_agree(chunks: list[bytes], label: str) -> None:
    """`chunks` given, one after the other, to the scanner and to the old one: after each, the
    same runs, the same screen and the same bytes held back, and after the last, the same `close`.
    """
    scanner, old = AltScreenScanner(), OldAltScreenScanner()
    for number, chunk in enumerate(chunks):
        assert scanner.split(chunk) == old.split(chunk), f"{label}, chunk {number}: runs"
        assert scanner.alternate == old.alternate, f"{label}, chunk {number}: screen"
        assert scanner._pending == old._pending, f"{label}, chunk {number}: held back"
    assert scanner.close() == old.close(), f"{label}: close"


def scanner_cases(chunks: list[bytes]) -> Counter[str]:
    """How often `chunks` give the scanner each case it has, as the old scanner cuts them."""
    old = OldAltScreenScanner()
    seen: Counter[str] = Counter()
    for chunk in chunks:
        held, was = old._pending, old.alternate
        runs = old.split(chunk)
        window = held + chunk
        # Each run after a change of screen begins with the switch, so none is lost to being empty.
        screens = pairwise([(b"", was), *runs])
        changes = [(before, after) for (_, before), (_, after) in screens if before != after]
        found = len(ANY_SWITCH.findall(window))
        finished = bool(held) and any(
            window.startswith(sequence) and len(sequence) > len(held) for sequence in SWITCH_WRITES
        )
        seen["a switch into the alternate screen"] += changes.count((False, True))
        seen["a switch out of it"] += changes.count((True, False))
        seen["a switch to the screen it is on"] += found - len(changes)
        seen["a switch cut between two chunks"] += finished
        seen["a part of one held back that the next chunk does not finish"] += (
            bool(held) and not finished
        )
        seen["two or more switches in one chunk"] += found > 1
    return seen


def scanner_chunkings(seed: int) -> list[list[bytes]]:
    """What `seed` records, as its writes were made and cut again at about one place in ten. A
    switch ends one write and the next begins with the rest of it only now and then, as the
    writes are made of whole fragments, so the second cutting is where most of those are."""
    chunks = [chunk for _, chunk in random_writes(seed)]
    stream = b"".join(chunks)
    chance = random.Random(seed)
    cuts = [at for at in range(1, len(stream)) if chance.random() < 0.1]
    return [chunks, [stream[start:end] for start, end in pairwise([0, *cuts, len(stream)])]]


def test_the_random_recordings_give_the_scanner_every_case_it_has() -> None:
    """Else the tests below could pass for a scanner that was wrong in one of them."""
    seen: Counter[str] = Counter()
    for seed in SEEDS:
        for chunks in scanner_chunkings(seed):
            seen.update(scanner_cases(chunks))

    assert min(seen.values()) >= 50, seen


def test_the_scanner_cuts_each_random_recording_as_it_did_before_it_searched_once() -> None:
    for seed in SEEDS:
        for number, chunks in enumerate(scanner_chunkings(seed)):
            assert_scanners_agree(chunks, f"seed {seed}, chunking {number}")


@pytest.mark.parametrize("sequence", SWITCH_WRITES)
def test_the_scanner_cuts_each_switch_split_anywhere_as_it_did_before(sequence: bytes) -> None:
    """Cut before its first byte, after each byte, and after its last, on each screen: once
    the switch is one, and once it is a switch to the screen the scanner is on."""
    for lead in ([], [b"\x1b[?1049h"]):
        for cut in range(len(sequence) + 1):
            chunks = [*lead, b"before" + sequence[:cut], sequence[cut:] + b"after"]

            assert_scanners_agree(chunks, f"{sequence!r} cut at {cut}, after {lead!r}")


# What a burst holds besides its switches: text, and what is near a switch without being one. A
# part of one, one with a byte too many, another mode of the same kind, and an ESC alone.
BURST_PIECES = [
    b"text ",
    b"a line of output\r\n",
    b"\r\n",
    b"\x1b[0m",
    b"\x1b[?1048h",
    b"\x1b[?10490h",
    b"\x1b[?1049x",
    b"\x1b[?1049",
    b"\x1b[?104",
    b"\x1b[?47",
    b"\x1b[?",
    b"\x1b[",
    b"\x1b",
    b"1049h",
]


def random_burst(seed: int, switches: int) -> tuple[bytes, list[int]]:
    """`switches` switches drawn from all six sequences, with random pieces between them, and
    the places a chunk can end at: before each switch, after each of its bytes, and a byte after
    its last."""
    chance = random.Random(seed)
    stream = b""
    places: list[int] = []
    for _ in range(switches):
        stream += b"".join(chance.choice(BURST_PIECES) for _ in range(chance.randint(0, 60)))
        sequence = chance.choice(SWITCH_WRITES)
        places += [len(stream) + offset for offset in range(len(sequence) + 2)]
        stream += sequence
    stream += b"".join(chance.choice(BURST_PIECES) for _ in range(chance.randint(0, 60)))
    return stream, [place for place in places if 0 < place < len(stream)]


@pytest.mark.parametrize("seed", range(10))
def test_the_scanner_cuts_a_burst_of_many_switches_as_it_did_before(seed: int) -> None:
    """In one chunk, and cut at some of the places a switch can be cut at."""
    stream, places = random_burst(seed, 300)
    chance = random.Random(seed)
    cuts = sorted({place for place in places if chance.random() < 0.4})
    chunks = [stream[start:end] for start, end in pairwise([0, *cuts, len(stream)])]

    assert len(OldAltScreenScanner().split(stream)) > 100
    assert_scanners_agree([stream], f"seed {seed}, one chunk")
    assert_scanners_agree(chunks, f"seed {seed}, {len(chunks)} chunks")


def finding_bytes() -> tuple[type[bytes], list[int]]:
    """A `bytes` that counts how far `find` reads in it, and the count, in a list.

    `find` reads from where it starts to the end of what it finds, or to the end of the bytes
    where it finds nothing, which is what a search for a sequence with no more of it costs.
    Adding another `bytes` to this one, or this one to another, gives this class again: the
    scanner's window is the bytes it held back added to the chunk, and `b"" + chunk` calls the
    chunk's `__radd__` first, as the chunk's class is a subclass of the class on its left.
    """
    read = [0]

    class Found(bytes):
        def find(self, sub: Any, start: Any = 0, end: Any = None, /) -> int:
            begin, stop, _ = slice(start, end).indices(len(self))
            at = super().find(sub, begin, stop)
            width = 1 if isinstance(sub, int) else len(sub)
            read[0] += max(0, (at + width if at != -1 else stop) - begin)
            return at

        def __add__(self, other: Any) -> Found:
            return Found(bytes(self) + bytes(other))

        def __radd__(self, other: Any) -> Found:
            return Found(bytes(other) + bytes(self))

    return Found, read


def switching_burst(size: int, switches: int) -> bytes:
    """About `size` bytes of one line of log, with `switches` switches in it, spread evenly and
    1049h and 1049l by turns, so that each is a switch and cuts the burst."""
    line = b"2026-12-23 01:56:13 INFO  worker-17 handled request 123456 in 12ms\r\n"
    gap = line * (size // len(line) // (switches + 1))
    pieces: list[bytes] = []
    for number in range(switches):
        pieces += [gap, b"\x1b[?1049h" if number % 2 == 0 else b"\x1b[?1049l"]
    return b"".join([*pieces, gap])


@pytest.mark.parametrize("switches", [10, 300])
def test_the_scanner_reads_a_burst_once_however_many_switches_it_holds(switches: int) -> None:
    """What `find` reads stays within the burst's size, however many switches it holds (#647).
    The old search read to the end of the burst, after each switch, for every sequence with no
    more of it, so that it read the burst's size times the number of switches or more.

    The old scanner is counted as well, or a count that saw nothing would pass the new one."""
    found, read = finding_bytes()
    burst = found(switching_burst(1_000_000, switches))

    old_runs = OldAltScreenScanner().split(burst)
    old_read = read[0]
    read[0] = 0
    runs = AltScreenScanner().split(burst)

    assert len(runs) == switches + 1
    assert runs == old_runs
    assert old_read >= switches * len(burst)
    assert read[0] <= len(burst)


def test_the_replayer_marker_changes_every_frame(app_module):
    """VTE reports a title *change*; repeating one leaves the replay waiting for ever."""
    sentinel = app_module.TranscriptReplayer._SENTINEL

    assert sentinel.format(1) != sentinel.format(2)


def test_the_replayer_keeps_the_whole_scrollback(app_module):
    """The primary transcript is the scrollback, so nothing may fall off the top.

    Measured: -1 is unlimited and 0 -- which reads like "no limit" -- keeps nothing,
    which would silently empty every primary-screen transcript.
    """
    body = inspect.getsource(app_module.TranscriptReplayer.start)

    assert "set_scrollback_lines(-1)" in body


# Each recording replayed through the replayer in a real terminal of 40 by 8, and its
# transcript printed. HOME is a scratch folder.
_REPLAY_SCRIPT = r"""
import json, sys
recordings, sys.argv = json.loads(sys.argv[1]), ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import GLib, Gtk
from gnome_connection_manager import app

transcripts = {}
for name, raw, timing in recordings:
    def finished(text, name=name):
        transcripts[name] = text.splitlines()
        GLib.idle_add(Gtk.main_quit)
    app.TranscriptReplayer(raw, timing, 40, 8, finished).start()
    Gtk.main()
print(json.dumps(transcripts))
"""


def numbered(word, count):
    return [f"{word} {n:02d}" for n in range(count)]


def printed(lines):
    return b"".join(f"{line}\r\n".encode() for line in lines)


PAGER = b"\x1b[?1049h\x1b[H\x1b[2Jpager 1\r\npager 2\r\npager 3"
PAGED = ["pager 1", "pager 2", "pager 3"]
LEAVE = b"\x1b[?1049l"
# What ncurses' clear sends for xterm-256color. ED 3 drops the scrollback, unlimited or not.
CLEAR = b"\x1b[H\x1b[2J\x1b[3J"
SESSION = [b"$ one\r\n", PAGER, LEAVE + b"$ two\r\n", b"$ three\r\n"]

REPLAYED = {
    "a pager on a screen not yet full": (SESSION, ["$ one", *PAGED, "$ two", "$ three"]),
    "a pager after clear": (
        [printed(numbered("line", 10)), CLEAR, *SESSION],
        [*numbered("line", 10), "", "$ one", *PAGED, "$ two", "$ three"],
    ),
    # A clear without ED 3 keeps the scrollback, and leaves the cursor at the top.
    "a pager after a clear that keeps the scrollback": (
        [printed(numbered("line", 10)), b"\x1b[H\x1b[2J", *SESSION],
        [*numbered("line", 10), "", "$ one", *PAGED, "$ two", "$ three"],
    ),
    "a pager on a full screen": (
        [printed(numbered("line", 10)), *SESSION],
        [*numbered("line", 10), "$ one", *PAGED, "$ two", "$ three"],
    ),
    "a row half written as a pager starts": (
        [b"$ sh demo.sh\r\nabc", PAGER, LEAVE + b"def\r\n$ "],
        ["$ sh demo.sh", *PAGED, "abcdef", "$"],
    ),
    # As a program that draws on the primary screen can leave it at the end.
    "a status line on the last row, the cursor on the first": (
        [b"$ one\r\n", b"\x1b[8H-- status --\x1b[H"],
        ["$ one", "", "-- status --"],
    ),
    "clear after more than follows it": (
        [printed(numbered("line", 100)), CLEAR, printed(["$ x", *numbered("late", 5)])],
        [*numbered("line", 100), "", "$ x", *numbered("late", 5)],
    ),
    "reset after more than follows it": (
        [printed(numbered("line", 30)), b"\x1bc", printed(["$ x", *numbered("late", 3)])],
        [*numbered("line", 30), "", "$ x", *numbered("late", 3)],
    ),
}

# The order Gemini CLI clears in: at its ED 3 the cursor is not home yet.
INK_CLEAR = b"\x1b[2J\x1b[3J\x1b[H"
SCREEN = [
    "== tool v1.0 ==",
    "Tips for getting started:",
    "1. Ask a question about the code",
    "2. Be specific for the best results",
    "3. Type /help for more information",
]
# The same words, wrapped as a program 36 and 24 columns wide would.
WIDE = [
    "== tool v1.0 == Tips for getting",
    "started: 1. Ask a question about",
    "the code 2. Be specific for the",
    "best results 3. Type /help for",
    "more information",
]
NARROW = [
    "== tool v1.0 == Tips",
    "for getting started:",
    "1. Ask a question",
    "about the code 2. Be",
    "specific for the best",
    "results 3. Type /help",
    "for more information",
]
NOTES = [
    "notes: the first line of them",
    "and the second line of them",
    "then the third line of them",
    "the last line",
]

ERASED = {
    "clear": (
        [printed(numbered("line", 10)), CLEAR, b"$ after\r\n"],
        [*numbered("line", 10), "", "$ after"],
    ),
    "reset": (
        [printed(numbered("line", 10)), b"\x1bc", b"$ after\r\n"],
        [*numbered("line", 10), "", "$ after"],
    ),
    "reset with the cursor at the top": (
        [b"$ one\r\n", b"\x1b[8H-- status --\x1b[H", b"\x1bc", b"$ after\r\n"],
        ["$ one", "", "-- status --", "$ after"],
    ),
    # ED 3 leaves the screen, so what is below the cursor is read as it is later.
    "ED 3 above a status line": (
        [b"$ one\r\n", b"\x1b[8H-- status --\x1b[H", b"\x1b[3J", b"\x1b[8H\x1b[2K-- later --"],
        ["$ one", "", "-- later --"],
    ),
    "a pager, then clear": (
        [*SESSION, CLEAR, b"$ after\r\n"],
        ["$ one", *PAGED, "$ two", "$ three", "$ after"],
    ),
    "clear twice": (
        [printed(numbered("line", 3)), CLEAR, printed(numbered("mid", 3)), CLEAR, b"$ after\r\n"],
        [*numbered("line", 3), *numbered("mid", 3), "", "$ after"],
    ),
    "a clear in Gemini CLI's order": (
        [printed(numbered("line", 10)), INK_CLEAR + b"$ after\r\n"],
        [*numbered("line", 10), "", "$ after"],
    ),
    "clear on the alternate screen": (
        [b"$ one\r\n", b"\x1b[?1049h\x1b[H\x1b[2J\x1b[3Jpager 1\r\npager 2", LEAVE + b"$ two\r\n"],
        ["$ one", "pager 1", "pager 2", "$ two"],
    ),
    "a screen printed again": ([printed(SCREEN), INK_CLEAR + printed(SCREEN)], SCREEN),
    "a screen printed again at another width": (
        [printed(boxed(WIDE, 36)), INK_CLEAR + printed(boxed(NARROW, 24))],
        boxed(NARROW, 24),
    ),
    "lines before a screen printed again": (
        [b"$ cd project\r\n$ tool\r\n", printed(SCREEN), INK_CLEAR + printed(SCREEN)],
        ["$ cd project", "$ tool", *SCREEN],
    ),
    "output printed again after clear": (
        [
            printed(["$ cat notes", *NOTES, "$ clear"]),
            CLEAR,
            printed(["$ cat notes", *NOTES]) + b"$ ",
        ],
        ["$ clear", "$ cat notes", *NOTES, "$"],
    ),
}


def drawn(lines):
    """`lines` drawn on a screen cleared from the top, the cursor left on the last."""
    return b"\x1b[H\x1b[2J" + b"\r\n".join(line.encode() for line in lines)


TURNED = ["pager 4", "pager 5", "pager 6"]

BLANKED = {
    # The terminfo entries for xterm-r6 and rxvt: smcup is \E7\E[?47h, rmcup \E[2J\E[?47l\E8.
    "xterm-r6's exit": (
        [b"$ one\r\n", b"\x1b7\x1b[?47h" + drawn(PAGED), b"\x1b[2J\x1b[?47l\x1b8$ two\r\n"],
        ["$ one", *PAGED, "$ two"],
    ),
    "a blank before ?1049l": (
        [b"$ one\r\n", PAGER, b"\x1b[2J" + LEAVE + b"$ two\r\n"],
        ["$ one", *PAGED, "$ two"],
    ),
    "a blank between two pages": (
        [b"$ one\r\n", PAGER, drawn([]), drawn(TURNED), LEAVE + b"$ two\r\n"],
        ["$ one", *PAGED, *TURNED, "$ two"],
    ),
    "a blank, then the same page": (
        [b"$ one\r\n", PAGER, drawn([]), drawn(PAGED), LEAVE + b"$ two\r\n"],
        ["$ one", *PAGED, "$ two"],
    ),
    "a blank exit once the page has scrolled": (
        [
            b"$ one\r\n",
            b"\x1b[?1049h" + drawn(numbered("row", 8)),
            b"\x1b[8H\r\nrow 08\r\nrow 09",
            b"\x1b[2J" + LEAVE + b"$ two\r\n",
        ],
        ["$ one", *numbered("row", 10), "$ two"],
    ),
}


def replayed(tmp_path, scenarios):
    """Each scenario's writes replayed through the replayer in a real terminal."""
    pytest.importorskip("gi", reason="PyGObject not available")
    recordings = []
    for index, (name, (writes, _)) in enumerate(scenarios.items()):
        folder = tmp_path / str(index)
        folder.mkdir()
        recordings.append([name, *write_recording(folder, [(0.05, chunk) for chunk in writes])])
    result = subprocess.run(
        [sys.executable, "-c", _REPLAY_SCRIPT, json.dumps(recordings)],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        env={**os.environ, "HOME": str(tmp_path)},
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    assert not glib_complaints(result.stderr), result.stderr[-3000:]
    return json.loads(result.stdout.splitlines()[-1])


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_the_replayer_keeps_every_line_the_primary_screen_showed(tmp_path):
    """However full the screen was when a full-screen program started (#344).

    A harvest at a switch read to the screen's second last row and counted the rows
    below the cursor as read, which the screen has empty until it fills, so what was
    printed into them once the program ended was lost. And the vertical adjustment
    counts from 0 again once ED 3 or a reset has dropped the scrollback, so an end read
    from it fell short: a session that ran `clear` lost the lines after it, as many as it
    had dropped. Measured against real VTE 0.76.
    """
    transcripts = replayed(tmp_path, REPLAYED)

    assert transcripts == {name: lines for name, (_, lines) in REPLAYED.items()}


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_the_replayer_keeps_what_clear_and_reset_erase(tmp_path):
    """Read before each erase goes in, and left out only where what follows is a redraw
    of it (#362).

    ED 3, which `clear` sends, drops the scrollback even when it is unlimited, and RIS,
    which `reset` sends, drops the screen too. Both reached the replay's terminal
    unread, and what they dropped was missing from the transcript.
    """
    transcripts = replayed(tmp_path, ERASED)

    assert transcripts == {name: lines for name, (_, lines) in ERASED.items()}


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
def test_the_replayer_keeps_the_page_a_blank_screen_followed(tmp_path):
    """As the program leaves the alternate screen, or between two of its pages (#363).

    A blank frame holds no text, so the screen tracker could not take the page before it
    for one turned, and nothing else emitted it. xterm-r6's rmcup blanks the page before
    it leaves, and a program that blanked it before `?1049l` lost it the same way,
    measured against real VTE 0.76.
    """
    transcripts = replayed(tmp_path, BLANKED)

    assert transcripts == {name: lines for name, (_, lines) in BLANKED.items()}


# A frame of a full-screen program, every row numbered and written at its own place,
# replayed through the replayer at a grid 10 columns and 10 rows larger than the screen
# holds at the replay's own cell. Prints the grid asked for and the one the replay's
# terminal took, the rows drawn, and the transcript.
_OVERSIZED_SCRIPT = r"""
import json, os, sys
folder, sys.argv = sys.argv[1], ["gcm"]
import gi
gi.require_version("Gdk", "3.0"); gi.require_version("Gtk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import Gdk, GLib, Gtk, Vte
from gnome_connection_manager import app

window, terminal = Gtk.OffscreenWindow(), Vte.Terminal()
window.add(terminal)
window.show_all()
screen = Gdk.Display.get_default().get_monitor(0).get_geometry()
columns = screen.width // terminal.get_char_width() + 10
rows = screen.height // terminal.get_char_height() + 10
window.destroy()

drawn = [f"row {row:03d} " + "-" * (columns - 10) + "|" for row in range(1, rows + 1)]
frame = b"\x1b[?1049h\x1b[H\x1b[2J" + b"".join(
    f"\x1b[{row};1H{line}".encode() for row, line in enumerate(drawn, 1)
)
chunks = [b"$ program\r\n", frame, b"\x1b[?1049l$ "]
raw, timing = os.path.join(folder, "s.raw"), os.path.join(folder, "s.timing")
with open(raw, "wb") as handle:
    handle.write(b"".join(chunks))
with open(timing, "w") as handle:
    handle.writelines(f"0.050000 {len(chunk)}\n" for chunk in chunks)

result = {}
def finished(text):
    result["lines"] = text.splitlines()
    GLib.idle_add(Gtk.main_quit)
replayer = app.TranscriptReplayer(raw, timing, columns, rows, finished)
replayer.start()
result["grid"] = [replayer._terminal.get_column_count(), replayer._terminal.get_row_count()]
Gtk.main()
print(json.dumps({"asked": [columns, rows], "drawn": drawn, **result}))
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
@pytest.mark.parametrize(
    "scales",
    [{}, {"GDK_SCALE": "2", "GDK_DPI_SCALE": "2"}],
    ids=["unscaled", "both scales at 2"],
)
def test_the_replayer_keeps_a_grid_larger_than_the_screen(tmp_path, scales):
    """A frame drawn for the tab's grid comes back whole, whatever the screen holds (#365).

    The replay's terminal was in a window, which GTK holds to the screen's size, and its
    grid shrank with it. A full-screen program's frames then wrapped and overwrote one
    another. Measured, a tab of 274 by 71 replayed at 239 by 63 on a 1920x1080 screen,
    and none of the frame's rows came back.
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    environment = {
        name: value
        for name, value in os.environ.items()
        if name not in ("GDK_SCALE", "GDK_DPI_SCALE")
    }
    result = subprocess.run(
        [sys.executable, "-c", _OVERSIZED_SCRIPT, str(tmp_path)],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        env={**environment, **scales, "HOME": str(tmp_path)},
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    assert not glib_complaints(result.stderr), result.stderr[-3000:]
    replay = json.loads(result.stdout.splitlines()[-1])
    assert replay["grid"] == replay["asked"]
    assert replay["lines"] == ["$ program", *replay["drawn"], "$"]


def test_the_replayer_uses_methods_vte_really_has():
    """conftest stubs all of gi, so a fake can offer methods the real widget lacks."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Vte", "2.91")
    from gi.repository import Vte

    for name in (
        "set_size",
        "set_scrollback_lines",
        "get_text_format",
        "get_text_range_format",
        "get_cursor_position",
        "get_window_title",
        "get_column_count",
        "get_row_count",
        "get_preferred_width",
        "get_preferred_height",
        "set_size_request",
        "feed",
    ):
        assert hasattr(Vte.Terminal, name), f"Vte.Terminal has no {name}"


def test_a_session_remembers_the_recording_it_is_being_written_to(app_module):
    """Save Transcript has no other way to find this session's recording."""
    body = inspect.getsource(app_module.vte_run)

    assert "terminal.raw_path = raw_path" in body
    assert body.index("raw_path = session_file_for") < body.index("terminal.raw_path")


def test_saving_a_transcript_refuses_a_session_that_was_never_recorded(app_module, monkeypatch):
    """Without `raw-session-log` there are no frames to rebuild from."""
    said = []
    monkeypatch.setattr(app_module, "msgbox", lambda text, *a, **k: said.append(text))
    controller = app_module.Wmain.__new__(app_module.Wmain)
    controller.wMain = None
    terminal = type("T", (), {"raw_path": None})()

    assert controller.save_session_transcript(terminal) is None
    assert said, "refusing silently reads as the feature being broken"


def refusal_and_checkbox(app_module):
    """The refusal's msgid, and the label Preferences draws for the recording checkbox. Each
    msgid is the English text (#390)."""
    source = inspect.getsource(app_module.Wmain.save_session_transcript)
    # \s* around the literal, matching the i18n guard in test_i18n.py: the formatter is
    # free to wrap a long msgbox call across lines, and a pattern that only matched
    # `_("...")` on one line silently stopped seeing this message when it did.
    message = [s for s in re.findall(r'_\(\s*"([^"]+)"\s*\)', source) if "has no recording" in s]
    prefs = inspect.getsource(app_module.Wconfig.new)
    label = re.findall(r'_\(\s*"([^"]+)"\s*\),\s*"conf\.RAW_SESSION_LOG"', prefs)
    assert message, "the refusal must be a translatable string"
    assert len(label) == 1, "Preferences should draw one checkbox for recording"
    return message[0], label[0]


def test_the_refusal_says_what_to_do_about_it(app_module):
    """Recording is off by default and read at spawn, so a reader told only that there is
    no recording has no way to get one: say where to turn it on, and that it takes a new
    session.

    Where is Preferences. The message used to say gcm.conf, believing the setting had no
    preference UI; it had one from the start, and an edit to gcm.conf made while GCM runs
    never takes effect -- the running GCM does not read it again, and its next save writes
    the old value back (#166). So the message names the checkbox by the label drawn for it.
    """
    message, label = refusal_and_checkbox(app_module)

    assert label.split(" (")[0] in message, "name the checkbox as Preferences draws it"
    assert "Preferences" in message, "say where it is"
    assert "gcm.conf" not in message, "an edit there while GCM runs never takes effect"
    assert "new session" in message, "say that it takes a new session"


def test_an_empty_recording_says_so_instead_of_doing_nothing(app_module, monkeypatch, tmp_path):
    """A recording with nothing in it yet is ordinary right after a session starts.

    Closing the progress dialog and doing nothing else reads as a broken feature, and
    it is what the first cut did: the save was guarded on the text being truthy, so an
    empty transcript fell through both branches and the click did nothing at all.
    """
    said, saved = [], []
    monkeypatch.setattr(app_module, "msgbox", lambda text, *a, **k: said.append(text))
    raw = tmp_path / "s.raw"
    raw.write_bytes(b"")
    (tmp_path / "s.timing").write_text("")

    controller = app_module.Wmain.__new__(app_module.Wmain)
    controller.wMain = None
    controller.save_text_to_file = lambda text, *a, **k: saved.append(text)
    terminal = type(
        "T",
        (),
        {"raw_path": str(raw), "get_column_count": lambda s: 80, "get_row_count": lambda s: 24},
    )()

    controller.save_session_transcript(terminal)

    assert saved == [], "there is nothing to offer as a file"
    assert said, "the click must say something rather than appear to do nothing"


def test_the_progress_dialog_fake_matches_real_gtk():
    """conftest stubs all of gi, so the fake could offer methods GTK does not have."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import Gtk

    for name in (
        "set_icon_from_file",
        "add_button",
        "get_content_area",
        "show_all",
        "connect",
        "destroy",
    ):
        assert hasattr(Gtk.Dialog, name), f"Gtk.Dialog has no {name}"
    for name in ("set_fraction", "set_show_text", "set_text"):
        assert hasattr(Gtk.ProgressBar, name), f"Gtk.ProgressBar has no {name}"
    assert hasattr(Gtk.Box, "pack_start"), "the content area is a Gtk.Box"


# -- reachable from the tab menu too, on that tab's session (#93) -------------


def test_saving_a_transcript_is_reachable_from_every_menu(app_module):
    """A feature with no way in is not shipped.

    Restored after being dropped in an edit: the count was 2 and the suite stayed
    green with one test fewer, which is exactly how it went unnoticed.
    """
    source = inspect.getsource(app_module)

    assert 'self._create_action("save-transcript"' in source
    assert source.count('"app.save-transcript"') == 3, "menubar, terminal menu, tab menu"


def test_a_tab_menu_transcript_uses_that_tabs_terminal(app_module):
    """Right-clicking a tab must transcribe that tab, not whichever is on screen.

    The tab menu and the terminal menu reach their session by different routes, and
    getting that wrong is what broke Ctrl+W (#95). Here nothing new was needed:
    opening the tab menu sets the context terminal from the tab, and the action asks
    for the target terminal, which prefers it -- this holds that true.
    """
    controller = app_module.Wmain.__new__(app_module.Wmain)
    controller._context_terminal = None
    controller._context_tab_widget = None
    controller.sync_console_log_action = lambda terminal: None
    on_screen, in_the_tab = app_module.Vte.Terminal(), app_module.Vte.Terminal()
    controller.page_in_use = lambda: types.SimpleNamespace(get_children=lambda: [on_screen])
    page = types.SimpleNamespace(get_children=lambda: [in_the_tab])

    controller.set_context_tab_widget(page)

    assert controller.get_target_terminal() is in_the_tab, "took the visible console"


def test_the_transcript_action_hands_on_the_context_terminal(app_module):
    """The whole path: tab context -> action -> the terminal that gets transcribed."""
    controller = app_module.Wmain.__new__(app_module.Wmain)
    controller._context_terminal = None
    controller._context_tab_widget = None
    controller.sync_console_log_action = lambda terminal: None
    on_screen, in_the_tab = app_module.Vte.Terminal(), app_module.Vte.Terminal()
    controller.page_in_use = lambda: types.SimpleNamespace(get_children=lambda: [on_screen])
    controller.set_context_tab_widget(types.SimpleNamespace(get_children=lambda: [in_the_tab]))
    asked = []
    controller.save_session_transcript = lambda terminal: asked.append(terminal)

    app = app_module.GcmApplication()
    app._controller = controller
    app._on_action_save_transcript(None, None)

    assert asked == [in_the_tab]

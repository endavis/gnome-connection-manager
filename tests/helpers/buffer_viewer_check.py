"""The buffer viewer against a real Vte.Terminal and a real Gtk.TextView (#637).

Run by tests/test_buffer_viewer.py, one scenario to a process, on an Xvfb of its own:

    buffer_viewer_check.py <scenario> <scratch folder>

conftest stubs `gi` for the whole test session, so BufferViewer would otherwise inherit a stub
Gtk.Window and prove nothing. The viewer puts the whole text in at once and tags it in steps
from timeouts, and what a person sees at the end must be what the viewer showed before: the
oracle of tests/test_vtehtml.py's reading of VTE's export, inserted run by run with its tags as
the viewer once did, on a Gtk.TextBuffer of its own.
"""

from __future__ import annotations

import itertools
import os
import random
import sys
import tempfile
import time
import types
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
SCENARIO = sys.argv[1]
os.environ["HOME"] = tempfile.mkdtemp(dir=sys.argv[2])
sys.argv = ["gcm"]

import gi  # noqa: E402  # HOME is set above it first

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
gi.require_version("Vte", "2.91")
from gi.repository import GLib, Gtk, Vte  # noqa: E402  # gi pins
from tests.test_vtehtml import old_parse_vte_html  # noqa: E402  # HOME is set above it first

from gnome_connection_manager import app  # noqa: E402  # gi pins

app.conf.CHECK_UPDATES = False

# Every kind of thing VTE's export can carry, one line each: colours of the three kinds, each
# flag, wide and combining characters, emoji, characters the markup escapes, an empty line,
# runs of space. Copied from the generator measured for #637, which is not part of the tree.
KINDS = [
    "plain text with no attributes",
    "\x1b[31mred\x1b[0m \x1b[32mgreen\x1b[0m \x1b[33myellow\x1b[0m \x1b[34mblue\x1b[0m",
    "\x1b[1mbold\x1b[0m \x1b[3mitalic\x1b[0m \x1b[4munderline\x1b[0m \x1b[9mstrike\x1b[0m \x1b[5mblink\x1b[0m",
    "\x1b[2mdim\x1b[0m \x1b[7mreverse\x1b[0m \x1b[1;3;4mbold italic underline\x1b[0m",
    "\x1b[38;5;208m256-colour fg\x1b[0m \x1b[48;5;27mbg 256\x1b[0m \x1b[38;5;16;48;5;226mboth\x1b[0m",
    "\x1b[38;2;12;200;99mtruecolour fg\x1b[0m \x1b[48;2;200;30;60mtruecolour bg\x1b[0m",
    "\x1b[1;31;47mbold red on white\x1b[0m \x1b[4;36mcyan underlined\x1b[0m",
    "wide: \u4e2d\u6587\u5b57\u7b26 \u65e5\u672c\u8a9e\u30c6\u30b9\u30c8 \ud55c\uae00 \x1b[31m\u4e2d\u6587\x1b[0m end",
    "emoji: \U0001f600 \U0001f680 \x1b[32m\U0001f4a1\x1b[0m done",
    "combining: e\u0301 a\u0308 o\u0302 n\u0303 \x1b[33mu\u0308\u0301\x1b[0m z\u0323\u0301",
    "escaped: a & b < c > d \"quoted\" 'single' &amp; &lt; &#38; &nbsp;x \x1b[31m<b>&</b>\x1b[0m",
    "links: https://example.org/path?x=1&y=2 \x1b]8;;https://example.org/osc8\x1b\\osc8 link\x1b]8;;\x1b\\ end",
    "",
    "   leading and trailing spaces   ",
    "tabs\there\tand\tthere",
    "latin: café na\u00efve \u00fcber \u00e5ngstr\u00f6m \u00df \u0153",
    "box: \u250c\u2500\u2500\u2510 \u2502hi\u2502 \u2514\u2500\u2500\u2518 \u2588\u2591\u2592\u2593",
    "\x1b[41m  \x1b[42m  \x1b[43m  \x1b[44m  \x1b[45m  \x1b[46m  \x1b[47m  \x1b[0m swatches",
    "\x1b[31mred\x1b[32m then green without a reset\x1b[1m and bold\x1b[22m not bold\x1b[39m default\x1b[0m",
]
LINES = 300


def mixed(first: int, lines: int) -> bytes:
    """`lines` rows of every kind, in an order that does not change, numbered from `first`."""
    chance = random.Random(637 + first)
    return "".join(
        f"{number:05d} {chance.choice(KINDS)}\x1b[0m\r\n" for number in range(first, first + lines)
    ).encode()


windows: list[Any] = []  # each Gtk.OffscreenWindow stays referenced for as long as its terminal
marks = itertools.count()


def pump(seconds: float = 0.1) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.001)


def until(condition: Any, seconds: float = 30) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end and not condition():
        Gtk.main_iteration_do(False)
        time.sleep(0.001)
    return bool(condition())


def settle() -> None:
    """What GCM does in five places to wait for GTK."""
    while Gtk.events_pending():
        Gtk.main_iteration()


def console() -> Any:
    window = Gtk.OffscreenWindow()
    window.set_default_size(900, 500)
    terminal = Vte.Terminal()
    terminal.set_scrollback_lines(100000)
    terminal.set_size(100, 24)
    window.add(terminal)
    window.show_all()
    windows.append(window)
    return terminal


def fed(terminal: Any, data: bytes) -> None:
    """Feed `data`, and wait until VTE has read all of it: the title that follows says so."""
    mark = f"fed-{next(marks)}"
    done: list[int] = []

    def on_title(term: Any) -> None:
        if term.get_window_title() == mark:
            done.append(1)

    handler = terminal.connect("window-title-changed", on_title)
    terminal.feed(data + f"\x1b]0;{mark}\x07".encode())
    assert until(lambda: bool(done)), "VTE never read what was fed"
    terminal.disconnect(handler)


# -- what the viewer showed before #637, and how two buffers are compared


def text_of(buffer: Any) -> str:
    start, end = buffer.get_bounds()
    return str(buffer.get_text(start, end, False))


def old_rendering(html: str) -> Any:
    """The buffer the viewer made before: each run of the oracle's reading inserted with its
    tag, run by run, and the end cut of its newlines, on a Gtk.TextBuffer of its own."""
    holder = types.SimpleNamespace(buffer=Gtk.TextBuffer(), _style_tags={})
    for text, style in old_parse_vte_html(html):
        end = holder.buffer.get_end_iter()
        tag = app.BufferViewer.style_tag(holder, style)
        if tag is None:
            holder.buffer.insert(end, text)
        else:
            holder.buffer.insert_with_tags(end, text, tag)
    text = text_of(holder.buffer)
    stripped = text.rstrip("\n")
    if len(stripped) != len(text):
        holder.buffer.delete(
            holder.buffer.get_iter_at_offset(len(stripped)), holder.buffer.get_end_iter()
        )
    return holder


def the_export(terminal: Any) -> tuple[str, Any]:
    """The HTML the viewer reads, which the module reads as the oracle does, and the buffer
    the old viewer made of it."""
    html = app.terminal_buffer_html(terminal)
    assert html, "VTE gave no HTML"
    assert app.vtehtml.parse_vte_html(html) == old_parse_vte_html(html)
    assert app.vtehtml.has_text(html) is True
    return html, old_rendering(html)


signatures: dict[Any, tuple[Any, ...]] = {}


def signature(tag: Any) -> tuple[Any, ...]:
    """What a tag does to the characters it is on, which is all a person sees of it: each
    property it sets, and its value."""
    if tag not in signatures:
        found: list[tuple[str, Any]] = []
        for name in ("foreground", "background"):
            if tag.get_property(name + "-set"):
                found.append((name, tag.get_property(name + "-rgba").to_string()))
        for name in ("weight", "style", "underline", "strikethrough"):
            if tag.get_property(name + "-set"):
                found.append((name, int(tag.get_property(name))))
        signatures[tag] = tuple(found)
    return signatures[tag]


def toggles(buffer: Any) -> set[int]:
    """Where a tag begins or ends: the tags on a character can change nowhere else."""
    offsets = {0}
    here = buffer.get_start_iter()
    while here.forward_to_tag_toggle(None):
        offsets.add(here.get_offset())
    return offsets


def tags_at(buffer: Any, offsets: list[int], ignoring: Any = None) -> dict[int, tuple[Any, ...]]:
    count = buffer.get_char_count()
    return {
        offset: tuple(
            signature(tag)
            for tag in buffer.get_iter_at_offset(offset).get_tags()
            if tag is not ignoring
        )
        for offset in offsets
        if offset < count
    }


def same_tags(shown: Any, expected: Any, what: str, ignoring: Any = None) -> None:
    """Every character of the two buffers carries the tags the other does, and each does the
    same: its colours, weight, style, underline and strike."""
    assert shown.get_char_count() == expected.get_char_count(), what
    offsets = sorted(toggles(shown) | toggles(expected))
    ours = tags_at(shown, offsets, ignoring)
    theirs = tags_at(expected, offsets)
    for offset in offsets:
        assert ours.get(offset) == theirs.get(offset), (
            what,
            offset,
            ours.get(offset),
            theirs.get(offset),
        )
    # And there is something to compare: the text carries many different styles.
    assert len({tags for tags in theirs.values() if tags}) >= 8, what


def same_tag_table(viewer: Any, expected: Any, what: str) -> None:
    """The same tags were made, in the same order, so that they have the same priorities."""
    assert list(viewer._style_tags) == list(expected._style_tags), what
    assert len(viewer._style_tags) >= 8, what
    priorities = [tag.get_priority() for tag in viewer._style_tags.values()]
    assert priorities == sorted(priorities) and len(set(priorities)) == len(priorities), what


def filled(viewer: Any, seconds: float = 60) -> None:
    assert until(lambda: viewer._style_source is None, seconds), "the fill did not end"
    assert viewer._style_ranges == [] and viewer._style_next == 0


def styled_offsets(html: str) -> list[int]:
    """Where each styled run of the export begins, as the viewer's text numbers them."""
    runs = old_parse_vte_html(html)
    size = len("".join(run for run, _style in runs).rstrip("\n"))
    offsets: list[int] = []
    at = 0
    for run, style in runs:
        if style and at < size:
            offsets.append(at)
        at += len(run)
    return offsets


# -- the scenarios


def tags_equal_the_old_rendering() -> None:
    """The text and the tags on every character are what the old loop made, with the slice
    the viewer ships, and with a slice of 7 that takes many steps. And the same tags were
    made, in the same order."""
    terminal = console()
    fed(terminal, mixed(0, LINES))
    html, expected = the_export(terminal)

    for slice_size in (None, 7):
        if slice_size is not None:
            app.BufferViewer.STYLE_SLICE = slice_size
        what = "the shipped slice" if slice_size is None else f"a slice of {slice_size}"
        viewer = app.BufferViewer(None, terminal, what)
        viewer.show_all()
        if slice_size is not None:
            assert viewer._style_source is not None, "nothing was left to fill in steps"
        filled(viewer)
        assert viewer.get_all_text() == text_of(expected.buffer), what
        same_tags(viewer.buffer, expected.buffer, what)
        same_tag_table(viewer, expected, what)
        viewer.destroy()


def text_is_whole_while_colours_fill_in() -> None:
    """Right after the constructor the whole text is there and some tags are not: the count
    of characters, the last line and a search see all of it. After the fill, the tags are what
    the old loop made."""
    app.BufferViewer.STYLE_SLICE = 7
    terminal = console()
    fed(terminal, mixed(0, LINES))
    html, expected = the_export(terminal)
    text = text_of(expected.buffer)
    begins = styled_offsets(html)
    assert len(begins) > 7 * 10, f"too little to fill in steps: {len(begins)}"

    viewer = app.BufferViewer(None, terminal, "whole")
    assert viewer._style_source is not None, "nothing was left to fill"
    assert viewer.get_all_text() == text
    assert viewer.buffer.get_char_count() == len(text)
    assert viewer.buffer.get_line_count() == text.count("\n") + 1
    last_line = text.split("\n")[-1]
    start = viewer.buffer.get_iter_at_line(viewer.buffer.get_line_count() - 1)
    end = start.copy()
    end.forward_to_line_end()
    assert viewer.buffer.get_text(start, end, False) == last_line
    # A search finds the number the last line begins with, and selects it there.
    word = last_line.split(" ")[0]
    assert len(word) == 5 and word.isdigit(), word
    viewer.search.set_text(word)
    assert viewer.find(forward=True) is True
    assert viewer.get_selected_text() == word
    selected_at = viewer.buffer.get_selection_bounds()[0]
    assert selected_at.get_line() == viewer.buffer.get_line_count() - 1
    # The first runs have their tags, and the last do not yet.
    first = viewer.buffer.get_iter_at_offset(begins[0]).get_tags()
    last = viewer.buffer.get_iter_at_offset(begins[-1]).get_tags()
    assert [tag for tag in first if tag is not viewer.match_tag] != []
    assert [tag for tag in last if tag is not viewer.match_tag] == []

    viewer.show_all()
    filled(viewer)
    assert viewer.get_all_text() == text
    same_tags(viewer.buffer, expected.buffer, "after the fill", ignoring=viewer.match_tag)
    same_tag_table(viewer, expected, "after the fill")
    viewer.destroy()


def a_viewer_closed_during_the_fill() -> None:
    """Closing the window ends the fill, however it is closed: no source is left, and the
    loop runs on without a step of a window that is gone."""
    app.BufferViewer.STYLE_SLICE = 7
    terminal = console()
    fed(terminal, mixed(0, LINES))
    context = GLib.MainContext.default()

    for how in ("destroy", "close"):
        viewer = app.BufferViewer(None, terminal, how)
        viewer.show_all()
        # A step has run, and many more are due: each waits STYLE_DELAY after the last.
        assert until(lambda viewer=viewer: viewer._style_next > 7, 5), "the fill took no step"
        source = viewer._style_source
        assert source is not None, "the fill was over before the window closed"
        assert context.find_source_by_id(source) is not None
        getattr(viewer, how)()
        if how == "close":
            # What the window manager's button does: GTK queues it for the main loop.
            until(lambda viewer=viewer: viewer._style_source is None, 5)
        assert viewer._style_source is None, how
        assert viewer._style_ranges == [], how
        assert context.find_source_by_id(source) is None, how
        pump(0.3)  # long enough for the step that was due to have run
        assert viewer._style_source is None, how


def refresh_during_the_fill() -> None:
    """Refresh replaces the text, so the fill of the old text stops, and the new text is
    filled as a new viewer's is: the same text and tags, though the terminal holds more now."""
    app.BufferViewer.STYLE_SLICE = 20
    terminal = console()
    fed(terminal, mixed(0, LINES))
    html_before, _ = the_export(terminal)
    fed(terminal, mixed(LINES, 40))  # the terminal holds more by the time of the refresh
    html, expected = the_export(terminal)
    assert html != html_before
    # The viewer is handed the export of each moment, so that the change between them happens
    # exactly where the test says, and not as long as a main loop takes to read what is fed.
    shown = {"html": html_before}
    app.terminal_buffer_html = lambda _terminal: shown["html"]
    context = GLib.MainContext.default()

    viewer = app.BufferViewer(None, terminal, "refresh")
    viewer.show_all()
    assert until(lambda: viewer._style_next > 20, 5), "the fill took no step"
    old = viewer._style_source
    assert old is not None, "the fill was over before the refresh"
    assert context.find_source_by_id(old) is not None

    shown["html"] = html
    viewer.refresh()
    assert context.find_source_by_id(old) is None, "the old fill still has its source"
    assert viewer._style_source is not None and viewer._style_source != old
    assert viewer.get_all_text() == text_of(expected.buffer)
    assert viewer._style_next == 20, "the new fill did not begin at its first step"
    filled(viewer)
    assert viewer.get_all_text() == text_of(expected.buffer)
    same_tags(viewer.buffer, expected.buffer, "after a refresh")
    same_tag_table(viewer, expected, "after a refresh")

    fresh = app.BufferViewer(None, terminal, "fresh")
    fresh.show_all()
    filled(fresh)
    same_tags(viewer.buffer, fresh.buffer, "against a new viewer")
    assert fresh.get_all_text() == viewer.get_all_text()
    viewer.destroy()
    fresh.destroy()


def a_loop_that_waits_for_gtk_does_not_run_the_fill() -> None:
    """The five `while Gtk.events_pending(): Gtk.main_iteration()` loops of GCM must not run
    the fill (#175): a step is a timeout armed when the one before ends, so it is not ready
    for STYLE_DELAY after it, and the loop ends. And the delay really is that long."""
    terminal = console()
    fed(terminal, mixed(0, LINES))
    steps: list[tuple[float, float]] = []
    real_step = app.BufferViewer._style_step
    real_arm = app.BufferViewer._style_arm

    def timed_step(self: Any, slowed: float = 0.0) -> bool:
        began = time.perf_counter()
        time.sleep(slowed)
        try:
            return bool(real_step(self))
        finally:
            steps.append((began, time.perf_counter()))

    def arm_as_idle(self: Any) -> None:
        """What the fill must not be: an idle, which is ready all the time."""

        def more() -> bool:
            if self._style_step():
                return True
            self._style_source = None
            return False

        self._style_source = GLib.idle_add(more, priority=GLib.PRIORITY_DEFAULT_IDLE)

    def fill_with_a_loop(fault: bool) -> tuple[Any, int, int]:
        """A viewer of many steps, each longer than the interval between them, and what a
        loop of GCM's leaves of its fill: (viewer, ranges in all, ranges before the loop)."""
        app.BufferViewer.STYLE_SLICE = 20
        app.BufferViewer.STYLE_DELAY = 50
        app.BufferViewer._style_step = lambda self: timed_step(self, 0.06)
        app.BufferViewer._style_arm = arm_as_idle if fault else real_arm
        viewer = app.BufferViewer(None, terminal, "trap")
        viewer.show_all()
        total = len(viewer._style_ranges)
        assert total > 20 * 10, f"too little to fill in many steps: {total}"
        settle()  # GTK's own work, once the window is shown
        time.sleep(0.07)  # so that a step is due, however the fill is arranged
        before = viewer._style_next
        settle()
        return viewer, total, before

    try:
        # The gap between the end of a step and the start of the next is never less than the
        # delay: GLib never runs a timeout early.
        app.BufferViewer.STYLE_SLICE = 7
        app.BufferViewer._style_step = timed_step
        viewer = app.BufferViewer(None, terminal, "gap")
        viewer.show_all()
        filled(viewer)
        viewer.destroy()
        gaps = [later[0] - earlier[1] for earlier, later in zip(steps, steps[1:], strict=False)]
        assert len(steps) > 40, len(steps)
        assert min(gaps) >= app.BufferViewer.STYLE_DELAY / 1000, min(gaps)

        # The viewer as it is: the loop ends with the fill unfinished.
        viewer, total, before = fill_with_a_loop(fault=False)
        assert viewer._style_source is not None, "the loop ran the whole fill"
        assert viewer._style_ranges != []
        assert viewer._style_next < total
        assert viewer._style_next - before < total // 2, (before, viewer._style_next, total)
        viewer.destroy()

        # The same loop over a fill that is an idle does run it to the end, which is what
        # shows that this can tell the two.
        control, _total, _before = fill_with_a_loop(fault=True)
        assert control._style_source is None, "the loop should have run an idle to the end"
        assert control._style_ranges == []
        control.destroy()
    finally:
        app.BufferViewer._style_step = real_step
        app.BufferViewer._style_arm = real_arm


SCENARIOS = {
    "tags-equal-the-old-rendering": tags_equal_the_old_rendering,
    "text-is-whole-while-colours-fill-in": text_is_whole_while_colours_fill_in,
    "a-viewer-closed-during-the-fill": a_viewer_closed_during_the_fill,
    "refresh-during-the-fill": refresh_during_the_fill,
    "a-loop-that-waits-for-gtk-does-not-run-the-fill": a_loop_that_waits_for_gtk_does_not_run_the_fill,
}

if SCENARIO not in SCENARIOS:
    raise SystemExit("no scenario " + SCENARIO)
SCENARIOS[SCENARIO]()
print("OK")

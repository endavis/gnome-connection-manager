"""View Buffer opens fast on a long scrollback (#637).

It took 1.8 s to 4.7 s at 50,000 lines, by how much colour the text held, with GCM
unresponsive: the whole scrollback was read as HTML, parsed twice by `html.parser`, and
inserted run by run, a call into GTK for each. Now the HTML is parsed once, by
`utils/vtehtml.py` (tests/test_vtehtml.py holds that to the old parser), the text goes in with
one `insert`, and the styled runs are tagged by offset: the first `BufferViewer.STYLE_SLICE`
of them before the window shows, the rest from timeouts, a step each. The text is whole from
the start, so search, copy, Save As and the end of the buffer do not wait for the colours.

The tests here count the work with fakes, no clock in them, and then run the viewer against a
real Vte.Terminal and a real Gtk.TextView in a process of its own, on an Xvfb of its own: the
tags on every character must be what the old run-by-run loop gave, the fill must stop with its
window and with a refresh, and a loop that waits for GTK, as GCM has five, must not run it.
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from tests.test_connections import glib_complaints
from tests.test_console_window import _private_display
from tests.test_wmain import (
    ALT_SCREEN_HTML,
    BLANK_ROWS_HTML,
    BufferTerminal,
    FakeTextBuffer,
    FakeTextIter,
)

REPO = Path(__file__).resolve().parents[1]
HELPER = REPO / "tests" / "helpers" / "buffer_viewer_check.py"


class RecordingBuffer(FakeTextBuffer):
    """A text buffer that keeps how it was asked to fill: each insert, and each tag put on."""

    def __init__(self) -> None:
        super().__init__()
        self.inserts: list[str] = []
        self.tagged_inserts: list[str] = []
        self.created = 0

    def insert(self, end: Any, text: str) -> None:
        self.inserts.append(text)
        super().insert(end, text)

    def insert_with_tags(self, end: Any, text: str, tag: Any) -> None:
        self.tagged_inserts.append(text)
        super().insert_with_tags(end, text, tag)

    def create_tag(self, *args: Any, **kwargs: Any) -> Any:
        self.created += 1
        return super().create_tag(*args, **kwargs)


class FakeGLib:
    """The part of GLib the fill uses: it keeps what it is asked for, and the test runs the
    callbacks, as GLib would, one at a time."""

    PRIORITY_DEFAULT_IDLE = 200

    def __init__(self) -> None:
        self.sources: dict[int, tuple[int, Any, int]] = {}
        self.armed: list[tuple[int, Any, int]] = []
        self.removed: list[int] = []
        self._next = 40

    def timeout_add(self, interval: int, function: Any, *data: Any, priority: int = 0) -> int:
        assert data == ()
        self._next += 1
        self.sources[self._next] = (interval, function, priority)
        self.armed.append((interval, function, priority))
        return self._next

    def source_remove(self, source_id: int) -> bool:
        # GLib reports a source that is not there as a critical, so this fails the test too.
        self.removed.append(source_id)
        del self.sources[source_id]
        return True

    def dispatch(self) -> Any:
        """Run the one source there is, as GLib does: the source is gone once its callback
        has answered False, and the callback may have armed another meanwhile."""
        assert len(self.sources) == 1, self.sources
        (source_id, (_interval, function, _priority)) = next(iter(self.sources.items()))
        answer = function()
        self.sources.pop(source_id, None)
        return answer


def styled_html(count: int) -> str:
    """`count` bold runs, each between runs that are not, and a blank row at the end."""
    return "<pre>a" + "<b>b</b>a" * count + "\n</pre>"


def viewer_of(app_module: Any, monkeypatch: pytest.MonkeyPatch, html: str, slice_size: int) -> Any:
    """A BufferViewer that reads `html`, over a recording buffer, with a GLib that keeps the
    callbacks: made without `__init__`, which needs a window, as test_wmain's viewer is."""
    glib = FakeGLib()
    monkeypatch.setattr(app_module, "GLib", glib)
    monkeypatch.setattr(app_module, "terminal_buffer_html", lambda _terminal: html)
    viewer = object.__new__(app_module.BufferViewer)
    viewer.terminal = object()
    viewer.buffer = RecordingBuffer()
    viewer._style_tags = {}
    viewer.STYLE_SLICE = slice_size
    viewer.glib = glib  # kept with it for the test, not a part of the class
    return viewer


@pytest.mark.parametrize("count", [0, 1, 7, 8, 30, 500])
def test_the_fill_is_one_insert_and_a_tag_for_each_styled_run_in_steps(
    app_module: Any, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    slice_size = 7
    viewer = viewer_of(app_module, monkeypatch, styled_html(count), slice_size)
    glib, buffer = viewer.glib, viewer.buffer

    assert viewer.render_styled() is True

    # The text is whole as soon as render_styled returns, however many runs there are: one
    # insert, never a run by run one, and the blank row at the end is not in it.
    assert buffer.inserts == ["a" + "ba" * count]
    assert buffer.tagged_inserts == []
    assert buffer.text == "a" + "ba" * count
    # The first slice is tagged, and the rest wait: one timeout is armed, if any is left.
    assert len(buffer.applied) == min(count, slice_size)
    assert len(glib.sources) == (1 if count > slice_size else 0)

    answers = []
    while glib.sources:
        answers.append(glib.dispatch())
        assert len(glib.sources) <= 1, "the steps are armed one at a time"

    expected_steps = max(math.ceil(count / slice_size) - 1, 0)
    assert answers == [False] * expected_steps, "a step never asks to be run again"
    assert len(glib.armed) == expected_steps
    # Each is a timeout of its own at the delay and below the priority GTK draws with.
    assert set(glib.armed) <= {(viewer.STYLE_DELAY, viewer._style_more, glib.PRIORITY_DEFAULT_IDLE)}
    assert viewer.STYLE_DELAY == 5
    # Every styled run is tagged once, by its offsets, with the one tag a style has.
    offsets = [(start, end) for _tag, start, end in buffer.applied]
    assert offsets == [(2 * number + 1, 2 * number + 2) for number in range(count)]  # the `b`s
    assert len({tag for tag, _start, _end in buffer.applied}) == min(count, 1)
    assert buffer.created == min(count, 1) == len(viewer._style_tags)
    # Nothing is left registered, or to do.
    assert glib.sources == {} and glib.removed == []
    assert viewer._style_source is None
    assert viewer._style_ranges == [] and viewer._style_next == 0


def test_stopping_the_fill_removes_its_source_once(
    app_module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    viewer = viewer_of(app_module, monkeypatch, styled_html(30), 7)
    glib = viewer.glib
    viewer.render_styled()
    (source,) = glib.sources
    assert viewer._style_source == source
    assert glib.dispatch() is False  # one step, which arms the next
    (source,) = glib.sources

    viewer._stop_styling()

    assert glib.sources == {} and glib.removed == [source]
    assert viewer._style_source is None
    assert viewer._style_ranges == [] and viewer._style_next == 0
    viewer._stop_styling()  # a window already closed, or a refresh with nothing to stop
    assert glib.removed == [source]


def test_a_step_that_has_run_leaves_no_source_to_remove(
    app_module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """GLib reports a source that is not there when it is removed, so a step that has run
    must not keep its id: closing the window after the last step removes nothing."""
    viewer = viewer_of(app_module, monkeypatch, styled_html(10), 7)
    glib = viewer.glib
    viewer.render_styled()
    glib.dispatch()
    assert viewer._style_source is None and glib.sources == {}

    viewer._stop_styling()

    assert glib.removed == []


def test_tags_are_made_for_every_styled_run_though_a_run_may_fall_in_what_is_cut(
    app_module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The export ends in blank rows, which the text is cut of. The old loop made a run's tag
    before it inserted the run, and cut after, so a run wholly in the cut had made its tag, and
    the tags were made in the order of the runs: that order is their priority. A run that
    begins in the cut is not tagged, and one that crosses it is tagged as far as the text goes."""
    html = '<pre><i>x</i><b>b\n</b><font color="#C00000">\n</font>\n<u style="a:b">\n</u></pre>'
    viewer = viewer_of(app_module, monkeypatch, html, 100)

    assert viewer.render_styled() is True

    assert viewer.buffer.text == "xb"
    assert [(start, end) for _tag, start, end in viewer.buffer.applied] == [(0, 1), (1, 2)]
    # Four styles, so four tags, in the order their runs come.
    assert list(viewer._style_tags) == [
        (("italic", True),),
        (("bold", True),),
        (("foreground", "#C00000"),),
        (("underline", True),),
    ]
    assert viewer.buffer.created == 4


def test_a_run_of_a_style_met_before_makes_no_new_tag(
    app_module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = "<pre><b><i>x</i></b> <i><b>y</b></i> <b>z</b></pre>"
    viewer = viewer_of(app_module, monkeypatch, html, 100)

    viewer.render_styled()

    # Bold italic however the two are nested, and bold: two tags for three runs.
    assert viewer.buffer.created == 2
    tags = [tag for tag, _start, _end in viewer.buffer.applied]
    assert len(tags) == 3 and tags[0] is tags[1] and tags[2] is not tags[0]


def test_nothing_to_render_still_returns_false_and_leaves_no_fill(
    app_module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    viewer = viewer_of(app_module, monkeypatch, BLANK_ROWS_HTML, 7)

    assert viewer.render_styled() is False
    assert viewer.buffer.inserts == []
    assert viewer.glib.sources == {}


def test_an_export_with_one_styled_run_is_tagged_before_it_returns(
    app_module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A buffer of no more than a slice is complete as it was: no timeout is armed."""
    viewer = viewer_of(app_module, monkeypatch, ALT_SCREEN_HTML, 7)

    assert viewer.render_styled() is True

    assert viewer.buffer.text == "ALT row"
    assert [(start, end) for _tag, start, end in viewer.buffer.applied] == [(0, 7)]
    assert viewer.glib.armed == []


def test_the_viewer_parses_the_export_once(
    app_module: Any, monkeypatch: pytest.MonkeyPatch
) -> None:
    """`terminal_buffer_html` parsed it too, to learn whether it holds any text, and the
    viewer then parsed it again: half of the time parsing took."""
    glib = FakeGLib()
    monkeypatch.setattr(app_module, "GLib", glib)
    parsed: list[str] = []
    real = app_module.vtehtml.parse_vte_html

    def counting(html: Any) -> Any:
        parsed.append(html)
        return real(html)

    monkeypatch.setattr(app_module.vtehtml, "parse_vte_html", counting)
    viewer = object.__new__(app_module.BufferViewer)
    viewer.terminal = BufferTerminal(app_module, held=["one", "two"])
    viewer.buffer = RecordingBuffer()
    viewer._style_tags = {}

    assert viewer.render_styled() is True

    assert parsed == ["<pre>one\ntwo\n</pre>"]
    assert viewer.buffer.text == "one\ntwo"


@pytest.mark.parametrize(
    ("held", "screen", "expected"),
    [
        (["scrollback line"], {"html": ALT_SCREEN_HTML}, "<pre>scrollback line\n</pre>"),
        (["", "", ""], {"html": ALT_SCREEN_HTML}, ALT_SCREEN_HTML),
        (["", "", ""], {"html": BLANK_ROWS_HTML}, BLANK_ROWS_HTML),
        (["", "", ""], {"html": ""}, None),
        (["   ", "  "], {}, None),
    ],
    ids=["text in the range", "blank range, screen with text", "both blank", "empty", "no screen"],
)
def test_terminal_buffer_html_parses_nothing(
    app_module: Any,
    monkeypatch: pytest.MonkeyPatch,
    held: list[str],
    screen: dict[str, str],
    expected: str | None,
) -> None:
    """Whether the export holds text is answered without parsing it, so the same rows give the
    same answers as test_wmain's tests of `terminal_buffer_html`, with the parser unable to run."""

    def refuse(_html: Any) -> Any:
        raise AssertionError("terminal_buffer_html parsed the export")

    monkeypatch.setattr(app_module.vtehtml, "parse_vte_html", refuse)
    terminal = BufferTerminal(app_module, held=held, screen=screen)

    assert app_module.terminal_buffer_html(terminal) == expected


def test_the_fakes_match_the_real_api() -> None:
    """A fake that offers what the real one lacks is how #30 and #41 shipped. FakeGLib is
    what the viewer's fill is given in place of GLib, so the calls it takes are made against
    the real GLib here, with the answers the fill relies on."""
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Gtk", "3.0")
    from gi.repository import GLib, Gtk

    assert FakeGLib.PRIORITY_DEFAULT_IDLE == GLib.PRIORITY_DEFAULT_IDLE
    context = GLib.MainContext.default()
    source = GLib.timeout_add(60_000, lambda: False, priority=GLib.PRIORITY_DEFAULT_IDLE)
    assert context.find_source_by_id(source) is not None
    assert GLib.source_remove(source) is True
    assert context.find_source_by_id(source) is None

    for fake, real in ((RecordingBuffer, Gtk.TextBuffer), (FakeTextIter, Gtk.TextIter)):
        offered = [name for name in dir(fake) if not name.startswith("_")]
        assert offered, f"{fake.__name__} offers nothing to check"
        for name in offered:
            assert hasattr(real, name), f"{real.__name__} has no {name}"


# -- against a real Vte.Terminal and a real Gtk.TextView ---------------------------------


@pytest.mark.skipif(shutil.which("Xvfb") is None, reason="needs Xvfb for a display of its own")
@pytest.mark.parametrize(
    "scenario",
    [
        "tags-equal-the-old-rendering",
        "text-is-whole-while-colours-fill-in",
        "a-viewer-closed-during-the-fill",
        "refresh-during-the-fill",
        "a-loop-that-waits-for-gtk-does-not-run-the-fill",
    ],
)
def test_the_viewer_fills_in_steps_against_real_gtk(scenario: str, tmp_path: Path) -> None:
    pytest.importorskip("gi", reason="PyGObject not available")
    process, display = _private_display()
    environment = dict(os.environ, DISPLAY=display, GDK_BACKEND="x11")
    for name in ("WAYLAND_DISPLAY", "GDK_SCALE", "GDK_DPI_SCALE", "XDG_CONFIG_HOME"):
        environment.pop(name, None)
    try:
        result = subprocess.run(
            [sys.executable, str(HELPER), scenario, str(tmp_path)],
            capture_output=True,
            text=True,
            cwd=REPO,
            env=environment,
            timeout=180,
        )
    finally:
        process.terminate()
        process.wait()

    assert result.returncode == 0, result.stderr[-3000:] + result.stdout[-1500:]
    assert "OK" in result.stdout
    # PyGObject prints what a signal handler or a timeout raises, and carries on.
    assert "Traceback" not in result.stderr, result.stderr[-3000:]
    assert glib_complaints(result.stderr) == []

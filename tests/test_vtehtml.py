"""Tests for parsing VTE's HTML grid export into styled runs."""

from __future__ import annotations

import os
import random
import subprocess
import sys
import types
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest

from gnome_connection_manager.utils import vtehtml
from gnome_connection_manager.utils.vtehtml import parse_vte_html, plain_text

Runs = list[tuple[str, dict[str, Any]]]


# -- the oracle: the parser as it was before #637 ------------------------------------
#
# `html.parser` read every tag of the export, twice, and took about half of the time View
# Buffer needed at 50,000 lines. `parse_vte_html` now reads the markup VTE writes without it
# and hands any other markup to the code below, which it keeps. This is that code as it
# stood, with nothing but its names changed to live here, and it is what the fast path has
# to equal: on every document the fast path takes, and on every one it does not. Do not
# "fix" it: a difference from the module is what the tests below look for.

_OLD_FLAG_TAGS = {
    "b": vtehtml.BOLD,
    "i": vtehtml.ITALIC,
    "u": vtehtml.UNDERLINE,
    "strike": vtehtml.STRIKETHROUGH,
}


def old_style_property(style: str, name: str) -> str | None:
    for declaration in style.split(";"):
        key, separator, value = declaration.partition(":")
        if separator and key.strip() == name:
            return value.strip()
    return None


class OldCollector(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.runs: Runs = []
        self._stack: list[dict[str, Any]] = []

    def _style(self) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for frame in self._stack:
            merged.update(frame)
        return merged

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        attributes = dict(attrs)
        frame: dict[str, Any] = {}
        if tag == "font" and attributes.get("color"):
            frame[vtehtml.FOREGROUND] = attributes["color"]
        elif tag == "span":
            background = old_style_property(attributes.get("style", ""), "background-color")
            if background:
                frame[vtehtml.BACKGROUND] = background
        elif tag in _OLD_FLAG_TAGS:
            frame[_OLD_FLAG_TAGS[tag]] = True
        # `pre` carries nothing, and an unknown tag contributes nothing rather than
        # being dropped: its text still has to reach the output.
        self._stack.append(frame)

    def handle_endtag(self, tag: str) -> None:
        if self._stack:
            self._stack.pop()

    def handle_data(self, data: str) -> None:
        if data:
            self.runs.append((data, self._style()))


def old_parse_vte_html(html: str | None) -> Runs:
    if not html:
        return []
    collector = OldCollector()
    collector.feed(html)
    collector.close()

    merged: Runs = []
    for text, style in collector.runs:
        if merged and merged[-1][1] == style:
            merged[-1] = (merged[-1][0] + text, style)
        else:
            merged.append((text, style))
    return merged


def styles(html):
    return [(text, style) for text, style in parse_vte_html(html)]


def test_plain_text_carries_no_style():
    assert styles("<pre>hello\n</pre>") == [("hello\n", {})]


def test_foreground_colour():
    runs = styles('<pre><font color="#C00000">red</font></pre>')

    assert runs == [("red", {vtehtml.FOREGROUND: "#C00000"})]


def test_background_colour_comes_from_the_style_property():
    runs = styles('<pre><span style="background-color:#0000C0">bg</span></pre>')

    assert runs == [("bg", {vtehtml.BACKGROUND: "#0000C0"})]


@pytest.mark.parametrize(
    ("markup", "attribute"),
    [
        ("<b>x</b>", vtehtml.BOLD),
        ("<i>x</i>", vtehtml.ITALIC),
        ('<u style="text-decoration-style:solid">x</u>', vtehtml.UNDERLINE),
        ("<strike>x</strike>", vtehtml.STRIKETHROUGH),
    ],
)
def test_attribute_tags(markup, attribute):
    assert styles(f"<pre>{markup}</pre>") == [("x", {attribute: True})]


def test_nested_tags_combine():
    runs = styles('<pre><font color="#00C000"><b>bold green</b></font></pre>')

    assert runs == [("bold green", {vtehtml.FOREGROUND: "#00C000", vtehtml.BOLD: True})]


def test_blink_is_ignored_but_its_text_survives():
    """There is no Gtk.TextTag for blinking, and a blinking log helps nobody."""
    assert styles("<pre><blink>still here</blink></pre>") == [("still here", {})]


def test_an_unknown_tag_does_not_swallow_its_text():
    assert styles("<pre><wat>kept</wat></pre>") == [("kept", {})]


def test_an_unknown_tag_does_not_unwind_a_real_one():
    """Every start must push and every end must pop, or styles leak past their close."""
    runs = styles('<pre><font color="#FF0000">a<wat>b</wat>c</font>d</pre>')

    assert runs == [("abc", {vtehtml.FOREGROUND: "#FF0000"}), ("d", {})]


def test_entities_are_decoded():
    """VTE escapes & < > " on the way out; the buffer must show the originals."""
    runs = styles("<pre>a &amp; b &lt;tag&gt; &quot;q&quot;</pre>")

    assert runs == [('a & b <tag> "q"', {})]


def test_unicode_passes_through():
    assert styles("<pre>é中文 😀</pre>") == [("é中文 😀", {})]


def test_adjacent_runs_with_the_same_style_are_merged():
    """Otherwise a few hundred lines become thousands of one-character tag applications."""
    runs = styles("<pre>one<blink>two</blink>three</pre>")

    assert runs == [("onetwothree", {})]


def test_styles_are_not_merged_across_a_change():
    runs = styles('<pre>a<font color="#FF0000">b</font>c</pre>')

    assert [text for text, _ in runs] == ["a", "b", "c"]


def test_plain_text_reconstructs_every_character():
    html = '<pre>plain\n<font color="#C00000">RED</font> <b>B</b>\na &amp; b\n</pre>'

    assert plain_text(parse_vte_html(html)) == "plain\nRED B\na & b\n"


@pytest.mark.parametrize("html", ["", None])
def test_empty_input(html):
    assert parse_vte_html(html) == []


def test_unclosed_tags_do_not_raise():
    """The parser must never be the reason the viewer fails to open."""
    assert plain_text(parse_vte_html('<pre><font color="#FF0000">dangling')) == "dangling"


def test_a_stray_close_tag_does_not_raise():
    assert plain_text(parse_vte_html("<pre>a</b>b</pre>")) == "ab"


def test_a_font_tag_without_a_colour_gives_none():
    assert styles('<pre><font face="monospace">plain</font></pre>') == [("plain", {})]


def test_a_span_without_a_style_gives_no_background():
    assert styles("<pre><span>plain</span></pre>") == [("plain", {})]


def test_the_background_is_found_among_other_declarations():
    runs = styles('<pre><span style="color: red; background-color: #0000C0">bg</span></pre>')

    assert runs == [("bg", {vtehtml.BACKGROUND: "#0000C0"})]


# -- the fast path against the oracle (#637) ---------------------------------------
#
# `parse_vte_html` reads the markup VTE writes without `html.parser`, and anything else with
# it. Each test below compares the module with the oracle above, never with a list of runs
# written out, since what it has to equal is what `html.parser` made of the document. The
# `collectors` fixture says which of the two read it: a `_Collector` is built only by
# `html.parser`'s reader.


@pytest.fixture
def collectors(monkeypatch: pytest.MonkeyPatch) -> list[int]:
    """One entry for each `html.parser` reader the module builds."""
    built: list[int] = []
    real = vtehtml._Collector

    def counting() -> Any:
        built.append(1)
        return real()

    monkeypatch.setattr(vtehtml, "_Collector", counting)
    return built


# Text between tags, as VTE writes it and as an edit might leave it. None holds a `<`, which
# would begin something. Wide, combining and emoji characters, every entity VTE writes, a
# numeric one, one that is whitespace once read (`&nbsp;`), two that read as nothing at all
# (`&#1;`, and `&#0;` as the replacement character), an `&amp` with no `;`, and a bare `&`.
TEXTS = [
    "plain",
    " ",
    "\n",
    "two words",
    "a &amp; b",
    "&lt;tag&gt;",
    "&quot;q&quot; &apos;s&apos;",
    "&#38; &#x26; &#60;",
    "&nbsp;",
    "&nbsp;&nbsp;",
    "café \u4e2d\u6587 \U0001f600 e\u0301",
    "x > y",
    "a & b",
    "&amp",
    "&bogus;",
    "tab\there",
    "",
    "line\r\nbreak",
    "\u2028\u2029",
    "&#1;",
    "&#0;",
    "&#x7f;",
    "&#1;&#2;",
    "&amp;&#1;",
]
# Start tags of VTE's shape: the vocabulary, with an attribute VTE does not write, an
# attribute written twice, an empty value, and a value that holds a newline.
OPENS = [
    '<font color="#C00000">',
    '<font color="#00C000">',
    '<font color="">',
    "<font>",
    '<font face="x">',
    '<font color="#aaa" color="#bbb">',
    '<span style="background-color:#0000C0">',
    '<span style="text-decoration-line:overline">',
    '<span style="color: red; background-color: #123456">',
    '<span style="a:b;\nbackground-color:#654321">',
    "<span>",
    "<b>",
    "<i>",
    '<u style="text-decoration-style:solid">',
    '<u style="text-decoration-style:solid;text-decoration-color:#FF0000">',
    "<u>",
    "<strike>",
    "<blink>",
    "<pre>",
    '<b data-x="1" y="2">',
]
CLOSES = [f"</{name}>" for name in ("font", "span", "b", "i", "u", "strike", "blink", "pre")]
SEEDS = range(300)


def random_pieces(seed: int) -> list[str]:
    """The pieces of a document of VTE's shape, as unlike what VTE writes as a random walk
    can make it: text before the first tag, stray end tags, tags never closed, empty
    elements, the same tag inside itself, and elements of one style side by side."""
    chance = random.Random(seed)
    # One in ten is long enough for styles to repeat many times over.
    size = 400 if seed % 10 == 0 else 40
    pieces = []
    for _ in range(chance.randint(0, size)):
        roll = chance.random()
        if roll < 0.35:
            pieces.append(chance.choice(TEXTS))
        elif roll < 0.65:
            pieces.append(chance.choice(OPENS))
        else:
            pieces.append(chance.choice(CLOSES))
    return pieces


def random_document(seed: int) -> str:
    return "".join(random_pieces(seed))


def test_documents_of_vtes_shape_are_read_as_html_parser_reads_them(
    collectors: list[int],
) -> None:
    """The one test of the fast path's exactness: runs, styles and merges, and the answer
    `has_text` gives, equal to the oracle's over 300 random documents, none of which is
    read by `html.parser`."""
    for seed in SEEDS:
        document = random_document(seed)
        expected = old_parse_vte_html(document)

        assert parse_vte_html(document) == expected, (seed, document)
        assert vtehtml.has_text(document) == bool(plain_text(expected).strip()), (seed, document)
        assert collectors == [], (seed, document)


def test_the_documents_the_oracle_is_given_hold_what_they_are_meant_to() -> None:
    """The comparison above means nothing if the documents are alike or one-sided."""
    documents = [random_document(seed) for seed in SEEDS]
    runs = [old_parse_vte_html(document) for document in documents]
    seen = {key for run in runs for _text, style in run for key in style}

    assert len(set(documents)) > 250
    assert seen == {
        vtehtml.FOREGROUND,
        vtehtml.BACKGROUND,
        vtehtml.BOLD,
        vtehtml.ITALIC,
        vtehtml.UNDERLINE,
        vtehtml.STRIKETHROUGH,
    }
    assert sum(1 for run in runs if len(run) >= 2) > 150  # 204 measured: styles change
    assert sum(1 for run in runs if not run) > 0  # and some hold nothing at all,
    assert sum(1 for run in runs if run and not plain_text(run).strip()) > 0  # or no text,
    assert sum(1 for run in runs if plain_text(run).strip()) > 200  # most hold some


# Markup that is not VTE's shape. Each is a piece of a document: html.parser reads it, and
# what it makes of it, a tag, a comment, text, is what the module must still give.
OTHER_MARKUP = [
    "<wat>",
    "</wat>",
    "<script>x</script>",
    "<style>b { color: red }</style>",
    "<!-- a comment -->",
    "<!DOCTYPE html>",
    "<?xml version='1.0'?>",
    "<",
    "< b >",
    "a < b",
    "<b",
    '<b a="x',
    '<b a= "x>y">z</b>',
    '<font color="a>b">z</font>',
    "<font color='#FF0000'>z</font>",
    "<font color=#FF0000>z</font>",
    "<font color>z</font>",
    "<B>z</B>",
    '<FONT COLOR="#FF0000">z</FONT>',
    "<b/>z",
    "<b />z",
    "</b >",
    "</b foo>",
    '<b  a="1">z</b>',
    '<b\ta="1">z</b>',
    '<font color="&#35;FF0000">z</font>',
    '<font color="a&amp;b">z</font>',
    '<font color="x<y">z</font>',
    '<font Color="#FF0000">z</font>',
    '<span style="background-color:#0000C0" >z</span>',
    "<br>",
    '<a href="x">z</a>',
    "<pre\n>z</pre>",
]
REGULAR_BODY = '<pre>a <font color="#C00000">b</font> <b>c</b>\n</pre>'


@pytest.mark.parametrize("markup", OTHER_MARKUP)
def test_other_markup_is_left_to_html_parser(markup: str, collectors: list[int]) -> None:
    for document in (markup, f"<pre>{markup}</pre>", REGULAR_BODY * 3 + markup):
        del collectors[:]
        expected = old_parse_vte_html(document)

        assert parse_vte_html(document) == expected, document
        assert collectors, f"html.parser was not asked to read {document!r}"
        assert vtehtml.has_text(document) == bool(plain_text(expected).strip()), document


def test_other_markup_among_random_documents_is_read_as_html_parser_reads_it(
    collectors: list[int],
) -> None:
    """The same random walk with the other markup let in anywhere, so that a tag is where no
    test thought to put it. The fast path takes a document only if every `<` in it is VTE's,
    so a document with one piece of the other markup goes to `html.parser`, and a document
    that drew none is read by the fast path."""
    drawn_any = 0
    for seed in SEEDS:
        chance = random.Random(f"other {seed}")
        pieces = random_pieces(seed)
        drawn = chance.randint(0, 2)
        for _ in range(drawn):
            pieces.insert(chance.randint(0, len(pieces)), chance.choice(OTHER_MARKUP))
        document = "".join(pieces)
        expected = old_parse_vte_html(document)

        assert parse_vte_html(document) == expected, (seed, document)
        assert bool(collectors) == bool(drawn), (seed, document)
        del collectors[:]
        assert vtehtml.has_text(document) == bool(plain_text(expected).strip()), (seed, document)
        del collectors[:]
        drawn_any += bool(drawn)

    assert 150 < drawn_any < len(SEEDS)  # both kinds of document are in the run


def test_a_text_that_is_empty_once_read_makes_no_run(collectors: list[int]) -> None:
    """`&#1;` is read as nothing, so the `c` after it joins the `a` before it: that was so
    when html.parser handed each text on, and a fast path that tested the text before it
    was read made three runs of it."""
    document = "a<b>&#1;</b>c"

    assert parse_vte_html(document) == [("ac", {})] == old_parse_vte_html(document)
    assert parse_vte_html("&#1;<b>x</b>") == [("x", {vtehtml.BOLD: True})]
    assert not vtehtml.has_text("<pre>&#1;&#2;</pre>")
    assert collectors == []


def test_thousands_of_pieces_of_one_style_make_one_run(collectors: list[int]) -> None:
    unstyled = "a<blink>b</blink>" * 2500
    nested = "<pre>" + "<b>x</b>y" * 2500 + "</pre>"

    assert parse_vte_html(unstyled) == [("ab" * 2500, {})] == old_parse_vte_html(unstyled)
    assert parse_vte_html(nested) == old_parse_vte_html(nested)
    assert len(parse_vte_html(nested)) == 5000
    assert collectors == []


def test_each_run_has_a_dict_of_its_own() -> None:
    runs = parse_vte_html("<b>a</b>x<b>b</b>y<b>c</b>")
    styles_given = [style for _text, style in runs]

    assert [text for text, _style in runs] == ["a", "x", "b", "y", "c"]
    assert styles_given[0] == styles_given[2] == styles_given[4] == {vtehtml.BOLD: True}
    assert len({id(style) for style in styles_given}) == 5
    styles_given[0]["extra"] = True
    assert styles_given[2] == {vtehtml.BOLD: True}
    assert parse_vte_html("<b>a</b>x<b>b</b>y<b>c</b>")[0][1] == {vtehtml.BOLD: True}


def test_a_repeated_attribute_is_the_last_as_html_parser_makes_it() -> None:
    document = '<font color="#aaaaaa" color="#bbbbbb">x</font>'

    assert parse_vte_html(document) == [("x", {vtehtml.FOREGROUND: "#bbbbbb"})]
    assert parse_vte_html(document) == old_parse_vte_html(document)


def test_the_shapes_a_real_export_holds_are_read_by_the_fast_path(collectors: list[int]) -> None:
    """Three rows of the kinds VTE 0.76 and 0.84 wrote for the exports measured for #637:
    a colour and a background around a flag, an underline with its style, the wide and
    emoji characters raw, and the entities VTE escapes. A change that sent them to
    `html.parser` would keep every answer and lose the speed, which only this shows."""
    document = (
        "<pre>00001 "
        '<span style="background-color:#C0C0C0"><font color="#C00000"><b>bold red on white</b>'
        '</font></span> <font color="#00C0C0"><u style="text-decoration-style:solid">cyan'
        " underlined</u></font>\n"
        '00002 emoji: \U0001f600 <font color="#00C000">\U0001f4a1</font> done\n'
        "00003 <strike>struck</strike> <blink>blinks</blink> <i>it</i> &apos;q&apos; &amp; "
        "&lt;b&gt; &quot;\n</pre>"
    )

    assert parse_vte_html(document) == old_parse_vte_html(document)
    assert len(parse_vte_html(document)) == 11
    assert collectors == []


def test_a_tag_of_vtes_shape_reads_as_its_frame() -> None:
    frame = vtehtml._tag_frame

    assert frame("</b>") is None
    assert frame("</pre>") is None
    assert frame("<pre>") == {}
    assert frame("<blink>") == {}
    assert frame("<b>") == {vtehtml.BOLD: True}
    assert frame("<i>") == {vtehtml.ITALIC: True}
    assert frame("<strike>") == {vtehtml.STRIKETHROUGH: True}
    assert frame('<u style="text-decoration-style:solid">') == {vtehtml.UNDERLINE: True}
    assert frame('<font color="#C00000">') == {vtehtml.FOREGROUND: "#C00000"}
    assert frame('<font color="">') == {}
    assert frame('<font face="x">') == {}
    assert frame('<span style="background-color:#0000C0">') == {vtehtml.BACKGROUND: "#0000C0"}
    assert frame('<span style="text-decoration-line:overline">') == {}
    assert frame("<span>") == {}


@pytest.mark.parametrize(
    "tag", ["<b", "<B>", "<b a>", "<font color=#fff>", "<font color='#fff'>", '<b  a="1">', "<>"]
)
def test_a_tag_that_is_not_of_vtes_shape_is_unfamiliar(tag: str) -> None:
    """`_TAG` lets none of these through to `_tag_frame`; if its shape ever drifts from this
    one, the tag is refused here rather than read as something it is not."""
    with pytest.raises(vtehtml._UnfamiliarError):
        vtehtml._tag_frame(tag)


def count_tag_frames(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    calls: list[str] = []
    real = vtehtml._tag_frame

    def counting(tag: str) -> Any:
        calls.append(tag)
        return real(tag)

    monkeypatch.setattr(vtehtml, "_tag_frame", counting)
    return calls


@pytest.mark.parametrize("repeats", [2, 2000])
def test_each_distinct_tag_is_read_once_however_often_it_occurs(
    repeats: int, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The old reader built an `html.parser` for every tag. Here a tag is looked at once and
    then looked up: five distinct tags are five calls, in 12 tags or in 12,000."""
    calls = count_tag_frames(monkeypatch)
    unit = '<b>x</b><i>y</i><font color="#C00000">z</b>'
    document = unit * repeats

    runs = parse_vte_html(document)

    assert len(calls) == 5, calls
    assert sorted(set(calls)) == sorted(["<b>", "</b>", "<i>", "</i>", '<font color="#C00000">'])
    assert len(runs) == 3 * repeats
    del calls[:]

    blank = '<b> </b><i>\n</i><font color="#C00000">&nbsp;</b>' * repeats

    assert vtehtml.has_text(blank) is False
    assert len(calls) == 5, calls


def test_has_text_does_not_read_what_follows_the_first_text(
    collectors: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    """A text that is not blank settles it, and `html.parser` ends a text at the next `<`
    too, so what comes after cannot change the answer. Markup that is not VTE's after the
    text is never reached; before it, it sends the whole document to `html.parser`."""
    calls = count_tag_frames(monkeypatch)

    assert vtehtml.has_text("<pre>text</pre><wat><") is True
    assert calls == ["<pre>"]  # not the `</pre>` after the text
    del calls[:]
    assert vtehtml.has_text("text<wat>") is True
    assert calls == []
    assert vtehtml.has_text('<pre><b>x</b><font color="a>b">') is True
    assert calls == ["<pre>", "<b>"]
    assert collectors == []

    # A blank text does not settle it, so the markup after it is read, and html.parser reads it.
    assert vtehtml.has_text("<pre> </pre><wat>") is False
    assert len(collectors) == 1
    assert vtehtml.has_text("<pre> </pre><wat>x") is True
    assert len(collectors) == 2
    # Markup of VTE's shape throughout needs no html.parser, whatever it holds.
    assert vtehtml.has_text("<pre>\n\n\n\n</pre>") is False
    assert vtehtml.has_text("<pre>\n\n\n\n</pre>x") is True
    assert len(collectors) == 2


def test_has_text_of_nothing_is_false() -> None:
    assert vtehtml.has_text(None) is False
    assert vtehtml.has_text("") is False
    assert vtehtml.has_text("<pre></pre>") is False
    assert vtehtml.has_text("<pre>&nbsp;</pre>") is False
    assert vtehtml.has_text("<pre>&nbsp;x</pre>") is True
    assert vtehtml.has_text("x") is True


# -- viewer integration (needs a real Gtk.TextView) --------------------------


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for a real window")
def test_the_viewer_applies_colour_and_falls_back_cleanly():
    """conftest stubs gi session-wide, so the real TextView needs its own interpreter."""
    pytest.importorskip("gi", reason="PyGObject not available")
    check = Path(__file__).resolve().parent / "helpers" / "colour_viewer_check.py"
    result = subprocess.run(
        [sys.executable, str(check)],
        capture_output=True,
        text=True,
        cwd=Path(__file__).resolve().parents[1],
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-2500:]
    assert "OK" in result.stdout
    assert "REUSE-OK" in result.stdout
    assert "COLOURS-OK" in result.stdout


# -- the view must follow the terminal's colours ----------------------------


class FakeRGBA:
    def __init__(self, red, green, blue, text):
        self.red, self.green, self.blue = red, green, blue
        self._text = text

    def to_string(self):
        return self._text


class ColourTerminal:
    def __init__(self, background=None, host=None, raises=False):
        self._background = background
        self._raises = raises
        if host is not None:
            self.host = host

    def get_color_background_for_draw(self):
        if self._raises:
            raise RuntimeError("no colour here")
        return self._background


@pytest.mark.parametrize(
    ("rgb", "expected"),
    [
        ((0.0, 0.0, 0.0), "#FFFFFF"),
        ((0.11, 0.11, 0.11), "#FFFFFF"),
        ((1.0, 1.0, 1.0), "#000000"),
        ((0.93, 0.93, 0.92), "#000000"),
    ],
)
def test_contrasting_foreground(app_module, rgb, expected):
    """Picked by luma, because VTE has no getter for its default foreground."""
    assert app_module.contrasting_foreground(FakeRGBA(*rgb, "x")) == expected


def test_contrasting_foreground_without_a_colour(app_module):
    assert app_module.contrasting_foreground(None) == "#FFFFFF"


def test_terminal_colors_take_the_background_from_vte(app_module, monkeypatch):
    """VTE knows its background even when GCM configured none -- its default is black."""
    monkeypatch.setattr(app_module.conf, "FONT_COLOR", "")
    terminal = ColourTerminal(FakeRGBA(0.0, 0.0, 0.0, "rgb(0,0,0)"))

    assert app_module.terminal_colors(terminal) == ("#FFFFFF", "rgb(0,0,0)")


def test_terminal_colors_prefer_the_host_font_colour(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "FONT_COLOR", "#111111")
    host = types.SimpleNamespace(font_color="#ABCDEF")
    terminal = ColourTerminal(FakeRGBA(0.0, 0.0, 0.0, "rgb(0,0,0)"), host=host)

    assert app_module.terminal_colors(terminal)[0] == "#ABCDEF"


def test_terminal_colors_fall_back_to_the_global_font_colour(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "FONT_COLOR", "#123456")
    host = types.SimpleNamespace(font_color="")
    terminal = ColourTerminal(FakeRGBA(0.0, 0.0, 0.0, "rgb(0,0,0)"), host=host)

    assert app_module.terminal_colors(terminal)[0] == "#123456"


def test_terminal_colors_default_to_black_when_vte_will_not_say(app_module, monkeypatch):
    """Never leave the view on the theme background: that is what hid light text."""
    monkeypatch.setattr(app_module.conf, "FONT_COLOR", "")
    terminal = ColourTerminal(raises=True)

    assert app_module.terminal_colors(terminal) == ("#FFFFFF", "#000000")

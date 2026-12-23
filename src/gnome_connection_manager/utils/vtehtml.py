"""Turn VTE's HTML export of a terminal grid into styled runs.

`Vte.Terminal.get_text_range_format(Vte.Format.HTML, ...)` returns the same rows the
plain-text call returns, with attributes attached. The vocabulary is small and already
resolved -- 256-colour and truecolour both arrive as hex, and dim and reverse are
flattened to concrete colours -- so nothing here needs a palette.

Measured on VTE 0.76 and 0.84, which write the same markup for the same input, the whole
vocabulary is:

    pre  font[color]  span[style=background-color]  b  i  u  strike  blink

Content is escaped as &amp; &lt; &gt; &quot; &apos; (a `'` is `&apos;`), which `html.unescape`
undoes for us. Unicode is passed through raw.

`html.parser` took about half of the time View Buffer needed at 50,000 lines (#637), for
the two times the export was parsed, and it has nothing to decide in markup like that. So
`parse_vte_html` reads it with one regular expression and a stack of styles
(`_parse_quickly`), and only where the markup is exactly what VTE writes: every `<` begins
a tag that is a name of the vocabulary above and, for a start tag, any number of
attributes, each written as one space, a lowercase name, `="`, a value with no `"`, `&`,
`<` or `>`, and `"`. For such a document `html.parser` reads each tag as written, and so
does this, which is why the two give the same runs: the tests keep the old reader and hold
the two equal over random documents of that shape. Any other markup, a tag VTE does not
write, a comment, a stray `<`, a quote of another kind, an entity in an attribute, goes
whole to `_parse_with_html_parser`, which is the code that read every document before. So
an input this does not know is read as it always was, and the speed is for what VTE
writes.
"""

from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser
from typing import Any

# Attributes a Gtk.TextTag can express. `blink` is deliberately absent: there is no
# TextTag for it and a blinking log is not worth emulating.
FOREGROUND = "foreground"
BACKGROUND = "background"
BOLD = "bold"
ITALIC = "italic"
UNDERLINE = "underline"
STRIKETHROUGH = "strikethrough"

_FLAG_TAGS = {"b": BOLD, "i": ITALIC, "u": UNDERLINE, "strike": STRIKETHROUGH}

# `[(text, attributes), ...]`, as `parse_vte_html` returns it.
Runs = list[tuple[str, dict[str, Any]]]


def _style_property(style, name):
    for declaration in style.split(";"):
        key, separator, value = declaration.partition(":")
        if separator and key.strip() == name:
            return value.strip()
    return None


def _frame(tag: str, attrs: list[tuple[str, str | None]]) -> dict[str, Any]:
    """What a start tag adds to the style of what is inside it.

    Both readers of the markup ask this, `_Collector` and the fast path, so that what a tag
    means is written once.
    """
    attributes = dict(attrs)
    frame: dict[str, Any] = {}
    if tag == "font" and attributes.get("color"):
        frame[FOREGROUND] = attributes["color"]
    elif tag == "span":
        background = _style_property(attributes.get("style", ""), "background-color")
        if background:
            frame[BACKGROUND] = background
    elif tag in _FLAG_TAGS:
        frame[_FLAG_TAGS[tag]] = True
    return frame


class _Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.runs: list[tuple[str, dict]] = []
        self._stack: list[dict] = []

    def _style(self):
        merged = {}
        for frame in self._stack:
            merged.update(frame)
        return merged

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # `pre` carries nothing, and an unknown tag contributes nothing rather than
        # being dropped: its text still has to reach the output.
        self._stack.append(_frame(tag, attrs))

    def handle_endtag(self, tag):
        if self._stack:
            self._stack.pop()

    def handle_data(self, data):
        if data:
            self.runs.append((data, self._style()))


def _parse_with_html_parser(html: str) -> Runs:
    """Read any markup with `html.parser`, as every document was read before #637.

    Slow, and it has an answer for anything. The caller has seen that there is something
    to read.
    """
    collector = _Collector()
    collector.feed(html)
    collector.close()

    merged: Runs = []
    for text, style in collector.runs:
        if merged and merged[-1][1] == style:
            merged[-1] = (merged[-1][0] + text, style)
        else:
            merged.append((text, style))
    return merged


class _UnfamiliarError(Exception):
    """The markup is not what VTE writes, so `html.parser` has to read it."""


# The names VTE writes, the longer first so that the pattern does not backtrack from `b`
# to `blink`.
_NAMES = ("strike", "blink", "font", "span", "pre", "b", "i", "u")
_NAME = "|".join(_NAMES)
_ATTRIBUTE_NAME = r"[a-z-]+"
_ATTRIBUTE_VALUE = r'[^"&<>]*'
_ATTRIBUTE = rf' {_ATTRIBUTE_NAME}="{_ATTRIBUTE_VALUE}"'
# One tag of that shape, kept whole by `split`'s capture. Whatever else begins with `<` is
# left in the text between the tags, which is how `_parse_quickly` finds it.
_TAG = re.compile(rf"(<(?:/(?:{_NAME})|(?:{_NAME})(?:{_ATTRIBUTE})*)>)")
# What `has_text` reads in one pass: a tag, else a stretch of text, else a `<` that begins
# nothing of VTE's.
_TOKEN = re.compile(rf"{_TAG.pattern}|([^<]+)|(<)")
_START = re.compile(rf"<([a-z]+)((?:{_ATTRIBUTE})*)>")
_ATTRIBUTE_PAIR = re.compile(rf' ({_ATTRIBUTE_NAME})="({_ATTRIBUTE_VALUE})"')


def _tag_frame(tag: str) -> dict[str, Any] | None:
    """What one tag of VTE's shape does: None for an end tag, else the frame it pushes.

    Asked once for each distinct tag of a document, however often it occurs. No parser is
    built to read it: the shape is fixed, so its attributes are found by a pattern.
    """
    if tag.startswith("</"):
        return None
    found = _START.fullmatch(tag)
    if found is None:
        raise _UnfamiliarError
    return _frame(found.group(1), _ATTRIBUTE_PAIR.findall(found.group(2)))


class _Node:
    """A place in the stack of open tags: the style there, and where each tag leads."""

    __slots__ = ("children", "style")

    def __init__(self, style: dict[str, Any]) -> None:
        self.style = style
        self.children: dict[str, _Node] = {}


def _parse_quickly(html: str) -> Runs:
    """`html.parser`'s runs for markup of VTE's shape, or `_UnfamiliarError`.

    `split` cuts the document at each tag of VTE's shape, so every other piece is a tag and
    the pieces between hold the text. A `<` that no whole tag of that shape took is still in
    a text piece, and a text piece never holds one, so the count of `<` against the count of
    tags is the test that the document is of that shape throughout.

    The stack is a walk over nodes, each holding the merged style there and the node each
    start tag leads to, so a tag seen before is a lookup. Styles of one content are one dict
    (`interned`), which makes "the same style as the run before" a test of identity, and
    runs are joined once, where the style changes: adding each piece to the one before
    copies all of it each time. A text that is empty once `html.parser`'s own `unescape` has
    read it, `&#1;`, makes no run, as there it makes none, and the runs either side of it of
    one style are still one.
    """
    parts = _TAG.split(html)
    if len(parts) != 2 * html.count("<") + 1:
        raise _UnfamiliarError
    tags = parts[1::2]
    frames = {tag: _tag_frame(tag) for tag in set(tags)}

    interned: dict[tuple[tuple[str, Any], ...], dict[str, Any]] = {(): {}}
    root = _Node(interned[()])
    stack = [root]
    node = root
    runs: Runs = []
    last = root.style
    pieces: list[str] = []

    first = parts[0]
    if "&" in first:
        first = unescape(first)
    if first:
        pieces.append(first)
    for tag, text in zip(tags, parts[2::2], strict=True):
        frame = frames[tag]
        if frame is None:
            # A stray end tag, with nothing open, is ignored.
            if len(stack) > 1:
                stack.pop()
                node = stack[-1]
        else:
            child = node.children.get(tag)
            if child is None:
                style = dict(node.style)
                style.update(frame)
                key = tuple(sorted(style.items()))
                child = node.children[tag] = _Node(interned.setdefault(key, style))
            stack.append(child)
            node = child
        if "&" in text:
            text = unescape(text)
        if not text:
            continue
        if node.style is last:
            pieces.append(text)
        else:
            if pieces:
                runs.append(("".join(pieces), last.copy()))
            last = node.style
            pieces = [text]
    if pieces:
        runs.append(("".join(pieces), last.copy()))
    return runs


def parse_vte_html(html: str | None) -> Runs:
    """Return `[(text, attributes), ...]` covering every character of the export.

    Adjacent runs sharing a style are merged, because a buffer of a few hundred lines
    otherwise produces thousands of one-character runs to tag individually. Each run has
    a dict of its own.

    Markup of VTE's shape is read by `_parse_quickly`, and any other by `html.parser` (see
    the module's docstring), to the same runs.
    """
    if not html:
        return []
    try:
        return _parse_quickly(html)
    except _UnfamiliarError:
        return _parse_with_html_parser(html)


def has_text(html: str | None) -> bool:
    """Whether the export holds any text but whitespace.

    It answers what `plain_text(parse_vte_html(html)).strip()` does, and reads no further
    than the first text that is not blank. `terminal_buffer_html` asks it of an export the
    viewer then parses, and an answer by a parse of its own cost as much as the one the
    viewer needs (#637). `html.parser` ends a text at the next `<` too, so what follows a
    text that is not blank cannot change it. Markup that is not VTE's, met before such a
    text, goes to `html.parser`.
    """
    if not html:
        return False
    read: set[str] = set()
    try:
        for found in _TOKEN.finditer(html):
            tag, text, _bare = found.groups()
            if text is not None:
                if "&" in text:
                    text = unescape(text)
                if text.strip():
                    return True
            elif tag is not None:
                if tag not in read:
                    _tag_frame(tag)
                    read.add(tag)
            else:
                # Neither a tag of VTE's nor text: a `<` that begins something else.
                raise _UnfamiliarError
    except _UnfamiliarError:
        return bool(plain_text(_parse_with_html_parser(html)).strip())
    return False


def plain_text(runs):
    """The text of every run, which is what Copy and Save should see."""
    return "".join(text for text, _style in runs)

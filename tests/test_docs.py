"""Documentation that states facts about the code has to be checked against the code.

docs/SPEC.md's shortcut table had already drifted -- it documented Ctrl+Shift+G for
find_back, which defaults to CTRL+H -- so the user-facing table gets a guard.
"""

from __future__ import annotations

import ast
import configparser
import fnmatch
import functools
import inspect
import logging
import os
import re
import subprocess
import sys
import tomllib
import types
from pathlib import Path

import pytest
import yaml

DOC = Path(__file__).resolve().parents[1] / "docs" / "TERMINAL-USAGE.md"
# The user-facing guides between them, for the settings check below.
GUIDES = (DOC, DOC.with_name("HOSTS-AND-FOLDERS.md"))
# Every guide for GCM's users, each of which the README has to link.
USER_GUIDES = (*GUIDES, DOC.with_name("WSL-SETUP.md"))
# The design notes moved out of AGENTS.md (#430), held to the checks AGENTS.md is held to.
DESIGN_NOTES = tuple(sorted(DOC.with_name("design").glob("*.md")))

# Settings Preferences draws a control for that no guide names, by its key or by its label in
# bold, and why not. Every one of these predates the documentation this list was written
# with (#193); nothing added since belongs here without a reason that survives being read
# aloud. Documenting one means deleting its line, not editing it.
UNDOCUMENTED_SETTINGS = {
    "check-updates": "whether GCM phones home at startup; nothing to do with a terminal",
    "confirm-close-tab": "confirmation dialogs, application behaviour",
    "confirm-close-tab-middle": "confirmation dialogs, application behaviour",
    "cycle-tabs": "whether Next Console wraps at the end; window behaviour",
    "disable-hosts-stripes": "striping in the server tree; appearance of the panel",
    "donate": "whether the donate button is shown",
    "startup-local": "whether a local console opens at startup",
    "transparency": "terminal background transparency; belongs in the terminal guide",
}

# Symbols the doc spells the way a user reads them, mapped to GDK's key names.
_DISPLAY_TO_KEYNAME = {"=": "EQUAL", "-": "MINUS", ",": "COMMA"}


def _canonical(display_key: str) -> str:
    """Turn a table entry such as `Ctrl+=` into the CTRL+EQUAL form gcm.conf uses."""
    parts = display_key.strip().strip("`").split("+")
    tail = _DISPLAY_TO_KEYNAME.get(parts[-1], parts[-1])
    return "+".join([p.upper() for p in parts[:-1]] + [tail.upper()])


def _doc_shortcut_rows():
    rows = []
    for line in DOC.read_text().splitlines():
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 3 or cells[2] not in {"yes", "no"}:
            continue
        rows.append((cells[0], cells[1].strip("`"), cells[2] == "yes"))
    return rows


def test_documented_shortcut_table_matches_the_defaults(app_module):
    documented = {
        command: _canonical(key)
        for key, command, _in_menu in _doc_shortcut_rows()
        if not command.startswith("console_1")
    }
    actual = {command: key for command, _token, key in app_module.SHORTCUT_DEFAULTS}

    assert documented == actual


def test_documented_menu_column_matches_terminal_actions(app_module):
    for key, command, in_menu in _doc_shortcut_rows():
        if command.startswith("console_1"):
            continue
        expected = command in app_module.TERMINAL_ACTIONS
        assert in_menu is expected, (
            f"{key} ({command}) is documented as {'in' if in_menu else 'not in'} a menu, "
            f"but TERMINAL_ACTIONS says otherwise"
        )


def _rebind_example():
    """The `[shortcuts]` block the guide gives for rebinding a shortcut, verbatim."""
    after = DOC.read_text().split("To rebind", 1)[1]
    return after.split("```ini\n", 1)[1].split("```", 1)[0]


def test_the_rebinding_example_rebinds(tmp_path, app_module, monkeypatch):
    """The example had the key and the command the wrong way round from the day it was
    written, and nothing said so: a reversed line is an option GCM never looks up (#165).
    So the block is loaded as it stands, through the real loadConfig."""
    block = _rebind_example()
    header, line = [text for text in block.splitlines() if text.strip()]
    assert header == "[shortcuts]"
    tokens = {command: token for command, token, _key in app_module.SHORTCUT_DEFAULTS}
    defaults = {command: key for command, _token, key in app_module.SHORTCUT_DEFAULTS}
    left, right = (part.strip() for part in line.split("=", 1))
    # whichever side names a command, so a reversed example fails rather than errors
    command, key = (left, right) if left in tokens else (right, left)
    assert command in tokens, f"the example names no command: {line}"
    assert key != defaults[command], "an example that keeps the default rebinds nothing"

    config = tmp_path / "gcm.conf"
    config.write_text(block)
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(config))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})
    object.__new__(app_module.Wmain).loadConfig()

    assert app_module.shortcuts.get(key) == tokens[command]
    assert app_module.shortcuts.get(defaults[command]) != tokens[command]


def _guide_sections():
    """The guide cut at every heading, as (heading, body) pairs."""
    parts = re.split(r"^(#{2,6} .+)$", DOC.read_text(), flags=re.M)
    return list(zip(parts[1::2], parts[2::2], strict=True))


def _moved_keys():
    """The guide's account of the six keys that moved (#419): the table of each command's
    old and new key, and the three `[shortcuts]` blocks that follow it, which take the new
    keys, keep the old ones, and leave a command without a key."""
    body = dict(_guide_sections())["### Keys that moved, and a command with no key"]
    table = re.findall(r"^\| `(\w+)` \| `([^`]+)` \| `([^`]+)` \|$", body, re.M)
    blocks = re.findall(r"```ini\n(.*?)```", body, re.S)
    assert len(table) == 6, table
    assert len(blocks) == 3, blocks
    return table, blocks


def _lines_of(block):
    """A `[shortcuts]` block as (command, key) pairs."""
    header, *lines = block.splitlines()
    assert header == "[shortcuts]"
    return [tuple(part.strip() for part in line.split("=", 1)) for line in lines if line.strip()]


def _load_config(app_module, monkeypatch, tmp_path, text):
    config = tmp_path / "gcm.conf"
    config.write_text(text)
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(config))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})
    monkeypatch.setattr(app_module, "unbound_commands", set())
    object.__new__(app_module.Wmain).loadConfig()


def test_the_table_of_moved_keys_is_the_defaults(app_module):
    """The table says where each of the six went, and nothing but the code can say if it
    did. No default is a key the table says a command left, either, so a program in a
    console reads each of them."""
    table, _blocks = _moved_keys()
    defaults = {command: key for command, _token, key in app_module.SHORTCUT_DEFAULTS}

    for command, was, now in table:
        assert defaults[command] == _canonical(now), f"{command} is on {defaults[command]}"
        assert _canonical(was) != _canonical(now)
    assert {_canonical(was) for _command, was, _now in table}.isdisjoint(defaults.values())


def test_the_lines_the_guide_gives_for_the_new_keys_take_them(tmp_path, app_module, monkeypatch):
    """Loaded as they stand through the real loadConfig, as the rebinding example is (#165)."""
    table, (block, _old, _none) = _moved_keys()
    tokens = {command: token for command, token, _key in app_module.SHORTCUT_DEFAULTS}

    assert dict(_lines_of(block)) == {command: _canonical(now) for command, _was, now in table}
    _load_config(app_module, monkeypatch, tmp_path, block)

    for command, key in _lines_of(block):
        assert app_module.shortcuts.get(key) == tokens[command], f"{command} = {key}"
    assert app_module.unbound_commands == set()


def test_the_lines_the_guide_gives_for_the_old_keys_keep_them(tmp_path, app_module, monkeypatch):
    """The old keys are named for a gcm.conf that has no line for a command, as one written
    by hand may not: it takes the new key, and these lines are how it keeps the old."""
    table, (_new, block, _none) = _moved_keys()
    tokens = {command: token for command, token, _key in app_module.SHORTCUT_DEFAULTS}
    defaults = {command: key for command, _token, key in app_module.SHORTCUT_DEFAULTS}

    assert dict(_lines_of(block)) == {command: _canonical(was) for command, was, _now in table}
    _load_config(app_module, monkeypatch, tmp_path, block)

    for command, key in _lines_of(block):
        assert app_module.shortcuts.get(key) == tokens[command], f"{command} = {key}"
        assert app_module.shortcuts.get(defaults[command]) != tokens[command], command


def test_the_line_the_guide_gives_for_no_key_leaves_the_command_without_one(
    tmp_path, app_module, monkeypatch
):
    """Nothing after the `=` is no key, and a command with no line at all is its default."""
    _table, (_new, _old, block) = _moved_keys()
    [(command, key)] = _lines_of(block)
    assert key == "", "the guide's example is a line with nothing after the ="

    _load_config(app_module, monkeypatch, tmp_path, block)

    assert app_module.unbound_commands == {command}
    assert [command] not in app_module.shortcuts.values()
    assert "" not in app_module.shortcuts


def _options_examples(body):
    """Each `[options]` block a section gives: the line leading into it, the block as
    written, and its settings as (key, value) pairs."""
    examples = []
    for lead, block in re.findall(r"([^\n]*)\n\n```ini\n(.*?)```", body, re.S):
        header, *lines = block.splitlines()
        if header == "[options]":
            settings = [line.split("=", 1) for line in lines if "=" in line]
            pairs = [(key.strip(), value.strip()) for key, value in settings]
            examples.append((lead, block, pairs))
    return examples


def _options(app_module):
    """Each key GCM reads from `[options]`, mapped to its conf attribute and type."""
    return {
        option: (attr, kind)
        for attr, section, option, kind in app_module.CONFIG_OPTIONS
        if section == "options"
    }


def _preference_labels(app_module):
    """Each conf attribute Preferences has a control for, mapped to its label: the msgid,
    which is the English text (#390)."""
    source = inspect.getsource(app_module.Wconfig.new)
    pairs = re.findall(r'_\(\s*"([^"]+)"\s*\),\s*"conf\.(\w+)"', source)
    return {attr: msgid for msgid, attr in pairs}


def _names_control(guides: str, label: str) -> bool:
    """Whether a guide names a control: its whole label in bold, `**label**`, or the same
    with the label's parenthetical dropped, which the prose may do.

    It is no substring search of the label, which would count a label that is only part of
    a longer word or sentence. "Title" is in "Titles and status bars", and "Confirm on close
    console" is the start of "Confirm on close console with middle click", a control of its
    own that a guide may name without the first (#628). The bold run ends where the label
    does, so neither counts.
    """
    return any(f"**{form}**" in guides for form in (label, label.split(" (")[0]))


def _parsed(kind, value):
    """What an `[options]` value means, read strictly: no inline comment survives this."""
    if kind is bool:
        return configparser.RawConfigParser.BOOLEAN_STATES[value.lower()]
    return kind(value)


def test_the_guide_names_each_setting_as_preferences_draws_it(app_module):
    """The guide gave only the gcm.conf key for settings Preferences has a control for,
    and an edit to gcm.conf while GCM runs is written over by its next save (#169).
    So wherever the guide names an `[options]` key, in an example or in its prose, the
    same section names the control, in bold and in the words the dialog draws: relabel a
    control and this fails.

    A label is compared up to its parenthetical, which the prose may drop -- "Record the
    raw session" for "Record the raw session (includes escape sequences)".
    """
    options = _options(app_module)
    labels = _preference_labels(app_module)
    named = 0
    for heading, body in _guide_sections():
        prose = re.sub(r"```.*?```", "", body, flags=re.S)
        keys = set(re.findall(r"`([a-z0-9-]+)`", prose)) & options.keys()
        keys |= {key for *_, settings in _options_examples(body) for key, _value in settings}
        text = " ".join(body.split())
        for key in sorted(keys):
            assert key in options, f"{heading}: `{key}` is not an option GCM reads"
            attr, _kind = options[key]
            assert attr in labels, f"{heading}: `{key}` has no control in Preferences to name"
            label = labels[attr].split(" (")[0]
            assert f"**{label}" in text, f"{heading}: names `{key}` but not **{labels[attr]}**"
            assert "Preferences" in text, f"{heading}: say that **{label}** is in Preferences"
            named += 1
    assert named, "the guide names no [options] setting at all; the test is misreading it"


def test_every_setting_preferences_draws_is_named_in_a_guide(app_module):
    """The other direction from the test above, which is the one that was missing.

    Every check ran guide -> code: a setting the guide mentioned had to name its control,
    its example had to load, its default had to be the real one. Nothing ran code -> guide,
    so a setting could ship with a control in Preferences and no mention anywhere and pass
    every test. Four did -- Copy screen if there is no selection and the three bell
    settings -- and were found by hand rather than by this suite (#193).

    UNDOCUMENTED_SETTINGS is the deliberate remainder. Adding a line to it is a decision
    about a reader, so it needs a reason; the assertion below refuses a blank one.

    A guide names a setting by its `gcm.conf` key, or by the label of its control in bold
    (`_names_control`), and one rule decides that for both lists below (#628). The label was
    once looked for as plain text, so "Title" was found in any sentence with the word.
    """
    options = _options(app_module)
    labels = _preference_labels(app_module)
    guides = " ".join(" ".join(path.read_text(encoding="utf-8").split()) for path in GUIDES)
    key_for = {attr: key for key, (attr, _kind) in options.items()}
    label_for = {key_for[attr]: label for attr, label in labels.items()}

    for key, reason in sorted(UNDOCUMENTED_SETTINGS.items()):
        assert key in options, f"UNDOCUMENTED_SETTINGS names `{key}`, which GCM does not read"
        assert key in label_for, (
            f"UNDOCUMENTED_SETTINGS names `{key}`, with no control in Preferences"
        )
        assert reason.strip(), f"{key}: say why it is left out"

    named = {
        key for key, label in label_for.items() if key in guides or _names_control(guides, label)
    }
    missing = sorted(label_for.keys() - named - UNDOCUMENTED_SETTINGS.keys())
    assert not missing, (
        "settings with a control in Preferences that no guide names by key, or by its label "
        f"in bold: {missing}. Document them, or add each to UNDOCUMENTED_SETTINGS with a reason."
    )

    # The check for a stale entry once looked at keys alone, so `confirm-exit` and
    # `update-title` stayed listed for as long as the guides named only their labels.
    documented = sorted(named & UNDOCUMENTED_SETTINGS.keys())
    assert not documented, (
        "documented after all, by key, or by its label in bold, so drop each from "
        f"UNDOCUMENTED_SETTINGS: {documented}"
    )


@pytest.mark.parametrize(
    ("guides", "label", "named"),
    [
        pytest.param("Set **Title** in Preferences.", "Title", True, id="the-label-in-bold"),
        pytest.param("Titles and status bars", "Title", False, id="a-word-that-starts-with-it"),
        pytest.param("Title and status bar", "Title", False, id="a-sentence-that-starts-with-it"),
        pytest.param("**Titles**", "Title", False, id="bold-but-longer"),
        pytest.param(
            "**Record the raw session (includes escape sequences)**",
            "Record the raw session (includes escape sequences)",
            True,
            id="parenthetical-written",
        ),
        pytest.param(
            "**Record the raw session**",
            "Record the raw session (includes escape sequences)",
            True,
            id="parenthetical-dropped",
        ),
        pytest.param(
            "**Confirm on close console with middle click**",
            "Confirm on close console",
            False,
            id="the-start-of-another-label",
        ),
        pytest.param(
            "**Confirm on close console with middle click**",
            "Confirm on close console with middle click",
            True,
            id="the-longer-label-itself",
        ),
    ],
)
def test_a_guide_names_a_control_by_its_whole_label_in_bold(
    guides: str, label: str, named: bool
) -> None:
    """Which wording names a control, and which only looks as if it does.

    The check above rests on this rule. One that counted too much would let a control go
    unmentioned while that check passed, as plain text did for "Title" (#628)."""
    assert _names_control(guides, label) is named


@pytest.mark.parametrize(
    ("guide", "heading"),
    [
        ("HOSTS-AND-FOLDERS.md", "## Commands on this computer"),
        ("HOSTS-AND-FOLDERS.md", "## A host's own tab name"),
        ("HOSTS-AND-FOLDERS.md", "## Command hosts"),
        ("TERMINAL-USAGE.md", "## Snippets"),
        ("TERMINAL-USAGE.md", "### Naming tabs your own way"),
    ],
)
def test_each_list_of_the_placeholders_names_them_all(guide, heading):
    """Each place a guide lists a host's values lists every one: a placeholder added to
    PLACEHOLDERS, as {folder} was, reaches each of them (#348)."""
    from gnome_connection_manager.utils import placeholders

    parts = re.split(r"^(#{2,6} .+)$", DOC.with_name(guide).read_text(), flags=re.M)
    sections = dict(zip(parts[1::2], parts[2::2], strict=True))
    missing = [
        name for name in placeholders.PLACEHOLDERS if f"`{{{name}}}`" not in sections[heading]
    ]

    assert not missing, f"{guide} {heading} does not list {missing}"


def test_each_options_example_says_when_it_applies_and_to_close_gcm_first():
    """A reader changing a setting needs to know whether a session already open sees the
    change. And an example on its own was a trap: GCM writes `[options]` from memory
    whenever it saves, so an edit made while it runs is written over (#166, #169)."""
    sections = [(heading, body) for heading, body in _guide_sections() if _options_examples(body)]
    assert sections, "the guide gives no [options] example at all"
    for heading, body in sections:
        text = " ".join(body.split())
        assert "with GCM closed" in text, f"{heading}: say to edit gcm.conf with GCM closed"
        assert re.search(r"straight away|opened after|next start", text), (
            f"{heading}: say whether a change applies straight away, to sessions opened "
            "after it, or at the next start"
        )


def test_each_options_example_loads_as_written(tmp_path, app_module, monkeypatch, caplog):
    """The pasting example had a `; comment` after each value. `;` only starts a comment
    at the beginning of a line, so all three values were rejected and the defaults used,
    with nothing but a log line to say so (#169). So each example is loaded through the
    real loadConfig, and has to set what it says."""
    options = _options(app_module)
    examples = [
        (block, settings)
        for _heading, body in _guide_sections()
        for _lead, block, settings in _options_examples(body)
    ]
    assert examples, "the guide gives no [options] example at all"
    config = tmp_path / "gcm.conf"
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(config))
    monkeypatch.setattr(app_module, "groups", {})
    monkeypatch.setattr(app_module, "shortcuts", {})
    for block, settings in examples:
        config.write_text(block)
        caplog.clear()
        with caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
            object.__new__(app_module.Wmain).loadConfig()
        assert not caplog.records, caplog.text
        for key, value in settings:
            attr, kind = options[key]
            assert getattr(app_module.conf, attr) == _parsed(kind, value), f"{key} = {value}"


def test_an_example_given_with_its_defaults_shows_the_defaults(app_module):
    """ "With their defaults" is a claim about the code, and a number in prose drifts."""
    options = _options(app_module)
    checked = 0
    for heading, body in _guide_sections():
        for lead, _block, settings in _options_examples(body):
            if not re.search(r"with (its default|their defaults):$", lead):
                continue
            for key, value in settings:
                attr, kind = options[key]
                default = getattr(app_module.conf, attr)
                assert _parsed(kind, value) == default, f"{heading}: {key} defaults to {default}"
                checked += 1
    assert checked, "no example is given with its defaults; drop this test or the phrase"


@pytest.mark.skipif(
    sys.platform == "win32",
    reason="runs `sh -c` and a #!/bin/sh stand-in, which need a POSIX shell and the executable bit",
)
def test_the_guides_shell_example_starts_the_editor_in_the_files_folder(
    tmp_path, app_module, monkeypatch
):
    """The example is read from the guide and run as it stands, with a program named `code`
    first on PATH, for a file under a folder named with an apostrophe and a space (#683)."""
    section = dict(_guide_sections())["## Opening file:line from output"]
    shell = [
        value
        for _lead, _block, pairs in _options_examples(section)
        for key, value in pairs
        if key == "editor-command" and value.startswith("sh ")
    ]
    assert len(shell) == 1, "the guide gives one example of an editor command run by a shell"
    marks = tmp_path / "arguments"
    stand_in = tmp_path / "bin" / "code"
    stand_in.parent.mkdir()
    stand_in.write_text(f'#!/bin/sh\nprintf "%s\\0" "$PWD" "$@" > "{marks}"\n')
    stand_in.chmod(0o755)
    folder = tmp_path / "Ana's Project"
    folder.mkdir()
    (folder / "app.py").write_text("x\n")
    monkeypatch.setattr(app_module.conf, "EDITOR_COMMAND", shell[0])
    command = app_module.build_editor_command(str(folder / "app.py"), 42, 7)
    environment = {**os.environ, "PATH": f"{stand_in.parent}{os.pathsep}{os.environ['PATH']}"}

    done = subprocess.run(command, env=environment, check=False, timeout=30)

    assert done.returncode == 0
    where, *given = [os.fsdecode(each) for each in marks.read_bytes().split(b"\0")[:-1]]
    assert Path(where).samefile(folder)
    assert given == ["--goto", f"{folder / 'app.py'}:42"]


# How the guide spells each modifier the handler could test for.
_MODIFIER_NAMES = {"CONTROL_MASK": "Ctrl", "SHIFT_MASK": "Shift", "MOD1_MASK": "Alt"}


def _menu_modifiers(app_module, monkeypatch):
    """The modifiers that make a right-click open the terminal's menu while right-click
    pastes, found by trying each on the real handler."""
    monkeypatch.setattr(app_module.conf, "PASTE_ON_RIGHT_CLICK", 1)
    opened = []
    wmain = object.__new__(app_module.Wmain)
    wmain.terminal_paste = lambda _terminal: None
    wmain.set_context_terminal = lambda _terminal: opened.append(True)
    switch = types.SimpleNamespace(
        set_sensitive=lambda _value: None, set_visible=lambda _value: None
    )
    wmain.popupMenu = types.SimpleNamespace(
        mnuCopy=switch,
        mnuSplitH=switch,
        mnuSplitV=switch,
        popup=lambda *_args: None,
        emit=lambda *_args: None,
    )
    notebook = types.SimpleNamespace(get_n_pages=lambda: 1)
    notebook.get_parent = lambda: notebook
    terminal = types.SimpleNamespace(get_has_selection=lambda: False, get_parent=lambda: notebook)
    names = []
    for mask, name in _MODIFIER_NAMES.items():
        state = getattr(app_module.Gdk.ModifierType, mask)
        event = types.SimpleNamespace(
            type=app_module.Gdk.EventType.BUTTON_PRESS,
            button=3,
            x=0,
            y=0,
            time=0,
            get_state=lambda state=state: state,
        )
        opened.clear()
        wmain.on_terminal_click(terminal, event)
        if opened:
            names.append(name)
    return names


def test_the_guide_says_how_to_open_the_terminals_menu(app_module, monkeypatch):
    """Right-click pastes by default, so a guide that sent readers to "the right-click
    menu" sent them nowhere (#171). The section on the menu names the modifier that
    opens it, found on the real handler, and every other mention links to that section
    -- except a tab's right-click menu, which is another menu and always opens."""
    names = _menu_modifiers(app_module, monkeypatch)
    assert len(names) == 1, f"expected one modifier to open the menu, found {names}"
    section = " ".join(dict(_guide_sections())["## The terminal's menu"].split())
    assert f"**{names[0]}+right-click**" in section

    text = " ".join(DOC.read_text().split())
    text = text.replace("[the terminal's menu](#the-terminals-menu)", "")
    assert "the terminal's menu" not in text, "link each mention to the section"
    others = [word for word in re.findall(r"(\S+) right-click menus?", text) if word != "tab's"]
    assert not others, f"a right-click menu the guide does not say how to open: {others}"


def _registered_accelerators(app_module):
    """What do_startup registers on the application, spelled as the guide spells it."""
    source = Path(app_module.__file__).read_text()
    startup = source.split("def do_startup", 1)[1].split("def _create_action", 1)[0]
    registered = set(
        re.findall(r'_create_(?:stateful_)?action\([^)]*?\["([^"]+)"\]', startup, re.S)
    )
    return {
        _canonical(
            a.replace("<Primary>", "Ctrl+").replace("<Shift>", "Shift+").replace("<Alt>", "Alt+")
        )
        for a in registered
    }


def _accelerator_tables():
    """The tables in the guide's section on application accelerators, each as the set of
    accelerators it lists: the four that act wherever the keyboard is, then the six a
    console's program is given first (#419)."""
    heading = "### Terminal shortcuts versus application accelerators"
    section = DOC.read_text().split(heading, 1)[1].split("\n## ", 1)[0]
    tables = []
    for block in re.findall(r"(?:^\|.*\n)+", section, re.M):
        rows = [
            [c.strip().strip("`") for c in line.strip("|\n").split("|")]
            for line in block.splitlines()
        ]
        tables.append(
            {
                _canonical(row[0])
                for row in rows
                if row[0].startswith(("Ctrl+", "F1", "F9", "Shift+"))
            }
        )
    return tables


def test_documented_application_accelerators_are_real(app_module):
    """Each accelerator the guide lists exists in do_startup, and do_startup registers no
    other, so that a new one cannot go unmentioned."""
    documented = set().union(*_accelerator_tables())
    registered = _registered_accelerators(app_module)

    missing = documented - registered
    assert not missing, f"documented accelerators that no action registers: {sorted(missing)}"
    unmentioned = registered - documented
    assert not unmentioned, f"accelerators the guide's tables leave out: {sorted(unmentioned)}"


def test_the_guide_puts_each_accelerator_in_its_table(app_module):
    """The first table holds the four that act wherever the keyboard is, and the second the
    six a console's program is given first. A key in the wrong one tells a reader the wrong
    thing about where Ctrl+Q works."""
    always, console_first = _accelerator_tables()

    assert always == {_canonical(key) for key in app_module.RESERVED_ACCELERATORS}
    assert console_first == {_canonical(key) for key in app_module.CONSOLE_FIRST_KEYS}


@pytest.mark.parametrize("guide", [path.name for path in USER_GUIDES])
def test_each_guide_is_linked_from_the_readme(guide):
    """A guide nobody links to is a guide nobody finds."""
    readme = (Path(__file__).resolve().parents[1] / "README.md").read_text()

    assert f"docs/{guide}" in readme


# -- the front page has to say what GCM is, and stay true (#194) ------------

README = Path(__file__).resolve().parents[1] / "README.md"


def test_the_readme_says_what_gcm_does_before_how_to_build_it():
    """A visitor met "A tabbed SSH and telnet connection manager" and then
    `sudo apt install ruby`, with nothing in between about folders, cluster mode, port
    forwarding, recording or any of the rest. The feature list has to come first, because
    a reader who has to scroll past a build to find out what the thing is will not."""
    body = README.read_text(encoding="utf-8")
    headings = [line for line in body.splitlines() if line.startswith("## ")]

    assert "## What it does" in headings, "the README has no feature list"
    assert headings.index("## What it does") < headings.index("## Installation"), (
        "the feature list comes after the build instructions"
    )


def test_the_readme_shows_the_application():
    """A connection manager is a window; a front page for one should show it."""
    body = README.read_text(encoding="utf-8")
    images = re.findall(r"!\[([^\]]*)\]\(([^)]+)\)", body)

    assert images, "the README carries no screenshot"
    for alt, target in images:
        assert alt.strip(), f"{target} has no alt text"
        assert (README.parent / target).is_file(), f"{target} does not exist"


def test_the_readme_carries_no_phase_roadmap():
    """It claimed "Phase 2 Modernization: GTK refactors and logging/tests in progress"
    against a suite of more than a thousand tests. A roadmap on a front page rots faster
    than anything else on it; PROJECT_STRUCTURE.md is where that belongs."""
    body = README.read_text(encoding="utf-8")

    assert not re.search(r"Phase \d", body), "the README carries a development roadmap again"


def test_the_readme_links_every_doc_a_reader_would_want():
    """SPEC.md and the ADRs existed and were linked from nowhere."""
    body = README.read_text(encoding="utf-8")

    for target in ("docs/SPEC.md", "docs/decisions/", ".github/CONTRIBUTING.md"):
        assert target in body, f"the README does not link {target}"


def test_the_readme_warns_that_the_spec_is_a_port_that_is_not_being_built():
    """Linking SPEC.md without saying what it is sends the reader to a description of a
    Qt 6 program that does not exist."""
    body = " ".join(README.read_text(encoding="utf-8").split())
    link = body[body.index("docs/SPEC.md") :][:400]

    assert "not** being built" in link or "not being built" in link, (
        "the README links SPEC.md without saying it specifies a port that is not being built"
    )


def test_no_doc_claims_the_test_suite_is_still_to_be_written():
    """`docs/PROJECT_STRUCTURE.md` carried `- [ ] Add comprehensive test suite` unticked,
    twice, against a suite this test is part of."""
    structure = (Path(__file__).resolve().parents[1] / "docs" / "PROJECT_STRUCTURE.md").read_text()

    assert "- [ ] Add comprehensive test suite" not in structure, (
        "PROJECT_STRUCTURE.md still lists the test suite as unwritten"
    )


# The documents that say which Python GCM needs.
_PYTHON_FLOOR_DOCS = (
    "README.md",
    "docs/index.md",
    "docs/DEVELOPING.md",
    "docs/PROJECT_STRUCTURE.md",
)


def test_every_python_floor_a_doc_states_is_pyprojects():
    """`docs/PROJECT_STRUCTURE.md` said "Python: 3.8+" long after the floor went to 3.12,
    which is what `pyproject.toml` requires and the README says."""
    repo = Path(__file__).resolve().parents[1]
    required = tomllib.loads((repo / "pyproject.toml").read_text())["project"]["requires-python"]
    floor = re.fullmatch(r">=\s*(\d+\.\d+)", required)
    assert floor, f"requires-python is {required!r}, not a floor this test can read"
    stated: dict[str, list[str]] = {}
    for relative in _PYTHON_FLOOR_DOCS:
        body = (repo / relative).read_text(encoding="utf-8")
        for version in re.findall(r"Python\W{0,6}(\d+\.\d+)\+", body):
            stated.setdefault(version, []).append(relative)

    assert stated, "no document says which Python GCM needs"
    assert set(stated) == {floor.group(1)}, (
        f"pyproject.toml requires Python {floor.group(1)}+, but the documents say {stated}"
    )


# -- internal links must land on a heading that exists ----------------------

_MARKDOWN_DOCS = [
    "docs/TERMINAL-USAGE.md",
    "docs/HOSTS-AND-FOLDERS.md",
    "docs/WSL-SETUP.md",
    "docs/SPEC.md",
    "docs/DEVELOPING.md",
    "docs/PROJECT_STRUCTURE.md",
    "AGENTS.md",
    "README.md",
    *(f"docs/design/{page.name}" for page in DESIGN_NOTES),
]


def _heading_slug(heading: str) -> str:
    """GitHub's anchor for a heading: lowercased, punctuation dropped, spaces hyphenated."""
    text = re.sub(r"[^\w\s-]", "", heading.strip().lstrip("#").strip().lower())
    return re.sub(r"\s+", "-", text)


@pytest.mark.parametrize("relative", _MARKDOWN_DOCS)
def test_internal_links_resolve_to_a_heading(relative):
    """A cross-reference that goes nowhere is worse than no cross-reference: the reader
    is told the answer exists somewhere and then cannot find it."""
    path = Path(__file__).resolve().parents[1] / relative
    body = path.read_text(encoding="utf-8")
    slugs = {_heading_slug(line) for line in body.splitlines() if line.startswith("#")}

    broken = sorted({a for a in re.findall(r"\]\(#([^)]+)\)", body) if a not in slugs})

    assert not broken, f"{relative} links to headings that do not exist: {broken}"


# -- documents have to be findable: frontmatter and the site nav (#198) -----

DOCS_DIR = Path(__file__).resolve().parents[1] / "docs"
MKDOCS = Path(__file__).resolve().parents[1] / "mkdocs.yml"

# Vendored from pyproject-template and replaced wholesale on a sync, so their metadata is
# upstream's to get right, not ours.
VENDORED_DOC_DIRS = ("development", "template")

# The template's own decision records, numbered from 9001 so that a project's start at
# 0001, and the index it keeps of them. Synced with it like the directories above (#324).
VENDORED_DOC_PATTERNS = ("decisions/9[0-9][0-9][0-9]-*.md", "decisions/README.md")

# Generated by tools/generate_doc_toc.py, which excludes it from its own scan.
GENERATED_DOCS = {"TABLE_OF_CONTENTS.md"}


def _our_docs():
    """Every document under docs/ that this project wrote."""
    for path in sorted(DOCS_DIR.rglob("*.md")):
        relative = path.relative_to(DOCS_DIR)
        if relative.parts[0] in VENDORED_DOC_DIRS or relative.as_posix() in GENERATED_DOCS:
            continue
        if any(fnmatch.fnmatch(relative.as_posix(), p) for p in VENDORED_DOC_PATTERNS):
            continue
        yield path


def _frontmatter(path: Path) -> dict:
    """The document's YAML frontmatter, read the way the TOC generator reads it."""
    text = path.read_text(encoding="utf-8")
    if not text.startswith("---"):
        return {}
    return yaml.safe_load(text[3 : text.index("---", 3)]) or {}


@pytest.mark.parametrize("path", list(_our_docs()), ids=lambda p: p.name)
def test_every_doc_we_wrote_carries_frontmatter(path):
    """Without it a document reaches no audience section of TABLE_OF_CONTENTS.md and shows
    there with no description -- which is how "For Users" came to list eight documents about
    the project template and none about GCM (#198).

    Parsing matters as much as presence: a colon in an unquoted YAML scalar makes
    `safe_load` raise, the generator swallows that and treats the file as having none. Three
    of these did, silently, the first time they were written.
    """
    meta = _frontmatter(path)

    assert meta, f"{path.name} has no frontmatter, or it does not parse as YAML"
    for key in ("title", "description", "audience", "tags"):
        assert meta.get(key), f"{path.name}: frontmatter has no {key}"
    assert "gcm" in meta["tags"], f"{path.name}: tag it `gcm` so it can be told from vendored docs"


@pytest.mark.parametrize("path", list(_our_docs()), ids=lambda p: p.name)
def test_our_docs_do_not_claim_the_templates_audience(path):
    """`audience: users` in the vendored documents means users of pyproject-template. A GCM
    document claiming it lands in the same list, which is the confusion this fixed."""
    audience = _frontmatter(path).get("audience", [])

    assert "users" not in audience, (
        f"{path.name}: `users` is the template's audience; GCM's readers are `gcm-users`"
    )


@pytest.mark.parametrize("path", list(_our_docs()), ids=lambda p: p.name)
def test_no_line_of_our_docs_starts_with_an_issue_number(path):
    """Python-Markdown, which builds the site, reads a line that starts `#346 name` as a
    heading, measured with 3.10.3, where GitHub wants a space after the `#`. Text moved out of
    AGENTS.md (#430), whose lines are indented, can bring such a line along."""
    in_code = False
    starts = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("```"):
            in_code = not in_code
        elif not in_code and re.match(r"#\d", line):
            starts.append(number)

    assert not starts, f"{path.name}: lines {starts} start with #<number>, read as a heading"


def _nav_documents():
    """Every .md path named in the mkdocs nav, however deeply nested."""

    class Loader(yaml.SafeLoader):
        """mkdocs.yml carries tags PyYAML does not know; they are not in the nav."""

    Loader.add_multi_constructor("tag:yaml.org,2002:python/name:", lambda *_: None)
    Loader.add_constructor("!ENV", lambda *_: None)

    def walk(node, found):
        if isinstance(node, dict):
            for value in node.values():
                walk(value, found)
        elif isinstance(node, list):
            for value in node:
                walk(value, found)
        elif isinstance(node, str) and node.endswith(".md"):
            found.append(node)
        return found

    return walk(yaml.load(MKDOCS.read_text(encoding="utf-8"), Loader=Loader)["nav"], [])


def test_the_site_nav_and_the_docs_directory_agree():
    """The nav is hand-written, so a new guide is invisible in a site build until somebody
    remembers it. `docs/HOSTS-AND-FOLDERS.md` was added and nothing failed (#198)."""
    nav = _nav_documents()
    on_disk = {path.relative_to(DOCS_DIR).as_posix() for path in DOCS_DIR.rglob("*.md")}

    assert sorted(set(nav) - on_disk) == [], "mkdocs.yml navigates to files that do not exist"
    assert sorted(on_disk - set(nav)) == [], "documents under docs/ that the site nav omits"
    assert len(nav) == len(set(nav)), "a document appears twice in the nav"


def test_the_toc_lists_our_guides_under_their_own_heading():
    """ "For Users" was filtered on the audience the template claims, so it listed the
    template's documents. GCM's carry tags of their own and the section follows those."""
    toc = (DOCS_DIR / "TABLE_OF_CONTENTS.md").read_text(encoding="utf-8")
    guides = toc.split("<!-- BEGIN:tag=gcm-guide -->")[1].split("<!-- END:")[0]

    for name in (path.name for path in USER_GUIDES):
        assert name in guides, f"the TOC's GCM section does not list {name}"
    assert "template/" not in guides, "the template's documents are back in GCM's section"


# -- AGENTS.md must describe the tree that exists (#51) ---------------------

AGENTS = Path(__file__).resolve().parents[1] / "AGENTS.md"
REPO = AGENTS.parent
# AGENTS.md and the pages its notes moved to (#430), which the checks below read alike.
AGENT_NOTES = (AGENTS, *DESIGN_NOTES)


def _references(notes: Path) -> list[str]:
    return sorted(set(re.findall(r"`([^`]+)`", notes.read_text())))


# Suffixes that mark a reference as naming a file in this repo. Anything else -- API
# names like Gtk.Builder, bare globs like .deb, absolute system paths -- is left alone.
_FILE_SUFFIXES = (".py", ".md", ".glade", ".css", ".png", ".gif", ".expect", ".toml", ".desktop")
_REPO_DIRS = ("src/", "data/", "tests/", "docs/", "lang/")

# Bare filenames allowed as shorthand, but only where the full path is also given.
_SHORTHAND = {"app.py", "main.py", "__main__.py", "conftest.py", "relay.py"}


def _file_refs(notes: Path) -> list[str]:
    refs = []
    for ref in _references(notes):
        if " " in ref or ref.startswith(("/", "~", "$", ".")):
            continue
        if ref.endswith(_FILE_SUFFIXES) or ref.startswith(_REPO_DIRS):
            refs.append(ref)
    return refs


@pytest.mark.parametrize("notes", AGENT_NOTES, ids=lambda path: path.name)
def test_agents_md_and_the_design_notes_reference_paths_that_exist(notes):
    """The previous version described the pre-src/ layout and had 11 dead references.

    A reference is wrong two ways: the path may not exist at all, or -- the case that
    actually happened -- it may name a bare filename that lives somewhere else now. A
    design page uses a shorthand only where it also gives the full path, as AGENTS.md does.
    """
    refs = _file_refs(notes)
    least = 10 if notes == AGENTS else 1
    assert len(refs) >= least, f"reference extraction looks broken, only found {refs}"

    problems = []
    for ref in refs:
        if (REPO / ref).exists():
            continue
        base = Path(ref).name
        if base in _SHORTHAND:
            if not any(r.endswith("/" + base) for r in refs):
                problems.append(f"{ref}: used as shorthand but its full path is never given")
            continue
        elsewhere = [
            str(h.relative_to(REPO))
            for h in REPO.rglob(base)
            if ".git" not in h.parts and ".venv" not in h.parts
        ]
        problems.append(
            f"{ref}: does not exist" + (f", actual location {elsewhere}" if elsewhere else "")
        )

    assert not problems, f"{notes.name} is out of step with the tree: " + "; ".join(problems)


def test_agents_md_names_symbols_that_exist():
    """It names symbols rather than line numbers, so the names have to be real."""
    source = (REPO / "src" / "gnome_connection_manager" / "app.py").read_text()

    for symbol in ("conf", "CONFIG_OPTIONS", "SHORTCUT_DEFAULTS", "TERMINAL_ACTIONS"):
        assert symbol in AGENTS.read_text(), f"AGENTS.md no longer names {symbol}"
        assert re.search(rf"^(class |){symbol}\b", source, re.M), f"{symbol} is gone from app.py"


# A backticked name in the form of code: dotted, with an underscore or with a capital, and
# perhaps a call's parentheses. A lowercase word, `tab` or `main`, cannot be told from prose,
# and is left alone.
_CODE_NAME = re.compile(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*(?:\(\))?")

# Names the notes give from other programs, which none of GCM's files contain. The test after
# the next fails on an entry no note names any more, or one GCM's files now contain.
FOREIGN_NAMES = {
    # FreeRDP's source and its log
    "freerdp_settings_enforce_monitor_exists",
    "CS_MONITOR",
    "CS_MONITOR_EX",
    # Windows: a group policy, and what a script called to bring a window forward
    "DisablePasswordSaving",
    "SetForegroundWindow",
    "AppActivate",
    # X11, Wayland and Weston
    "ReplayPointer",
    "wl_data_source.send",
    "wl_keyboard.enter",
    "weston_seat_set_selection",
    "weston_desktop_xdg_positioner_get_geometry",
    "zwlr_virtual_pointer_manager_v1",
    # GTK's C source, and a method PyGObject does not have
    "gtk_menu_position",
    "gtk_window_guess_default_size",
    "gtk_window_compute_hints",
    "gtkmenu.c",
    "gtk_menu_item_real_popup_submenu",
    "gtk_menu_popup_internal",
    "gtk_menu_popdown",
    "gtk_window_set_unlimited_guessed_size",
    "Gdk.Window.add_filter",
    # A GDK call no code of GCM's makes, measured for a design page (#550)
    "Gdk.Window.get_frame_extents()",
    # The method a fake offered that the real Vte.Terminal lacks (#30)
    "select_none()",
    # Words: a Spanish locale, and a form of address in Spanish
    "es_MX",
    "Usted",
}

# Where GCM's own words are: its code, tests, scripts, glade file and catalogs, and not the
# Markdown being checked. Of this file only the names it defines, as AGENTS.md names
# UNDOCUMENTED_SETTINGS: its text would let the list above vouch for itself.
_TREE_ROOTS = ("src", "tests", "tools", "data", "lang")
_TREE_FILES = ("install.sh", "Makefile", "pyproject.toml", "dodo.py")
_TREE_SUFFIXES = {".py", ".expect", ".glade", ".css", ".po", ".desktop", ".toml", ".sh", ""}


@functools.cache
def _tree_words() -> frozenset[str]:
    this = Path(__file__).resolve()
    paths = [REPO / name for name in _TREE_FILES]
    for root in _TREE_ROOTS:
        paths += [p for p in (REPO / root).rglob("*") if p.is_file() and p.suffix in _TREE_SUFFIXES]
    words: set[str] = set()
    for path in paths:
        if path.resolve() != this and "__pycache__" not in path.parts:
            words |= set(re.findall(r"\w+", path.read_text(encoding="utf-8", errors="ignore")))
    for node in ast.parse(this.read_text(encoding="utf-8")).body:
        if isinstance(node, ast.FunctionDef | ast.ClassDef):
            words.add(node.name)
        elif isinstance(node, ast.Assign | ast.AnnAssign):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            words |= {target.id for target in targets if isinstance(target, ast.Name)}
    return frozenset(words)


def _code_names(notes: Path) -> list[str]:
    names = []
    for ref in _references(notes):
        name = ref.removesuffix("()")
        if _CODE_NAME.fullmatch(ref) and ("." in name or "_" in name or name != name.lower()):
            names.append(ref)
    return names


def _in_tree(ref: str) -> bool:
    return all(part in _tree_words() for part in ref.removesuffix("()").split("."))


@pytest.mark.parametrize("notes", AGENT_NOTES, ids=lambda path: path.name)
def test_agents_md_and_the_design_notes_name_symbols_that_exist(notes):
    """A name in the form of code has to be one GCM's files contain, each part of it, so that
    a symbol renamed or removed fails here rather than sending an agent after it (#430).
    `Rdp.in_tab` needs `Rdp` and `in_tab` both, though not that one holds the other."""
    names = _code_names(notes)
    stale = [ref for ref in names if ref not in FOREIGN_NAMES and not _in_tree(ref)]

    assert names, f"name extraction looks broken for {notes.name}"
    assert not stale, f"{notes.name} names what none of GCM's files contain: {stale}"


def test_each_foreign_name_is_named_and_is_not_gcms():
    """The list above stays the names that need it, or it hides the next stale one."""
    named = {ref for notes in AGENT_NOTES for ref in _code_names(notes)}

    assert sorted(FOREIGN_NAMES - named) == [], "no note names these any more"
    assert sorted(ref for ref in FOREIGN_NAMES if _in_tree(ref)) == [], "GCM's files have these"


@pytest.mark.parametrize("page", DESIGN_NOTES, ids=lambda path: path.name)
def test_agents_md_points_to_each_design_page(page):
    """A page no entry names is a page no agent is sent to read (#430)."""
    assert f"`docs/design/{page.name}`" in AGENTS.read_text()


@pytest.mark.parametrize("notes", AGENT_NOTES, ids=lambda path: path.name)
def test_agents_md_and_the_design_notes_carry_no_line_number_references(notes):
    """Line numbers rot: the old file pointed at a path:line wrong in both halves."""
    stale = re.findall(r"`[^`]*\.py:\d+`", notes.read_text())

    assert not stale, f"replace line-number references with symbol names: {stale}"


def test_agents_md_does_not_claim_tests_are_manual():
    text = AGENTS.read_text().lower()

    assert "tests are manual" not in text
    assert "doit code_test" in text


# Every agent loads AGENTS.md at every start, so it keeps what any change can trip over,
# and a design note goes beside its code: in its module's docstrings, or in a docs/design/
# page for an area that spans files (#430). The limits are its size once the last area
# had moved out, 542 lines and 42,825 bytes at aea5f34, with room for the few lines #447
# adds. Raise them only for a rule every change needs.
AGENTS_MD_MAX_LINES = 560
AGENTS_MD_MAX_BYTES = 44_500


def test_agents_md_stays_within_its_size():
    """It held 1,734 lines at 517530a, before #430's first piece merged: design notes, mostly."""
    text = AGENTS.read_bytes()
    lines = text.count(b"\n")
    hint = "put design notes beside their code, in a docstring or a docs/design/ page (#430)"

    assert lines <= AGENTS_MD_MAX_LINES, f"AGENTS.md has {lines} lines: {hint}"
    assert len(text) <= AGENTS_MD_MAX_BYTES, f"AGENTS.md has {len(text)} bytes: {hint}"


def test_agents_md_lists_the_locales_that_exist():
    locales = sorted(p.name for p in (REPO / "lang").iterdir() if p.is_dir())
    text = AGENTS.read_text()

    for locale in locales:
        assert re.search(rf"\b{locale}\b", text), f"AGENTS.md omits the {locale} locale"


# Modules AGENTS.md is expected to describe. Package markers carry nothing to say, and
# entry points are covered by the one prose line about them.
_UNDOCUMENTED_BY_DESIGN = {"__init__.py"}

# Directories under tools/ vendored from pyproject-template (#115). This test exists to
# stop AGENTS.md going stale about *our* modules; upstream tooling is maintained and
# documented in the template, and listing it here would mean re-describing someone else's
# code every time a sync pulls a new file in.
_VENDORED_FROM_TEMPLATE = {"pyproject_template", "doit", "hooks", "statusline"}
# Vendored files that sit directly in tools/ rather than in a directory of their own.
_VENDORED_FILES = {"generate_doc_toc.py"}


def source_modules():
    roots = [REPO / "src" / "gnome_connection_manager", REPO / "tools"]
    return sorted(
        path
        for root in roots
        if root.is_dir()
        for path in root.rglob("*.py")
        if path.name not in _UNDOCUMENTED_BY_DESIGN
        and "__pycache__" not in path.parts
        and not _VENDORED_FROM_TEMPLATE & set(path.parts)
        and path.name not in _VENDORED_FILES
    )


def test_agents_md_describes_every_module():
    """The existing path check is one-directional.

    It verifies that everything AGENTS.md names exists, which says nothing about modules
    it has never heard of. That asymmetry let the file go stale twice -- relay.py, osc52.py
    and vtehtml.py all landed without it noticing.
    """
    text = AGENTS.read_text()
    modules = source_modules()

    assert len(modules) >= 5, f"module discovery looks broken: {modules}"
    missing = [str(path.relative_to(REPO)) for path in modules if path.name not in text]

    assert not missing, f"AGENTS.md does not mention: {missing}"


def test_project_structure_names_every_module():
    """The Project Layout tree in PROJECT_STRUCTURE.md went stale as AGENTS.md's did (#462)."""
    text = (REPO / "docs" / "PROJECT_STRUCTURE.md").read_text()
    missing = [str(path.relative_to(REPO)) for path in source_modules() if path.name not in text]

    assert not missing, f"PROJECT_STRUCTURE.md does not mention: {missing}"


SPEC = REPO / "docs" / "SPEC.md"

# The figures are approximate by intent ("measured from the current tree"), so this
# allows drift and objects only when they stop being true enough to quote. They were
# 30% and 169% out before anyone noticed.
_FIGURE_TOLERANCE = 0.20


def _documented_figure(pattern):
    """Whitespace is collapsed first: the prose wraps, so a figure and the words that
    identify it land on the same line only by luck."""
    found = re.search(pattern, re.sub(r"\s+", " ", SPEC.read_text()))
    assert found, f"SPEC.md no longer states a figure matching {pattern!r}"
    return int(found.group(1).replace(",", ""))


def _line_count(relative):
    return len((REPO / relative).read_text(encoding="utf-8", errors="replace").splitlines())


APP = "src/gnome_connection_manager/app.py"

# The modules the port would carry over are the ones that never reach for the toolkit.
_IMPORTS_TOOLKIT = re.compile(r"(?m)^import gi\b|gi\.repository")


def _test_lines():
    """GCM's own: a port would keep the template's tests of its tooling, in tests/template/."""
    template = REPO / "tests" / "template"
    return sum(
        _line_count(path.relative_to(REPO))
        for path in (REPO / "tests").rglob("*.py")
        if template not in path.parents
    )


def _toolkit_calls(name):
    return len(re.findall(rf"\b{name}\.", (REPO / APP).read_text()))


def _toolkit_free_lines():
    return sum(
        _line_count(path.relative_to(REPO))
        for path in sorted((REPO / "src").rglob("*.py"))
        if not _IMPORTS_TOOLKIT.search(path.read_text(encoding="utf-8"))
    )


def _conf_class_lines():
    """`conf` is plain defaults, so it carries over even though app.py does not."""
    tree = ast.parse((REPO / APP).read_text())
    found = [n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "conf"]

    assert found, "app.py no longer defines a `conf` class at module level"
    conf = found[0]

    assert conf.end_lineno is not None, "ast gave the class no end line"
    return conf.end_lineno - conf.lineno + 1


def _growth(baseline_pattern, actual):
    """How far a figure has come since it was first measured (490670f). The baseline is
    history, so it is read from the prose beside it rather than measured again -- what is
    checked is that the percentage still follows from the baseline and the tree."""
    return round(100 * (actual / _documented_figure(baseline_pattern) - 1))


@pytest.mark.parametrize(
    ("pattern", "measure"),
    [
        (r"`app\.py` is ([\d,]+) lines", lambda: _line_count(APP)),
        (
            r"~([\d,]+) direct toolkit calls",
            lambda: sum(map(_toolkit_calls, ("Gtk", "Gdk", "Vte"))),
        ),
        (r"\(([\d,]+) `Gtk\.`", lambda: _toolkit_calls("Gtk")),
        (r"([\d,]+) `Gdk\.`", lambda: _toolkit_calls("Gdk")),
        (r"([\d,]+) `Vte\.`", lambda: _toolkit_calls("Vte")),
        (
            r"([\d,]+) lines of Glade",
            lambda: _line_count("data/ui/gnome-connection-manager.glade"),
        ),
        (r"([\d,]+) lines of tests", _test_lines),
        (r"is ([\d,]+) lines, and the `conf` class", _toolkit_free_lines),
        (r"`conf` class inside `app\.py` another ([\d,]+)", _conf_class_lines),
        (
            r"`app\.py` by ([\d,]+)%",
            lambda: _growth(r"`app\.py` was ([\d,]+) lines", _line_count(APP)),
        ),
        (r"the tests by ([\d,]+)%", lambda: _growth(r"the tests were ([\d,]+)", _test_lines())),
    ],
)
def test_spec_effort_figures_are_still_roughly_true(pattern, measure):
    """§14's port estimate rests on these, so a reader may well check them."""
    documented = _documented_figure(pattern)
    actual = measure()

    drift = abs(actual - documented) / max(actual, 1)
    assert drift <= _FIGURE_TOLERANCE, (
        f"SPEC.md says {documented:,} but the tree has {actual:,} ({drift:.0%} out); re-measure §14"
    )


# The share rewritten is a ratio of the figures above, so the relative allowance they use
# would wave through the 85% that stood against a true 77%. Three points is around 300
# lines moving between app.py and the modules that import no toolkit.
_SHARE_TOLERANCE = 3


def test_spec_effort_share_rewritten_is_still_roughly_true():
    """The one figure in §14 that had actually drifted, and the one the section rests on."""
    documented = _documented_figure(r"about ([\d,]+)% of the application is rewritten")
    carried = _toolkit_free_lines() + _conf_class_lines()
    total = sum(_line_count(path.relative_to(REPO)) for path in (REPO / "src").rglob("*.py"))
    actual = round(100 * (1 - carried / total))

    assert abs(actual - documented) <= _SHARE_TOLERANCE, (
        f"SPEC.md says {documented}% of the application is rewritten, but {carried:,} of "
        f"{total:,} lines carry over, making it {actual}%; re-measure §14"
    )


# -- the task runner is doit, and the docs have to say so (#146) ------------

# `just` was replaced by `doit` in e944cdb. Every recipe was migrated, but three doc
# references were not, and one of them sat inside a block of otherwise-correct doit
# commands -- the shape of drift a reader trusts and a writer skims past.
_JUST_INVOCATION = re.compile(
    r"""
      install \s+ just \b        # cargo install just / apt install just
    | ` \s* just \b              # `just clean` in prose
    | ^ \s* just \b              # just clean, on its own line in a code block
    | github\.com/casey/just     # a link naming it as the project's task runner
    """,
    re.MULTILINE | re.VERBOSE,
)


# The Makefile is checked too: its translate comment pointed at `just translate` for
# long enough to outlive the justfile, which is #148.
_JUST_FREE_FILES = [*_MARKDOWN_DOCS, "Makefile"]


@pytest.mark.parametrize("relative", _JUST_FREE_FILES)
def test_docs_do_not_invoke_just(relative):
    """The word survives in prose ("just a", "justified"); the command must not."""
    body = (REPO / relative).read_text(encoding="utf-8")

    found = sorted({m.group(0).strip() for m in _JUST_INVOCATION.finditer(body)})

    assert not found, f"{relative} still invokes the removed task runner: {found}"


# -- the Makefile's translate comment must point somewhere real (#148) ------

# It tells a reader where the other half of a deliberate duplication lives. That is only
# useful while the names resolve, and the reason this test exists is that they stopped:
# the comment went on naming a justfile recipe for 27 commits after the justfile was
# deleted, and #146 -- which swept the same drift out of the docs -- walked past it.
_TRANSLATE_COMMENT_REFERENTS = [
    ("tools/doit/gcm.py", "_compile_catalogs"),
    ("tools/build_mo.py", None),
]


def _translate_comment() -> str:
    """The comment block immediately above the Makefile's translate target."""
    lines = (REPO / "Makefile").read_text(encoding="utf-8").splitlines()
    target = lines.index("translate:")
    start = target
    while start > 0 and lines[start - 1].startswith("#"):
        start -= 1
    return "\n".join(lines[start:target])


@pytest.mark.parametrize(("path", "symbol"), _TRANSLATE_COMMENT_REFERENTS)
def test_translate_comment_points_at_something_that_exists(path, symbol):
    comment = _translate_comment()
    assert path in comment, f"the Makefile's translate comment no longer names {path}"

    referent = REPO / path
    assert referent.is_file(), f"the comment names {path}, which is not in the tree"
    if symbol is not None:
        # Both directions. Asserting only that the tree still defines the symbol lets
        # the comment drift to a name nothing has, which is the failure being guarded.
        assert symbol in comment, f"the Makefile's translate comment no longer names {symbol}"
        assert f"def {symbol}" in referent.read_text(encoding="utf-8"), (
            f"the comment names {symbol}, which {path} no longer defines"
        )


# doit's own subcommands, which are not tasks and so are not in tools/doit/.
_DOIT_BUILTINS = {"list", "help", "clean", "forget", "ignore", "auto", "info", "reset-dep"}


def _defined_task_names() -> set[str]:
    defined = set()
    for module in sorted((REPO / "tools" / "doit").glob("*.py")):
        source = module.read_text(encoding="utf-8")
        defined.update(re.findall(r"^def task_(\w+)", source, re.MULTILINE))
    return defined


def _command_lines(body: str) -> list[str]:
    """Every inline-code span and every line inside a fenced block.

    Prose says "the doit tasks" and "doit is a dev dependency"; only these two forms
    are a reader being told what to type, so only these two are checked.
    """
    lines = []
    in_fence = False
    for line in body.splitlines():
        if line.lstrip().startswith("```"):
            in_fence = not in_fence
            continue
        if in_fence:
            lines.append(line.strip())
        else:
            lines.extend(span.strip() for span in re.findall(r"`([^`]+)`", line))
    return lines


def test_documented_doit_tasks_all_exist():
    """A named task that does not exist is the failure #146 was made of: `just run`
    became `doit launch` (now `doit app_launch`), and nothing would have caught a doc that kept saying `run`."""
    known = _defined_task_names() | _DOIT_BUILTINS
    assert "app_launch" in known, "task discovery found nothing; the parser is wrong"

    unknown = {}
    for relative in _MARKDOWN_DOCS:
        named = set()
        for line in _command_lines((REPO / relative).read_text(encoding="utf-8")):
            found = re.match(r"doit\s+([a-z][\w-]*)", line)
            if found:
                named.add(found.group(1))
        missing = sorted(named - known)
        if missing:
            unknown[relative] = missing

    assert not unknown, f"docs name doit tasks that do not exist: {unknown}"


# -- the pages GitHub shows hold no placeholder (#627, #694) -----------------

# `.github/SECURITY.md` came in with the template's text (64a8af3), and from then on it told a
# reader to write to `security@example.com`, a placeholder, and listed `0.1.x` as the supported
# version, a series GCM has no release of. Nothing read the page, so nothing failed. The checks
# take the page's text, so that they can be tried on that old text. The code of conduct and the
# page GitHub shows for a new issue came in the same way (#694).
SECURITY_POLICY = REPO / ".github" / "SECURITY.md"
CODE_OF_CONDUCT = REPO / ".github" / "CODE_OF_CONDUCT.md"
NEW_ISSUE_PAGE = REPO / ".github" / "ISSUE_TEMPLATE" / "config.yml"
CHANGELOG = REPO / "CHANGELOG.md"

# An address at a domain RFC 2606 keeps for documentation, or at a subdomain of one. A name that
# only starts with "example", as `exampleco.com`, is some other domain.
_EXAMPLE_ADDRESS = re.compile(
    r"[\w.+-]+@(?:[\w-]+\.)*example\.(?:com|org|net)(?![\w-])", re.IGNORECASE
)

# What else the template leaves for a project to fill in: its repository, as `{owner}/{repo}`,
# and a note in brackets, as `[INSERT CONTACT EMAIL]`.
_UNFILLED = re.compile(r"\{(?:owner|repo)\}|\[INSERT\b[^\]\n]*\]")

# A version in prose or in a table: two or more numbers joined by dots, the last one perhaps an
# `x` for a series, as in `2.3.0`, `2.3` and `0.1.x`. A number on its own is none, and nor is
# the `vX.Y.Z` that says what a tag looks like.
_VERSION = re.compile(r"(?<![\w.])v?(\d+(?:\.(?:\d+|x))+)(?!\w)", re.IGNORECASE)


def _example_addresses(page: str) -> list[str]:
    """Each address in `page` at example.com, example.org or example.net, or at a subdomain."""
    return [found.group(0) for found in _EXAMPLE_ADDRESS.finditer(page)]


def _placeholders(page: str) -> list[str]:
    """What `page` still holds of the template's: an example address, or a gap left to fill in."""
    return [*_example_addresses(page), *_UNFILLED.findall(page)]


def _released_versions(changelog: str, current: str) -> list[str]:
    """The versions the changelog has a release heading for, and `current`, the project's own."""
    headings = re.findall(r"^## \[(\d+\.\d+\.\d+)\]", changelog, re.MULTILINE)
    return sorted({*headings, current})


def _supported_versions(page: str) -> str | None:
    """What `page` says under its "Supported Versions" heading, up to the next `## ` heading."""
    found = re.search(r"^## Supported Versions\n(.*?)(?=^## |\Z)", page, re.MULTILINE | re.DOTALL)
    return found.group(1) if found else None


def _versions_gcm_lacks(section: str, released: list[str]) -> list[str]:
    """Each version `section` names that is not in `released`, nor a series one of them is in."""
    have = [tuple(version.split(".")) for version in released]
    lacking = []
    for named in _VERSION.findall(section):
        parts = tuple(named.lower().split("."))
        if parts[-1] == "x":
            parts = parts[:-1]
        if not any(version[: len(parts)] == parts for version in have):
            lacking.append(named)
    return lacking


def _project_version() -> str:
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    version: str = project["version"]
    return version


# The releases GCM had when #627 was written, a list that only grows. The cases below run against
# it and not against the changelog, so that a release made later cannot turn a version they call
# unreleased into a released one: `3.0.x` is flagged now, and would not be once there is a 3.0.0.
RELEASES = ["2.0.0", "2.1.0", "2.1.1", "2.2.0", "2.2.1", "2.3.0"]


@pytest.mark.parametrize(
    "page", [SECURITY_POLICY, CODE_OF_CONDUCT, NEW_ISSUE_PAGE], ids=lambda page: page.name
)
def test_a_page_github_shows_holds_no_placeholder(page: Path) -> None:
    """The template's policy sent a vulnerability to `security@example.com` in two places, and
    GCM shipped it so from 64a8af3 until #627, with no private way left to reach the maintainer.
    Until #694 the code of conduct had people write to `[INSERT CONTACT EMAIL]`, and both links of
    the new issue page went to `{owner}/{repo}`."""
    text = page.read_text(encoding="utf-8")

    assert text.strip(), f"{page.name} is empty, so there is nothing to check"
    found = _placeholders(text)
    assert not found, f"{page.relative_to(REPO)} holds a placeholder: {found}"


def test_each_link_of_the_new_issue_page_is_a_file_of_this_repository() -> None:
    """One link went to the discussions, which are off for GCM's repository, so it led nowhere
    even with the name filled in (#694). A file in the tree is what can be checked here: a link
    to anything else needs a check of its own."""
    project = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    files = f"{project['urls']['Homepage']}/blob/main/"
    links = yaml.safe_load(NEW_ISSUE_PAGE.read_text(encoding="utf-8"))["contact_links"]

    assert links, "the new issue page has no link to check"
    for url in [link["url"] for link in links]:
        assert url.startswith(files), f"{url} is no file on main of GCM's repository"
        assert (REPO / url.removeprefix(files)).is_file(), f"{url} names a file that is not here"


def test_each_link_of_the_security_policy_to_a_page_here_lands_on_a_heading() -> None:
    """The policy sends a reader to the guides for the key file and the rest, by their headings."""
    links = re.findall(r"\]\((\.\./[^)#]+)(?:#([^)]+))?\)", SECURITY_POLICY.read_text("utf-8"))

    assert links, "the security policy links to no page here, so there is nothing to check"
    for target, anchor in links:
        page = SECURITY_POLICY.parent / target
        assert page.is_file(), f"the security policy links to {target}, which is not here"
        lines = page.read_text(encoding="utf-8").splitlines()
        slugs = {_heading_slug(line) for line in lines if line.startswith("#")}
        assert not anchor or anchor in slugs, f"{target} has no heading for #{anchor}"


def test_the_security_policy_names_no_version_gcm_lacks() -> None:
    """The template's page listed `0.1.x` as the supported version, which GCM never released, and
    GCM shipped it so from 64a8af3 until #627."""
    section = _supported_versions(SECURITY_POLICY.read_text(encoding="utf-8"))
    assert section is not None, "the security policy has no Supported Versions section to check"
    released = _released_versions(CHANGELOG.read_text(encoding="utf-8"), _project_version())

    lacking = _versions_gcm_lacks(section, released)

    assert not lacking, (
        f"the Supported Versions of .github/SECURITY.md name {lacking}, "
        f"which GCM has not released: its releases are {released}"
    )


@pytest.mark.parametrize(
    ("text", "found"),
    [
        pytest.param(
            "Send an email to: security@example.com",
            ["security@example.com"],
            id="the-templates-own-line-is-flagged",
        ),
        pytest.param(
            "Send an email to: security@example.org",
            ["security@example.org"],
            id="example-org-is-kept-for-documentation-as-well",
        ),
        pytest.param(
            "Send an email to: security@example.net",
            ["security@example.net"],
            id="example-net-is-kept-for-documentation-as-well",
        ),
        pytest.param(
            "Send an email to: security@mail.example.com",
            ["security@mail.example.com"],
            id="a-subdomain-of-a-reserved-domain-is-as-much-a-placeholder",
        ),
        pytest.param(
            "Send an email to: SECURITY@EXAMPLE.COM",
            ["SECURITY@EXAMPLE.COM"],
            id="upper-case-is-the-same-address",
        ),
        pytest.param(
            "Write to security@example.com or to reports@example.org.",
            ["security@example.com", "reports@example.org"],
            id="every-placeholder-in-the-text-is-found-not-the-first-alone",
        ),
        pytest.param(
            "Send an email to: security@exampleco.com",
            [],
            id="a-name-that-only-starts-with-example-is-another-domain",
        ),
        pytest.param(
            "Send an email to: someone@users.noreply.github.com",
            [],
            id="a-real-looking-address-is-not-flagged",
        ),
    ],
)
def test_the_address_check_flags_the_templates_placeholder_and_no_other(
    text: str, found: list[str]
) -> None:
    assert _example_addresses(text) == found
    assert _placeholders(text) == found


@pytest.mark.parametrize(
    ("text", "found"),
    [
        pytest.param(
            "responsible for enforcement at\n[INSERT CONTACT EMAIL].",
            ["[INSERT CONTACT EMAIL]"],
            id="the-code-of-conducts-own-line",
        ),
        pytest.param(
            "url: https://github.com/{owner}/{repo}/discussions",
            ["{owner}", "{repo}"],
            id="the-new-issue-pages-own-link",
        ),
        pytest.param(
            "Write to reports@example.org, or see {repo}.",
            ["reports@example.org", "{repo}"],
            id="each-kind-is-named",
        ),
        pytest.param(
            "[Insert](../README.md#insert) a {name}, see [the guide](x.md).",
            [],
            id="a-link-and-a-placeholder-of-gcms-are-none",
        ),
    ],
)
def test_the_placeholder_check_flags_what_the_template_left_to_fill_in(
    text: str, found: list[str]
) -> None:
    assert _placeholders(text) == found


@pytest.mark.parametrize(
    ("text", "lacking"),
    [
        pytest.param(
            "| 0.1.x   | :white_check_mark: |",
            ["0.1.x"],
            id="the-templates-own-row-names-a-series-gcm-never-had",
        ),
        pytest.param(
            "| 3.0.x   | :white_check_mark: |",
            ["3.0.x"],
            id="a-series-gcm-has-not-released-is-flagged",
        ),
        pytest.param(
            "| 2.3.1   | :white_check_mark: |",
            ["2.3.1"],
            id="a-patch-release-gcm-has-not-made-is-flagged",
        ),
        pytest.param(
            "| 2.3.x   | :white_check_mark: |",
            [],
            id="the-series-of-the-latest-release-is-not-flagged",
        ),
        pytest.param(
            "| 2.3.0   | :white_check_mark: |",
            [],
            id="a-release-gcm-made-is-not-flagged",
        ),
        pytest.param(
            "| 2.0.x   | :x:                |",
            [],
            id="an-older-series-gcm-did-release-is-not-flagged",
        ),
        pytest.param(
            "Update to `v2.3.0`, as 0.1.x gets nothing.",
            ["0.1.x"],
            id="a-sentence-is-read-and-a-tags-v-is-not-part-of-the-version",
        ),
        pytest.param(
            "A release is a `vX.Y.Z` tag. Only the latest gets fixes.",
            [],
            id="the-shape-of-a-tag-names-no-version",
        ),
    ],
)
def test_the_version_check_flags_what_gcm_never_released_and_nothing_it_did(
    text: str, lacking: list[str]
) -> None:
    assert _versions_gcm_lacks(text, RELEASES) == lacking


def test_the_supported_versions_section_ends_at_the_next_heading() -> None:
    page = (
        "# Security Policy\n\n## Supported Versions\n\nOnly 2.3.x.\n\n### A note\n\nSee 2.2.x.\n\n"
        "## Reporting a Vulnerability\n\nThe 0.1.x series is not named here.\n"
    )

    assert _supported_versions(page) == "\nOnly 2.3.x.\n\n### A note\n\nSee 2.2.x.\n\n"
    assert _supported_versions("# Security Policy\n\n## Reporting a Vulnerability\n") is None


def test_the_released_versions_are_the_changelogs_headings_and_the_projects_own() -> None:
    changelog = (
        "## [Unreleased]\n\n### Fixed\n- 9.9.9 is in a bullet, not a heading\n\n"
        "## [2.1.0] - 2026-10-20\n\n## [2.0.0] - 2026-10-19\n"
    )

    assert _released_versions(changelog, "2.2.0") == ["2.0.0", "2.1.0", "2.2.0"]


def test_the_releases_the_cases_run_against_are_gcms_own() -> None:
    """The list the cases use is kept apart from the changelog, so it has to stay inside it."""
    released = _released_versions(CHANGELOG.read_text(encoding="utf-8"), _project_version())

    assert set(RELEASES) <= set(released), (
        f"the changelog lacks releases the cases rely on: {sorted(set(RELEASES) - set(released))}"
    )

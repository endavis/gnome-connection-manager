"""The save around the merge: what `loadConfig`, `writeConfig` and the start do with gcm.conf (#612, #668).

`tests/test_merge.py` holds the merge itself, as data. These tests hold what `app.py` does with
it: one GCM alone, the save at the start of what a load made up, two GCMs in a process taking
turns, the lock, and a save that fails. Two real GCMs in processes of their own come last.

Two GCMs in one process: `app.py` keeps a GCM's state in module globals and in `conf`, so each
GCM here has them saved and put back around its turn (`Gcm.turn`), and `loadConfig` takes the
defaults of an untouched GCM, as a process of its own would.
"""

from __future__ import annotations

import base64
import contextlib
import errno
import io
import json
import logging
import os
import subprocess
import sys
import time
import types
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from gnome_connection_manager.utils import configfile, crypto, merge, store
from tests.test_config import _wmain_that_saves

if TYPE_CHECKING:
    import configparser
    from collections.abc import Collection, Iterator

REPO = Path(__file__).resolve().parents[1]

# What `loadConfig` sets and a save reads, besides `conf`: a GCM's own state, which a second GCM
# in the same process would otherwise share.
GLOBALS = (
    "groups",
    "folders",
    "shortcuts",
    "unbound_commands",
    "snippets",
    "custom_keys",
    "seen",
    "stored_texts",
    "unread_hosts",
    "unread_options",
    "renamed_hosts",
)

FLOCK = pytest.mark.skipif(sys.platform == "win32", reason="flock is POSIX behaviour")


def fresh_globals(app: types.ModuleType) -> dict[str, Any]:
    return {
        "groups": {},
        "folders": app.FolderTree(),
        "shortcuts": {},
        "unbound_commands": set(),
        "snippets": [],
        "custom_keys": {},
        "seen": None,
        "stored_texts": {},
        "unread_hosts": [],
        "unread_options": [],
        "renamed_hosts": [],
    }


class Gcm:
    """One GCM of several in a process, with its own globals, `conf` and encryption salt."""

    def __init__(self, app: Any, defaults: dict[str, object], salt: int) -> None:
        self.app = app
        self.defaults = defaults
        self.salt = bytes([salt]) * 16
        self.wmain = _wmain_that_saves(app)
        self.globals = fresh_globals(app)
        self.conf = dict(defaults)

    @contextlib.contextmanager
    def turn(self) -> Iterator[Gcm]:
        """This GCM's globals and `conf` are the module's for the block, and are kept after it."""
        for name, value in self.globals.items():
            setattr(self.app, name, value)
        for name, value in self.conf.items():
            setattr(self.app.conf, name, value)
        crypto._process_salt = self.salt
        try:
            yield self
        finally:
            self.globals = {name: getattr(self.app, name) for name in GLOBALS}
            self.conf = self.app.option_values()

    def load(self) -> None:
        with self.turn():
            self.wmain.loadConfig(self.defaults)

    def start(self) -> None:
        """What `initLeftPane` does of this: the load, and the save of what it made up."""
        with self.turn():
            self.wmain.loadConfig(self.defaults)
            self.wmain.save_what_the_load_made_up(self.defaults)

    def save(self) -> bool:
        with self.turn():
            return bool(self.wmain.writeConfig())

    def hosts(self) -> dict[str, Any]:
        """Each host this GCM holds, by name."""
        return {host.name: host for filed in self.globals["groups"].values() for host in filed}

    def add_host(self, name: str, group: str = "ops", password: str = "secret") -> Any:
        host = new_host(self.app, name, group, password)
        self.globals["groups"].setdefault(group, []).append(host)
        return host

    def delete_host(self, name: str) -> None:
        host = self.hosts()[name]
        self.globals["groups"][host.group].remove(host)


def new_host(app: Any, name: str, group: str = "ops", password: str = "secret") -> Any:
    return app.Host(
        group,
        name,
        f"{name} description",
        f"{name}.example.com",
        "netops",
        password,
        "",
        "22",
        "",
        "ssh",
        "",
        "0",
        "",
        "",
        False,
        False,
        False,
        "0",
        "",
        False,
        0,
        0,
        "",
    )


# The window the stand-ins give a save (`_wmain_that_saves`): no row collapsed, a panel of 100, not
# maximized.
STAND_IN_WINDOW = store.WindowState([], [], 100, False)


def render(config: configparser.RawConfigParser) -> bytes:
    """A config as `configfile.write` renders it."""
    buffer = io.StringIO()
    config.write(buffer)
    return buffer.getvalue().encode("utf-8")


def old_save_config(app: Any, path: Path) -> configparser.RawConfigParser:
    """gcm.conf as `edca27f`'s `writeConfig` made it from the file and this GCM's globals, which
    are those of the module when it is called: the file less what a save writes, then
    `write_options`, `sync_folders`, `records_written` and `write_records`, each as it called them:
    the whole list, which an older GCM writes as it saves, and which does not merge."""
    config = configfile.unwritten(configfile.load(path).config)
    store.write_options(
        config,
        app.option_values(),
        STAND_IN_WINDOW,
        app.unread_options,
        title=app.app_name,
        version=app.app_fileversion,
        key_problem=bool(app.key_problem),
    )
    app.sync_folders()
    records = store.records_written(
        app.groups, app.folders, app.shortcuts, app.unbound_commands, app.snippets
    )
    store.write_records(
        config, records, app.unread_hosts, lambda plain: crypto.encrypt(app.get_password(), plain)
    )
    return config


def what_the_old_save_wrote(app: Any, path: Path) -> bytes:
    return render(old_save_config(app, path))


class OldGcm(Gcm):
    """An older GCM (2.3.0), which does not merge: it writes its whole list as it saves, from the
    file less the sections a save writes, as `old_save_config` does, and never the mark (#612).

    `unknown` are the names of options it does not know, of a host or of `[options]`: it neither
    holds nor writes them, as v2.1.1 holds no `tab-color`. The file it reads has them all, and its
    save is the file as such a GCM leaves it.
    """

    def __init__(
        self, app: Any, defaults: dict[str, object], salt: int, path: Path, unknown: Collection[str]
    ) -> None:
        super().__init__(app, defaults, salt)
        self.path = path
        self.unknown = frozenset(unknown)

    def start(self) -> None:
        """What it does of the start is the load: it merges nothing and saves nothing of its own."""
        self.load()

    def save(self) -> bool:
        with self.turn():
            config = old_save_config(self.app, self.path)
        for section in config.sections():
            if section == "options" or section.startswith(configfile.HOST_PREFIX):
                for option in self.unknown & set(store.own_options(config, section)):
                    config.remove_option(section, option)
        self.path.write_bytes(render(config))
        return True


class World:
    """gcm.conf in a folder of the test's, and the GCMs that share it."""

    def __init__(self, app: Any, folder: Path) -> None:
        self.app = app
        self.folder = folder
        self.path = folder / "gcm.conf"
        self.defaults = app.option_values()
        self.made = 0

    def gcm(self) -> Gcm:
        self.made += 1
        return Gcm(self.app, self.defaults, self.made)

    def old_gcm(self, *unknown: str) -> OldGcm:
        """An older GCM, which does not know the options named: see `OldGcm`."""
        self.made += 1
        return OldGcm(self.app, self.defaults, self.made, self.path, unknown)

    def raw(self) -> bytes:
        return self.path.read_bytes()

    def config(self) -> configparser.RawConfigParser:
        return configfile.load(self.path).config

    def host_names(self) -> list[str]:
        """The `name` of each `[host N]` the file holds, in its order."""
        config = self.config()
        return [
            config.get(section, "name")
            for section in config.sections()
            if section.startswith(configfile.HOST_PREFIX)
        ]

    def salts(self) -> set[bytes]:
        """The salt each stored password was encrypted under: the file's, which a save writes anew."""
        config = self.config()
        found = set()
        for section in config.sections():
            if section.startswith(configfile.HOST_PREFIX):
                text = config.get(section, "pass")
                if text.startswith("v2$"):
                    found.add(base64.b64decode(text[3:])[:16])
        return found


@pytest.fixture
def world(app_module: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> World:
    folder = tmp_path / "gcm"
    folder.mkdir()
    monkeypatch.setattr(app_module, "CONFIG_FILE", str(folder / "gcm.conf"))
    monkeypatch.setattr(
        app_module, "CONFIG_DIRECTORY", app_module.CONFIG_DIRECTORY._replace(path=folder)
    )
    monkeypatch.setattr(app_module, "enc_passwd", "the key of the test")
    monkeypatch.setattr(app_module, "get_username", lambda: "tester")
    # Each GCM has a salt of its own, as a process has: put back with the module.
    monkeypatch.setattr(crypto, "_process_salt", None)
    return World(app_module, folder)


@pytest.fixture
def fixed_world(world: World, monkeypatch: pytest.MonkeyPatch) -> World:
    """The same, with an encryption that is the same each time, so that bytes can be compared:
    the real one draws an iv at random for each password."""
    monkeypatch.setattr(crypto, "encrypt", lambda passw, plain: f"enc:{plain}")
    monkeypatch.setattr(
        crypto, "decrypt", lambda passw, text, legacy=False: text.removeprefix("enc:")
    )
    return world


def spy_on_writes(monkeypatch: pytest.MonkeyPatch) -> list[bytes]:
    """The bytes each `configfile.write` of the test writes, in order."""
    written: list[bytes] = []
    real = configfile.write

    def write(path: Path, config: configparser.RawConfigParser, mode: int) -> bytes:
        data = real(path, config, mode)
        written.append(data)
        return data

    monkeypatch.setattr(configfile, "write", write)
    return written


def spy_on_merging(monkeypatch: pytest.MonkeyPatch) -> list[bool]:
    """Whether the merge ran, for each save of the test."""
    ran: list[bool] = []
    real = merge.prepare

    def prepare(*args: Any, **kwargs: Any) -> merge.Prepared:
        prepared = real(*args, **kwargs)
        ran.append(prepared.merged)
        return prepared

    monkeypatch.setattr(merge, "prepare", prepare)
    return ran


# -- one GCM alone writes what it wrote before ----------------------------------------------

# gcm.conf as GCM writes it, for one of everything: a folder, a host, a snippet with a key and the
# `shortcutN`/`commandN` pair that is written for it, `[shortcuts]`, and a `[keys]` section that a
# person typed. Nothing in it needs an id made up.
ONE_OF_EVERYTHING = """\
[options]
font = Monospace 13
buffer-lines = 5000
version = 1

[window]
left-panel-width = 321
window-width = 900
window-height = 700
collapsed-folders = 0
collapsed-folder-ids = 5011f0

[folder 5011f0]
name = ops
parent =
position = 0

[host 1]
id = 7e57ed01
folder = 5011f0
group = ops
name = alpha
description = first
host = alpha.example.com
user = netops
pass = enc:secret
port = 22
type = ssh

[shortcuts]
copy = CTRL+ALT+C
shortcut1 = ALT+R
command1 = reboot\\nnow

[snippet 5e1ec7ed]
name = reboot
text = "reboot\\nnow"
key = ALT+R

[keys]
ctrl+shift+x = typed by hand
"""


def test_one_gcm_alone_writes_what_it_wrote_before(fixed_world: World) -> None:
    """The merge does not run for it, and what it writes is byte for byte what the save of
    `edca27f` wrote: a host, a folder, a snippet with its pair in `[shortcuts]`, and a `[keys]`
    section a person typed, and one line more: `merged-saves = <token>`, the last of `[options]`
    (#612). The encryption is a fixed one, so the bytes can be compared; a save of that GCM
    again keeps the file's token, and writes the same bytes."""
    world = fixed_world
    world.path.write_text(ONE_OF_EVERYTHING)
    gcm = world.gcm()
    gcm.start()
    with gcm.turn():
        wanted = what_the_old_save_wrote(world.app, world.path)

    assert gcm.save() is True

    written = world.raw().decode()
    [line] = [line for line in written.splitlines() if line.startswith(f"{merge.MARK} =")]
    token = line.removeprefix(f"{merge.MARK} = ")
    assert token
    assert merge.mark_of(world.config()) == token == gcm.globals["seen"].mark
    # The last line of `[options]`, before the blank line that ends the section.
    assert written.split("\n\n[window]\n")[0].splitlines()[-1] == line
    # Nothing else differs: the file with that line taken out is what was written before.
    assert written.replace(f"{line}\n", "", 1).encode() == wanted
    assert gcm.globals["seen"].raw == world.raw()
    assert gcm.globals["seen"].merging is False
    assert "typed by hand" in written

    first = world.raw()
    assert gcm.save() is True
    assert world.raw() == first


def test_the_merge_does_not_run_for_one_gcm_alone(
    fixed_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = fixed_world
    world.path.write_text(ONE_OF_EVERYTHING)
    ran = spy_on_merging(monkeypatch)
    gcm = world.gcm()
    gcm.start()
    gcm.add_host("beta")

    assert gcm.save() is True
    assert gcm.save() is True

    assert ran == [False, False]


def test_the_start_does_not_write_a_file_that_needs_nothing_made_up(
    fixed_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = fixed_world
    world.path.write_text(ONE_OF_EVERYTHING)
    before = world.raw()
    written = spy_on_writes(monkeypatch)
    gcm = world.gcm()

    gcm.start()

    assert gcm.globals["seen"].made_up is False
    assert gcm.globals["seen"].raw == before
    assert written == []
    assert world.raw() == before


def test_a_load_notes_the_file_it_read_and_what_a_save_would_write_of_it(
    fixed_world: World,
) -> None:
    world = fixed_world
    gcm = world.gcm()
    gcm.load()  # no file yet
    none_yet = gcm.globals["seen"]

    world.path.write_text(ONE_OF_EVERYTHING)
    gcm.load()
    seen = gcm.globals["seen"]

    assert none_yet.raw is None
    assert seen.raw == ONE_OF_EVERYTHING.encode()
    assert seen.ours0.records.hosts["7e57ed01"]["name"] == "alpha"
    assert seen.merging is False


# -- #668: what GCM does not know stays -----------------------------------------------------

UNKNOWN = """\
[options]
version = 1
future-option = from a newer GCM

[window]
future-window = 7

[shortcuts]
future-command = CTRL+F9

[folder 5011f0]
name = ops
parent =
position = 0
future-folder = kept

[folder 5011f1]
name = doomed
parent =
position = 1
future-folder = goes with the folder

[snippet 5e1ec7ed]
name = hello
text = "hi"
future-snippet = kept

[snippet 5e1ec7ee]
name = doomed
text = "bye"
future-snippet = goes with the snippet

[host 1]
id = 7e57ed01
folder = 5011f0
group = ops
name = alpha
host = alpha.example.com
user = netops
pass =
"""


def test_a_save_keeps_the_options_it_does_not_know_and_not_those_of_a_deleted_record(
    fixed_world: World,
) -> None:
    world = fixed_world
    world.path.write_text(UNKNOWN)
    gcm = world.gcm()
    gcm.start()
    with gcm.turn():
        app = world.app
        [doomed] = [f for f in app.folders.folders if app.folders.path_for(f) == "doomed"]
        app.folders.remove(doomed)
        app.snippets[:] = [snippet for snippet in app.snippets if snippet.name != "doomed"]

    assert gcm.save() is True

    config = world.config()
    assert config.get("options", "future-option") == "from a newer GCM"
    assert config.get("window", "future-window") == "7"
    assert config.get("shortcuts", "future-command") == "CTRL+F9"
    assert config.get("folder 5011f0", "future-folder") == "kept"
    assert config.get("snippet 5e1ec7ed", "future-snippet") == "kept"
    assert not config.has_section("folder 5011f1")
    assert not config.has_section("snippet 5e1ec7ee")
    assert "goes with" not in world.raw().decode()
    # A second save, which reads what the first wrote, changes nothing.
    first = world.raw()
    assert gcm.save() is True
    assert world.raw() == first


def test_a_line_a_save_leaves_out_on_purpose_does_not_come_back(fixed_world: World) -> None:
    """A command whose key a snippet has gets no line, and the old file still has it: the line is
    a command's, which GCM knows, and not one a newer GCM wrote."""
    world = fixed_world
    world.path.write_text(
        UNKNOWN.replace("name = hello\n", "name = hello\nkey = ALT+H\n").replace(
            "future-command = CTRL+F9", "future-command = CTRL+F9\ncopy = ALT+H"
        )
    )
    gcm = world.gcm()
    gcm.start()

    assert gcm.save() is True

    shortcuts = world.config()["shortcuts"]
    assert "copy" not in shortcuts
    assert shortcuts["future-command"] == "CTRL+F9"
    assert shortcuts["shortcut1"] == "ALT+H"
    first = world.raw()
    assert gcm.save() is True
    assert world.raw() == first


def test_a_line_edited_by_hand_while_gcm_runs_is_kept_unless_gcm_changed_that_setting(
    fixed_world: World,
) -> None:
    """What `docs/TERMINAL-USAGE.md` says of an edit of `[options]` and `[shortcuts]` made with GCM
    open: it used to be written over at the next save, and is now a change of another GCM's."""
    world = fixed_world
    world.path.write_text(ONE_OF_EVERYTHING)
    gcm = world.gcm()
    gcm.start()
    world.path.write_text(
        ONE_OF_EVERYTHING.replace("buffer-lines = 5000", "buffer-lines = 7777")
        .replace("font = Monospace 13", "font = Monospace 20")
        .replace("copy = CTRL+ALT+C", "copy = CTRL+ALT+X")
    )
    with gcm.turn():
        world.app.conf.FONT = "Monospace 9"  # a change of Preferences' own

    assert gcm.save() is True

    config = world.config()
    assert config["options"]["buffer-lines"] == "7777"
    assert config["shortcuts"]["copy"] == "CTRL+ALT+X"
    assert config["options"]["font"] == "Monospace 9"
    assert gcm.globals["seen"].merging is True


# -- the start: what a load made up is saved at once ----------------------------------------

NEEDS_IDS = """\
[options]
version = 1

[window]
left-panel-width = 333
window-width = -1
window-height = -1
collapsed-folders = 0,1
collapsed-folder-ids = 5011f0,5011f1

[folder 5011f0]
name = ops
parent =
position = 0

[folder 5011f1]
name = lab
parent =
position = 1

[host 1]
folder = 5011f0
group = ops
name = alpha
host = alpha.example.com
user = netops
pass =

[host 2]
folder = 5011f1
group = lab
name = beta
host = beta.example.com
user = netops
pass =
"""


def test_the_start_saves_the_ids_it_made_up_and_the_window_as_the_file_had_it(
    fixed_world: World,
) -> None:
    """A maximized window (-1), a panel width and two collapsed folders: the load runs before the
    tree is drawn, the window is maximized and the panel is set, so the widgets hold none of it."""
    world = fixed_world
    world.path.write_text(NEEDS_IDS)
    gcm = world.gcm()
    before = dict(world.config().items("window"))

    gcm.start()

    config = world.config()
    assert {option: config.get("window", option) for option in before} == before
    sections = [name for name in config.sections() if name.startswith("host ")]
    assert [config.get(name, "name") for name in sections] == ["alpha", "beta"]
    assert all(config.get(name, "id") for name in sections)
    assert gcm.globals["seen"].made_up is False
    assert gcm.globals["seen"].raw == world.raw()


def test_a_file_from_before_folder_ids_keeps_its_rows_and_no_ids_after_the_start(
    fixed_world: World,
) -> None:
    """Its collapsed folders are only rows, until the tree is drawn once: `collapsed-folder-ids`
    written empty would have the next start open every folder."""
    world = fixed_world
    world.path.write_text(
        "[options]\nversion = 1\n\n[window]\ncollapsed-folders = 1\nleft-panel-width = 250\n\n"
        "[host 1]\ngroup = ops\nname = alpha\nhost = a.example.com\nuser = u\npass =\n\n"
        "[host 2]\ngroup = lab\nname = beta\nhost = b.example.com\nuser = u\npass =\n"
    )
    gcm = world.gcm()

    gcm.start()

    config = world.config()
    assert "collapsed-folder-ids" not in config["window"]
    assert config["window"]["collapsed-folders"] == "1"
    assert config["window"]["left-panel-width"] == "250"
    assert [name for name in config.sections() if name.startswith("folder ")]

    second = world.gcm()
    second.start()

    # So the rows are what the second start opens its folders by.
    assert second.conf["COLLAPSED_FOLDER_IDS"] is None
    assert second.conf["COLLAPSED_FOLDERS"] == "1"
    assert "collapsed-folder-ids" not in world.config()["window"]


def test_a_file_changed_between_the_load_and_the_save_is_loaded_again_and_not_merged(
    fixed_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = fixed_world
    world.path.write_text(NEEDS_IDS)
    ran = spy_on_merging(monkeypatch)
    gcm = world.gcm()
    gcm.load()
    # Another GCM got there first: it gave the hosts ids, and added one.
    other = world.gcm()
    other.start()
    other.add_host("gamma", "ops")
    assert other.save() is True

    with gcm.turn():
        gcm.wmain.save_what_the_load_made_up(gcm.defaults)

    assert sorted(world.host_names()) == ["alpha", "beta", "gamma"]
    # The other's save at its start and its save after, and none of this one's: it found the
    # file changed, and loaded it again, which has nothing made up to save.
    assert ran == [False, False]
    assert gcm.globals["seen"].raw == world.raw()
    assert gcm.globals["seen"].made_up is False
    assert sorted(gcm.hosts()) == ["alpha", "beta", "gamma"]


def test_a_file_that_keeps_changing_is_tried_three_times_and_then_left(
    fixed_world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    world = fixed_world
    world.path.write_text(NEEDS_IDS)
    gcm = world.gcm()
    gcm.load()
    changes: list[int] = []

    def change_the_file() -> None:
        """What another GCM's save does, between this one's load and its save."""
        changes.append(len(changes))
        with world.path.open("a") as file:
            file.write(f"\n[keys]\nctrl+f{len(changes)} = changed\n")

    real_load, real_write = gcm.wmain.loadConfig, gcm.wmain.writeConfig
    loads: list[int] = []
    tries: list[bool] = []

    def load(defaults: dict[str, object] | None = None) -> None:
        loads.append(len(loads))
        real_load(defaults)
        change_the_file()

    def write(*args: Any, **kwargs: Any) -> bool:
        tries.append(real_write(*args, **kwargs))
        return tries[-1]

    monkeypatch.setattr(gcm.wmain, "loadConfig", load)
    monkeypatch.setattr(gcm.wmain, "writeConfig", write)
    change_the_file()
    with gcm.turn(), caplog.at_level(logging.WARNING, logger="gnome_connection_manager"):
        gcm.wmain.save_what_the_load_made_up(gcm.defaults)

    assert tries == [False, False, False]
    assert loads == [0, 1]  # a load again after the first and the second try, none after the third
    assert gcm.globals["seen"].made_up is True
    assert "changed 3 times" in caplog.text
    assert "\nid = " not in world.raw().decode()  # nothing of this GCM was written


def test_a_save_at_the_start_that_fails_is_logged_and_not_tried_again(
    fixed_world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    world = fixed_world
    world.path.write_text(NEEDS_IDS)
    before = world.raw()
    gcm = world.gcm()
    tries: list[int] = []

    def refuse(path: Path, config: configparser.RawConfigParser, mode: int) -> bytes:
        tries.append(1)
        raise OSError(errno.EACCES, "Permission denied")

    monkeypatch.setattr(configfile, "write", refuse)

    with caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
        gcm.start()

    assert tries == [1]
    assert "Could not save" in caplog.text
    assert world.raw() == before
    assert gcm.globals["seen"].made_up is True  # the next save is the plain one


def test_two_snippets_of_one_id_are_both_kept_and_the_start_saves_the_second_one_s_new_id(
    fixed_world: World,
) -> None:
    """#702: two sections whose names differ by a space read as one id. The second is given an
    id of its own, random as every id a load makes up, so the start saves it like any other (#612),
    and a GCM that starts after that finds the same two."""
    world = fixed_world
    world.path.write_text(
        "[snippet a]\nname = one\ntext = ls\n\n[snippet a ]\nname = two\ntext = who\n"
    )
    gcm = world.gcm()

    gcm.start()

    ids = [snippet.id for snippet in gcm.globals["snippets"]]
    assert [(s.name, s.text) for s in gcm.globals["snippets"]] == [("one", "ls"), ("two", "who")]
    assert ids[0] == "a" and ids[1] != "a"
    assert gcm.globals["seen"].made_up is False  # the start made the save that is the file now
    sections = [name for name in world.config().sections() if name.startswith("snippet ")]
    assert sections == [f"snippet {snippet_id}" for snippet_id in ids]
    other = world.gcm()
    other.start()
    assert [snippet.id for snippet in other.globals["snippets"]] == ids
    assert other.globals["seen"].made_up is False


# -- two GCMs in a process: each is changed and saved in turn ------------------------------


def seeded(world: World) -> None:
    """A gcm.conf of two hosts, as a first GCM saved it."""
    first = world.gcm()
    first.start()
    first.add_host("alpha")
    first.add_host("beta")
    assert first.save() is True


@pytest.mark.parametrize("first_saves", [True, False], ids=["the first saves first", "the second"])
def test_a_host_added_in_each_gcm_is_in_the_file_once_both_have_saved(
    fixed_world: World, first_saves: bool
) -> None:
    world = fixed_world
    seeded(world)
    one, two = world.gcm(), world.gcm()
    one.start()
    two.start()
    one.add_host("from-one")
    two.add_host("from-two")

    for gcm in (one, two) if first_saves else (two, one):
        assert gcm.save() is True

    assert sorted(world.host_names()) == ["alpha", "beta", "from-one", "from-two"]
    # Each saves once more, with nothing changed since: neither undoes what the other kept.
    for gcm in (one, two):
        assert gcm.save() is True
        assert sorted(world.host_names()) == ["alpha", "beta", "from-one", "from-two"]
    config = world.config()
    ids = [config.get(name, "id") for name in config.sections() if name.startswith("host ")]
    assert len(ids) == len(set(ids)) == 4


def test_a_change_to_a_host_in_each_gcm_is_kept_and_the_same_field_is_the_later_saves(
    fixed_world: World,
) -> None:
    world = fixed_world
    seeded(world)
    one, two = world.gcm(), world.gcm()
    one.start()
    two.start()
    one.hosts()["alpha"].host = "one.example.com"
    one.hosts()["alpha"].user = "from-one"
    two.hosts()["alpha"].host = "two.example.com"
    two.hosts()["alpha"].port = "2222"

    assert one.save() is True
    assert two.save() is True

    config = world.config()
    [alpha] = [
        name
        for name in config.sections()
        if name.startswith("host ") and config.get(name, "name") == "alpha"
    ]
    assert config.get(alpha, "host") == "two.example.com"  # the later save's
    assert config.get(alpha, "user") == "from-one"
    assert config.get(alpha, "port") == "2222"


def test_a_host_deleted_in_one_gcm_and_edited_in_the_other_stays_as_edited(
    fixed_world: World,
) -> None:
    world = fixed_world
    seeded(world)
    one, two = world.gcm(), world.gcm()
    one.start()
    two.start()
    one.delete_host("alpha")
    two.hosts()["alpha"].description = "edited in two"

    assert one.save() is True
    assert world.host_names() == ["beta"]
    assert two.save() is True

    assert sorted(world.host_names()) == ["alpha", "beta"]
    assert "edited in two" in world.raw().decode()


def test_a_host_deleted_in_one_gcm_stays_deleted_where_the_other_saves_it_unchanged(
    fixed_world: World,
) -> None:
    """Two GCMs that merge, as before the mark: the one that saves second has the file of the
    first by its mark, so a host the first deleted is not one an older GCM dropped."""
    world = fixed_world
    seeded(world)
    one, two = world.gcm(), world.gcm()
    one.start()
    two.start()
    one.delete_host("alpha")
    assert one.save() is True
    two.add_host("from-two")

    assert two.save() is True

    assert sorted(world.host_names()) == ["beta", "from-two"]
    assert two.save() is True
    assert sorted(world.host_names()) == ["beta", "from-two"]


def test_two_loads_of_a_file_without_ids_leave_each_host_once(fixed_world: World) -> None:
    world = fixed_world
    world.path.write_text(NEEDS_IDS)
    one, two = world.gcm(), world.gcm()
    one.load()
    two.load()
    with one.turn():
        one.wmain.save_what_the_load_made_up(one.defaults)
    with two.turn():
        two.wmain.save_what_the_load_made_up(two.defaults)

    assert sorted(world.host_names()) == ["alpha", "beta"]
    one.add_host("from-one")
    two.add_host("from-two")
    assert one.save() is True
    assert two.save() is True
    assert sorted(world.host_names()) == ["alpha", "beta", "from-one", "from-two"]
    config = world.config()
    ids = [config.get(name, "id") for name in config.sections() if name.startswith("host ")]
    assert len(ids) == len(set(ids)) == 4


def test_two_gcms_that_save_in_turn_leave_one_salt_in_the_file(world: World) -> None:
    """With the real encryption, which each GCM salts of its own, as each process does: a save
    encrypts every password anew, so the file never gathers one salt per GCM that saved."""
    seeded(world)
    one, two = world.gcm(), world.gcm()
    one.start()
    two.start()
    one.add_host("from-one", password="one's")
    two.add_host("from-two", password="two's")

    assert one.save() is True
    assert world.salts() == {one.salt}
    assert two.save() is True

    assert world.salts() == {two.salt}
    third = world.gcm()
    third.load()
    assert {name: host.password for name, host in third.hosts().items()} == {
        "alpha": "secret",
        "beta": "secret",
        "from-one": "one's",
        "from-two": "two's",
    }


# -- an older GCM beside a new one ----------------------------------------------------------
#
# An older GCM writes its whole list as it closes, and in `[options]` only the names it knows, so
# it leaves out the mark a new GCM's plain save writes (#612). `OldGcm` does that, and the hosts
# and options it is given as unknown are not in what it writes.

# What a test looks at of a host: what `new_host` sets, and the colour of its tabs.
FIELDS = ("description", "host", "user", "password", "tab_color")


def as_held(gcm: Gcm) -> dict[str, dict[str, str]]:
    """Each host this GCM holds, by name, as `FIELDS`."""
    return {
        name: {field: getattr(host, field) for field in FIELDS}
        for name, host in gcm.hosts().items()
    }


def in_the_file(world: World) -> dict[str, dict[str, str]]:
    """Each host the file holds now, as a GCM that loaded it would hold it."""
    reader = world.gcm()
    reader.load()
    return as_held(reader)


@pytest.fixture(params=["fixed crypto", "real crypto"])
def either_world(request: pytest.FixtureRequest) -> World:
    """`fixed_world` and `world`: where no bytes are compared, the real encryption, which gives
    each GCM a salt of its own, shows that a password written by another GCM is read back."""
    chosen = request.getfixturevalue("fixed_world" if request.param == "fixed crypto" else "world")
    assert isinstance(chosen, World)
    return chosen


def test_a_save_after_an_older_gcm_has_closed_puts_back_what_the_older_one_dropped(
    either_world: World,
) -> None:
    """The case that showed the first design wrong: this GCM adds a host and edits another and
    saves, the older one closes with its whole list, which has neither, and this GCM closes. The
    window showed both all along, and `main`'s save writes both, as its list is whole."""
    world = either_world
    seeded(world)
    new, old = world.gcm(), world.old_gcm()
    new.start()
    old.start()
    new.add_host("fresh", password="pw-fresh")
    new.hosts()["alpha"].description = "edited in the new one"
    assert new.save() is True

    assert old.save() is True
    assert world.host_names() == ["alpha", "beta"]
    assert merge.mark_of(world.config()) is None  # it dropped the mark with the rest

    assert new.save() is True

    assert world.host_names() == ["alpha", "beta", "fresh"]
    assert in_the_file(world) == as_held(new)
    assert in_the_file(world)["fresh"]["password"] == "pw-fresh"
    assert in_the_file(world)["alpha"]["description"] == "edited in the new one"
    # Closing again, with nothing changed, does not undo what that save put back.
    assert new.save() is True
    assert in_the_file(world) == as_held(new)


def test_the_first_save_after_an_older_gcm_has_closed_keeps_what_this_gcm_added_and_edited(
    fixed_world: World,
) -> None:
    """The other order: the older GCM closed before this one had saved at all."""
    world = fixed_world
    seeded(world)
    new, old = world.gcm(), world.old_gcm()
    new.start()
    old.start()
    new.add_host("fresh", password="pw-fresh")
    new.hosts()["alpha"].description = "edited in the new one"

    assert old.save() is True
    assert new.save() is True

    assert world.host_names() == ["alpha", "beta", "fresh"]
    assert in_the_file(world) == as_held(new)
    assert new.save() is True
    assert in_the_file(world) == as_held(new)


def test_where_the_older_gcm_saves_last_its_list_is_the_file_as_it_always_was(
    fixed_world: World,
) -> None:
    """Nothing can be done for what this GCM changed once the older one has the last word, so
    the guide says to close the older GCM first."""
    world = fixed_world
    seeded(world)
    new, old = world.gcm(), world.old_gcm()
    new.start()
    old.start()
    new.add_host("fresh")
    new.hosts()["alpha"].description = "edited in the new one"
    assert new.save() is True

    assert old.save() is True

    assert world.host_names() == ["alpha", "beta"]
    assert in_the_file(world)["alpha"]["description"] == "alpha description"
    assert merge.mark_of(world.config()) is None


def test_what_an_older_gcm_added_and_changed_stays_beside_what_this_gcm_added_and_changed(
    fixed_world: World,
) -> None:
    world = fixed_world
    seeded(world)
    new, old = world.gcm(), world.old_gcm()
    new.start()
    old.start()
    old.add_host("from-old", password="old's")
    old.hosts()["beta"].description = "edited in the old one"
    old.hosts()["alpha"].user = "old-user"
    new.add_host("from-new", password="new's")
    new.hosts()["alpha"].description = "edited in the new one"
    new.hosts()["alpha"].user = "new-user"

    assert old.save() is True
    assert new.save() is True

    assert sorted(world.host_names()) == ["alpha", "beta", "from-new", "from-old"]
    found = in_the_file(world)
    assert found["from-old"]["password"] == "old's"
    assert found["beta"]["description"] == "edited in the old one"
    assert found["from-new"]["password"] == "new's"
    assert found["alpha"]["description"] == "edited in the new one"
    # A field both changed is the later save's, which is this GCM's, as `main`'s whole list is.
    assert found["alpha"]["user"] == "new-user"
    assert new.save() is True
    assert in_the_file(world) == found


@pytest.mark.parametrize(
    "at_the_load", [False, True], ids=["set since the load", "set at the load"]
)
def test_a_setting_and_a_tab_colour_the_older_gcm_does_not_know_stay(
    fixed_world: World, at_the_load: bool
) -> None:
    """The older GCM neither reads nor writes them, so its list has neither: not an option
    deleted, for this GCM knows both and holds both. (`[options]`'s table is the same in 2.3.0 as
    it is today, so the setting stands for one that a later GCM adds, as `tab-color` is a host's.)
    """
    world = fixed_world
    seeded(world)
    if at_the_load:
        setter = world.gcm()
        setter.start()
        setter.conf["BUFFER_LINES"] = 4000
        setter.hosts()["alpha"].tab_color = "#ff0000"
        assert setter.save() is True
    new, old = world.gcm(), world.old_gcm("tab-color", "buffer-lines")
    new.start()
    old.start()
    new.add_host("fresh")
    if not at_the_load:
        new.conf["BUFFER_LINES"] = 4000
        new.hosts()["alpha"].tab_color = "#ff0000"
        assert new.save() is True

    assert old.save() is True
    assert not world.config().has_option("options", "buffer-lines")
    assert in_the_file(world)["alpha"]["tab_color"] == ""
    assert new.save() is True

    assert world.config().get("options", "buffer-lines") == "4000"
    assert in_the_file(world)["alpha"]["tab_color"] == "#ff0000"
    assert in_the_file(world) == as_held(new)


@pytest.mark.parametrize("coloured", [False, True], ids=["as it was", "without its tab colour"])
def test_a_host_deleted_in_this_gcm_stays_deleted_where_the_older_one_writes_it_as_it_was(
    fixed_world: World, coloured: bool
) -> None:
    """The older GCM's host has no `tab-color` where it does not know one, and that is no edit of
    the host that this GCM deleted: the host stays deleted."""
    world = fixed_world
    seeded(world)
    if coloured:
        setter = world.gcm()
        setter.start()
        setter.hosts()["beta"].tab_color = "#00ff00"
        assert setter.save() is True
    new, old = world.gcm(), world.old_gcm("tab-color")
    new.start()
    old.start()
    new.delete_host("beta")
    assert new.save() is True
    assert world.host_names() == ["alpha"]

    assert old.save() is True
    assert world.host_names() == ["alpha", "beta"]
    assert new.save() is True

    assert world.host_names() == ["alpha"]
    assert new.save() is True
    assert world.host_names() == ["alpha"]


def test_a_host_deleted_in_this_gcm_and_edited_in_the_older_one_stays_as_edited(
    fixed_world: World,
) -> None:
    world = fixed_world
    seeded(world)
    new, old = world.gcm(), world.old_gcm()
    new.start()
    old.start()
    new.delete_host("beta")
    old.hosts()["beta"].description = "edited in the old one"
    assert new.save() is True
    assert old.save() is True

    assert new.save() is True

    assert world.host_names() == ["alpha", "beta"]
    assert in_the_file(world)["beta"]["description"] == "edited in the old one"
    assert new.save() is True
    assert world.host_names() == ["alpha", "beta"]


def test_a_host_deleted_in_the_older_gcm_is_back_after_this_gcms_save_as_on_main(
    fixed_world: World,
) -> None:
    """`main`'s save writes this GCM's whole list, and the host is in it: what an older GCM
    deleted cannot be told from what it left out."""
    world = fixed_world
    seeded(world)
    new, old = world.gcm(), world.old_gcm()
    new.start()
    old.start()
    old.delete_host("beta")
    assert old.save() is True
    assert world.host_names() == ["alpha"]

    assert new.save() is True

    assert world.host_names() == ["alpha", "beta"]


def test_a_gcm_that_started_after_the_older_one_closed_does_not_hide_what_it_dropped_from_the_first(
    fixed_world: World,
) -> None:
    """A third GCM loads the file the older one left, which has no mark, and its save writes one
    of its own. The first GCM, which saved before the older one closed, must see that this is not
    the file it last wrote, or it takes its own host, which the older one dropped, for one the
    third deleted. A mark that was `True` for every GCM would hide it."""
    world = fixed_world
    seeded(world)
    first, old = world.gcm(), world.old_gcm()
    first.start()
    old.start()
    first.add_host("x")
    assert first.save() is True
    first_mark = merge.mark_of(world.config())
    assert old.save() is True
    third = world.gcm()
    third.start()
    third.add_host("y")
    assert third.save() is True
    third_mark = merge.mark_of(world.config())
    assert third_mark not in (None, first_mark)

    assert first.save() is True

    assert sorted(world.host_names()) == ["alpha", "beta", "x", "y"]
    assert in_the_file(world) == as_held(first) | {"y": as_held(third)["y"]}
    # The file still holds the third's mark, so that its own next save merges as it did.
    assert merge.mark_of(world.config()) == third_mark
    assert third.save() is True
    assert first.save() is True
    assert sorted(world.host_names()) == ["alpha", "beta", "x", "y"]


@pytest.mark.parametrize(
    "order",
    [
        ("one", "two", "old"),
        ("one", "old", "two"),
        ("two", "one", "old"),
        ("two", "old", "one"),
        ("old", "one", "two"),
        ("old", "two", "one"),
    ],
    ids="-".join,
)
def test_a_host_added_in_each_of_two_new_gcms_and_an_older_one_is_in_the_file_once_each(
    fixed_world: World, order: tuple[str, ...]
) -> None:
    """Each of the three adds a host and saves once, in each order of the three, as each closes;
    the two new ones then save again. The file holds the five hosts, each once, and a save of
    either new one after that changes none: an older GCM that closed in between has dropped what
    the others saved, and a new one's save puts back what it holds, and keeps the rest."""
    world = fixed_world
    seeded(world)
    gcms: dict[str, Gcm] = {"one": world.gcm(), "two": world.gcm(), "old": world.old_gcm()}
    for name, gcm in gcms.items():
        gcm.start()
        gcm.add_host(f"from-{name}")

    for name in order:
        assert gcms[name].save() is True
    for name in ("one", "two"):
        assert gcms[name].save() is True

    names = world.host_names()
    assert sorted(names) == ["alpha", "beta", "from-old", "from-one", "from-two"]
    config = world.config()
    ids = [config.get(name, "id") for name in config.sections() if name.startswith("host ")]
    assert len(set(ids)) == len(ids)
    for name in ("one", "two"):
        assert gcms[name].save() is True
        assert world.host_names() == names


def test_two_new_gcms_that_loaded_a_file_with_no_mark_follow_each_other_from_the_first_save(
    fixed_world: World,
) -> None:
    """A file an older GCM wrote has no mark, so the first save of either new GCM writes one that
    the other did not read, and the other takes it for an older GCM's: it puts back what it holds,
    a host the first deleted among it, as `main`'s whole list does. That is the one time: from
    then on each reads the mark the other's save left, and a deletion holds."""
    world = fixed_world
    seeded(world)
    old = world.old_gcm()
    old.start()
    assert old.save() is True
    assert merge.mark_of(world.config()) is None
    one, two = world.gcm(), world.gcm()
    one.start()
    two.start()
    one.delete_host("beta")
    assert one.save() is True
    two.add_host("x")

    assert two.save() is True

    assert sorted(world.host_names()) == ["alpha", "beta", "x"]
    one.delete_host("alpha")
    assert one.save() is True
    two.hosts()["x"].description = "edited in two"
    assert two.save() is True
    assert sorted(world.host_names()) == ["beta", "x"]


def test_an_older_gcms_file_is_merged_from_the_load_after_a_save_that_merged_too(
    fixed_world: World,
) -> None:
    """A save that merged is not a new load: what was changed here before it still counts as
    changed here when an older GCM closes after it, and this GCM saves again."""
    world = fixed_world
    seeded(world)
    one, two, old = world.gcm(), world.gcm(), world.old_gcm()
    one.start()
    two.start()
    old.start()
    one.add_host("from-one")
    assert one.save() is True
    two.hosts()["alpha"].description = "edited in two"
    assert two.save() is True  # it merges: the file is not the one it loaded
    assert "from-one" in world.host_names()

    assert old.save() is True
    assert two.save() is True

    assert in_the_file(world)["alpha"]["description"] == "edited in two"
    assert one.save() is True  # the host the older GCM dropped is the first GCM's to put back
    assert sorted(world.host_names()) == ["alpha", "beta", "from-one"]
    assert in_the_file(world)["alpha"]["description"] == "edited in two"


def without_its_password_line(world: World, name: str) -> None:
    """What a hand edit does: the host's section loses `pass`, and GCM cannot read the host."""
    config = world.config()
    [section] = [
        s for s in config.sections() if s.startswith("host ") and config.get(s, "name") == name
    ]
    config.remove_option(section, "pass")
    world.path.write_bytes(render(config))


def test_a_host_section_gcm_cannot_read_is_not_written_beside_the_host_this_gcm_holds(
    fixed_world: World,
) -> None:
    """Where an older GCM has written, this GCM writes each host it holds whole, from its own
    list: the section it cannot read would be that host twice."""
    world = fixed_world
    seeded(world)
    new, old = world.gcm(), world.old_gcm()
    new.start()
    old.start()
    assert old.save() is True
    without_its_password_line(world, "beta")

    assert new.save() is True

    assert world.host_names() == ["alpha", "beta"]
    assert in_the_file(world)["beta"]["password"] == "secret"
    assert new.globals["unread_hosts"] == []
    assert new.save() is True
    assert world.host_names() == ["alpha", "beta"]


def test_a_save_that_starts_a_file_without_the_mark_writes_one_and_a_later_gcm_keeps_it(
    fixed_world: World,
) -> None:
    world = fixed_world
    world.path.write_text(ONE_OF_EVERYTHING)
    assert merge.mark_of(world.config()) is None
    first = world.gcm()
    first.start()
    assert merge.mark_of(world.config()) is None  # a start that made up nothing writes nothing
    first.add_host("beta")

    assert first.save() is True

    token = merge.mark_of(world.config())
    assert token
    second = world.gcm()
    second.start()
    second.add_host("gamma")
    assert second.save() is True
    assert merge.mark_of(world.config()) == token


def test_a_save_that_merges_writes_no_mark_of_its_own(fixed_world: World) -> None:
    """The file's is kept, and where an older GCM has left none, none is put in: the GCM that
    saves cannot know what of another's the older one dropped, and that one puts it back itself
    only while the mark is not there."""
    world = fixed_world
    seeded(world)
    token = merge.mark_of(world.config())
    assert token
    one, two = world.gcm(), world.gcm()
    one.start()
    two.start()
    one.add_host("from-one")
    two.add_host("from-two")
    assert one.save() is True
    assert two.save() is True
    assert merge.mark_of(world.config()) == token
    old = world.old_gcm()
    old.start()
    assert old.save() is True
    assert merge.mark_of(world.config()) is None

    assert two.save() is True

    assert merge.mark_of(world.config()) is None
    assert sorted(world.host_names()) == ["alpha", "beta", "from-one", "from-two"]


# -- the lock -------------------------------------------------------------------------------


@FLOCK
def test_a_save_goes_on_after_the_wait_where_another_open_file_description_holds_the_lock(
    fixed_world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    import fcntl

    world = fixed_world
    real_locked = configfile.locked
    monkeypatch.setattr(configfile, "locked", lambda folder: real_locked(folder, wait=0.05))
    seeded(world)
    gcm = world.gcm()
    gcm.start()
    gcm.add_host("late")
    other = os.open(world.folder, os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
    try:
        with caplog.at_level(logging.WARNING, logger="gnome_connection_manager"):
            assert gcm.save() is True
    finally:
        os.close(other)

    assert "late" in world.host_names()
    [warning] = [r for r in caplog.records if "without a lock" in r.getMessage()]
    assert warning.levelno == logging.WARNING


@FLOCK
def test_a_save_holds_the_lock_while_it_reads_merges_and_writes(
    fixed_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Asked from another open file description at each step: the read, the merge and the write."""
    import fcntl

    world = fixed_world
    seeded(world)
    gcm = world.gcm()
    gcm.start()
    gcm.add_host("late")
    free: dict[str, bool] = {}

    def lock_is_free() -> bool:
        handle = os.open(world.folder, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return False
        finally:
            os.close(handle)
        return True

    real_current, real_prepare, real_write = (
        world.app.current_config,
        merge.prepare,
        configfile.write,
    )

    def current() -> Any:
        free["read"] = lock_is_free()
        return real_current()

    def prepare(*args: Any, **kwargs: Any) -> Any:
        free["merge"] = lock_is_free()
        return real_prepare(*args, **kwargs)

    def write(*args: Any, **kwargs: Any) -> bytes:
        free["write"] = lock_is_free()
        return real_write(*args, **kwargs)

    monkeypatch.setattr(world.app, "current_config", current)
    monkeypatch.setattr(merge, "prepare", prepare)
    monkeypatch.setattr(configfile, "write", write)

    assert gcm.save() is True

    assert free == {"read": False, "merge": False, "write": False}
    assert lock_is_free()


def test_a_save_where_the_lock_cannot_be_had_merges_all_the_same(
    fixed_world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    world = fixed_world
    seeded(world)
    one, two = world.gcm(), world.gcm()
    one.start()
    two.start()
    one.add_host("from-one")
    two.add_host("from-two")

    @contextlib.contextmanager
    def no_lock(folder: Path) -> Iterator[bool]:
        yield False

    monkeypatch.setattr(configfile, "locked", no_lock)
    assert one.save() is True
    assert two.save() is True

    assert sorted(world.host_names()) == ["alpha", "beta", "from-one", "from-two"]


# -- a save that fails, and a file that is not there to merge with ------------------------


def test_a_save_that_fails_changes_neither_the_file_nor_what_this_gcm_took_it_for(
    fixed_world: World, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    world = fixed_world
    seeded(world)
    one, two = world.gcm(), world.gcm()
    one.start()
    two.start()
    one.add_host("from-one")
    assert one.save() is True
    two.add_host("from-two")
    before = world.raw()
    seen_before = two.globals["seen"]
    held_before = (two.globals["unread_options"], two.globals["unread_hosts"])
    full = OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))
    real_write = configfile.write

    def refuse(path: Path, config: configparser.RawConfigParser, mode: int) -> bytes:
        raise full

    monkeypatch.setattr(configfile, "write", refuse)
    with two.turn(), caplog.at_level(logging.ERROR, logger="gnome_connection_manager"):
        failure = world.app.try_save(two.wmain)

    assert failure == f"{world.app.CONFIG_FILE}\n{full}"
    assert f"Could not save {world.app.CONFIG_FILE}: {full}" in caplog.text
    assert world.raw() == before
    assert sorted(entry.name for entry in world.folder.iterdir()) == ["gcm.conf"]
    assert two.globals["seen"] is seen_before
    assert (two.globals["unread_options"], two.globals["unread_hosts"]) == held_before

    # What it holds goes into the next save that works, with the other's host kept.
    monkeypatch.setattr(configfile, "write", real_write)
    assert two.save() is True
    assert sorted(world.host_names()) == ["alpha", "beta", "from-one", "from-two"]


def test_a_file_that_cannot_be_read_is_set_aside_and_everything_is_written(
    fixed_world: World,
) -> None:
    world = fixed_world
    seeded(world)
    one = world.gcm()
    one.start()
    one.add_host("late")
    world.path.write_text("[host 1]\nname = web\nstray\n")

    assert one.save() is True

    [aside] = world.folder.glob("gcm.conf.unreadable-*")
    assert aside.read_text().endswith("stray\n")
    assert sorted(world.host_names()) == ["alpha", "beta", "late"]


@pytest.mark.parametrize("text", ["", "\n \n"], ids=["empty", "blank"])
def test_an_empty_file_is_never_taken_for_every_host_deleted(fixed_world: World, text: str) -> None:
    world = fixed_world
    seeded(world)
    one = world.gcm()
    one.start()
    one.add_host("late")
    world.path.write_text(text)

    assert one.save() is True

    assert sorted(world.host_names()) == ["alpha", "beta", "late"]


def test_a_file_that_is_gone_is_written_whole(fixed_world: World) -> None:
    world = fixed_world
    seeded(world)
    one = world.gcm()
    one.start()
    world.path.unlink()

    assert one.save() is True

    assert sorted(world.host_names()) == ["alpha", "beta"]


def test_the_shortcut_commands_are_the_table_a_load_reads(app_module: Any) -> None:
    names = [command for command, _name, _key in app_module.shortcut_commands()]

    assert names[: len(app_module.SHORTCUT_DEFAULTS)] == [
        command for command, *_rest in app_module.SHORTCUT_DEFAULTS
    ]
    assert names[-9:] == [f"console_{number}" for number in range(1, 10)]


def test_a_try_at_the_start_says_so_where_the_file_changed(app_module: Any) -> None:
    """`writeConfig` says False where it wrote nothing, and `try_save` turns that into a text of
    its own, which no failure's can be: a failure's is the file's name and a reason."""
    calls: list[tuple[Any, bool]] = []
    outcome: list[bool | None] = [False]

    def writes(window: Any = None, *, unchanged_only: bool = False) -> bool | None:
        calls.append((window, unchanged_only))
        return outcome[0]

    controller = types.SimpleNamespace(writeConfig=writes)

    assert app_module.try_save(controller, at_start=True) == app_module.CHANGED_SINCE_LOAD
    outcome[0] = True
    assert app_module.try_save(controller, at_start=True) is None

    assert [unchanged for _window, unchanged in calls] == [True, True]
    assert all(isinstance(window, store.WindowState) for window, _unchanged in calls)


# -- two real GCMs, in processes of their own -----------------------------------------------

# Each process is a GCM, started on the suite's display with the one HOME. It tells the test the
# window is up and its file loaded, by a file; adds a host through the host dialog when the test
# says so, and tells it so; closes when told. The test only ever waits for such a file.
_SCRIPT = r"""
import json, os, sys
from pathlib import Path
home, name, folder = sys.argv[1:4]
signals = Path(folder)
os.environ["HOME"] = home
os.environ.pop("XDG_CONFIG_HOME", None)
sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import GLib, Gtk
from gnome_connection_manager import app

assert app.CONFIG_DIR.startswith(home), app.CONFIG_DIR
app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
application = app.GcmApplication()
facts = {"name": name}
steps = {"loaded": False, "added": False}

def buttons(widget):
    found = [widget] if isinstance(widget, Gtk.Button) else []
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            found += buttons(child)
    return found

def hosts():
    return sorted(host.name for each in app.groups.values() for host in each)

def poll():
    wmain = getattr(app, "wMain", None)
    if wmain is None or app.seen is None:
        return True
    if not steps["loaded"]:
        steps["loaded"] = True
        facts["loaded"] = hosts()
        (signals / f"{name}.loaded").write_text("x")
    elif not steps["added"] and (signals / f"{name}.add").exists():
        steps["added"] = True
        dialog = app.Whost()
        dialog.init("Work")
        dialog.txtName.set_text(name)
        dialog.txtHost.set_text(f"{name}.example.com")
        [ok] = [b for b in buttons(dialog.get_widget("wHost")) if b.get_label() == "OK"]
        ok.clicked()
        facts["after adding"] = hosts()
        (signals / f"{name}.added").write_text("x")
    elif steps["added"] and (signals / f"{name}.quit").exists():
        wmain.wMain.close()
        return False
    return True

GLib.timeout_add(50, poll)
GLib.timeout_add_seconds(90, lambda: os._exit(7))
facts["status"] = application.run(["gcm"])
print(json.dumps(facts))
"""


@pytest.mark.skipif(not os.environ.get("DISPLAY"), reason="needs a display for real windows")
@pytest.mark.skipif(sys.platform == "win32", reason="GCM's flock and its GTK are POSIX behaviour")
def test_two_real_gcms_in_processes_of_their_own_both_keep_their_hosts_against_real_gtk(
    tmp_path: Path,
) -> None:
    """The second starts once the first has loaded, so that its list lacks what the first adds.
    Each adds a host through the dialog's OK, which saves, and the file holds both before either
    closes, and after both have."""
    pytest.importorskip("gi", reason="PyGObject not available")
    home = tmp_path / "home"
    home.mkdir()
    signals = tmp_path / "signals"
    signals.mkdir()

    def start(name: str) -> subprocess.Popen[str]:
        return subprocess.Popen(
            [sys.executable, "-c", _SCRIPT, str(home), name, str(signals)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=REPO,
            env={**os.environ, "LC_ALL": "C.UTF-8"},
        )

    def wait_for(signal: str, process: subprocess.Popen[str]) -> None:
        """A state, never a time: the file the process writes once it is there, or its end."""
        deadline = time.monotonic() + 80
        while not (signals / signal).exists():
            assert process.poll() is None, process.communicate()
            assert time.monotonic() < deadline, f"{signal} never appeared"
            time.sleep(0.02)

    def host_names() -> list[str]:
        config = configfile.load(home / ".config" / "gcm" / "gcm.conf").config
        return sorted(
            config.get(name, "name") for name in config.sections() if name.startswith("host ")
        )

    processes: list[subprocess.Popen[str]] = []
    try:
        first = start("first")
        processes.append(first)
        wait_for("first.loaded", first)
        second = start("second")
        processes.append(second)
        wait_for("second.loaded", second)

        (signals / "first.add").write_text("x")
        wait_for("first.added", first)
        assert host_names() == ["first"]
        (signals / "second.add").write_text("x")
        wait_for("second.added", second)
        assert host_names() == ["first", "second"]

        (signals / "first.quit").write_text("x")
        out_first, err_first = first.communicate(timeout=60)
        (signals / "second.quit").write_text("x")
        out_second, err_second = second.communicate(timeout=60)
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.communicate()

    for err in (err_first, err_second):
        assert "Traceback" not in err, err[-3000:]
    assert first.returncode == 0, err_first[-3000:]
    assert second.returncode == 0, err_second[-3000:]
    facts_first, facts_second = (
        json.loads(out.splitlines()[-1]) for out in (out_first, out_second)
    )
    assert facts_first["loaded"] == [] and facts_first["after adding"] == ["first"]
    # The second never shows the first's host: it is in the file, and on screen after a restart.
    assert facts_second["loaded"] == [] and facts_second["after adding"] == ["second"]
    assert host_names() == ["first", "second"]

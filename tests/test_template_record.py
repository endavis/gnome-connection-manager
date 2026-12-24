"""The record of GCM's differences from the template, held to the tree, and `doit template_record` (#633).

`.config/pyproject_template/differences.toml` names each file of pyproject-template that GCM
changed on purpose or has not taken, and why. `.config/pyproject_template/template-blobs.toml`
holds the git blob id of each of the template's files at the commit `settings.toml` records,
configured with GCM's values. `test_the_record_holds_to_the_tree` compares the tree with both,
with no network, and fails on a vendored file changed with no entry, an entry for a file that is
gone, and an entry for a file that no longer differs. The rest holds `tools/template_record.py`
to what that test needs of it: each way to be wrong is told as a kind of its own, GCM's own work
breaks nothing, and the task writes the same bytes each time.

The trees are built under `tmp_path`, and `run` is given a template of the test's own, so nothing
here reaches the network. `tools/pyproject_template/`, the template's own suite, is imported by
the tests that need it and put away after each: it puts its folder at the front of `sys.path`,
and its modules import each other by bare name, which no other test of the worker should see.
"""

from __future__ import annotations

import contextlib
import importlib
import inspect
import subprocess
import sys
import tomllib
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest
from doc_scan import load_sync_excludes
from doit.tools import title_with_actions

from tools import template_record
from tools.doit import gcm
from tools.template_record import Problem

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO = Path(__file__).resolve().parents[1]
VENDORED = REPO / "tools" / "pyproject_template"

COMMIT = "1" * 40
OTHER = "2" * 40
BLOBS = template_record.BLOBS.as_posix()

# -- the interpreter, as a test found it ---------------------------------------------------


def vendored_modules() -> set[str]:
    """The names in `sys.modules` of the modules that come from `tools/pyproject_template/`."""
    prefixes = (str(VENDORED), str(VENDORED.resolve()))
    names = set()
    for name, module in list(sys.modules.items()):
        origin = getattr(module, "__file__", None)
        if isinstance(origin, str) and origin.startswith(prefixes):
            names.add(name)
    return names


@contextlib.contextmanager
def interpreter_as_found() -> Iterator[None]:
    """Put `sys.path` and the vendored suite's modules back as they were, whatever the body imports.

    `tools/pyproject_template/` puts its own folder at the front of `sys.path`, and its modules
    import each other by bare name, so `three_way`, `utils`, `settings`, `cleanup` and
    `configure` stay in `sys.modules`, beside the `tools.pyproject_template` ones, for every later
    test of the xdist worker. Only the modules that suite adds go: taking out a standard-library
    module a test happened to import first, as `urllib.request` is with the `ssl` it brings, is
    not safe.
    """
    path = list(sys.path)
    before = vendored_modules()
    try:
        yield
    finally:
        for name in sorted(vendored_modules() - before, reverse=True):
            module = sys.modules.pop(name)
            parent, _, child = name.rpartition(".")
            if parent in sys.modules and getattr(sys.modules[parent], child, None) is module:
                delattr(sys.modules[parent], child)
        sys.path[:] = path


@pytest.fixture(autouse=True)
def _put_the_interpreter_back() -> Iterator[None]:
    with interpreter_as_found():
        yield


def test_a_test_that_imports_the_vendored_suite_leaves_the_interpreter_as_it_found_it() -> None:
    path = list(sys.path)
    assert not vendored_modules(), "an earlier test left the vendored suite imported"

    with interpreter_as_found():
        # As `run` imports it: the package, which brings the modules by their bare names, and
        # `three_way` of the package, which is another copy of the one by its bare name.
        importlib.import_module("tools.pyproject_template.three_way")
        # Not vacuous: the import did put them there, and the folder in front of sys.path.
        assert {
            "three_way",
            "utils",
            "tools.pyproject_template",
            "tools.pyproject_template.three_way",
        } <= vendored_modules()
        assert sys.path != path

    assert vendored_modules() == set()
    assert sys.path == path
    assert not hasattr(sys.modules["tools"], "pyproject_template")


# -- the tree the tests build ---------------------------------------------------------------

# What the template has, and what GCM holds of each file. `src/gnome_connection_manager/cli.py` is
# a file of the template's placeholder package, which GCM leaves out as `src/package_name/cli.py`.
TEMPLATE = {
    "same.txt": "unchanged\n",
    "own.txt": "the template's\n",
    "absent.txt": "not taken yet\n",
    "excluded.txt": "left out\n",
    "never.txt": "left out, and not here\n",
    "src/gnome_connection_manager/cli.py": "the placeholder package's cli\n",
}
HERE = {
    "same.txt": "unchanged\n",
    "own.txt": "GCM's own\n",
    "excluded.txt": "GCM's own, and left out\n",
    "only-here.txt": "a file only GCM has\n",
}
EXCLUDES = ["excluded.txt", "never.txt", "src/package_name/cli.py"]


def own_entry(*files: str) -> str:
    listed = ", ".join(f'"{name}"' for name in files)
    return f'\n[[own]]\nfiles = [{listed}]\ndiffers = "What differs."\nwhy = "A reason."\n'


def absent_entry(*files: str) -> str:
    listed = ", ".join(f'"{name}"' for name in files)
    return f'\n[[absent]]\nfiles = [{listed}]\nwhy = "A reason."\n'


RECORD = own_entry("own.txt") + absent_entry("absent.txt")


def put(root: Path, relative: str, content: str | bytes) -> None:
    """Write a file, byte for byte: `write_text` would turn `\\n` into `\\r\\n` on Windows."""
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content.encode() if isinstance(content, str) else content)


def omit(files: dict[str, str], *names: str) -> dict[str, str]:
    return {name: text for name, text in files.items() if name not in names}


def snapshot(folder: Path) -> dict[Path, bytes]:
    return {path: path.read_bytes() for path in folder.rglob("*") if path.is_file()}


@dataclass
class Tree:
    """A GCM tree, the template's ids, the record and the exclusions, as `problems` reads them."""

    here: dict[str, str] = field(default_factory=lambda: dict(HERE))
    record: str = RECORD
    excludes: list[str] = field(default_factory=lambda: list(EXCLUDES))
    recorded: str = COMMIT
    ids_commit: str = COMMIT

    def write(self, root: Path) -> list[str]:
        """Write it under `root`, and return the exclusions to give `problems`."""
        settings = f'[template]\ncommit = "{self.recorded}"\ncommit_date = "2026-01-01"\n'
        put(root, template_record.SETTINGS.as_posix(), settings)
        ids = {name: template_record.blob_id(text.encode()) for name, text in TEMPLATE.items()}
        put(root, BLOBS, template_record.render_ids(self.ids_commit, ids))
        put(root, template_record.RECORD.as_posix(), self.record)
        for name, text in self.here.items():
            put(root, name, text)
        return self.excludes


def check(tree: Tree, root: Path) -> dict[Problem, list[str]]:
    return template_record.problems(root, tree.write(root))


# -- the nine ways to be wrong, and what is not wrong ---------------------------------------

FAULTS: list[tuple[str, dict[str, Any], dict[Problem, list[str]]]] = [
    ("old-ids", {"recorded": OTHER}, {Problem.OLD_IDS: [BLOBS]}),
    (
        "twice-in-two-entries",
        {"record": RECORD + absent_entry("own.txt")},
        {Problem.TWICE: ["own.txt"]},
    ),
    (
        "twice-in-one-entry",
        {"record": own_entry("own.txt", "own.txt") + absent_entry("absent.txt")},
        {Problem.TWICE: ["own.txt"]},
    ),
    (
        "unknown",
        {"record": RECORD + own_entry("nothing.txt")},
        {Problem.UNKNOWN: ["nothing.txt"]},
    ),
    (
        "a-glob-is-no-path",
        {"record": RECORD + own_entry("*.txt")},
        {Problem.UNKNOWN: ["*.txt"]},
    ),
    (
        "excluded-and-in-an-entry",
        {"record": RECORD + own_entry("excluded.txt")},
        {Problem.EXCLUDED: ["excluded.txt"]},
    ),
    ("gone", {"here": omit(HERE, "own.txt")}, {Problem.GONE: ["own.txt"]}),
    (
        "same",
        {"here": {**HERE, "own.txt": TEMPLATE["own.txt"]}},
        {Problem.SAME: ["own.txt"]},
    ),
    (
        "present",
        {"here": {**HERE, "absent.txt": "taken since\n"}},
        {Problem.PRESENT: ["absent.txt"]},
    ),
    ("not-taken", {"record": own_entry("own.txt")}, {Problem.NOT_TAKEN: ["absent.txt"]}),
    ("no-entry", {"record": absent_entry("absent.txt")}, {Problem.NO_ENTRY: ["own.txt"]}),
    (
        "exclusion-removed-from-a-changed-file",
        {"excludes": ["never.txt", "src/package_name/cli.py"]},
        {Problem.NO_ENTRY: ["excluded.txt"]},
    ),
    (
        "exclusion-removed-from-a-file-not-taken",
        {"excludes": ["excluded.txt", "src/package_name/cli.py"]},
        {Problem.NOT_TAKEN: ["never.txt"]},
    ),
    (
        "exclusion-removed-from-the-placeholder-package",
        {"excludes": ["excluded.txt", "never.txt"]},
        {Problem.NOT_TAKEN: ["src/gnome_connection_manager/cli.py"]},
    ),
]


def test_a_tree_that_holds_has_no_problem(tmp_path: Path) -> None:
    assert check(Tree(), tmp_path) == {}


@pytest.mark.parametrize(
    ("changes", "expected"), [fault[1:] for fault in FAULTS], ids=[fault[0] for fault in FAULTS]
)
def test_each_way_to_be_wrong_is_told_as_its_own_kind_and_no_other(
    tmp_path: Path, changes: dict[str, Any], expected: dict[Problem, list[str]]
) -> None:
    assert check(replace(Tree(), **changes), tmp_path) == expected


def test_the_faults_cover_every_kind() -> None:
    assert {kind for _, _, expected in FAULTS for kind in expected} == set(Problem)


@pytest.mark.parametrize(
    "changes",
    [
        {"here": {**HERE, "own.txt": "GCM's own, edited again\n"}},
        {"here": {**HERE, "a-file-gcm-has-more-of.txt": "another\n"}},
        {"here": {**HERE, "same.txt": "unchanged\r\n"}},
        {"here": {**HERE, "excluded.txt": "edited again, and left out\n"}},
        {"here": {**HERE, "own.txt": "GCM's own\r\nwith other endings\r\n"}},
    ],
    ids=["an-own-file-edited-again", "a-file-only-gcm-has", "crlf-endings", "excluded", "own-crlf"],
)
def test_gcms_own_work_breaks_nothing(tmp_path: Path, changes: dict[str, Any]) -> None:
    assert check(replace(Tree(), **changes), tmp_path) == {}


def test_a_folder_in_a_files_place_counts_as_no_file(tmp_path: Path) -> None:
    tree = Tree(here=omit(HERE, "own.txt"))
    excludes = tree.write(tmp_path)
    (tmp_path / "own.txt").mkdir()
    (tmp_path / "absent.txt").mkdir()

    assert template_record.file_id(tmp_path / "own.txt") is None
    # Under [[own]] it is gone, and under [[absent]] it is still not there.
    assert template_record.problems(tmp_path, excludes) == {Problem.GONE: ["own.txt"]}


@pytest.mark.skipif(
    sys.platform == "win32", reason="creating a symlink needs a privilege on Windows"
)
def test_a_link_in_a_files_place_counts_as_no_file(tmp_path: Path) -> None:
    tree = Tree(here=omit(HERE, "own.txt"))
    excludes = tree.write(tmp_path)
    # The link points at a file with the template's text, so a link followed would be the same.
    put(tmp_path, "elsewhere.txt", TEMPLATE["own.txt"])
    (tmp_path / "own.txt").symlink_to(tmp_path / "elsewhere.txt")

    assert template_record.file_id(tmp_path / "own.txt") is None
    assert template_record.file_id(tmp_path / "elsewhere.txt") is not None
    assert template_record.problems(tmp_path, excludes) == {Problem.GONE: ["own.txt"]}


@pytest.mark.parametrize(
    ("path", "excludes", "expected"),
    [
        ("LICENSE", ["LICENSE"], True),
        ("README.md", ["LICENSE"], False),
        ("README.md", [], False),
        ("docs/usage/a.md", ["docs/usage/*"], True),
        ("docs/usage/deeper/a.md", ["docs/usage/*"], True),
        ("src/gnome_connection_manager/cli.py", ["src/package_name/cli.py"], True),
        ("src/gnome_connection_manager/core.py", ["src/package_name/cli.py"], False),
        ("src/gnome_connection_manager/cli.py", ["src/gnome_connection_manager/cli.py"], True),
        ("src/other/cli.py", ["src/package_name/cli.py"], False),
        ("src/gnome_connection_manager/__init__.py", ["src/package_name/*"], True),
    ],
)
def test_is_excluded_tries_the_path_and_the_templates_own_path(
    path: str, excludes: list[str], expected: bool
) -> None:
    assert template_record.is_excluded(path, excludes) is expected


# -- the ids ------------------------------------------------------------------------------


def test_blob_id_is_the_id_git_gives() -> None:
    assert template_record.blob_id(b"hello\n") == "ce013625030ba8dba906f756967f9e9ca394464a"


@pytest.mark.parametrize(
    "data",
    [b"", b"hello\n", b"no newline", b"a\nb\n", b"binary\0data", b"binary\r\nwith a NUL\0\r\n"],
    ids=["empty", "hello", "no-newline", "lines", "nul", "crlf-and-nul"],
)
def test_blob_id_is_what_git_hash_object_prints(data: bytes) -> None:
    printed = subprocess.run(
        ["git", "hash-object", "--stdin"], input=data, capture_output=True, check=True
    )

    assert template_record.blob_id(data) == printed.stdout.decode().strip()


def test_blob_id_folds_line_endings_of_text_and_not_of_binary_data() -> None:
    assert template_record.blob_id(b"a\r\nb\r\n") == template_record.blob_id(b"a\nb\n")
    assert template_record.blob_id(b"a\r\nb\r\n") == "422c2b7ab3b3c668038da977e4e93a5fc623169c"
    assert template_record.blob_id(b"a\r\nb\0") != template_record.blob_id(b"a\nb\0")


def test_render_ids_is_sorted_and_reads_back() -> None:
    ids = {
        "b/two.txt": "b" * 40,
        'a"quote.txt': "a" * 40,
        "é.txt": "c" * 40,
        "a/one.txt": "d" * 40,
    }
    text = template_record.render_ids(COMMIT, ids)

    assert text == template_record.render_ids(COMMIT, dict(reversed(list(ids.items()))))
    data = tomllib.loads(text)
    assert data["template"] == {"commit": COMMIT}
    assert data["blobs"] == ids
    assert list(data["blobs"]) == sorted(ids)
    assert text.endswith("\n")
    assert not text.endswith("\n\n")
    assert all(line == line.rstrip() for line in text.splitlines())
    assert "\r" not in text


def test_the_ids_read_back_as_written(tmp_path: Path) -> None:
    ids = {"a.txt": "a" * 40, "docs/b.md": "b" * 40}
    put(tmp_path, BLOBS, template_record.render_ids(COMMIT, ids))

    assert template_record.read_ids(tmp_path) == (COMMIT, ids)


@pytest.mark.parametrize(
    "text",
    [
        None,
        "",
        "[template]\ncommit = 'x'\n[blobs]\n'a' = '" + "a" * 40 + "'\n",
        f'[template]\ncommit = "{COMMIT}"\n',
        f'[template]\ncommit = "{COMMIT}"\n[blobs]\n"a" = "not an id"\n',
        f'[template]\ncommit = "{COMMIT}"\n[blobs]\n"a" = 7\n',
        "[template\n",
    ],
    ids=["no-file", "empty", "no-commit", "no-blobs", "a-bad-id", "a-number", "not-toml"],
)
def test_ids_that_cannot_be_read_are_a_value_error_that_says_what_to_run(
    tmp_path: Path, text: str | None
) -> None:
    if text is not None:
        put(tmp_path, BLOBS, text)

    with pytest.raises(ValueError, match="template-blobs.toml"):
        template_record.read_ids(tmp_path)


@pytest.mark.parametrize("text", ["", "[template]\n", '[template]\ncommit = "main"\n', "["])
def test_a_sync_record_that_names_no_commit_is_a_value_error(tmp_path: Path, text: str) -> None:
    put(tmp_path, template_record.SETTINGS.as_posix(), text)

    with pytest.raises(ValueError, match="settings.toml"):
        template_record.recorded_commit(tmp_path)


def test_the_commit_a_sync_records_is_read(tmp_path: Path) -> None:
    put(
        tmp_path,
        template_record.SETTINGS.as_posix(),
        f'[template]\ncommit = "{COMMIT}"\ncommit_date = "2026-01-01"\n',
    )

    assert template_record.recorded_commit(tmp_path) == COMMIT


# -- the record ---------------------------------------------------------------------------


def test_the_record_is_read_in_the_order_written(tmp_path: Path) -> None:
    text = own_entry("b.txt", "a.txt") + absent_entry("c.txt") + own_entry("d.txt")
    put(tmp_path, template_record.RECORD.as_posix(), text)

    assert template_record.read_record(tmp_path) == (["b.txt", "a.txt", "d.txt"], ["c.txt"])


def test_a_record_that_is_not_there_is_an_empty_one(tmp_path: Path) -> None:
    assert template_record.read_record(tmp_path) == ([], [])


@pytest.mark.parametrize(
    ("text", "names"),
    [
        ('[[own]]\nfiles = ["a.txt"]\ndiffers = "What."\n', ["[[own]] number 1", "a.txt", "why"]),
        (
            '[[own]]\nfiles = ["a.txt"]\ndiffers = "What."\nwhy = "   "\n',
            ["[[own]] number 1", "a.txt", "why"],
        ),
        ('[[own]]\nfiles = ["a.txt"]\nwhy = "Why."\n', ["[[own]] number 1", "a.txt", "differs"]),
        (
            '[[own]]\nfiles = ["a.txt"]\ndiffers = ""\nwhy = "Why."\n',
            ["[[own]] number 1", "a.txt", "differs"],
        ),
        ('[[absent]]\nfiles = ["a.txt"]\n', ["[[absent]] number 1", "a.txt", "why"]),
        ('[[absent]]\nfiles = ["a.txt"]\nwhy = ""\n', ["[[absent]] number 1", "a.txt", "why"]),
        ('[[absent]]\nfiles = ["a.txt"]\nwhy = 5\n', ["[[absent]] number 1", "a.txt", "why"]),
        (
            own_entry("a.txt") + '\n[[own]]\nfiles = ["b.txt"]\ndiffers = "What."\n',
            ["[[own]] number 2", "b.txt", "why"],
        ),
        ('[[absent]]\nwhy = "Why."\n', ["[[absent]] number 1", "files"]),
        ('[[absent]]\nfiles = []\nwhy = "Why."\n', ["[[absent]] number 1", "files"]),
        ('[[absent]]\nfiles = "a.txt"\nwhy = "Why."\n', ["[[absent]] number 1", "files"]),
        ('[[absent]]\nfiles = [7]\nwhy = "Why."\n', ["[[absent]] number 1", "files"]),
        ('[[absent]]\nfiles = [""]\nwhy = "Why."\n', ["[[absent]] number 1", "files"]),
        ('own = "a.txt"\n', ["own", "[[own]]"]),
        ("own = [1]\n", ["[[own]] number 1", "files"]),
        ("[[own]\n", ["differences.toml"]),
    ],
    ids=[
        "own-no-why",
        "own-blank-why",
        "own-no-differs",
        "own-empty-differs",
        "absent-no-why",
        "absent-empty-why",
        "absent-why-not-text",
        "second-entry",
        "no-files",
        "empty-files",
        "files-a-string",
        "files-a-number",
        "files-an-empty-name",
        "not-a-list",
        "a-list-of-numbers",
        "not-toml",
    ],
)
def test_an_entry_that_is_wrong_is_a_value_error_that_names_it(
    tmp_path: Path, text: str, names: list[str]
) -> None:
    put(tmp_path, template_record.RECORD.as_posix(), text)

    with pytest.raises(ValueError) as caught:
        template_record.read_record(tmp_path)

    for name in names:
        assert name in str(caught.value)


# -- what a report says, and what a failed test says ----------------------------------------


def in_order(text: str, *parts: str) -> bool:
    """Whether each of `parts` is in `text`, each after the one before."""
    at = 0
    for part in parts:
        found = text.find(part, at)
        if found < 0:
            return False
        at = found + len(part)
    return True


def test_the_report_names_every_file_and_ends_with_the_order_of_a_sync() -> None:
    found = {Problem.NOT_TAKEN: ["a.txt", "b/c.txt"], Problem.NO_ENTRY: ["d.txt"]}

    text = template_record.report(found)

    assert in_order(text, Problem.NOT_TAKEN.value, "a.txt", "b/c.txt")
    assert in_order(text, Problem.NO_ENTRY.value, "d.txt")
    # The marking of the sync, then this task, then `code_check`: Step 8 of the template-sync skill
    # runs `code_check` before Step 9 marks the sync, and the ids are the old commit's until then.
    assert in_order(
        text,
        "d.txt",
        "manage.py --yes sync",
        "uv run doit template_record",
        "uv run doit code_check",
        "docs/design/template-sync.md",
    )


def assert_the_record_holds(root: Path, excludes: list[str]) -> None:
    """What `test_the_record_holds_to_the_tree` asks, so that a test can read what its failure says."""
    try:
        found = template_record.problems(root, excludes)
    except ValueError as error:
        raise AssertionError(f"{error}\n\n{template_record.ORDER}") from error
    if found:
        raise AssertionError("\n" + template_record.report(found))


def test_the_record_holds_to_the_tree() -> None:
    assert_the_record_holds(REPO, load_sync_excludes(REPO))


def test_the_contact_address_of_the_configured_copy_is_the_one_the_code_of_conduct_names() -> None:
    """`manage.py check` reads `maintainer_email` off `.github/SECURITY.md`, which has no address
    since #627. Measured on a scratch copy, the value then falls to pyproject.toml's first
    maintainer, a noreply address, so `configured.toml` gives the one the code of conduct names
    (#694), and that page is the template's, configured, with nothing to record."""
    configured = REPO / ".config" / "pyproject_template" / "configured.toml"
    assert configured.is_file(), f"{configured.name} is gone, and with it the address (#627)"

    address = tomllib.loads(configured.read_text(encoding="utf-8")).get("maintainer_email")
    pages = REPO / ".github"
    conduct = (pages / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8")

    assert address, f"{configured.name} gives no maintainer_email"
    assert f"responsible for enforcement at\n{address}.\n" in conduct, (
        f"{configured.name} gives {address}, which is not the contact the code of conduct names"
    )
    assert address not in (pages / "SECURITY.md").read_text(encoding="utf-8"), (
        ".github/SECURITY.md names the address, where a vulnerability is reported on GitHub (#627)"
    )


@pytest.mark.parametrize(
    ("tree", "named"),
    [
        (Tree(record=absent_entry("absent.txt")), "own.txt"),
        (Tree(ids_commit=OTHER), BLOBS),
    ],
    ids=["a-file-changed-with-no-entry", "ids-of-another-commit"],
)
def test_the_failure_tells_whoever_meets_it_in_a_sync_what_to_do(
    tmp_path: Path, tree: Tree, named: str
) -> None:
    excludes = tree.write(tmp_path)

    with pytest.raises(AssertionError) as caught:
        assert_the_record_holds(tmp_path, excludes)

    message = str(caught.value)
    assert named in message
    assert in_order(
        message, "manage.py --yes sync", "uv run doit template_record", "uv run doit code_check"
    )


@pytest.mark.parametrize("missing", ["ids", "settings"])
def test_the_failure_of_files_that_cannot_be_read_tells_the_same(
    tmp_path: Path, missing: str
) -> None:
    excludes = Tree().write(tmp_path)
    (tmp_path / (BLOBS if missing == "ids" else template_record.SETTINGS.as_posix())).unlink()

    with pytest.raises(AssertionError) as caught:
        assert_the_record_holds(tmp_path, excludes)

    message = str(caught.value)
    assert ("template-blobs.toml" if missing == "ids" else "settings.toml") in message
    assert in_order(
        message, "manage.py --yes sync", "uv run doit template_record", "uv run doit code_check"
    )


# -- `run`, against a template of the test's own -------------------------------------------

# The fake template. `uv.lock`, the table of contents, a test of the template's own and a file
# of the folder the project's own records live in are not compared, as for the real one.
FAKE_TEMPLATE = {
    "kept.txt": "kept\n",
    "changed.txt": "the template's\n",
    "lacked.txt": "lacked\n",
    "docs/page.md": "# Page\n\nThe package_name is configured.\n",
    "src/package_name/__init__.py": '"""package_name."""\n',
    "src/package_name/cli.py": "the placeholder package's cli\n",
    "docs/template/migration.md": "migration\n",
    "uv.lock": "lock\n",
    "docs/TABLE_OF_CONTENTS.md": "toc\n",
    "tests/template/test_three_way.py": "x = 1\n",
    ".config/pyproject_template/note.toml": "x = 1\n",
}
CONFIGURED_PAGE = "# Page\n\nThe gnome_connection_manager is configured.\n"
CONFIGURED_INIT = '"""gnome_connection_manager."""\n'
FAKE_OWN = ("changed.txt", "src/gnome_connection_manager/__init__.py")
FAKE_RECORD = own_entry(*FAKE_OWN) + absent_entry("lacked.txt")
# The files `run` lists for it: every one the check compares, and `CHANGELOG.md`, which configuring
# always writes.
FAKE_IDS = {
    "CHANGELOG.md",
    "changed.txt",
    "docs/page.md",
    "docs/template/migration.md",
    "kept.txt",
    "lacked.txt",
    "src/gnome_connection_manager/__init__.py",
    "src/gnome_connection_manager/cli.py",
}


@dataclass
class World:
    """A GCM tree, a downloaded template of the test's own, and what `run` asked to download."""

    root: Path
    template: Path
    calls: list[tuple[Path, str]] = field(default_factory=list)

    def download(self, folder: Path, commit: str) -> Path:
        self.calls.append((folder, commit))
        return self.template

    def run(self) -> bool:
        return template_record.run(self.root, self.download)

    def read(self, relative: Path | str) -> bytes:
        return (self.root / relative).read_bytes()


def make_world(tmp_path: Path, record: str = FAKE_RECORD, *, authors: bool = True) -> World:
    template = tmp_path / "download" / "extracted" / f"pyproject-template-{COMMIT}"
    for name, text in FAKE_TEMPLATE.items():
        put(template, name, text)
    root = tmp_path / "gcm"
    people = 'authors = [{name = "Someone", email = "someone@example.com"}]\n' if authors else ""
    files = {
        template_record.SETTINGS.as_posix(): (
            f'[template]\ncommit = "{COMMIT}"\ncommit_date = "2026-01-01"\n'
        ),
        ".config/pyproject_template/sync-exclude.toml": (
            'exclude = ["CHANGELOG.md", "src/package_name/cli.py"]\n'
        ),
        template_record.RECORD.as_posix(): record,
        "kept.txt": "kept\n",
        "changed.txt": "GCM's own\n",
        "docs/page.md": CONFIGURED_PAGE,
        "docs/template/migration.md": "migration\n",
        "src/gnome_connection_manager/__init__.py": "GCM's own init\n",
        "pyproject.toml": (
            '[project]\nname = "gnome-connection-manager"\n'
            f'description = "A tiny project for a test"\n{people}\n'
            '[project.urls]\nRepository = "https://github.com/someone/gcm-test"\n'
        ),
    }
    for name, text in files.items():
        put(root, name, text)
    return World(root, template)


@pytest.fixture
def world(tmp_path: Path) -> World:
    return make_world(tmp_path)


def test_run_writes_the_ids_of_the_template_as_configured_for_gcm(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    assert world.run() is True

    commit, ids = template_record.read_ids(world.root)
    assert commit == COMMIT
    assert set(ids) == FAKE_IDS
    # The placeholders hold GCM's values, and the placeholder package is GCM's: the check compares
    # a configured copy, so the ids are of it and not of the download.
    assert ids["docs/page.md"] == template_record.blob_id(CONFIGURED_PAGE.encode())
    assert ids["src/gnome_connection_manager/__init__.py"] == template_record.blob_id(
        CONFIGURED_INIT.encode()
    )
    assert ids["kept.txt"] == template_record.blob_id(b"kept\n")
    assert "The record matches" in capsys.readouterr().out


def test_run_downloads_the_recorded_commit_and_leaves_the_download_as_it_was(
    world: World,
) -> None:
    before = snapshot(world.template)

    world.run()

    assert [commit for _, commit in world.calls] == [COMMIT]
    assert snapshot(world.template) == before


def test_run_lists_what_the_check_compares_and_nothing_of_the_projects_own_records(
    world: World,
) -> None:
    world.run()

    _, ids = template_record.read_ids(world.root)
    skipped = {"uv.lock", "docs/TABLE_OF_CONTENTS.md", "tests/template/test_three_way.py"}
    assert not [name for name in ids if name.startswith(".config/pyproject_template/")]
    assert not skipped & set(ids)


def test_run_twice_writes_the_same_bytes_and_leaves_the_rest_of_the_tree_alone(
    world: World,
) -> None:
    record = template_record.RECORD
    own = (record, template_record.SETTINGS, Path(".config/pyproject_template/sync-exclude.toml"))
    before = {path: world.read(path) for path in own}

    assert world.run() is True
    first = world.read(template_record.BLOBS)
    assert world.run() is True

    assert world.read(template_record.BLOBS) == first
    assert {path: world.read(path) for path in own} == before


def test_run_removes_the_download_it_made_outside_the_tree(world: World) -> None:
    world.run()

    (folder, _) = world.calls[0]
    assert not folder.exists()
    assert not folder.is_relative_to(world.root)


def test_run_removes_the_download_when_it_fails_too(world: World) -> None:
    (world.root / "pyproject.toml").write_text("[project]\n", encoding="utf-8")

    assert world.run() is False

    assert not world.calls[0][0].exists()


def test_run_names_what_the_record_lacks_and_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = make_world(tmp_path, record=own_entry("changed.txt"))

    assert world.run() is False

    out = capsys.readouterr().out
    assert in_order(out, Problem.NOT_TAKEN.value, "lacked.txt")
    assert in_order(out, Problem.NO_ENTRY.value, "src/gnome_connection_manager/__init__.py")
    assert "manage.py --yes sync" in out
    # The ids are written all the same: they are what the next run of the test compares with.
    assert set(template_record.read_ids(world.root)[1]) == FAKE_IDS


def test_run_says_what_in_the_record_is_stale_and_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = make_world(tmp_path, record=FAKE_RECORD + own_entry("kept.txt", "gone.txt"))

    assert world.run() is False

    out = capsys.readouterr().out
    assert in_order(out, Problem.SAME.value, "kept.txt")
    assert in_order(out, Problem.UNKNOWN.value, "gone.txt")


def test_run_prints_a_record_that_cannot_be_read_and_fails(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    world = make_world(tmp_path, record='[[own]]\nfiles = ["changed.txt"]\n')

    assert world.run() is False

    assert "[[own]] number 1 (changed.txt)" in capsys.readouterr().out


def failure(name: str) -> BaseException:
    if name == "exit":
        return SystemExit(1)
    if name == "os":
        return OSError("offline")
    updates = importlib.import_module("tools.pyproject_template.check_template_updates")
    error: BaseException = updates.TemplateRefError("rate limited")
    return error


@pytest.mark.parametrize("name", ["exit", "os", "ref"])
@pytest.mark.parametrize("ids_before", [False, True])
def test_a_download_that_fails_returns_false_and_leaves_the_ids_alone(
    world: World, capsys: pytest.CaptureFixture[str], name: str, ids_before: bool
) -> None:
    if ids_before:
        world.run()
    before = world.read(template_record.BLOBS) if ids_before else None
    error = failure(name)

    def broken(folder: Path, commit: str) -> Path:
        raise error

    assert template_record.run(world.root, broken) is False

    out = capsys.readouterr().out
    assert f"Could not download the template at {COMMIT}" in out
    assert (name == "exit") == ("the reason is above" in out)
    after = (world.root / template_record.BLOBS).read_bytes() if ids_before else None
    assert after == before
    assert (world.root / template_record.BLOBS).exists() is ids_before


@pytest.mark.parametrize("ids_before", [False, True])
def test_a_value_of_gcms_that_cannot_be_told_returns_false_and_leaves_the_ids_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], ids_before: bool
) -> None:
    world = make_world(tmp_path, authors=False)
    stale = template_record.render_ids(COMMIT, {"old.txt": "a" * 40})
    if ids_before:
        put(world.root, template_record.BLOBS.as_posix(), stale)

    assert world.run() is False

    out = capsys.readouterr().out
    assert "Could not tell how GCM was configured for" in out
    assert "author_name" in out
    assert (world.root / template_record.BLOBS).exists() is ids_before
    if ids_before:
        assert world.read(template_record.BLOBS) == stale.encode()


def test_run_without_a_recorded_commit_returns_false_and_downloads_nothing(
    world: World, capsys: pytest.CaptureFixture[str]
) -> None:
    (world.root / template_record.SETTINGS).write_text("[template]\n", encoding="utf-8")

    assert world.run() is False

    assert world.calls == []
    assert "settings.toml records no template commit" in capsys.readouterr().out
    assert not (world.root / template_record.BLOBS).exists()


def test_with_an_empty_record_the_problems_are_what_the_check_lists_as_changed_here_only(
    world: World,
) -> None:
    world.run()
    (world.root / template_record.RECORD).unlink()
    excludes = load_sync_excludes(world.root)
    three_way = importlib.import_module("tools.pyproject_template.three_way")
    trees = three_way.prepare_trees(
        world.root,
        world.template,
        world.template,
        world.root.parent / "compare",
        package=template_record.PACKAGE,
        excludes=excludes,
    )
    listed = three_way.classify(
        world.root,
        trees.new_root,
        trees.new_root,
        package=template_record.PACKAGE,
        excludes=excludes,
    )
    by_the_check = {item.path.as_posix() for item in listed.files(three_way.Group.PROJECT_ONLY)}

    named = {
        name for names in template_record.problems(world.root, excludes).values() for name in names
    }

    # It names what the check does bar the one file the check's own matching of the exclusions
    # fails to leave out (endavis/pyproject-template#1517): the placeholder package's cli.py.
    assert by_the_check - named == {"src/gnome_connection_manager/cli.py"}
    assert named - by_the_check == set()
    assert {"changed.txt", "lacked.txt", "src/gnome_connection_manager/__init__.py"} <= named


# -- the task ------------------------------------------------------------------------------


def test_the_task_runs_the_record_for_this_checkout_and_passes_its_answer_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    task = gcm.task_template_record()
    assert task["actions"] == [gcm._record_template]
    assert task["title"] is title_with_actions
    assert task["verbosity"] == 2
    seen: list[Path] = []
    answers = iter([True, False])

    def fake(root: Path, download: object = None) -> bool:
        seen.append(root)
        return next(answers)

    monkeypatch.setattr(template_record, "run", fake)

    assert gcm._record_template() is True
    assert gcm._record_template() is False
    assert seen == [REPO, REPO]


# -- what a sync and `manage.py check` do to the folder the record stands in ----------------


def test_the_tools_a_sync_runs_leave_the_record_and_the_ids_alone(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = importlib.import_module("tools.pyproject_template.settings")
    cleanup = importlib.import_module("tools.pyproject_template.cleanup")
    Tree().write(tmp_path)
    # What both modes of the cleanup delete, so that it does not return early and prove nothing.
    put(tmp_path, "docs/template/new-project.md", "setup\n")
    put(tmp_path, "tools/pyproject_template/manage.py", "# manage\n")

    def kept() -> tuple[bytes, bytes]:
        return (
            (tmp_path / template_record.RECORD).read_bytes(),
            (tmp_path / template_record.BLOBS).read_bytes(),
        )

    before = kept()

    # `manage.py sync` marks the sync through this, and rewrites settings.toml whole.
    settings.write_template_state(tmp_path, OTHER, "2026-02-02")
    assert OTHER in (tmp_path / template_record.SETTINGS).read_text(encoding="utf-8")
    assert kept() == before

    cleanup.cleanup_template_files(cleanup.CleanupMode.SETUP_ONLY, tmp_path)
    assert not (tmp_path / "docs/template/new-project.md").exists()
    assert kept() == before

    cleanup.cleanup_template_files(cleanup.CleanupMode.ALL, tmp_path)
    assert not (tmp_path / "tools/pyproject_template/manage.py").exists()
    assert not (tmp_path / "tools/pyproject_template").exists()
    assert kept() == before
    capsys.readouterr()


def test_the_check_lists_nothing_of_the_folder_the_record_stands_in(world: World) -> None:
    # The fake template has a file there. A template that had one of the record's names would
    # otherwise be compared with GCM's, and a sync could replace the record with it.
    put(world.template, ".config/pyproject_template/differences.toml", "# the template's\n")
    put(world.template, ".config/pyproject_template/template-blobs.toml", "# the template's\n")

    world.run()

    _, ids = template_record.read_ids(world.root)
    assert not [name for name in ids if name.startswith(".config/")]
    assert world.read(template_record.RECORD) == FAKE_RECORD.encode()


# -- where a person or an agent doing a sync is told ------------------------------------------

DESIGN = REPO / "docs" / "design" / "template-sync.md"


def read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("path", "names"),
    [
        (
            REPO / "AGENTS.md",
            ("differences.toml", "doit template_record", "tools/template_record.py"),
        ),
        (REPO / ".config/pyproject_template/sync-exclude.toml", ("differences.toml",)),
        (DESIGN, ("differences.toml", "template-blobs.toml", "doit template_record")),
        (REPO / ".config/pyproject_template/differences.toml", ("doit template_record",)),
        (
            REPO / ".config/pyproject_template/template-blobs.toml",
            ("doit template_record", "do not edit"),
        ),
    ],
    ids=["AGENTS.md", "sync-exclude.toml", "the-design-page", "the-record", "the-ids"],
)
def test_each_place_a_sync_reads_names_the_record(path: Path, names: tuple[str, ...]) -> None:
    text = read(path)

    for name in names:
        assert name in text, f"{path.relative_to(REPO)} does not name {name}"


def test_the_design_page_gives_the_order_of_a_sync() -> None:
    text = read(DESIGN)

    assert in_order(text, "manage.py --yes sync", "doit template_record", "doit code_check")
    # The skill's Step 8 runs `code_check` before Step 9 marks the sync, and so the test fails in
    # the middle of a sync: the page says why, and that a fix of the skill's order goes upstream.
    assert "Step 8" in text
    assert "Step 9" in text
    assert "upstream" in text


def test_the_vendored_download_takes_the_folder_and_the_commit_as_run_passes_them() -> None:
    # `run` calls `fetch(folder, commit)`, and `download_template(target_dir, ref)` is its default.
    updates = importlib.import_module("tools.pyproject_template.check_template_updates")

    parameters = list(inspect.signature(updates.download_template).parameters)
    assert parameters[:2] == ["target_dir", "ref"]

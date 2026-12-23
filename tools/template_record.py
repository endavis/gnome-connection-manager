"""What GCM does with the files of pyproject-template, and what holds that record true (#633).

Each file of the template, at the commit `.config/pyproject_template/settings.toml` records and
configured with GCM's values, is in exactly one place: unchanged here, excluded in
`.config/pyproject_template/sync-exclude.toml`, or in one entry of
`.config/pyproject_template/differences.toml`. A `[[own]]` entry is a file GCM has its own version
of, with what differs and why; an `[[absent]]` entry is a file GCM has not taken, and a later sync
may. A record only a person keeps true goes stale, and the template is on the network, so
`.config/pyproject_template/template-blobs.toml` holds the git blob id of each of the template's
files. `problems` compares the tree with those ids and the record, and needs nothing else:
`tests/test_template_record.py` runs it. GCM's side of an `[[own]]` file is never pinned, only that
it still differs, so a later edit to a file that has an entry breaks nothing.

`run` is `doit template_record`: it downloads the template at the recorded commit into a folder of
its own, outside the tree, configures a copy as `manage.py check` does, writes the ids, and prints
what the record lacks and what no longer holds in it. At module level this imports only the
standard library: the template's own suite, `tools/pyproject_template/`, is imported inside `run`,
where it puts its folder at the front of `sys.path`, as it does for `manage.py`. Nothing downloaded
is run. Notes: `docs/design/template-sync.md`.
"""

from __future__ import annotations

import fnmatch
import hashlib
import json
import re
import tempfile
import tomllib
from collections import Counter
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from collections.abc import Callable

CONFIG = Path(".config/pyproject_template")
RECORD = CONFIG / "differences.toml"
BLOBS = CONFIG / "template-blobs.toml"
SETTINGS = CONFIG / "settings.toml"

# What the template's `src/package_name` becomes here: the value `manage.py check` configures.
PACKAGE = "gnome_connection_manager"

# A commit and a blob are each 40 hex digits, as git writes them.
ID = re.compile(r"[0-9a-f]{40}")

# The order of a sync, closing every report that lists a problem and so a failed test in Step 8
# of the vendored `template-sync` skill, which runs `doit code_check` before it marks the sync.
ORDER = (
    "In a sync the ids stay the old commit's until the sync is marked, so each file the sync takes\n"
    "or removes shows above. Mark the sync with\n"
    "`uv run python tools/pyproject_template/manage.py --yes sync`, run `uv run doit template_record`,\n"
    "correct the record, and only then run `uv run doit code_check`.\n"
    "docs/design/template-sync.md has the order."
)

HEADER = (
    "# The git blob id of each file of pyproject-template at the commit below, configured with GCM's\n"
    "# values, line endings as \\n. Written by `doit template_record`: do not edit it (#633).\n"
)


class Problem(Enum):
    """Each way the record, the ids and the tree can part, in the order a report tells them.

    The value is the text a report prints over the files that have it.
    """

    OLD_IDS = (
        "The ids are another commit's than settings.toml records: run `uv run doit template_record`"
    )
    TWICE = "In more than one entry: keep one"
    UNKNOWN = "In an entry, and no file of the template's at this commit: take it out"
    EXCLUDED = "In an entry, and excluded in sync-exclude.toml too: keep one of the two"
    GONE = (
        "Under [[own]], and no longer here: take it out, "
        "then exclude it or say why under [[absent]]"
    )
    SAME = "Under [[own]], and the template's version again: take it out"
    PRESENT = "Under [[absent]], and here: take it out"
    NOT_TAKEN = (
        "In the template, not here, and in no entry: take it, exclude it in sync-exclude.toml, "
        "or say why not under [[absent]]"
    )
    NO_ENTRY = (
        "Changed here, and in no entry: say under [[own]] what differs and why, "
        "or take the template's version back"
    )


def blob_id(data: bytes) -> str:
    """The id git gives `data` as a file, with `\\r\\n` as `\\n` unless it holds a NUL byte.

    That is how `manage.py check` compares files: line endings are not a difference in text.
    """
    if b"\0" not in data:
        data = data.replace(b"\r\n", b"\n")
    # A git object id and not a security use, which `usedforsecurity=False` says.
    return hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False).hexdigest()


def file_id(path: Path) -> str | None:
    """The id of the file at `path`, or None where there is none: nothing, a folder or a link."""
    if path.is_symlink() or not path.is_file():
        return None
    return blob_id(path.read_bytes())


def is_excluded(path: str, excludes: list[str]) -> bool:
    """Whether `sync-exclude.toml` leaves `path` out, as it means to.

    A pattern is written against the template's own path, `src/package_name/cli.py`, but
    `three_way.classify` matches it against the configured one, `src/<package>/cli.py`, so four
    of GCM's patterns match nothing there (endavis/pyproject-template#1517). Both are tried here.
    """
    names = [path]
    package = f"src/{PACKAGE}/"
    if path.startswith(package):
        names.append(f"src/package_name/{path.removeprefix(package)}")
    return any(fnmatch.fnmatch(name, pattern) for name in names for pattern in excludes)


def _table(data: dict[str, Any], key: str) -> dict[str, Any]:
    """The table `key` of `data`, or an empty one where there is none."""
    value = data.get(key)
    return value if isinstance(value, dict) else {}


def _read(root: Path, relative: Path) -> dict[str, Any]:
    """The TOML at `relative` under `root`. A ValueError says which file could not be read."""
    try:
        return tomllib.loads((root / relative).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:  # TOMLDecodeError and UnicodeDecodeError are ValueErrors
        raise ValueError(f"{relative.as_posix()}: {error}") from error


def recorded_commit(root: Path) -> str:
    """The commit `settings.toml` says GCM is at. A ValueError where it names none."""
    commit = _table(_read(root, SETTINGS), "template").get("commit")
    if not isinstance(commit, str) or not ID.fullmatch(commit):
        raise ValueError(f"{SETTINGS.as_posix()} records no template commit")
    return commit


def read_ids(root: Path) -> tuple[str, dict[str, str]]:
    """The commit and the ids in `template-blobs.toml`. A ValueError where there are none."""
    fix = "run `uv run doit template_record`"
    if not (root / BLOBS).is_file():
        raise ValueError(f"{BLOBS.as_posix()} is missing: {fix}")
    data = _read(root, BLOBS)
    commit = _table(data, "template").get("commit")
    blobs = _table(data, "blobs")
    if not isinstance(commit, str) or not ID.fullmatch(commit) or not blobs:
        raise ValueError(f"{BLOBS.as_posix()} holds no ids of the template's files: {fix}")
    ids = {
        path: blob for path, blob in blobs.items() if isinstance(blob, str) and ID.fullmatch(blob)
    }
    if len(ids) != len(blobs):
        raise ValueError(f"{BLOBS.as_posix()} holds a value that is not 40 hex digits: {fix}")
    return commit, ids


def _entry_files(kind: str, number: int, entry: Any, texts: tuple[str, ...]) -> list[str]:
    """The paths of one entry of the record. A ValueError, naming the entry, where it is wrong."""
    where = f"{RECORD.as_posix()}, [[{kind}]] number {number}"
    files = entry.get("files") if isinstance(entry, dict) else None
    if not isinstance(files, list) or not files or not all(isinstance(f, str) and f for f in files):
        raise ValueError(f"{where}: `files` is not a list of paths")
    for text in texts:
        value = entry.get(text)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{where} ({files[0]}): `{text}` is missing or blank")
    return list(files)


def read_record(root: Path) -> tuple[list[str], list[str]]:
    """The paths under `[[own]]` and under `[[absent]]` in `differences.toml`, as written.

    A file that is not there is an empty record, so every changed file shows as having no entry.
    A ValueError names the entry whose `files` is not a non-empty list of paths, or whose
    `differs` (`[[own]]` only) or `why` is missing or blank.
    """
    data = _read(root, RECORD) if (root / RECORD).is_file() else {}
    kinds = {"own": ("differs", "why"), "absent": ("why",)}
    found: dict[str, list[str]] = {}
    for kind, texts in kinds.items():
        entries = data.get(kind, [])
        if not isinstance(entries, list):
            raise ValueError(f"{RECORD.as_posix()}: `{kind}` is not a list of [[{kind}]] entries")
        found[kind] = [
            path
            for number, entry in enumerate(entries, 1)
            for path in _entry_files(kind, number, entry, texts)
        ]
    return found["own"], found["absent"]


def render_ids(commit: str, ids: dict[str, str]) -> str:
    """The text of `template-blobs.toml`: sorted, and the same bytes for the same ids."""
    lines = [HEADER.rstrip("\n"), "[template]", f"commit = {json.dumps(commit)}", "", "[blobs]"]
    # json.dumps quotes a key as TOML does for the characters a path can hold.
    lines += [
        f"{json.dumps(path, ensure_ascii=False)} = {json.dumps(blob)}"
        for path, blob in sorted(ids.items())
    ]
    return "\n".join(lines) + "\n"


def problems(root: Path, excludes: list[str]) -> dict[Problem, list[str]]:
    """What the record lacks and what no longer holds in it, by kind, each kind's paths sorted.

    Empty when every file the ids list is unchanged here, excluded in `excludes`, or in the one
    entry that says so. Where the ids are another commit's than `settings.toml` records, that is
    all it says: no file can be told against ids of another template. It reads no network and no
    template, only the tree, the ids and the record. A ValueError where one of them cannot be read.
    """
    commit, ids = read_ids(root)
    if commit != recorded_commit(root):
        return {Problem.OLD_IDS: [BLOBS.as_posix()]}
    own, absent = read_record(root)
    entered = Counter([*own, *absent])

    def judge(path: str) -> Problem | None:
        if entered[path] > 1:
            return Problem.TWICE
        if entered[path] and path not in ids:
            return Problem.UNKNOWN
        excluded = is_excluded(path, excludes)
        if entered[path] and excluded:
            return Problem.EXCLUDED
        here = file_id(root / path)
        if path in own:
            if here is None:
                return Problem.GONE
            return Problem.SAME if here == ids[path] else None
        if path in absent:
            return None if here is None else Problem.PRESENT
        if excluded:
            return None
        if here is None:
            return Problem.NOT_TAKEN
        return None if here == ids[path] else Problem.NO_ENTRY

    found: dict[Problem, list[str]] = {kind: [] for kind in Problem}
    for path in sorted(set(ids) | set(entered)):
        kind = judge(path)
        if kind is not None:
            found[kind].append(path)
    return {kind: paths for kind, paths in found.items() if paths}


def report(found: dict[Problem, list[str]]) -> str:
    """Each kind's text with its files under it, then the order of a sync."""
    lines: list[str] = []
    for kind, paths in found.items():
        lines += [kind.value, *(f"  {path}" for path in paths), ""]
    return "\n".join([*lines, ORDER])


def run(root: Path, download: Callable[[Path, str], Path] | None = None) -> bool:
    """`doit template_record`: write the ids, then say what the record lacks. True when nothing.

    The template is downloaded at the recorded commit into a folder outside the tree, as
    `manage.py check` does into `tmp/extracted`, which a sync in progress uses, and it is removed
    on every way out. Where the download fails, or a value GCM was configured with cannot be told,
    nothing is written, and the ids stay as they were. `download` takes the folder and the commit
    and returns the extracted template: a test gives it a template of its own.
    """
    from tools.pyproject_template import check_template_updates, three_way

    try:
        commit = recorded_commit(root)
    except ValueError as error:
        print(error)
        return False
    excludes = check_template_updates.load_sync_excludes(root)
    fetch = download or check_template_updates.download_template
    with tempfile.TemporaryDirectory(prefix="gcm-template-") as folder:
        scratch = Path(folder)
        try:
            raw = fetch(scratch, commit)
        except SystemExit:
            print(f"Could not download the template at {commit}: the reason is above.")
            return False
        except (check_template_updates.TemplateRefError, OSError) as error:
            print(f"Could not download the template at {commit}: {error}")
            return False
        trees = three_way.prepare_trees(
            root, raw, raw, scratch / "compare", package=PACKAGE, excludes=excludes
        )
        if trees.missing:
            print(
                "Could not tell how GCM was configured for "
                f"{', '.join(trees.missing)}, so the template's copy would keep its placeholders "
                "there. Nothing was written."
            )
            return False
        # No project, so every file the check compares is listed, as changed in it only.
        listed = three_way.classify(
            scratch / "no-project", trees.new_root, trees.new_root, package=None, excludes=[]
        )
        new = trees.new_root
        ids = {
            item.upstream_path.as_posix(): blob_id((new / item.upstream_path).read_bytes())
            for item in listed.files(three_way.Group.PROJECT_ONLY)
        }
    target = root / BLOBS
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="\n") as stream:
        stream.write(render_ids(commit, ids))
    print(f"Wrote {BLOBS.as_posix()}: the ids of {len(ids)} files of the template at {commit}.")
    try:
        found = problems(root, excludes)
    except ValueError as error:
        print(error)
        return False
    if not found:
        print(f"The record matches the template's files at {commit}.")
        return True
    print(report(found))
    return False

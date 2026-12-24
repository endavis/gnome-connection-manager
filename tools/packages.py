"""What GCM's packages declare and hold, and a check of built ones (#273, #626).

The Makefile's `deb` and `rpm` recipes are the one list of what GCM needs and can use:
- `install.sh` reads the .deb's from it.
- `tests/test_packages.py` holds the README's tables, and `tests/test_install.py`'s lists, to it.
- CI builds both packages and holds what fpm wrote into them to it, by running

    python3 tools/packages.py <the .deb> <the .rpm>

That one command also holds the files each package holds to the tree (#626). What a package
must hold is computed from `git ls-files`, so the check needs a git checkout and runs git in
the Makefile's folder, whatever the working directory. Every file git tracks under `data/`
goes where GCM looks for it, `DATA`, every module of `src/gnome_connection_manager/` under
`MODULES`, every `lang/<locale>_<REGION>.po` has its compiled catalog, each command of
`pyproject.toml` is in `/usr/bin`, and the desktop entry and its icon are in place. A
script is executable in the package, for every user. Any other file under the packages'
folders is reported unless `ALSO_HELD` names it or it is the .pyc of a module the tree asks
for, so a `__pycache__` or a file in `/usr/local` cannot slip in as `ui/icon.png` slipped
out (#545). A file the packages leave out on purpose goes in `LEFT_OUT`, with its reason.
Every line it prints names the target, `deb` or `rpm`. The decisions are pure functions of
what they are given, so the tests of `tests/test_packages.py` need no dpkg-deb, rpm or git.
Notes: `docs/design/packaging.md`.

An alternative is one word, `freerdp3-x11|freerdp2-x11`, quoted in the recipe, as
`install.sh` reads a recipe a word at a time. Measured with fpm 1.18.0, dpkg 1.22.6 and apt
2.8.3: fpm writes it into the control file as given, and dpkg and apt read it as they
read `freerdp3-x11 | freerdp2-x11`, which is how `dpkg-deb -f` gives it back. The .rpm's
weak dependencies are spec tags, `--rpm-tag 'Recommends: x'`, since fpm has no option of
its own for them.

The Python both packages require is `pyproject.toml`'s `requires-python`, written the same in
both recipes as one quoted word, `-d 'python3 >= 3.12'` while the floor is 3.12 (#564).
`install.sh` reads the first word of it, the package, to ask apt for, and takes the version
from the `requires-python` of the version's own `pyproject.toml` instead, so `unversioned`
gives that word where a name is wanted, as `names` does for apt. `dpkg-deb -f` gives a
relation back in one form whatever spacing it was written with, `python3 (>= 3.12)`, measured
with dpkg 1.22.6, and `as_written` turns that into the recipe's word. A control file holding
the bare `python3 >= 3.12` cannot be read at all: dpkg-deb exits 2. In the .deb fpm builds,
the word reads back through `dpkg-deb -f` as `python3 (>= 3.12)`, the one form `as_written`
turns into the recipe's word, and in the .rpm through `rpm -qp --requires` as
`python3 >= 3.12`. That was measured with fpm 1.18.0 by CI's check, which passed on PR #565.
"""

from __future__ import annotations

import io
import re
import shlex
import stat
import subprocess  # nosec B404  # reads built packages with dpkg-deb, rpm and git
import sys
import tarfile
import tomllib
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from collections.abc import Mapping

MAKEFILE = Path(__file__).resolve().parents[1] / "Makefile"

RELATIONS = ("depends", "recommends", "suggests")
# The fpm options that state each relation, for each target.
DEB_OPTIONS = {"-d": "depends", "--deb-recommends": "recommends", "--deb-suggests": "suggests"}
RPM_TAGS = {"Recommends": "recommends", "Suggests": "suggests"}

# Where the packages put GCM's files, the same in both, as the recipes run one `install`.
# `BASE_PATH` and `LANG_DIR` in `src/gnome_connection_manager/app.py` name DATA. MODULES is a
# folder of GCM's own, which `tools/packaged_command.py` puts on the path: Fedora's Python does
# not look in Debian's folder, so the .rpm could not start there (#563).
DATA = "/usr/share/gnome-connection-manager"
MODULES = f"{DATA}/python"
# The desktop entry the Makefile copies, tracked in the repository's folder.
DESKTOP_ENTRY = "gnome-connection-manager.desktop"

# A tracked file the packages leave out on purpose, as the path git gives it, and why. Empty:
# every file under `data/` and `src/gnome_connection_manager/` is in both packages. A path
# here is no longer wanted, so a package that holds it anyway is reported.
LEFT_OUT: dict[str, str] = {}

# What a package holds besides what the tree asks for, for each target: a pattern the whole
# path must match, and why. `explained` also takes the .pyc of a module the tree asks for.
# A new entry is a file a recipe puts in on purpose or a tool adds, not a way to quiet a stray.
_HELD_BY_BOTH = {
    rf"{re.escape(DATA)}/lang/[^/]+\.po": (
        "the sources of the catalogs: the Makefile's `cp -r lang` copies the folder whole"
    ),
    rf"{re.escape(MODULES)}/gnome_connection_manager-[^/]+\.dist-info/.+": (
        "pip's record of what it installed, written beside the modules"
    ),
}
ALSO_HELD: dict[str, dict[str, str]] = {
    "deb": {
        **_HELD_BY_BOTH,
        re.escape("/usr/share/doc/gnome-connection-manager/changelog.gz"): (
            "fpm adds a changelog to the .deb, though its recipe names none"
        ),
    },
    "rpm": dict(_HELD_BY_BOTH),
}
# The .pyc pip compiles beside a module it installs, as `__pycache__/<module>.cpython-312.pyc`.
COMPILED = re.compile(r"(.+)/__pycache__/([^/]+)\.cpython-3\d+\.pyc")
# A locale's source in `lang/`, `de_DE.po`: the Makefile's `translate` cuts the name at `_`.
CATALOG_SOURCE = re.compile(r"lang/([^/_]+)(?:_[^/]*)?\.po")


def variable(makefile: str, name: str) -> str:
    """A variable the Makefile sets, without the quotes its recipes rely on."""
    match = re.search(rf"^{name}=(.*)$", makefile, re.MULTILINE)
    if match is None:
        raise ValueError(f"the Makefile sets no {name}")
    return match.group(1).strip().strip('"')


def recipe(makefile: str, target: str) -> list[str]:
    """The words of `target`'s recipe, as the shell reads them, continuations joined."""
    lines = makefile.splitlines()
    starts = [i for i, line in enumerate(lines) if line.startswith(f"{target}:")]
    if len(starts) != 1:
        raise ValueError(f"the Makefile has {len(starts)} {target} targets")
    body = []
    for line in lines[starts[0] + 1 :]:
        if not line.startswith("\t"):
            break
        body.append(line.strip())
    return shlex.split(" ".join(line.removesuffix("\\") for line in body))


def declared(makefile: str, target: str) -> dict[str, list[str]]:
    """What `target`'s package depends on, recommends and suggests, in recipe order."""
    relations: dict[str, list[str]] = {relation: [] for relation in RELATIONS}
    words = recipe(makefile, target)
    for option, value in zip(words, words[1:], strict=False):
        if option in ("-d", "--deb-recommends", "--deb-suggests"):
            if target != "deb" and option != "-d":
                raise ValueError(f"{option} in the {target} recipe")
            relations[DEB_OPTIONS[option]].append(value)
        elif option == "--rpm-tag":
            tag, _, package = value.partition(":")
            if tag in RPM_TAGS:
                relations[RPM_TAGS[tag]].append(package.strip())
    return relations


# A package with a version as `dpkg-deb -f` gives it, `python3 (>= 3.12)`.
DPKG_VERSION = re.compile(r"(\S+) \(>= ([^()\s]+)\)")


def as_written(package: str) -> str:
    """A relation as `dpkg-deb -f` gives it, as the recipe writes it: an alternative, `a | b`,
    as `a|b`, and a version, `python3 (>= 3.12)`, as `python3 >= 3.12`. dpkg prints a relation
    in one form whatever spacing it was written with, measured with dpkg 1.22.6, so only that
    form is read. Only `>=` is converted, the one operator a recipe's words allow: a relation
    with another stays as dpkg prints it, matches no word of the recipe, and is reported."""
    written = []
    for part in package.split("|"):
        stripped = part.strip()
        version = DPKG_VERSION.fullmatch(stripped)
        written.append(f"{version[1]} >= {version[2]}" if version else stripped)
    return "|".join(written)


def unversioned(package: str) -> str:
    """The package a recipe word names, its first word, as `install.sh` reads it:
    `python3 >= 3.12` is `python3`, and an alternative, `a|b`, is itself."""
    return package.partition(" ")[0]


def built_deb(path: str) -> dict[str, object]:
    """A built .deb's relations, description and maintainer, as dpkg-deb reads them."""
    fields = {"depends": "Depends", "recommends": "Recommends", "suggests": "Suggests"}
    found: dict[str, object] = {}
    for relation, field in fields.items():
        value = _run(["dpkg-deb", "-f", path, field]).strip()
        found[relation] = [as_written(package) for package in value.split(",") if package]
    found["description"] = _run(["dpkg-deb", "-f", path, "Description"]).strip()
    found["maintainer"] = _run(["dpkg-deb", "-f", path, "Maintainer"]).strip()
    return found


def built_rpm(path: str) -> dict[str, object]:
    """A built .rpm's relations, summary and packager, as rpm reads them. What rpmbuild
    adds of its own to the requires, rpmlib's features and the scripts' shell, is left out."""
    found: dict[str, object] = {}
    for relation, option in (
        ("depends", "--requires"),
        ("recommends", "--recommends"),
        ("suggests", "--suggests"),
    ):
        lines = _run(["rpm", "-qp", option, path]).splitlines()
        found[relation] = [
            line.strip() for line in lines if line.strip() and not line.startswith(("rpmlib(", "/"))
        ]
    found["description"] = _run(["rpm", "-qp", "--qf", "%{SUMMARY}", path]).strip()
    found["maintainer"] = _run(["rpm", "-qp", "--qf", "%{PACKAGER}", path]).strip()
    return found


def _run(command: list[str]) -> str:
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


def _run_bytes(command: list[str]) -> bytes:
    return subprocess.run(command, capture_output=True, check=True).stdout


def differences(makefile: str, target: str, found: dict[str, object]) -> list[str]:
    """Where a built package says other than its recipe and the Makefile's variables."""
    wanted: dict[str, object] = dict(declared(makefile, target))
    wanted["description"] = variable(makefile, "PKG_DESCRIPTION")
    wanted["maintainer"] = variable(makefile, "PKG_MAINTAINER")
    problems = []
    for key, value in wanted.items():
        got = found.get(key)
        if target == "rpm" and isinstance(value, list) and isinstance(got, list):
            # rpm lists a package's requires sorted, not in the order given.
            value, got = sorted(value), sorted(got)
        if got != value:
            problems.append(f"{target} {key}: the Makefile says {value!r}, the package {got!r}")
    return problems


def names(makefile: str, target: str) -> list[str]:
    """Every package `target`'s recipe names, each alternative on its own, without versions."""
    relations = declared(makefile, target)
    return [
        name
        for relation in RELATIONS
        for package in relations[relation]
        for name in unversioned(package).split("|")
    ]


class Wanted(NamedTuple):
    """A file a package must hold: what in the tree asks for it, for the message that names
    the file when it is missing, and whether it must be executable by every user."""

    source: str
    executable: bool


def tracked_files(listing: str) -> dict[str, bool]:
    """Each file `git ls-files -s -z` lists, by the path git gives it, and whether git has it
    executable. An entry is `<mode> <object> <stage>`, a tab, the path and a NUL. A path may
    hold a space or a newline, so an entry ends at the NUL and its path begins at the tab."""
    tracked: dict[str, bool] = {}
    for entry in listing.split("\0"):
        if entry:
            meta, _, path = entry.partition("\t")
            tracked[path] = bool(int(meta.split()[0], 8) & 0o111)
    return tracked


def wanted_files(tracked: Mapping[str, bool], pyproject: str, entry: str) -> dict[str, Wanted]:
    """Each path a package must hold, and what in the tree asks for it, computed from what git
    tracks, the text of `pyproject.toml` and the text of the desktop entry, not from a list
    of files by hand: a file added under `data/` or `src/gnome_connection_manager/` is wanted
    at once. Only the files of `data/`, as git has them, and the commands are asked to be
    executable: git has `app.py` executable too, and nothing runs it from the package."""
    wanted: dict[str, Wanted] = {}
    for path, executable in tracked.items():
        if path in LEFT_OUT:
            continue
        if path.startswith("data/"):
            wanted[f"{DATA}/{path.removeprefix('data/')}"] = Wanted(path, executable)
        elif path.startswith("src/gnome_connection_manager/"):
            wanted[f"{MODULES}/{path.removeprefix('src/')}"] = Wanted(path, False)
        elif catalog := CATALOG_SOURCE.fullmatch(path):
            wanted[f"{DATA}/lang/{catalog[1]}/LC_MESSAGES/gcm-lang.mo"] = Wanted(path, False)
    project = tomllib.loads(pyproject).get("project", {})
    for table in ("scripts", "gui-scripts"):
        for command in project.get(table, {}):
            wanted[f"/usr/bin/{command}"] = Wanted(f"pyproject.toml [project.{table}]", True)
    wanted[f"/usr/share/applications/{DESKTOP_ENTRY}"] = Wanted(DESKTOP_ENTRY, False)
    icon = re.search(r"^Icon=(\S+)$", entry, re.MULTILINE)
    if icon:
        wanted[f"/usr/share/pixmaps/{icon[1]}.png"] = Wanted(f"{DESKTOP_ENTRY} Icon=", False)
    return wanted


def explained(target: str, path: str, wanted: Mapping[str, Wanted]) -> bool:
    """Whether the tree explains a file a `target` package holds that it does not ask for:
    one `ALSO_HELD` names, matching the whole path, or the .pyc of a module it asks for."""
    if any(re.fullmatch(pattern, path) for pattern in ALSO_HELD[target]):
        return True
    compiled = COMPILED.fullmatch(path)
    return compiled is not None and f"{compiled[1]}/{compiled[2]}.py" in wanted


def content_problems(
    target: str, held: Mapping[str, int], wanted: Mapping[str, Wanted]
) -> list[str]:
    """Where what a `target` package holds is other than the tree says. `held` gives each path
    and its mode with the type bits. A file asked for must be there, be a regular file, and
    where it is a script have all three execute bits, since a package is installed for every
    user. Any other file must be explained. Directories are not judged: a stray file in one is
    reported by itself, and a package holds directories the tree knows nothing of."""
    problems: list[str] = []
    for path, want in sorted(wanted.items()):
        mode = held.get(path)
        if mode is None:
            problems.append(f"{target} {path}: missing, and {want.source} asks for it")
        elif not stat.S_ISREG(mode):
            problems.append(
                f"{target} {path}: mode {mode:06o} is not a regular file, and {want.source} asks for one"
            )
        elif want.executable and mode & 0o111 != 0o111:
            problems.append(
                f"{target} {path}: mode {mode & 0o7777:04o} is not executable by all, "
                f"and {want.source} is executable"
            )
    for path, mode in sorted(held.items()):
        if path not in wanted and not stat.S_ISDIR(mode) and not explained(target, path, wanted):
            problems.append(f"{target} {path}: held, and nothing in the tree explains it")
    return problems


def _type_bits(member: tarfile.TarInfo) -> int:
    """A tar member's file type as the bits of a mode, which `TarInfo.mode` leaves out. A hard
    link is a regular file once installed. Anything else, a device or a pipe, has none."""
    if member.isdir():
        return stat.S_IFDIR
    if member.issym():
        return stat.S_IFLNK
    if member.isreg() or member.islnk():
        return stat.S_IFREG
    return 0


def held_by_deb(path: str) -> dict[str, int]:
    """Each path a built .deb installs, as `/usr/bin/gcm`, with its mode and type bits, as
    `dpkg-deb --fsys-tarfile` gives them. Its members are named `./usr/bin/gcm`, the root `.`,
    and a directory is listed too."""
    archive = io.BytesIO(_run_bytes(["dpkg-deb", "--fsys-tarfile", path]))
    with tarfile.open(fileobj=archive, mode="r:") as tar:
        return {
            str(PurePosixPath("/", member.name)): member.mode | _type_bits(member) for member in tar
        }


def held_by_rpm(path: str) -> dict[str, int]:
    """Each path a built .rpm installs, with its mode and type bits, as rpm prints them: an
    integer such as 33277, then a space and the path, which may hold a space itself."""
    listing = _run(["rpm", "-qp", "--qf", "[%{FILEMODES} %{FILENAMES}\\n]", path])
    held: dict[str, int] = {}
    for line in listing.split("\n"):
        mode, _, name = line.partition(" ")
        if name:
            held[name] = int(mode)
    return held


def tracked_by_git(root: Path) -> dict[str, bool]:
    """What git tracks in the checkout at `root`, run there so that the working directory
    does not matter."""
    listing = _run_bytes(["git", "-C", str(root), "ls-files", "-s", "-z"])
    return tracked_files(listing.decode("utf-8", errors="surrogateescape"))


def tree_wants(root: Path) -> dict[str, Wanted]:
    """What a package must hold, from the checkout at `root`."""
    return wanted_files(
        tracked_by_git(root),
        (root / "pyproject.toml").read_text(encoding="utf-8"),
        (root / DESKTOP_ENTRY).read_text(encoding="utf-8"),
    )


def main(argv: list[str]) -> int:
    makefile = MAKEFILE.read_text(encoding="utf-8")
    if len(argv) == 2 and argv[0] == "--names" and argv[1] in ("deb", "rpm"):
        print("\n".join(names(makefile, argv[1])))
        return 0
    if len(argv) != 2 or not argv[0].endswith(".deb") or not argv[1].endswith(".rpm"):
        print("usage: packages.py <package.deb> <package.rpm>", file=sys.stderr)
        print("       packages.py --names deb|rpm", file=sys.stderr)
        return 2
    problems = differences(makefile, "deb", built_deb(argv[0]))
    problems += differences(makefile, "rpm", built_rpm(argv[1]))
    wanted = tree_wants(MAKEFILE.parent)
    problems += content_problems("deb", held_by_deb(argv[0]), wanted)
    problems += content_problems("rpm", held_by_rpm(argv[1]), wanted)
    for problem in problems:
        print(problem, file=sys.stderr)
    if not problems:
        print("Both packages declare what the Makefile says, and hold what the tree says.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

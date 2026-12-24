"""Whether a release's tag names the version its files say, and that version's notes (#563).

`.github/workflows/release-packages.yml` runs it on the checkout of a release's tag, before it
builds the packages:

    python3 tools/release_check.py <tag> <checkout> <notes>

It writes the version's section of the checkout's CHANGELOG.md, which is written by hand (#311),
to <notes>, the text of the GitHub Release. It exits 1, naming each problem, when the tag is not
`vX.Y.Z`, when one of the files that carry the version says another, or when the changelog has
no section for the version, or an empty one.

`declared_versions` is also what `tests/test_release_check.py` holds those files to each other
with, in every checkout.
Standard library only, as the runner's own Python runs it.
"""

from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

TAG = re.compile(r"v(\d+\.\d+\.\d+)")

# The files that carry the version besides pyproject.toml, and where each has it.
WRITTEN = {
    "src/gnome_connection_manager/__init__.py": r'^__version__ = "([^"]+)"',
    "src/gnome_connection_manager/app.py": r'^app_version = "([^"]+)"',
    "Makefile": r"^PKG_VERSION=(\S+)",
}


def declared_versions(root: Path) -> dict[str, str]:
    """The version each file that carries it says, by its path from `root`."""
    pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
    found = {"pyproject.toml": str(tomllib.loads(pyproject)["project"]["version"])}
    for path, pattern in WRITTEN.items():
        match = re.search(pattern, (root / path).read_text(encoding="utf-8"), re.MULTILINE)
        if match is None:
            raise ValueError(f"{path} has no line that matches {pattern}")
        found[path] = match[1]
    return found


def section(changelog: str, version: str) -> str:
    """The text under `version`'s heading, `## [X.Y.Z] - YYYY-MM-DD`, up to the next version's:
    nothing where there is no such heading."""
    heading = re.compile(rf"^## \[{re.escape(version)}\].*$", re.MULTILINE)
    start = heading.search(changelog)
    if start is None:
        return ""
    rest = changelog[start.end() :]
    following = re.search(r"^## \[", rest, re.MULTILINE)
    return rest[: following.start() if following else None].strip()


def problems(tag: str, root: Path) -> list[str]:
    """Why the checkout at `root` is not the release `tag` names: nothing where it is."""
    named = TAG.fullmatch(tag)
    if named is None:
        return [f"{tag!r} is not a release's tag, vX.Y.Z"]
    version = named[1]
    found = [
        f"{path} says {said}, and the tag is {tag}"
        for path, said in declared_versions(root).items()
        if said != version
    ]
    if not section((root / "CHANGELOG.md").read_text(encoding="utf-8"), version):
        found.append(f"CHANGELOG.md has no text under a heading '## [{version}]'")
    return found


def main(argv: list[str]) -> int:
    if len(argv) != 3:
        print("usage: release_check.py <tag> <checkout> <notes>", file=sys.stderr)
        return 2
    tag, root, notes = argv[0], Path(argv[1]), Path(argv[2])
    found = problems(tag, root)
    for problem in found:
        print(problem, file=sys.stderr)
    if found:
        return 1
    text = section((root / "CHANGELOG.md").read_text(encoding="utf-8"), tag.removeprefix("v"))
    notes.write_text(text + "\n", encoding="utf-8")
    print(f"{tag} is the version its files say. Its notes are {len(text.splitlines())} lines.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

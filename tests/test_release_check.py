"""The first step of a release: its tag against the version files, and the notes (#563).

`tools/release_check.py` is what `.github/workflows/release-packages.yml` runs on the checkout of
a tag before it builds anything. A tag it refuses makes no Release, so each way of being wrong
here is a Release that is made when it should not be, or none when it should be. These build
small trees under `tmp_path`, with a file for each place the version is written and a
`CHANGELOG.md`, and run `problems`, `section` and `main` on them, and the script itself as the
workflow starts it. The last tests are of this checkout: that its files agree, that `cz bump`
writes them all, and that nothing else spells the version out.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

from tools.release_check import WRITTEN, declared_versions, main, problems, section

if TYPE_CHECKING:
    from collections.abc import Mapping

REPO = Path(__file__).resolve().parents[1]
SCRIPT = REPO / "tools" / "release_check.py"
VERSION = "2.3.0"
PATHS = ["pyproject.toml", *WRITTEN]

CHANGELOG = """\
# Changelog

All notable changes are written here.

## [Unreleased]

### Added

- Something that is not released

## [2.3.0] - 2026-11-09

### Added

- The new thing

### Fixed

- The old fault

## [2.2.1] - 2026-10-30

- The older text
"""
# What `CHANGELOG`'s 2.3.0 gives as the Release's text: its subheadings stay, its heading and
# the next version's go.
NOTES = "### Added\n\n- The new thing\n\n### Fixed\n\n- The old fault\n"


def version_files(says: str) -> dict[str, str]:
    """The four files that carry the version, each saying `says` on its own line, as the real
    ones do, and another version where a read must not look: a table of another tool, a line
    that is indented, a line that is commented out."""
    return {
        "pyproject.toml": (
            f'[tool.other]\nversion = "9.9.9"\n\n[project]\nname = "x"\nversion = "{says}"\n'
        ),
        "src/gnome_connection_manager/__init__.py": (
            f'"""GCM."""\n\n# __version__ = "9.9.9"\n__version__ = "{says}"\n'
        ),
        "src/gnome_connection_manager/app.py": (
            f'class Old:\n    app_version = "9.9.9"\n\napp_version = "{says}"\n'
        ),
        "Makefile": f"# PKG_VERSION=9.9.9\nPKG_VERSION_OLD=9.9.9\nPKG_VERSION={says}\n",
    }


def write_tree(
    root: Path, changelog: str = CHANGELOG, says: Mapping[str, str] | None = None
) -> Path:
    """A checkout under `root`: each file saying VERSION unless `says` gives its path another
    version, and a CHANGELOG.md."""
    files = version_files(VERSION)
    for path, version in (says or {}).items():
        files[path] = version_files(version)[path]
    files["CHANGELOG.md"] = changelog
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text, encoding="utf-8")
    return root


def test_the_tree_the_tests_build_has_every_file_the_check_reads(tmp_path: Path) -> None:
    """A file added to `WRITTEN` and not to `version_files` would be checked here by no test:
    every one below would raise instead of naming a file."""
    assert sorted(version_files(VERSION)) == sorted(PATHS)
    assert list(declared_versions(write_tree(tmp_path))) == PATHS


def test_the_version_is_read_from_the_line_that_declares_it(tmp_path: Path) -> None:
    """Every file here also holds another version, 9.9.9, where it is not the file's own: in
    another tool's table, indented, commented out, or on a line of another name. A read that
    took the first `version =` or the first `PKG_VERSION` it saw would publish the packages
    of a version the About dialog does not say."""
    assert declared_versions(write_tree(tmp_path)) == dict.fromkeys(PATHS, VERSION)


@pytest.mark.parametrize("path", WRITTEN)
def test_a_file_that_no_longer_declares_a_version_is_an_error_not_a_skip(
    tmp_path: Path, path: str
) -> None:
    """A rename of `app_version` or `PKG_VERSION` leaves a file this cannot read. It must stop
    the check and name the file: a file skipped would let a tag pass on three files' word."""
    root = write_tree(tmp_path)
    (root / path).write_text("nothing declares a version here\n", encoding="utf-8")

    with pytest.raises(ValueError, match=re.escape(f"{path} has no line that matches")):
        declared_versions(root)


def test_a_tree_that_says_the_tags_version_has_no_problem(tmp_path: Path) -> None:
    assert problems(f"v{VERSION}", write_tree(tmp_path)) == []


@pytest.mark.parametrize("path", PATHS, ids=str)
def test_the_file_that_says_another_version_is_named(tmp_path: Path, path: str) -> None:
    """One file of the four says 2.2.1, the tag is v2.3.0: that file, and no other, is named. A
    file left out of the check would make a Release whose `.deb` or whose About dialog has the
    old version."""
    root = write_tree(tmp_path, says={path: "2.2.1"})

    assert problems("v2.3.0", root) == [f"{path} says 2.2.1, and the tag is v2.3.0"]


def test_every_file_that_disagrees_is_named_and_not_only_the_first(tmp_path: Path) -> None:
    """The tag is another version than all four files. Each is named, in the order the files
    are read, so that one run shows every file the release's author must change."""
    root = write_tree(tmp_path, CHANGELOG.replace("[2.3.0]", "[2.4.0]"))

    assert problems("v2.4.0", root) == [
        f"{path} says 2.3.0, and the tag is v2.4.0" for path in PATHS
    ]


@pytest.mark.parametrize(
    "tag",
    [
        "v2.3",
        "2.3.0",
        "V2.3.0",
        "v2.3.0-rc1",
        "v2.3.0+local",
        "v2.3.0.1",
        "v2.3.0 ",
        " v2.3.0",
        "v2.3.0\n",
        "release/v2.3.0",
        "refs/tags/v2.3.0",
        "vX.Y.Z",
        "main",
        "",
    ],
    ids=repr,
)
def test_what_is_no_release_tag_is_refused(tmp_path: Path, tag: str) -> None:
    """The tree agrees with v2.3.0 and has its section, so only the tag can refuse. A tag that
    starts like a release, `v2.3.0-rc1`, or ends like one, `release/v2.3.0`, is no release:
    matching the start of the tag instead of all of it would publish it as v2.3.0's, and a
    manual run is asked for any tag by hand."""
    assert problems(tag, write_tree(tmp_path)) == [f"{tag!r} is not a release's tag, vX.Y.Z"]


@pytest.mark.parametrize(
    "changelog",
    [
        pytest.param("# Changelog\n\n## [Unreleased]\n\n- Not yet\n", id="no such heading"),
        pytest.param("## [Unreleased]\n\n- Not yet\n\n## [2.2.1]\n\n- Older\n", id="only others"),
        pytest.param("## [2.3.0] - 2026-11-09\n", id="a heading and nothing after"),
        pytest.param("## [2.3.0]\n\n\n   \n", id="a heading and blank lines"),
        pytest.param("## [2.3.0]\n\n## [2.2.1]\n\n- Older\n", id="an empty section, then another"),
        pytest.param("## [2.3.01]\n\n- Not it\n", id="a heading that goes on with a digit"),
        pytest.param("## [12.3.0]\n\n- Not it\n", id="a heading that begins with a digit"),
        pytest.param("## [2a3a0]\n\n- Not it\n", id="a heading the dots would match"),
        pytest.param("### [2.3.0]\n\n- Not it\n", id="a deeper heading"),
        pytest.param("- See ## [2.3.0] in the text\n", id="the heading in a line of text"),
        pytest.param("", id="an empty changelog"),
    ],
)
def test_a_changelog_with_no_text_for_the_version_is_named(tmp_path: Path, changelog: str) -> None:
    """A Release's text is the version's section, so one with no text is no release: it would
    be published with an empty page. Only a heading of the version, `## [2.3.0]`, counts, and
    not a text that mentions one, nor another version that looks like it."""
    root = write_tree(tmp_path, changelog)

    assert problems("v2.3.0", root) == ["CHANGELOG.md has no text under a heading '## [2.3.0]'"]


def test_a_section_runs_from_its_heading_to_the_next_versions() -> None:
    """The text of 2.3.0 has its own subheadings, `### Added` and `### Fixed`, which end
    nothing: only the next `## [` does, and it is not part of the notes."""
    assert section(CHANGELOG, "2.3.0") == NOTES.strip()


def test_the_last_section_runs_to_the_end_of_the_file() -> None:
    assert section(CHANGELOG, "2.2.1") == "- The older text"


def test_the_section_of_the_newest_version_stops_at_the_one_below_it() -> None:
    """With a new, empty `## [Unreleased]` above it, as a release leaves the file: the
    heading above is no part of the section, and the one below ends it."""
    changelog = "## [Unreleased]\n\n## [2.4.0] - 2026-12-01\n\n- Newer\n\n## [2.3.0] - x\n\n- Old\n"

    assert section(changelog, "2.4.0") == "- Newer"
    assert section(changelog, "2.3.0") == "- Old"


def test_main_writes_the_versions_section_as_the_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """The notes file is the text of the GitHub Release, and nothing but the section: its
    heading, the next version's and the file's other text would be on the Release's page."""
    root = write_tree(tmp_path / "source")
    notes = tmp_path / "release" / "notes.md"
    notes.parent.mkdir()

    code = main(["v2.3.0", str(root), str(notes)])

    shown = capsys.readouterr()
    assert code == 0
    assert notes.read_text(encoding="utf-8") == NOTES
    assert shown.out == "v2.3.0 is the version its files say. Its notes are 7 lines.\n"
    assert shown.err == ""


def test_main_names_every_problem_and_writes_no_notes(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    """A file and the changelog are both wrong: both are on stderr, one to a line, and the
    status is 1, which stops the workflow's job. No notes are left for a later step to take."""
    root = write_tree(
        tmp_path / "source", "## [Unreleased]\n\n- Not yet\n", says={"Makefile": "2.2.1"}
    )
    notes = tmp_path / "notes.md"

    code = main(["v2.3.0", str(root), str(notes)])

    shown = capsys.readouterr()
    assert code == 1
    assert shown.err.splitlines() == [
        "Makefile says 2.2.1, and the tag is v2.3.0",
        "CHANGELOG.md has no text under a heading '## [2.3.0]'",
    ]
    assert shown.out == ""
    assert not notes.exists()


@pytest.mark.parametrize(
    "argv",
    [[], ["v2.3.0"], ["v2.3.0", "source"], ["v2.3.0", "source", "notes.md", "extra"]],
    ids=len,
)
def test_main_wants_the_tag_the_checkout_and_the_notes(
    argv: list[str], capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    """Status 2, with the usage, for any other number of arguments: the workflow's step must
    fail, not check a tag against the wrong folder."""
    assert main(argv) == 2
    assert capsys.readouterr().err == "usage: release_check.py <tag> <checkout> <notes>\n"
    assert not (tmp_path / "notes.md").exists()


def run_script(tag: str, root: Path, notes: Path) -> subprocess.CompletedProcess[str]:
    """The script as the workflow starts it, `python3 tools/release_check.py <tag> <checkout>
    <notes>`, by a Python that has only the standard library, as the runner's own: `-S` leaves
    out the site-packages, so an import of anything else fails here."""
    return subprocess.run(
        [sys.executable, "-I", "-S", str(SCRIPT), tag, str(root), str(notes)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_the_script_ends_with_the_status_the_workflow_reads(tmp_path: Path) -> None:
    """A step passes or fails on the status of the process, and `main`'s return value is
    its status only through `sys.exit` at the end of the file: without it every tag passes
    this step, whatever `main` returns. It also runs with the standard library alone."""
    root = write_tree(tmp_path / "source")
    notes = tmp_path / "notes.md"

    refused = run_script("v2.4.0", root, notes)
    assert (refused.returncode, refused.stdout) == (1, "")
    assert refused.stderr.splitlines() == [
        f"{path} says 2.3.0, and the tag is v2.4.0" for path in PATHS
    ] + ["CHANGELOG.md has no text under a heading '## [2.4.0]'"]
    assert not notes.exists()

    accepted = run_script("v2.3.0", root, notes)
    assert (accepted.returncode, accepted.stderr) == (0, "")
    assert accepted.stdout == "v2.3.0 is the version its files say. Its notes are 7 lines.\n"
    assert notes.read_text(encoding="utf-8") == NOTES


# -- this checkout: one version, four places it is written down -------------------------------


def test_this_checkout_passes_the_check_for_the_version_it_says() -> None:
    """The release's own pull request has bumped the four files, and renamed `## [Unreleased]`
    to `## [X.Y.Z]`, before the tag is made (CONTRIBUTING's Release Process). Held to the same
    check here, a PR that has done the first and forgotten the second fails its tests, and not
    the workflow's first step after the tag is pushed, where the only way out is a tag made
    again on a commit that changes."""
    version = declared_versions(REPO)["pyproject.toml"]

    assert problems(f"v{version}", REPO) == []


def test_every_declared_version_agrees() -> None:
    """Four files carry the version and nothing kept them in step.

    Measured at the time this was written: pyproject.toml and __init__.py said 1.2.0,
    app.py said 1.2.1 and the Makefile said 1.2.2 -- so the About dialog reported a
    different release from the .deb the user had installed.
    """
    declared = declared_versions(REPO)

    assert len(set(declared.values())) == 1, f"version drift: {declared}"


def commitizen_settings() -> dict[str, Any]:
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    settings: dict[str, Any] = pyproject["tool"]["commitizen"]
    return settings


def test_commitizen_names_every_declared_version_file() -> None:
    """A release writes the version with `cz bump --files-only` (#291), which rewrites
    `[project].version` through its pep621 provider and each file in `version_files`, and
    nothing else. A file named in `WRITTEN` alone would keep the old version through a release;
    one named there alone would be bumped outside the test that keeps them equal."""
    settings = commitizen_settings()
    named = {entry.split(":")[0] for entry in settings["version_files"]}

    assert settings["version_provider"] == "pep621"
    assert named | {"pyproject.toml"} == set(PATHS)


def test_commitizen_is_told_the_changelog_is_written_by_hand() -> None:
    """CHANGELOG.md is written by hand, and `update_changelog_on_bump = false` says so
    (#311). Measured with commitizen 4.18.0, `cz bump --files-only` with the key true
    changed 197 lines of it as well as the version files. False is commitizen's default,
    and the template's `doit release_create` reads a missing key as false since
    pyproject-template#992, so nothing but this would notice the key go."""
    assert commitizen_settings().get("update_changelog_on_bump") is False


def test_a_release_bump_reaches_every_declared_version(tmp_path: Path) -> None:
    """Naming the right files is not enough. Measured with commitizen 4.18.0, a
    `version_files` pattern that matches no line, `^app_versio_typo` for app.py, left that
    file at the old version and still exited 0. So bump a copy of the four files as a
    release does, and read them back."""
    for path in PATHS:
        (tmp_path / path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / path, tmp_path / path)
    # commitizen refuses to run outside a git repository, though it needs no commit. git
    # exports GIT_DIR and its like to a hook, and run from one, these would act on the
    # repository the hook is for.
    env = {name: value for name, value in os.environ.items() if not name.startswith("GIT_")}
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, env=env, check=True)

    subprocess.run(
        [sys.executable, "-m", "commitizen", "bump", "--files-only", "--yes", "9.9.9"],
        cwd=tmp_path,
        env=env,
        stdin=subprocess.DEVNULL,
        check=True,
        timeout=60,
    )

    assert declared_versions(tmp_path) == dict.fromkeys(PATHS, "9.9.9")


def test_the_readme_does_not_write_the_version_out() -> None:
    """Four files carry the version and a test keeps them in step. The README was a fifth,
    twice over, in prose and in an apt command -- outside that test and so free to rot the
    moment the others moved (#194). `make deb` prints the name it wrote; the README says so
    and installs with a glob."""
    version = declared_versions(REPO)["pyproject.toml"]

    assert version not in (REPO / "README.md").read_text(encoding="utf-8"), (
        f"README.md writes the version ({version}) out; let `make deb` name the file instead"
    )

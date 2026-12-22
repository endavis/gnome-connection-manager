"""A `BREAKING CHANGE:` footer inside a squash commit body is still seen by `cz bump` (#1461).

`doit pr_merge` passes only `--subject` to `gh pr merge --squash`. The repository's
"squash commit message" setting is `COMMIT_MESSAGES`, so GitHub builds the body from the
PR's commits as `* <subject>`, a blank line, then each commit's own body, one entry per
commit and a blank line between entries. A footer a commit carried therefore ends up in the
middle of the squash body, not at its end.

commitizen reads every line of the commit message against its bump pattern, so the footer
still counts when it starts a line. Measured with the installed commitizen on the shapes
below: a footer at the start of any line, including the hyphen form `BREAKING-CHANGE:`, is
seen; an indented one, a lower-case one, one behind the entry's `* ` bullet, and a `!` that
only a bullet subject carries are not (the squash subject is the PR title).

Each case runs against a scratch repository in ``tmp_path`` with a local identity, signing
off and no remote, tagged at 1.2.0 with ``major_version_zero = false``. A breaking change
then gives 2.0.0 and a `fix` alone gives 1.2.1.
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from pathlib import Path

FOOTER = "BREAKING CHANGE: the api was renamed."
# Where `[tool.commitizen]` is read from; mirrors the keys the release task relies on.
CZ_CONFIG = (
    '[tool.commitizen]\nname = "cz_conventional_commits"\nversion_provider = "scm"\n'
    'tag_format = "v$version"\nmajor_version_zero = false\n'
)


def _squash_body(*commits: str) -> str:
    """Build the body GitHub writes for a squash of several commits (`COMMIT_MESSAGES`)."""
    return "\n\n".join(f"* {message.strip()}" for message in commits)


def _git(repo: Path, *args: str) -> None:
    env = {**os.environ, "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True, env=env)


def _next_version(tmp_path: Path, squash_message: str) -> str:
    """Return `cz bump --get-next` for a repo whose one commit since v1.2.0 is *squash_message*."""
    repo = tmp_path / "repo"
    repo.mkdir()
    _git(repo, "init", "-q", "-b", "main")
    for key, value in (
        ("user.email", "squash@example.invalid"),
        ("user.name", "Squash Test"),
        ("commit.gpgsign", "false"),
        ("tag.gpgsign", "false"),
    ):
        _git(repo, "config", key, value)
    (repo / "pyproject.toml").write_text(CZ_CONFIG, encoding="utf-8")
    _git(repo, "add", ".")
    _git(repo, "commit", "-q", "-m", "chore: init")
    _git(repo, "tag", "v1.2.0")
    (repo / "change.txt").write_text("x", encoding="utf-8")
    _git(repo, "add", ".")
    message_file = tmp_path / "message.txt"
    message_file.write_text(squash_message, encoding="utf-8")
    _git(repo, "commit", "-q", "-F", str(message_file))

    result = subprocess.run(
        [sys.executable, "-m", "commitizen", "bump", "--get-next", "--yes"],
        cwd=repo,
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


SEEN = {
    "footer mid body": _squash_body(
        "fix: first\n\nlong body", f"refactor: rename\n\n{FOOTER}", "docs: note"
    ),
    "footer in the first entry": _squash_body(f"fix: first\n\n{FOOTER}", "docs: note"),
    "footer in the last entry": _squash_body("fix: first", f"refactor: rename\n\n{FOOTER}"),
    "footer before a co-author trailer": _squash_body("fix: first", f"refactor: r\n\n{FOOTER}")
    + "\n\nCo-authored-by: A Person <a@example.invalid>",
    "one commit, body only": FOOTER,
    "hyphen form": _squash_body("fix: first\n\nBREAKING-CHANGE: the api was renamed."),
}

NOT_SEEN = {
    "bang only in a bullet subject": _squash_body("fix!: first", "docs: note"),
    "indented footer": _squash_body("fix: first\n\n  " + FOOTER),
    "lower-case footer": _squash_body("fix: first\n\nbreaking change: the api was renamed."),
    "footer behind the bullet": _squash_body("fix: first", FOOTER),
    "no footer": _squash_body("fix: first\n\nlong body", "docs: note"),
}


@pytest.mark.parametrize("shape", sorted(SEEN))
def test_footer_in_a_squash_body_still_bumps_major(tmp_path: Path, shape: str) -> None:
    """The footer counts wherever it starts a line in the squash body."""
    assert _next_version(tmp_path, f"fix: change (#1)\n\n{SEEN[shape]}\n") == "2.0.0"


@pytest.mark.parametrize("shape", sorted(NOT_SEEN))
def test_footer_that_does_not_start_a_line_is_not_seen(tmp_path: Path, shape: str) -> None:
    """Only a footer at the start of a line counts; the commit stays a patch fix."""
    assert _next_version(tmp_path, f"fix: change (#1)\n\n{NOT_SEEN[shape]}\n") == "1.2.1"

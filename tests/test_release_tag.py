"""`doit release_tag` tells a developer what follows a release, and nothing that does not (#306).

The task is the template's, vendored in `tools/doit/release.py`. It ended every release with
three steps: watch GitHub Actions build and publish, then check TestPyPI and PyPI. GCM has no
release workflow, so no build runs, and it publishes nowhere: both sites answer 404 for its
name. The steps now print only where the workflow they describe exists. GCM changed that
in its copy, and the template has carried the change itself since pyproject-template#993,
in its own words, which #324 took. These fail if a sync brings the old ending back.

Since #563 GCM has a workflow that a release's tag starts, `release-packages.yml`, under a name
of its own because `release.yml`'s steps are about TestPyPI and PyPI. Where it exists the task
names it, and the GitHub Release it makes, instead of either ending above.

The task's action runs here as `doit release_tag` runs it, in a project folder of its own,
with `git` and `gh` faked.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tools.doit.release import task_release_tag

if TYPE_CHECKING:
    from collections.abc import Callable

# Answers what the task asks of git, and refuses anything else.
FAKE_GIT = """\
#!/bin/sh
case "$*" in
    "branch --show-current") echo main ;;
    "pull" | "tag -l v9.9.9" | "cat-file -e 1234abcd^{commit}" | "tag v9.9.9 1234abcd" | "push origin v9.9.9") ;;
    "rev-parse HEAD") echo 1234abcd ;;
    *) echo "unexpected: git $*" >&2; exit 1 ;;
esac
"""

# A merged release PR, as `gh pr list --json` gives it, with the merge commit the task
# tags (pyproject-template#1192).
FAKE_GH = """\
#!/bin/sh
[ "$1 $2" = "pr list" ] || { echo "unexpected: gh $*" >&2; exit 1; }
echo '[{"title": "release: v9.9.9", "mergedAt": "2026-10-20T00:00:00Z", "headRefName": "release/v9.9.9", "mergeCommit": {"oid": "1234abcd"}}]'
"""


@pytest.fixture
def tag_release(tmp_path, monkeypatch, capsys):
    """Runs the task's action in an empty project, and gives back what it printed."""
    fakebin = tmp_path / "bin"
    fakebin.mkdir()
    for name, text in (("git", FAKE_GIT), ("gh", FAKE_GH)):
        (fakebin / name).write_text(text, encoding="utf-8")
        (fakebin / name).chmod(0o755)
    project = tmp_path / "project"
    project.mkdir()
    monkeypatch.chdir(project)
    monkeypatch.setenv("PATH", f"{fakebin}{os.pathsep}{os.environ['PATH']}")
    # Either makes rich colour its output, which would split the phrases looked for.
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    monkeypatch.delenv("TTY_COMPATIBLE", raising=False)

    def run() -> str:
        (action,) = task_release_tag()["actions"]
        action()
        # rich wraps lines at its width, which is 80 where output is not a terminal.
        return " ".join(capsys.readouterr().out.split())

    return run


def test_without_a_release_workflow_it_names_no_build_and_no_package(tag_release):
    printed = tag_release()

    assert "Release v9.9.9 tagged!" in printed
    assert "PyPI" not in printed
    assert "GitHub Actions" not in printed
    assert "Nothing builds or publishes from this tag — the tag is the release." in printed


def test_with_a_release_workflow_it_gives_the_publishing_steps(tag_release):
    """Where the workflow the steps describe exists, they still apply."""
    workflows = Path(".github", "workflows")
    workflows.mkdir(parents=True)
    (workflows / "release.yml").write_text("name: release\n", encoding="utf-8")

    printed = tag_release()

    assert "1. Monitor GitHub Actions for build and publish." in printed
    assert "Check TestPyPI:" in printed
    assert "Check PyPI:" in printed
    assert "the tag is the release" not in printed


def test_with_the_release_packages_workflow_it_names_the_workflow_and_the_release(
    tag_release: Callable[[], str],
) -> None:
    """The workflow of #563 is not `release.yml`, so the task would end with "the tag is the
    release" while a build runs, installs the packages and makes the Release. It must send the
    developer to that run and to the Release's page, and name no PyPI, which GCM never
    publishes to."""
    workflows = Path(".github", "workflows")
    workflows.mkdir(parents=True)
    (workflows / "release-packages.yml").write_text("name: Release packages\n", encoding="utf-8")

    printed = tag_release()

    assert "Release v9.9.9 tagged!" in printed
    assert (
        "1. Watch the Release packages workflow on GitHub Actions. It installs the .deb and "
        "the .rpm in clean containers and starts GCM there."
    ) in printed
    assert (
        "2. Once it passes, check that the GitHub Release v9.9.9 has both packages attached."
    ) in printed
    assert "PyPI" not in printed
    assert "the tag is the release" not in printed
    assert "Nothing builds or publishes" not in printed

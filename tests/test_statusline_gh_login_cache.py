"""Tests for the GitHub login cache in `.claude/statusline-command.sh` (#1454).

The script keeps the login in the project's `tmp/` so a refresh makes no `gh`
call. A fake `gh` that logs each call stands in for the network.
"""

from __future__ import annotations

import json
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="bash statusline script is Linux/macOS only; Windows runner has no usable bash",
)

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = [
    pytest.param(REPO_ROOT / ".claude" / "statusline-command.sh", id="claude"),
    pytest.param(REPO_ROOT / "tools" / "statusline" / "agy-statusline.sh", id="agy"),
]
CACHE_NAME = ".statusline-gh-login"
FAIL_NAME = ".statusline-gh-login.fail"


class Project:
    """A scratch git project with a fake `gh` that counts its calls."""

    def __init__(self, root: Path, script: Path) -> None:
        self.script = script
        self.root = root / "proj"
        self.root.mkdir()
        subprocess.run(["git", "init", "-q", str(self.root)], check=True)
        (self.root / "tmp").mkdir()
        self.bin = root / "bin"
        self.bin.mkdir()
        self.calls = root / "gh-calls"
        self.home = root / "home"
        self.home.mkdir()

    @property
    def tmp(self) -> Path:
        return self.root / "tmp"

    def fake_gh(self, *, stdout: str = "", exit_code: int = 0, sleep: float = 0) -> None:
        gh = self.bin / "gh"
        gh.write_text(
            "#!/bin/bash\n"
            f"echo call >> '{self.calls}'\n"
            + (f"exec sleep {sleep}\n" if sleep else "")  # exec: the kill reaches the sleep
            + f"cat <<'EOF'\n{stdout}\nEOF\n"
            f"exit {exit_code}\n",
            encoding="utf-8",
        )
        gh.chmod(gh.stat().st_mode | stat.S_IEXEC)

    def gh_calls(self) -> int:
        return len(self.calls.read_text().splitlines()) if self.calls.exists() else 0

    def run(self) -> subprocess.CompletedProcess[str]:
        payload = json.dumps(
            {
                "model": {"display_name": "TestModel"},
                "cwd": str(self.root),
                "transcript_path": "",
                "context_window": {"context_window_size": 200000},
            }
        )
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}{os.pathsep}{os.environ['PATH']}",
        }
        return subprocess.run(
            ["bash", str(self.script)],
            input=payload,
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
        )


@pytest.fixture(params=SCRIPTS)
def project(tmp_path: Path, request: pytest.FixtureRequest) -> Project:
    return Project(tmp_path, request.param)


def _age(path: Path, seconds: int) -> None:
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_second_refresh_does_not_call_gh(project: Project) -> None:
    project.fake_gh(stdout="octocat")

    first = project.run()
    second = project.run()

    assert "@octocat" in first.stdout
    assert "@octocat" in second.stdout
    assert project.gh_calls() == 1
    assert (project.tmp / CACHE_NAME).read_text().strip() == "octocat"


def test_old_cache_is_refreshed(project: Project) -> None:
    project.fake_gh(stdout="newname")
    cache = project.tmp / CACHE_NAME
    cache.write_text("oldname\n")
    _age(cache, 2 * 86400)

    result = project.run()

    assert "@newname" in result.stdout
    assert "oldname" not in result.stdout
    assert project.gh_calls() == 1
    assert cache.read_text().strip() == "newname"


def test_failure_shows_no_login_and_is_not_cached(project: Project) -> None:
    body = '{"message": "Bad credentials", "status": "401"}'
    project.fake_gh(stdout=body, exit_code=1)

    result = project.run()

    assert result.returncode == 0
    assert "@" not in result.stdout
    assert "Bad credentials" not in result.stdout
    assert not (project.tmp / CACHE_NAME).exists()


def test_failure_backs_off_then_retries(project: Project) -> None:
    project.fake_gh(stdout="", exit_code=1)
    project.run()
    project.run()
    assert project.gh_calls() == 1

    _age(project.tmp / FAIL_NAME, 600)
    project.fake_gh(stdout="octocat")
    result = project.run()

    assert "@octocat" in result.stdout
    assert project.gh_calls() == 2
    assert not (project.tmp / FAIL_NAME).exists()


def test_exit_zero_with_invalid_output_is_not_cached(project: Project) -> None:
    project.fake_gh(stdout="not a login\\033[31m", exit_code=0)

    result = project.run()

    assert "@" not in result.stdout
    assert not (project.tmp / CACHE_NAME).exists()


@pytest.mark.parametrize("content", ["bad\\033[31mlogin", "a b", "", "x" * 100, "%b"])
def test_invalid_cache_content_is_ignored(project: Project, content: str) -> None:
    project.fake_gh(stdout="octocat")
    (project.tmp / CACHE_NAME).write_text(content + "\n")

    result = project.run()

    assert "@octocat" in result.stdout
    assert "\x1b[31m" not in result.stdout
    assert project.gh_calls() == 1


def test_slow_lookup_is_limited(project: Project) -> None:
    project.fake_gh(stdout="octocat", sleep=30)
    start = time.monotonic()

    result = project.run()

    assert time.monotonic() - start < 15
    assert "@" not in result.stdout
    assert not (project.tmp / CACHE_NAME).exists()


def test_missing_tmp_is_not_created_when_git_does_not_ignore_it(project: Project) -> None:
    project.tmp.rmdir()
    project.fake_gh(stdout="octocat")

    result = project.run()

    assert "@octocat" in result.stdout
    assert not project.tmp.exists()
    assert sorted(p.name for p in project.root.iterdir()) == [".git"]


@pytest.mark.parametrize("pattern", ["tmp/", "tmp/*"])
def test_missing_tmp_is_created_when_git_ignores_it(project: Project, pattern: str) -> None:
    project.tmp.rmdir()
    (project.root / ".gitignore").write_text(pattern + "\n")
    project.fake_gh(stdout="octocat")

    first = project.run()
    second = project.run()

    assert "@octocat" in first.stdout
    assert "@octocat" in second.stdout
    assert project.gh_calls() == 1
    assert (project.tmp / CACHE_NAME).read_text().strip() == "octocat"


def test_missing_helper_leaves_the_login_out(project: Project, tmp_path: Path) -> None:
    # A partly synced project: the script is there, the helper is not.
    copy_root = tmp_path / "synced"
    (copy_root / ".claude").mkdir(parents=True)
    (copy_root / "tools" / "statusline").mkdir(parents=True)
    copied = copy_root / project.script.relative_to(REPO_ROOT)
    copied.write_text(project.script.read_text(encoding="utf-8"), encoding="utf-8")
    project.script = copied
    project.fake_gh(stdout="octocat")

    result = project.run()

    assert result.returncode == 0
    assert "@" not in result.stdout
    assert result.stderr == ""
    assert project.gh_calls() == 0


@pytest.mark.skipif(
    sys.platform == "win32" or (hasattr(os, "geteuid") and os.geteuid() == 0),
    reason="POSIX directory mode bits; root ignores them",
)
def test_unwritable_tmp_still_works(project: Project) -> None:
    project.fake_gh(stdout="octocat")
    project.tmp.chmod(0o500)
    try:
        result = project.run()
    finally:
        project.tmp.chmod(0o700)

    assert result.returncode == 0
    assert "@octocat" in result.stdout
    assert list(project.tmp.iterdir()) == []


def test_cleanup_emptied_tmp_is_refilled(project: Project) -> None:
    project.fake_gh(stdout="octocat")
    project.run()
    (project.tmp / CACHE_NAME).unlink()

    result = project.run()

    assert "@octocat" in result.stdout
    assert project.gh_calls() == 2


def test_no_leftover_temp_files(project: Project) -> None:
    project.fake_gh(stdout="octocat")
    project.run()

    assert sorted(p.name for p in project.tmp.iterdir()) == [CACHE_NAME]

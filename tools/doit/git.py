"""Git-related doit tasks."""

import os
import re
import subprocess  # nosec B404  # subprocess is required for doit tasks
import sys
import tomllib
from fnmatch import fnmatch
from pathlib import Path, PurePosixPath
from typing import Any

from doit.tools import title_with_actions
from rich.console import Console

from .base import install_check_or_skip, run_streamed, verbatim

# Where `doit worktree_create` creates worktrees, relative to the main checkout. It is
# gitignored and skipped by the repo-wide test walkers. Not under tmp/, which
# `doit code_cleanup` empties (#854).
WORKTREES_DIR = "worktrees"

# Ignored files a worktree can always rebuild, matched against the last part of
# each path `git status --ignored` lists. `git worktree remove` deletes ignored
# files without asking, so any other ignored file keeps the worktree: it may be
# an `.envrc.local`, or notes under tmp/ (#863).
_REBUILDABLE_IGNORED = (
    ".venv",
    ".direnv",
    "__pycache__",
    "*_cache",  # .pytest_cache, .mypy_cache, .ruff_cache
    ".hypothesis",
    ".coverage*",
    "coverage.xml",
    "htmlcov",
    ".doit.db*",
    "_version.py",
    "build",
    "dist",
    "site",
    "*.egg-info",
    ".pre-commit",  # PRE_COMMIT_HOME, for projects that opt into it under tmp/ (#998)
    "mutants",  # mutmut's copy of the project, made again by the next run
    ".statusline-gh-login*",  # the status line's cached GitHub login, looked up again (#1454)
)

# Names a project may not add as rebuildable: deleting them loses local env
# files or notes for good (#863). A name matching any of these by `fnmatch` is
# rejected, which also catches broad patterns such as `*` and `t*` (#1238).
_PROTECTED_NAMES = ("tmp", "agents", "checkpoints", ".envrc.local")

# Where Linux lists the mounts of this process. A module constant so tests can
# point it at a fake file (#1212).
_MOUNTINFO = Path("/proc/self/mountinfo")


def task_code_commit() -> dict[str, Any]:
    """Interactive commit with commitizen (ensures conventional commit format)."""
    return {
        "actions": [
            install_check_or_skip(
                "commitizen",
                "commitizen not installed. Run: doit install_dev",
                "uv run cz commit",
            )
        ],
        "title": title_with_actions,
    }


def task_release_bump() -> dict[str, Any]:
    """Bump version automatically based on conventional commits."""
    return {
        "actions": [
            install_check_or_skip(
                "commitizen",
                "commitizen not installed. Run: doit install_dev",
                "uv run cz bump",
            )
        ],
        "title": title_with_actions,
    }


def task_release_changelog() -> dict[str, Any]:
    """Generate CHANGELOG from conventional commits."""
    return {
        "actions": [
            install_check_or_skip(
                "commitizen",
                "commitizen not installed. Run: doit install_dev",
                "uv run cz changelog",
            )
        ],
        "title": title_with_actions,
    }


def task_pre_commit_install() -> dict[str, Any]:
    """Install pre-commit hooks, and remove `post-merge`/`post-checkout` if present.

    The install line is deliberately bare. `.pre-commit-config.yaml` declares
    `default_install_hook_types`, so a bare `pre-commit install` installs every
    declared type — including `commit-msg`, which carries conventional-commit
    validation and the branch/issue check (#741).

    This used to enumerate `post-merge` and `post-checkout` explicitly. Those
    lines were redundant once the config declared the set, and worse than
    redundant: `commit-msg` was never added to them, so the enumeration
    described a hook set that was no longer the hook set, and the next person to
    add a type would have followed the pattern and silently changed nothing.
    The config is the single source; `tests/template/test_doit_git.py` holds the
    two to each other.

    The uninstall is new in #1033. `pre-commit install` only adds the hook
    types the config currently declares — it does not remove a type that used
    to be declared and no longer is. A repo that ran this task before #1033
    still has `post-merge`/`post-checkout` on disk, and either one is
    config-from-the-branch: it reads `.pre-commit-config.yaml` from whatever
    is checked out, so an untrusted branch can replace the hook with its own.
    `pre-commit uninstall` on a type that was never installed is a no-op that
    exits 0, so this is safe to run unconditionally on every repo.
    """
    return {
        "actions": [
            "uv run pre-commit install",
            "uv run pre-commit uninstall -t post-checkout -t post-merge",
        ],
        "title": title_with_actions,
    }


def task_pre_commit_run() -> dict[str, Any]:
    """Run pre-commit on all files."""
    return {
        "actions": ["uv run pre-commit run --all-files"],
        "title": title_with_actions,
    }


def _main_checkout() -> Path:
    """Return the main checkout's root, also when run from a linked worktree.

    ``git worktree list`` always lists the main worktree first.
    """
    result = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    return Path(result.stdout.splitlines()[0].removeprefix("worktree "))


def worktree_for_branch(branch: str) -> Path | None:
    """Return the linked worktree that has *branch* checked out, or ``None``.

    The main checkout is never returned. ``gh pr merge --delete-branch``
    handles a branch checked out there (#863).
    """
    result = subprocess.run(
        ["git", "worktree", "list", "--porcelain"],
        capture_output=True,
        text=True,
        check=True,
    )
    # One block per worktree, separated by a blank line. The first block is the
    # main checkout.
    for block in result.stdout.split("\n\n")[1:]:
        lines = block.splitlines()
        if f"branch refs/heads/{branch}" in lines:
            return Path(lines[0].removeprefix("worktree "))
    return None


def _project_rebuildable(pyproject: Path) -> tuple[str, ...]:
    """Return the extra rebuildable names *pyproject* lists, or ``()`` when it lists none.

    Read from ``[tool.pyproject-template.worktree].rebuildable`` (#1238). A missing
    file, table or key means ``()``.

    Raises:
        ValueError: The file is not valid TOML, or the setting is not a list of
            acceptable names. The message names the file and the key.
    """
    key = "[tool.pyproject-template.worktree].rebuildable"
    try:
        with pyproject.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        return ()
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise ValueError(f"could not read {pyproject}: {exc}") from exc

    table: Any = data.get("tool", {})
    for part in ("pyproject-template", "worktree"):
        if not isinstance(table, dict):
            raise ValueError(f"{pyproject}: {key}: the parent of '{part}' is not a table")
        table = table.get(part, {})
    if not isinstance(table, dict):
        raise ValueError(f"{pyproject}: [tool.pyproject-template.worktree] is not a table")
    if "rebuildable" not in table:
        return ()
    names = table["rebuildable"]
    if not isinstance(names, list):
        raise ValueError(f"{pyproject}: {key} must be a list of names")
    for name in names:
        if not isinstance(name, str) or not name:
            raise ValueError(f"{pyproject}: {key}: {name!r} is not a non-empty string")
        if "/" in name or "\\" in name or name in (".", ".."):
            raise ValueError(f"{pyproject}: {key}: {name!r} must be one name, not a path")
        if any(fnmatch(protected, name) for protected in _PROTECTED_NAMES):
            raise ValueError(
                f"{pyproject}: {key}: {name!r} would match a name that holds files "
                f"that cannot be rebuilt ({', '.join(_PROTECTED_NAMES)})"
            )
    return tuple(names)


def _worktree_leftovers(worktree: Path, extra: tuple[str, ...] = ()) -> list[str]:
    """Return the ``git status`` lines for files that removing *worktree* would affect.

    ``git worktree remove`` refuses modified and untracked files, and deletes
    ignored ones. So every line counts, except ignored files that can be rebuilt,
    which includes the project's *extra* names.
    """
    status = subprocess.run(
        ["git", "-C", str(worktree), "status", "--porcelain", "--ignored"],
        capture_output=True,
        text=True,
        check=True,
    )
    leftovers = []
    for line in status.stdout.splitlines():
        entry = line[3:]
        if line.startswith("!! ") and _is_rebuildable(PurePosixPath(entry.rstrip("/")).name, extra):
            continue
        if line.startswith("!! ") and entry.endswith("/"):
            # git collapses an ignored directory into one entry, so judge it by
            # what it holds: `tmp/agents/` with only `__pycache__` loses nothing (#1112).
            leftovers += [f"!! {path}" for path in _unrebuildable_files(worktree, entry, extra)]
            continue
        leftovers.append(line)
    return leftovers


def _unescape_mountinfo(field: str) -> str:
    """Decode the octal escapes (``\\040``, ``\\011``, ``\\012``, ``\\134``) in a mountinfo path."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), field)


def _worktree_mounts(worktree: Path) -> list[str]:
    """Return the mount points at or below *worktree*, sorted.

    ``git worktree remove`` deletes the files inside a mount before it fails
    with ``Device or resource busy``, and on a read-write network mount those
    deletions reach the remote machine (#1212). This does not rely on
    ``git status``, which never descends into a rebuildable directory and does
    not notice a mount in the others.

    Linux reads ``/proc/self/mountinfo``. Where it is absent, the whole
    worktree is walked, rebuildable directories included, with
    ``os.path.ismount``; neither a mount nor a symlinked directory is entered.
    That walk misses a bind mount of a directory on the same filesystem, which
    ``ismount`` cannot tell from a plain directory; a network mount such as
    sshfs or NFS is on its own device, so it is found.
    """
    resolved = worktree.resolve()
    try:
        text = _MOUNTINFO.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return _walk_for_mounts(resolved)
    found = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 5:
            continue
        mount = Path(_unescape_mountinfo(fields[4]))
        if mount == resolved or mount.is_relative_to(resolved):
            found.append(str(mount))
    return sorted(found)


def _walk_for_mounts(resolved: Path) -> list[str]:
    """Find mount points under *resolved* with ``os.path.ismount``, for hosts without mountinfo."""
    found = []
    if os.path.ismount(resolved):
        return [str(resolved)]
    for root, dirs, _files in os.walk(resolved):
        keep = []
        for d in dirs:
            path = Path(root) / d
            if path.is_symlink():
                continue
            if os.path.ismount(path):
                found.append(str(path))
                continue
            keep.append(d)
        dirs[:] = keep
    return sorted(found)


def _is_rebuildable(name: str, extra: tuple[str, ...] = ()) -> bool:
    """Whether a file or directory called *name* is one the tooling can rebuild.

    *extra* adds the project's own names to the built-in ones.
    """
    return any(fnmatch(name, p) for p in (*_REBUILDABLE_IGNORED, *extra))


def _unrebuildable_files(worktree: Path, directory: str, extra: tuple[str, ...] = ()) -> list[str]:
    """Return the files under ignored *directory* that are not rebuildable, worktree-relative.

    A rebuildable directory is not descended into, so nothing under it counts.
    """
    found = []
    for root, dirs, files in os.walk(worktree / directory):
        relative = PurePosixPath(Path(root).relative_to(worktree).as_posix())
        # os.walk does not follow a symlinked directory; list it rather than skip it.
        links = [d for d in dirs if (Path(root) / d).is_symlink()]
        found += [str(relative / n) for n in files + links if not _is_rebuildable(n, extra)]
        dirs[:] = [d for d in dirs if d not in links and not _is_rebuildable(d, extra)]
    return sorted(found)


def _branch_tip(branch: str) -> str:
    """Return the commit *branch* points at, or ``""`` if there is no such branch."""
    result = subprocess.run(
        ["git", "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
        capture_output=True,
        text=True,
        check=False,
    )
    return result.stdout.strip()


def _remove_empty_parents(worktree: Path, stop: Path) -> None:
    """Remove the directories *worktree* leaves empty, up to but not including *stop*."""
    for parent in worktree.parents:
        if parent.resolve() == stop.resolve():
            return
        try:
            parent.rmdir()
        except OSError:  # not empty: another worktree is still there
            return


def _print_manual_removal(
    root: Path, worktree: Path, branch: str, merged_head: str, console: Console
) -> None:
    """Print the commands that remove *worktree* and *branch* by hand."""
    tip = _branch_tip(branch)
    console.print("[bold]To remove it, from the main checkout:[/bold]")
    console.print(verbatim(f"  cd {root}"), soft_wrap=True)
    console.print(verbatim(f"  git worktree remove {worktree}"), soft_wrap=True)
    if tip and tip == merged_head:
        console.print(verbatim(f"  git branch -D {branch}"), soft_wrap=True)
    elif tip:
        _warn_branch_moved(branch, tip, merged_head, console)


def remove_merged_worktree(worktree: Path, branch: str, merged_head: str, console: Console) -> None:
    """Remove a merged PR's worktree and local branch, or print how to (#863).

    Only a worktree under ``worktrees/`` is removed, and only when git would not
    refuse and no ignored file other than a rebuildable one would be deleted
    with it. The branch is deleted only if it points at *merged_head*, the
    commit the PR merged: a squash merge needs ``git branch -D``, which would
    otherwise drop a commit that was never pushed.

    Args:
        worktree: The linked worktree that has *branch* checked out.
        branch: The PR's head branch.
        merged_head: The PR's head commit when it merged.
        console: Rich console for output.
    """
    root = _main_checkout()
    managed = root / WORKTREES_DIR
    if not worktree.resolve().is_relative_to(managed.resolve()):
        console.print(
            verbatim(
                f"{branch} is checked out in {worktree}, which `doit worktree_create` did not "
                "create. Left the worktree and the branch in place.",
                "yellow",
            ),
            soft_wrap=True,
        )
        return

    tip = _branch_tip(branch)
    inside = Path.cwd().resolve().is_relative_to(worktree.resolve())
    try:
        extra = _project_rebuildable(root / "pyproject.toml")
    except ValueError as exc:
        console.print(verbatim(f"Left {worktree} in place. {exc}", "yellow"), soft_wrap=True)
        _print_manual_removal(root, worktree, branch, merged_head, console)
        return
    leftovers = _worktree_leftovers(worktree, extra)
    mounts = _worktree_mounts(worktree)
    if inside or leftovers or mounts:
        if inside:
            console.print(
                "[yellow]This task runs inside the worktree, so it cannot remove it.[/yellow]"
            )
        if leftovers:
            console.print(
                verbatim(
                    f"Left {worktree} in place. `git worktree remove` refuses modified and "
                    "untracked files, and deletes ignored ones:",
                    "yellow",
                ),
                soft_wrap=True,
            )
            for line in leftovers:
                console.print(verbatim(f"  {line}"), soft_wrap=True)
        if mounts:
            console.print(
                verbatim(
                    f"Left {worktree} in place. `git worktree remove` deletes the files inside "
                    "a mount before it fails, on the remote machine too for a network mount. "
                    "Unmount these first:",
                    "yellow",
                ),
                soft_wrap=True,
            )
            for mount in mounts:
                console.print(verbatim(f"  {mount}"), soft_wrap=True)
        _print_manual_removal(root, worktree, branch, merged_head, console)
        return

    try:
        subprocess.run(
            ["git", "worktree", "remove", str(worktree)],
            capture_output=True,
            text=True,
            check=True,
        )
    except subprocess.CalledProcessError as e:
        console.print(
            verbatim(f"git worktree remove failed: {(e.stderr or '').strip()}", "yellow"),
            soft_wrap=True,
        )
        return
    console.print(verbatim(f"Removed worktree {worktree}", "green"), soft_wrap=True)
    _remove_empty_parents(worktree, managed)

    if tip and tip == merged_head:
        subprocess.run(["git", "branch", "-D", branch], capture_output=True, text=True, check=True)
        console.print(f"[green]Deleted local branch {branch}[/green]")
    elif tip:
        _warn_branch_moved(branch, tip, merged_head, console)


def _warn_branch_moved(branch: str, tip: str, merged_head: str, console: Console) -> None:
    """Say why *branch* was kept: it no longer points at the commit the PR merged."""
    console.print(
        f"[yellow]Kept local branch {branch}: it is at {tip[:7]}, but the PR merged "
        f"{merged_head[:7] or 'an unknown commit'}. Delete it with `git branch -D {branch}` "
        "once nothing on it is needed.[/yellow]",
        soft_wrap=True,
    )


def task_worktree_create() -> dict[str, Any]:
    """Create a git worktree in ``worktrees/<branch>`` with its own environment.

    The branch starts from a freshly fetched ``origin/main`` with no upstream,
    so ``doit pr_create`` pushes it. ``uv sync --all-extras --dev`` then builds the
    worktree's own ``.venv`` with ``VIRTUAL_ENV`` unset: an inherited
    ``VIRTUAL_ENV`` names the main checkout's environment, which a worktree
    must neither use nor change (#854).

    Examples:
        doit worktree_create --branch=feat/42-add-export
    """

    def create_worktree(branch: str | None = None) -> None:
        # soft_wrap leaves wrapping to the terminal. Otherwise Rich breaks lines at
        # 80 columns when output is not a tty, splitting a path in a command to
        # paste, or git's own error message.
        console = Console(soft_wrap=True)
        if not branch:
            console.print("[red]--branch is required, e.g. --branch=feat/42-add-export[/red]")
            sys.exit(1)

        # A valid branch name cannot start with "/" or contain "..", so the
        # worktree path below stays inside worktrees/.
        valid = subprocess.run(
            ["git", "check-ref-format", "--branch", branch],
            capture_output=True,
            text=True,
            check=False,
        )
        if valid.returncode != 0:
            console.print(verbatim(f"Not a valid branch name: {branch}", "red"))
            sys.exit(1)

        root = _main_checkout()
        path = root / WORKTREES_DIR / branch

        try:
            subprocess.run(
                ["git", "fetch", "origin", "main"],
                capture_output=True,
                text=True,
                check=True,
            )
        except subprocess.CalledProcessError as e:
            stderr = (e.stderr or "").strip()
            console.print(verbatim(f"Warning: `git fetch origin main` failed: {stderr}", "yellow"))
            console.print("[yellow]Branching from the last fetched origin/main.[/yellow]")

        try:
            subprocess.run(
                ["git", "worktree", "add", "--no-track", "-b", branch, str(path), "origin/main"],
                capture_output=True,
                text=True,
                check=True,
            )
        except subprocess.CalledProcessError as e:
            console.print(verbatim(f"git worktree add failed: {(e.stderr or '').strip()}", "red"))
            sys.exit(1)
        console.print(verbatim(f"Created {path} on {branch}, from origin/main.", "green"))

        env = {key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"}
        # A user-set relative UV_CACHE_DIR is resolved here, before uv runs in the
        # worktree, so it keeps pointing at this checkout's cache instead of a
        # new, empty one inside the worktree. Unset, uv uses its shared default.
        if "UV_CACHE_DIR" in env:
            env["UV_CACHE_DIR"] = str(Path(env["UV_CACHE_DIR"]).resolve())
        try:
            run_streamed(["uv", "sync", "--all-extras", "--dev"], env=env, cwd=path)
        except subprocess.CalledProcessError:
            console.print("[red]uv sync failed. The worktree exists; to retry, run in it:[/red]")
            console.print("  uv sync --all-extras --dev")
            sys.exit(1)

        console.print()
        console.print("[bold]Work there through uv run, which uses the worktree's .venv:[/bold]")
        console.print(verbatim(f"  cd {path}"))
        console.print("  uv run doit code_check")
        console.print(
            "[dim]Never pass --active: it installs the worktree into the main .venv.[/dim]"
        )
        console.print(
            "[bold]Merge its PR from the main checkout, which removes the worktree:[/bold]"
        )
        console.print(verbatim(f"  cd {root}"))
        console.print("  uv run doit pr_merge --pr=<number>")
        console.print("[bold]To remove it without merging:[/bold]")
        console.print(verbatim(f"  git worktree remove {path}"))

    return {
        "actions": [create_worktree],
        "params": [
            {
                "name": "branch",
                "long": "branch",
                "default": None,
                "help": "Branch to create, e.g. feat/42-add-export",
            },
        ],
        "title": title_with_actions,
    }

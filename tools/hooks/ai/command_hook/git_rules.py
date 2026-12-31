"""Git rules: pushes, branch deletes and merges on a protected branch."""

import os
from collections.abc import Callable

from .commands import (
    _GIT_GLOBAL_OPTS_WITH_VALUE,
    _command_args,
    _command_start_indices,
    _cwd_moved,
    _git_subcommand_index,
    _has_dotdot,
    _normalise_command_words,
)
from .lexer import _DYNAMIC_CHARS, _SHELL_OPERATORS, _structural_tokens

# Where the ``git`` at a token index runs: ``(branch, unresolved_reason)``. The entry file
# passes its own ``_branch_where_git_runs``, which tests patch and which reads the payload
# directory.
BranchAt = Callable[[list[str], int, int], tuple[str | None, str | None]]


# Protected branches - operations on these require extra scrutiny
PROTECTED_BRANCHES = {"main", "master"}

# Force push flags (matched as exact token OR as prefix before "=")
FORCE_PUSH_FLAGS = {"--force", "-f", "--force-with-lease"}


def _normalize_branch_ref(token: str) -> str:
    """Return the destination branch name from a git refspec token.

    Strips a leading ``+`` (force-push marker), takes the last segment after
    ``:`` (the *destination* side of a refspec — ``src:dst`` pushes local
    ``src`` to remote ``dst``), then takes the last segment after ``/``
    (strip remote or ``refs/heads/`` prefix).

    Examples::

        "HEAD:main"           -> "main"
        "+main"               -> "main"
        "main:feature"        -> "feature"
        "HEAD:refs/heads/dev" -> "dev"
        "origin/main"         -> "main"
        "main"                -> "main"
    """
    if token.startswith("+"):
        token = token[1:]
    # Take destination side of refspec (last segment after ":")
    token = token.split(":")[-1]
    # Strip remote/refs prefix (last segment after "/")
    token = token.split("/")[-1]
    return token


def _git_command_dir(
    tokens: list[str], git_idx: int, sub: int, start_dir: str | None
) -> tuple[str | None, bool]:
    """Return ``(directory, unresolved)``: where the ``git`` at *git_idx* runs (#1280).

    The start is the payload ``cwd`` (else the hook process's directory). Only an
    unconditional ``cd <path>`` chain from the command start, each ``cd`` joined
    to the next command by ``&&`` or ``;``, is followed; a ``cd`` anywhere else,
    or any other token between the command start and ``git`` in a prefix that
    contains a ``cd``, fails closed. Each such ``cd`` and each ``-C``
    option before the subcommand at *sub* is applied in order; an absolute path
    resets. ``directory`` is ``None`` when nothing moves the directory, so the
    caller uses the default.

    Fails closed (``unresolved``): a ``cd`` with no, an empty, a dynamic
    (``$``, backtick, glob), ``~``, ``-`` or ``..`` path, a ``cd`` not joined by
    ``&&`` or ``;`` or inside a group, a ``cd`` word that is not a plain command
    start (``builtin cd``, ``command cd``), a relative ``cd`` while ``CDPATH``
    is set or named in the command, ``pushd``/``popd``, a wrapper option such
    as ``env -C``, a ``-C`` value of those kinds, ``--git-dir``,
    ``--work-tree``, ``--namespace`` or a ``GIT_*`` word before ``git`` (the
    repository is not the directory's), or a directory that does not exist or
    cannot be entered.
    """
    if _cwd_moved(tokens, git_idx, ignore_cd=True):
        return None, True
    if any("GIT_" in t for t in tokens[:git_idx]):
        return None, True
    cdpath = bool(os.environ.get("CDPATH")) or any("CDPATH" in t for t in tokens[:git_idx])
    # (path, is_cd): a relative `cd` may go through CDPATH, a `git -C` never does
    steps: list[tuple[str, bool]] = []
    starts = set(_command_start_indices(tokens[:git_idx])) if git_idx else set()
    has_cd = False
    for i in range(git_idx):
        if tokens[i].strip(";&|(){}") == "cd":
            if tokens[i] != "cd" or i not in starts:
                return None, True
            has_cd = True
    # only an unconditional `cd <path> (&&|;)` chain from the command start is
    # followed; any other token before `git` in a `cd`-bearing prefix fails closed
    i = 0
    while has_cd and i < git_idx:
        if tokens[i] != "cd" or i not in starts:
            return None, True
        j = i + 1
        while j < git_idx and tokens[j] in {"-P", "-L", "-e", "-@", "--"}:
            j += 1
        if j >= git_idx or tokens[j] in _SHELL_OPERATORS:
            return None, True
        # the shlex tokens keep a spaced `;` on the path: `cd X; git` is `X;`
        if len(tokens[j]) > 1 and tokens[j].endswith(";") and not tokens[j].endswith(";;"):
            steps.append((tokens[j][:-1], True))
            i = j + 1
            continue
        if j + 1 >= len(tokens) or tokens[j + 1] not in {"&&", ";"}:
            return None, True
        steps.append((tokens[j], True))
        i = j + 2
    opts = tokens[git_idx + 1 : sub]
    k = 0
    while k < len(opts):
        t = opts[k]
        k += 1
        if t.split("=", 1)[0] in {"--git-dir", "--work-tree", "--namespace"}:
            return None, True
        value: str | None = None
        if t == "-C":
            value = opts[k] if k < len(opts) else ""
            k += 1
        elif t.startswith("-C"):
            value = t[2:]
        elif t in _GIT_GLOBAL_OPTS_WITH_VALUE:
            k += 1
        if value is not None:
            steps.append((value, False))
    if not steps:
        return None, False
    # os.path, not posixpath: the directory is checked on this host's filesystem
    base = start_dir if start_dir is not None else os.getcwd()
    path = base
    for step, is_cd in steps:
        if (
            not step
            or step == "-"
            or step.startswith("~")
            or any(c in _DYNAMIC_CHARS for c in step)
            or "`" in step
            or _has_dotdot(step)
            or (is_cd and cdpath and not os.path.isabs(step) and not step.startswith("./"))
        ):
            return None, True
        path = os.path.join(path, step)
        if is_cd and not os.access(path, os.X_OK):
            return None, True
    path = os.path.normpath(path)
    if not os.path.isdir(path):
        return None, True
    # a path that lands back on the start moves nothing (``git -C .``)
    return (None if path == os.path.normpath(base) else path), False


def check_push_to_protected(tokens: list[str], branch_at: BranchAt) -> tuple[bool, str]:
    """
    Check if command is a push (regular or force) while on a protected branch.

    Blocks any git push when the current branch is a protected branch.
    Force pushes to protected branches are also blocked even from feature branches.

    Scans all positions to handle chained commands (e.g., git status; git push --force).
    Handles git global options (e.g., ``git -C /path push ...``).
    Handles refspec forms (e.g., ``HEAD:main``, ``+main``).

    Tokens beginning with ``:`` are deletion refspecs — they are owned by
    ``check_delete_protected_branch`` and skipped here to preserve correct
    block-reason messages.
    """
    tokens_lower = [t.lower() for t in tokens]

    # Must be a git push command (not git stash push, etc.)
    if "git" not in tokens_lower or "push" not in tokens_lower:
        return False, ""

    # Find ALL positions where git + push appear as a pair
    for git_idx in range(len(tokens_lower) - 1):
        if tokens_lower[git_idx] != "git":
            continue

        # Resolve subcommand index, skipping git global options
        subcommand_idx = _git_subcommand_index(tokens, git_idx)
        if subcommand_idx is None:
            continue
        if tokens_lower[subcommand_idx] != "push":
            continue

        # Determine the end of this git push command (next git/doit/gh/uv token or end)
        cmd_end = len(tokens)
        for j in range(subcommand_idx + 1, len(tokens_lower)):
            if tokens_lower[j] in ("git", "doit", "gh", "uv"):
                cmd_end = j
                break
        cmd_tokens = tokens[git_idx:cmd_end]

        # Check if any force flag is present (prefix-aware for --force-with-lease=<ref>)
        has_force_flag = any(
            t == flag or t.startswith(flag + "=") for t in cmd_tokens for flag in FORCE_PUSH_FLAGS
        )

        # Look for branch name in tokens after 'push'.
        # Skip flags (tokens starting with -) and deletion refspecs (start with :).
        after_push = [
            t
            for t in tokens[subcommand_idx + 1 : cmd_end]
            if not t.startswith("-") and not t.startswith(":")
        ]

        # Check if explicitly pushing to a protected branch via refspec or branch name
        for token in after_push:
            branch = _normalize_branch_ref(token)
            if branch.lower() in PROTECTED_BRANCHES:
                action = "Force push" if has_force_flag else "Push"
                return True, f"{action} to protected branch '{branch}'"

        # Check if currently on a protected branch (catches bare `git push`)
        bare_push = (
            not after_push
            or (len(after_push) == 1 and after_push[0] == "origin")
            or any(t.lstrip("+") in {"HEAD", "@"} for t in after_push[1:])
        )
        current_branch, unresolved = (
            branch_at(tokens, git_idx, subcommand_idx) if bare_push else (None, None)
        )
        if unresolved is not None:
            action = "Force push" if has_force_flag else "Push"
            return True, f"{action} without a branch: {unresolved}"
        if current_branch and current_branch.lower() in PROTECTED_BRANCHES and bare_push:
            action = "Force push" if has_force_flag else "Push"
            return True, (
                f"{action} while on protected branch '{current_branch}'. "
                f"Create a feature branch first"
            )

        # Force push without explicit branch from a feature branch — block as safety
        if has_force_flag and (
            not after_push or (len(after_push) == 1 and after_push[0] == "origin")
        ):
            return True, "Force push without explicit branch (could affect protected branch)"

    return False, ""


def check_delete_protected_branch(tokens: list[str]) -> tuple[bool, str]:
    """
    Check if command deletes a protected branch (local or remote).

    Catches:
    - git push origin --delete main
    - git push origin :main
    - git branch -D main
    - git branch -d main

    Scans all positions to handle chained commands (e.g., git log; git push origin --delete main).
    """
    tokens_lower = [t.lower() for t in tokens]

    # Scan for all git token positions
    for git_idx in range(len(tokens_lower)):
        if tokens_lower[git_idx] != "git":
            continue

        subcommand_idx = _git_subcommand_index(tokens, git_idx)
        if subcommand_idx is None:
            continue

        subcommand = tokens_lower[subcommand_idx]

        # Determine the end of this git command (next command root or end)
        cmd_end = len(tokens)
        for j in range(subcommand_idx + 1, len(tokens_lower)):
            if tokens_lower[j] in ("git", "doit", "gh", "uv"):
                cmd_end = j
                break
        cmd_tokens = tokens[git_idx:cmd_end]
        cmd_tokens_lower = tokens_lower[git_idx:cmd_end]

        # Check for remote branch deletion: git push origin --delete main
        if subcommand == "push" and "--delete" in cmd_tokens_lower:
            for token in cmd_tokens:
                if token.lower() in PROTECTED_BRANCHES:
                    return True, f"Deleting protected remote branch '{token}'"

        # Check for remote branch deletion with colon syntax: git push origin :main
        if subcommand == "push":
            for token in cmd_tokens:
                if not token.startswith(":"):
                    continue
                branch = _normalize_branch_ref(token[1:])
                if branch.lower() in PROTECTED_BRANCHES:
                    return True, f"Deleting protected remote branch '{branch}'"

        # Check for local branch deletion: git branch -D main or git branch -d main
        if subcommand == "branch" and ("-d" in cmd_tokens_lower or "-D" in cmd_tokens):
            for token in cmd_tokens:
                if token.lower() in PROTECTED_BRANCHES:
                    return True, f"Deleting protected local branch '{token}'"

    return False, ""


def check_merge_to_protected(command: str, branch_at: BranchAt) -> tuple[bool, str]:
    """
    Check if command is a merge that would create a merge commit on a protected branch.

    Protected branches often require linear history (no merge commits).
    Blocks `git merge` on protected branches unless that merge passes --ff-only.

    Every ``git merge`` in the command is judged on its own; the command is
    allowed only once all of them have been checked (#1311).

    Each ``git`` token's own subcommand decides whether it is a merge, and
    ``--ff-only`` counts only up to the end of that command. Matching the words
    anywhere on the line refused read-only commands such as
    ``git log --grep merge`` and let ``git merge x; echo --ff-only`` through (#894).

    Takes *command* with its heredoc bodies already removed (``check_command``
    passes the result of :func:`_without_heredoc_bodies`) rather than the
    shared ``tokenize()`` tokens: ``tokenize()`` treats a newline as whitespace
    and reads a ``#`` comment as arguments, either of which would let a
    ``--ff-only`` on the next line, or in a trailing comment, count for the
    ``git merge`` before it (#1007, gap 5). An unstripped heredoc body is worse
    -- an unbalanced quote inside it can swallow every command after its
    terminator, hiding a real ``git merge`` from this scan entirely (#1011,
    gap 3).
    """
    tokens = _normalise_command_words(_structural_tokens(command))
    tokens_lower = [t.lower() for t in tokens]

    for git_idx in range(len(tokens_lower)):
        if tokens_lower[git_idx] != "git":
            continue
        subcommand_idx = _git_subcommand_index(tokens, git_idx)
        if subcommand_idx is None or tokens_lower[subcommand_idx] != "merge":
            continue
        # Allow a fast-forward-only merge (no merge commit)
        args = _command_args(tokens_lower, subcommand_idx + 1)
        # dash ends the command at `&>f`, so a flag after it is not the merge's
        if "--ff-only" in args[: next((i for i, a in enumerate(args) if a[:2] == "&>"), None)]:
            continue

        # Check if we're on a protected branch
        current_branch, unresolved = branch_at(tokens, git_idx, subcommand_idx)
        if unresolved is not None:
            return True, f"Merge without --ff-only: {unresolved}"
        if current_branch and current_branch.lower() in PROTECTED_BRANCHES:
            return True, (
                f"Merge on protected branch '{current_branch}' would create merge commit. "
                f"Use --ff-only for fast-forward merge, or merge via PR"
            )
        # This merge is on a non-protected branch; judge the next one too.
        continue

    return False, ""

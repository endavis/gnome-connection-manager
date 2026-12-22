"""Destructive commands: dangerous flags and sequences, `rm`, `git clean`, commits, PR merges."""

import posixpath
import re
from pathlib import Path

from .commands import (
    _ASSIGNMENT_RE,
    _ENV_OPTS_WITH_VALUE,
    _command_args,
    _command_start_indices,
    _git_subcommand_index,
)

# Dangerous flags that must appear as exact standalone tokens
DANGEROUS_FLAGS = {
    "--admin": "Bypasses branch protection rules",
    "--no-verify": "Skips pre-commit/pre-push hooks",
    "--hard": "Hard reset - can lose uncommitted changes",
}

# Dangerous token sequences (checked in order)
# Format: (token_sequence, description)
DANGEROUS_SEQUENCES = [
    (["rm", "-rf", "/"], "Destructive: removes root filesystem"),
    (["rm", "-rf", "~"], "Destructive: removes home directory"),
    (["sudo", "rm"], "Privileged deletion"),
]


def check_dangerous_flags(tokens: list[str]) -> tuple[bool, str]:
    """
    Check if any dangerous flag appears as a standalone token.

    A flag in a quoted argument value (e.g., -m "--admin mentioned")
    becomes part of a larger token and won't match.
    """
    for token in tokens:
        if token in DANGEROUS_FLAGS:
            return True, DANGEROUS_FLAGS[token]
    return False, ""


def check_dangerous_sequences(tokens: list[str]) -> tuple[bool, str]:
    """
    Check if dangerous token sequences appear in the command.

    Looks for consecutive tokens matching dangerous patterns.
    """
    tokens_lower = [t.lower() for t in tokens]

    for sequence, reason in DANGEROUS_SEQUENCES:
        seq_len = len(sequence)
        for i in range(len(tokens_lower) - seq_len + 1):
            if tokens_lower[i : i + seq_len] == [s.lower() for s in sequence]:
                return True, reason
    return False, ""


# --- Destructive commands (#1426) -------------------------------------------
# Commands whose effect is hard to undo: recursive forced removal of the root,
# the home directory or the repository's `.git`, `git clean` with force,
# `git stash clear`, `git commit -n`, a `SKIP=` hook skip before `git commit` or
# `git push`, and a pull request merge through the REST endpoint.

# Wrapper words skipped to reach the command they run, mapped to the options
# of that wrapper that take a separate value.
_DESTRUCTIVE_WRAPPERS: dict[str, frozenset[str]] = {
    "env": _ENV_OPTS_WITH_VALUE,
    "command": frozenset(),
    "nice": frozenset({"-n", "--adjustment"}),
    "sudo": frozenset({"-u", "-g", "-h", "-p", "-C", "-D", "-R", "-T", "-U"}),
    "time": frozenset({"-f", "-o", "--format", "--output"}),
}

# `git commit` short options that take the rest of the cluster as their value,
# and those among them that take the next token when nothing follows in the cluster.
_COMMIT_SHORT_VALUE_LETTERS = frozenset("mFCctSu")
_COMMIT_SHORT_NEXT_VALUE_LETTERS = frozenset("mFCct")
# `git commit` long options with a separate value.
_COMMIT_LONG_OPTS_WITH_VALUE = frozenset(
    {
        "--message",
        "--file",
        "--reuse-message",
        "--reedit-message",
        "--template",
        "--author",
        "--date",
        "--cleanup",
        "--fixup",
        "--squash",
        "--trailer",
        "--pathspec-from-file",
    }
)

# `gh api` options that take a separate value.
_GH_API_OPTS_WITH_VALUE = frozenset(
    {
        "-f",
        "-F",
        "-H",
        "-q",
        "-t",
        "-p",
        "--field",
        "--raw-field",
        "--header",
        "--input",
        "--jq",
        "--template",
        "--hostname",
        "--cache",
        "--preview",
    }
)

# The REST endpoint that merges a pull request.
_PR_MERGE_ENDPOINT_RE = re.compile(r"(^|/)pulls/[^/]+/merge/?(\?.*)?$")


def _destructive_command_at(tokens: list[str], start: int) -> tuple[list[str], list[str]] | None:
    """Return ``(command words, assignments)`` for the command starting at *start*.

    Wrappers (``env``, ``command``, ``nice``, ``sudo``, ``time`` and their
    options) and ``NAME=value`` assignments are skipped; the assignments are
    returned. The command words begin with the effective command word and end
    at the next shell operator. ``None`` when only wrappers and assignments remain.
    """
    assignments: list[str] = []
    index = start
    while index < len(tokens):
        token = tokens[index]
        if _ASSIGNMENT_RE.match(token):
            assignments.append(token)
            index += 1
        elif token in _DESTRUCTIVE_WRAPPERS:
            value_opts = _DESTRUCTIVE_WRAPPERS[token]
            index += 1
            while index < len(tokens) and tokens[index].startswith("-"):
                index += 2 if tokens[index] in value_opts else 1
        else:
            break
    if index >= len(tokens):
        return None
    return _command_args(tokens, index), assignments


def _rm_target_reason(target: str) -> str:
    """Return why removing *target* is destructive, or "" when it is not."""
    path = target
    glob = path.endswith("/*")
    if glob:
        path = path[:-2]
    stripped = path.rstrip("/")
    if target.startswith("/") and not stripped:
        return "the root filesystem"
    homes = {"~", "$HOME", "${HOME}"}
    try:
        home = Path.home()
        homes.update({str(home).rstrip("/\\"), home.as_posix().rstrip("/")})
    except (RuntimeError, OSError):
        pass
    homes.discard("")
    if stripped in homes:
        return "the home directory"
    if not glob and target.rstrip("/") in homes:
        return "the home directory"
    repo_path = stripped
    while repo_path.startswith("./"):
        repo_path = repo_path[2:]
    if repo_path == ".git" or (repo_path.startswith("/") and repo_path.endswith("/.git")):
        return "the repository's .git"
    return ""


def _check_rm_destructive(words: list[str]) -> tuple[bool, str]:
    """Block ``rm`` that is recursive and forced on the root, home or ``.git``."""
    recursive = force = False
    targets: list[str] = []
    options_ended = False
    for word in words[1:]:
        if options_ended or not word.startswith("-") or word == "-":
            targets.append(word)
        elif word == "--":
            options_ended = True
        elif word.startswith("--"):
            recursive = recursive or word == "--recursive"
            force = force or word == "--force"
        else:
            recursive = recursive or any(c in "rR" for c in word[1:])
            force = force or "f" in word[1:]
    if not (recursive and force):
        return False, ""
    for target in targets:
        what = _rm_target_reason(target)
        if what:
            return True, f"Destructive: recursive forced removal of {what}. Ask the user to run it."
    return False, ""


def _check_git_clean(rest: list[str]) -> tuple[bool, str]:
    """Block ``git clean`` with force unless it is a dry run."""
    force = dry = False
    for word in rest:
        if word == "--":
            break
        if word.startswith("--"):
            force = force or word == "--force"
            dry = dry or word == "--dry-run"
        elif word.startswith("-") and len(word) > 1:
            force = force or "f" in word[1:]
            dry = dry or "n" in word[1:]
    if force and not dry:
        return (
            True,
            "Destructive: 'git clean' with force deletes untracked files. Ask the user to run it.",
        )
    return False, ""


def _commit_skips_hooks(rest: list[str]) -> bool:
    """Return True when the ``git commit`` options in *rest* include ``-n``."""
    index = 0
    while index < len(rest):
        word = rest[index]
        index += 1
        if word == "--":
            return False
        if word.startswith("--"):
            if word in _COMMIT_LONG_OPTS_WITH_VALUE:
                index += 1
        elif word.startswith("-") and len(word) > 1:
            for pos, letter in enumerate(word[1:], start=1):
                if letter == "n":
                    return True
                if letter in _COMMIT_SHORT_VALUE_LETTERS:
                    if pos == len(word) - 1 and letter in _COMMIT_SHORT_NEXT_VALUE_LETTERS:
                        index += 1
                    break
    return False


def _gh_api_pr_merge_put(args: list[str]) -> bool:
    """Return True for ``gh api`` with an explicit PUT to a pull request merge endpoint."""
    method = ""
    path = ""
    index = 1
    while index < len(args):
        word = args[index]
        index += 1
        if word in ("-X", "--method"):
            if index < len(args):
                method = args[index]
            index += 1
        elif word.startswith("--method="):
            method = word[len("--method=") :]
        elif word.startswith("-X") and not word.startswith("--"):
            method = word[2:]
        elif word in _GH_API_OPTS_WITH_VALUE:
            index += 1
        elif not word.startswith("-") and not path:
            path = word
    return method.upper() == "PUT" and bool(_PR_MERGE_ENDPOINT_RE.search(path))


def check_destructive_commands(tokens: list[str]) -> tuple[bool, str]:
    """Block destructive commands found at a command position.

    Covers ``rm`` recursive and forced on ``/``, the home directory or the
    repository's ``.git``; ``git clean`` with force; ``git stash clear``;
    ``git commit -n``; ``SKIP=<hooks>`` before ``git commit``/``git push``; and
    ``gh api -X PUT`` of a pull request merge endpoint. Anchored on command
    positions, so text that only mentions a command is not blocked.
    """
    for start in _command_start_indices(tokens):
        found = _destructive_command_at(tokens, start)
        if found is None:
            continue
        words, assignments = found
        if not words:
            continue
        name = posixpath.basename(words[0])
        if name == "rm":
            blocked, reason = _check_rm_destructive(words)
            if blocked:
                return True, reason
        elif name == "gh" and len(words) > 1 and words[1] == "api":
            if _gh_api_pr_merge_put(words[1:]):
                return True, "Use 'doit pr_merge' instead of merging through the REST endpoint."
        elif name == "git":
            sub = _git_subcommand_index(words, 0)
            if sub is None:
                continue
            subcommand, rest = words[sub], words[sub + 1 :]
            if subcommand == "clean":
                blocked, reason = _check_git_clean(rest)
                if blocked:
                    return True, reason
            elif subcommand == "stash" and rest[:1] == ["clear"]:
                return (
                    True,
                    "Destructive: 'git stash clear' drops every stash. Ask the user to run it.",
                )
            elif subcommand == "commit" and _commit_skips_hooks(rest):
                return True, "Skips pre-commit hooks (-n is --no-verify)."
            if subcommand in ("commit", "push") and any(
                a.startswith("SKIP=") and len(a) > len("SKIP=") for a in assignments
            ):
                return True, f"Skips pre-commit hooks (SKIP= before 'git {subcommand}')."
    return False, ""

"""Protected environment and settings files: the file tables, matchers and opt-in variable."""

import os
import re
import shlex
from pathlib import Path

from .lexer import _DYNAMIC_CHARS

# Env var name the human can set to allow AI to apply ready-to-merge
ALLOW_AI_READY_TO_MERGE_VAR = "ALLOW_AI_READY_TO_MERGE"

# Persistence-protected file basenames and path hints.
# Keys are basenames; values are optional required parent path fragments
# (if non-empty, the parent directory must contain that fragment).
ENV_PERSISTENCE_TARGETS: dict[str, str] = {
    ".bashrc": "",
    ".zshrc": "",
    ".profile": "",
    ".bash_profile": "",
    ".bash_login": "",
    ".zshenv": "",
    "config.fish": ".config/fish",
    ".envrc": "",
    ".envrc.local": "",
    # The source of the allowed `cp` below: writing it first, then copying,
    # would carry any content into `.envrc.local` (#1051).
    ".envrc.local.example": "",
    ".env": "",
    ".env.local": "",
    ".env.development": "",
    ".env.production": "",
    "copilot-hooks.json": "",
}

# Whole Bash commands that may write an ENV_PERSISTENCE_TARGETS file anyway.
# `.envrc` loads `.envrc.local` on every directory entry, so a confirmed write
# to it is blocked whatever its content, like `.envrc` (#1051). This project
# documents these agent-runnable writes to it (README, CONTRIBUTING.md,
# AI_SETUP.md), so they stay allowed. The whole command must match: a token
# list compares quoting-insensitively, and nothing before the write (such as a
# shell function shadowing `echo`) can change what it writes. For the same
# reason it applies only to the top-level command, never to a `bash -c` or
# heredoc payload, whose wrapper can export a function into it first.
_ALLOWED_ENV_PERSISTENCE_WRITES: frozenset[tuple[str, ...]] = frozenset(
    tuple(shlex.split(command))
    for command in (
        "cp .envrc.local.example .envrc.local",
        "echo 'export ENABLE_LSP_TOOL=1' >> .envrc.local",
    )
)

# The one allowed write whose source another command can swap out: `cp` is the
# sink for every git working-tree writer (`stash pop`, `apply`, `am`, `merge`,
# an alias ...), so it is allowed only while the example matches HEAD (#1061).
_ENVRC_EXAMPLE = ".envrc.local.example"


class _UnresolvedTarget(str):
    """Stand-in for a write target the hook could not work out (#1240).

    It carries the protected name ``_ENVRC_EXAMPLE`` so the matcher blocks it,
    but the type tells the caller the block is fail-closed, not a confirmed write.
    """


_UNRESOLVED_TARGET = _UnresolvedTarget(_ENVRC_EXAMPLE)
_ALLOWED_ENVRC_COPY: tuple[str, ...] = tuple(shlex.split(f"cp {_ENVRC_EXAMPLE} .envrc.local"))

# Settings files that are only protected when inside a known AI CLI config dir
_AI_CLI_SETTINGS_TARGETS: dict[str, set[str]] = {
    "settings.json": {".claude", ".gemini", ".copilot"},
    "settings.local.json": {".claude", ".gemini", ".copilot"},
    "config.toml": {".codex"},
}


def _env_truthy(name: str) -> bool:
    """Return True when env var *name* is set to a truthy value.

    Truthy values (case-insensitive): ``1``, ``true``, ``yes``, ``on``.
    All other values (including empty string) are falsy.
    """
    val = os.environ.get(name, "").strip().lower()
    return val in {"1", "true", "yes", "on"}


def _scan_dynamic_path(path_str: str) -> list[tuple[str, str | None]]:
    """Split *path_str* into ``(literal_char, None)`` / ``("", regex)`` parts.

    Each shell expansion becomes a wildcard part, so a caller can ask whether
    the path *could* expand to a protected name (#1055). Only ``$name``, ``*``
    and ``?`` are read exactly. Every other expansion -- ``${...}``,
    ``$(...)``, ``$'...'``, a special parameter, a backtick, ``[...]``,
    ``{...}``, a backslash left by quoting -- turns the rest of the path into
    one wildcard: their bash grammar (nesting, ``[]x]``, ANSI-C escapes) is
    too easy to parse differently from the shell, so fail closed instead.
    """
    parts: list[tuple[str, str | None]] = []
    i = 0
    n = len(path_str)
    while i < n:
        ch = path_str[i]
        if ch == "$" and i + 1 < n and (path_str[i + 1].isalpha() or path_str[i + 1] == "_"):
            j = i + 1
            while j < n and (path_str[j].isalnum() or path_str[j] == "_"):
                j += 1
            parts.append(("", ".*"))
            i = j
        elif ch == "*":
            parts.append(("", ".*"))
            i += 1
        elif ch == "?":
            parts.append(("", "."))
            i += 1
        elif ch in _DYNAMIC_CHARS:
            parts.append(("", ".*"))
            break
        else:
            parts.append((ch, None))
            i += 1
    return parts


def _matches_dynamic_env_persistence_target(path_str: str) -> bool:
    """Return True when *path_str*, with its shell expansions read as
    wildcards, could name an ``ENV_PERSISTENCE_TARGETS`` file (#1055).

    The hook sees the text of a write target, not what the shell makes of it,
    so ``>> ${f}al`` or ``>> .envrc.loca?`` slipped past the literal match.
    Fail closed: every expansion matches anything, so ``>> $f`` matches every
    target. A parent path holding an expansion may supply any fragment
    ``ENV_PERSISTENCE_TARGETS`` asks for. Only a path with an expansion is
    treated this way; a literal path is left to the literal match.
    """
    if not _DYNAMIC_CHARS & set(path_str):
        return False
    parts = _scan_dynamic_path(path_str.rstrip("/"))
    # The basename starts after the last literal "/" -- one inside an
    # expansion (`$(dirname $0)/x`) is part of that wildcard.
    split = 0
    for idx, (lit, rx) in enumerate(parts):
        if rx is None and lit == "/":
            split = idx + 1
    parent, base = parts[:split], parts[split:]
    if not base:
        return False
    pattern = re.compile("".join(re.escape(lit) if rx is None else rx for lit, rx in base))
    parent_dynamic = any(rx is not None for _, rx in parent)
    parent_text = "".join(lit for lit, rx in parent if rx is None)
    for name, fragment in ENV_PERSISTENCE_TARGETS.items():
        if pattern.fullmatch(name) and (not fragment or parent_dynamic or fragment in parent_text):
            return True
    return False


def _matches_env_persistence_target(path_str: str, *, dynamic: bool = False) -> bool:
    """Return True when *path_str* matches a bare ``ENV_PERSISTENCE_TARGETS``
    basename (+ optional parent-path fragment).

    With *dynamic*, a path whose shell expansions could spell such a name also
    matches (:func:`_matches_dynamic_env_persistence_target`, #1055). Only the
    Bash write check asks for it: a file-edit tool's path is not shell text.

    Split out from the former single-function ``_is_env_persistence_target``
    so the Bash write check can tell this category apart from
    ``_AI_CLI_SETTINGS_TARGETS``: a confirmed write to one of these -- a shell
    rc file, an env file, or ``copilot-hooks.json`` -- is blocked whatever its
    content, while a settings file still needs the literal var name (#1037,
    decision b).
    """
    if not path_str:
        return False

    try:
        # Expand ~ so ~/.bashrc comparisons work
        path = Path(path_str).expanduser()
    except (ValueError, RuntimeError):
        return False

    basename = path.name
    if basename not in ENV_PERSISTENCE_TARGETS:
        return dynamic and _matches_dynamic_env_persistence_target(path_str)

    fragment = ENV_PERSISTENCE_TARGETS[basename]
    if not fragment:
        return True
    # Fragment must appear in the parent path string
    if fragment in path.parent.as_posix():
        return True
    # ...or a parent expansion may supply it (`$HOME/.config/fi*/config.fish`)
    return dynamic and _matches_dynamic_env_persistence_target(path_str)


def _matches_ai_cli_settings_target(path_str: str) -> bool:
    """Return True when *path_str* matches an ``_AI_CLI_SETTINGS_TARGETS``
    file inside its allowed parent dir.

    These still require the literal var name on the Bash write path (#1037,
    decision b): ``cp .codex/config.toml ~/.codex/config.toml`` is a
    documented, legitimate setup step
    (``docs/development/AI_SETUP.md``), so blocking every write to
    ``config.toml`` whatever its content would break it.
    """
    if not path_str:
        return False

    try:
        # Expand ~ so ~/.config comparisons work
        path = Path(path_str).expanduser()
    except (ValueError, RuntimeError):
        return False

    allowed_parents = _AI_CLI_SETTINGS_TARGETS.get(path.name)
    if allowed_parents is None:
        return False
    return path.parent.name in allowed_parents


def _is_env_persistence_target(path_str: str, *, dynamic: bool = False) -> bool:
    """Return True when *path_str* points to a file that the AI must not use
    to persist the ``ALLOW_AI_READY_TO_MERGE`` env var.

    Checks:
    - Basename + optional parent-path fragment (ENV_PERSISTENCE_TARGETS)
    - AI CLI settings files only when the immediate parent dir is in the
      corresponding allow-list (_AI_CLI_SETTINGS_TARGETS)
    """
    return _matches_env_persistence_target(
        path_str, dynamic=dynamic
    ) or _matches_ai_cli_settings_target(path_str)

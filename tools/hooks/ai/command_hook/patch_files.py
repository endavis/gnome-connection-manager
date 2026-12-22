"""Patch files: the paths a patch file names, and the targets of ``git apply`` and ``patch``."""

import os
import posixpath
import re
import stat

from .commands import (
    _GIT_GLOBAL_OPTS_WITH_VALUE,
    _cwd_moved,
    _first_long_match,
    _git_subcommand_index,
    _has_dotdot,
    _is_first_command,
    _scan_command_words,
)
from .env_files import _UNRESOLVED_TARGET, _is_env_persistence_target
from .lexer import _DYNAMIC_CHARS

# Largest patch file the hook reads. A bigger one reads as unresolvable.
_PATCH_READ_LIMIT = 4 * 1024 * 1024

_C_QUOTE_SIMPLE = {
    "a": 7,
    "b": 8,
    "f": 12,
    "n": 10,
    "r": 13,
    "t": 9,
    "v": 11,
    '"': 34,
    "\\": 92,
}

_PATCH_HEADER_PREFIXES = (
    "--- ",
    "+++ ",
    "*** ",
    "Index: ",
    "rename from ",
    "rename to ",
    "copy from ",
    "copy to ",
)

# A transfer encoding other than 7bit/8bit/binary (including a folded or
# unrecognised one), or a multipart body, means git decodes the patch before
# reading it, so the raw header lines are not the real paths
_TRANSFER_ENCODING = re.compile(
    r"^content-transfer-encoding:(?![ \t]*(?:7bit|8bit|binary)[ \t]*(?:\r?\n(?![ \t])|\Z))"
    r"|^content-type:[ \t]*multipart",
    re.IGNORECASE | re.MULTILINE,
)


def _unquote_c_path(text: str) -> str | None:
    """Undo git's C-quoting of a path (``"a/\\303\\251"``).

    *text* is latin-1 decoded, so each character is one byte. A text that is
    not quoted is returned unchanged; a quoting that cannot be undone gives
    ``None``.
    """
    if not text.startswith('"'):
        return text
    if len(text) < 2 or not text.endswith('"'):
        return None
    body = text[1:-1]
    out = bytearray()
    i = 0
    while i < len(body):
        ch = body[i]
        if ch == '"':
            return None
        if ch != "\\":
            out.append(ord(ch) & 0xFF)
            i += 1
            continue
        i += 1
        if i >= len(body):
            return None
        ch = body[i]
        if ch in _C_QUOTE_SIMPLE:
            out.append(_C_QUOTE_SIMPLE[ch])
            i += 1
        elif ch in "0123":
            digits = body[i : i + 3]
            if len(digits) < 3 or any(d not in "01234567" for d in digits):
                return None
            out.append(int(digits, 8))
            i += 3
        else:
            return None
    return out.decode("utf-8", "replace")


def _patch_header_paths(data: bytes) -> list[str] | None:
    """Return the file paths a patch's header lines name, or ``None``.

    ``None`` means the paths cannot be told: a quoting that cannot be undone,
    or no header line at all (an empty file, an ed script, a series file).
    Reads ``diff --git``, ``---``/``+++``, ``***``, ``Index:`` and the rename
    and copy lines. Matching is deliberately wide: a hunk line that looks like
    a header adds a candidate, which can only block, never miss a write. A
    leading ``a/``, ``b/`` or ``-p N`` strip is not applied, because it never
    changes the basename and the unstripped path holds every parent fragment.
    """
    paths: list[str] = []
    for line in data.decode("latin-1").split("\n"):
        line = line.rstrip("\r")
        if line.startswith("diff --git "):
            # the only line naming the file in binary patches, mode changes
            # and pure renames: check the whole remainder and each piece
            rest = line[len("diff --git ") :]
            for piece in [rest, *rest.split()]:
                unquoted = _unquote_c_path(piece.strip())
                paths.append(unquoted if unquoted is not None else piece.strip('"'))
            continue
        for prefix in _PATCH_HEADER_PREFIXES:
            if line.startswith(prefix):
                rest = line[len(prefix) :]
                raw = rest.split("\t", 1)[0].strip()
                if not raw:
                    break
                unquoted = _unquote_c_path(raw)
                if unquoted is None:
                    return None
                paths.append(unquoted)
                # a name may also end at a space (a timestamp after a blank):
                # each piece is a candidate as well, which only widens the match
                paths.extend(piece.strip('"') for piece in rest.split() if piece != raw)
                break
    return paths or None


def _read_patch_paths(
    path: str, *, base_dir: str | None, mbox: bool, limit: int = _PATCH_READ_LIMIT
) -> list[str] | None:
    """Return the paths the patch file at *path* names, or ``None``.

    ``None`` means unresolvable: the file is not a regular file (a FIFO, a
    directory, ``/dev/stdin``), cannot be read, is over *limit*,
    names no path, or (with *mbox*) carries a transfer encoding git would
    decode first. The file is opened non-blocking so a FIFO cannot hang the
    hook.
    """
    full = posixpath.join(base_dir, path) if base_dir else path
    try:
        # O_NONBLOCK is POSIX only; Windows has no FIFOs to block on.
        # O_BINARY is Windows only: without it the file opens in text mode and
        # CRLF line endings are translated, so the bytes read back are fewer than
        # the size on disk and the size limit is applied to the wrong count.
        flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
        fd = os.open(full, flags)
    except OSError:
        return None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks: list[bytes] = []
        total = 0
        while total <= limit:
            chunk = os.read(fd, min(65536, limit + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
    except OSError:
        return None
    finally:
        os.close(fd)
    if total > limit:
        return None
    data = b"".join(chunks)
    if mbox and _TRANSFER_ENCODING.search(data.decode("latin-1")):
        return None
    return _patch_header_paths(data)


def _patch_source_targets(
    sources: list[tuple[str, str | None]],
    *,
    read_files: bool,
    cwd_moved: bool,
    mbox: bool,
    root: str | None,
) -> list[str]:
    """Return the protected paths the patch files in *sources* write.

    *sources* holds ``(path, base_dir)`` pairs. When the files cannot be read
    or trusted the targets are unresolvable and ``_ENVRC_EXAMPLE`` stands in
    for them, as in Pattern F, so the caller blocks. *root* is a
    ``--directory`` / ``-d`` prefix: both ``root/path`` and ``path`` are checked.
    """
    if not read_files or not sources:
        return [_UNRESOLVED_TARGET]
    named: list[str] = []
    for src, base_dir in sources:
        if any(c in _DYNAMIC_CHARS for c in src) or (
            base_dir is not None and any(c in _DYNAMIC_CHARS for c in base_dir)
        ):
            return [_UNRESOLVED_TARGET]
        absolute = posixpath.isabs(src) or (base_dir is not None and posixpath.isabs(base_dir))
        if cwd_moved and not absolute:
            return [_UNRESOLVED_TARGET]
        paths = _read_patch_paths(src, base_dir=base_dir, mbox=mbox)
        if paths is None:
            return [_UNRESOLVED_TARGET]
        named.extend(paths)
    hits: list[str] = []
    for path in named:
        for candidate in (
            (path, posixpath.normpath(posixpath.join(root, path))) if root else (path,)
        ):
            if _is_env_persistence_target(candidate):
                hits.append(candidate)
    return hits


# `git apply` and `git am` options that take a value (`-p` and `-C` also glued)
_GIT_PATCH_VALUE_OPTS = (
    "--exclude",
    "--include",
    "--whitespace",
    "--directory",
    "--build-fake-ancestor",
    "--patch-format",
    "--resolvemsg",
    "--quoted-cr",
    "--empty",
)
_GIT_PATCH_SHORT_VALUE = "pC"
# resolved last-one-wins, with their `--no-` forms
_GIT_APPLY_TOGGLES = ("--check", "--stat", "--numstat", "--summary", "--apply", "--unsafe-paths")
_GIT_AM_RESUME = ("--continue", "--resolved", "--skip", "--retry")
_GIT_AM_STOP = ("--abort", "--quit", "--show-current-patch")

# a redirect (`>out`, `2>&1`, `<in`) glued to a word on the `tokenize()` tokens
_GLUED_REDIRECT = re.compile(r"^\d*[<>&]")


def _split_stdin_sources(
    args: list[str], redirects: list[tuple[str, str]]
) -> tuple[list[str], list[str], bool, bool]:
    """Sort a command's arguments into operands and stdin sources.

    Returns ``(operands, stdin_files, stdin_unresolvable, has_output_redirect)``.
    A ``<`` redirect names a file; ``<<``, ``<<<``, ``<(`` and ``<&`` do not.
    """
    operands: list[str] = []
    stdin_files: list[str] = []
    unresolvable = False
    has_output = False
    for op, target in redirects:
        if "<" in op:
            if op == "<":
                stdin_files.append(target)
            else:
                unresolvable = True
        else:
            has_output = True
    for t in args:
        if _GLUED_REDIRECT.match(t):
            if t.startswith("<"):
                if t.startswith(("<<", "<(", "<&")):
                    unresolvable = True
                else:
                    stdin_files.append(t[1:])
            else:
                has_output = True
        else:
            operands.append(t)
    return operands, stdin_files, unresolvable, has_output


def _git_work_tree_root(tokens: list[str], git_idx: int, sub: int) -> tuple[str | None, bool]:
    """Return ``(root, unresolvable)``: where git writes a patch's paths (#1133).

    Fails closed: the root is *unresolvable* unless it is simple. Every ``-C``
    among the options before the subcommand is joined in order (an absolute one
    resets the directory), wherever it stands. The last ``--work-tree`` (else a
    literal ``GIT_WORK_TREE=<dir>`` assigned before ``git``) is then resolved
    against that final directory, and ``.`` segments are folded. Unresolvable:

    - a ``..`` segment in a ``-C``, ``--work-tree`` or ``GIT_WORK_TREE`` value;
    - a value with an expansion, an empty value, or ``GIT_WORK_TREE`` set any way
      but a literal assignment;
    - any other ``GIT_*`` word before ``git``, or ``-c``, ``--config-env`` or
      ``--git-dir``, which may move the work tree, unless a literal
      ``--work-tree`` or ``GIT_WORK_TREE`` names it (the git dir's config is
      not read);
    - a working directory moved before ``git`` (``cd``, ``pushd``, ``env -C``),
      unless an absolute ``--work-tree``, ``GIT_WORK_TREE`` or ``-C`` resets it.
    """
    env_tree: str | None = None
    moved = False
    for t in tokens[:git_idx]:
        if t.startswith("GIT_WORK_TREE="):
            env_tree = t.partition("=")[2]
        elif "GIT_WORK_TREE" in t:
            return None, True
        elif "GIT_" in t:
            moved = True
    cwd = ""
    tree: str | None = None
    opts = tokens[git_idx + 1 : sub]
    i = 0
    while i < len(opts):
        t = opts[i]
        i += 1
        # (option name, value) for the options that matter; else skip like
        # `_git_subcommand_index` does
        name, value = t, None
        if t in _GIT_GLOBAL_OPTS_WITH_VALUE:
            value = opts[i] if i < len(opts) else ""
            i += 1
        elif t.startswith("-C") or t.startswith("-c"):
            name, value = t[:2], t[2:]
        elif t.startswith("--") and "=" in t:
            name, _, value = t.partition("=")
        if name in {"-c", "--config-env", "--git-dir"}:
            moved = True
        elif name in {"-C", "--work-tree"}:
            if not value or any(c in _DYNAMIC_CHARS for c in value) or _has_dotdot(value):
                return None, True
            if name == "-C":
                cwd = posixpath.join(cwd, value)
            else:
                tree = value
    if tree is None and env_tree is not None:
        tree = env_tree
        if not tree or any(c in _DYNAMIC_CHARS for c in tree) or _has_dotdot(tree):
            return None, True
    if tree is None and moved:
        return None, True
    final = posixpath.join(cwd, tree) if tree is not None else cwd
    if _cwd_moved(tokens, git_idx) and (not posixpath.isabs(final) or final.startswith("~")):
        return None, True
    root = posixpath.normpath(final or ".")
    return (None if root == "." else root), False


def _git_patch_targets(
    tokens: list[str],
    git_idx: int,
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    read_files: bool = False,
) -> list[str]:
    """Return the protected paths a ``git apply`` / ``git am`` at *git_idx*
    would write (#1105).

    The patch files are read for their header paths (:func:`_patch_header_paths`),
    only when *read_files* is set and the command is the first of the line, at
    a literal path that the command has not moved. Anything the hook cannot
    resolve (stdin, an unreadable or encoded file, ``--unsafe-paths``,
    ``git am --continue``/``--skip``/``--retry``) adds ``_ENVRC_EXAMPLE`` as a
    stand-in target, so the caller blocks it.

    No write: ``--check``/``--stat``/``--numstat``/``--summary`` without
    ``--apply`` (resolved last-one-wins with their ``--no-`` forms), and
    ``git am --abort``/``--quit``/``--show-current-patch``. A
    ``--build-fake-ancestor`` file is written even then.

    Limitation: the file can change between the hook reading it and the
    command running. The hook is a guardrail, not a boundary (ADR-9019).
    """
    sub = _git_subcommand_index(tokens, git_idx)
    if sub is None or tokens[sub] not in {"apply", "am"}:
        return []
    is_am = tokens[sub] == "am"
    args, redirects, after_glued = _scan_command_words(
        tokens, sub + 1, glued_separators=glued_separators, exact_operators=exact_operators
    )
    targets = [
        t
        for t in [target for _, target in redirects] + after_glued
        if _is_env_persistence_target(t, dynamic=True)
    ]
    toggles: dict[str, bool] = {}
    fake_ancestors: list[str] = []
    root: str | None = None
    resume = stop = False
    plain: list[str] = []
    i = 0
    while i < len(args):
        t = args[i]
        i += 1
        if t == "--":
            plain.extend(args[i:])
            break
        if _GLUED_REDIRECT.match(t) or t == "-" or not t.startswith("-"):
            plain.append(t)
        elif t.startswith("--"):
            name = t.partition("=")[0]
            negated = name.startswith("--no-")
            base = "--" + name[len("--no-") :] if negated else name
            has_value = "=" in t
            if is_am and (full := _first_long_match(base, _GIT_AM_RESUME)):
                resume = resume or not negated
            elif is_am and _first_long_match(base, _GIT_AM_STOP):
                stop = stop or not negated
            elif full := _first_long_match(base, _GIT_APPLY_TOGGLES):
                toggles[full] = not negated
            elif not negated and (full := _first_long_match(base, _GIT_PATCH_VALUE_OPTS)):
                value = t.partition("=")[2] if has_value else (args[i] if i < len(args) else "")
                i += 0 if has_value else 1
                if full == "--directory":
                    if _has_dotdot(value):
                        return [*targets, _UNRESOLVED_TARGET]
                    root = value
                elif full == "--build-fake-ancestor":
                    fake_ancestors.append(value)
        else:
            if is_am and t == "-r":
                resume = True
            for pos, ch in enumerate(t[1:], start=1):
                if ch in _GIT_PATCH_SHORT_VALUE:
                    i += 1 if pos == len(t) - 1 else 0
                    break
    targets.extend(v for v in fake_ancestors if _is_env_persistence_target(v, dynamic=True))
    if is_am:
        if resume:
            return [*targets, _UNRESOLVED_TARGET]
        if stop:
            return targets
    elif any(toggles.get(k, False) for k in _GIT_APPLY_TOGGLES[:4]) and not toggles.get(
        "--apply", False
    ):
        return targets
    if toggles.get("--unsafe-paths", False):
        return [*targets, _UNRESOLVED_TARGET]
    operands, stdin_files, unresolvable, has_output = _split_stdin_sources(plain, redirects)
    if has_output:
        # an fd number (`2` of `2>`) is no patch file
        operands = [t for t in operands if not t.isdigit()]
    needs_stdin = not [t for t in operands if t != "-"] or "-" in operands
    operands = [t for t in operands if t != "-"]
    if unresolvable or (needs_stdin and not stdin_files):
        return [*targets, _UNRESOLVED_TARGET]
    opts = tokens[git_idx + 1 : sub]
    cwd_moved = _cwd_moved(tokens, git_idx) or any(t.startswith("-C") for t in opts)
    tree, tree_unresolvable = _git_work_tree_root(tokens, git_idx, sub)
    if tree_unresolvable:
        return [*targets, _UNRESOLVED_TARGET]
    if tree is not None:
        root = posixpath.join(tree, root) if root else tree
    if root:
        root = posixpath.normpath(root)
        if root == ".":
            root = None
    return targets + _patch_source_targets(
        [(src, None) for src in operands + stdin_files],
        read_files=read_files and _is_first_command(tokens, git_idx),
        cwd_moved=cwd_moved,
        mbox=is_am,
        root=root,
    )


# GNU `patch` options that take a value, as short characters and long names
_PATCH_SHORT_VALUE = "pFiorDBYzVgd"
_PATCH_LONG_VALUE = (
    "--strip",
    "--fuzz",
    "--input",
    "--output",
    "--reject-file",
    "--ifdef",
    "--prefix",
    "--basename-prefix",
    "--suffix",
    "--version-control",
    "--get",
    "--directory",
    "--quoting-style",
    "--reject-format",
    "--read-only",
)
_PATCH_LONG_FLAGS = ("--dry-run", "--help", "--version")
# options that rename the backup files: a header name can become any name
_PATCH_BACKUP_NAMING = {"B", "Y", "z", "--prefix", "--basename-prefix", "--suffix"}
# environment variables that rename the backup files the same way
_PATCH_BACKUP_ENV = ("SIMPLE_BACKUP_SUFFIX", "VERSION_CONTROL", "PATCH_VERSION_CONTROL")


def _patch_command_targets(
    tokens: list[str],
    patch_idx: int,
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    read_files: bool = False,
) -> list[str]:
    """Return the protected paths a ``patch`` at *patch_idx* would write (#1105).

    Checked against GNU patch 2.8. ORIGFILE takes every hunk, so when it is
    given it is the only target and the patch file is not read. ``-o FILE``
    replaces the original as the write, and stays a write under ``--dry-run``;
    ``-r FILE`` is a target as well. Without ORIGFILE or ``-o`` the targets
    are the header paths of the patch file (:func:`_read_patch_paths`), under
    the same conditions as :func:`_git_patch_targets`. Backup naming options
    (``-B``, ``-Y``, ``-z``) and a patch read from stdin are unresolvable and
    add ``_ENVRC_EXAMPLE`` as a stand-in.
    """
    args, redirects, after_glued = _scan_command_words(
        tokens, patch_idx + 1, glued_separators=glued_separators, exact_operators=exact_operators
    )
    targets = [
        t
        for t in [target for _, target in redirects] + after_glued
        if _is_env_persistence_target(t, dynamic=True)
    ]
    plain: list[str] = []
    values: dict[str, list[str]] = {}
    flags: set[str] = set()

    def note(key: str, value: str) -> None:
        values.setdefault(key, []).append(value)

    i = 0
    while i < len(args):
        t = args[i]
        i += 1
        if t == "--":
            plain.extend(args[i:])
            break
        if _GLUED_REDIRECT.match(t) or t == "-" or not t.startswith("-"):
            plain.append(t)
        elif t.startswith("--"):
            full = _first_long_match(t.partition("=")[0], _PATCH_LONG_VALUE + _PATCH_LONG_FLAGS)
            if full in _PATCH_LONG_FLAGS:
                flags.add(full)
            elif full is not None:
                if "=" in t:
                    note(full, t.partition("=")[2])
                else:
                    note(full, args[i] if i < len(args) else "")
                    i += 1
        elif t == "-v":
            flags.add("--version")
        else:
            for pos, ch in enumerate(t[1:], start=1):
                if ch in _PATCH_SHORT_VALUE:
                    if pos < len(t) - 1:
                        note(ch, t[pos + 1 :])
                    else:
                        note(ch, args[i] if i < len(args) else "")
                        i += 1
                    break
    short_long = {"i": "--input", "o": "--output", "r": "--reject-file", "d": "--directory"}
    merged: dict[str, list[str]] = {}
    for key, vals in values.items():
        merged.setdefault(short_long.get(key, key), []).extend(vals)
    targets.extend(
        v for v in merged.get("--reject-file", []) if _is_env_persistence_target(v, dynamic=True)
    )
    if "--help" in flags or "--version" in flags:
        return targets
    if "--output" in merged:
        targets.extend(
            v
            for v in merged["--output"]
            if v != "-" and _is_env_persistence_target(v, dynamic=True)
        )
        return targets
    if "--dry-run" in flags:
        return targets
    if (
        _PATCH_BACKUP_NAMING & set(values)
        or any(name in t for t in tokens for name in _PATCH_BACKUP_ENV)
        or any(os.environ.get(name) for name in _PATCH_BACKUP_ENV)
    ):
        # set on this command line or inherited from the hook's environment
        return [*targets, _UNRESOLVED_TARGET]
    operands, stdin_files, unresolvable, has_output = _split_stdin_sources(plain, redirects)
    if has_output:
        operands = [t for t in operands if not t.isdigit()]
    if operands and operands[0] != "-":
        if _is_env_persistence_target(operands[0], dynamic=True):
            targets.append(operands[0])
        return targets
    directory = merged.get("--directory", [None])[-1]
    sources: list[tuple[str, str | None]] = [(f, None) for f in stdin_files]
    inputs = merged.get("--input", [])
    if len(operands) > 1:
        inputs = [*inputs, operands[1]]
    sources += [(f, directory) for f in inputs if f != "-"]
    needs_stdin = not inputs or "-" in inputs
    if unresolvable or (needs_stdin and not stdin_files):
        return [*targets, _UNRESOLVED_TARGET]
    return targets + _patch_source_targets(
        sources,
        read_files=read_files and _is_first_command(tokens, patch_idx),
        cwd_moved=_cwd_moved(tokens, patch_idx),
        mbox=False,
        root=directory,
    )

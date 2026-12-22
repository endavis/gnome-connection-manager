"""Write targets: the files a Bash command writes, and the tables and helpers that find them."""

import posixpath
import re

from .commands import (
    _COMMAND_SEPARATORS,
    _git_subcommand_index,
    _long_opt_matches,
    _normalise_command_words,
    _scan_command_words,
)
from .env_files import (
    _AI_CLI_SETTINGS_TARGETS,
    _UNRESOLVED_TARGET,
    ENV_PERSISTENCE_TARGETS,
    _is_env_persistence_target,
    _matches_dynamic_env_persistence_target,
)
from .lexer import _REDIRECT_PUNCTUATION
from .patch_files import _git_patch_targets, _patch_command_targets

# Shell write operators (as standalone tokens after shlex.split)
_WRITE_REDIRECTS = {">", ">>"}

# Shell commands that write to a file argument. `ln` points a protected name
# at another file, `install` and `rsync` copy over it (#1051).
_WRITE_COMMANDS = {"tee", "cp", "mv", "dd", "ln", "install", "rsync"}

# Script interpreters that can write files via -c/-e/--command
_INTERPRETER_COMMANDS = {"python", "python3", "perl", "ruby", "node"}


def _is_broad_pathspec(path: str) -> bool:
    """Return True when git pathspec *path* could cover a repo-root file.

    ``.``, ``./``, ``src/..``, anything above the repo (``..``, ``../x``), an
    absolute path and anything starting with ``:`` (``:/``, ``:(top)``, ``:!x``
    pathspec magic) can reach the root. A subdirectory such as ``src/`` cannot
    hold a root-level file, so it is not broad (#1061).
    """
    if not path:
        return False
    if path.startswith((":", "/", "~")):
        return True
    norm = posixpath.normpath(path)
    return norm in {".", ".."} or norm.startswith("../")


def _is_leading_dot_glob(path: str) -> bool:
    """Return True when *path*'s basename starts with a literal ``.``.

    Bash ``*``, ``?`` and ``[`` never match a leading dot, so only a glob that
    spells the dot can reach a dotfile such as ``.envrc.local`` (#1061).
    ``src/*`` does not qualify, and neither does the everyday ``src/.*``;
    ``src/.envrc.loca?``, ``src/.[e]nvrc.local`` and ``src/.?nvrc.local`` do.
    """
    base = path.rstrip("/").rsplit("/", 1)[-1]
    return base.startswith(".") and base not in {".", "..", ".*"}


_EXTGLOB_INTRODUCERS = frozenset("@+!?*")

# Tokens that end a command, so an extglob group never folds across them
_EXTGLOB_COMMAND_END = frozenset({";", "&&", "||", "&", "|&"})


def _collapse_extglobs(tokens: list[str]) -> list[str]:
    """Fold each extglob back into one wildcard token (#1061).

    The lexer splits ``.envrc.@(local)`` into ``.envrc.@``, ``(``, ``local``,
    ``)``. Rewrite the introducer as ``*`` and drop the group, so every write
    pattern reads ``.envrc.*`` as one dynamic target. Fails closed: the whole
    group becomes a wildcard whatever it holds.

    A group folds only when its closing ``)`` comes before the end of the
    command. With no ``)`` before a ``;``, ``&&``, ``||``, ``&``, ``|&`` or
    the end of the tokens, the tokens stay as they are (#1104). ``|`` is the
    extglob alternative separator, so it does not end the search. Since the
    group's `|` may be a pipe and its other tokens may be a redirect, every
    folded group keeps its original tokens after the folded one.
    """
    out: list[str] = []
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if i + 1 < n and tokens[i + 1] == "(" and tok[-1:] in _EXTGLOB_INTRODUCERS:
            depth = 0
            j = i + 1
            closed = False
            while j < n and tokens[j] not in _EXTGLOB_COMMAND_END:
                if tokens[j] == "(":
                    depth += 1
                elif tokens[j] == ")":
                    depth -= 1
                    if depth == 0:
                        closed = True
                        break
                j += 1
            if closed:
                out.append(tok[:-1] + "*")
                # the tokens lost their quoting, so `x@'(' | tee f ')'` or
                # `x@'(' > f ')'` looks like a group: keep the original tokens
                # after the wildcard, so an operator inside stays visible (#1120)
                out.extend(tokens[i : j + 1])
                i = j + 1
                continue
        out.append(tok)
        i += 1
    return out


# The same operators, only where they end a word
_GLUED_END_OF_WORD = re.compile(r"(?:;|&&|\|\|)$")


def _working_tree_moved(tokens: list[str], git_idx: int, sub: int, paths: list[str]) -> bool:
    """Return True when git may resolve paths against another working tree.

    Covers ``-C``/``--work-tree``/``--git-dir``/``-c core.worktree=``/
    ``--config-env core.worktree=`` between ``git`` and the subcommand, a
    ``cd``/``pushd``/``popd``/``env -C`` earlier in the command when a pathspec
    could climb out of the new directory (a ``..`` segment, a ``/``, ``~`` or
    ``:`` start, or a shell expansion: any other relative pathspec stays below
    it), and any mention of ``GIT_WORK_TREE``, ``GIT_DIR`` or ``GIT_CONFIG``
    before ``git`` (set by ``=``, ``read`` or ``printf -v``). An earlier
    ``core.worktree`` or include setting (``git config core.worktree ..``) or a
    path under ``.git/`` can move it through the repository config too. When
    unsure, this answers True.
    """
    # a shell expansion (`.?`, `$UP`) or a git magic pathspec (`:(top)`) may
    # also climb, so either counts as climbing
    climbs = any(
        path.startswith(("/", "~", ":"))
        or ".." in path.replace("\\", "/").split("/")
        or any(c in "$`{}*?[]~" for c in path)
        for path in paths
    )
    for t in tokens[:git_idx]:
        lowered = t.lower()
        if (
            ((t in {"cd", "pushd", "popd", "-C"} or t.startswith(("--chdir", "-C"))) and climbs)
            or "GIT_WORK_TREE" in t
            or "GIT_DIR" in t
            or "GIT_CONFIG" in t
            or "core.worktree" in lowered
            or "include" in lowered
            or ".git/" in t
        ):
            return True

    def moves(key: str) -> bool:
        lowered = key.lower()
        return lowered.startswith("core.worktree") or "include" in lowered

    opts = tokens[git_idx + 1 : sub]
    for k, t in enumerate(opts):
        if t.startswith(("-C", "--work-tree", "--git-dir")):
            return True
        if t == "-c" and k + 1 < len(opts) and moves(opts[k + 1]):
            return True
        if t.startswith("-c") and t != "-c" and moves(t[2:]):
            return True
        if t.startswith("--config-env"):
            value = t.partition("=")[2] or (opts[k + 1] if k + 1 < len(opts) else "")
            if moves(value):
                return True
    return False


def _git_restore_targets(
    tokens: list[str],
    git_idx: int,
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    literal_redirects: bool = False,
) -> list[str]:
    """Return the protected paths a ``git checkout``/``git restore`` at
    *git_idx* would overwrite (#1055).

    ``git checkout <rev> -- <path>`` and ``git restore [--source=<rev>] <path>``
    replace the file with another version of it, so this carries content into
    ``.envrc.local.example`` ahead of the allowed ``cp`` onto ``.envrc.local``.
    ``git checkout <rev> <path>`` needs no ``--``, so without one every
    non-option argument is checked as a path; a branch is never named like a
    protected file, so ``git checkout main`` still passes.

    With an explicit source (another revision), a broad pathspec (``.``, ``:/``,
    ``--pathspec-from-file``) covers the example too and counts as a write to it
    (#1061). Without one the content comes from the index, so ``git checkout .``
    and ``git restore .`` stay allowed.

    *glued_separators* is for the ``tokenize()`` tokens, which keep a ``;``,
    ``&&`` or ``||`` attached to a word (``main;``) and have lost its quoting.
    :func:`_redirect_tokens` splits an unquoted operator into its own token and
    keeps a quoted one (``'x;'``) inside the word, so on those tokens a word
    holding ``;`` is a literal argument and the flag stays off (#1093).

    *exact_operators* is for :func:`_exact_operator_tokens`, where every token
    equal to an operator string is a real operator: the scan then ends at
    ``&``, ``|&``, ``(`` and ``)`` as well, as bash ends the command there.

    *literal_redirects* is passed to :func:`_scan_command_words`: the tokens lost
    their quoting, so when the command holds a quoted redirect-looking word, one
    in the tokens is read as an operand rather than an operator (#1134).
    """
    sub = _git_subcommand_index(tokens, git_idx)
    if sub is None or tokens[sub] not in {"checkout", "restore"}:
        return []
    rest, redirects, after_glued = _scan_command_words(
        tokens,
        sub + 1,
        glued_separators=glued_separators,
        exact_operators=exact_operators,
        literal_redirects=literal_redirects,
    )
    # the file or fd a redirect points at is no checkout argument, but the
    # tokens lost their quoting (`'>'`), so it is still checked against the
    # protected names below: fail closed (#1088)
    redirect_targets = [target for _, target in redirects]
    paths: list[str] = []
    # the pathspecs alone: for `checkout` the revision is no pathspec, so
    # `HEAD~1` or `:/msg` must not read as one that climbs or covers the root
    pathspecs: list[str] | None = None
    has_source = False
    if tokens[sub] == "checkout":
        paths = [t for t in rest if not t.startswith("-")]
        if "--" in rest:
            dashes = rest.index("--")
            has_source = any(not t.startswith("-") for t in rest[:dashes])
            pathspecs = [t for t in rest[dashes + 1 :] if not t.startswith("-")]
        else:
            # `--pathspec-from-file` reads the paths from a file, so the one
            # non-option argument is then the revision
            has_source = len(paths) >= 2 or (
                len(paths) >= 1 and any(_long_opt_matches(t, "--pathspec-from-file") for t in rest)
            )
            pathspecs = paths[1:] if has_source else paths
    else:
        skip = False
        for t in rest:
            if skip:
                skip = False
            elif _long_opt_matches(t, "--source") and "=" not in t:
                skip = True
                has_source = True
            elif _long_opt_matches(t, "--source"):
                has_source = True
            elif t.startswith("-") and not t.startswith("--") and t != "-":
                # a short-option cluster: walk it one character at a time.
                # `s` takes a value, the rest of the token or the next token.
                # `U` also takes one; its characters are still walked, which
                # can only read a source where git reads a number
                for pos, ch in enumerate(t[1:], start=1):
                    if ch == "s":
                        has_source = True
                        skip = pos == len(t) - 1
                        break
            elif not t.startswith("-"):
                paths.append(t)
    # `after_glued`: the tokens lost their quoting, so a `;` glued to a word may
    # have been quoted (`'x;'`) and bash not have ended the command. Fail closed:
    # what follows is no argument, but a protected name there is still a target.
    targets = [
        path
        for path in paths + redirect_targets + after_glued
        if _is_env_persistence_target(path, dynamic=True)
    ]
    # `-C`/`--work-tree` move where git resolves paths, so any pathspec may
    # reach the root (`git -C .. checkout X -- repo/`)
    if pathspecs is None:
        pathspecs = paths
    moved = _working_tree_moved(tokens, git_idx, sub, pathspecs)
    if has_source and (
        moved
        or any(_is_broad_pathspec(path) for path in pathspecs)
        or any(_long_opt_matches(t, "--pathspec-from-file") for t in rest)
    ):
        # Stand in the protected name the broad pathspec covers, so the
        # caller's match blocks it
        targets.append(_UNRESOLVED_TARGET)
    return targets


def _bash_confirmed_write_targets(
    tokens: list[str],
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    restore_scan: bool = True,
    read_patch_files: bool = False,
    literal_redirects: bool = False,
    glued_ends_write_command: bool = False,
) -> list[str]:
    """Return every persistence-protected path/basename targeted by a
    *confirmed* Bash write.

    Detected patterns:
    - A:  ``>`` / ``>>`` standalone token followed by a persistence target
    - B:  ``>foo`` / ``>>foo`` no-space form where ``foo`` is a persistence target
    - C:  ``tee`` / ``cp`` / ``mv`` / ``dd`` with a persistence target as a
          positional argument before the next command separator
    - D:  ``sed -i`` (in-place edit) with a persistence target as a positional
    - F:  ``git checkout`` / ``git restore`` of a persistence target (#1055)
    - G:  ``git apply`` / ``git am``: the paths the patch file names (#1105)
    - H:  ``patch``: its file operand, ``-o`` / ``-r`` values, or the paths the
          patch file names (#1105)

    *read_patch_files* lets G and H open the patch file; by default they treat
    it as unresolvable and add ``_ENVRC_EXAMPLE`` as a stand-in target.

    Split from the script-interpreter heuristic (:func:`_bash_interpreter_mentions_target`,
    formerly pattern E of this function) so :func:`check_env_persistence_in_bash`
    can block one of these outright for ``ENV_PERSISTENCE_TARGETS`` while still
    requiring the literal var name for ``_AI_CLI_SETTINGS_TARGETS`` (#1037,
    decision b) -- the interpreter heuristic only *might* write and keeps the
    var-name requirement for every target, confirmed or not.
    """
    targets: list[str] = []
    tokens = _collapse_extglobs(tokens)
    words = _normalise_command_words(tokens)
    n = len(tokens)
    for i, tok in enumerate(tokens):
        # Pattern A: standalone redirect operator, including `>|`, `&>` and
        # `>&` as :func:`_redirect_tokens` yields them
        if tok in _WRITE_REDIRECTS or (">" in tok and set(tok) <= set(_REDIRECT_PUNCTUATION)):
            if i + 1 < n and _is_env_persistence_target(tokens[i + 1], dynamic=True):
                targets.append(tokens[i + 1])
            continue

        # Pattern B: redirect operator concatenated with target (no whitespace)
        if tok.startswith(">>") and len(tok) > 2:
            if _is_env_persistence_target(tok[2:], dynamic=True):
                targets.append(tok[2:])
            continue
        if tok.startswith(">") and len(tok) > 1 and tok[1] not in {"=", ">"}:
            # Skip ">=" (comparison) and ">>" (already handled)
            if _is_env_persistence_target(tok[1:], dynamic=True):
                targets.append(tok[1:])
            continue

        # The patterns below key on a command word; operands stay in *tokens*.
        tok = words[i]

        # Pattern C: write command followed by persistence target as positional
        if tok in _WRITE_COMMANDS:
            positionals: list[str] = []
            seg_open = True
            # The command's own operands. With *glued_ends_write_command* a
            # token that ends in `;`, `&&` or `||` is the last one, and only
            # the part before the operator counts (#1131). A token with text
            # after the operator (`b;cp`) keeps the old, wider scan.
            write_words: list[str] = []
            for j in range(i + 1, n):
                t = tokens[j]
                if t in _COMMAND_SEPARATORS:
                    break
                glued_end = (
                    _GLUED_END_OF_WORD.search(t)
                    if glued_ends_write_command and glued_separators
                    else None
                )
                if glued_end:
                    if glued_end.start():
                        write_words.append(t[: glued_end.start()])
                    break
                write_words.append(t)
            for t in write_words:
                if t.startswith("-"):
                    continue
                if tok == "dd":
                    # `dd` names its files as `if=`/`of=`; only the output is
                    # written, so strip `of=` and ignore `if=` (#1061)
                    if t.startswith("if="):
                        continue
                    t = t.removeprefix("of=")
                if _is_env_persistence_target(t):
                    targets.append(t)
                if seg_open and set(t) <= set(_REDIRECT_PUNCTUATION):
                    seg_open = False
                if seg_open:
                    positionals.append(t)
            # A glob in a copy's source is a target only when it spells the
            # leading dot of a protected name (`cp src/.envrc.loca? .`), not for
            # `cp src/* build/`: bash `*` never matches a dot (#1055, #1061).
            # `tee`'s files and the destination are always read as dynamic.
            dynamic_targets = positionals[-1:]
            dynamic_targets += [
                t for t in positionals[:-1] if tok == "tee" or _is_leading_dot_glob(t)
            ]
            targets.extend(
                t
                for t in dynamic_targets
                if t not in targets and _matches_dynamic_env_persistence_target(t)
            )
            continue

        # Pattern D: sed -i (in-place) with persistence target. Every operand
        # is matched literally, and every operand after the script is a file
        # matched as dynamic too, not just the last (#1061). The script (first
        # operand, unless -e/-f supplies it) skips only the dynamic match, as
        # `s/a/$/` would read as a wildcard.
        if tok == "sed":
            has_in_place = False
            has_script_flag = False
            skip_next = False
            operands: list[str] = []
            for j in range(i + 1, n):
                t = tokens[j]
                if t in _COMMAND_SEPARATORS:
                    break
                if skip_next:
                    skip_next = False
                elif _long_opt_matches(t, "--in-place"):
                    has_in_place = True
                elif _long_opt_matches(t, "--expression") or _long_opt_matches(t, "--file"):
                    has_script_flag = True
                    skip_next = "=" not in t
                elif t.startswith("-") and not t.startswith("--"):
                    # A short-option cluster: `-i` takes the rest as its
                    # suffix, `-e`/`-f` the rest (or the next token) as script
                    for k, ch in enumerate(t[1:], start=2):
                        if ch == "i":
                            has_in_place = True
                            break
                        if ch in {"e", "f"}:
                            has_script_flag = True
                            skip_next = k == len(t)
                            break
                elif not t.startswith("-"):
                    operands.append(t)
            if has_in_place:
                files = operands if has_script_flag else operands[1:]
                targets.extend(t for t in operands if _is_env_persistence_target(t))
                targets.extend(
                    t
                    for t in files
                    if t not in targets and _matches_dynamic_env_persistence_target(t)
                )
            continue

        # Pattern F: `git checkout ... -- <path>` and `git restore <path>`
        # overwrite <path> from the index or another commit (#1055)
        if tok == "git" and restore_scan:
            targets.extend(
                _git_restore_targets(
                    tokens,
                    i,
                    glued_separators=glued_separators,
                    exact_operators=exact_operators,
                    literal_redirects=literal_redirects,
                )
            )

        # Pattern G: `git apply` / `git am` write the paths the patch names
        if tok == "git":
            targets.extend(
                _git_patch_targets(
                    tokens,
                    i,
                    glued_separators=glued_separators,
                    exact_operators=exact_operators,
                    read_files=read_patch_files,
                )
            )

        # Pattern H: `patch` writes its file operand, `-o` / `-r` or the
        # paths its patch names, wherever the word sits (ADR-9019, rule 1)
        if tok == "patch":
            targets.extend(
                _patch_command_targets(
                    tokens,
                    i,
                    glued_separators=glued_separators,
                    exact_operators=exact_operators,
                    read_files=read_patch_files,
                )
            )

    return targets


def _bash_interpreter_mentions_target(tokens: list[str]) -> bool:
    """Pattern E: script interpreter (``python``/``python3``/``perl``/``ruby``/
    ``node``) invoked with ``-c`` / ``-e`` / ``--command`` whose script body
    mentions any persistence-target basename.

    A *might-write* heuristic, not a confirmed write -- ``python -c
    "print('.bashrc')"`` only prints the basename -- so it keeps the literal
    var-name requirement for every target, including ``ENV_PERSISTENCE_TARGETS``
    (#1037, decision b), unlike the confirmed-write patterns in
    :func:`_bash_confirmed_write_targets`.
    """
    n = len(tokens)
    for i, tok in enumerate(tokens):
        if tok not in _INTERPRETER_COMMANDS:
            continue
        cmd_end = n
        for j in range(i + 1, n):
            if tokens[j] in _COMMAND_SEPARATORS:
                cmd_end = j
                break
        segment = tokens[i + 1 : cmd_end]
        has_inline = any(
            t in {"-c", "-e", "--command"} or t.startswith(("-c=", "-e=", "--command="))
            for t in segment
        )
        if not has_inline:
            continue
        persistence_basenames = set(ENV_PERSISTENCE_TARGETS) | set(_AI_CLI_SETTINGS_TARGETS)
        for t in segment:
            for basename in persistence_basenames:
                if basename in t:
                    return True
    return False

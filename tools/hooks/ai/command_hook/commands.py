"""Reading a tokenised command: command words, git subcommands, arguments and working directory."""

import re

from .lexer import _REDIRECT_PUNCTUATION, _SHELL_OPERATORS

# Commands that read a file's contents. The credential check is anchored on
# these rather than scanning every token, so a file that merely *mentions* a
# credential path is not mistaken for one that reads it.
_CREDENTIAL_READER_COMMANDS = frozenset(
    {
        "cat",
        "bat",
        "less",
        "more",
        "head",
        "tail",
        "strings",
        "xxd",
        "od",
        "base64",
        "cp",
        "mv",
        "scp",
        "rsync",
        "install",
        "openssl",
        "shasum",
        "grep",
        "egrep",
        "fgrep",
        "rg",
        "awk",
        "nl",
        "tac",
    }
)


# `env` options that consume a following token, so the scan can tell an
# invocation (`env -u FOO cmd`) from a dump (`env`).
_ENV_OPTS_WITH_VALUE = frozenset({"-u", "--unset"})


# Git global options that consume a SEPARATE following token (value).
# Options written as "--opt=val" already consume one token; these are the
# ones that use "--opt val" (two-token) form and must skip an extra token.
_GIT_GLOBAL_OPTS_WITH_VALUE = frozenset(
    {
        "-C",
        "-c",
        "--git-dir",
        "--work-tree",
        "--namespace",
        "--exec-path",
        "--super-prefix",
        "--list-cmds",
        # Added for #1007, gap 6: without these, `_git_subcommand_index` took
        # the option's value as the subcommand, so e.g.
        # `git --attr-source HEAD merge feature` was never recognised as
        # `merge` and the merge-to-protected rule did not fire.
        "--attr-source",
        "--config-env",
    }
)

# Note: git global flags that consume no value (``--paginate``, ``--bare``,
# ``--no-pager``, ...) need no explicit list — ``_git_subcommand_index`` treats
# any token starting with "-" that is not in _GIT_GLOBAL_OPTS_WITH_VALUE as a
# single-token flag, which covers them and any future additions.


def _git_subcommand_index(tokens: list[str], git_idx: int) -> int | None:
    """Return the index of the git subcommand token, skipping global options.

    ``git`` global options appear between the ``git`` token and the subcommand.
    For example::

        git -C /path push ...       => subcommand index is git_idx + 3
        git -c k=v push ...         => subcommand index is git_idx + 3
        git --git-dir=.git push ... => subcommand index is git_idx + 2
        git push ...                => subcommand index is git_idx + 1

    Options written in ``--opt=val`` form (one token) consume only themselves.
    Options written in ``--opt val`` form (two tokens) consume themselves plus
    the next token.

    Returns ``None`` if the end of ``tokens`` is reached before finding a
    subcommand (malformed or truncated input).
    """
    i = git_idx + 1
    while i < len(tokens):
        tok = tokens[i]
        if tok.startswith("-"):
            # Check if it's a known two-token option (written without "=")
            if tok in _GIT_GLOBAL_OPTS_WITH_VALUE:
                i += 2  # skip option AND its value
            else:
                # Either a one-token flag or an "--opt=val" option
                i += 1
        else:
            # First non-flag token is the subcommand
            return i
    return None


# Common prefixes that run another command without being an interpreter
# themselves, e.g. `env bash <<EOF` and `sudo sh <<EOF` (#1007, gap 3). Known
# limit: a wrapper's own flags (`env -i`, `sudo -u user`) are not skipped, so
# those forms fall through to "not an interpreter" rather than being resolved
# to the command after them.
_COMMAND_PREFIX_WRAPPERS = frozenset({"env", "sudo", "nice", "command"})

# `NAME=value` assignment prefix, as in `env FOO=1 bash <<EOF`.
_ASSIGNMENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


# Command names the rules key on. A path-qualified spelling (``/usr/bin/git``,
# ``./bin/gh``) runs the same program, so :func:`_normalise_command_words`
# reduces it to the bare name before any rule sees the tokens (#1132).
_RULE_COMMAND_WORDS = (
    frozenset(
        {"git", "gh", "uv", "doit", "patch", "rm", "sudo", "env", "printenv"}
        | {"bash", "sh", "zsh", "dash"}
        | {"kill", "pkill", "killall", "pgrep", "pidof", "xargs"}
    )
    | _CREDENTIAL_READER_COMMANDS
)


def _normalise_command_words(tokens: list[str]) -> list[str]:
    """Return *tokens* with each path-qualified rule word reduced to its basename.

    The one place a command word is normalised. Every non-option token whose
    basename is a rule command word is reduced, wherever it sits, so a rule
    word after a keyword, wrapper, option or substitution is still seen
    (fails closed). The result has the same length as *tokens*, so an index
    in one list is the same token in the other.

    Only rules that key on a command word read this list. Checks that treat a
    token as a filesystem path (patch sources, redirect and stdin targets,
    credential-store paths, persistence targets) read the original tokens.
    """
    normalised = list(tokens)
    for index, token in enumerate(tokens):
        if "/" not in token or token[0] in "-<>&":
            continue
        base = token.rsplit("/", 1)[-1]
        if base.lower() in _RULE_COMMAND_WORDS:
            normalised[index] = base
    return normalised


# Subshell separators used to bound a single command segment
_COMMAND_SEPARATORS = {"&&", "||", ";", "|"}


def _long_opt_matches(tok: str, full: str) -> bool:
    """Return True when *tok* names long option *full*, abbreviated or not.

    GNU getopt and git's parse-options both accept any unambiguous prefix
    (``--in-pl`` for ``--in-place``), with or without ``=value`` (#1061). An
    ambiguous prefix makes the tool error out, so matching it fails closed.
    """
    name = tok.split("=", 1)[0]
    return len(name) >= 3 and full.startswith(name)


# A `;`, `&&` or `||` attached to a word still ends the command there (#1093).
_GLUED_COMMAND_END = re.compile(r";|&&|\|\|")


_EXACT_COMMAND_END = _COMMAND_SEPARATORS | {"&", "|&", "(", ")"}


def _scan_command_words(
    tokens: list[str],
    start: int,
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    literal_redirects: bool = False,
) -> tuple[list[str], list[tuple[str, str]], list[str]]:
    """Return the words of the command whose arguments begin at *start*.

    The scan ends where bash ends the command: at ``_COMMAND_SEPARATORS``, or
    ``_EXACT_COMMAND_END`` when *exact_operators* is set, and, with
    *glued_separators*, at a ``;``, ``&&`` or ``||`` attached to a word.
    Returns ``(arguments, redirects, after_glued)``:

    - *arguments*: the words, redirect operators and their targets left out
    - *redirects*: ``(operator, target)`` pairs. The target is not an argument,
      but the tokens lost their quoting (``'>'``), so callers still check it
      against the protected names (#1088)
    - *after_glued*: the tokens after a glued separator, which are no argument
      but may have been quoted (``'x;'``): callers still check them (#1093)

    *glued_separators* is for the ``tokenize()`` tokens, which keep a ``;``,
    ``&&`` or ``||`` attached to a word (``main;``) and have lost its quoting.
    :func:`_redirect_tokens` splits an unquoted operator into its own token and
    keeps a quoted one (``'x;'``) inside the word, so on those tokens a word
    holding ``;`` is a literal argument and the flag stays off (#1093).
    *exact_operators* is for :func:`_exact_operator_tokens`, where every token
    equal to an operator string is a real operator (#1117).

    *literal_redirects* is for a command holding a quoted word made of redirect
    punctuation (``'>'``). The tokens lost their quoting, so such a word cannot
    be told from a real operator; with the flag set a redirect-looking token is
    an ordinary operand, never an operator that swallows the next word (#1134).
    """
    rest: list[str] = []
    redirects: list[tuple[str, str]] = []
    pending_op: str | None = None
    glued_at: int | None = None
    for idx, t in enumerate(tokens[start:]):
        if pending_op is not None:
            redirects.append((pending_op, t))
            pending_op = None
            continue
        if t in (_EXACT_COMMAND_END if exact_operators else _COMMAND_SEPARATORS):
            break
        glued = _GLUED_COMMAND_END.search(t) if glued_separators and not exact_operators else None
        if glued:
            # `main;` / `main&&`: bash ends the command at the operator, so
            # keep the part before it and stop scanning (#1093)
            if glued.start():
                rest.append(t[: glued.start()])
            glued_at = idx
            break
        if (
            not literal_redirects
            and t
            and set(t) <= set(_REDIRECT_PUNCTUATION)
            and ("<" in t or ">" in t)
        ):
            # a redirect operator as :func:`_redirect_tokens` yields it. A
            # preceding fd number (`2` of `2>`) stays: it can be neither a
            # protected name nor a broad pathspec
            pending_op = t
            continue
        rest.append(t)
    after_glued = [] if glued_at is None else tokens[start + glued_at + 1 :]
    return rest, redirects, after_glued


def _is_first_command(tokens: list[str], idx: int) -> bool:
    """Return True when nothing in *tokens* before *idx* could run first.

    The hook reads a patch file before any part of the command runs, so a
    patch written by an earlier command (``printf x > p && git apply p``)
    would be judged on stale content.
    """
    return not any(
        t in _EXACT_COMMAND_END or any(c in t for c in ";&|()<>`$") for t in tokens[:idx]
    )


# Wrappers that run a command after options of their own, some of which change
# the directory (`sudo -D`, `nsenter -w`, `unshare --wd`, `env -C`, `chroot`).
_CWD_WRAPPERS = _COMMAND_PREFIX_WRAPPERS | frozenset(
    {"doas", "nsenter", "unshare", "chroot", "setpriv", "runuser", "su", "ionice", "nohup", "time"}
)
# these change the root or directory with no option at all
_CWD_ALWAYS_MOVING = frozenset({"chroot"})


def _cwd_moved(tokens: list[str], idx: int, *, ignore_cd: bool = False) -> bool:
    """Return True when a word before *idx* may change the working directory.

    Fails closed: any option given to a prefix wrapper (``sudo -D x``,
    ``nsenter -w x``, ``env -i``) counts, as its own options may move the
    directory. A wrapper's options are read up to its command word;
    ``NAME=value`` assignments are skipped.

    With *ignore_cd*, a plain ``cd`` and a ``-C`` option do not count (the
    caller resolves those itself, :func:`_git_command_dir`); ``pushd``,
    ``popd``, ``--chdir`` and the wrapper options still do.
    """
    words = [t.strip(";&|()") for t in tokens[:idx]]
    if ignore_cd:
        if any(t in {"pushd", "popd"} or t.startswith("--chdir") for t in words):
            return True
    elif any(t in {"cd", "pushd", "popd", "-C"} or t.startswith(("--chdir", "-C")) for t in words):
        return True
    for i, word in enumerate(words):
        base = word.rsplit("/", 1)[-1].lower()
        if base not in _CWD_WRAPPERS:
            continue
        if base in _CWD_ALWAYS_MOVING:
            return True
        for nxt in words[i + 1 :]:
            if nxt.startswith("-") and len(nxt) > 1:
                return True
            if not _ASSIGNMENT_RE.match(nxt):
                break
    return False


def _first_long_match(name: str, names: tuple[str, ...]) -> str | None:
    """Return the entry of *names* that *name* spells, exactly or abbreviated."""
    if name.split("=", 1)[0] in names:
        return name.split("=", 1)[0]
    return next((full for full in names if _long_opt_matches(name, full)), None)


def _has_dotdot(value: str) -> bool:
    """Return True when a ``/`` or ``\\`` separated *value* has a ``..`` segment."""
    return ".." in value.replace("\\", "/").split("/")


# A shell operator shlex leaves glued to a word (``origin/main;echo``) still ends the command.
_GLUED_OPERATOR = re.compile(r"[;&|]")


def _command_args(tokens: list[str], start: int) -> list[str]:
    """Return the tokens from *start* to the end of that command.

    A command ends at a shell operator. A token with one glued to it keeps only
    the part before the operator, and ends the command too.
    """
    args: list[str] = []
    for token in tokens[start:]:
        if token in _SHELL_OPERATORS:
            break
        glued = _GLUED_OPERATOR.search(token)
        if glued:
            if glued.start():
                args.append(token[: glued.start()])
            break
        args.append(token)
    return args


# Reserved words after which a command begins: ``if printenv; then ...``,
# ``! printenv``, ``{ printenv; }``, ``time printenv``.
_COMMAND_KEYWORDS = frozenset(
    {"!", "{", "if", "then", "do", "else", "elif", "while", "until", "time"}
)


def _command_start_indices(tokens: list[str]) -> list[int]:
    """Return the indices at which a command begins.

    A command starts at position 0, after any shell separator, and after a
    reserved word (:data:`_COMMAND_KEYWORDS`) that itself sits at a start, so
    ``then printenv`` counts while ``echo then printenv`` does not. Anchoring
    on these is what separates *running* a command from merely *mentioning*
    it: a heredoc body tokenizes exactly like an argument list, so a scan over
    all positions treats documentation and test fixtures as invocations. Both
    checks below hit that while this repository's own tests were being written.
    """
    start_set = {0}
    for index, token in enumerate(tokens):
        if token in _SHELL_OPERATORS and index + 1 < len(tokens):
            start_set.add(index + 1)
    for index, word in enumerate(tokens):
        if index in start_set and word in _COMMAND_KEYWORDS and index + 1 < len(tokens):
            start_set.add(index + 1)
            if word == "time" and tokens[index + 1] == "-p" and index + 2 < len(tokens):
                start_set.add(index + 2)
    return sorted(start_set)


# A redirection does not end the command the way `&&`/`;`/`|` does -- it
# merely flips where output goes, and a reader's other arguments still follow
# it. This check skips the operator and its target (#1007, gap 4); the env dump
# check instead ends its argument list at one.
_REDIRECT_TOKEN_RE = re.compile(r"^[12]?(?:>>|>|&>)")


def _args_until_operator(tokens: list[str], start: int) -> list[str]:
    """Return the tokens from *start* up to the next shell operator."""
    end = len(tokens)
    for j in range(start, len(tokens)):
        if tokens[j] in _SHELL_OPERATORS:
            end = j
            break
    return tokens[start:end]

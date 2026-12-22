"""Secret exposure: environment dumps and reads of credential files."""

from collections.abc import Callable
from pathlib import Path

from .commands import (
    _CREDENTIAL_READER_COMMANDS,
    _ENV_OPTS_WITH_VALUE,
    _REDIRECT_TOKEN_RE,
    _command_start_indices,
    _normalise_command_words,
)
from .lexer import _SHELL_OPERATORS

# Credential stores. Reading one dumps live secrets into the transcript, which
# is the accidental-exposure case this guards; a determined agent has other
# routes, so this is a guardrail rather than a boundary. Each basename maps to
# the parent directories it is a credential store under; an empty tuple means
# any parent. `config.json` is a store under `.docker` and `.copilot` alone, so
# an ordinary project `config.json` is still readable (#1043).
CREDENTIAL_FILE_BASENAMES: dict[str, tuple[str, ...]] = {
    ".pypirc": (),
    ".netrc": (),
    "credentials": (".aws",),
    "hosts.yml": ("gh",),
    "config.json": (".docker", ".copilot"),
    "auth.json": (".codex",),
    ".credentials.json": (".claude",),
    "antigravity-oauth-token": ("antigravity-cli",),
}

# The project's own local environment files, where SECURITY.md has people keep
# secrets: `.envrc.local` and `.env` / `.env.<name>`. Example and template
# copies hold no secrets and stay readable; `.envrc` itself is checked in.
_LOCAL_ENV_EXAMPLE_SUFFIXES = frozenset({"example", "sample", "template", "dist"})


def _is_local_env_file(name: str) -> bool:
    """Return True when basename *name* is a local environment file with secrets."""
    if name in (".envrc.local", ".env"):
        return True
    if not name.startswith(".env."):
        return False
    return name.rsplit(".", 1)[-1] not in _LOCAL_ENV_EXAMPLE_SUFFIXES


# Commands that print the whole environment when given no command to run.
_ENV_DUMP_COMMANDS = frozenset({"env", "printenv"})


def check_env_dump(tokens: list[str], is_secret_name: Callable[[str], bool]) -> tuple[bool, str]:
    """Block commands that print the environment, or a secret-named variable.

    Distinguishes a *dump* from an *invocation*: ``env`` with no trailing
    command prints everything, while ``env -u FOO cmd`` and ``env VAR=1 cmd``
    merely run ``cmd`` with a modified environment and are left alone.

    Anchored on :func:`_command_start_indices`, so *tokens* must come from
    :func:`_structural_tokens` rather than the shared ``tokenize()``:
    ``tokenize()`` treats an unquoted newline as whitespace and leaves a glued
    separator (``hi;printenv``) stuck to its neighbour, so neither ever placed
    a command at the start of a line or after a glued ``;`` (#1011, gap 2).
    """
    words = _normalise_command_words(tokens)
    for index in _command_start_indices(tokens):
        if index >= len(tokens) or words[index] not in _ENV_DUMP_COMMANDS:
            continue
        token = words[index]
        # Stop at the next separator: later tokens belong to another command.
        rest = []
        for candidate in tokens[index + 1 :]:
            # A redirect ends the dump's own argument list: `env > file`,
            # `env 2>&1` and `printenv >> file` still print the environment.
            if candidate in _SHELL_OPERATORS or _REDIRECT_TOKEN_RE.match(candidate):
                break
            rest.append(candidate)

        # bandit's hardcoded-password heuristic fires on this
        # string comparison; the literal is a shell command name.
        if token == "printenv":  # nosec B105  # the literal is a shell command name, not a password
            # `printenv` alone dumps everything; `printenv NAME` prints one.
            if not rest:
                return True, "Prints the entire environment, which may contain secrets"
            if any(is_secret_name(arg) for arg in rest if not arg.startswith("-")):
                return True, "Prints a secret-named environment variable"
            continue

        # `env`: walk past its own options and assignments looking for a command.
        position = 0
        while position < len(rest):
            argument = rest[position]
            if argument in _ENV_OPTS_WITH_VALUE:
                position += 2
                continue
            if argument.startswith("-") or "=" in argument:
                position += 1
                continue
            break  # a command follows, so this is an invocation
        else:
            return True, "Prints the entire environment, which may contain secrets"

        if position >= len(rest):
            return True, "Prints the entire environment, which may contain secrets"

    return False, ""


def _is_credential_store(token: str) -> bool:
    """Return True when *token* names a known credential store."""
    if not token or token.startswith("-"):
        return False
    try:
        path = Path(token).expanduser()
    except (ValueError, RuntimeError):
        return False
    if _is_local_env_file(path.name):
        return True
    required_parents = CREDENTIAL_FILE_BASENAMES.get(path.name)
    if required_parents is None:
        return False
    parent = path.parent.as_posix()
    return not required_parents or any(required in parent for required in required_parents)


_COPY_COMMANDS = frozenset({"cp", "mv", "scp", "rsync", "install"})

# Commands whose first operand is a pattern or a program, not a file, mapped to
# their options that take a separate value naming no file to read.
_GREP_OPTS_WITH_VALUE = frozenset(
    {"-A", "-B", "-C", "-m", "--include", "--exclude", "--exclude-dir", "--max-count"}
)
_PATTERN_FIRST_COMMANDS: dict[str, frozenset[str]] = {
    "grep": _GREP_OPTS_WITH_VALUE,
    "egrep": _GREP_OPTS_WITH_VALUE,
    "fgrep": _GREP_OPTS_WITH_VALUE,
    "rg": _GREP_OPTS_WITH_VALUE | {"-g", "--glob", "-t", "--type", "-T", "--type-not", "-r"},
    "awk": frozenset({"-F", "-v"}),
}


def _non_file_arguments(command: str, tokens: list[str], index: int) -> set[int]:
    """Return the positions of the arguments at *index* that are patterns or option values.

    Searching for the text `.env` does not read a file of that name.
    """
    value_opts = _PATTERN_FIRST_COMMANDS.get(command)
    if value_opts is None:
        return set()
    skipped: set[int] = set()
    first_operand: int | None = None
    pattern_given = False
    position = index + 1
    while position < len(tokens) and tokens[position] not in _SHELL_OPERATORS:
        word = tokens[position]
        if command != "awk" and word in ("-e", "--regexp"):
            pattern_given = True
            skipped.add(position + 1)
            position += 1
        elif word in ("-f", "--file"):
            pattern_given = True
            position += 1
        elif word in value_opts:
            skipped.add(position + 1)
            position += 1
        elif command != "awk" and word.startswith(("-e", "--regexp=")):
            pattern_given = True
        elif first_operand is None and not word.startswith("-"):
            first_operand = position
        position += 1
    if first_operand is not None and not pattern_given:
        skipped.add(first_operand)
    return skipped


def _last_operand(tokens: list[str], index: int) -> str:
    """Return the last non-option argument of the command at *index*."""
    last = ""
    for candidate in tokens[index + 1 :]:
        if candidate in _SHELL_OPERATORS:
            break
        if not candidate.startswith("-") and not _REDIRECT_TOKEN_RE.match(candidate):
            last = candidate
    return last


def _gh_token_print_reason(tokens: list[str], index: int) -> str:
    """Return a block reason when the ``gh`` command at *index* prints a token."""
    args: list[str] = []
    for candidate in tokens[index + 1 :]:
        if candidate in _SHELL_OPERATORS:
            break
        args.append(candidate)
    reason = "Prints the GitHub CLI token, which is a live secret"
    if args[:2] == ["auth", "token"]:
        return reason
    if args[:2] == ["auth", "status"] and any(
        arg == "--show-token" or (arg.startswith("-") and not arg.startswith("--") and "t" in arg)
        for arg in args[2:]
    ):
        return reason
    return ""


def check_credential_file_read(tokens: list[str]) -> tuple[bool, str]:
    """Block a reader command pointed at a known credential store.

    Anchored on the reading command rather than scanning every token. A bare
    scan flagged any command whose text merely *contained* a credential path --
    writing this project's own test data tripped it immediately -- because
    heredoc bodies and file contents tokenize like arguments. Requiring a
    reader in command position keeps `cat ~/.netrc` blocked while leaving
    prose, test fixtures and documentation alone.

    A redirection (`>`, `>>`, `1>`, `2>`, `&>`) skips itself and, when it is a
    standalone token, its separate target too -- it flips the reader into a
    writer for that one argument, but `cat /dev/null > /tmp/x ~/.pypirc` still
    reads `~/.pypirc` as a second, un-redirected argument. A glued form such as
    `>/tmp/x` carries its target in the same token, so only the token itself is
    skipped.

    Anchored on :func:`_command_start_indices`, so *tokens* must come from
    :func:`_structural_tokens` rather than the shared ``tokenize()``:
    ``tokenize()`` treats an unquoted newline as whitespace and leaves a glued
    separator (``hi;cat``) stuck to its neighbour, so neither ever placed a
    command at the start of a line or after a glued ``;`` (#1011, gap 2).
    """
    words = _normalise_command_words(tokens)
    for index in _command_start_indices(tokens):
        if index < len(tokens) and words[index] == "gh":
            reason = _gh_token_print_reason(tokens, index)
            if reason:
                return True, reason
        if index >= len(tokens) or words[index] not in _CREDENTIAL_READER_COMMANDS:
            continue
        skip_next = False
        non_files = _non_file_arguments(words[index], tokens, index)
        for position, argument in enumerate(tokens[index + 1 :], start=index + 1):
            if skip_next:
                skip_next = False
                continue
            if position in non_files:
                continue
            redirect_match = _REDIRECT_TOKEN_RE.match(argument)
            if redirect_match:
                if redirect_match.end() == len(argument):
                    skip_next = True  # standalone operator; its target follows
                continue  # glued form (">/tmp/x"): only the token itself
            # Stop at a true separator: later tokens belong to another
            # command, which gets its own turn through this loop.
            if argument in _SHELL_OPERATORS:
                break
            if _is_credential_store(argument):
                if (
                    words[index] in _COPY_COMMANDS
                    and _is_local_env_file(Path(argument).name)
                    and argument == _last_operand(tokens, index)
                ):
                    continue  # the destination of a copy is written, not read
                return True, (f"Reads the credential store '{argument}', which holds live secrets")
    return False, ""

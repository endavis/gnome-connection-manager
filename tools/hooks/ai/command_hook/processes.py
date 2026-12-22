"""Process kills: `kill`, `pkill`, `killall` and the pid lookups that feed them."""

import re

from .commands import (
    _REDIRECT_TOKEN_RE,
    _args_until_operator,
    _command_start_indices,
    _normalise_command_words,
)

# Commands that kill processes by name, and commands that look PIDs up by name.
_NAME_KILL_COMMANDS = frozenset({"pkill", "killall"})
_PID_LOOKUP_COMMANDS = frozenset({"pgrep", "pidof"})

# `xargs` options that take a value as a separate token.
_XARGS_OPTS_WITH_VALUE = frozenset({"-I", "-L", "-n", "-P", "-d", "-E", "-s", "-a"})

# `kill` options that take a value as a separate token.
_KILL_OPTS_WITH_VALUE = frozenset({"-s", "-n", "--signal"})

# `kill` options that only list signals.
_KILL_LIST_OPTS = frozenset({"-l", "-L", "--list"})

# A command substitution that runs pgrep or pidof, as `$(pgrep`, `` `pidof `` or
# `$( /usr/bin/pgrep`.
_KILL_LOOKUP_SUBSTITUTION = re.compile(r"(?:\$\(|`)\s*(?:\S*/)?(?:pgrep|pidof)\b")

_PROCESS_KILL_ADVICE = "kill only PIDs you started, recorded when you started them."


def _kill_targets_everything(args: list[str]) -> bool:
    """Return True when ``kill`` *args* aim at ``-1`` (all processes) or ``0`` (the group).

    The first ``-X`` option before any PID is the signal, so ``kill -1 1234``
    (SIGHUP to one PID) is not a target. ``-s``/``-n``/``--signal`` take the
    next token, ``-l``/``-L``/``--list`` only list signals, and ``--`` makes
    every later token a PID. A bare ``kill -1`` has no PID and is blocked.
    """
    pids: list[str] = []
    signal = ""
    only_pids = False
    skip_next = False
    for argument in args:
        if skip_next:
            skip_next = False
            continue
        redirect_match = _REDIRECT_TOKEN_RE.match(argument)
        if redirect_match:
            skip_next = redirect_match.end() == len(argument)
            continue
        if only_pids or not argument.startswith("-"):
            pids.append(argument)
        elif argument in _KILL_LIST_OPTS:
            return False
        elif argument in _KILL_OPTS_WITH_VALUE:
            signal = signal or argument
            skip_next = True
        elif argument == "--":
            only_pids = True
        elif signal or pids:
            pids.append(argument)
        else:
            signal = argument
    return any(pid in {"-1", "0"} for pid in pids) or (not pids and signal == "-1")


def _xargs_runs_kill(args: list[str]) -> bool:
    """Return True when the ``xargs`` *args* name ``kill`` as the command to run."""
    position = 0
    while position < len(args):
        argument = args[position]
        if argument in _XARGS_OPTS_WITH_VALUE:
            position += 2
        elif argument.startswith("-"):
            position += 1
        else:
            return argument == "kill"
    return False


def _pipeline_has_pid_lookup(tokens: list[str], words: list[str], index: int) -> bool:
    """Return True when a stage piped into the command at *index* is pgrep or pidof."""
    starts = _command_start_indices(tokens)
    current = index
    while current > 0 and tokens[current - 1] in {"|", "|&"}:
        previous = max((start for start in starts if start < current - 1), default=-1)
        if previous < 0:
            return False
        if words[previous] in _PID_LOOKUP_COMMANDS:
            return True
        current = previous
    return False


def _process_kill_reason(tokens: list[str], words: list[str], index: int) -> str:
    """Return why the command at *index* is a blocked process kill, or ``""``."""
    word = words[index]
    args = _args_until_operator(tokens, index + 1)
    if word in _NAME_KILL_COMMANDS:
        return f"Kills processes by name, which can hit other sessions: {_PROCESS_KILL_ADVICE}"
    if word == "kill":
        if _KILL_LOOKUP_SUBSTITUTION.search(" ".join(args)):
            return f"Kills PIDs found by name lookup: {_PROCESS_KILL_ADVICE}"
        if _kill_targets_everything(args):
            return f"Kills every process or the whole process group: {_PROCESS_KILL_ADVICE}"
    lookup_kill = word == "xargs" and _xargs_runs_kill(args)
    if lookup_kill and _pipeline_has_pid_lookup(tokens, words, index):
        return f"Kills PIDs found by name lookup: {_PROCESS_KILL_ADVICE}"
    return ""


def check_process_kill(tokens: list[str]) -> tuple[bool, str]:
    """Block killing processes by name, and ``kill`` aimed at every process.

    Blocks ``pkill`` and ``killall``; ``kill`` given PIDs by a ``pgrep`` or
    ``pidof`` substitution; ``xargs kill`` fed by ``pgrep`` or ``pidof`` in the
    same pipeline; and ``kill`` targeting ``-1`` or ``0``. ``kill 1234`` and a
    pipeline of PIDs the agent recorded stay allowed.

    Anchored on :func:`_command_start_indices`, so *tokens* must come from
    :func:`_structural_tokens`, and a mention such as ``grep pkill notes.md``
    is not a command.
    """
    words = _normalise_command_words(tokens)
    for index in _command_start_indices(tokens):
        if index >= len(tokens):
            continue
        reason = _process_kill_reason(tokens, words, index)
        if reason:
            return True, reason
    return False, ""

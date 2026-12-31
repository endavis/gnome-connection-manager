"""Code a command carries inside itself: wrapper payloads, heredocs and substitutions."""

import re

from .commands import _ASSIGNMENT_RE, _COMMAND_KEYWORDS, _COMMAND_PREFIX_WRAPPERS
from .lexer import (
    _COMMENT_WORD_BOUNDARY,
    _SHELL_OPERATORS,
    _OpenConstructError,
    _skip_ansi,
    _skip_backtick,
    _skip_brace,
    _skip_dollar,
    _skip_paren,
    _skip_single,
    _strip_shell_comments,
)


def _shell_option_end(args: list[str], index: int) -> int:
    """Return the index after the shell option at ``args[index]`` and its values.

    Each ``o`` or ``O`` in a short cluster (``-o``, ``-eo``, ``-oe``, ``+O``)
    takes the next word as a value, and so do ``--rcfile`` and ``--init-file``.
    ``bash -o errexit <<EOF`` must not mistake ``errexit`` for a script (#1007).
    A word that starts with ``-``, ``+`` or ``<``, or is an operator, is never a
    value: no option name looks like that, and ``zsh -opipefail -c`` attaches
    its value, so such a word is read as the next option or the end instead.
    """
    arg = args[index]
    wanted = 1 if arg in {"--rcfile", "--init-file"} else 0
    if not arg.startswith("--"):
        wanted = arg.count("o") + arg.count("O")
    index += 1
    while wanted and index < len(args):
        if args[index] in _SHELL_OPERATORS or args[index].startswith(("-", "+", "<")):
            break
        index += 1
        wanted -= 1
    return index


def _shell_command_string(args: list[str]) -> str | None:
    """Return the command string a shell runs for *args* (its words after its name).

    Walks the options the way the shell does: a short cluster that holds ``c``
    (``-c``, ``-lc``, ``-ec``) selects a command string, an option that takes a
    value skips it, and ``--`` or ``-`` ends the options. The first operand after
    the options is the command string; without ``c`` it is a script file and none
    is returned. The walk stops at an operator word, where the command ends. When
    no operand is left, the last word taken as an option value is the command
    string, as in ``zsh -copipefail '<command>'``.
    """
    has_c = False
    index = 0
    value: str | None = None
    while index < len(args) and args[index] not in _SHELL_OPERATORS:
        arg = args[index]
        if arg in {"--", "-"}:
            index += 1
            break
        if not arg.startswith(("-", "+")):
            break
        if arg.startswith("-") and not arg.startswith("--") and "c" in arg:
            has_c = True
        end = _shell_option_end(args, index)
        value = args[end - 1] if end > index + 1 else value
        index = end
    if not has_c:
        return None
    if index < len(args) and args[index] not in _SHELL_OPERATORS:
        return args[index]
    return value


def _wrapped_payloads(tokens: list[str]) -> list[str]:
    """Return shell payloads from ``bash/sh/zsh/dash -c <payload>`` and ``eval ...``.

    Yields (as a list) the payload strings that would be re-executed by the
    shell wrapper so ``check_command`` can recurse into them.
    """
    shell_names = frozenset({"bash", "sh", "zsh", "dash"})
    payloads: list[str] = []
    i = 0
    while i < len(tokens):
        tok = tokens[i].lower()
        if tok in shell_names:
            payload = _shell_command_string(tokens[i + 1 :])
            if payload is not None:
                payloads.append(payload)
        elif tok == "eval" and i + 1 < len(tokens):
            # eval "..." — join all remaining tokens as a single payload
            payloads.append(" ".join(tokens[i + 1 :]))
            break
        i += 1
    return payloads


# POSIX shells that run their stdin as a *shell* program. A heredoc feeding one
# of these is shell code and must be scanned the way `bash -c <payload>` already
# is.
#
# Deliberately shells only. `python3 - <<EOF`, `perl`, `ruby` and `node` also run
# their stdin, but as Python/Perl/Ruby/JS -- `printenv PYPI_TOKEN` in a Python
# heredoc is a SyntaxError, not a dump. Scanning those bodies for shell patterns
# would block string literals while still missing the real risk
# (`os.system("cat ~/.netrc")`), so it buys false positives and no coverage.
# Their bodies stay in the outer token scan, which is unchanged.
_STDIN_INTERPRETERS = frozenset({"bash", "sh", "zsh", "dash"})

# `<<EOF`, `<<-EOF`, `<<'EOF'`, `<<"EOF"`, `<<\EOF`. Groups: (1) the `-` of
# `<<-` (its own group so callers know whether to strip leading tabs), then
# one of (2/3) a quoted delimiter, (4) a backslash-escaped one, or (5) a bare
# one.
_HEREDOC_START = re.compile(
    r"<<(-)?\s*(?:(['\"])([A-Za-z_][A-Za-z0-9_]*)\2|\\([A-Za-z_][A-Za-z0-9_]*)|([A-Za-z_][A-Za-z0-9_]*))"
)


# Characters that end the delimiter word after `<<`: a blank or a shell
# metacharacter. Anything else, such as `\r`, is still part of the word.
_HEREDOC_WORD_ENDS = frozenset(" \t|&;()<>")


def _heredoc_terminator(line: str, strip_leading_tabs: bool) -> str:
    """Return *line* as the shell would compare it to the heredoc delimiter.

    Plain ``<<`` heredocs end only on a line that *exactly* equals the
    delimiter -- a real shell does not strip surrounding whitespace, so a
    terminator with leading or trailing blanks does not end the body (#1007,
    gap 2). ``<<-`` additionally strips leading tab characters -- not any
    other whitespace -- from both the terminator and the body before the
    shell compares them.
    """
    return line.lstrip("\t") if strip_leading_tabs else line


def _heredoc_logical_line(lines: list[str], start: int, join: bool) -> tuple[str, int]:
    """Return the body line starting at *start* as bash reads it, and the next index.

    With an unquoted delimiter (*join*), bash joins a line ending in an odd
    number of backslashes with the next one, dropping that backslash, before
    comparing it to the delimiter: ``EO\\`` then ``F`` ends a ``<<EOF`` body
    (#1113). An even count is an escaped backslash and joins nothing.
    """
    text = lines[start]
    index = start + 1
    while join and index < len(lines) and (len(text) - len(text.rstrip("\\"))) % 2 == 1:
        text = text[:-1] + lines[index]
        index += 1
    return text, index


def _reads_stdin_as_code(words: list[str]) -> bool:
    """Whether the command in *words* will execute a heredoc body as a program.

    `bash <<EOF` and `sh -s <<EOF` run their body as shell; `bash script.sh
    <<EOF` and `cat >> notes.md <<EOF` feed it to something as input. The
    difference is whether a script argument appears before the heredoc operator.

    A wrapper (`env`, `sudo`, `nice`, `command`) or a leading `NAME=value`
    assignment is skipped first, so `env bash <<EOF` resolves to `bash`.
    """
    index = 0
    while index < len(words):
        word = words[index]
        base = word.rsplit("/", 1)[-1].lower()
        if base in _COMMAND_PREFIX_WRAPPERS or _ASSIGNMENT_RE.match(word):
            index += 1
            continue
        break
    if index >= len(words):
        return False
    if words[index].rsplit("/", 1)[-1].lower() not in _STDIN_INTERPRETERS:
        return False
    index += 1
    while index < len(words):
        word = words[index]
        if word.startswith("<<"):
            break
        if word == "-":
            return True  # explicit "read the program from stdin"
        if word.startswith(("-", "+")):
            index = _shell_option_end(words, index)  # the option and its values
            continue
        return False  # a script path: the heredoc is that script's input
    return True  # bare `bash <<EOF` reads the program from stdin


# Returned by `_heredoc_marker_match` as the open "quote" once a line nests an
# expansion inside a double quote, where bash's quoting is no longer
# a single flat state this scan can follow (#1011).
_QUOTING_UNCLEAR = "$("


def _heredoc_marker_match(line: str, quote: str = "") -> tuple[re.Match[str] | None, str]:
    """Return the first ``_HEREDOC_START`` match outside quotes and comments.

    A bare ``.search()`` over the raw line, as used before this fix, takes any
    ``<<`` on the line -- including one inside a quoted string. ``echo
    "<<EOF"`` was therefore mistaken for a real heredoc marker, and the lines
    after it were dropped from the credential-read check as though they were
    its body (regression from #1010, gap 1). This walks the line with the same
    quote-and-comment state machine :func:`_strip_shell_comments` uses --
    single- and double-quoted runs are skipped, a backslash escapes the next
    character outside single quotes, and an unquoted ``#`` ends the scan --
    and only tries the marker regex where that state is bare.

    *quote* is the quote still open from the previous line, and the second
    item returned is the quote still open at the end of this one, so a
    ``<<EOF"`` that closes a string opened on an earlier line is not taken as
    a marker either (#1011).

    Inside a double quote, ``$(``, ``${`` or a backtick starts an expansion
    whose own quotes nest (``"$(echo "x")"``, ``"${x:-"y"}"``), which a flat
    quote state cannot follow. The scan stops there and returns ``_QUOTING_UNCLEAR`` as the quote,
    so the caller can fail closed.
    """
    found: re.Match[str] | None = None
    word_start = not quote
    index = 0
    while index < len(line):
        char = line[index]
        if quote == "'":
            if char == "'":
                quote = ""
            index += 1
            continue
        if char == "\\" and index + 1 < len(line):
            index += 2
            word_start = False
            continue
        if quote:
            if char == "`" or line.startswith(("$(", "${"), index):
                return found, _QUOTING_UNCLEAR
            if char == quote:
                quote = ""
            index += 1
            continue
        if char in "'\"":
            quote = char
            index += 1
            word_start = False
            continue
        if char == "#" and word_start:
            break  # the rest of the line is a comment
        if line.startswith("<<<", index):
            # A here-string, not a heredoc: its word is on this line and
            # nothing after it is a body. Matching from the second `<` read
            # `<<<EOF` as a heredoc on EOF (#1025).
            index += 3
            word_start = True
            continue
        if line.startswith("$((", index) or (word_start and line.startswith("((", index)):
            # Arithmetic, where `<<` is a left shift: `$((1<<EOF))` is no
            # heredoc (#1025). Skip to the matching `))`. Arithmetic left open
            # at the end of the line is unclear, so fail closed.
            end = _arithmetic_end(line, index + (1 if char == "$" else 0))
            if end is None:
                return found, _QUOTING_UNCLEAR
            index = end
            word_start = False
            continue
        if found is None and char == "<" and line[index + 1 : index + 2] == "<":
            found = _HEREDOC_START.match(line, index)
        word_start = char in _COMMENT_WORD_BOUNDARY
        index += 1
    return found, quote


def _arithmetic_end(line: str, start: int) -> int | None:
    """Return the index just past the ``))`` closing the ``((`` at *start*.

    Counts parentheses, so ``$(( (1<<2) ))`` closes at the outer pair. Returns
    None when the line ends first.
    """
    depth = 0
    for index in range(start, len(line)):
        if line[index] == "(":
            depth += 1
        elif line[index] == ")":
            depth -= 1
            if depth == 0:
                return index + 1
    return None


def _heredocs(
    lines: list[str], *, unclear_as_body: bool = False
) -> list[tuple[int, list[str], int, int]]:
    """Find each heredoc in *lines*.

    Returns ``(marker_line, owner_words, body_start, body_end)`` per heredoc:
    the line holding the ``<<`` marker, the words of the command that owns it,
    and the body as the half-open line range ``[body_start, body_end)``. The
    terminator, when present, is line ``body_end``.

    *lines* must be the command split at ``\\n`` only, as bash splits it, not
    by ``str.splitlines()``, which also breaks at ``\\r``, ``\\v``, ``\\f`` and
    other characters bash keeps inside a line (#1102).

    When the delimiter is unclear or never terminated, where the body ends is
    unknown. By default the heredoc is then left out, so a caller stripping
    bodies keeps every later line in its scans. With *unclear_as_body* it is
    returned with its body running to the last line, so a caller re-scanning
    bodies as code checks every later line too. Either way the guess errs
    toward checking more.
    """
    found: list[tuple[int, list[str], int, int]] = []
    quote = ""  # a quote left open by an earlier line; a body never changes it
    index = 0
    while index < len(lines):
        match, quote = _heredoc_marker_match(lines[index], quote)
        if quote == _QUOTING_UNCLEAR:
            # A command substitution inside a double quote: its own quotes
            # nest, so whether a later `<<` is a marker is unclear. Stop
            # finding heredocs, as for a marker line ending inside a quote.
            break
        if not match:
            index += 1
            continue
        if quote:
            # The marker line ends inside a quote, which the shell keeps
            # reading into the lines that look like the body. Where the body
            # really starts is unclear, so stop finding heredocs: nothing from
            # here on is stripped, and every later line stays in the scans.
            break

        # The command owning this heredoc is the last segment before it.
        words = re.split(r"[;&|]", lines[index][: match.start()])[-1].split()

        after = lines[index][match.end() : match.end() + 1]
        if after and after not in _HEREDOC_WORD_ENDS:
            # The delimiter word goes on past what the marker regex took, e.g.
            # a trailing `\r`, so the shell's delimiter is not the one matched
            # here and where the body ends is unknown (#1102).
            if unclear_as_body:
                found.append((index, words, index + 1, len(lines)))
            break

        strip_leading_tabs = bool(match.group(1))
        delimiter = match.group(3) or match.group(4) or match.group(5)
        # only a bare delimiter has its body lines joined at a trailing `\`
        join = match.group(5) is not None

        cursor = index + 1
        terminator_end = cursor
        while cursor < len(lines):
            logical, terminator_end = _heredoc_logical_line(lines, cursor, join)
            if _heredoc_terminator(logical, strip_leading_tabs) == delimiter:
                break
            cursor = terminator_end
        else:
            cursor = len(lines)
        # The terminator matched line by line, without joining
        plain = next(
            (
                k
                for k in range(index + 1, len(lines))
                if _heredoc_terminator(lines[k], strip_leading_tabs) == delimiter
            ),
            len(lines),
        )
        if join and plain != cursor:
            # A shell that did not join lines would end the body elsewhere, so
            # where it ends is unclear: treat it as for an unclear delimiter
            if unclear_as_body:
                found.append((index, words, index + 1, len(lines)))
            break
        if cursor == len(lines) and not unclear_as_body:
            # No terminator. Should this scan's idea of the delimiter differ
            # from the shell's, the rest of the command is not body at all, so
            # leave it in the scans rather than drop it (#1102).
            break

        found.append((index, words, index + 1, cursor))
        # a terminator joined from several lines spans them all
        index = max(cursor + 1, terminator_end)
    return found


def _heredoc_payloads(command: str) -> list[str]:
    """Return the lines of every heredoc body that its receiver will execute.

    `check_command` recurses into `bash -c <payload>` through
    :func:`_wrapped_payloads`, but a heredoc on stdin is not `-c`, so the body
    was never re-scanned. The checks that match a token in any position caught
    it anyway; the ones needing a command position did not, so
    `bash <<EOF cat ~/.netrc EOF` ran while `bash -c "cat ~/.netrc"` was blocked
    (#762).

    Each line is yielded separately because each is its own command to the
    shell, and a command position is what the missing checks require.

    The receiving shell joins a line ending in an odd number of backslashes
    with the next one, whether or not the delimiter was quoted, so the joined
    lines are yielded too (#1122). The physical lines stay as well: inside a
    quoted string in the script a backslash-newline is kept, and checking both
    readings covers either.
    """
    lines = command.split("\n")  # bash ends a line only at \n (#1102)
    payloads: list[str] = []
    for _marker, words, body_start, body_end in _heredocs(lines, unclear_as_body=True):
        if _reads_stdin_as_code(words):
            body = lines[body_start:body_end]
            payloads += [line for line in body if line.strip()]
            # `<<-` strips each line's leading tabs before the shell joins
            # them; joining both readings covers either operator
            for reading in (body, [line.lstrip("\t") for line in body]):
                payloads += [
                    line
                    for line in _joined_continuation_lines(reading)
                    if line.strip() and line not in body and line not in payloads
                ]
    return payloads


def _expansion_payloads(text: str, i: int, payloads: list[str], *, in_double: bool) -> None:
    """Collect the ``$(...)`` and backtick bodies inside a ``${...}`` at *i*.

    A default or alternate value (``${x:-$(cmd)}``) is expanded by the shell, so
    the command in it runs. The end of the expansion comes from
    :func:`_skip_brace`, the function every caller uses to step past it, and the
    text inside is read with the same quoting rules, so this scan and the skip
    cannot disagree about where the expansion ends or which parts are quoted.
    *in_double* says the expansion sits in a double quote, where a ``'`` is an
    ordinary character; bare, it quotes.
    Text that cannot be read is left unreported, as the caller skips the whole
    expansion anyway.
    """
    try:
        stop = _skip_brace(text, i + 2, in_double=in_double) - 1
        j = i + 2
        while j < stop:
            char = text[j]
            if char == "\\":
                j += 2
            elif char == "'" and not in_double:
                j = _skip_single(text, j + 1)
            elif char == '"':
                j = _double_quoted_payloads(text, j + 1, payloads)
            elif char == "`":
                end = _skip_backtick(text, j + 1)
                payloads.append(text[j + 1 : end - 1])
                j = end
            elif text.startswith("$(", j) and not text.startswith("$((", j):
                end = _skip_paren(text, j + 2)
                payloads.append(text[j + 2 : end - 1])
                j = end
            elif text.startswith("${", j):
                _expansion_payloads(text, j, payloads, in_double=in_double)
                j = _skip_dollar(text, j, ansi=not in_double, in_double=in_double)
            elif char == "$":
                j = _skip_dollar(text, j, ansi=not in_double, in_double=in_double)
            else:
                j += 1
    except _OpenConstructError:
        return


def _double_quoted_payloads(text: str, i: int, payloads: list[str]) -> int:
    """Collect the bodies of ``$(...)`` and backticks in a double-quoted string.

    *i* is the index after the opening ``"``. Returns the index after the
    closing quote. An arithmetic ``$((...))`` and an escaped ``\\$`` hold no
    command, and are skipped.
    """
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
        elif char == '"':
            return i + 1
        elif char == "`":
            end = _skip_backtick(text, i + 1)
            payloads.append(text[i + 1 : end - 1])
            i = end
        elif text.startswith("$(", i) and not text.startswith("$((", i):
            end = _skip_paren(text, i + 2)
            payloads.append(text[i + 2 : end - 1])
            i = end
        elif char == "$":
            if text.startswith("${", i):
                _expansion_payloads(text, i, payloads, in_double=True)
            i = _skip_dollar(text, i, ansi=False)
        else:
            i += 1
    raise _OpenConstructError


def _heredoc_body_payloads(body: str, payloads: list[str]) -> None:
    """Collect the ``$(...)`` and backtick bodies in an unquoted-delimiter heredoc body.

    The shell expands these in such a body as it does inside double quotes,
    except that a ``"`` is an ordinary character. An arithmetic ``$((...))``
    and an escaped ``\\$`` hold no command. A construct that cannot be read is
    passed over a character at a time.
    """
    i = 0
    while i < len(body):
        char = body[i]
        try:
            if char == "\\":
                i += 2
            elif char == "`":
                end = _skip_backtick(body, i + 1)
                payloads.append(body[i + 1 : end - 1])
                i = end
            elif body.startswith("$((", i):
                i = _skip_paren(body, i + 2)
            elif body.startswith("$(", i):
                end = _skip_paren(body, i + 2)
                payloads.append(body[i + 2 : end - 1])
                i = end
            elif char == "$":
                if body.startswith("${", i):
                    _expansion_payloads(body, i, payloads, in_double=True)
                i = _skip_dollar(body, i, ansi=False)
            else:
                i += 1
        except _OpenConstructError:
            i += 1


def _consume_heredoc_bodies(
    command: str, pos: int, pending: list[tuple[str, bool, bool]], payloads: list[str]
) -> int:
    """Read the bodies of the heredocs in *pending*, starting at line start *pos*.

    Each entry is ``(delimiter, unquoted, strip_tabs)``. The body of a
    quoted-delimiter heredoc is skipped; the substitutions in an unquoted one
    are collected into *payloads*. Returns the index after the last terminator.
    """
    for delimiter, unquoted, strip_tabs in pending:
        body: list[str] = []
        while pos < len(command):
            newline = command.find("\n", pos)
            line_end = len(command) if newline == -1 else newline
            line = command[pos:line_end]
            pos = line_end + 1
            logical = line
            if unquoted:
                # Bash joins a line ending in an odd number of backslashes
                # with the next before comparing it to the delimiter, as
                # :func:`_heredoc_logical_line` does.
                joined_to = pos
                while (len(logical) - len(logical.rstrip("\\"))) % 2 == 1 and joined_to < len(
                    command
                ):
                    next_end = command.find("\n", joined_to)
                    next_end = len(command) if next_end == -1 else next_end
                    logical = logical[:-1] + command[joined_to:next_end]
                    joined_to = next_end + 1
                if (logical.lstrip("\t") if strip_tabs else logical) == delimiter:
                    pos = joined_to
                    break
            elif (line.lstrip("\t") if strip_tabs else line) == delimiter:
                break
            body.append(line)
        if unquoted:
            _heredoc_body_payloads("\n".join(body), payloads)
    return min(pos, len(command))


def _opens_subshell(command: str, i: int) -> bool:
    """Whether the ``(`` at *i* opens a subshell rather than something else.

    Not a subshell: ``$(``, ``<(`` and ``>(`` (read elsewhere), an assignment
    ``name=(...)`` or ``name+=(...)``, and a function definition ``f()``. A
    ``(`` right after a reserved word (``then(...)``, ``do(...)``) is one.
    """
    previous = command[i - 1] if i else " "
    if previous in "$<>=":
        return False
    if previous.isalnum() or previous == "_":
        word = re.search(r"[^\s;&|()<>]*\Z", command[:i])
        return word is not None and word.group() in _COMMAND_KEYWORDS
    return True


def _substitution_payloads(command: str) -> list[str]:
    """Return the body of each command substitution, process substitution and subshell.

    These bodies are shell the current shell runs: ``$(...)`` and backticks
    (bare or inside double quotes), ``<(...)`` and ``>(...)``, and a ``(...)``
    group in command position. :func:`check_command` re-scans each one, as it
    does a ``bash -c`` payload, so a check anchored on a command position
    sees the command inside. Text in single quotes, ``$'...'``, an escaped
    ``$``, an arithmetic ``$((...))``, an array literal ``a=(...)`` and a
    function definition ``f()`` hold no such body and are skipped, as is the
    body of a heredoc with a quoted delimiter. The body of one with an
    unquoted delimiter is read for substitutions.

    A nested body is returned inside its parent only; :func:`check_command`
    reaches it through :func:`_all_substitution_payloads`. A construct that
    cannot be read, such as a heredoc inside ``$(...)``, is passed over and the
    scan goes on after its first character, so a later substitution is found.
    """
    payloads: list[str] = []
    pending: list[tuple[str, bool, bool]] = []
    i = 0
    while i < len(command):
        start = i
        char = command[i]
        previous = command[i - 1] if i else " "
        try:
            if char == "\\":
                i += 2
            elif char == "'":
                i = _skip_single(command, i + 1)
            elif char == '"':
                i = _double_quoted_payloads(command, i + 1, payloads)
            elif command.startswith("$'", i):
                i = _skip_ansi(command, i + 2)
            elif command.startswith("$((", i):
                i = _skip_paren(command, i + 2)
            elif command.startswith("$(", i) or (char in "<>" and command.startswith("(", i + 1)):
                end = _skip_paren(command, i + 2)
                payloads.append(command[i + 2 : end - 1])
                i = end
            elif char == "$":
                if command.startswith("${", i):
                    _expansion_payloads(command, i, payloads, in_double=False)
                i = _skip_dollar(command, i, ansi=False)
            elif char == "`":
                end = _skip_backtick(command, i + 1)
                payloads.append(command[i + 1 : end - 1])
                i = end
            elif char == "(" and _opens_subshell(command, i):
                end = _skip_paren(command, i + 1)
                payloads.append(command[i + 1 : end - 1])
                i = end
            elif char == "<" and previous != "<" and (marker := _HEREDOC_START.match(command, i)):
                after = command[marker.end() : marker.end() + 1]
                if after and after != "\n" and after not in _HEREDOC_WORD_ENDS:
                    # The delimiter word goes on past what the marker regex
                    # took, so the shell's delimiter is not the one matched
                    # and where the body ends is unknown. Register no
                    # heredoc, so the lines that follow are read as commands,
                    # as :func:`_heredocs` leaves such a body unstripped.
                    i = marker.end()
                    continue
                delimiter = marker.group(3) or marker.group(4) or marker.group(5)
                pending.append((delimiter, marker.group(5) is not None, bool(marker.group(1))))
                i = marker.end()
            elif char == "\n" and pending:
                i = _consume_heredoc_bodies(command, i + 1, pending, payloads)
                pending.clear()
            else:
                i += 1
        except _OpenConstructError:
            i = start + 1
    return list(dict.fromkeys(payloads))


def _unquoted_heredoc_bodies(command: str) -> list[str]:
    """Return the body of each heredoc in *command* whose delimiter is unquoted."""
    lines = command.split("\n")
    bodies: list[str] = []
    for marker_line, _words, body_start, body_end in _heredocs(lines, unclear_as_body=True):
        match, _quote = _heredoc_marker_match(lines[marker_line])
        if match is not None and match.group(5) is None:
            continue  # a quoted delimiter: the body is not expanded
        bodies.append("\n".join(lines[body_start:body_end]))
    return bodies


# Most substitution bodies read from one command, so a pathological input
# cannot make the scan unbounded.
_MAX_SUBSTITUTION_PAYLOADS = 256


def _all_substitution_payloads(command: str) -> list[str] | None:
    """Return every substitution body in *command*, nested ones included.

    Nesting is followed here, one level at a time, so it does not use the
    recursion budget of :func:`check_command`. Returns None when the input
    holds more than ``_MAX_SUBSTITUTION_PAYLOADS`` bodies, which the caller
    treats as unreadable.
    """
    result: list[str] = []
    seen = {command}
    queue = [command]
    while queue:
        text = queue.pop(0)
        found = _substitution_payloads(_strip_shell_comments(_without_heredoc_bodies(text)))
        for body in _unquoted_heredoc_bodies(text):
            _heredoc_body_payloads(body, found)
        for payload in found:
            if payload in seen:
                continue
            seen.add(payload)
            if len(result) >= _MAX_SUBSTITUTION_PAYLOADS:
                return None
            result.append(payload)
            queue.append(payload)
    return result


def _joined_continuation_lines(lines: list[str]) -> list[str]:
    """Join each line ending in an odd number of backslashes with the next one.

    The trailing backslash is dropped, as the shell drops a backslash-newline.
    An even count is an escaped backslash and joins nothing.
    """
    joined: list[str] = []
    current: str | None = None
    for line in lines:
        current = line if current is None else current[:-1] + line
        if (len(current) - len(current.rstrip("\\"))) % 2 == 0:
            joined.append(current)
            current = None
    if current is not None:
        joined.append(current)
    return joined


def _without_heredoc_bodies(command: str) -> str:
    """Return *command* with every heredoc body and terminator line removed.

    A body is the receiver's stdin, not its arguments. The credential-read
    check scans a reader's arguments past a redirection (#1007, gap 4), so
    without this `cat >> notes.md <<EOF` would read its own body's text as
    file names. A body that is run as code is still checked, line by line,
    through :func:`_heredoc_payloads`.
    """
    lines = command.split("\n")  # bash ends a line only at \n (#1102)
    dropped: set[int] = set()
    for _marker, _words, body_start, body_end in _heredocs(lines):
        dropped.update(range(body_start, body_end + 1))
    return "\n".join(line for number, line in enumerate(lines) if number not in dropped)

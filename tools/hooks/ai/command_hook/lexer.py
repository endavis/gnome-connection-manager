"""Shell tokenising for the dangerous-command hook: words, operators, redirects, comments."""

import re
import shlex

_DYNAMIC_CHARS = frozenset("$`*?[{\\")


def tokenize(command: str) -> list[str]:
    """
    Tokenize command using shlex for proper shell quote handling.

    shlex.split() correctly handles:
    - Double quoted strings: "text with --admin"
    - Single quoted strings: 'text with --force'
    - Embedded quotes: --body="value"
    - Escape sequences

    Returns list of tokens with quotes stripped from values.
    """
    try:
        return shlex.split(command, posix=True)
    except ValueError:
        # Fallback for malformed quotes - try non-POSIX mode
        try:
            return shlex.split(command, posix=False)
        except ValueError:
            # Last resort - simple whitespace split
            return command.split()


_SHELL_OPERATORS = frozenset({"&", "|&", ";", "&&", "||", "|", "(", ")"})

# Every punctuation token the shell reads, longest first, for splitting a run
# that shlex returns as one token (``)&&``, ``;(``).
_SHELL_PUNCTUATION = sorted(
    _SHELL_OPERATORS
    | {"&>>", ";;&", "<<<", ";;", ";&", ">>", "<<", ">&", "<&", "&>", ">|", "<>", "<", ">"},
    key=len,
    reverse=True,
)


def _split_punctuation(run: str) -> list[tuple[str, bool]]:
    """Split a run of shell punctuation into its tokens, longest match first."""
    tokens: list[tuple[str, bool]] = []
    i = 0
    while i < len(run):
        token = next((p for p in _SHELL_PUNCTUATION if run.startswith(p, i)), run[i])
        tokens.append((token, token in _SHELL_OPERATORS))
        i += len(token)
    return tokens


class _OpenConstructError(Exception):
    """Raised when a quote or substitution is not closed, or cannot be read safely."""


# Text inside a substitution that this scanner does not model: a ``case``
# statement (its ``)`` pattern terminators) or a here-document (``<<``).
_UNMODELLED_IN_SUBSTITUTION = re.compile(r"(?<!\w)case(?!\w)|(?<!<)<<(?!<)")


def _skip_single(text: str, i: int) -> int:
    """Return the index after the ``'`` that closes the string opened before *i*."""
    end = text.find("'", i)
    if end == -1:
        raise _OpenConstructError
    return end + 1


def _skip_ansi(text: str, i: int) -> int:
    """Return the index after the end of a ``$'...'`` string whose body starts at *i*."""
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == "'":
            return i + 1
        else:
            i += 1
    raise _OpenConstructError


def _skip_backtick(text: str, i: int) -> int:
    """Return the index after the backtick that closes the one opened before *i*."""
    while i < len(text):
        if text[i] == "\\":
            i += 2
        elif text[i] == "`":
            return i + 1
        else:
            i += 1
    raise _OpenConstructError


def _skip_dollar(text: str, i: int, *, ansi: bool, in_double: bool = False) -> int:
    """Return the index after the ``$`` construct at *i* (``$(``, ``${``, ``$'``).

    *in_double* says the construct sits in a double quote, where a ``'`` inside
    ``${...}`` is an ordinary character.
    """
    if ansi and text.startswith("$'", i):
        return _skip_ansi(text, i + 2)
    if text.startswith("$(", i):
        return _skip_paren(text, i + 2)
    if text.startswith("${", i):
        return _skip_brace(text, i + 2, in_double=in_double)
    return i + 1


def _skip_double(text: str, i: int) -> int:
    """Return the index after the ``"`` that closes the string opened before *i*."""
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
        elif char == '"':
            return i + 1
        elif char == "$":
            i = _skip_dollar(text, i, ansi=False, in_double=True)
        elif char == "`":
            i = _skip_backtick(text, i + 1)
        else:
            i += 1
    raise _OpenConstructError


def _skip_brace(text: str, i: int, *, in_double: bool = False) -> int:
    """Return the index after the ``}`` that closes the ``${`` whose body starts at *i*.

    *in_double* says the expansion sits in a double quote, where a ``'`` and a
    ``$'`` are ordinary text; bare, they quote.
    """
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
        elif char == "'" and not in_double:
            i = _skip_single(text, i + 1)
        elif char == '"':
            i = _skip_double(text, i + 1)
        elif char == "$":
            i = _skip_dollar(text, i, ansi=not in_double, in_double=in_double)
        elif char == "`":
            i = _skip_backtick(text, i + 1)
        elif char == "}":
            return i + 1
        else:
            i += 1
    raise _OpenConstructError


def _skip_paren(text: str, i: int) -> int:
    """Return the index after the ``)`` that closes the construct whose body starts at *i*."""
    start = i
    depth = 1
    while i < len(text):
        char = text[i]
        if char == "\\":
            i += 2
        elif char == "'":
            i = _skip_single(text, i + 1)
        elif char == '"':
            i = _skip_double(text, i + 1)
        elif char == "$":
            i = _skip_dollar(text, i, ansi=True)
        elif char == "`":
            i = _skip_backtick(text, i + 1)
        elif char == "#" and (i == start or text[i - 1].isspace() or text[i - 1] in "&|;()<>"):
            raise _OpenConstructError
        elif char in "()":
            depth += 1 if char == "(" else -1
            i += 1
            if depth == 0:
                if _UNMODELLED_IN_SUBSTITUTION.search(text, start, i):
                    raise _OpenConstructError
                return i
        else:
            i += 1
    raise _OpenConstructError


def _scan_tokens(command: str) -> list[tuple[str, bool]]:
    """Scan *command* left to right; raise ``_OpenConstructError`` when it cannot be read."""
    punctuation = "&|;()<>"
    result: list[tuple[str, bool]] = []
    word_start: int | None = None
    n = len(command)

    def flush(end: int) -> None:
        nonlocal word_start
        if word_start is not None:
            word = command[word_start:end]
            if word in ("case", "[["):
                raise _OpenConstructError
            result.append((word, False))
            word_start = None

    def starts_substitution(at: int) -> bool:
        return command[at] in "<>" and command.startswith("(", at + 1)

    i = 0
    while i < n:
        char = command[i]
        if char.isspace():
            flush(i)
            i += 1
        elif char in punctuation and not starts_substitution(i):
            flush(i)
            j = i
            while j < n and command[j] in punctuation and not starts_substitution(j):
                j += 1
            tokens = _split_punctuation(command[i:j])
            if "((" in command[i:j] or any(text == "<<" for text, _ in tokens):
                raise _OpenConstructError
            result.extend(tokens)
            i = j
        else:
            if word_start is None:
                word_start = i
                if char == "#":
                    end = command.find("\n", i)
                    end = n if end == -1 else end
                    result.extend((piece, False) for piece in command[i:end].split())
                    word_start = None
                    i = end
                    continue
            if char == "\\":
                i += 2
            elif char == "'":
                i = _skip_single(command, i + 1)
            elif char == '"':
                i = _skip_double(command, i + 1)
            elif char == "$":
                i = _skip_dollar(command, i, ansi=True)
            elif char == "`":
                i = _skip_backtick(command, i + 1)
            elif starts_substitution(i):
                i = _skip_paren(command, i + 2)
            else:
                i += 1
            if i > n:
                raise _OpenConstructError
    flush(n)
    return result


def operator_tokens(command: str) -> list[tuple[str, bool]]:
    """
    Split *command* into ``(text, is_operator)`` tokens.

    A single left-to-right character scanner (``shlex`` is not used). Words end
    at top-level whitespace and at top-level punctuation, so operators glued to
    words (``a;b``, ``x&&y``) come out as separate tokens. ``is_operator`` is
    True only for the control operators ``&``, ``|&``, ``;``, ``&&``, ``||``,
    ``|``, ``(`` and ``)``. Redirect punctuation (``>``, ``>&``, ``&>``,
    ``<``, ``;;``) is returned as a word.

    Text the shell reads as one unit stays inside its word, whatever it holds:
    a backslash escape, ``'...'``, ``"..."`` (where ``\\"``, ``\\\\``, ``\\$`` and
    a backslash before a backtick escape), ``$'...'``, ``$(...)``, ``$((...))``,
    ``${...}``, backtick substitution and ``<(...)`` / ``>(...)``, all nested.
    A ``#`` that starts a word begins a comment; its text is returned as words.

    The result never contains an operator the shell would not see. When the
    command holds an unclosed construct, a top-level ``((`` or here-document
    ``<<``, a ``[[`` or ``case`` word, or a substitution holding a comment,
    ``case`` or ``<<``, every whitespace-separated piece is returned as a word.
    Never raises.

    The words-only result can miss an operator but never reports one the shell
    would not see. It suits callers where a missed operator only widens what
    they check (such as ending an argument scan), not callers that need every
    command start. A newline is read as whitespace, not as a separator.
    """
    try:
        return _scan_tokens(command)
    except (_OpenConstructError, RecursionError):
        return [(word, False) for word in command.split()]


_ANSI_C_SIMPLE = {
    "a": "\a",
    "b": "\b",
    "e": "\x1b",
    "E": "\x1b",
    "f": "\f",
    "n": "\n",
    "r": "\r",
    "t": "\t",
    "v": "\v",
    "\\": "\\",
    "'": "'",
    '"': '"',
    "?": "?",
}
_ANSI_C_NUMERIC = re.compile(
    r"([0-7]{1,3})|x([0-9a-fA-F]{1,2})|u([0-9a-fA-F]{1,4})|U([0-9a-fA-F]{1,8})"
)


def _decode_ansi_c(body: str) -> str | None:
    """Return the text bash makes of a ``$'...'`` body, or None when unsure.

    Only the escapes bash defines are decoded: the single-character ones,
    1-3 octal digits (masked to a byte, as bash does), ``\\x`` with 1-2 hex
    digits and ``\\u``/``\\U`` with up to 4/8. Any other escape (``\\c``,
    ``\\N``, a bare ``\\x``) and any non-ASCII text or result give None.
    """
    if not body.isascii():
        return None
    out: list[str] = []
    i = 0
    while i < len(body):
        if body[i] != "\\":
            out.append(body[i])
            i += 1
            continue
        if i + 1 >= len(body):
            return None
        nxt = body[i + 1]
        if nxt in _ANSI_C_SIMPLE:
            out.append(_ANSI_C_SIMPLE[nxt])
            i += 2
            continue
        match = _ANSI_C_NUMERIC.match(body, i + 1)
        if match is None:
            return None
        octal, hex2, hex4, hex8 = match.groups()
        code = int(octal, 8) & 0xFF if octal is not None else int(hex2 or hex4 or hex8, 16)
        if code > 0x7F:
            return None
        out.append(chr(code))
        i = match.end()
    return "".join(out)


def _ansi_word(word: str) -> str | None:
    """Return the text bash passes for a word holding ``$'...'``, or None.

    ``'...'`` is literal, ``$'...'`` is decoded, ``"..."`` loses its quotes and
    the backslash before ``\\``, ``"``, ``$`` and a backtick, and a bare
    backslash escapes the next character. Any ``$`` expansion other than
    ``$'`` is kept as written, as the dynamic target match expects.
    """
    out: list[str] = []
    i = 0
    while i < len(word):
        char = word[i]
        if word.startswith("$'", i):
            end = _skip_ansi(word, i + 2)
            decoded = _decode_ansi_c(word[i + 2 : end - 1])
            if decoded is None:
                return None
            out.append(decoded)
            i = end
        elif char == "'":
            end = _skip_single(word, i + 1)
            out.append(word[i + 1 : end - 1])
            i = end
        elif char == '"':
            end = _skip_double(word, i + 1)
            out.append(re.sub(r'\\([\\"$`])', r"\1", word[i + 1 : end - 1]))
            i = end
        elif char == "\\" and i + 1 < len(word):
            out.append(word[i + 1])
            i += 2
        else:
            out.append(char)
            i += 1
    return "".join(out)


def _exact_operator_tokens(command: str) -> list[str] | None:
    """Return *command* as strings with each real operator as its own token.

    Unlike :func:`operator_tokens` it returns None when the command cannot be
    read, so the caller can tell that apart from a command with no operators.
    An operator keeps its text. A word holding ``$'`` gets the text bash would
    pass (:func:`_ansi_word`), or keeps its raw text when that can't be read. A
    word holding another ``$`` or a backtick loses its quote characters
    (``"$PWD/x"`` becomes ``$PWD/x``). Any other word is dequoted, except that a word whose dequoted
    text is empty or equals an operator string (``'&'``, ``\\&``) keeps its
    raw text, so a token equal to an operator string is always a real operator.
    """
    try:
        scanned = _scan_tokens(command)
    except (_OpenConstructError, RecursionError):
        return None
    result: list[str] = []
    for text, is_operator in scanned:
        if is_operator:
            result.append(text)
            continue
        if "$'" in text:
            try:
                decoded = _ansi_word(text)
            except _OpenConstructError:
                decoded = None
            ok = decoded is not None and decoded and decoded not in _SHELL_OPERATORS
            result.append(decoded if ok and decoded is not None else text)
            continue
        if "$" in text or "`" in text:
            # shlex would expand nothing but could split a substitution; drop
            # the quote characters so `"$PWD/x"` reads as `$PWD/x`, the form
            # the dynamic target match expects
            stripped = text.replace('"', "").replace("'", "")
            result.append(stripped if stripped not in _SHELL_OPERATORS else text)
            continue
        try:
            dequoted = "".join(shlex.split(text))
        except ValueError:
            dequoted = text
        if not dequoted or dequoted in _SHELL_OPERATORS:
            dequoted = text
        result.append(dequoted)
    return result


# Characters a redirect operator is made of. :func:`_redirect_tokens` lexes
# them as punctuation so `>|`, `&>`, `1>>` and a redirect glued to a word
# (`echo x>~/.bashrc`) each yield a standalone operator token (#1051).
_REDIRECT_PUNCTUATION = "<>|&;()"


def _has_quoted_redirect_word(command: str) -> bool:
    """Return True if *command* holds a word that may be a quoted redirect operator.

    A word with quoting or an escape whose remaining characters are all redirect
    punctuation, at least one of them ``<`` or ``>`` (``'>'``, ``"\\>>"``, ``\\>``).
    The tokens the scans read have lost that quoting, so they cannot tell it
    from a real operator (#1134). Over-approximates on purpose: it fails closed.
    Never raises.
    """
    for text, is_operator in operator_tokens(command):
        if is_operator or not any(c in text for c in "'\"\\"):
            continue
        bare = "".join(c for c in text if c not in "'\"\\$")
        if bare and set(bare) <= set(_REDIRECT_PUNCTUATION) and ("<" in bare or ">" in bare):
            return True
    return False


def _newlines_as_separators(text: str) -> str:
    """Return *text* with each unquoted newline written as `` ; ``.

    :func:`tokenize`, :func:`_redirect_tokens` and :func:`_exact_operator_tokens`
    read a newline as whitespace, so a write command's operand scan ran on into
    the next line (#1131). A newline inside ``'...'``, ``"..."``, a backslash
    escape, ``$(...)``, a backtick substitution or ``<(...)`` is not a separator
    and is kept; so is a backslash-newline continuation. Leading and trailing
    newlines are dropped. When *text* holds a here-document, a comment or a
    construct that cannot be read, it is returned unchanged, which keeps the
    old scan.
    """
    body = text.strip("\n")
    if "\n" not in body:
        return body
    out: list[str] = []
    i = 0
    n = len(body)
    try:
        while i < n:
            char = body[i]
            if char == "\n":
                out.append(" ; ")
                i += 1
                continue
            if char == "\\":
                if body.startswith("\n", i + 1):
                    return text
                end = i + 2
            elif char == "'":
                end = _skip_single(body, i + 1)
            elif char == '"':
                end = _skip_double(body, i + 1)
            elif char == "$":
                end = _skip_dollar(body, i, ansi=True)
            elif char == "`":
                end = _skip_backtick(body, i + 1)
            elif char in "<>" and body.startswith("(", i + 1):
                end = _skip_paren(body, i + 2)
            elif char == "<" and body.startswith("<<<", i):
                end = i + 3
            elif char == "<" and body.startswith("<", i + 1):
                return text  # a here-document
            elif char == "#" and (i == 0 or body[i - 1].isspace() or body[i - 1] in "&|;()<>"):
                return text  # a comment
            else:
                end = i + 1
            if end > n:
                return text
            out.append(body[i:end])
            i = end
    except (_OpenConstructError, RecursionError):
        return text
    return "".join(out)


def _redirect_tokens(command: str) -> list[str]:
    """Tokenize *command* with shell operator characters as their own tokens.

    :func:`tokenize` splits on whitespace only, so a redirect glued to a word
    (`echo x>~/.bashrc`) or written as `>|` / `1>>` / `&>` never produced the
    standalone `>`/`>>` token pattern A looks for (#1051). Quoted strings stay
    one token, so `git commit -m "a >> .envrc"` is still not a redirect.
    """
    try:
        lexer = shlex.shlex(command, posix=True, punctuation_chars=_REDIRECT_PUNCTUATION)
        lexer.whitespace_split = True
        lexer.commenters = ""
        return list(lexer)
    except ValueError:
        return tokenize(command)


# Punctuation characters the structural tokenizer splits into standalone
# tokens. Deliberately narrower than shlex's default punctuation set
# (``();<>|&``, used when ``punctuation_chars=True``): including ``(``/``)``
# would split a ``$(...)`` command substitution, separating its trailing ``)``
# from a word like ``--ff-only)`` and turning it into the literal flag --
# letting an *unevaluated* ``--ff-only`` inside the substitution count as a
# real one. ``>`` is also absent, so a redirect like ``2>&1`` or ``1>`` keeps
# its leading digit glued on instead of splitting into a bare ``>`` that no
# longer matches ``_REDIRECT_TOKEN_RE``. ``\n`` is here so an unquoted newline
# ends a command, as the shell reads it, while a quoted one stays inside its
# word (#1007, gap 5).
_MERGE_RULE_PUNCTUATION = "&|;\n"

# Characters after which a ``#`` starts a word, and so a comment.
_COMMENT_WORD_BOUNDARY = frozenset(" \t\n;&|()<>")


def _strip_shell_comments(command: str) -> str:
    """Return *command* without its comments and backslash-newline continuations.

    A ``#`` starts a comment only at the start of a word and outside quotes:
    ``x#y; git merge feature`` and ``echo '#'; git merge feature`` both still
    run the merge. shlex's own ``commenters`` cut at any unquoted ``#``, which
    hid the rest of the line (#1007). A comment runs to the end of its line;
    the newline itself is kept, since it ends the command.
    """
    out: list[str] = []
    quote = ""
    word_start = True  # the next character would start a word
    index = 0
    while index < len(command):
        char = command[index]
        if quote == "'":
            out.append(char)
            if char == "'":
                quote = ""
            index += 1
            continue
        if char == "\\" and index + 1 < len(command):
            if command[index + 1] != "\n":
                out.append(command[index : index + 2])
                word_start = False  # an escaped character is part of a word
            index += 2  # a continuation joins the next line, as the shell does
            continue
        if quote == '"':
            out.append(char)
            if char == '"':
                quote = ""
            index += 1
            continue
        if char in "'\"":
            quote = char
        elif char == "#" and word_start:
            while index < len(command) and command[index] != "\n":
                index += 1
            continue
        word_start = char in _COMMENT_WORD_BOUNDARY
        out.append(char)
        index += 1
    return "".join(out)


_HIDE_REDIRECT = str.maketrans("&|", "\ue000\ue001")


def _protect_redirect_operators(text: str) -> str:
    """Hide the `&` or `|` of each unquoted redirect (`>&`, `<&`, `>|`, `&>`) from shlex.

    Quotes and escapes are tracked, so `echo 'a>' & x`, `& >f`, `&&>f` and `2>&1&`
    keep their separator. A glued `x&>f` gets a space, so `x` stays a word.
    """
    out: list[str] = []
    quote = prev = ""
    index = 0
    while index < len(text):
        char, pair = text[index], text[index : index + 2]
        step = 1
        if char == "\\" and quote != "'":
            step = 2
        elif quote or char in "'\"":
            quote = "" if char == quote else (quote or char)
        elif char in "&|" and (prev == ">" or (char == "&" and prev == "<")):
            char = char.translate(_HIDE_REDIRECT)  # `>&`, `<&`, `>|`
        elif pair in ("&&", "||", "|&"):
            step = 2  # a control operator
        elif pair == "&>":
            char = (" " if out and not out[-1].isspace() else "") + "\ue000"
        out.append(text[index : index + step] if step > 1 else char)
        prev = text[index] if step == 1 and not quote else ""
        index += step
    return "".join(out)


def _structural_tokens(command: str) -> list[str]:
    """Tokenize *command* with each unquoted newline or glued separator as its own token.

    A redirect (`2>&1`, `&>f`, `>|f`) stays one token; dash reads `&>f` as a
    separator and `>f`, the hook as bash does.

    Built on ``shlex.shlex`` directly rather than :func:`tokenize` (``shlex.
    split``), so ``&&``, ``;``, ``|``, ``&`` and an unquoted newline become
    their own tokens the way ``_SHELL_OPERATORS``/``_command_args`` expect.
    ``tokenize()`` treats a newline as ordinary whitespace and leaves a glued
    separator (``hi;``) stuck to its neighbour, so a command position after
    either was invisible to any check anchored on :func:`_command_start_indices`
    (#1011, gap 2) -- the merge rule (:func:`check_merge_to_protected`),
    :func:`check_env_dump` and :func:`check_credential_file_read` all need one.
    The whole command is lexed at once, so a quoted string spanning lines
    stays one word instead of breaking the line it starts on.

    Written for the merge rule (then named ``_merge_rule_tokens``); renamed
    when the other two checks started reusing it (#1011). Its behaviour is
    unchanged by the rename.
    """
    stripped = _protect_redirect_operators(_strip_shell_comments(command))
    try:
        lexer = shlex.shlex(stripped, posix=True, punctuation_chars=_MERGE_RULE_PUNCTUATION)
        lexer.whitespace = " \t\r"
        lexer.whitespace_split = True
        lexer.commenters = ""
        tokens = list(lexer)
    except ValueError:
        # Malformed quoting. Split on whitespace and operators instead, so a
        # glued ``&&git merge`` still yields its own ``git`` token.
        tokens = re.findall(r"[;&|\n]+|[^\s;&|]+", stripped)
    # A run of operators that includes a newline is a separator, whatever else
    # it holds: ``&&\n`` and ``;\n`` both end the command.
    show = str.maketrans("\ue000\ue001", "&|")
    tokens = [token.translate(show) for token in tokens]
    return [
        ";" if "\n" in token and not token.strip(_MERGE_RULE_PUNCTUATION) else token
        for token in tokens
    ]

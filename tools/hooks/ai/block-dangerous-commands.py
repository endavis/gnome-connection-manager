#!/usr/bin/env python3
"""
Claude Code PreToolUse hook to block dangerous command patterns.

This hook intercepts Bash commands and file-edit operations before execution
and blocks those containing dangerous flags or attempting to persist the
ALLOW_AI_READY_TO_MERGE env var to shell configuration files.

Uses shlex to properly parse shell quoting, then checks for dangerous
patterns as standalone tokens (not embedded in quoted argument values).

Exit codes:
  0 - Allow command
  2 - Block command (shows stderr to Claude)

For full documentation, see: docs/development/ai/command-blocking.md
"""

import fnmatch
import importlib
import importlib.util
import json
import os
import re
import subprocess  # nosec B404  # needed for git branch detection
import sys
import types
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING


def _fail_closed(reason: str) -> int:
    """Deny using every supported CLI's contract at once.

    Used when the hook cannot tell which CLI called it (unparsable stdin) or
    when it hits an unexpected internal error. A hook that cannot evaluate a
    command must not let it through, and at that point the calling CLI is
    unknown -- so emit all three contracts together:

    - stdout JSON carrying both ``decision`` (Antigravity) and
      ``permissionDecision`` (Copilot) keys
    - exit code 2 + stderr (Claude/Gemini/Codex)

    Verified against the real CLIs: ``agy`` and ``copilot`` both honour the
    combined payload and both tolerate the extra key and the non-zero exit.
    """
    manual = f"Blocked: {reason}. If intentional, ask the user to run it manually."

    print(
        json.dumps(
            {
                "decision": "deny",
                "reason": manual,
                "permissionDecision": "deny",
                "permissionDecisionReason": manual,
            }
        )
    )
    print(f"BLOCKED: {manual}", file=sys.stderr)
    return 2


# The hook is the entry file plus the parts in ``command_hook/`` beside it (#1489). The
# entry file stays the one every host starts. Parts are loaded under a package name built
# from their directory, so two copies of the hook in one process never share modules and
# ``sys.path`` is left alone.
PARTS_DIR = Path(__file__).resolve().parent / "command_hook"
_PARTS_PACKAGE = f"_command_hook_{hash(str(PARTS_DIR)) & 0xFFFFFFFFFFFFFFFF:x}"


def _load_part(name: str) -> types.ModuleType:
    """Import ``command_hook/<name>.py`` and return it.

    The package is registered once, with its search path set to ``PARTS_DIR``. Any
    failure, such as a missing directory or file, a syntax error or an error the part
    raises on import, surfaces as an ``ImportError`` naming the part and the directory.
    """
    try:
        if _PARTS_PACKAGE not in sys.modules:
            spec = importlib.util.spec_from_file_location(
                _PARTS_PACKAGE,
                PARTS_DIR / "__init__.py",
                submodule_search_locations=[str(PARTS_DIR)],
            )
            if spec is None or spec.loader is None:
                raise ImportError("no loader for the package")
            package = importlib.util.module_from_spec(spec)
            sys.modules[_PARTS_PACKAGE] = package
            try:
                spec.loader.exec_module(package)
            except BaseException:
                del sys.modules[_PARTS_PACKAGE]
                raise
        return importlib.import_module(f"{_PARTS_PACKAGE}.{name}")
    except Exception as error:
        raise ImportError(
            f"part {name!r} in {PARTS_DIR} did not load ({type(error).__name__}: {error})"
        ) from error


# Loading the parts and binding the names below share one ``try``: a part that is empty
# or truncated fails on the binding, and must deny just like a missing one. Run as a
# script the hook denies on any failure; imported by a test it raises.
try:
    if TYPE_CHECKING:
        from tools.hooks.ai.command_hook import (
            commands,
            destructive,
            env_files,
            exposure,
            git_rules,
            github_rules,
            lexer,
            patch_files,
            payloads,
            persistence,
            processes,
            write_targets,
        )
    else:
        lexer = _load_part("lexer")
        commands = _load_part("commands")
        payloads = _load_part("payloads")
        env_files = _load_part("env_files")
        git_rules = _load_part("git_rules")
        github_rules = _load_part("github_rules")
        destructive = _load_part("destructive")
        processes = _load_part("processes")
        exposure = _load_part("exposure")
        patch_files = _load_part("patch_files")
        write_targets = _load_part("write_targets")
        persistence = _load_part("persistence")

    _DYNAMIC_CHARS = lexer._DYNAMIC_CHARS
    tokenize = lexer.tokenize
    operator_tokens = lexer.operator_tokens
    _decode_ansi_c = lexer._decode_ansi_c
    _exact_operator_tokens = lexer._exact_operator_tokens
    _REDIRECT_PUNCTUATION = lexer._REDIRECT_PUNCTUATION
    _has_quoted_redirect_word = lexer._has_quoted_redirect_word
    _newlines_as_separators = lexer._newlines_as_separators
    _redirect_tokens = lexer._redirect_tokens
    _structural_tokens = lexer._structural_tokens
    _GIT_GLOBAL_OPTS_WITH_VALUE = commands._GIT_GLOBAL_OPTS_WITH_VALUE
    _git_subcommand_index = commands._git_subcommand_index
    _RULE_COMMAND_WORDS = commands._RULE_COMMAND_WORDS
    _normalise_command_words = commands._normalise_command_words
    _COMMAND_SEPARATORS = commands._COMMAND_SEPARATORS
    _long_opt_matches = commands._long_opt_matches
    _scan_command_words = commands._scan_command_words
    _is_first_command = commands._is_first_command
    _cwd_moved = commands._cwd_moved
    _first_long_match = commands._first_long_match
    _has_dotdot = commands._has_dotdot
    _command_start_indices = commands._command_start_indices
    _wrapped_payloads = payloads._wrapped_payloads
    _STDIN_INTERPRETERS = payloads._STDIN_INTERPRETERS
    _HEREDOC_START = payloads._HEREDOC_START
    _reads_stdin_as_code = payloads._reads_stdin_as_code
    _heredocs = payloads._heredocs
    _heredoc_payloads = payloads._heredoc_payloads
    _substitution_payloads = payloads._substitution_payloads
    _MAX_SUBSTITUTION_PAYLOADS = payloads._MAX_SUBSTITUTION_PAYLOADS
    _all_substitution_payloads = payloads._all_substitution_payloads
    _without_heredoc_bodies = payloads._without_heredoc_bodies
    ALLOW_AI_READY_TO_MERGE_VAR = env_files.ALLOW_AI_READY_TO_MERGE_VAR
    ENV_PERSISTENCE_TARGETS = env_files.ENV_PERSISTENCE_TARGETS
    _ALLOWED_ENV_PERSISTENCE_WRITES = env_files._ALLOWED_ENV_PERSISTENCE_WRITES
    _ENVRC_EXAMPLE = env_files._ENVRC_EXAMPLE
    _UnresolvedTarget = env_files._UnresolvedTarget
    _UNRESOLVED_TARGET = env_files._UNRESOLVED_TARGET
    _ALLOWED_ENVRC_COPY = env_files._ALLOWED_ENVRC_COPY
    _AI_CLI_SETTINGS_TARGETS = env_files._AI_CLI_SETTINGS_TARGETS
    _matches_dynamic_env_persistence_target = env_files._matches_dynamic_env_persistence_target
    _matches_env_persistence_target = env_files._matches_env_persistence_target
    _is_env_persistence_target = env_files._is_env_persistence_target
    check_push_to_protected = git_rules.check_push_to_protected
    check_delete_protected_branch = git_rules.check_delete_protected_branch
    check_merge_to_protected = git_rules.check_merge_to_protected
    _RELEASE_WORKFLOWS = github_rules._RELEASE_WORKFLOWS
    check_release_commands = github_rules.check_release_commands
    check_blocked_workflow_commands = github_rules.check_blocked_workflow_commands
    _labels_added = github_rules._labels_added
    check_governance_labels = github_rules.check_governance_labels
    check_dangerous_flags = destructive.check_dangerous_flags
    check_dangerous_sequences = destructive.check_dangerous_sequences
    check_destructive_commands = destructive.check_destructive_commands
    check_process_kill = processes.check_process_kill
    check_env_dump = exposure.check_env_dump
    check_credential_file_read = exposure.check_credential_file_read
    _PATCH_READ_LIMIT = patch_files._PATCH_READ_LIMIT
    _unquote_c_path = patch_files._unquote_c_path
    _patch_header_paths = patch_files._patch_header_paths
    _git_work_tree_root = patch_files._git_work_tree_root
    _git_patch_targets = patch_files._git_patch_targets
    _collapse_extglobs = write_targets._collapse_extglobs
    _git_restore_targets = write_targets._git_restore_targets
    _bash_confirmed_write_targets = write_targets._bash_confirmed_write_targets
    check_env_persistence_in_bash = persistence.check_env_persistence_in_bash
    _APPLY_PATCH_TARGET_RE = persistence._APPLY_PATCH_TARGET_RE
    check_env_persistence_in_apply_patch = persistence.check_env_persistence_in_apply_patch
    _resolve_file_path = persistence._resolve_file_path
    _looks_like_file_edit = persistence._looks_like_file_edit
    check_env_persistence_in_file_edit = persistence.check_env_persistence_in_file_edit
except Exception as _load_error:  # broad by design: a hook that cannot load must deny
    if __name__ != "__main__":
        raise
    sys.exit(_fail_closed(f"the hook parts in {PARTS_DIR} did not load ({_load_error})"))

# Secret-shaped environment variable names. THIS IS THE SINGLE SOURCE OF TRUTH:
# `.codex/config.toml`'s `[shell_environment_policy] exclude` list must match it,
# and tests/template/test_secret_env_policy.py asserts the two agree so the
# patterns cannot drift between the hook and the one CLI that can enforce them
# natively (#682).
SECRET_ENV_PATTERNS: tuple[str, ...] = (
    "*_API_KEY",
    "*_SECRET",
    "*_TOKEN",
    "PASSWORD",
    "PYPI_TOKEN",
    "CODECOV_TOKEN",
)


# A commit message is data, but a heredoc carrying one is scanned as arguments,
# so a message that *names* a blocked pattern is refused as if it invoked it
# (#759). The scanner is not taught to recognise prose -- that would mean
# skipping bodies for an allowlist of receivers, where a mistake is a bypass
# (ADR-9019, rule 3). The message is passed by file instead, and this turns the
# block into the redirect that says so. Any data heredoc whose body alone trips
# a block gets the general hint (#1319).
_COMMIT_HEREDOC_REDIRECT = (
    "A commit message passed by heredoc is scanned as command arguments, so a "
    "message naming a blocked pattern is refused. Write the message to "
    "tmp/agents/<agent-type>/ and pass it with `git commit -F <file>` "
    "(.github/CONTRIBUTING.md, Commit Guidelines)."
)

_HEREDOC_BODY_HINT = (
    "A heredoc body is scanned as command arguments, so text naming a blocked "
    "pattern is refused even as data. Write the text to a file under "
    "tmp/agents/<agent-type>/ with the agent's file-edit tool and pass it by path "
    "(AGENTS.md, Temporary Files)."
)


def _is_commit_message_heredoc(command: str) -> bool:
    """Whether *command* is a ``git commit`` whose message arrives by heredoc.

    Detection only -- the body is never inspected, so this adds no parsing to
    the scan and cannot change what is blocked. It changes what the block says.
    """
    for line in command.splitlines():
        match = _HEREDOC_START.search(line)
        if not match:
            continue
        # Only the command that *owns* the heredoc counts. Scanning every line
        # would match a `git commit` example quoted inside another command's
        # body and hand back a redirect that does not apply to it.
        words = re.split(r"[;&|]", line[: match.start()])[-1].split()
        if len(words) >= 2 and words[0].rsplit("/", 1)[-1] == "git" and "commit" in words[1:3]:
            return True
    return False


def redirect_reason(command: str, reason: str) -> str:
    """Append a file-based hint to *reason* when a data heredoc body caused the block.

    Block-and-redirect (`docs/development/ai/enforcement-principles.md`): a block
    that does not say what to do instead costs a turn and teaches nothing. The
    matched reason is kept so the agent still sees which pattern fired.
    """
    if not reason or not _heredoc_body_caused_block(command):
        return reason
    hint = _COMMIT_HEREDOC_REDIRECT if _is_commit_message_heredoc(command) else _HEREDOC_BODY_HINT
    return f"{reason.rstrip('.')}. {hint}"


def _git_command_dir(tokens: list[str], git_idx: int, sub: int) -> tuple[str | None, bool]:
    """Return ``(directory, unresolved)`` for the ``git`` at *git_idx*, from the payload ``cwd``.

    The rule is :func:`git_rules._git_command_dir`; this wrapper passes it the start
    directory, which only the entry file holds (``_PAYLOAD_CWD``).
    """
    return git_rules._git_command_dir(tokens, git_idx, sub, _PAYLOAD_CWD)


def _read_patch_paths(path: str, *, base_dir: str | None, mbox: bool) -> list[str] | None:
    """Return the paths the patch file at *path* names, or ``None`` (see the part).

    The rule is :func:`patch_files._read_patch_paths`; this wrapper passes it the
    size limit, which tests patch on the entry file (``_PATCH_READ_LIMIT``).
    """
    return patch_files._read_patch_paths(
        path, base_dir=base_dir, mbox=mbox, limit=_PATCH_READ_LIMIT
    )


def _branch_where_git_runs(
    tokens: list[str], git_idx: int, sub: int
) -> tuple[str | None, str | None]:
    """Return ``(branch, unresolved_reason)`` for the ``git`` at *git_idx* (#1280)."""
    directory, unresolved = _git_command_dir(tokens, git_idx, sub)
    if unresolved:
        return None, (
            "its working directory cannot be resolved (cd, git -C or a wrapper the hook "
            "cannot fold), so the branch is unknown and treated as protected"
        )
    if directory is None:
        return get_current_branch(), None
    branch = get_current_branch(directory)
    if branch is None and not _is_git_work_tree(directory):
        return None, (
            "the branch in its working directory cannot be read, so the branch is "
            "unknown and treated as protected"
        )
    return branch, None


def _is_git_work_tree(directory: str) -> bool:
    """Return True when *directory* is a readable git work tree (a detached HEAD is one)."""
    try:
        result = subprocess.run(
            ["git", "-C", directory, "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (subprocess.TimeoutExpired, FileNotFoundError):
        return False
    return result.returncode == 0 and result.stdout.strip() == "true"


# The ``cwd`` the host reports in the hook payload (the directory the command
# starts in), set by ``main()``. ``None`` means the hook process's directory.
_PAYLOAD_CWD: str | None = None


def get_current_branch(directory: str | None = None) -> str | None:
    """
    Get the current git branch name, in *directory* or else where the command starts.

    That is the payload's ``cwd`` when the host sent one, else the hook
    process's directory. Returns None if not in a git repository or in
    detached HEAD state.
    """
    where = directory if directory is not None else _PAYLOAD_CWD
    cmd = ["git"] if where is None else ["git", "-C", where]
    try:
        result = subprocess.run(
            [*cmd, "branch", "--show-current"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        if result.returncode == 0:
            return result.stdout.strip() or None
    except (subprocess.TimeoutExpired, FileNotFoundError):
        pass
    return None


def _envrc_example_modified() -> bool:
    """Return True when the example file's bytes differ from HEAD's (#1061).

    The bytes are compared directly, not through ``git diff``: the index flags
    ``--skip-worktree`` and ``--assume-unchanged`` make ``git diff`` skip the
    worktree and report no difference for a swapped file.

    Inside a repo, an example missing from HEAD (untracked, or no commit yet)
    counts as modified: there is nothing to vouch for it. Fails open (False)
    when git is missing, times out or the directory is not a repo: the gated
    ``cp`` is a documented setup step and the hook is a guardrail (ADR-9019).
    """
    try:
        current = Path(_ENVRC_EXAMPLE).read_bytes()
    except OSError:
        return False  # no example to copy, so the `cp` fails on its own
    try:
        inside = subprocess.run(
            ["git", "rev-parse", "--is-inside-work-tree"],
            capture_output=True,
            timeout=5,
        )
        if inside.returncode != 0:
            return False
        # The raw blob, never --filters: those run smudge filters a worktree
        # .gitattributes and repo config choose, which can make swapped
        # content match. Line endings are normalised below instead.
        head = subprocess.run(
            ["git", "cat-file", "blob", f"HEAD:./{_ENVRC_EXAMPLE}"],
            capture_output=True,
            timeout=5,
        )
    except (subprocess.TimeoutExpired, OSError):
        return False
    if head.returncode != 0:
        return True
    # a clean autocrlf checkout differs from the blob only in CRLF
    return current.replace(b"\r\n", b"\n") != head.stdout.replace(b"\r\n", b"\n")


def _is_secret_name(name: str) -> bool:
    """Return True when *name* matches one of SECRET_ENV_PATTERNS."""
    return any(fnmatch.fnmatchcase(name.upper(), pattern) for pattern in SECRET_ENV_PATTERNS)


def check_command(command: str, _depth: int = 0, _expanded: bool = False) -> tuple[bool, str]:
    """
    Check if command contains dangerous patterns.

    Uses shlex to tokenize, then checks for:
    1. Dangerous flags as standalone tokens
    2. Dangerous token sequences
    3. Push to protected branches (regular or force)
    4. Deletion of protected branches
    5. Merge commits on protected branches
    6. Blocked workflow commands
    7. Governance labels
    8. Shell-wrapper payloads (``bash -c``, ``sh -c``, ``eval``) and heredoc
       bodies fed to a shell's stdin (``bash <<EOF``) — recursed up to depth 3
       so all seven checks above gain wrapper coverage. A heredoc consumed as
       *data* (``cat >> file <<EOF``, ``git commit -F - <<EOF``) or run by a
       non-shell interpreter (``python3 - <<EOF``) is not recursed.

    Also blocks process kills by name (``pkill``, ``killall``, ``kill $(pgrep ...)``).

    Returns:
        (is_dangerous, reason)
    """
    raw_tokens = tokenize(command)
    tokens = _normalise_command_words(raw_tokens)

    # Check for dangerous standalone flags
    is_dangerous, reason = check_dangerous_flags(tokens)
    if is_dangerous:
        return True, reason

    # Check for dangerous sequences
    is_dangerous, reason = check_dangerous_sequences(tokens)
    if is_dangerous:
        return True, reason

    # *command* with every heredoc body and terminator line removed. Shared by
    # the three checks below that need a command position across an unquoted
    # newline or a glued separator, or that would otherwise lex a heredoc
    # body's own quoting as part of the surrounding command (#1011).
    stripped = _without_heredoc_bodies(command)

    # Check for environment dumps and credential-store reads. Each check runs on
    # the structural tokens, which find a command after a newline or a glued
    # separator, and also on the `tokenize()` input it had before #1011. That
    # second pass keeps every block the first one would lose to the new
    # tokenizer, such as `cat &>/tmp/x ~/.netrc`, where `&>` splits into a
    # separator `&` and `>/tmp/x`.
    structural = _structural_tokens(stripped)
    for check_tokens in (
        _normalise_command_words(structural),
        _normalise_command_words(_structural_tokens(command)),
    ):
        is_dangerous, reason = check_destructive_commands(check_tokens)
        if is_dangerous:
            return True, reason
    for check, legacy in (
        (partial(check_env_dump, is_secret_name=_is_secret_name), raw_tokens),
        (check_process_kill, raw_tokens),
        (check_credential_file_read, tokenize(stripped)),
    ):
        for check_tokens in (structural, legacy):
            is_dangerous, reason = check(check_tokens)
            if is_dangerous:
                return True, reason

    # Checks that find a `git` or `gh` command by scanning token positions. Each
    # runs on the `tokenize()` tokens and on the structural tokens of the full
    # command: `shlex.split` keeps a glued `true;git` as one word, so the scan
    # missed any command glued to `;`, `&&`, `||`, `|` or `&` (#1023). The
    # first pass keeps every block these checks had before.
    command_structural = _normalise_command_words(_structural_tokens(command))
    for check in (
        partial(check_push_to_protected, branch_at=_branch_where_git_runs),
        check_delete_protected_branch,
        check_blocked_workflow_commands,
        check_release_commands,
        check_governance_labels,
    ):
        # The label check reads only the structural tokens: `tokenize()` keeps an
        # unquoted `;` glued to its word, so it cannot tell that from quoted text (#1523).
        token_sets = (
            (command_structural,)
            if check is check_governance_labels
            else (tokens, command_structural)
        )
        for check_tokens in token_sets:
            is_dangerous, reason = check(check_tokens)
            if is_dangerous:
                return True, reason

    # Check for merge commits on protected branches. The stripped command keeps
    # a heredoc body's stray quote from hiding a later `git merge` (#1011, gap
    # 3); the full command still sees a merge inside a body whose receiver the
    # hook does not recognise as running it, such as `env -i bash <<EOF`.
    # Skipping bodies by receiver alone would be a bypass (ADR-9019, rule 3).
    for source in (stripped, command):
        is_dangerous, reason = check_merge_to_protected(source, _branch_where_git_runs)
        if is_dangerous:
            return True, reason

    # Check for attempts to persist ALLOW_AI_READY_TO_MERGE via Bash
    # Checked on the `tokenize()` tokens and again on tokens that split out
    # redirect operators, which find `>|`, `1>>`, `&>` and glued redirects
    # (#1051). Heredoc bodies are stripped so a body's text is not a redirect.
    # Only the `tokenize()` tokens keep a `;` glued to a word; on the redirect
    # tokens such a word was quoted and is a literal argument (#1093).
    # A third pass runs on the exact operator tokens, where `&`, `|&`, `(` and
    # `)` also end a checkout/restore argument scan. The scan runs on every
    # pass, so the exact pass only adds coverage (#1117).
    # An unquoted newline ends a command, but the tokens drop it: write it as
    # `;` first so a write command's operands end at the line (#1131).
    lined = _newlines_as_separators(stripped)
    exact_tokens = _exact_operator_tokens(lined)
    # A patch file is read only for the top-level command, and not when the
    # command has several lines: the tokens lose a newline, so an earlier line
    # could have written the file (#1105).
    read_patch_files = _depth == 0 and "\n" not in stripped.strip()
    # The redirect tokens lost the quoting of a word like `'>'`, so when the
    # command holds one, the scans read redirect-looking tokens as operands
    # instead of operators that swallow the next word (#1134).
    literal_redirects = _has_quoted_redirect_word(stripped)
    passes: list[tuple[list[str], bool, bool, bool]] = [
        (
            tokenize(_newlines_as_separators(command)),
            True,
            False,
            exact_tokens is not None,
        ),
        (_redirect_tokens(lined), False, False, False),
    ]
    if exact_tokens is not None:
        passes.append((exact_tokens, False, True, False))
    for check_tokens, glued, exact, glued_ends in passes:
        is_dangerous, reason = check_env_persistence_in_bash(
            check_tokens,
            _depth,
            glued_separators=glued,
            exact_operators=exact,
            restore_scan=True,
            read_patch_files=read_patch_files,
            literal_redirects=literal_redirects,
            glued_ends_write_command=glued_ends,
            example_modified=_envrc_example_modified,
        )
        if is_dangerous:
            return True, reason

    # Recurse into shell-wrapper payloads (bash/sh/zsh/dash -c <payload>, eval ...)
    # Depth cap of 3 prevents infinite loops on adversarial inputs.
    if _depth < 3:
        for payload in _wrapped_payloads(tokens) + _heredoc_payloads(command):
            is_dangerous, reason = check_command(payload, _depth + 1)
            if is_dangerous:
                return True, reason

    # Substitution bodies, nested ones included, are collected in one pass and
    # each is checked at one level down, so nesting does not use the wrapper
    # depth budget above. A checked body does not collect its own again.
    if not _expanded:
        try:
            substitutions = _all_substitution_payloads(command)
        except RecursionError:
            substitutions = None
        if substitutions is None:
            return True, "Command substitutions are nested too deeply to scan"
        for payload in substitutions:
            is_dangerous, reason = check_command(payload, _depth + 1, _expanded=True)
            if is_dangerous:
                return True, reason

    return False, ""


def _heredoc_body_caused_block(command: str) -> bool:
    """Whether a data heredoc body, and nothing else, made *command* blocked.

    Detection only: it runs after :func:`check_command` has decided, and
    changes what the block says, never what is blocked (ADR-9019, rules 1 and
    3). True only when the command without its heredoc bodies is allowed, no
    body a shell executes is dangerous (``bash <<EOF`` keeps its plain reason,
    #762), and no command substitution in a body is dangerous.
    """
    if check_command(_without_heredoc_bodies(command))[0]:
        return False
    if any(check_command(p, 1)[0] for p in _heredoc_payloads(command)):
        return False
    try:
        substitutions = _all_substitution_payloads(command)
    except RecursionError:
        return False
    if substitutions is None:
        return False
    return not any(check_command(p, 1, _expanded=True)[0] for p in substitutions)


# Key ``_parse_input`` stores a bare patch-string payload under. Prefixed so it
# cannot collide with a real tool argument name (#1042). ``_parse_input`` also
# strips it from every dict payload, so a tool call cannot set it itself to
# steer ``main()`` past the checks its real tool name would get.
_RAW_PATCH_KEY = "_raw_patch"


def _raw_patch_input(raw: object) -> dict:
    """Wrap a bare patch-text payload so its targets can be checked.

    Returns ``{_RAW_PATCH_KEY: raw}`` when *raw* is a string naming at least one
    ``*** Add/Update/Delete File:`` target, else an empty dict -- the previous
    fallback for any payload that is not a dict.
    """
    if isinstance(raw, str) and _APPLY_PATCH_TARGET_RE.search(raw):
        return {_RAW_PATCH_KEY: raw}
    return {}


def _parse_input(input_data: dict) -> tuple[str, str, dict]:
    """
    Parse tool name, command, and tool_input from hook input.

    Handles three input formats:
    - Claude/Gemini: {"tool_name": "Bash", "tool_input": {"command": "..."}}
    - Copilot CLI:   {"toolName": "bash", "toolArgs": "{\"command\":\"...\"}"}
                     File edits use "create"/"edit" with a "path" key (vendor
                     SDK docs, not a live probe -- #1037); its content key is
                     not confirmed, so this is left unmapped here and
                     ``main()``/``check_env_persistence_in_file_edit`` scan
                     every string value instead of a guessed key name.
    - Antigravity:   {"toolCall": {"name": "run_command",
                      "args": {"CommandLine": "..."}}}

    Copilot's file-edit tool is ``apply_patch``, and its ``toolArgs`` is the
    bare patch text, not JSON. Copilot also runs the Claude-format hooks in
    ``.claude/settings.json`` with ``tool_name: "Edit"`` and that same patch
    text as ``tool_input``. Both were observed from a live ``-p`` session
    (#1042). A patch-shaped string is returned as ``{_RAW_PATCH_KEY: text}``
    so ``main()`` checks its targets instead of seeing an empty dict.

    Returns:
        (tool_name, command, tool_input) tuple where tool_input is the full
        parameter dict (used for file-edit operations). For Antigravity the
        PascalCase args are normalized to the canonical command/file_path/content
        keys the downstream checks expect. ``_resolve_file_path`` reads
        Copilot's "path" key directly, so it needs no normalizing here.
    """
    # Antigravity CLI (agy) format: a nested toolCall with PascalCase args
    # (protojson camelCase envelope). run_command -> args.CommandLine;
    # write_to_file -> args.TargetFile / args.CodeContent. agy 1.4.3 writes with
    # write_file -> args.Path / args.Content and edits in place with
    # edit_file -> args.Path / args.Target / args.Replacement, both observed
    # from a live session (#1006).
    if "toolCall" in input_data:
        tool_call = input_data.get("toolCall") or {}
        tool_name = tool_call.get("name", "")
        args = tool_call.get("args") or {}
        if not isinstance(args, dict):
            args = {}
        tool_input = {
            **args,
            "command": args.get("CommandLine", "") or "",
            "file_path": args.get("TargetFile", "") or args.get("Path", "") or "",
            "content": args.get("CodeContent", "") or args.get("Content", "") or "",
            "new_string": args.get("Replacement", "") or "",
        }
        tool_input.pop(_RAW_PATCH_KEY, None)
        return tool_name, tool_input["command"], tool_input

    # Copilot CLI format uses camelCase keys
    if "toolName" in input_data:
        tool_name = input_data.get("toolName", "")
        tool_args_raw = input_data.get("toolArgs", "{}")
        try:
            # No ``: dict`` annotation here — the Antigravity branch above already
            # binds ``tool_input``, so annotating in this branch reads as a
            # redefinition to mypy. Annotating at function scope instead would
            # narrow the Claude/Gemini branch's ``isinstance`` guard to dead code.
            tool_input = (
                json.loads(tool_args_raw) if isinstance(tool_args_raw, str) else tool_args_raw
            )
            if isinstance(tool_input, dict):
                tool_input.pop(_RAW_PATCH_KEY, None)
        except json.JSONDecodeError:
            tool_input = _raw_patch_input(tool_args_raw)
        return tool_name, tool_input.get("command", ""), tool_input

    # Claude/Gemini format uses snake_case keys
    tool_name = input_data.get("tool_name", "")
    tool_input = input_data.get("tool_input", {})
    if isinstance(tool_input, dict):
        tool_input.pop(_RAW_PATCH_KEY, None)
    else:
        tool_input = _raw_patch_input(tool_input)
    return tool_name, tool_input.get("command", ""), tool_input


def _hook_format(input_data: dict) -> str:
    """Identify which CLI's hook format the input uses.

    Returns one of:
    - "agy": Antigravity CLI (nested ``toolCall``)
    - "copilot": Copilot CLI (``toolName``/``toolArgs``)
    - "default": Claude/Gemini/Codex (``tool_name``/``tool_input``)
    """
    if "toolCall" in input_data:
        return "agy"
    if "toolName" in input_data:
        return "copilot"
    return "default"


LOG_FILE = Path(__file__).parent / "hook-debug.jsonl"


def _log(entry: dict) -> None:
    """Append a JSON log entry. Only active when HOOK_BLOCKCOMMAND_DEBUG=1 is set."""
    if not os.environ.get("HOOK_BLOCKCOMMAND_DEBUG"):
        return
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry) + "\n")
    except OSError:
        pass  # Never fail due to logging


# Claude: Bash · Codex/Copilot: bash · Antigravity: run_command
#
# ``run_shell_command`` (and ``write_file``/``replace`` below) are Gemini CLI's
# tool names. This project no longer ships a Gemini integration, but the names
# are kept on purpose: a downstream project with enterprise Gemini access can
# still point that CLI at this hook, and matching an extra name costs nothing
# while failing to match one would silently remove protection.
#
# All tool-name sets below are lower-case; ``main()`` compares against
# ``tool_name.lower()`` so a CLI that capitalizes its tool name differently
# (or inconsistently) still matches (#1037, decision a).
_BASH_TOOL_NAMES = frozenset({"bash", "run_shell_command", "run_command"})

# File-edit tool names across all supported AI CLIs
# Claude/Codex: Edit, Write, MultiEdit
# Gemini: write_file, replace
# Antigravity (agy): write_to_file (older releases), write_file and edit_file (#1006)
# Copilot CLI: create, edit (vendor SDK docs, not a live probe -- #1037). Its
# content key is not confirmed, so ``main()`` additionally scans every string
# value for these two rather than trusting a guessed key name.
# Codex: apply_patch. Handled on its own path -- see the parser above -- because
# its payload is command-shaped rather than file_path/content.
# Copilot CLI 1.0.104 in -p mode also edits through apply_patch, with the bare
# patch text as its payload (live probe, #1042); _parse_input wraps that under
# _RAW_PATCH_KEY. create/edit stay listed in case another mode still uses them.
_APPLY_PATCH_TOOL_NAME = "apply_patch"

_FILE_EDIT_TOOL_NAMES = frozenset(
    {"edit", "write", "multiedit", "write_file", "replace", "write_to_file", "edit_file", "create"}
)

# Copilot tool names whose content key is not confirmed (#1037): main() scans
# every string value in tool_input for these rather than a guessed key name.
# Gated on the Copilot format too -- "edit" alone would otherwise also match
# Claude's lower-cased "Edit", whose content lives specifically in new_string
# and whose old_string must NOT be scanned (removing the var is safe).
_COPILOT_SCAN_ALL_VALUES_TOOLS = frozenset({"create", "edit"})


def _block_response(fmt: str, reason: str, command: str) -> int:
    """Emit a block response in the format the calling CLI expects.

    - Antigravity ("agy"): print ``{"decision": "deny"}`` to stdout, exit 0.
      Confirmed by probe to hard-block even under
      ``--dangerously-skip-permissions``.
    - Copilot ("copilot"): print ``{"permissionDecision": "deny"}`` to stdout,
      exit 0.
    - Claude/Gemini/Codex ("default"): exit code 2 + stderr message.
    """
    manual = f"Blocked: {reason}. If intentional, ask the user to run it manually."

    if fmt == "agy":
        # Antigravity: deny via stdout JSON {"decision": "deny"}; exit 0.
        print(json.dumps({"decision": "deny", "reason": manual}))
        return 0

    if fmt == "copilot":
        # Copilot CLI: deny via JSON output to stdout
        print(json.dumps({"permissionDecision": "deny", "permissionDecisionReason": manual}))
        return 0

    # Claude/Gemini/Codex: block via exit code 2 + stderr message
    print(
        f"BLOCKED: Operation contains dangerous pattern.\n"
        f"Reason: {reason}\n"
        f"Operation: {command}\n"
        f"\n"
        f"If this is intentional, ask the user to run it manually.",
        file=sys.stderr,
    )
    return 2  # Exit 2 = Block and show stderr to Claude/Gemini/Codex


def main() -> int:
    """Main entry point."""
    try:
        input_data = json.load(sys.stdin)
    except json.JSONDecodeError as e:
        # Deny rather than return 1: no agent treats 1 as a block, so returning
        # it here would let the operation through on unparsable input.
        return _fail_closed(f"hook could not parse its input ({e})")

    tool_name, command, tool_input = _parse_input(input_data)
    fmt = _hook_format(input_data)
    global _PAYLOAD_CWD
    payload_cwd = input_data.get("cwd") if isinstance(input_data, dict) else None
    _PAYLOAD_CWD = payload_cwd if isinstance(payload_cwd, str) and payload_cwd else None
    # Case-insensitive throughout (#1037, decision a): a CLI's own
    # capitalization of a tool name is not part of its contract.
    tool_lower = tool_name.lower()

    _log(
        {
            "raw_input": input_data,
            "tool_name": tool_name,
            "command": command,
            "format": fmt,
        }
    )

    # --- Bash / shell command path ---
    if tool_lower in _BASH_TOOL_NAMES:
        if not command:
            return 0
        is_dangerous, reason = check_command(command)
        if is_dangerous:
            return _block_response(fmt, redirect_reason(command, reason), command)
        return 0

    # --- Bare patch-text path (Copilot apply_patch, either hook format) ---
    #
    # Only the env-persistence check runs: the payload is file content, not a
    # shell command, so scanning it with check_command would block a patch that
    # merely mentions a dangerous command in a doc (#1042). A clean patch falls
    # through rather than returning, so the checks below still see the call.
    raw_patch = tool_input.get(_RAW_PATCH_KEY)
    if isinstance(raw_patch, str):
        is_dangerous, reason = check_env_persistence_in_apply_patch(raw_patch)
        if is_dangerous:
            return _block_response(fmt, reason, f"{tool_name} {raw_patch[:60]}")

    # --- Codex apply_patch path ---
    #
    # Checked as *both* a command and a file edit: the envelope is a shell
    # command (so the dangerous-flag scanning applies to it) and the patch body
    # writes files (so the env-persistence check must see its targets). A call
    # with no `command` falls through instead of returning, so a path + content
    # payload under this name still reaches the shape-based fallback (#1048).
    if tool_lower == _APPLY_PATCH_TOOL_NAME and command:
        is_dangerous, reason = check_command(command)
        if is_dangerous:
            return _block_response(fmt, reason, command)
        is_dangerous, reason = check_env_persistence_in_apply_patch(command)
        if is_dangerous:
            return _block_response(fmt, reason, f"{tool_name} {command[:60]}")
        return 0

    # --- File-edit tool path (Edit/Write/MultiEdit/write_file/replace/create) ---
    if tool_lower in _FILE_EDIT_TOOL_NAMES:
        # Copilot's create/edit content key is not confirmed (#1037): scan
        # every string value rather than trust a guessed key name. Gated on
        # the Copilot format, not just the tool name, so Claude's "Edit"
        # (which lower-cases to the same "edit") keeps its precise,
        # key-based check instead.
        scan_all_values = fmt == "copilot" and tool_lower in _COPILOT_SCAN_ALL_VALUES_TOOLS
        is_dangerous, reason = check_env_persistence_in_file_edit(
            tool_name, tool_input, scan_all_values=scan_all_values
        )
        if is_dangerous:
            file_path = _resolve_file_path(tool_input)
            return _block_response(fmt, reason, f"{tool_name} {file_path}")
        return 0

    # --- Shape-based fallback for a tool name this hook doesn't recognise ---
    #
    # Fails closed on shape rather than falling through to allow (#1037): a
    # new or renamed edit tool, or one this hook has never seen (Copilot's
    # vendor docs are not a live probe), still gets checked when its
    # tool_input carries both a path key and a content key -- the shape of a
    # write. A read-only tool (Read, Grep, Glob, a `view` tool) carries a
    # path but no content key, so it does not match and is still allowed.
    if isinstance(tool_input, dict) and _looks_like_file_edit(tool_input):
        is_dangerous, reason = check_env_persistence_in_file_edit(tool_name, tool_input)
        if is_dangerous:
            file_path = _resolve_file_path(tool_input)
            return _block_response(fmt, reason, f"{tool_name} {file_path}")
        return 0

    return 0


def run() -> int:
    """Invoke :func:`main`, denying rather than propagating any internal error.

    Without this guard an unexpected exception produces no deny payload at all,
    which the stdout-contract CLIs (Antigravity, Copilot) read as "allow".
    """
    try:
        return main()
    # Broad by design: a hook that cannot evaluate a command must deny.
    except Exception as exc:
        return _fail_closed(f"hook raised {type(exc).__name__}: {exc}")


if __name__ == "__main__":
    sys.exit(run())

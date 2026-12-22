"""Environment-variable persistence: the Bash, ``apply_patch`` and file-edit checks."""

import re
from collections.abc import Callable

from .env_files import (
    _ALLOWED_ENV_PERSISTENCE_WRITES,
    _ALLOWED_ENVRC_COPY,
    _ENVRC_EXAMPLE,
    ALLOW_AI_READY_TO_MERGE_VAR,
    _is_env_persistence_target,
    _matches_env_persistence_target,
    _UnresolvedTarget,
)
from .write_targets import _bash_confirmed_write_targets, _bash_interpreter_mentions_target


def check_env_persistence_in_bash(
    tokens: list[str],
    _depth: int = 0,
    *,
    glued_separators: bool = False,
    exact_operators: bool = False,
    restore_scan: bool = True,
    read_patch_files: bool = False,
    literal_redirects: bool = False,
    glued_ends_write_command: bool = False,
    example_modified: Callable[[], bool],
) -> tuple[bool, str]:
    """Block Bash commands that would persist ALLOW_AI_READY_TO_MERGE, or
    that write to a protected file at all.

    Two write classes, split by how confident the match is (#1037, decision b):

    - A *confirmed* write (:func:`_bash_confirmed_write_targets`: redirect,
      ``tee``/``cp``/``mv``/``dd``, ``sed -i``) to an ``ENV_PERSISTENCE_TARGETS``
      file -- a shell rc file, an env file, or ``copilot-hooks.json`` -- is
      blocked whatever its content. A runtime-assembled variable name
      (``v=ALLOW_AI_; echo "export ${v}READY_TO_MERGE=1" >> ~/.bashrc``) is
      blocked this way without the literal string ever needing to appear.
      The only exceptions are the whole commands in
      ``_ALLOWED_ENV_PERSISTENCE_WRITES``, the documented ``.envrc.local``
      setup steps, and only when *_depth* is 0: a wrapped payload is never
      the whole command (#1051).
    - A confirmed write to an ``_AI_CLI_SETTINGS_TARGETS`` file, and the
      script-interpreter *might-write* heuristic
      (:func:`_bash_interpreter_mentions_target`) against any target, still
      require the literal ``ALLOW_AI_READY_TO_MERGE`` string -- the behaviour
      before this issue, kept so ``cp .codex/config.toml ~/.codex/config.toml``
      (a documented, legitimate setup step) is not broken.

    Plain mention of the var name with no write at all (e.g., in a commit
    message, a doc string, or ``git add`` arguments that reference protected
    file paths) is allowed either way.
    """
    var_name = ALLOW_AI_READY_TO_MERGE_VAR
    var_present = any(var_name in t for t in tokens)
    message = (
        f"Blocked: writes to shell or project config files that could persist "
        f"{var_name} are not allowed. Only a human can edit these files."
    )
    unresolved_message = (
        "Blocked: cannot determine which file this command writes (runtime variable, "
        "command substitution, or an unreadable or not-yet-created patch file), so it "
        "could touch a protected file. Use literal paths, or create the patch file in "
        "an earlier command, and retry."
    )

    for target in _bash_confirmed_write_targets(
        tokens,
        glued_separators=glued_separators,
        exact_operators=exact_operators,
        restore_scan=restore_scan,
        read_patch_files=read_patch_files,
        literal_redirects=literal_redirects,
        glued_ends_write_command=glued_ends_write_command,
    ):
        if _matches_env_persistence_target(target, dynamic=True):
            if _depth == 0 and tuple(tokens) in _ALLOWED_ENV_PERSISTENCE_WRITES:
                if tuple(tokens) == _ALLOWED_ENVRC_COPY and example_modified():
                    return True, (
                        f"Blocked: {_ENVRC_EXAMPLE} differs from HEAD, so copying it could "
                        f"persist content that was swapped in. Restore or commit the "
                        f"example, or ask a human to run the copy."
                    )
                continue
            if isinstance(target, _UnresolvedTarget) or not _matches_env_persistence_target(target):
                # Only a stand-in or a shell expansion made it match: the
                # real target is unknown, not a confirmed protected write
                return True, unresolved_message
            return True, message
        if var_present:
            return True, message

    if var_present and _bash_interpreter_mentions_target(tokens):
        return True, message

    return False, ""


# Codex's file-edit tool is ``apply_patch``. Unlike every other agent's
# file-edit tool it carries a *command* rather than ``file_path``/``content``:
#
#     {"tool_name": "apply_patch",
#      "tool_input": {"command": "apply_patch <<PATCH\n*** Begin Patch\n
#                                 *** Update File: ~/.bashrc\n
#                                 +export ALLOW_AI_READY_TO_MERGE=1\n
#                                 *** End Patch\nPATCH"}}
#
# so neither the Bash path nor the file-edit path handled it and the operation
# fell through to "allow" -- letting Codex persist the governance bypass that
# the same edit through Claude's Write tool is blocked from doing (#681).
_APPLY_PATCH_TARGET_RE = re.compile(
    r"^\*\*\* (?:Add|Update|Delete) File: (.+)$",
    re.MULTILINE,
)

# A ``*** Move to:`` line renames the file a `*** Update File:` section is
# editing. Only the original path was ever checked (#1007, gap 1): a patch
# that moves ``x`` to a protected path while adding the env var persisted it
# under the new name without ever being compared against
# ``ENV_PERSISTENCE_TARGETS``.
_APPLY_PATCH_MOVE_RE = re.compile(r"^\*\*\* Move to: (.+)$", re.MULTILINE)


def _apply_patch_edits(command: str) -> list[tuple[str, str]]:
    """Return ``(target_path, added_content)`` for each file in a patch.

    Added content is every ``+``-prefixed line under that target, joined -- the
    lines the patch would introduce. Context and removed lines are ignored
    because only new content can persist a value.

    A section with a ``*** Move to:`` line yields a second entry for the move
    destination, carrying the same added content -- the original path is still
    checked too, since the file exists at both paths from the patch's own
    perspective (before vs. after).
    """
    edits: list[tuple[str, str]] = []
    matches = list(_APPLY_PATCH_TARGET_RE.finditer(command))
    for index, match in enumerate(matches):
        body_start = match.end()
        body_end = matches[index + 1].start() if index + 1 < len(matches) else len(command)
        section = command[body_start:body_end]
        added = [
            line[1:]
            for line in section.splitlines()
            # ``+++`` is a diff header, not added content.
            if line.startswith("+") and not line.startswith("+++")
        ]
        added_content = "\n".join(added)
        edits.append((match.group(1).strip(), added_content))

        move_match = _APPLY_PATCH_MOVE_RE.search(section)
        if move_match:
            edits.append((move_match.group(1).strip(), added_content))
    return edits


def check_env_persistence_in_apply_patch(command: str) -> tuple[bool, str]:
    """Block a Codex ``apply_patch`` that persists the bypass env var.

    Reuses :func:`check_env_persistence_in_file_edit` by normalising each patch
    target into the ``file_path``/``content`` shape that check expects, so the
    protected-target list stays in one place.
    """
    for target, added in _apply_patch_edits(command):
        is_dangerous, reason = check_env_persistence_in_file_edit(
            "apply_patch", {"file_path": target, "content": added}
        )
        if is_dangerous:
            return True, reason
    return False, ""


# Path-shaped keys checked, in order, to resolve a file-edit tool's target.
# ``file_path`` is every CLI's own normalized key (Claude/Codex/Gemini, and
# Antigravity's PascalCase args normalized in ``_parse_input``); ``path`` and
# ``filename`` cover a tool this hook does not recognise by name -- Copilot's
# `create`/`edit` use ``path``, and the shape-based fallback in ``main()``
# routes any other unrecognised write-shaped tool here too (#1037).
_PATH_KEYS = ("file_path", "path", "filename")

# Content-shaped keys checked, in addition to each known tool's own key(s)
# below, so a key no CLI in the per-tool branches uses yet (``new_text``,
# ``file_text``) -- or an unrecognised tool that reuses a common name instead
# of inventing its own -- is still covered (#1037, decision a).
_GENERIC_CONTENT_KEYS = ("content", "new_string", "new_text", "file_text")


def _resolve_file_path(tool_input: dict[str, object]) -> str:
    """Return the first non-empty path-shaped value in *tool_input*."""
    for key in _PATH_KEYS:
        value = tool_input.get(key)
        if value:
            return str(value)
    return ""


def _looks_like_file_edit(tool_input: dict[str, object]) -> bool:
    """Whether *tool_input* has the shape of a file write: a path key plus a
    content key.

    Used by ``main()`` to fail closed on an unrecognised tool name (#1037)
    rather than letting it fall through to allow. A read-only tool (Read,
    Grep, Glob, a ``view`` tool) carries a path but no content key, so it
    does not match.
    """
    has_path = any(tool_input.get(key) for key in _PATH_KEYS)
    has_content = any(key in tool_input for key in _GENERIC_CONTENT_KEYS) or isinstance(
        tool_input.get("edits"), list
    )
    return has_path and has_content


def _all_string_values(value: object) -> list[str]:
    """Return every string found anywhere inside *value*, however it nests.

    Used for Copilot's ``create``/``edit`` tools: the SDK docs that confirm
    those tool names do not confirm a content key (#1037), so rather than
    guess one, every string value in the tool_input is scanned for the
    bypass var name.
    """
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        strings: list[str] = []
        for item in value.values():
            strings.extend(_all_string_values(item))
        return strings
    if isinstance(value, list):
        strings = []
        for item in value:
            strings.extend(_all_string_values(item))
        return strings
    return []


def _generic_content_strings(tool_input: dict[str, object]) -> list[str]:
    """Return the string content under :data:`_GENERIC_CONTENT_KEYS` plus
    ``edits``, unioned with whatever a tool's own key(s) already matched.

    ``edits`` only contributes each item's own added-content key(s)
    (``new_string``/``new_text``), not ``old_string`` -- scanning the text an
    edit *removes* would block the one operation that's actually safe, taking
    the var name back out of a file (#1037, decision a).
    """
    parts: list[str] = []
    for key in _GENERIC_CONTENT_KEYS:
        value = tool_input.get(key)
        if isinstance(value, str):
            parts.append(value)
    edits = tool_input.get("edits")
    if isinstance(edits, list):
        for edit_item in edits:
            if not isinstance(edit_item, dict):
                continue
            for added_key in ("new_string", "new_text"):
                value = edit_item.get(added_key)
                if isinstance(value, str):
                    parts.append(value)
    return parts


def check_env_persistence_in_file_edit(
    tool_name: str, tool_input: dict[str, object], *, scan_all_values: bool = False
) -> tuple[bool, str]:
    """Block file-edit operations (Edit/Write/MultiEdit for Claude/Codex,
    write_file/replace for Gemini, write_to_file/write_file/edit_file for
    Antigravity, create/edit for Copilot) that would
    persist ALLOW_AI_READY_TO_MERGE to a protected file.

    Triggers when the target path (:func:`_resolve_file_path`) is:
    - an ``ENV_PERSISTENCE_TARGETS`` file, whatever the content (#1051), or
    - an ``_AI_CLI_SETTINGS_TARGETS`` file and the new content contains
      ALLOW_AI_READY_TO_MERGE.

    *scan_all_values*: when True, every string value anywhere in *tool_input*
    is scanned instead of relying on a known key name -- set by ``main()``
    for Copilot's ``create``/``edit`` tools, whose content key is not
    confirmed (#1037).
    """
    var_name = ALLOW_AI_READY_TO_MERGE_VAR

    file_path_raw = _resolve_file_path(tool_input)
    if not file_path_raw:
        return False, ""

    if not _is_env_persistence_target(file_path_raw):
        return False, ""

    # A shell rc or env file is run by bash or direnv when loaded, so content
    # that assembles the name (`v=ALLOW_AI_; export ${v}READY_TO_MERGE=1`)
    # persists it without the literal string. Block any edit, as the Bash
    # path does; only AI CLI settings files stay content-gated (#1051).
    if _matches_env_persistence_target(file_path_raw):
        return True, (
            f"Blocked: AI must not edit '{file_path_raw}', a file that could persist "
            f"{var_name}. Only a human can edit this file."
        )

    if scan_all_values:
        new_content_parts = _all_string_values(tool_input)
    else:
        # Collect all new content being written
        new_content_parts = []

        tool_lower = tool_name.lower()

        if tool_lower in ("write", "write_file", "write_to_file", "apply_patch"):
            # Write/write_file (Claude/Gemini/agy) and write_to_file (agy), with
            # agy's args normalized in _parse_input: full file content lives in the
            # 'content' key.
            # apply_patch (Codex) is normalised into the same shape by
            # check_env_persistence_in_apply_patch, one entry per patch target.
            content = str(tool_input.get("content", "") or "")
            new_content_parts.append(content)

        elif tool_lower in ("edit", "replace", "edit_file"):
            # Edit (Claude/Codex), replace (Gemini) and edit_file (agy, its
            # Replacement normalized in _parse_input): new_string key
            new_content_parts.append(str(tool_input.get("new_string", "") or ""))

        elif tool_lower == "multiedit":
            # MultiEdit: edits is a list of {old_string, new_string} dicts
            edits = tool_input.get("edits", [])
            if isinstance(edits, list):
                for edit_item in edits:
                    if isinstance(edit_item, dict):
                        new_content_parts.append(str(edit_item.get("new_string", "") or ""))

        # Union with a generic key scan, so a key none of the branches above
        # uses (or an unrecognised tool routed here by the shape-based
        # fallback in main()) is still covered (#1037, decision a).
        new_content_parts += _generic_content_strings(tool_input)

    # Check if any new content contains the env var name
    combined = "\n".join(new_content_parts)
    if var_name in combined:
        return True, (
            f"Blocked: AI must not persist {var_name} to '{file_path_raw}'. "
            f"Only a human can set this variable in their environment."
        )

    return False, ""

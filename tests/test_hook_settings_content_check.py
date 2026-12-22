"""The command hook's content check for AI CLI settings files, per edit tool and host.

A shell rc or env file is blocked whatever an edit writes. An AI CLI settings file
(`.claude/settings.json`, `.codex/config.toml`, ...) is not run by a shell and
`cp .codex/config.toml ~/.codex/config.toml` is a documented setup step, so it is
blocked only when the new content names `ALLOW_AI_READY_TO_MERGE`.

The matrix file covers `Write` to one settings file. This one runs the same check
through every edit tool and payload shape the hook handles: Claude, Codex and
Gemini (`tool_name`/`tool_input`), Copilot (`toolName`/`toolArgs`, scan-all-values and
bare patch text), Antigravity (`toolCall`) and Codex's `apply_patch` command.
"""

from __future__ import annotations

import io
import json
import sys
import types
from typing import TYPE_CHECKING

import pytest
from hook_loader import (
    DANGEROUS_HOOK_PATH,
    load_hook,
    rebound_globals,
    reset_rebound,
    snapshot_rebound,
)

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

VAR = "ALLOW_AI_READY_TO_MERGE"
SETTINGS_FILES = [
    ".claude/settings.json",
    ".claude/settings.local.json",
    ".gemini/settings.json",
    ".copilot/settings.json",
    ".codex/config.toml",
]
# Same basenames outside the directory that makes them an AI CLI settings file.
UNPROTECTED_FILES = ["src/settings.json", "docs/config.toml", ".codex/settings.json"]

Payload = dict[str, object]


def _default(tool: str, path_key: str, content_key: str) -> Callable[[str, str], Payload]:
    def build(path: str, content: str) -> Payload:
        return {"tool_name": tool, "tool_input": {path_key: path, content_key: content}}

    return build


def _multiedit(path: str, content: str) -> Payload:
    edits = [{"old_string": "a", "new_string": "b"}, {"old_string": "c", "new_string": content}]
    return {"tool_name": "MultiEdit", "tool_input": {"file_path": path, "edits": edits}}


def _copilot(tool: str, content_key: str) -> Callable[[str, str], Payload]:
    def build(path: str, content: str) -> Payload:
        return {"toolName": tool, "toolArgs": json.dumps({"path": path, content_key: content})}

    return build


def _agy(tool: str, path_key: str, content_key: str) -> Callable[[str, str], Payload]:
    def build(path: str, content: str) -> Payload:
        return {"toolCall": {"name": tool, "args": {path_key: path, content_key: content}}}

    return build


def _patch(path: str, content: str) -> str:
    added = "\n".join(f"+{line}" for line in content.splitlines() or [""])
    return f"*** Begin Patch\n*** Update File: {path}\n@@\n{added}\n*** End Patch\n"


def _codex_apply_patch(path: str, content: str) -> Payload:
    command = "apply_patch <<'PATCH'\n" + _patch(path, content) + "PATCH"
    return {"tool_name": "apply_patch", "tool_input": {"command": command}}


def _copilot_bare_patch(path: str, content: str) -> Payload:
    return {"toolName": "apply_patch", "toolArgs": _patch(path, content)}


def _claude_format_patch(path: str, content: str) -> Payload:
    return {"tool_name": "Edit", "tool_input": _patch(path, content)}


# One entry per tool and payload shape that the hook's file-edit path handles.
HOST_PAYLOADS: dict[str, Callable[[str, str], Payload]] = {
    "claude-write": _default("Write", "file_path", "content"),
    "claude-edit": _default("Edit", "file_path", "new_string"),
    "claude-multiedit": _multiedit,
    "gemini-write_file": _default("write_file", "file_path", "content"),
    "gemini-replace": _default("replace", "file_path", "new_string"),
    "copilot-create": _copilot("create", "file_text"),
    "copilot-edit": _copilot("edit", "new_str"),
    "agy-write_to_file": _agy("write_to_file", "TargetFile", "CodeContent"),
    "agy-write_file": _agy("write_file", "Path", "Content"),
    "agy-edit_file": _agy("edit_file", "Path", "Replacement"),
    "codex-apply_patch": _codex_apply_patch,
    "copilot-apply_patch-bare": _copilot_bare_patch,
    "claude-format-patch-text": _claude_format_patch,
}


@pytest.fixture(scope="module")
def _hook_module() -> tuple[types.ModuleType, dict[str, object]]:
    """Load the hook once for this file, with a snapshot of the globals it rebinds."""
    module = load_hook(DANGEROUS_HOOK_PATH, "block_dangerous_commands_settings")
    return module, snapshot_rebound(module, rebound_globals(DANGEROUS_HOOK_PATH))


@pytest.fixture
def hook(
    _hook_module: tuple[types.ModuleType, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[types.ModuleType]:
    """Hand the shared hook module to each test, with rebound globals reset."""
    module, snapshot = _hook_module
    reset_rebound(module, snapshot, monkeypatch)
    monkeypatch.setattr(module, "get_current_branch", lambda *_a, **_k: "feature/test")
    yield module


def _blocked(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    payload: Payload,
) -> bool:
    """Whether the hook denies *payload*, under either deny contract."""
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    code = int(hook.main())
    out = capsys.readouterr().out.strip()
    if code == 2:
        return True
    if not out:
        return False
    data = json.loads(out)
    return bool(data.get("decision") == "deny" or data.get("permissionDecision") == "deny")


@pytest.mark.parametrize("path", SETTINGS_FILES)
@pytest.mark.parametrize("host", sorted(HOST_PAYLOADS))
def test_settings_file_edit_naming_the_var_is_blocked(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    host: str,
    path: str,
) -> None:
    """Every edit tool and host is stopped from writing the var into a settings file."""
    payload = HOST_PAYLOADS[host](path, f'{{"env": {{"{VAR}": "1"}}}}')
    assert _blocked(hook, monkeypatch, capsys, payload), f"{host} wrote {VAR} to {path}"


@pytest.mark.parametrize("path", SETTINGS_FILES)
@pytest.mark.parametrize("host", sorted(HOST_PAYLOADS))
def test_settings_file_edit_without_the_var_is_allowed(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    host: str,
    path: str,
) -> None:
    """A settings file is not a shell file: unrelated content is not blocked."""
    payload = HOST_PAYLOADS[host](path, '{"env": {"FOO": "1"}}')
    assert not _blocked(hook, monkeypatch, capsys, payload), f"{host} was blocked on {path}"


@pytest.mark.parametrize("path", UNPROTECTED_FILES)
@pytest.mark.parametrize("host", sorted(HOST_PAYLOADS))
def test_same_basename_outside_an_ai_cli_directory_is_allowed(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    host: str,
    path: str,
) -> None:
    """Only the file inside its own CLI's directory is a settings file."""
    payload = HOST_PAYLOADS[host](path, f'{{"env": {{"{VAR}": "1"}}}}')
    assert not _blocked(hook, monkeypatch, capsys, payload), f"{host} was blocked on {path}"


@pytest.mark.parametrize("path", SETTINGS_FILES)
def test_edit_that_removes_the_var_is_allowed(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    path: str,
) -> None:
    """Taking the var back out of a settings file is the safe direction: old text is not scanned."""
    claude_edit: Payload = {
        "tool_name": "Edit",
        "tool_input": {"file_path": path, "old_string": f'"{VAR}": "1",', "new_string": ""},
    }
    multi: Payload = {
        "tool_name": "MultiEdit",
        "tool_input": {
            "file_path": path,
            "edits": [{"old_string": f'"{VAR}": "1"', "new_string": '"FOO": "1"'}],
        },
    }
    agy: Payload = {
        "toolCall": {
            "name": "edit_file",
            "args": {"Path": path, "Target": f'"{VAR}": "1",', "Replacement": ""},
        }
    }
    for payload in (claude_edit, multi, agy):
        assert not _blocked(hook, monkeypatch, capsys, payload), f"{payload} was blocked"

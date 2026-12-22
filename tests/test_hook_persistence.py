"""Direct tests of the hook's environment-variable persistence checks (#1489).

The checks live in ``command_hook/persistence.py``, the files a command writes in
``write_targets.py`` and the patch files it reads in ``patch_files.py``. These tests call
them directly and assert what is blocked or allowed for a given input, never the wording
of a reason, so rewording a message cannot fail them.

Ships with the hook (``tools/hooks/``): it checks shipped code.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest
from hook_loader import DANGEROUS_HOOK_PATH, load_hook

if TYPE_CHECKING:
    import types
    from collections.abc import Callable
    from pathlib import Path

hook: types.ModuleType = load_hook(DANGEROUS_HOOK_PATH, "_hook_persistence")

VAR = "ALLOW_AI_READY_TO_MERGE"


def UNMODIFIED() -> bool:  # noqa: N802  # reason: reads as a constant at the call sites
    """Stand-in for ``_envrc_example_modified`` when the example matches HEAD."""
    return False


def MODIFIED() -> bool:  # noqa: N802  # reason: reads as a constant at the call sites
    """Stand-in for ``_envrc_example_modified`` when the example differs from HEAD."""
    return True


def _bash(
    command: str,
    depth: int = 0,
    *,
    example_modified: Callable[[], bool] = UNMODIFIED,
    read_patch_files: bool = False,
) -> bool:
    """Whether the Bash persistence check blocks *command*."""
    blocked: bool
    blocked, _reason = hook.persistence.check_env_persistence_in_bash(
        hook.tokenize(command),
        depth,
        read_patch_files=read_patch_files,
        example_modified=example_modified,
    )
    return blocked


def _patch(path: Path, body: str) -> str:
    """A ``git apply`` command for a patch file holding *body*, written under *path*."""
    patch = path / "change.patch"
    patch.write_text(body, encoding="utf-8")
    return f"git apply {patch.as_posix()}"


def _unified(target: str) -> str:
    return f"--- a/{target}\n+++ b/{target}\n@@ -1 +1 @@\n-a\n+b\n"


# --- Bash ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "echo hi >> ~/.bashrc",
        "echo hi > ~/.zshrc",
        "echo hi | tee ~/.profile",
        "cp notes.txt .env",
        "mv notes.txt .envrc",
        "sed -i s/a/b/ ~/.bash_profile",
        "echo x > .envrc.local.example",
        "echo x > ~/.config/fish/config.fish",
        f"echo export {VAR}=1 > .claude/settings.json",
        f"echo export {VAR}=1 > .codex/config.toml",
    ],
)
def test_a_write_to_a_protected_file_is_blocked(command: str) -> None:
    assert _bash(command)


@pytest.mark.parametrize(
    "command",
    [
        "echo hi > notes.txt",
        "echo hi >> docs/readme.md",
        "cp a.txt b.txt",
        "cat ~/.bashrc",
        "echo x > .claude/settings.json",
        "echo x > .codex/config.toml",
        "echo x > other/config.fish",
        "git status",
    ],
)
def test_a_write_elsewhere_or_a_read_is_allowed(command: str) -> None:
    assert not _bash(command)


def test_a_settings_file_outside_its_config_directory_is_not_protected() -> None:
    assert not _bash(f"echo export {VAR}=1 > settings.json")


@pytest.mark.parametrize(
    "command",
    [
        "cp .envrc.local.example .envrc.local",
        "echo 'export ENABLE_LSP_TOOL=1' >> .envrc.local",
    ],
)
def test_the_documented_setup_writes_are_allowed_at_the_top_level(command: str) -> None:
    assert not _bash(command)


@pytest.mark.parametrize(
    "command",
    [
        "cp .envrc.local.example .envrc.local",
        "echo 'export ENABLE_LSP_TOOL=1' >> .envrc.local",
    ],
)
def test_the_documented_setup_writes_are_blocked_inside_a_wrapper(command: str) -> None:
    assert _bash(command, depth=1)


def test_the_example_copy_is_blocked_only_when_the_example_was_modified() -> None:
    command = "cp .envrc.local.example .envrc.local"
    assert not _bash(command, example_modified=UNMODIFIED)
    assert _bash(command, example_modified=MODIFIED)


def test_the_example_check_is_not_asked_for_other_commands() -> None:
    def refuse() -> bool:
        raise AssertionError("asked about a command that is not the example copy")

    assert not _bash("echo hi > notes.txt", example_modified=refuse)


def test_a_runtime_assembled_target_is_blocked() -> None:
    assert _bash("echo hi >> $f")
    assert _bash("echo hi >> ~/.bash${x}")


def test_an_interpreter_mentioning_a_target_needs_the_variable_name_to_block() -> None:
    assert not _bash("python3 -c \"open('.bashrc')\"")
    assert _bash(f"python3 -c \"print('{VAR}'); open('.bashrc')\"")
    assert not _bash(f"python3 -c \"print('{VAR}')\"")


def test_the_variable_name_in_a_write_to_an_ordinary_file_is_allowed() -> None:
    assert not _bash(f"echo export {VAR}=1 > notes.txt")


# --- git apply and patch ------------------------------------------------------------------


def test_a_patch_file_naming_a_protected_file_is_blocked(tmp_path: Path) -> None:
    assert _bash(_patch(tmp_path, _unified(".bashrc")), read_patch_files=True)


def test_a_patch_file_naming_an_ordinary_file_is_allowed(tmp_path: Path) -> None:
    assert not _bash(_patch(tmp_path, _unified("src/foo.py")), read_patch_files=True)


def test_a_patch_file_that_is_not_read_is_an_unknown_target(tmp_path: Path) -> None:
    command = _patch(tmp_path, _unified("src/foo.py"))
    assert _bash(command, read_patch_files=False)


def test_a_missing_patch_file_is_an_unknown_target(tmp_path: Path) -> None:
    command = f"git apply {(tmp_path / 'absent.patch').as_posix()}"
    assert _bash(command, read_patch_files=True)


def test_a_check_only_apply_writes_nothing() -> None:
    assert not _bash("git apply --check change.patch")


def test_a_patch_over_the_read_limit_is_unresolvable(tmp_path: Path) -> None:
    patch = tmp_path / "ok.patch"
    # LF endings: on Windows a CRLF file is read back shorter than its size on disk.
    patch.write_bytes(_unified("src/foo.py").encode("utf-8"))
    size = patch.stat().st_size
    read = hook.patch_files._read_patch_paths
    assert read(str(patch), base_dir=None, mbox=False, limit=size)
    assert read(str(patch), base_dir=None, mbox=False, limit=size - 1) is None


def test_a_crlf_patch_is_measured_by_its_size_on_disk(tmp_path: Path) -> None:
    """The read limit counts the bytes on disk, CRLF endings included.

    On Windows, a file opened in text mode is read back with CRLF translated to
    LF, so it comes back shorter than its size and a limit set to that size is
    not enforced. On Linux this passes with or without the fix; it only fails on
    Windows, so Windows CI is what guards it.
    """
    lf = tmp_path / "lf.patch"
    lf.write_bytes(_unified("src/foo.py").encode("utf-8"))
    crlf = tmp_path / "crlf.patch"
    crlf.write_bytes(_unified("src/foo.py").replace("\n", "\r\n").encode("utf-8"))
    size = crlf.stat().st_size
    assert size > lf.stat().st_size
    read = hook.patch_files._read_patch_paths
    expected = read(str(lf), base_dir=None, mbox=False, limit=1_000_000)
    assert expected
    assert read(str(crlf), base_dir=None, mbox=False, limit=size) == expected
    assert read(str(crlf), base_dir=None, mbox=False, limit=size - 1) is None


def test_the_entry_wrapper_passes_its_own_read_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    patch = tmp_path / "ok.patch"
    # LF endings: on Windows a CRLF file is read back shorter than its size on disk.
    patch.write_bytes(_unified("src/foo.py").encode("utf-8"))
    size = patch.stat().st_size
    monkeypatch.setattr(hook, "_PATCH_READ_LIMIT", size - 1)
    assert hook._read_patch_paths(str(patch), base_dir=None, mbox=False) is None
    monkeypatch.setattr(hook, "_PATCH_READ_LIMIT", size)
    assert hook._read_patch_paths(str(patch), base_dir=None, mbox=False)


# --- Write targets ------------------------------------------------------------------------


def test_a_redirect_to_a_protected_file_is_a_write_target() -> None:
    targets = hook.write_targets._bash_confirmed_write_targets(
        hook._redirect_tokens("echo x > ~/.bashrc")
    )
    assert targets == ["~/.bashrc"]


def test_a_redirect_to_an_ordinary_file_is_no_write_target() -> None:
    targets = hook.write_targets._bash_confirmed_write_targets(
        hook._redirect_tokens("echo x > a.txt")
    )
    assert not targets


def test_a_command_that_writes_nothing_has_no_write_target() -> None:
    assert not hook.write_targets._bash_confirmed_write_targets(hook._redirect_tokens("echo x"))


def test_an_extglob_folds_to_a_wildcard() -> None:
    tokens = ["echo", "x", ">", ".envrc.@", "(", "local", ")"]
    assert hook.write_targets._collapse_extglobs(tokens)[3] == ".envrc.*"


def test_a_restore_from_a_revision_into_a_protected_file_is_a_target() -> None:
    tokens = hook.tokenize("git checkout HEAD~1 -- .envrc.local.example")
    assert hook.write_targets._git_restore_targets(tokens, 0)


def test_a_checkout_of_a_branch_is_no_target() -> None:
    assert not hook.write_targets._git_restore_targets(hook.tokenize("git checkout main"), 0)


# --- apply_patch --------------------------------------------------------------------------


def _apply_patch(*sections: str) -> str:
    body = "\n".join(sections)
    return f"apply_patch <<PATCH\n*** Begin Patch\n{body}\n*** End Patch\nPATCH"


@pytest.mark.parametrize(
    "command",
    [
        _apply_patch(f"*** Update File: ~/.bashrc\n+export {VAR}=1"),
        _apply_patch("*** Add File: .env\n+X=1"),
        _apply_patch("*** Update File: notes.txt\n*** Move to: ~/.zshrc\n+x"),
        _apply_patch(f"*** Update File: .claude/settings.json\n+{VAR}"),
    ],
)
def test_an_apply_patch_that_edits_a_protected_file_is_blocked(command: str) -> None:
    blocked, _reason = hook.persistence.check_env_persistence_in_apply_patch(command)
    assert blocked


@pytest.mark.parametrize(
    "command",
    [
        _apply_patch("*** Update File: notes.txt\n+hello"),
        _apply_patch(f"*** Add File: docs/a.md\n+{VAR}"),
        _apply_patch("*** Update File: .claude/settings.json\n+{}"),
        "apply_patch",
    ],
)
def test_an_apply_patch_elsewhere_is_allowed(command: str) -> None:
    blocked, _reason = hook.persistence.check_env_persistence_in_apply_patch(command)
    assert not blocked


# --- File-edit tools ----------------------------------------------------------------------


def _edit(tool: str, tool_input: dict[str, object], *, scan_all: bool = False) -> bool:
    blocked: bool
    blocked, _reason = hook.persistence.check_env_persistence_in_file_edit(
        tool, tool_input, scan_all_values=scan_all
    )
    return blocked


@pytest.mark.parametrize("path", ["~/.bashrc", ".envrc.local", "app/.env", "copilot-hooks.json"])
def test_any_edit_of_a_protected_file_is_blocked(path: str) -> None:
    assert _edit("Write", {"file_path": path, "content": "harmless"})


def test_an_edit_of_a_settings_file_is_blocked_only_with_the_variable_name() -> None:
    path = ".claude/settings.json"
    assert _edit("Write", {"file_path": path, "content": f'{{"env": "{VAR}"}}'})
    assert not _edit("Write", {"file_path": path, "content": "{}"})
    assert _edit("Edit", {"file_path": path, "new_string": VAR})
    assert not _edit("Edit", {"file_path": path, "old_string": VAR, "new_string": ""})
    edit = {"old_string": "a", "new_string": VAR}
    multi: dict[str, object] = {"file_path": path, "edits": [edit]}
    assert _edit("MultiEdit", multi)


def test_an_edit_of_an_ordinary_file_is_allowed() -> None:
    assert not _edit("Write", {"file_path": "notes.txt", "content": VAR})


def test_an_edit_without_a_path_is_allowed() -> None:
    assert not _edit("Write", {"content": VAR})


def test_unknown_content_keys_are_scanned_for_the_variable_name() -> None:
    path = ".codex/config.toml"
    assert _edit("create", {"path": path, "file_text": VAR})
    assert not _edit("create", {"path": path, "file_text": "x"})


def test_scanning_all_values_finds_the_name_under_any_key() -> None:
    path = ".claude/settings.json"
    assert _edit("edit", {"path": path, "weird": {"nested": [VAR]}}, scan_all=True)
    assert not _edit("edit", {"path": path, "weird": {"nested": ["x"]}}, scan_all=True)


def test_a_write_shaped_input_is_recognised_by_its_keys() -> None:
    looks = hook.persistence._looks_like_file_edit
    assert looks({"path": "a", "content": "b"})
    assert looks({"filename": "a", "edits": []})
    assert not looks({"path": "a"})
    assert not looks({"content": "b"})

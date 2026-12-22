"""The dangerous-command hook is an entry file plus the parts beside it (#1489).

``block-dangerous-commands.py`` loads the modules in ``command_hook/``. These tests cover
what that adds: the hook still works from any directory, a part that is missing, broken or
empty makes it deny rather than allow, two copies in one process never share modules, and
the parts keep the structure the split relies on.

Ships with the hook (``tools/hooks/``): it checks shipped code and depends only on the
standard library and pytest.
"""

from __future__ import annotations

import ast
import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from hook_loader import DANGEROUS_HOOK_PATH, load_hook

if TYPE_CHECKING:
    from collections.abc import Callable

ENTRY_PATH: Path = DANGEROUS_HOOK_PATH
HOOK_DIR = ENTRY_PATH.parent
PARTS_PATH = HOOK_DIR / "command_hook"
LAUNCHER_PATH = ENTRY_PATH.with_suffix(".sh")
TESTS_DIR = Path(__file__).resolve().parent

# Each part may import only from the parts listed before it.
PART_ORDER = (
    "lexer",
    "commands",
    "payloads",
    "env_files",
    "git_rules",
    "github_rules",
    "destructive",
    "processes",
    "exposure",
    "patch_files",
    "write_targets",
    "persistence",
)

# Names a test patches on the hook that the entry file binds from a part inside its load
# ``try`` rather than defining: the entry wrapper that reads them passes them on as arguments.
ALIASED_PATCHED_NAMES = frozenset({"_PATCH_READ_LIMIT"})

BLOCKED = json.dumps(
    {"tool_name": "Bash", "tool_input": {"command": "git push --force origin HEAD:main"}}
)
ALLOWED = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}})

requires_posix_sh = pytest.mark.skipif(
    sys.platform == "win32", reason="the launcher is POSIX sh; permission bits are POSIX-only"
)


def _is_root() -> bool:
    """Whether the tests run as root, which reads files whatever their mode."""
    geteuid = getattr(os, "geteuid", None)
    return bool(geteuid is not None and geteuid() == 0)


requires_non_root = pytest.mark.skipif(
    sys.platform == "win32" or _is_root(),
    reason="POSIX permission bits: Windows has none and root ignores them",
)


def _copy_hook(target: Path) -> Path:
    """Copy the entry file, the launcher and the parts to *target*; return the entry copy."""
    target.mkdir(parents=True)
    shutil.copy2(ENTRY_PATH, target)
    shutil.copy2(LAUNCHER_PATH, target)
    shutil.copytree(
        PARTS_PATH, target / PARTS_PATH.name, ignore=shutil.ignore_patterns("__pycache__")
    )
    return target / ENTRY_PATH.name


def _run_py(hook: Path, payload: str, cwd: Path | None = None) -> subprocess.CompletedProcess[str]:
    """Run the entry file as a script with *payload* on stdin."""
    return subprocess.run(
        [sys.executable, str(hook)],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
    )


def _run_launcher(hook: Path, payload: str) -> subprocess.CompletedProcess[str]:
    """Run the launcher beside *hook* with *payload* on stdin."""
    return subprocess.run(
        ["sh", str(hook.with_suffix(".sh"))],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
    )


def _assert_deny(proc: subprocess.CompletedProcess[str]) -> dict[str, str]:
    """Exactly one JSON deny object on stdout with both keys, exit 2, BLOCKED on stderr."""
    assert proc.returncode == 2, (proc.returncode, proc.stdout, proc.stderr)
    lines = [line for line in proc.stdout.splitlines() if line.strip()]
    assert len(lines) == 1, f"expected one JSON object, got {len(lines)}"
    payload: dict[str, str] = json.loads(lines[0])
    assert payload["decision"] == "deny"
    assert payload["permissionDecision"] == "deny"
    assert "BLOCKED" in proc.stderr
    return payload


def _assert_blocked(proc: subprocess.CompletedProcess[str]) -> None:
    """A rule's own block for a Claude-format call: exit 2 and the reason on stderr."""
    assert proc.returncode == 2, (proc.returncode, proc.stdout, proc.stderr)
    assert "BLOCKED" in proc.stderr


# --- A complete copy works ---------------------------------------------------------------


def test_complete_copy_blocks_and_allows(tmp_path: Path) -> None:
    """A copy with every part denies a blocked command and lets a plain one through."""
    hook = _copy_hook(tmp_path / "copy")
    _assert_blocked(_run_py(hook, BLOCKED))
    allowed = _run_py(hook, ALLOWED)
    assert (allowed.returncode, allowed.stdout, allowed.stderr) == (0, "", "")


def test_runs_from_another_working_directory(tmp_path: Path) -> None:
    """The parts are found beside the entry file, not in the working directory."""
    hook = _copy_hook(tmp_path / "copy")
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    _assert_blocked(_run_py(hook, BLOCKED, cwd=elsewhere))
    assert _run_py(hook, ALLOWED, cwd=elsewhere).returncode == 0


@requires_non_root
def test_runs_from_a_directory_it_cannot_write(tmp_path: Path) -> None:
    """No bytecode can be cached there; the hook still decides, and leaves no cache."""
    hook = _copy_hook(tmp_path / "copy")
    parts = hook.parent / PARTS_PATH.name
    original = parts.stat().st_mode
    parts.chmod(stat.S_IRUSR | stat.S_IXUSR)
    try:
        _assert_blocked(_run_py(hook, BLOCKED))
        assert _run_py(hook, ALLOWED).returncode == 0
        assert not (parts / "__pycache__").exists()
    finally:
        parts.chmod(original)


# --- A part that cannot load denies --------------------------------------------------------


def _break_missing_directory(hook: Path) -> str:
    shutil.rmtree(hook.parent / PARTS_PATH.name)
    return PARTS_PATH.name


def _break_missing_module(hook: Path) -> str:
    (hook.parent / PARTS_PATH.name / "commands.py").unlink()
    return "commands"


def _break_syntax_error(hook: Path) -> str:
    (hook.parent / PARTS_PATH.name / "payloads.py").write_text("def broken(:\n", encoding="utf-8")
    return "payloads"


def _break_raising_module(hook: Path) -> str:
    (hook.parent / PARTS_PATH.name / "lexer.py").write_text(
        'raise RuntimeError("boom")\n', encoding="utf-8"
    )
    return "lexer"


def _break_empty_module(hook: Path) -> str:
    (hook.parent / PARTS_PATH.name / "commands.py").write_text("", encoding="utf-8")
    return "commands"


def _break_truncated_module(hook: Path) -> str:
    path = hook.parent / PARTS_PATH.name / "payloads.py"
    path.write_text(path.read_text(encoding="utf-8")[:200] + "\n", encoding="utf-8")
    return "payloads"


type Breaker = Callable[[Path], str]

BREAKERS: dict[str, Breaker] = {
    "missing-directory": _break_missing_directory,
    "missing-module": _break_missing_module,
    "syntax-error": _break_syntax_error,
    "raising-module": _break_raising_module,
    "empty-module": _break_empty_module,
    "truncated-module": _break_truncated_module,
}


@pytest.mark.parametrize("breaker", list(BREAKERS.values()), ids=list(BREAKERS))
def test_a_part_that_cannot_load_denies(tmp_path: Path, breaker: Breaker) -> None:
    """Run as a script, the hook denies and names the directory and the part."""
    hook = _copy_hook(tmp_path / "copy")
    part: str = breaker(hook)
    payload = _assert_deny(_run_py(hook, ALLOWED))
    reason = payload["permissionDecisionReason"]
    assert str(hook.parent / PARTS_PATH.name) in reason
    assert part in reason


@requires_posix_sh
@pytest.mark.parametrize("breaker", list(BREAKERS.values()), ids=list(BREAKERS))
def test_the_launcher_denies_a_part_that_cannot_load(tmp_path: Path, breaker: Breaker) -> None:
    """Started through the launcher the same failures end in one deny payload."""
    hook = _copy_hook(tmp_path / "copy")
    breaker(hook)
    _assert_deny(_run_launcher(hook, ALLOWED))


def test_the_entry_file_alone_denies(tmp_path: Path) -> None:
    """The entry file copied without the parts denies instead of allowing."""
    target = tmp_path / "alone"
    target.mkdir()
    shutil.copy2(ENTRY_PATH, target)
    _assert_deny(_run_py(target / ENTRY_PATH.name, ALLOWED))


@requires_non_root
def test_an_unreadable_part_denies(tmp_path: Path) -> None:
    """A part the hook may not read denies."""
    hook = _copy_hook(tmp_path / "copy")
    part = hook.parent / PARTS_PATH.name / "lexer.py"
    part.chmod(0)
    try:
        payload = _assert_deny(_run_py(hook, ALLOWED))
    finally:
        part.chmod(stat.S_IRUSR | stat.S_IWUSR)
    assert "lexer" in payload["permissionDecisionReason"]


@pytest.mark.parametrize("breaker", list(BREAKERS.values()), ids=list(BREAKERS))
def test_imported_by_a_test_a_broken_copy_raises(tmp_path: Path, breaker: Breaker) -> None:
    """Outside a script run the failure is raised, so a test sees it."""
    hook = _copy_hook(tmp_path / "copy")
    breaker(hook)
    with pytest.raises((ImportError, AttributeError, SyntaxError, RuntimeError)):
        load_hook(hook, "broken_hook_copy")


# --- Copies stay apart ---------------------------------------------------------------------


def test_two_copies_in_one_process_keep_separate_modules(tmp_path: Path) -> None:
    """Each copy loads its own parts; neither sees the other's."""
    first = load_hook(_copy_hook(tmp_path / "one"), "hook_copy_one")
    second = load_hook(_copy_hook(tmp_path / "two"), "hook_copy_two")
    assert first.lexer is not second.lexer
    assert first.tokenize is not second.tokenize
    assert Path(first.lexer.__file__).parent == tmp_path / "one" / PARTS_PATH.name
    assert Path(second.lexer.__file__).parent == tmp_path / "two" / PARTS_PATH.name


# --- Structure -------------------------------------------------------------------------------


def _parts() -> dict[str, ast.Module]:
    return {
        path.stem: ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for path in sorted(PARTS_PATH.glob("*.py"))
        if path.stem != "__init__"
    }


def test_every_part_is_listed() -> None:
    """A new part must be added to ``PART_ORDER``, so the import rule below covers it."""
    assert set(_parts()) == set(PART_ORDER)


def test_no_part_has_a_global_statement() -> None:
    """A part that rebinds its own global cannot be reset between tests."""
    for name, tree in _parts().items():
        assert not [n for n in ast.walk(tree) if isinstance(n, ast.Global)], name


def test_no_part_binds_a_module_name_twice() -> None:
    """A name bound twice at module level hides which binding callers get."""
    for name, tree in _parts().items():
        seen: set[str] = set()
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                bound = [node.name]
            elif isinstance(node, ast.Assign):
                bound = [t.id for t in node.targets if isinstance(t, ast.Name)]
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name):
                bound = [node.target.id]
            else:
                bound = []
            for target in bound:
                assert target not in seen, f"{name}: {target} is bound twice"
                seen.add(target)


def test_parts_import_only_from_parts_above_them() -> None:
    """Relative imports only, each from an earlier part: no cycles."""
    for name, tree in _parts().items():
        allowed = set(PART_ORDER[: PART_ORDER.index(name)])
        for node in tree.body:
            if isinstance(node, ast.ImportFrom) and node.level:
                assert node.level == 1 and node.module in allowed, (name, node.module)
            elif isinstance(node, ast.Import):
                assert not any(a.name.startswith("command_hook") for a in node.names), name


def test_patched_hook_names_are_defined_in_the_entry_file() -> None:
    """A test that patches a name on the hook only works if the entry file defines it."""
    entry = ast.parse(ENTRY_PATH.read_text(encoding="utf-8"))
    defined: set[str] = set()
    for node in entry.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            defined.add(node.name)
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            targets = node.targets if isinstance(node, ast.Assign) else [node.target]
            defined.update(t.id for t in targets if isinstance(t, ast.Name))
    patched: set[str] = set()
    for path in sorted(TESTS_DIR.glob("test_hook_*.py")):
        source = path.read_text(encoding="utf-8")
        if "DANGEROUS_HOOK_PATH" not in source:
            continue  # patches another hook
        for call in ast.walk(ast.parse(source)):
            if (
                isinstance(call, ast.Call)
                and isinstance(call.func, ast.Attribute)
                and call.func.attr == "setattr"
                and len(call.args) >= 2
                and isinstance(call.args[0], ast.Name)
                and call.args[0].id == "hook"
                and isinstance(call.args[1], ast.Constant)
                and isinstance(call.args[1].value, str)
            ):
                patched.add(call.args[1].value)
    bound_in_try: set[str] = set()
    for node in entry.body:
        if isinstance(node, ast.Try):
            for inner in node.body:
                if isinstance(inner, ast.Assign):
                    bound_in_try.update(t.id for t in inner.targets if isinstance(t, ast.Name))
    assert bound_in_try >= ALIASED_PATCHED_NAMES, sorted(ALIASED_PATCHED_NAMES - bound_in_try)
    assert patched, "no patched name found: the scan is broken"
    assert patched <= defined | ALIASED_PATCHED_NAMES, sorted(patched - defined)

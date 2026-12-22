"""GCM's doit task names: its overrides still replace a vendored task, and every name
follows ADR-9033's ``<target>_<action>`` rule (#589).

`dodo.py` installs each override with ``globals()["task_<name>"] = ...``. If the template
renames the task an override replaces, nothing errors: the override becomes a stray task
of its own, and the template's version runs in its place. That happened in no run, but
the sync that renamed every task (#589) would have made it so for all three overrides, and
CI would not have shown it: it never runs `code_check`, and the template's `deps_audit`
audits the environment instead of `uv.lock`, which passes.

The template's own guard of the rule, `tests/template/test_doit_naming.py`, runs here too
(#602). It reads GCM's targets from `[tool.pyproject-template.doit-naming]` in
`pyproject.toml`, and it knows nothing of the overrides or the retired names.
"""

from __future__ import annotations

import ast
import importlib
import re
from pathlib import Path

from tools.doit import discover_tasks
from tools.doit.naming import NAMING_EXCEPTIONS, NAMING_TARGETS

REPO = Path(__file__).resolve().parents[1]

# GCM's own targets, besides the template's: GCM itself, its catalogs, and WSLg.
GCM_TARGETS = ("app", "lang", "wslg")

# Every name ADR-9033 retired, and GCM's own tasks' names before #589.
OLD_NAMES = frozenset(
    {
        "issue",
        "pr",
        "adr",
        "labels_sync",
        "env_create",
        "env_list",
        "publish_setup",
        "update_deps",
        "audit",
        "licenses",
        "sbom",
        "env_check",
        "release",
        "bump",
        "changelog",
        "build",
        "publish",
        "wheel_check",
        "completions",
        "completions_install",
        "check",
        "test",
        "coverage",
        "mutate",
        "lint",
        "format",
        "format_check",
        "type_check",
        "spell_check",
        "deadcode",
        "complexity",
        "maintainability",
        "security",
        "commit",
        "cleanup",
        "delegation_context",
        "skills_sync",
        "worktree",
        "fmt_pyproject",
        "install",
        "benchmark",
        "launch",
        "sandbox",
        "screenshot",
        "translate",
        "wslg_windows",
        "setup",
    }
)


def _dodo_overrides() -> dict[str, str]:
    """Map each ``globals()["task_x"]`` key `dodo.py` assigns to the name assigned to it."""
    tree = ast.parse((REPO / "dodo.py").read_text(encoding="utf-8"))
    overrides = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign) or len(node.targets) != 1:
            continue
        target = node.targets[0]
        if (
            isinstance(target, ast.Subscript)
            and isinstance(target.value, ast.Call)
            and isinstance(target.value.func, ast.Name)
            and target.value.func.id == "globals"
            and isinstance(target.slice, ast.Constant)
            and isinstance(node.value, ast.Name)
        ):
            overrides[str(target.slice.value)] = node.value.id
    return overrides


def _dodo_imports_from_gcm() -> set[str]:
    tree = ast.parse((REPO / "dodo.py").read_text(encoding="utf-8"))
    return {
        alias.asname or alias.name
        for node in ast.walk(tree)
        if isinstance(node, ast.ImportFrom) and node.module == "tools.doit.gcm"
        for alias in node.names
    }


def _vendored_tasks() -> set[str]:
    """The ``task_*`` functions the template's modules in tools/doit define, gcm.py aside."""
    names = set()
    for path in sorted((REPO / "tools" / "doit").glob("*.py")):
        if path.name.startswith("_") or path.stem == "gcm":
            continue
        module = importlib.import_module(f"tools.doit.{path.stem}")
        names |= {name for name in vars(module) if name.startswith("task_")}
    return names


def _task_names() -> set[str]:
    return {key.removeprefix("task_") for key in discover_tasks() if key.startswith("task_")}


def _follows_rule(name: str) -> bool:
    if name in NAMING_EXCEPTIONS:
        return True
    targets = sorted((*NAMING_TARGETS, *GCM_TARGETS), key=len, reverse=True)
    return any(re.fullmatch(rf"{re.escape(t)}(_[a-z0-9]+)+", name) for t in targets)


def test_dodo_installs_gcms_overrides() -> None:
    overrides = _dodo_overrides()
    assert set(overrides) == {"task_code_check", "task_deps_audit", "task_worktree_create"}
    for key, value in overrides.items():
        assert value == key, f"{key} is assigned {value}"
    assert set(overrides) <= _dodo_imports_from_gcm()


def test_each_override_replaces_a_vendored_task() -> None:
    """An override whose name the template no longer defines would replace nothing."""
    stray = sorted(set(_dodo_overrides()) - _vendored_tasks())
    assert not stray, f"dodo.py overrides tasks the template does not define: {stray}"


def test_every_task_follows_the_naming_rule() -> None:
    names = _task_names()
    assert "code_check" in names and "app_launch" in names, "task discovery found nothing"
    broken = sorted(name for name in names if not _follows_rule(name))
    assert not broken, f"not <target>_<action> (ADR-9033): {broken}"


def test_no_retired_task_name_is_a_task() -> None:
    assert not sorted(_task_names() & OLD_NAMES)


def test_the_rule_refuses_a_name_without_a_target() -> None:
    assert not _follows_rule("launch")
    assert not _follows_rule("app")
    assert _follows_rule("app_launch")
    assert _follows_rule("default")

"""Every `doit <name>` a doc tells a reader to run must be a real task (#1373).

The task rename (#1370) left `doit typecheck` and `doit fmt` in
`docs/deployment/development.md`; nothing noticed because docs are prose. Only
command contexts are read -- fenced shell blocks, inline code spans, and
`uv run doit ...` lines -- so sentences such as "doit is a Python-based build
tool" are not mistaken for commands.

Excluded: CHANGELOG.md (records names as they were at each release) and
docs/decisions/9033-* (its migration table lists the old names on purpose).
The task list comes from `tools.doit.discover_tasks()`, not from shelling out.

A task a project shed on purpose stays nameable: `cleanup --all` deletes
`tools/doit/template_clean.py` and records it in sync-exclude.toml, and ADR-9017
still names the task (#1406). A name counts as shed only when its module is both
excluded and absent, so an excluded task that is still there is checked as usual.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from pathlib import Path

import pytest
from doc_scan import committed_markdown_files, is_excluded, load_sync_excludes

from tools.doit import discover_tasks

REPO_ROOT = Path(__file__).resolve().parents[1]

# Commands doit itself provides, not tasks defined in tools/doit.
DOIT_BUILTINS = frozenset(
    {
        "list",
        "help",
        "info",
        "run",
        "auto",
        "clean",
        "dumpdb",
        "forget",
        "ignore",
        "reset-dep",
        "strace",
        "tabcompletion",
    }
)

# Tasks invented by the custom-task tutorial in docs/usage/basics.md. They are
# examples a reader writes in their own dodo.py, so no real task has these names.
# The architectural-conventions doc names `greet`, `run_app` and `foo` as the
# wrong tasks an agent might add.
TUTORIAL_TASKS = frozenset({"run_server", "init_db", "deploy", "greet", "run_app", "foo"})

_EXCLUDED_DOCS = ("docs/decisions/9033-",)
_SHELL_LANGS = {"", "bash", "sh", "shell", "console"}
_FENCE_RE = re.compile(r"^```(\w*)[^\n]*\n(.*?)^```", re.S | re.M)
_INLINE_RE = re.compile(r"`([^`\n]+)`")
_COMMENT_RE = re.compile(r"(^|\s)#.*$", re.M)
_COMMAND_RE = re.compile(r"(?<![\w-])doit\s+([a-z][\w-]*)")


def _real_tasks() -> set[str]:
    return {key.removeprefix("task_") for key in discover_tasks() if key.startswith("task_")}


def _shed_tasks(root: Path, names: Iterable[str]) -> set[str]:
    """Return the *names* whose `tools/doit/<name>.py` is excluded in *root* and absent."""
    excludes = load_sync_excludes(root)
    shed: set[str] = set()
    for name in names:
        rel = f"tools/doit/{name}.py"
        if is_excluded(rel, excludes) and not (root / rel).exists():
            shed.add(name)
    return shed


def _command_text(text: str) -> list[str]:
    """Return the fragments of *text* that are shell commands."""
    # Shell comments in a block are prose ("# using doit helper"), not commands.
    fragments = [
        _COMMENT_RE.sub("", body) for lang, body in _FENCE_RE.findall(text) if lang in _SHELL_LANGS
    ]
    prose = _FENCE_RE.sub("", text)
    fragments += _INLINE_RE.findall(prose)
    return fragments


def _docs() -> list[Path]:
    paths = [
        p
        for p in committed_markdown_files(REPO_ROOT)
        if (p.parent == REPO_ROOT or REPO_ROOT / "docs" in p.parents)
        and p.name != "CHANGELOG.md"
        and not any(p.relative_to(REPO_ROOT).as_posix().startswith(x) for x in _EXCLUDED_DOCS)
    ]
    contributing = REPO_ROOT / ".github" / "CONTRIBUTING.md"
    if contributing.is_file():
        paths.append(contributing)
    return sorted(paths)


def unknown_doit_commands(text: str, known: set[str]) -> list[str]:
    """Return the `doit <word>` names in *text*'s command contexts that are not in *known*."""
    found: list[str] = []
    for fragment in _command_text(text):
        found += [w for w in _COMMAND_RE.findall(fragment) if w not in known]
    return found


@pytest.mark.parametrize("path", _docs(), ids=lambda p: p.relative_to(REPO_ROOT).as_posix())
def test_doc_names_only_real_doit_tasks(path: Path) -> None:
    known = _real_tasks() | DOIT_BUILTINS | TUTORIAL_TASKS
    unknown = unknown_doit_commands(path.read_text(encoding="utf-8"), known)
    unknown = [name for name in unknown if name not in _shed_tasks(REPO_ROOT, unknown)]
    assert not unknown, f"{path.name} names doit tasks that do not exist: {sorted(set(unknown))}"


def test_detector_flags_old_names() -> None:
    known = {"code_format"}
    assert unknown_doit_commands("```bash\ndoit fmt\n```", known) == ["fmt"]
    assert unknown_doit_commands("run `uv run doit typecheck` now", known) == ["typecheck"]
    assert unknown_doit_commands("doit is a build tool", known) == []
    assert unknown_doit_commands("```bash\nuv run doit code_format\n```", known) == []


def _write_excludes(root: Path, patterns: list[str]) -> None:
    config = root / ".config" / "pyproject_template"
    config.mkdir(parents=True, exist_ok=True)
    body = "exclude = [" + ", ".join(f'"{p}"' for p in patterns) + "]\n"
    (config / "sync-exclude.toml").write_text(body, encoding="utf-8")


def test_shed_task_is_excluded_and_absent(tmp_path: Path) -> None:
    _write_excludes(tmp_path, ["tools/doit/template_clean.py"])
    assert _shed_tasks(tmp_path, ["template_clean", "other"]) == {"template_clean"}


def test_excluded_task_that_is_still_present_is_not_shed(tmp_path: Path) -> None:
    _write_excludes(tmp_path, ["tools/doit/template_clean.py"])
    (tmp_path / "tools" / "doit").mkdir(parents=True)
    (tmp_path / "tools" / "doit" / "template_clean.py").write_text("", encoding="utf-8")
    assert _shed_tasks(tmp_path, ["template_clean"]) == set()


def test_absent_task_that_is_not_excluded_is_not_shed(tmp_path: Path) -> None:
    _write_excludes(tmp_path, ["docs/template/*"])
    assert _shed_tasks(tmp_path, ["template_clean"]) == set()
    assert _shed_tasks(tmp_path / "no-file-at-all", ["template_clean"]) == set()

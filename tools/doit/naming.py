"""The naming rule for doit tasks: the first word names what the task acts on.

A task name is ``<target>_<action>``, such as ``code_check`` or ``pr_create``. The only
exception is ``default``, which ``DOIT_CONFIG["default_tasks"]`` in ``tools/doit/base.py``
wires up. The rule and its targets are described in
``docs/development/doit-tasks-reference.md`` (the naming-rule section) and recorded in the
ADR that introduced it (#1370).

``tests/template/test_doit_naming.py`` applies ``name_follows_rule`` to every discovered
task. Nothing here starts with ``task_``: ``discover_tasks()`` collects those names as tasks.

A project adds targets through ``[tool.pyproject-template.doit-naming].extra-targets`` in its
own ``pyproject.toml``, read by ``project_extra_targets`` (#1375).
"""

import re
import tomllib
from collections.abc import Iterable
from pathlib import Path
from typing import Any

NAMING_TARGETS: tuple[str, ...] = (
    "adr",
    "agent",
    "benchmark",
    "ci",
    "code",
    "deps",
    "docs",
    "install",
    "issue",
    "package",
    "pr",
    "pre_commit",
    "pyproject",
    "release",
    "repo",
    "shell",
    "template",
    "worktree",
)

NAMING_EXCEPTIONS: frozenset[str] = frozenset({"default"})


TARGET_SHAPE = re.compile(r"[a-z0-9]+(_[a-z0-9]+)*")


def project_extra_targets(pyproject: Path) -> tuple[str, ...]:
    """Return the extra naming targets *pyproject* lists, or ``()`` when it lists none.

    Read from ``[tool.pyproject-template.doit-naming].extra-targets`` (#1375). A missing
    file, table or key means ``()``. A target already in ``NAMING_TARGETS`` is accepted.

    Raises:
        ValueError: The file is not valid TOML, or the setting is not a list of
            targets written as lowercase words joined by ``_``. The message names the
            file and the key.
    """
    key = "[tool.pyproject-template.doit-naming].extra-targets"
    try:
        with pyproject.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError:
        return ()
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise ValueError(f"could not read {pyproject}: {exc}") from exc

    table: Any = data.get("tool", {})
    for part in ("pyproject-template", "doit-naming"):
        if not isinstance(table, dict):
            raise ValueError(f"{pyproject}: {key}: the parent of '{part}' is not a table")
        table = table.get(part, {})
    if not isinstance(table, dict):
        raise ValueError(f"{pyproject}: [tool.pyproject-template.doit-naming] is not a table")
    if "extra-targets" not in table:
        return ()
    names = table["extra-targets"]
    if not isinstance(names, list):
        raise ValueError(f"{pyproject}: {key} must be a list of targets")
    for name in names:
        if not isinstance(name, str) or not TARGET_SHAPE.fullmatch(name):
            raise ValueError(f"{pyproject}: {key}: {name!r} must be lowercase words joined by '_'")
    return tuple(names)


def name_follows_rule(name: str, extra_targets: Iterable[str] = ()) -> bool:
    """Return True when *name* is an exception or reads ``<target>_<action>``.

    The action is one or more lowercase words joined by underscores. Targets are tried
    longest first, so ``pre_commit_run`` resolves to the ``pre_commit`` target.
    *extra_targets* are a project's own targets, added to ``NAMING_TARGETS``.
    """
    if name in NAMING_EXCEPTIONS:
        return True
    for target in sorted(set(NAMING_TARGETS) | set(extra_targets), key=len, reverse=True):
        if re.fullmatch(rf"{re.escape(target)}(_[a-z0-9]+)+", name):
            return True
    return False

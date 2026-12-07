"""The naming rule for doit tasks: the first word names what the task acts on.

A task name is ``<target>_<action>``, such as ``code_check`` or ``pr_create``. The only
exception is ``default``, which ``DOIT_CONFIG["default_tasks"]`` in ``tools/doit/base.py``
wires up. The rule and its targets are described in
``docs/development/doit-tasks-reference.md`` (the naming-rule section) and recorded in the
ADR that introduced it (#1370).

``tests/template/test_doit_naming.py`` applies ``name_follows_rule`` to every discovered
task. Nothing here starts with ``task_``: ``discover_tasks()`` collects those names as tasks.
"""

import re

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


def name_follows_rule(name: str) -> bool:
    """Return True when *name* is an exception or reads ``<target>_<action>``.

    The action is one or more lowercase words joined by underscores. Targets are tried
    longest first, so ``pre_commit_run`` resolves to the ``pre_commit`` target.
    """
    if name in NAMING_EXCEPTIONS:
        return True
    for target in sorted(NAMING_TARGETS, key=len, reverse=True):
        if re.fullmatch(rf"{re.escape(target)}(_[a-z0-9]+)+", name):
            return True
    return False

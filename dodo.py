"""Doit task runner configuration.

Tasks are auto-discovered from tools/doit/ modules.
Any function starting with 'task_' is automatically imported.
"""

from tools.doit import discover_tasks, ensure_utf8_streams

ensure_utf8_streams()
globals().update(discover_tasks())

# Project-specific overrides, applied after discovery so they win regardless of the order
# rglob returns the task modules in. See tools/doit/gcm.py for why deps_audit, code_check and
# worktree_create differ here.
from tools.doit.gcm import task_code_check, task_deps_audit, task_worktree_create  # noqa: E402

globals()["task_deps_audit"] = task_deps_audit
globals()["task_code_check"] = task_code_check
globals()["task_worktree_create"] = task_worktree_create

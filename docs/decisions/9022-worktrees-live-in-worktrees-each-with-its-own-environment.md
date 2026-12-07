---
title: "ADR-9022: Worktrees live in worktrees/, each with its own environment"
description: A worktree lives in worktrees/<branch>, is created with doit worktree_create, and has its own environment
date: 2026-09-26
audience:
  - contributors
tags:
  - adr
  - workflow
---

# ADR-9022: Worktrees live in worktrees/, each with its own environment

## Status
Accepted

## Decision
**A worktree lives in `worktrees/<branch>` at the root of the main checkout, is created with
`doit worktree_create`, and has its own environment.**

1. `worktrees/` is gitignored, and the repository-wide test walkers skip it.
2. `doit worktree_create --branch=<branch>` fetches `origin/main`, creates the branch from it with no
   upstream (so `doit pr_create` pushes it), and runs `uv sync --all-extras --dev` inside the worktree
   with `VIRTUAL_ENV` unset.
3. Inside a worktree, commands run through `uv run`, never with `--active`. The PR is merged from
   the main checkout with `doit pr_merge --pr=<number>`, which then removes the worktree and
   deletes its branch (#863).

## Rationale
An agent needs a separate checkout when the user has uncommitted work in theirs. Doing it by hand
during the #847 trial went wrong three ways (#854):

- **Location.** `tmp/agents/<agent>/` holds files that are deleted when a task ends, and a
  worktree lives until its PR merges. `doit code_cleanup` also empties `tmp/`
  (`tools/doit/maintenance.py`), which would delete a worktree there along with any uncommitted
  work in it. A directory an agent's own tooling picks is not necessarily ignored:
  `.claude/worktrees/` was not, so a worktree there showed as untracked and `git add -A` would
  have embedded it. It has its own entry since #860.
- **Environment.** A new worktree has no `.venv`, and the shell's `VIRTUAL_ENV` and `PATH` still
  point at the main checkout's. A `.venv` created by plain `uv run` has runtime dependencies
  only, so `pytest`, `ruff` and `mypy` resolved to the main checkout's environment.
- **The obvious fix breaks the main checkout.** `uv run --active` installed the worktree's copy of
  the project into the main checkout's `.venv`. Restoring it needed the full
  `uv sync --all-extras --dev`, because a plain `uv sync` also removes the extras.

`worktrees/` sits inside the repository, in the project directory every agent already works in,
as `tmp/agents/` does. It is outside `tmp/` so that `doit code_cleanup` cannot reach it.

A `doit` task, rather than documented commands, because each failure was a step done by hand and
done wrong. The task does all three steps. Worktrees share one uv cache because the template no
longer sets `UV_CACHE_DIR` (#1094): uv uses its default cache, and installs hard-link from it. The
task resolves only a user-set relative `UV_CACHE_DIR` before running `uv` inside the worktree, so
it keeps pointing at the main checkout's cache instead of starting an empty one. See
[uv cache](../development/release-and-automation.md#uv-cache).

Removal was a manual step until #863, and the merge made it worse. `gh pr merge --delete-branch`
checks out `main` in the worktree that has the PR's branch. Git refuses that while `main` is
checked out anywhere else, including the main checkout. Run from the main checkout instead, git
refuses to delete a branch that a worktree has checked out. So `doit pr_merge` merges such a PR
without `--delete-branch` and deletes the branch itself. It removes the worktree only when that
loses nothing: git refuses modified and untracked files, but deletes ignored ones without asking,
so an ignored file that cannot be rebuilt, such as `.envrc.local`, keeps the worktree. The local
branch goes only if it still points at the commit the PR merged.

## Consequences
- **Every repository-wide walker must skip `worktrees/`.** Each worktree is a full copy of the
  repository, so a scan from the main checkout would otherwise judge every copy.
  `tests/test_documented_paths.py` and `tests/test_instruction_pointers.py` get this skip from
  `git ls-files` honoring `.gitignore` (ADR-9026) rather than from a hardcoded directory name;
  `tests/template/test_secret_env_policy.py` still names `worktrees/` directly. Each has a test
  that pins the skip. A new walker needs the same guarantee, by either mechanism.
- **A worktree's shell still carries the main checkout's environment** until direnv is allowed
  in it. `uv run` is what makes commands use the worktree's `.venv`.
- **Worktrees are always created from `origin/main`.** Branching from an unmerged branch, for
  work that builds on it, is not covered by the task.
- **The PR is merged from the main checkout.** Run inside the worktree, `doit pr_merge` cannot
  remove the directory it runs in, so it prints the commands instead. From the main checkout it
  needs `--pr`, or it merges the PR for that checkout's own branch. It also runs that checkout's
  copy of the task, so a main checkout on a branch older than #863 does not remove the worktree.

## Related Issues
- Issue #854: a gitignored `worktrees/` directory and a `doit worktree_create` task
- Issue #848: the walkers skipped by absolute path, so a checkout under `tmp/` passed having
  checked nothing
- Issue #847: the stacked-PR trial where the manual worktree procedure failed
- Issue #860: the rule is anchored to `/worktrees/`, and `.claude/worktrees/` has its own entry
- Issue #1094: the uv cache moved out of `tmp/` to uv's default so worktrees and projects share it
- Issue #863: `doit pr_merge` removes the merged PR's worktree and deletes its branch itself
- Issue #1012: two of the three doc-scanning walkers switched from a hardcoded skip list to
  `.gitignore`-driven discovery, which is what now gives them the `worktrees/` skip
- Issue #1238: a project adds its own rebuildable names in `pyproject.toml`, recorded in
  [ADR-9031](9031-a-project-adds-rebuildable-names-for-worktree-removal-in-pyprojecttoml.md)

## Related Documentation
- [Doit Tasks Reference](../development/doit-tasks-reference.md) — the `worktree_create` task, how to
  work in a worktree, and how `pr_merge` removes it
- [ADR-9026](9026-doc-scanning-tests-honor-sync-excludetoml-and-discover-markdown-via-git.md) —
  the `git ls-files`-based discovery that now provides this skip for two of the three walkers
- [CONTRIBUTING.md](../../.github/CONTRIBUTING.md) — Development Workflow, step 2
- [ADR-9027](9027-implement-issue-works-in-a-per-issue-worktree.md) — `implement-issue` now creates
  a worktree per issue with this task

---
title: "ADR-9033: doit task names lead with the target they act on"
description: Every doit task is named <target>_<action>; default is the only exception and the old names are removed with no aliases
date: 2026-12-07
audience:
  - contributors
tags:
  - adr
  - doit
---

# ADR-9033: doit task names lead with the target they act on

## Status

Accepted

## Context

Task names mixed styles: some led with the action (`update_deps`, `labels_sync`), some with the target (`docs_build`, `pre_commit_run`), and many were one bare word (`check`, `test`, `pr`). `doit list` sorted unrelated tasks together and a name did not say what the task touched. Issue #1370 asked for one rule.

## Decision

1. **A task name is `<target>_<action>`.** The first word (or `pre_commit`) names what the task acts on; the rest names what it does.
2. **The targets are:** `adr`, `agent`, `benchmark`, `ci`, `code`, `deps`, `docs`, `install`, `issue`, `package`, `pr`, `pre_commit`, `pyproject`, `release`, `repo`, `shell`, `template`, `worktree`.
3. **`default` is the only exception.** `DOIT_CONFIG["default_tasks"]` wires it in `tools/doit/base.py`.
4. **No aliases.** The old names are removed. `install` became `install_project` and `benchmark` became `benchmark_run`, so no bare name remains.
5. **The rule is data plus a test.** `tools/doit/naming.py` holds the targets and the `default` exception; `tests/template/test_doit_naming.py` fails when a discovered task breaks the rule or an old name survives.

The rule and targets table are also in the [naming rule section of the Doit Tasks Reference](../development/doit-tasks-reference.md#naming-rule).

## Rationale

Leading with the target groups related tasks in `doit list` and in shell completion, and tells a reader what a task touches before they read its help. Keeping aliases would leave two names per task in docs, hooks and CI, and nothing would force callers to move.

## Consequences

- **Breaking change.** Every caller of an old name must change: scripts, CI, hooks, docs and muscle memory. The commit carries a `BREAKING CHANGE:` footer, and `doit release_create` writes it into the changelog.
- The dangerous-command hook matches `("doit", "release_create")` exactly, so the release block follows the new name.
- A new template task must pick an existing target or add one to `NAMING_TARGETS` in `tools/doit/naming.py`; a downstream project declares its own in `[tool.pyproject-template.doit-naming].extra-targets` in its `pyproject.toml` instead of editing `naming.py`. The guard test enforces this.
- An open daily-check issue titled with the old task name is not deduplicated once.

## Migration table

| Old | New |
| :-- | :-- |
| `issue` | `issue_create` |
| `pr` | `pr_create` |
| `adr` | `adr_create` |
| `labels_sync` | `repo_labels_sync` |
| `env_create` | `repo_env_create` |
| `env_list` | `repo_env_list` |
| `publish_setup` | `repo_publish_setup` |
| `update_deps` | `deps_update` |
| `audit` | `deps_audit` |
| `licenses` | `deps_licenses` |
| `sbom` | `deps_sbom` |
| `env_check` | `deps_check` |
| `release` | `release_create` |
| `bump` | `release_bump` |
| `changelog` | `release_changelog` |
| `build` | `package_build` |
| `publish` | `package_publish` |
| `wheel_check` | `package_wheel_check` |
| `completions` | `shell_completions` |
| `completions_install` | `shell_completions_install` |
| `check` | `code_check` |
| `test` | `code_test` |
| `coverage` | `code_coverage` |
| `mutate` | `code_mutate` |
| `lint` | `code_lint` |
| `format` | `code_format` |
| `format_check` | `code_format_check` |
| `type_check` | `code_type_check` |
| `spell_check` | `code_spell_check` |
| `deadcode` | `code_deadcode` |
| `complexity` | `code_complexity` |
| `maintainability` | `code_maintainability` |
| `security` | `code_security` |
| `commit` | `code_commit` |
| `cleanup` | `code_cleanup` |
| `delegation_context` | `agent_context` |
| `skills_sync` | `agent_skills_sync` |
| `worktree` | `worktree_create` |
| `fmt_pyproject` | `pyproject_format` |
| `install` | `install_project` |
| `benchmark` | `benchmark_run` |

## Related Issues

- Issue #1370: rename doit tasks so the first word names what they act on
- Issue #1375: downstream projects add naming targets in pyproject.toml
- [ADR-9004](9004-auto-discover-doit-tasks.md): task discovery, unchanged

## Related Documentation

- [Doit Tasks Reference](../development/doit-tasks-reference.md#naming-rule)

---
title: "ADR-9035: The recorded template commit is the base of a three-way sync check"
description: The check compares the template at the recorded commit, the template at the checked commit and the project, and only reports
date: 2026-12-20
audience:
  - contributors
tags:
  - adr
---

# ADR-9035: The recorded template commit is the base of a three-way sync check

## Status

Accepted

## Context

`manage.py check` compares the project with the template at the checked ref. It cannot tell a file the template changed from one the project changed, so an agent sorts every reported file by hand. The sync record already holds the commit the project was last synced to (ADR-9020), and the template at that commit is the common ancestor of both sides. Issue #1488 uses it.

## Decision

1. **The recorded commit is the merge base.** `check` compares three versions: the template at the recorded commit (old), the template at the checked commit (new) and the project.
2. **Each file lands in one group:** changed in the template only, changed in both, added in the template, removed or renamed in the template, changed in the project only. The groups and their rules are in `tools/pyproject_template/three_way.py`.
3. **The comparison only reports.** It changes no project file and runs nothing it downloaded. The old tree is kept at `tmp/extracted/compare/old/`, inside the directory the next check replaces, so no cleanup code is added.
4. **No GitHub API call.** Removed and renamed files come from the two local trees: exact matches by content, edited renames by line similarity.
5. **Without a usable recorded commit, or when the old archive cannot be downloaded,** the check prints the reason and shows the two-way report.
6. **The three-way report is the default for `manage.py check`.** `THREE_WAY_DEFAULT` in `manage.py` is True and `--no-three-way` gives the two-way report. `run_check_updates` keeps `three_way=False`, so Python callers see no change.
7. **A change the admin skips is listed once.** After `sync` records the new commit, a template change the project did not adopt is "changed in the project only" and is not listed again. `--no-three-way` still lists it.

8. **Both trees are configured for the project before they are compared.** Configuration's file edits are one function, `configure_files(root, values, ...)`, which `run_configure` calls too. The check applies it, and the edits of `cleanup --setup` or `--all` (`edit_files_for_cleanup`), to copies at `tmp/extracted/compare/old/` and `compare/new/`. It never configures the reviewed extract, deletes nothing in the copies, drops symlinks from them and never regenerates the table of contents, which would run a downloaded script. Paths the cleanup deleted are silent when the project lacks them. `pyproject.toml` counts as equal when only list order and trailing `.0` parts differ.
9. **The values are recorded in `.config/pyproject_template/configured.toml`,** written by the first configuration only, and each value it lacks is inferred from the project's files. The file is separate from `settings.toml` because that file is the project's own: rewriting it would drop its comments and replace it when it does not parse, and `[project]` in it outranks `pyproject.toml` in `SettingsManager`.

10. **The `template-sync` skill reads the groups instead of sorting by hand.** It keeps the agent roster filtering, which the check does not do, and its Step 5 has one row per group.

This ADR describes the three changes of #1488: the option, the configured trees, then the default.

## Rationale

With the old version the check can say who changed a file. Only the recorded commit gives that, and ADR-9020 already makes it the project's version. Reporting only keeps the check safe to run anywhere; a merge stays the admin's decision. Reading removals from the two trees avoids the 300-file limit and the network dependency of the compare API.

## Consequences

- A new module, `three_way.py`, joins the template suite. It ships with `bootstrap.py` and is removed by cleanup like the rest.
- The old tree adds one archive download to a three-way check.
- A new file, `configured.toml`, is part of the project and is committed. A project configured before it existed has none, and its values are inferred; a value that cannot be found keeps the template's placeholder and is named.
- The wizard's ruff pass can rewrite a few Python files, which stay listed as changed in the project.
- A ref older than the recorded commit reports the changes backwards; the header names both commits.

## Related Issues

- Issue #1488: compare the recorded template version with the new one during a sync
- Issue #1453: the removed-or-renamed report, which the two local trees replace in this mode

## Related Documentation

- [Template Manager](../template/manage.md) — the `--three-way` option
- [Keeping Up to Date](../template/updates.md) — the groups
- [Consumer Notes](../template/consumer-notes.md) — the behaviour note
- [Configured Values File](../template/manage.md#configured-values-file) — what is recorded and how it is used
- [ADR-9020](9020-a-template-version-is-a-commit-sha.md) — the recorded commit
- [ADR-9026](9026-doc-scanning-tests-honor-sync-excludetoml-and-discover-markdown-via-git.md) — the exclusion rule the report shares

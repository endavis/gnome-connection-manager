---
title: "ADR-9034: Managed repository settings live in one versioned file"
description: The managed repository settings are kept in one TOML file in version control, with labels and the Actions policy left where they are
date: 2026-12-20
audience:
  - contributors
tags:
  - adr
---

# ADR-9034: Managed repository settings live in one versioned file

## Status

Accepted

## Context

The managed settings of a repository were spread over several places: the names of the general settings in a constant, their values read live from a template repository, the branch rules in a dictionary in code, and the security, code-scanning and Pages values in the code that applied them. A reader could not see the whole set in one place, a project could not keep its own values under version control, and nothing compared the live repository with what was wanted. Issue #1487 asked for one file.

## Decision

1. **One TOML file, `.github/repo-settings.toml`, holds the managed settings.** Tables: `[repository]` (the general settings, including `allow_forking`, which applies to organization-owned repositories only), `[security]`, `[code_scanning]`, `[pages]`, `[actions]` and `[[rulesets]]`. The ruleset keeps the GitHub API's key names, so it is sent as written.
2. **A key or table left out is not managed.** It is not compared and not sent.
3. **Five values are never managed:** `visibility`, `private`, `name`, `description` and `homepage`. They belong to one project, and the reader rejects them with its own message.
4. **Labels stay in `.github/labels.yml`.** The file already exists, has a reader, a task, tests and downstream edits.
5. **The Actions event policy stays derived** from the two dependabot workflow files, so a copy in the settings file cannot disagree with the workflows it describes.
6. **Unknown is not a difference.** A field GitHub does not return, or an HTTP 403 or 404 on a side endpoint, is reported as unknown. Only a value that is returned and differs is a difference.
7. **The file, its reader and its tasks ship** (`.github/` and `tools/doit/`). The reader is pure and makes no `gh` call.
8. **The tasks that read the file do not fall back to live values.** A missing or invalid file is an error that names the file and each key path.

The file is applied by `doit repo_settings_sync`, which `manage.py repo` and the setup wizard run through `update_all_repo_settings`. Nothing is read from the template repository's live settings or labels (ADR-9020).

## Rationale

TOML is in the standard library, allows comments and writes booleans unambiguously. One file lets a project review and change its settings like any other file, and lets a task compare the repository with it.

## Consequences

- `doit repo_settings_check` compares the live repository with the file and changes nothing. `doit repo_settings_sync` applies it, rulesets last.
- A project edits the values it wants to differ and may list the file in `sync-exclude.toml`.
- Tests that pin the template's own values are template-owned, so a project may change its values.
- `[security]` also holds `vulnerability_alerts` (#1505). It has its own endpoint, where a 404 means disabled rather than unknown, and it is sent before Dependabot security updates, which GitHub refuses while alerts are off.
- `[actions]` holds `fork_pr_approval`, the approval policy for workflows from fork pull requests (#1578). It does not cover `pull_request_target` workflows, and it is separate from the Actions event policy, which stays derived.

See [GitHub Repository Settings](../development/github-repository-settings.md#the-settings-file) and the [Doit Tasks Reference](../development/doit-tasks-reference.md#repo_settings_sync). Issues: #1487, #1505, #1578.

---
title: "ADR-9006: Merge-gate workflow requiring ready-to-merge label"
description: A merge-gate workflow, enforced by branch protection, keeps a PR from merging until it carries the ready-to-merge label
date: 2026-01-21
audience:
  - contributors
tags:
  - adr
  - ci-cd
---

# ADR-9006: Merge-gate workflow requiring ready-to-merge label

## Status

Accepted

## Decision

Implement a merge-gate GitHub Actions workflow that requires the `ready-to-merge` label on PRs before allowing merge, enforced via branch protection rules.

The `ready-to-merge` label is a **pure merge gate** - it signals approval but does not trigger additional CI runs. The default CI matrix provides sufficient coverage for most PRs.

New projects get a branch ruleset that requires **both** the `require-label` check (the job id in `.github/workflows/merge-gate.yml`) and the `ci-complete` check (the job id in `.github/workflows/ci.yml`, which needs every CI job), strict. The ruleset is defined in the committed `.github/repo-settings.toml`, not copied from live settings, so a new project cannot end up with only the label check (Issue #1403). Repository admins may bypass the ruleset on pull requests only (`bypass_mode: pull_request`); they cannot push directly to `main`. See [GitHub Repository Settings](../development/github-repository-settings.md#branch-protection-rulesets).

## Rationale

PRs could be merged while CI was still running or without explicit human approval. The merge-gate provides a lightweight mechanism requiring explicit "ready" signal after review, preventing premature merges and AI agents from merging without human review.

## Related Issues

- Issue #149: Add merge-gate workflow to require ready-to-merge label
- Issue #154: Fix merge-gate to wait for CI completion before allowing merge
- Issue #168: Add Python 3.14 to CI testing matrix (changed ready-to-merge to pure gate)
- Issue #428: Use GitHub App token for label application so Merge Gate re-runs on auto-applied labels
- Issue #574: Add `ALLOW_AI_READY_TO_MERGE` env-var opt-in so humans can grant AI a session-scoped pass to apply the label
- Issue #1403: Require `ci-complete` as well as `require-label` in new projects' branch rules, defined in code

## Related Documentation

- [CI/CD Testing Guide](../development/ci-cd-testing.md)

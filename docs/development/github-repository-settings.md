---
title: GitHub Repository Settings
description: Complete reference for all GitHub repository settings the template expects
audience:
  - users
  - contributors
tags:
  - github
  - settings
  - setup
  - configuration
---

# GitHub Repository Settings

Complete reference for the GitHub repository settings this project expects.
New repositories created from the template are configured automatically by
[`repo_settings.py`](../../tools/pyproject_template/repo_settings.py) via
`update_all_repo_settings()`. It applies the files committed in the project: nothing is read
from the template repository's live settings (ADR-9020, ADR-9034). This page documents what each
setting is, why it is needed, and whether it is set automatically or requires manual action.

For the initial setup workflow, see the [New Project Setup](../template/new-project.md) guide.

## Required Permissions

`manage.py repo` (which calls `update_all_repo_settings()`) starts with `check_admin_access()`
(skipped in a dry run):
one `GET /repos/{owner}/{repo}` call that reads `.permissions.admin`. Every step below --
the repository-settings `PATCH`, the ruleset `POST`/`PUT` calls, and the CodeQL
default-setup check -- needs the repository's **Administration** permission, so this
single up-front check turns a missing permission into one clear message instead of a
403 on every later step.

| Token kind | Required permission |
| :--- | :--- |
| Fine-grained PAT / GitHub App | Repository permission **Administration** (read for the check, write for everything that mutates settings) |
| Classic PAT / OAuth app | `repo` scope (`public_repo` is enough for public repos) |

## The settings file

`.github/repo-settings.toml` holds the settings a project manages, in version control:

| Table | Holds |
| :--- | :--- |
| `[repository]` | The general settings listed below, including `allow_forking` (compared only for an organization-owned repository) |
| `[security]` | Secret scanning, push protection, Dependabot alerts (`vulnerability_alerts`) and Dependabot security updates, each `"enabled"` or `"disabled"` |
| `[code_scanning]` | `default_setup`, which only accepts `"not-configured"` |
| `[pages]` | The Pages source `branch` and `path` (`/` or `/docs`) |
| `[actions]` | `fork_pr_approval`: `"first_time_contributors_new_to_github"`, `"first_time_contributors"` or `"all_external_contributors"` |
| `[[rulesets]]` | Branch rulesets, with the GitHub API's key names |

- A key or table left out of the file is not managed: it is not compared and not sent.
- `visibility`, `private`, `name`, `description` and `homepage` belong to one project and are never managed. The reader rejects them.
- Labels stay in `.github/labels.yml`, and the Actions event policy is derived from the dependabot workflow files.
- The reader is `tools/doit/repo_settings_file.py`. It collects every problem and reports each key path in one error.

`doit repo_settings_check` compares the file with the live repository and changes nothing. A value GitHub does not return is reported as unknown, which is not a difference. See the [Doit Tasks Reference](doit-tasks-reference.md#repo_settings_check) and [ADR-9034](../decisions/9034-managed-repository-settings-live-in-one-versioned-file.md).

### Applying the file

`doit repo_settings_sync` applies the file; `--dry-run` prints each request and sends none. The
requests go in this order, rulesets last: the `[repository]` `PATCH`; the security settings (a
separate `PATCH` for secret scanning and push protection, then `PUT` or `DELETE` on
`vulnerability-alerts` for Dependabot alerts, then `PUT` or `DELETE` on
`automated-security-fixes`); CodeQL default setup turned off only when it is configured; the Pages
site created only when none exists and its branch does (an existing site is left alone); the
`PUT` on `actions/permissions/fork-pr-contributor-approval`; the rulesets. Every step runs after an
earlier failure, and the task exits 1 when a required step failed. A security setting or the fork
pull request approval policy that GitHub refuses with HTTP 403, 404 or 422, a missing Pages branch
and a CodeQL 403 warn and do not fail.

- `manage.py repo` and the setup wizard run `update_all_repo_settings()`, which runs the labels
  task, the Actions policy task and `doit repo_settings_sync`, in that order. The wizard does so
  in the clone after its last push to `main`.
- A missing settings file, labels file or `uv` makes both fail before anything is sent. There is no
  fallback to the template's live settings.
- `description` is no longer sent: the wizard sets it when it creates the repository, and
  `manage.py repo` leaves it alone.
- An existing ruleset is matched by name first, then by the same `target` with `~DEFAULT_BRANCH` in
  `conditions.ref_name.include`; a ruleset matched that way keeps its own name (#1034).
- The ruleset is sent as written in the file, so a project changes its branch rules by editing it.

## Repository Settings

These are the general repository-level settings, set by the `[repository]` table.

| Setting | Purpose |
| :--- | :--- |
| **Issues**, **Projects** | Issue tracking with custom templates; project management if needed |
| **Wiki**, **Discussions** | Documentation lives in `docs/` via MkDocs; discussions are not used by default |
| **Allow squash merge** | The only merge strategy allowed (linear history) |
| **Allow merge commit**, **Allow rebase merge** | Off, to enforce the squash-only policy |
| **Allow auto-merge** | Required by the [Dependabot Auto-merge](dependabot-automerge.md) workflow so it can call `gh pr merge --auto` |
| **Delete branch on merge** | Cleans up feature branches automatically |
| **Allow update branch** | Offers the "Update branch" button on PRs |
| **Squash and merge commit title / message** | Default text for the merge commits |
| **Require sign-off on web commits** | Whether web commits need a sign-off |
| **Allow forking** | Organization-owned repositories only |

**Automated:** Yes. Only the keys in the file are sent; their values are the file's, and the file
is the place to read them. The default branch, visibility, name, description and home page are not
managed: they are set when the repository is created.

## Branch Protection (Rulesets)

Branch protection uses GitHub **repository rulesets** rather than the legacy
branch protection API. A new project gets a single ruleset named `main` applied
to the default branch. It is the `[[rulesets]]` table of `.github/repo-settings.toml`
in the commit the project was made from (ADR-9020, ADR-9034), not a copy of this
repository's live settings. The table below describes it; this repository's own
live ruleset is a separate setting.

### Ruleset: `main`

| Rule | Details |
| :--- | :--- |
| **Enforcement** | Active |
| **Target** | Default branch (`main`) |
| **Deletion** | Blocked -- cannot delete `main` |
| **Non-fast-forward** | Blocked -- no force pushes |
| **Creation** | Controlled |
| **Required linear history** | Enforced (squash merges only) |
| **Required signatures** | Commits must be signed |
| **Pull request required** | Yes, with the following parameters: |
| | Required approving reviews: 0 |
| | Dismiss stale reviews on push: Yes |
| | Require code owner review: No |
| | Require last push approval: No |
| | Required review thread resolution: Yes |
| | Allowed merge methods: squash only |
| **Required status checks** | `require-label` (job id in `.github/workflows/merge-gate.yml`) and `ci-complete` (job id in `.github/workflows/ci.yml`) |
| | Strict policy: Yes (branch must be up to date) |
| **Code scanning** | `CodeQL` tool, errors threshold, high-or-higher security alerts |
| **Code quality** | Errors severity threshold |
| **Bypass actors** | Repository admin role, on pull requests only (`bypass_mode: pull_request`); admins cannot push directly to `main` |

The check names are job ids, not workflow names. `ci-complete` runs with
`if: always()` and needs every CI job, so requiring it requires all of CI;
`require-label` is the Merge Gate. Both workflows run on `pull_request` to
`main` with no path filter, so the checks always report (#1403).

`mutation-start.yml` (job id `start`) has a path filter, so it does not always report, and it is not a required status check: do not add it to `required_status_checks`, or a pull request that leaves its paths alone would wait for a check that never runs. See [Pull Request Check](ci-cd-testing.md#pull-request-check).

**Automated:** Yes, `doit repo_settings_sync` sends it last.
The wizard applies it after its last push to `main`, because the rules require
signed commits and a pull request. An aborted wizard run therefore leaves
`main` unprotected, and the settings and labels unapplied, until
`python tools/pyproject_template/manage.py repo` is run. A ruleset that already covers the
default branch is updated in place under its own name, so a downstream repository whose ruleset
is named differently from the template's is not given a second one (#1034).

## Labels

Labels are used by issue templates, workflows, release notes, and Dependabot.

**Source of truth:** `.github/labels.yml`. The file is a flat list of entries with `name`, `color` (6-char hex, no leading `#`), and `description`. Run `doit repo_labels_sync` to reconcile the repository's labels with the file.

```bash
doit repo_labels_sync --dry-run   # Preview changes
doit repo_labels_sync             # Create missing labels, update drift
doit repo_labels_sync --prune     # Also delete labels not in the file
```

The task is idempotent — running it twice in a row is a no-op the second time. Color comparison is case-insensitive. `--prune` is off by default because deletion is destructive.

To add a label: edit `.github/labels.yml`, run `doit repo_labels_sync --dry-run` to preview, then `doit repo_labels_sync` to apply.

| Label | Color | Description | Used By |
| :--- | :--- | :--- | :--- |
| `automated` | `#02db74` | -- | Dependabot PRs |
| `bug` | `#d73a4a` | Something isn't working | Issue template, release notes |
| `chore` | `#FEF2C0` | Maintenance, tooling, CI tasks | Issue template |
| `dependencies` | `#0366d6` | Pull requests that update a dependency file | Dependabot PRs, release notes exclusion |
| `documentation` | `#0075ca` | Improvements or additions to documentation | Issue template, release notes |
| `duplicate` | `#cfd3d7` | This issue or pull request already exists | Manual triage |
| `enhancement` | `#a2eeef` | New feature or request | Issue template, release notes |
| `full-matrix` | `#1D76DB` | Run CI on all supported Python versions | `CI (full matrix)` workflow (dispatches `ci.yml` with `full_matrix: true`) |
| `github_actions` | `#000000` | Pull requests that update GitHub Actions code | Dependabot PRs |
| `good first issue` | `#7057ff` | Good for newcomers | Manual triage |
| `help wanted` | `#008672` | Extra attention is needed | Manual triage |
| `invalid` | `#e4e669` | This doesn't seem right | Manual triage |
| `needs-adr` | `#d4c5f9` | This issue requires an Architecture Decision Record | PR merge gate |
| `needs-triage` | `#FBCA04` | Needs review and prioritization | All issue templates |
| `question` | `#d876e3` | Further information is requested | Manual triage |
| `ready-to-merge` | `#0E8A16` | PR is reviewed and ready to merge. Exception: the `dependabot-automerge` workflow applies this label automatically to qualifying dependabot PRs. | Merge Gate workflow |
| `refactor` | `#F9D0C4` | Code refactoring and cleanup | Issue template |
| `security` | `#d73a4a` | Security vulnerability or fix | Manual triage |
| `wontfix` | `#ffffff` | This will not be worked on | Manual triage |

### Label usage by issue template

| Template | Auto-applied labels |
| :--- | :--- |
| Bug Report | `bug`, `needs-triage` |
| Feature Request | `enhancement`, `needs-triage` |
| Refactor Request | `refactor`, `needs-triage` |
| Documentation Request | `documentation`, `needs-triage` |
| Chore / Maintenance | `chore`, `needs-triage` |

**Automated:** Yes. `manage.py repo` (`update_all_repo_settings()`) and the wizard run
`uv run doit repo_labels_sync` against the project's own `.github/labels.yml`. That
creates missing labels *and* updates ones whose color or description drifted (#1034).

`manage.py` runs under a bare Python with no third-party packages, so it starts
`doit` as a subprocess rather than importing it. When `uv` or `.github/labels.yml`
is missing, the step fails and says so: the template's live labels are no longer read (#1487).

## Actions Event Policy

**Automated:** Yes. `update_all_repo_settings()` runs `uv run doit repo_actions_policy`, from
`manage.py repo` and from the wizard in the clone, because the task needs the checkout and its environment.
It creates the policy that lets the two dependabot workflows use `pull_request_target`, or updates it
when it drifted. A failure (for example a token without the right to administer Actions settings)
warns and names the manual steps; it does not stop setup. See
[Dependabot Auto-merge → Required Actions event policy](dependabot-automerge.md#required-actions-event-policy).
This policy is a different setting from `fork_pr_approval` in the settings file.

## GitHub Actions Workflows

All workflow files live in `.github/workflows/`. The table below summarizes
each workflow, its trigger, and required permissions.

| Workflow | File | Trigger | Permissions |
| :--- | :--- | :--- | :--- |
| **CI** | `ci.yml` | PR to `main` (opened, synchronize, reopened), `workflow_dispatch`, `workflow_call` | `contents: read` (per job: `id-token: write` on the coverage job) |
| **CI (full matrix)** | `ci-full-matrix.yml` | PR to `main` (labeled with `full-matrix`) -- dispatches `ci.yml` with `full_matrix: true` | `contents: read`, `id-token: write` |
| **CodeQL** | `codeql.yml` | Push to `main`, PR to `main`, Scheduled (Monday 04:27 UTC) | `contents: read`, `security-events: write`, `actions: read` |
| **Merge Gate** | `merge-gate.yml` | PR to `main` (opened, labeled, unlabeled, synchronize, reopened) | `contents: read` |
| **PR Validation** | `pr-checks.yml` | PR (opened, edited, synchronize) | `contents: read`, `pull-requests: read` |
| **Breaking Change Detection** | `breaking-change-detection.yml` | PR (opened, synchronize, edited) | `contents: read`, `issues: write`, `pull-requests: write` |
| **Benchmark** | `benchmark.yml` | Push to `main`, PR to `main`, `workflow_dispatch` | `contents: read` (per job: `contents: write` on `store`) |
| **Mutation Testing** | `mutation.yml` | Scheduled (Sunday midnight UTC), `workflow_dispatch` | `contents: read` (per job: `issues: write` on `report`) |
| **Mutation Start Check** | `mutation-start.yml` | PR to `main` (opened, synchronize, reopened) that changes `src/`, the selected tests, `pyproject.toml` or `uv.lock` | `contents: read` |
| **Release** | `release.yml` | Tag push (`vX.Y.Z`), `workflow_dispatch` (fails unless run for a `vX.Y.Z` tag) | `contents: read`, `id-token: write` (per job: `contents: write`) |
| **TestPyPI** | `testpypi.yml` | Tag push (PEP 440 prerelease tags: `v*a[0-9]*`, `v*b[0-9]*`, `v*rc[0-9]*`, `v*.dev[0-9]*`), `workflow_dispatch` | `contents: read`, `id-token: write` |
| **Repository Settings Check** | `repo-settings-check.yml` | Scheduled (Monday 05:31 UTC), `workflow_dispatch` | `contents: read`, `issues: write` |

### Workflows that must not run pull request code

GitHub runs a `pull_request_target` workflow with the base repository's secrets and token, also for a
pull request from a fork, and without the [approval](#fork-pull-request-approval) that a fork's
`pull_request` workflows may need. Such a workflow must never check out, install, build or run
anything from the pull request. The same rule covers a `workflow_run` workflow that follows a pull
request workflow. Run pull request code from `pull_request` only.

The two dependabot workflows use `pull_request_target` and follow this rule. See
[Dependabot Auto-merge](dependabot-automerge.md). Before running an outside pull request yourself, see
[Untrusted Branches](../../.github/SECURITY.md#untrusted-branches).

### Repository settings check

`repo-settings-check.yml` runs `doit repo_settings_check` against the template repository and opens
one `automated` issue, or comments on the open one, when it exits 1: a live value differs from
`.github/repo-settings.toml`, or the check could not run. The issue carries the end of the log. A
check that finds only unknown values passes. The job runs only for the template repository; a
project that wants it changes the `if:` on the job.

The workflow's `GITHUB_TOKEN` has no administration scope, so GitHub does not return some settings
to it. Those are reported as `unknown` and are neither a pass nor a difference. Which ones are
unknown is read from the log of a run.

### Key workflow details

- **CI** uses a matrix strategy with Python versions from
  `.github/python-versions.json`; only the oldest and newest versions are tested on
  every PR (Linux for both, plus Windows on the newest). Adding the `full-matrix` label to a PR triggers the dedicated
  `CI (full matrix)` workflow, which calls `ci.yml` with
  `full_matrix: true` and `all_os: true` to test every supported version on every OS.
- **Merge Gate** requires the `ready-to-merge` label on a PR before the
  `require-label` status check passes. This is a manual gate added by a reviewer.
- **Release** publishes to TestPyPI first, then PyPI, then creates a GitHub
  Release with auto-generated notes and SBOM attachments.

For detailed CI configuration, see the [CI/CD Testing Guide](ci-cd-testing.md).

## GitHub Environments

Release workflows use GitHub environments for OIDC-based publishing.

| Environment | Used By | Purpose |
| :--- | :--- | :--- |
| `testpypi` | `release.yml`, `testpypi.yml` | Publish pre-release and release packages to TestPyPI |
| `pypi` | `release.yml` | Publish release packages to PyPI |

### OIDC Trusted Publisher Configuration

Both environments use PyPI's trusted publisher mechanism instead of API tokens.
PyPI scopes each trusted publisher per `(owner, repo, workflow, environment)`
tuple, so the template requires **three** separate registrations — one for
each `(workflow, env)` pair the publish flow uses:

| # | Host | Workflow | Environment | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| 1 | TestPyPI | `testpypi.yml` | `testpypi` | Pre-release uploads (PEP 440 prerelease tags such as `v0.1.0a0`) |
| 2 | TestPyPI | `release.yml` | `testpypi` | Production-release canary (before PyPI) |
| 3 | PyPI | `release.yml` | `pypi` | Production-release publish |

For every registration, supply the same common fields:

- **Publisher:** GitHub Actions
- **Owner:** Your GitHub username or organization
- **Repository:** Your repository name

Then fill in the row-specific **Workflow** and **Environment** from the
table above. Missing registration #2 is the most common failure mode —
pre-releases still work, but the first production release fails at the
`release.yml` TestPyPI canary step with `403 Invalid API Token: OIDC
scoped token is not valid for project`.

**Automated:** Partial. Run `doit repo_publish_setup` to create the `testpypi`
and `pypi` environments in one step (idempotent). Trusted publishers must
still be configured manually on PyPI and TestPyPI — see the instructions
printed by `doit repo_publish_setup` and the
[release automation guide](release-and-automation.md#github-environments-trusted-publishing).

## Secrets and Variables

| Secret/Variable | Kind | Required | Purpose |
| :--- | :--- | :--- | :--- |
| `GITHUB_TOKEN` | Secret | Automatic | Provided by GitHub Actions; used by most workflows |
| `CODECOV_ENABLED` | **Variable** | Optional | Set to `true` to upload coverage to Codecov (see [Codecov opt-in](#codecov-opt-in)) |
| `RELEASE_APP_ID` | **Variable** | Recommended | GitHub App ID used by release automation and the dependabot auto-merge workflow |
| `RELEASE_APP_PRIVATE_KEY` | Secret | Recommended | GitHub App private key matching `RELEASE_APP_ID` |

### Codecov opt-in

The `Upload coverage to Codecov` step in `ci.yml` is off by default. The coverage floor
(`fail_under` in `[tool.coverage.report]`) is enforced by pytest-cov and does not depend on
Codecov; opting in adds the Codecov PR comment, history and badge.

1. Sign up at [codecov.io](https://codecov.io) and install the Codecov GitHub app on the repository.
2. Set the repository variable: `gh variable set CODECOV_ENABLED --body true`.

The upload authenticates with OIDC (`use_oidc: true`, `id-token: write`), so no `CODECOV_TOKEN`
secret is needed, and `disable_search: true` uploads only `tmp/coverage.xml`.

PyPI publishing uses OIDC (trusted publishers), so no `PYPI_TOKEN` secret is
needed.

!!! note "App credentials are strongly recommended"
    `RELEASE_APP_ID` and `RELEASE_APP_PRIVATE_KEY` are technically optional,
    but the dependabot auto-merge workflow degrades gracefully without them:
    the `ready-to-merge` label is still applied (via `GITHUB_TOKEN`), but the
    Merge Gate will **not** re-run automatically on the `labeled` event — a
    consequence of GitHub's workflow-triggering
    [loop-prevention rule](https://docs.github.com/en/actions/using-workflows/triggering-a-workflow#triggering-a-workflow-from-a-workflow).
    Configure the App for fully automated dependabot merges. See
    [Dependabot Auto-merge → Required GitHub App configuration](dependabot-automerge.md#required-github-app-configuration).

!!! warning "`RELEASE_APP_ID` is a Variable, not a Secret"
    `RELEASE_APP_ID` is stored as a **repository Variable**
    (`vars.RELEASE_APP_ID`), not a Secret. Workflows reference it as
    `${{ vars.RELEASE_APP_ID }}`. Storing it as a Secret would silently
    produce an empty string at runtime.

**Automated:** No. Secrets and variables must be added manually in
repository settings.

## Security Settings

Security features are applied by `doit repo_settings_sync` from the `[security]` table of
`.github/repo-settings.toml`.

| Setting | Purpose |
| :--- | :--- |
| **Secret scanning** | Detects accidentally committed secrets |
| **Secret scanning push protection** | Blocks pushes containing secrets |
| **Dependabot alerts** | Alerts for vulnerable dependencies; read and set through the `vulnerability-alerts` endpoint (204 is enabled, 404 is disabled) and sent before Dependabot security updates |
| **Dependabot security updates** | Automatic PRs for vulnerable dependencies |
| **CodeQL analysis** | Workflow-driven: runs from `.github/workflows/codeql.yml` on every push to `main`, PR to `main`, and weekly schedule |

!!! note
    Secret scanning and push protection are available for free on public
    repositories. Private repositories require GitHub Advanced Security (GHAS).

**Automated:** Yes, from the file. Secret scanning and push protection are sent as
`security_and_analysis` in a `PATCH` of the repository, Dependabot security updates with
`PUT` or `DELETE` on `automated-security-fixes`. GitHub answering 403, 404 or 422 warns
"not available for this repository" and does not fail the run. CodeQL
runs as a committed GitHub Actions workflow (`.github/workflows/codeql.yml`),
replicated automatically when the template generator copies workflow files
into a new repository. A fresh repository needs no API call for this, since
default setup was never enabled on it.

A repository that enabled GitHub's own CodeQL **default setup** before
adopting `codeql.yml` does need one: GitHub refuses to process SARIF
uploaded by an advanced workflow while default setup stays enabled, so every
`CodeQL` run fails until default setup is switched off. `[code_scanning]
default_setup = "not-configured"` makes `doit repo_settings_sync` check this: `GET
/repos/{owner}/{repo}/code-scanning/default-setup`, and if its `state` is
`configured`, `PATCH ... {"state": "not-configured"}`. A 403 from either call
warns instead of failing the run -- it can mean the token lacks the
Administration permission, that GitHub Advanced Security isn't enabled for
the repository, or (`PATCH` only) that the repository is archived. See
issues #431 and #1034, and
[Consumer Notes](../template/consumer-notes.md#managepy-repo-now-disables-codeql-default-setup).

### Fork pull request approval

`fork_pr_approval` in the `[actions]` table says which fork pull
request authors need approval before their workflows run. GitHub documents the setting for public
repositories. If GitHub refuses the request with HTTP 403, 404 or 422, the sync warns and does not
fail. Workflows triggered by `pull_request_target` run without this approval.

## Dependabot

Dependabot is configured via `.github/dependabot.yml` with two ecosystems:

| Ecosystem | Directory | Schedule | Labels |
| :--- | :--- | :--- | :--- |
| `uv` | `/` | Weekly (Monday 00:01 UTC) | `dependencies`, `automated` |
| `github-actions` | `/` | Weekly (Monday 00:01 UTC) | `dependencies`, `automated` |

### Grouping

Dev dependencies (`pytest*`, `ruff`, `mypy`, `coverage`) are grouped into a
single PR under the `uv` ecosystem.

### Commit message prefix

All Dependabot commits use the `chore(deps)` prefix to follow conventional
commits format.

**Automated:** No. The `.github/dependabot.yml` file is part of the template
and included in new repositories, but Dependabot itself must be enabled in
repository settings if not already active.

## GitHub Pages

Documentation is published to GitHub Pages from the `gh-pages` branch.

| Setting | Value |
| :--- | :--- |
| **Source branch** | `gh-pages` |
| **Source path** | `/` (root) |
| **Build tool** | MkDocs with Material theme |
| **Deployment** | Handled by CI or manual `doit docs_build` |

**Automated:** Yes, from the `[pages]` table. `doit repo_settings_sync` creates the site only when
none exists and its branch does; an existing site is left alone. The branch itself is created on
the first documentation deployment, so run the task again after it.

## Code Owners

The `.github/CODEOWNERS` file defines default reviewers for pull requests.
The template sets `@username` as the owner for all paths. Configuration
(`configure.py`, which the new-project wizard also runs) replaces it with the
repository owner, a user or an organization, in this file only.

Key ownership areas defined:

- `*` -- Default owner for all files
- `/docs/` and `*.md` -- Documentation
- `/.github/` -- GitHub configuration
- `/.github/workflows/` -- CI/CD pipelines
- `/src/` -- Core source code
- `/tests/` -- Test files
- `pyproject.toml` -- Project configuration
- `dodo.py` -- Task automation

**Automated:** No. The file is part of the template but requires manual
update with the correct username.

## Release Notes

Auto-generated release notes are configured in `.github/release.yml`.

| Category | Labels |
| :--- | :--- |
| Breaking Changes | `breaking` |
| New Features | `enhancement`, `feat` |
| Bug Fixes | `bug`, `fix` |
| Documentation | `documentation`, `docs` |
| Performance | `performance`, `perf` |
| Other Changes | `*` (catch-all) |

### Excluded from release notes

PRs with these labels are excluded from auto-generated notes:

- `dependencies`
- `needs-triage`

**Automated:** No. The `.github/release.yml` file is part of the template.

## Special Branches

| Branch | Purpose | Protected |
| :--- | :--- | :--- |
| `main` | Default branch; all PRs target this branch | Yes (ruleset) |
| `gh-pages` | Published documentation site | No |
| `gh-benchmarks` | Benchmark trend data for the Benchmark workflow | No |

## Summary of Manual Steps

After creating a new repository from the template, these items require manual
configuration:

1. **Environments** -- Run `doit repo_publish_setup` to create the `testpypi` and `pypi` environments in one step
2. **OIDC Trusted Publishers** -- Configure on PyPI and TestPyPI
3. **Variables and secrets** -- Optionally set `CODECOV_ENABLED=true` ([Codecov opt-in](#codecov-opt-in)) and add release app credentials
4. **CODEOWNERS** -- Filled in with the owner by configuration; check it for a project made another way
5. **Dependabot** -- Verify Dependabot is enabled in repository settings
6. **Actions event policy** (public repositories) -- Automated by setup. For an existing repository, run `doit repo_actions_policy` once; without the policy auto-merge never starts. See [Dependabot Auto-merge → Required Actions event policy](dependabot-automerge.md#required-actions-event-policy)

For the full post-setup checklist, see the [New Project Setup](../template/new-project.md) guide.

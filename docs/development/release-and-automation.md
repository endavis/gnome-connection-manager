---
title: Release Automation & Security
description: Automated versioning, release management, and security tooling
audience:
  - contributors
  - maintainers
tags:
  - release
  - security
  - automation
---

!!! warning "This project does not release this way"

    A GCM release is a `vX.Y.Z` tag on `main`, which starts a workflow of GCM's own,
    `release-packages.yml`: it tests a `.deb` and an `.rpm`, and attaches them to a GitHub
    Release. Nothing is published to PyPI — a wheel
    cannot supply GTK 3, VTE or PyGObject — and there is no `release.yml`, no
    `testpypi.yml` and no `hatch-vcs`. The version is static, in four files that
    `tests/test_release_check.py` keeps equal, and `CHANGELOG.md` is written by hand. GCM
    releases as Contributing describes, not with `doit release_create`: the version synced in
    #324 is meant to handle a static version and a hand-written changelog, but it has not
    been tried here.

    The page is kept because the machinery it describes is present in the vendored
    `tools/doit/`, and because other pages link into its sections. Read it as the
    template's flow, not this project's. See
    [Contributing](../../.github/CONTRIBUTING.md#release-process) for how GCM releases.

# Release Automation & Security

This guide covers automated versioning, release management, governance validation, and security tooling available in this Python project template.

## Table of Contents
- [Automated Versioning](#automated-versioning)
- [Release Management](#release-management)
- [GitHub Environments & Trusted Publishing](#github-environments-trusted-publishing)
- [Release Notes](#release-notes)
- [PR Merging](#pr-merging)
- [Security & Quality Tasks](#security-quality-tasks)
- [SBOM Generation](#sbom-generation)
- [Governance Validation](#governance-validation)
- [Environment Configuration](#environment-configuration)

## Automated Versioning

This project uses **hatch-vcs** for automated, git tag-based versioning. Version numbers are derived from git tags - no manual edits to `pyproject.toml` or `_version.py` are required.

### How It Works

- **Git Tags**: Version source of truth (e.g., `v0.1.0`, `v1.0.0`)
- **Tag Pattern**: `[tool.hatch.version] tag-pattern` accepts only tags in commitizen's `tag_format` (`v$version`); a tag such as `d0.1.1` is not a version tag
- **Automatic Generation**: The `_version.py` file is auto-generated during builds
- **Dynamic Versioning**: Version is set to `dynamic = ["version"]` in `pyproject.toml`

### Version Formats

```bash
# Production releases
v1.0.0         # Major release
v1.1.0         # Minor release (new features)
v1.1.1         # Patch release (bug fixes)

# Pre-releases (for TestPyPI) — PEP440 format emitted by commitizen
v1.0.0a0         # Alpha release
v1.0.0b1         # Beta release
v1.0.0rc0        # Release candidate
v1.0.0.dev2      # Development release
```

### Checking Current Version

```bash
# From installed package (replace 'your-package' with your package name)
uv run python -c "from importlib.metadata import version; print(version('your-package'))"

# Development version (shows git-based dev version)
# Example output: 0.0.1.dev519+g295cc7b6b.d20251229
```

## Release Management

Releases follow a single PR-based flow powered by **commitizen**. The
changelog and version bump are reviewed in a pull request; after the PR
merges, a lightweight tagging step triggers the publish workflow. Direct-to-
`main` release commands are not supported — they are incompatible with the
template-default `no-commit-to-main` hook.

### Release Flow

```bash
# Step 1: open a release PR (production or pre-release)
uv run doit release_create [--prerelease=alpha|beta|rc] [--increment=MAJOR|MINOR|PATCH]

# --> reviewer merges the PR --

# Step 2: tag main and trigger publish
uv run doit release_tag
```

Both commands must be run from `main`. `doit release_create` also needs a clean
working tree, and after its `git pull` local `main` must equal `origin/main`: it stops
before creating anything when unpushed local commits or a stale `main` would otherwise
ship in the release PR (#1457).
`--prerelease` and `--increment` can be combined (e.g.
`doit release_create --prerelease=alpha --increment=minor` forces a pre-release of
the chosen bump type — see [issue #475](https://github.com/endavis/pyproject-template/issues/475)).

### Before your first pre-release

`doit release_create --prerelease=alpha|beta|rc` requires a baseline `v*` tag so
commitizen has an anchor version to bump from. Without one the task refuses
and prints guidance (see [issue #448](https://github.com/endavis/pyproject-template/issues/448)).

**New projects (bootstrap flow).** `tools/pyproject_template/configure.py`
auto-seeds a `v0.0.0` tag on the root commit, so nothing else is required. The
tag stays local: a plain `git push` does not send tags, and pushing the tag starts
the release workflow (`release.yml` runs on every `v[0-9]+.[0-9]+.[0-9]+` tag), so push it
only when you want that release run:

```bash
git push origin v0.0.0
```

**Existing projects (synced from the template before the auto-seed
landed).** Seed the baseline tag manually, once per project:

```bash
# From the project root:
git tag v0.0.0 "$(git rev-list --max-parents=0 HEAD | head -1)"
git push origin v0.0.0
```

After that, `doit release_create --prerelease=alpha` produces the expected
`v0.1.0a0` PR. Skip this step entirely if your first release is a
production release (`doit release_create` without `--prerelease` works on a
tagless repo — commitizen defaults to `v0.1.0`).

### Step 1: Create the release PR (`doit release_create`)

`doit release_create` determines the next version, creates a `release/vX.Y.Z`
branch, updates `CHANGELOG.md`, and opens a PR for review.

```bash
# Auto-detect the next version from conventional commits
uv run doit release_create

# Force a specific increment
uv run doit release_create --increment=major   # 1.0.0 → 2.0.0
uv run doit release_create --increment=minor   # 1.0.0 → 1.1.0
uv run doit release_create --increment=patch   # 1.0.0 → 1.0.1

# Open a pre-release PR (TestPyPI)
uv run doit release_create --prerelease=alpha  # 1.0.0 → 1.0.1a0
uv run doit release_create --prerelease=beta
uv run doit release_create --prerelease=rc
```

**What it does:**

1. ✅ Verifies you're on the `main` branch
2. ✅ Validates `--prerelease` (must be empty, `alpha`, `beta`, or `rc`), `--issue` (must be empty or a number) and `--increment` (must be empty, `MAJOR`, `MINOR` or `PATCH`, in any case)
3. ✅ Checks for uncommitted changes
4. ✅ Pulls latest changes from remote
5. ✅ **Runs governance validations** (commit subjects, issue links)
6. ✅ Runs all quality checks (`doit code_check`)
7. ✅ Asks commitizen for the next version (`cz bump --get-next`)
8. ✅ Creates a `release/vX.Y.Z` branch
9. ✅ Updates `CHANGELOG.md` and commits it
10. ✅ Pushes the branch and opens a PR titled `release: vX.Y.Z`

The PR can be reviewed, discussed, and approved like any other change.

#### Commit subject check

Step 5 walks the first-parent history of `main` since the last tag (the last 10 commits when
there is no tag) and checks every subject, so a squash commit, a merge commit and a direct
commit are all covered. A subject must be `<type>[(scope)][!]: <subject>`, with the same types
as the PR title check (`feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `ci`, `perf`,
`release`). A subject that is not conventional blocks the release, and every such subject is
printed in full. A conventional subject with no PR reference (`(#N)` or `(merges PR #N)`) only
warns. GitHub's own `Merge commit from fork` is accepted with a warning that it is not in the
changelog.

Merged history on `main` cannot be edited, so rewriting it is not the answer. If the subjects
are acceptable, run `doit release_create --accept-subjects`: the bad subjects are printed as a
warning and the release continues. The release PR's own `release:` commit passes next time,
because the tag is placed on the release commit and only commits after the last tag are
checked.

### Step 2: Tag the release (`doit release_tag`)

After the release PR is merged to `main`:

```bash
git checkout main
git pull
uv run doit release_tag
```

**What it does:**

1. ✅ Verifies you're on the `main` branch
2. ✅ Pulls latest changes
3. ✅ Finds the most recently merged `release/` PR into `main` (the latest `mergedAt` among the PRs whose head branch starts with `release/`)
4. ✅ Extracts the version from the PR title (falls back to the branch name)
5. ✅ Creates the git tag `vX.Y.Z` on the release PR's merge commit, saying so when `main` has moved past it
6. ✅ Pushes the tag, which triggers the publish workflow

`doit package_publish` (the local publish path) first requires a clean working tree and a
release tag on `HEAD` that matches the project's `[tool.commitizen] tag_format`, then
empties `dist/` before `uv build`, so a stale artifact is never uploaded (#1457).

### Pre-releases (TestPyPI)

Pass `--prerelease=<type>` to `doit release_create` to open a pre-release PR:

| Type | Use when |
| --- | --- |
| `alpha` | Early, unstable snapshots for internal testing |
| `beta` | Feature-complete but not yet stable |
| `rc` | Release candidate; only fixes expected before the final release |

Pre-release tags (e.g. `v1.2.0a0`, `v1.2.0b1`, `v1.2.0rc0`, `v1.2.0.dev2`)
trigger the TestPyPI publish workflow; production tags (e.g. `v1.2.0`) trigger
TestPyPI followed by PyPI.
See the [Workflow Triggers](https://github.com/endavis/pyproject-template/blob/main/.github/CONTRIBUTING.md#workflow-triggers)
table in `CONTRIBUTING.md` for the full mapping.

To try a pre-release, install it from TestPyPI. Its dependencies are on the real PyPI, so name both indexes:

```bash
uv pip install --index-url https://test.pypi.org/simple/ --extra-index-url https://pypi.org/simple/ your-package==1.2.0a0
```

TestPyPI does not accept a second upload of the same version, so a fix to a pre-release is a new pre-release.
The workflows publish; do not run `uv publish` by hand for a release.

### Downstream opt-ins: static version and hand-written changelog

`doit release_create` reads two `[tool.commitizen]` keys to decide what a release PR changes (issue
#971). The template sets `version_provider = "scm"` and `update_changelog_on_bump = true`, so its
own release PR changes only a generated `CHANGELOG.md`. A downstream project that versions or
writes its changelog differently gets a release PR that matches.

| `[tool.commitizen]` | What `doit release_create` does |
| :--- | :--- |
| `version_provider = "scm"` | Leaves version files alone; the tag is the version. |
| `version_provider` is anything else | Bumps every version file and `uv.lock` (below). |
| `update_changelog_on_bump = true` | Generates `CHANGELOG.md` from commit subjects. |
| `update_changelog_on_bump` is `false` **or missing** | Treats `CHANGELOG.md` as hand-written (below). |

A missing `update_changelog_on_bump` counts as hand-written because that is commitizen's own
default for it. A project that never set the key gets its `## [Unreleased]` section renamed, or a
clear abort, instead of `cz changelog` overwriting entries it wrote by hand.

**A static version.** With `version_provider` set to something other than `"scm"` (e.g.
`"pep621"`) and the files that carry the version listed in `version_files`:

```toml
[tool.commitizen]
version_provider = "pep621"
version_files = [
    "src/mypkg/__init__.py:__version__",
    "Makefile:VERSION",
]
```

`doit release_create` runs, on the release branch:

```bash
uv run cz bump --files-only --yes <next_version>
uv lock
```

`pyproject.toml`, every path in `version_files`, and `uv.lock` are committed alongside
`CHANGELOG.md` in a single commit, `chore: release v<next_version>`. `uv.lock` has to move with
the version because it records the project's own version, and `uv lock --check` (run by the
`uv-lock-check` pre-commit hook) fails once `pyproject.toml` alone has moved. With
`update_changelog_on_bump = true`, the bump writes the changelog itself, so `doit release_create` does
not run `cz changelog` again — it would exit 16, finding the new version's heading with no tag
behind it.

**A hand-written changelog.** `doit release_create` skips `cz changelog --incremental` and renames the
project's own `## [Unreleased]` heading in `CHANGELOG.md` to `## [<next_version>] - <YYYY-MM-DD>`,
under a new, empty `## [Unreleased]`. Every entry already under the old heading is kept as written:

```markdown
## [Unreleased]

## [1.2.0] - 2026-10-21

### Added
- A hand-written entry
```

It checks the changelog before creating the release branch, and aborts if `CHANGELOG.md` has no
`## [Unreleased]` heading or that section has no entries — there is nothing to release under the
new version in either case. Any later abort discards what the release changed before returning to
`main`, so a version-file bump is never carried back onto it.

**Linking a release issue.** A release PR is exempt from the Validate Issue Link check by its
`release/v*` branch. A project that files an issue for each release can link it with
`doit release_create --issue=<N>`, which writes
`Addresses #<N>` into the PR body; `doit pr_merge` then records it in the merge commit.

### Example Release Cycle

```bash
# 1. Develop features with conventional commits on feature branches
git commit -m "feat: add new feature (#99)"
git commit -m "fix: resolve bug (#100)"

# 2. Cut an alpha for internal testing
uv run doit release_create --prerelease=alpha
# --> Opens PR "release: v0.2.0a0"
# --> Reviewer merges the PR
uv run doit release_tag
# --> Tag v0.2.0a0 pushed; TestPyPI publish triggered

# 3. Install from TestPyPI for testing
pip install --index-url https://test.pypi.org/simple/ your-package==0.2.0a0

# 4. Fix issues and cut a beta
git commit -m "fix: address alpha feedback (#101)"
uv run doit release_create --prerelease=beta
# --> ... merge PR, tag, publish to TestPyPI ...

# 5. Cut the final release
uv run doit release_create
# --> Opens PR "release: v0.2.0", reviewer merges
uv run doit release_tag
# --> Tag v0.2.0 pushed; publish workflow runs TestPyPI → PyPI
```

Both publish workflows' `build` job runs `doit package_wheel_check --dist=dist` against the exact wheel
that gets uploaded — installing it into a throwaway venv, importing it, and running every
`[project.scripts]` entry with `--help` — so a packaging regression (missing module, broken entry
point, missing `py.typed` or data file) fails the build step rather than reaching PyPI. The check
also passes the pushed tag as `--expect-version`, so a wheel whose version is not the tag's fails
too. `release.yml` always has a tag (its `guard` job requires one); `testpypi.yml` compares the
version only on a tag push, and a manual run from a branch skips that comparison. See
[`package_wheel_check`](doit-tasks-reference.md#package_wheel_check).

## GitHub Environments & Trusted Publishing

`release.yml` runs only for a tag named `vX.Y.Z`: its first job, `guard`, fails any other run, so a manual
run from a branch cannot publish (#1442). To run a release again, start the workflow by hand with the tag
as its ref; a second run for a tag that already has a GitHub release fails at `gh release create`.

The release and TestPyPI publish workflows (`.github/workflows/release.yml`
and `.github/workflows/testpypi.yml`) authenticate to PyPI and TestPyPI via
**OpenID Connect trusted publishing**. That flow requires two GitHub
Environments to exist on the repository before the first publish can
succeed:

| Environment | Used by | Purpose |
| --- | --- | --- |
| `testpypi` | `release.yml` (pre-publish canary), `testpypi.yml` | OIDC identity for TestPyPI |
| `pypi` | `release.yml` (production step) | OIDC identity for PyPI |

The environments are created empty — no protection rules, reviewers, or
tag patterns are applied. The release workflows already restrict
publishing on the Git-tag level (`release.yml` runs for `vX.Y.Z` tags, `testpypi.yml` for PEP 440
prerelease tags), so layered
tag-pattern protection on the environment itself is a reasonable future
enhancement but not a blocker for publishing.

### One-step bootstrap: `doit repo_publish_setup`

New projects should run `doit repo_publish_setup` once
after first push:

```bash
doit repo_publish_setup
```

The task:

1. Uses `gh` to determine the current repository's `owner/repo` slug.
2. For each of `testpypi` and `pypi`: checks whether the environment
   exists. Missing environments are created via `gh api -X PUT
   repos/<owner>/<repo>/environments/<name>`.
3. Prints follow-up instructions for registering the project as a
   trusted publisher on TestPyPI and PyPI — a manual step that can only
   be completed from the user's own PyPI session.

Running the task twice is a no-op: existing environments are reported
as `already exists` and skipped.

### Managing individual environments

The same helpers are available as standalone tasks:

```bash
# Create a single environment by name (idempotent)
doit repo_env_create --name=pypi
doit repo_env_create --name=testpypi

# List all environments on the current repository
doit repo_env_list
```

See [Doit Tasks Reference](doit-tasks-reference.md#repo_env_create) for the
full option matrix.

### Trusted-publisher registration (manual)

Creating the GitHub Environment is only half the setup. The other half
is registering this project as a trusted publisher on PyPI and TestPyPI,
which must be done by the project owner through the PyPI web UI.

PyPI scopes trusted publishers per `(owner, repo, workflow, environment)`
tuple, and the template fires three distinct `(workflow, env)` pairs —
two against TestPyPI and one against PyPI. Each pair needs its own
registration:

| # | Host | Registration page | Workflow | Environment | Purpose |
| --- | --- | --- | --- | --- | --- |
| 1 | TestPyPI | <https://test.pypi.org/manage/account/publishing/> | `testpypi.yml` | `testpypi` | Pre-release uploads (`v*-*` tags) |
| 2 | TestPyPI | <https://test.pypi.org/manage/account/publishing/> | `release.yml` | `testpypi` | Production-release canary — `release.yml` uploads to TestPyPI before PyPI as a sanity check |
| 3 | PyPI | <https://pypi.org/manage/account/publishing/> | `release.yml` | `pypi` | Production-release publish |

For every form, supply the same common fields:

- **PyPI project name** — the distribution name from `pyproject.toml`.
- **Owner** — the GitHub user or organization that owns the repository.
- **Repository name** — the repository name on GitHub.

And use the per-row **Workflow filename** and **Environment name** from
the table above.

Skipping registration #2 is the most common mistake. Pre-releases still
work (they use registration #1), but the first production release fails
at `release.yml`'s TestPyPI canary step with a `403 Invalid API Token:
OIDC scoped token is not valid for project` error — because
`release.yml` + `testpypi` is a different scope from `testpypi.yml` +
`testpypi`.

Once all three sides are registered, pushing a `v*` tag (via `doit
release_create` followed by `doit release_tag`) triggers the publish workflow,
which authenticates via OIDC and uploads the built distribution.

**Pinning.** `pypa/gh-action-pypi-publish` is pinned to the commit of a released version (`# vX.Y.Z` comment) like every other action, in `release.yml` and `testpypi.yml`. Dependabot's `github-actions` ecosystem updates the pin as it does the others.

**Further reading**

- [PyPI docs: Trusted Publishing](https://docs.pypi.org/trusted-publishers/)
- [GitHub docs: Configuring OpenID Connect in PyPI](https://docs.github.com/en/actions/security-for-github-actions/security-hardening-your-deployments/configuring-openid-connect-in-pypi)

## Release Notes

Release notes are automatically generated from merged pull requests when a GitHub release is created. The release workflow creates a GitHub release with auto-generated notes after publishing to PyPI.

### How It Works

1. When a version tag (e.g., `v1.0.0`) is pushed, the release workflow runs
2. After the package is published to PyPI, the `github-release` job creates a GitHub release
3. GitHub generates release notes by categorizing merged PRs since the last release
4. SBOM files are attached to the release as downloadable assets

### Category Configuration

PR labels and conventional commit prefixes are mapped to release note sections in `.github/release.yml`:

| Section | Labels |
|---------|--------|
| **Breaking Changes** | `breaking` |
| **New Features** | `enhancement`, `feat` |
| **Bug Fixes** | `bug`, `fix` |
| **Documentation** | `documentation`, `docs` |
| **Performance** | `performance`, `perf` |
| **Other Changes** | Everything else |

PRs with the `dependencies` or `needs-triage` labels are excluded from release notes.

### Customizing Categories

To add or modify categories, edit `.github/release.yml`:

```yaml
changelog:
  exclude:
    labels:
      - dependencies
      - needs-triage
  categories:
    - title: Breaking Changes
      labels:
        - breaking
    - title: New Features
      labels:
        - enhancement
        - feat
    # Add more categories here
    - title: Other Changes
      labels:
        - "*"
```

Categories are evaluated in order. A PR is placed in the first matching category. The `"*"` wildcard matches any label and serves as a catch-all.

### Further Reading

- [GitHub Docs: Automatically generated release notes](https://docs.github.com/en/repositories/releasing-projects-on-github/automatically-generated-release-notes)
- [GitHub Docs: Configuring automatically generated release notes](https://docs.github.com/en/repositories/releasing-projects-on-github/automatically-generated-release-notes#configuring-automatically-generated-release-notes)

## PR Merging

Use `doit pr_merge` to merge pull requests with properly formatted commit messages. This task enforces the merge commit format and provides a consistent workflow.

### Basic Usage

```bash
# Merge PR for current branch
doit pr_merge

# Merge specific PR by number
doit pr_merge --pr=123

# Keep the branch (and its worktree) after merge (default deletes it)
doit pr_merge --keep-branch
# (GitHub still deletes the remote branch if the repository's "Automatically delete
# head branches" setting is on, as it is in the template.)

# Automatically close linked issues after merge
doit pr_merge --auto-close
```

### What It Does

1. **Checks the base branch** - Refuses a PR that does not target the default branch, so nothing merges into another branch
2. **Validates PR title** - Ensures the title follows conventional commit format (`<type>: <subject>`)
3. **Extracts linked issues** - Parses the PR body for `Addresses #XX` lines (see [Linking Issues in PRs](#linking-issues-in-prs))
4. **Formats merge commit** - Creates a standardized commit message with PR and issue references
5. **Squash merges** - Uses squash merge to maintain clean history
6. **Deletes branch** - Removes the source branch after merge (default behavior)
7. **Reminds to close issues** - Displays commands to manually close linked issues

### Merge Commit Format

The task automatically formats the merge commit subject:

```
<type>: <subject> (merges PR #XX, addresses #YY)
<type>: <subject> (merges PR #XX)
```

**Examples:**
```
feat: add user authentication (merges PR #102, addresses #99)
fix: resolve parsing error (merges PR #103, addresses #100, #101)
docs: update installation guide (merges PR #104)
refactor: extract helper functions (merges PR #105, addresses #50)
```

### Linking Issues in PRs

In your PR body, link each issue with a line that starts with `Addresses #N`. This section is the one description of the rule; `doit pr_merge` and the Validate Issue Link check of `pr-checks.yml` apply it the same way.

| Keyword | Effect | Use When |
|---------|--------|----------|
| `Addresses #XX` | Included as `addresses #XX` in merge commit | PR relates to the issue |

> [!NOTE]
> The form is a line that starts with `Addresses #N`: capital A, nothing before it on the line. Write one such line per issue; a body may have several.
>
> - HTML comments are ignored by both `doit pr_merge` and the PR check, so the `Addresses #(issue)` placeholder in the PR template links nothing until you fill it in. An unclosed `<!--` hides the rest of the body.
> - Text inside a code block is still matched (by design; `TestExtractLinkedIssues` records it).
> - Other forms are not found by `doit pr_merge`: lowercase `addresses #N`, a mid-sentence `This PR Addresses #N`, a bare `#N`, `Closes`/`Fixes`/`Part of #N`, `Addresses: #N`. The PR check rejects them too, and its failure message names the near miss it sees.
> - Only the first number on a line counts: `Addresses #1, #2` links `#1`. Put each issue on its own line.
> - The check's only exemptions are PRs from a `release/v*` branch and PRs opened by `dependabot[bot]`.

**Example PR body:**
```markdown
## Summary
- Add login form component
- Implement session management

Addresses #99

## Test Plan
- [ ] Test login flow
```

### Closing Issues After Merge

By default, issues are **not automatically closed** when using `Addresses`. After merging, `doit pr_merge` prints the `gh issue close` commands so you can close linked issues manually:

```bash
# The task displays these commands after merge
gh issue close 99 --comment "Addressed in PR #102"
gh issue close 100 --comment "Addressed in PR #103"
```

This ensures issues are explicitly closed with a reference to the PR that addressed them.

#### Auto-closing linked issues

Pass `--auto-close` to have `doit pr_merge` run the `gh issue close` commands itself after a successful merge:

```bash
doit pr_merge --auto-close
doit pr_merge --pr=123 --auto-close
```

Each linked issue is closed with the comment `Addressed in PR #XX`, matching the format used in the manual reminder.

### Why Use `doit pr_merge`?

| Direct `gh pr merge` | `doit pr_merge` |
|---------------------|-----------------|
| Default commit message | Enforced format with PR/issue links |
| May not validate title | Validates conventional commit format |
| Manual issue tracking | Extracts and displays linked issues |
| No post-merge guidance | Reminds to close issues |

## Security & Quality Tasks

This project includes comprehensive security scanning and code quality tools.

### Security Tasks

```bash
# Run dependency vulnerability audit (pip-audit)
uv run doit deps_audit

# Run static security analysis (bandit)
uv run doit code_security

# Check all dependency licenses
uv run doit deps_licenses
```

**Installing Security Tools:**
```bash
# The security tools are the `security` extra, which install_dev installs with the dev tools
uv run doit install_dev
```

### Quality Tasks

```bash
# Check spelling in code and docs (codespell)
uv run doit code_spell_check

# Format pyproject.toml (pyproject-fmt)
uv run doit pyproject_format
```

### Task Details

#### `doit deps_audit`
- **Tool**: pip-audit
- **Purpose**: Scans dependencies for known CVE vulnerabilities
- **When**: Run before releases, periodically in CI
- **Example**:
  ```bash
  $ uv run doit deps_audit
  No known vulnerabilities found
  ```

#### `doit code_security`
- **Tool**: bandit
- **Purpose**: Static security analysis of Python code
- **Configuration**: See `[tool.bandit]` in `pyproject.toml`
- **Excludes**: tests/, tmp/, .venv/
- **Example**:
  ```bash
  $ uv run doit code_security
  [main]  INFO    profile include tests: None
  [main]  INFO    profile exclude tests: None
  [main]  INFO    running on Python 3.12.0
  Run started
  ...
  Code scanned:
          Total lines of code: 5234
          Total lines skipped: 123
  ```

#### `doit code_spell_check`
- **Tool**: codespell
- **Purpose**: Catches typos in code, tests, docs, README
- **Configuration**: See `[tool.codespell]` in `pyproject.toml`
- **Example**:
  ```bash
  $ uv run doit code_spell_check
  # Checks all files for common typos and suggests corrections
  ```

#### `doit pyproject_format`
- **Tool**: pyproject-fmt
- **Purpose**: Formats and validates pyproject.toml structure
- **Auto-fixes**: Sorts dependencies, standardizes formatting
- **Example**:
  ```bash
  $ uv run doit pyproject_format
  Formatted pyproject.toml
  ```

#### `doit deps_licenses`
- **Tool**: pip-licenses
- **Purpose**: Lists all dependency licenses for compliance
- **Output**: Markdown table by license type
- **Example**:
  ```bash
  $ uv run doit deps_licenses
  | Name         | Version | License     |
  |--------------|---------|-------------|
  | click        | 8.1.7   | BSD-3-Clause|
  | pydantic     | 2.5.0   | MIT         |
  ```

#### `doit deps_sbom`
- **Tool**: cyclonedx-py
- **Purpose**: Generates a Software Bill of Materials (SBOM) in CycloneDX format
- **Output**: `tmp/sbom.json` (JSON) and `tmp/sbom.xml` (XML)
- **Example**:
  ```bash
  $ uv run doit deps_sbom
  # Generates tmp/sbom.json and tmp/sbom.xml
  ```

### SBOM Generation

A **Software Bill of Materials (SBOM)** is a machine-readable inventory of all software components and dependencies in a project. SBOMs are increasingly required for regulatory compliance (e.g., US Executive Order 14028) and are essential for security auditing and supply chain transparency.

#### Why SBOM Matters

- **Compliance**: Many organizations and government agencies require SBOMs for software procurement
- **Security Auditing**: Enables automated vulnerability scanning across all dependencies
- **Supply Chain Transparency**: Provides a complete picture of third-party components
- **Incident Response**: Quickly determine if a newly discovered vulnerability affects your software

#### Local Usage

Generate SBOMs locally using the `doit deps_sbom` task:

```bash
# Install the security extra (if not already installed)
uv run doit install_dev

# Generate SBOM files
uv run doit deps_sbom
```

This produces two files in the `tmp/` directory:

- `tmp/sbom.json` — CycloneDX JSON format
- `tmp/sbom.xml` — CycloneDX XML format

#### Release Integration

SBOMs are automatically generated and attached to every GitHub release:

1. During the **build** job, the built wheel is installed alone into a scratch environment and `cyclonedx-py` generates both JSON and XML SBOMs from it, so the SBOM lists the package's runtime dependencies and not the dev or security tools used to build it
2. The SBOM files are uploaded as a separate `sbom` artifact (the `dist` artifact is wheels + sdist only, so twine in the publish jobs does not reject the SBOM files as `InvalidDistribution`)
3. After publishing to PyPI, the **github-release** job downloads the `sbom` artifact and attaches both SBOMs to the GitHub release as downloadable assets

Users can download the SBOM from the GitHub release page for any version.

#### Using SBOMs for Vulnerability Scanning

You can feed the generated SBOM into vulnerability scanners for continuous monitoring:

```bash
# Using grype (https://github.com/anchore/grype)
grype sbom:tmp/sbom.json

# Using trivy (https://github.com/aquasecurity/trivy)
trivy sbom tmp/sbom.json

# Using osv-scanner (https://github.com/google/osv-scanner)
osv-scanner --sbom=tmp/sbom.json
```

### Integrating into CI

Add security checks to your CI pipeline:

```yaml
# .github/workflows/security.yml
name: Security Scan

on:
  schedule:
    - cron: '0 0 * * 0'  # Weekly
  workflow_dispatch:

jobs:
  security:
    runs-on: ubuntu-latest
    steps:
      # checkout + uv setup, SHA-pinned — see .github/workflows/ci.yml
      - name: Run security audit
        run: uv run doit deps_audit
      - name: Run bandit scan
        run: uv run doit code_security
```

## Governance Validation

This project enforces governance rules to ensure code quality and traceability.

### Validation Functions

#### 1. Merge Commit Format Validation

**Purpose**: Ensures all merge commits follow conventional format with PR/issue links.

**Required Format**:
```
<type>: <subject> (merges PR #XX, addresses #YY)
<type>: <subject> (merges PR #XX)
```

**Examples**:
```
✅ feat: add new feature (merges PR #102, addresses #99)
✅ fix: resolve bug (merges PR #103, addresses #100)
✅ docs: update guide (merges PR #104)
✅ refactor: extract utils (merges PR #105, addresses #50)

❌ Add new feature                    # Missing type
❌ feat: add feature                  # Missing PR reference
❌ feat: add feature (PR #102)        # Wrong format
```

See [PR Merging](#pr-merging) for details.

**Valid Types**: `feat`, `fix`, `refactor`, `docs`, `test`, `chore`, `ci`, `perf`, `release`

`release` is included so that merge commits from the release PRs that
`doit release_create` opens (e.g. `release: v0.1.0a0 (merges PR #652)`) pass
governance validation on the next release cut.

**When It Runs**: During `doit release_create` (blocks on failure)

#### 2. Issue Link Validation

**Purpose**: Encourages linking commits to issues for better tracking.

**Checks**: All non-docs, non-merge commits should reference an issue (`#123`)

**Examples**:
```
✅ feat: add new feature (#99)
✅ fix: resolve bug addresses #100
✅ docs: update README                # Docs exempt

⚠️ feat: add new feature             # Warning only
```

**When It Runs**: During `doit release_create` (warning only, doesn't block)

### Pre-commit Hooks

The template includes pre-commit hooks that run on every commit:

```yaml
# .pre-commit-config.yaml
hooks:
  - ruff-format: Auto-format Python code
  - ruff: Lint and auto-fix issues
  - mypy: Type checking (runs `doit code_type_check`)
  - check-branch-name: Enforce branch naming convention
```

**Branch Naming Convention**:
```
✅ issue/99-feature-name
✅ feat/102-add-feature
✅ fix/103-resolve-bug
✅ docs/installation-guide
✅ hotfix/critical-fix
✅ release/v1.0.0
✅ main
✅ develop

❌ my-feature-branch
❌ fix-bug
❌ random-name
```

### Conventional Commits

All commits should follow the [Conventional Commits](https://www.conventionalcommits.org/) specification:

**Format**:
```
<type>[(scope)]: <subject>

[optional body]

[optional footer]
```

**Types**:
- `feat`: New feature (triggers MINOR version bump)
- `fix`: Bug fix (triggers PATCH version bump)
- `refactor`: Code refactoring (triggers PATCH version bump)
- `perf`: Performance improvement (triggers PATCH version bump)
- `docs`: Documentation only
- `test`: Adding/updating tests
- `chore`: Maintenance tasks
- `ci`: CI/CD changes

**Breaking Changes** (triggers MAJOR version bump):
```
feat!: redesign API

BREAKING CHANGE: API interface has changed. See migration guide.
```

**Examples**:
```bash
# Feature commit
git commit -m "feat: add new capability (#99)"

# Bug fix commit
git commit -m "fix: resolve parsing issue (#100)"

# Documentation commit
git commit -m "docs: add release guide"

# Breaking change
git commit -m "feat!: redesign plugin system

BREAKING CHANGE: Plugin registration API has changed.
Plugins must now implement the new PluginProtocol interface.
See docs/template/migration.md for upgrade instructions."
```

In a squash merge only the PR title is the commit subject, so a `!` on the subject of one of the
PR's commits does not mark the release as breaking. A `BREAKING CHANGE:` footer in a commit body
does: it stays at the start of a line in the squash body and `cz bump` reads it (see
[CONTRIBUTING](../../.github/CONTRIBUTING.md#breaking-changes)).

## Environment Configuration

### Using direnv (Recommended)

This project supports `direnv` for automatic environment management:

```bash
# Install direnv
uv run doit install_direnv

# Hook into your shell (one-time)
echo 'eval "$(direnv hook bash)"' >> ~/.bashrc
source ~/.bashrc

# Allow direnv in this directory
direnv allow
```

Once configured, direnv automatically:
- Activates the virtual environment
- Sets cache directories (RUFF_CACHE_DIR, MYPY_CACHE_DIR, etc.); uv keeps its shared default cache
- Loads project-specific environment variables
- Creates tmp/ directory structure

### Manual Environment Setup

Without direnv:

```bash
# Activate virtual environment
source .venv/bin/activate

# Set cache directories (optional but recommended)
# uv keeps its default cache, shared by every checkout; see "uv cache" below
export RUFF_CACHE_DIR="$(pwd)/tmp/.ruff_cache"
export MYPY_CACHE_DIR="$(pwd)/tmp/.mypy_cache"
export COVERAGE_FILE="$(pwd)/tmp/.coverage"

# Create tmp directory
mkdir -p tmp
```

### Cache Management

The ruff, mypy and coverage caches are stored in `tmp/` to keep the project root clean:

```
tmp/
├── .ruff_cache/       # ruff linter cache
├── .mypy_cache/       # mypy type checker cache
├── .coverage          # coverage data
└── htmlcov/           # coverage HTML reports
```

The `tmp/` directory is gitignored and can be safely deleted:

```bash
# Clean all caches
rm -rf tmp/
doit code_cleanup  # Also removes build artifacts
```

#### uv cache

The uv cache is not in `tmp/`. uv uses its default, `$XDG_CACHE_HOME/uv` or `~/.cache/uv`, so every
checkout, worktree and project on the machine shares one cache through hard links. `doit code_cleanup`
does not touch it.

- A `UV_CACHE_DIR` you set is honoured. It must be an absolute path on the same filesystem as the
  checkouts, or uv falls back to copying instead of hard-linking.
- Never edit files under `site-packages` in place. Installed files are hard links into the shared
  cache, so an edit changes every environment that links the same file.
- `uv cache prune` removes unused entries. `uv cache clean` empties the cache for every project;
  `uv cache clean <package>` clears one package.

See [ADR-9022](../decisions/9022-worktrees-live-in-worktrees-each-with-its-own-environment.md).

## Quick Reference

### Common Tasks

```bash
# Development
uv run doit code_format          # Format code
uv run doit code_lint            # Run linter
uv run doit code_type_check      # Run mypy
uv run doit code_test            # Run tests
uv run doit code_check           # Run all checks

# Security & Quality
uv run doit deps_audit           # Vulnerability scan
uv run doit code_security        # Security analysis
uv run doit code_spell_check     # Spell checking
uv run doit deps_licenses        # License compliance
uv run doit deps_sbom            # Generate SBOM (CycloneDX)

# Releases
uv run doit release_create --prerelease=alpha   # Open a pre-release PR (TestPyPI)
uv run doit release_create                      # Open a production release PR (PyPI)
uv run doit release_tag                  # Tag main after the release PR is merged
```

### Installation Options

```bash
# First development setup: installs the project with the `dev` and `security` extras
uv sync --all-extras --dev

# Every later sync (runs the same command)
uv run doit install_dev

# Run the program only: no development tools
uv sync
```

The development tools, `doit` included, are extras, and `uv sync` uninstalls every extra it is not
asked for. Keep the plain form for environments that only run the program.

### Pre-commit

```bash
# Install hooks
doit pre_commit_install

# Run manually on all files
doit pre_commit_run

# Run one failing hook on its own, then fix what it reports
uv run pre-commit run <hook-id> --all-files
```

## Troubleshooting

### Release Fails: "Not on main branch"

**Problem**: `doit release_create` requires main branch

**Solution**:
```bash
git checkout main
git pull
uv run doit release_create
```

### Release Fails: "Uncommitted changes"

**Problem**: Working directory has uncommitted changes

**Solution**:
```bash
git status
git add .
git commit -m "feat: finalize changes before release"
uv run doit release_create
```

### Governance Validation Fails

**Problem**: Merge commit format doesn't match required pattern

**Solution**: Use `doit pr_merge` which automatically formats the commit message:
```bash
# Merge the PR with proper format
doit pr_merge --pr=102
```

If you need to fix an existing merge commit, use interactive rebase (advanced):
```bash
git rebase -i HEAD~1
# Change 'pick' to 'reword', then edit the message to:
# feat: add new feature (merges PR #102, addresses #99)
```

### Security Task Fails: "pip-audit not installed"

**Problem**: The security tools are the `security` extra, and it is not installed

**Solution**:
```bash
uv run doit install_dev
uv run doit deps_audit
```

### Spell Check Finds False Positives

**Problem**: Technical terms flagged as typos

**Solution**: Add to ignore list in `pyproject.toml`:
```toml
[tool.codespell]
ignore-words-list = "crate,kubernetes,terraform"
```

## See Also

- [Coding Standards](coding-standards.md) - Code style guidelines
- [CI/CD Testing](ci-cd-testing.md) - Continuous integration setup

---

[Back to Documentation Index](../TABLE_OF_CONTENTS.md)

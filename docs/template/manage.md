---
title: Template Management
description: Unified interface for creating projects, checking updates, and syncing
audience:
  - users
tags:
  - template
  - tooling
---

# Template Management

The `manage.py` script provides a unified interface for all template operations. It auto-detects your project context and recommends appropriate actions.

## Quick Start

```bash
# Interactive mode (recommended)
python tools/pyproject_template/manage.py

# Or use quick commands
python tools/pyproject_template/manage.py create     # Create new project
python tools/pyproject_template/manage.py check      # Check for updates, grouped by who changed each file
python tools/pyproject_template/manage.py check --no-three-way  # The plain two-way report
python tools/pyproject_template/manage.py sync       # Mark as synced
```

## Menu Options

### [1] Create new project from template

Creates a new GitHub repository from the template:

1. Creates the repository on GitHub
2. Configures repository settings
3. Clones locally and configures placeholders
4. Sets up development environment (dependencies, pre-commit hooks)
5. Creates the Actions event policy the dependabot workflows need
6. Removes the template management suite, keeping the template sync state
   (`.config/pyproject_template/settings.toml`) in the same commit
7. Applies the branch rules, after the last push to `main`

If configuration fails, the run stops there and prints the commands to finish by hand.

**When to use:** You're starting a brand new project and don't have a repository yet.

### [2] Configure project

Re-runs the configuration script to update placeholders:

- Project name, package name, PyPI name
- Author information
- GitHub user/repo
- Description

Re-running it on an already configured project keeps your `CHANGELOG.md`; only the template's own changelog is reset. The `git init` next step is omitted when the directory is already a git repository.

**When to use:** You cloned the template manually and need to configure it, or you want to update project metadata.

### [3] Check for template updates

Compares your project against the latest template:

1. Downloads the latest template
2. Shows the files that differ, grouped by who changed them (see below); `--no-three-way` gives the plain list
3. Provides diff commands for reviewing changes
4. Shows GitHub compare URL for commit history
5. Warns — before the drift report — if your local `template-sync` skill copy (`.agents/` or
   `.claude/`) is older than the template just downloaded, naming the upstream `SKILL.md` URL to
   re-read before triaging. It only warns; it never writes those files.

**When to use:** You want to see what improvements have been made to the template since you last synced.

**Important:** This does NOT automatically apply changes. You must manually review and apply changes you want.

#### Three-way report (the default)

`check` also downloads the template at the commit your project was last synced to
(the one in `settings.toml`) and compares three versions: that old template, the template being
checked, and your project. It groups each file by who changed it:

| Group | Meaning |
| :-- | :-- |
| Changed in the template only | Safe to take: your file still equals the old template |
| Changed in both | Needs a merge; the report prints `diff` and `git merge-file -p` commands |
| Added in the template | A file you do not have |
| Removed or renamed in the template | The admin decides; nothing is deleted |
| Changed in your project only | Counted, nothing to do; `--show-project-changes` lists them |

It only reports, makes no GitHub API call and runs nothing it downloaded. Without a usable
recorded commit, or when the old archive cannot be downloaded, it prints the reason and shows the
plain report. `--no-three-way` selects the plain report on purpose, and `--three-way` states the
default. The old tree is kept at
`tmp/extracted/compare/old/` and is removed with the rest of `tmp/extracted` by the next check.

Before comparing, both trees are configured with your project's values and given the cleanup edits
your project went through (`cleanup --setup` or `--all`), so a placeholder your project replaced is
not a difference. The values come from `.config/pyproject_template/configured.toml` (see
[Configured Values File](#configured-values-file)), and each one it lacks is inferred from your
files: `pyproject.toml`, `mkdocs.yml`, `.github/SECURITY.md` and the git remote. A value that
cannot be found keeps the template's placeholder and the check names it. The raw download that
you review stays unchanged; the configured trees are `tmp/extracted/compare/old/` and
`compare/new/`. `docs/TABLE_OF_CONTENTS.md` and `.config/pyproject_template/` are never
reported, and a path your cleanup deleted is silent when your project lacks it.

**Limits:** `pyproject.toml` counts as equal when only the order of string lists and trailing
`.0` parts of versions differ, which is what `pyproject-fmt` changes. The new-project wizard also
runs ruff over the project, which can rewrite a few Python files, and those stay listed as
changed in your project. A ref older than
the recorded commit reports the changes backwards; the header names both commits. See
[ADR-9035](../decisions/9035-the-recorded-template-commit-is-the-base-of-a-three-way-sync-check.md).

#### Excluding upstream files from drift checks

Downstream projects often diverge from the template in deliberate ways — a
FastAPI example app for a tool that isn't a service, a Click `test_cli.py`
when the project uses Typer, and so on. Without a way to silence those, every
`check` run re-flags them and buries real upstream changes.

Add a hand-managed file at `.config/pyproject_template/sync-exclude.toml`
listing upstream-relative glob patterns:

```toml
exclude = [
    "examples/api/**",
    "src/package_name/core.py",
    "tests/test_cli.py",
]
```

- Patterns are matched against upstream-relative paths via `fnmatch.fnmatch`,
  so `*` matches any characters (including `/`) and `**` is a recursive
  wildcard for subtrees.
- Matched files are removed from the actionable drift list. `check` prints a
  trailing line like `Skipped per project policy: 15 files
  (see .config/pyproject_template/sync-exclude.toml)` so the suppression stays
  visible without crowding the signal.
- Pass `--show-excluded` to list every excluded path:
  ```bash
  python tools/pyproject_template/manage.py check --show-excluded
  ```
- The hardcoded skip set (build artifacts: `.git`, `__pycache__`, `.venv`,
  `uv.lock`, etc.) takes precedence and is not user-configurable. A file that
  matches the hardcoded set never appears in either list.
- This file is **separate** from `settings.toml` on purpose: `settings.toml`
  is rewritten by `manage.py sync`, which would clobber any user-managed
  excludes. Only `cleanup` adds missing entries to `sync-exclude.toml`. `--all` records
  `docs/template/*`, `tools/pyproject_template/*`, `tools/doit/template_clean.py`,
  `bootstrap.py` and `README.template.md`; `--setup` records the four exact paths it deletes
  (`bootstrap.py`, `tools/pyproject_template/setup_repo.py`, `docs/template/new-project.md`,
  `docs/template/migration.md`). Both keep every other line, comment and entry, and never add
  a duplicate. For a file the project has, the drift check ignores only the suite glob
  `tools/pyproject_template/*` and the exact entry `tools/pyproject_template/setup_repo.py`, so a
  stale install from `bootstrap.py --sync` is still reported; the entries for `bootstrap.py`,
  `docs/template/new-project.md` and `docs/template/migration.md` keep meaning "skip this file".
- Three shipped tests also read it: `tests/test_markdown_links.py`,
  `tests/test_documented_paths.py` and `tests/test_instruction_pointers.py` skip a link or
  documented-path target that matches a pattern here, so adopting a shared skill or ADR that
  names an excluded upstream file does not fail `doit code_check` (ADR-9026). They discover markdown
  through `git ls-files` rather than walking the filesystem, so a git-ignored file is never read
  in the first place.

### [4] Update repository settings

Applies the files committed in your project to GitHub:

- Repository settings and security features (`.github/repo-settings.toml`)
- Branch protection rulesets (the same file)
- Labels (`.github/labels.yml`)
- The Actions event policy (derived from the dependabot workflows)
- GitHub Pages and CodeQL default setup (the same file)
- The approval policy for workflows from fork pull requests (the same file)

Nothing is read from the live template repository (ADR-9020, ADR-9034). It fails before sending
anything when `uv`, `.github/repo-settings.toml` or `.github/labels.yml` is missing. It does not
change the repository description. `--dry-run` runs the same steps and prints each request
instead of sending it.

CodeQL code scanning is configured via the committed workflow file
`.github/workflows/codeql.yml` rather than an API call, so it replicates
automatically when the template generator copies workflow files into a new
repository. No explicit "update repository settings" step is required to
enable it.

**When to use:** You want to re-apply GitHub settings. Every value comes from the settings and labels files in your project.

### [5] Mark as synced to latest template

After reviewing and applying template changes, marks your project as synced:

1. Updates `.config/pyproject_template/settings.toml` with the reviewed commit
2. Cleans up the downloaded template directory
3. Prints the workflow for committing that settings file

It does **not** touch git. Committing `settings.toml` is yours, through the same
Issue → Branch → PR flow as any other change. Earlier versions staged, committed and pushed it for
you, skipping the pre-commit hooks — including the one that blocks commits to `main`, which is
exactly the branch a sync starts from (#808).

**When to use:** After running "Check for template updates" and applying the changes you want.

### [6] Clean up template files

Removes template-specific files that are no longer needed after project setup:

**Setup only mode:** Removes files only needed for initial setup:

- `bootstrap.py` - Remote setup script
- `tools/pyproject_template/setup_repo.py` - Repository creation
- `docs/template/new-project.md` - New project instructions
- `docs/template/migration.md` - Migration guide

This keeps the template update checking capability intact. It also records those four paths in
`sync-exclude.toml`, removes only their two nav lines from `mkdocs.yml` and regenerates
`docs/TABLE_OF_CONTENTS.md`.

**All mode:** Removes all template files:

- All setup files (above)
- `tools/pyproject_template/` directory (entire)
- `docs/template/` directory (entire)

`.config/pyproject_template/` stays: it holds your `settings.toml` (the sync point),
`agents.local.toml` and `sync-exclude.toml`. All mode records the paths it removed in
`sync-exclude.toml` (see [Excluding upstream files from drift checks](#excluding-upstream-files-from-drift-checks)).

⚠️ **Warning:** After removing all template files, you won't be able to check for template updates.

**When to use:** After setting up your project, to clean up files you no longer need.

You can also use the doit task:

```bash
doit template_clean              # Interactive mode
doit template_clean --setup      # Remove setup files only
doit template_clean --all        # Remove all template files
doit template_clean --dry-run    # Preview what would be deleted
```

## Workflow: Staying Up to Date

The recommended workflow for keeping your project in sync with template improvements:

### 1. Check for updates

```bash
python tools/pyproject_template/manage.py
# Select [3] Check for template updates
```

This downloads the latest template and shows what's different. The template files are kept at `tmp/extracted/pyproject-template-<commit-sha>/` for review — the archive root is named for the resolved commit (ADR-9020), so locate it by glob rather than by a fixed name.

### 2. Review changes

Use the provided diff commands to compare files:

```bash
TEMPLATE_DIR=$(ls -d tmp/extracted/pyproject-template-*/ | head -1)
diff .github/workflows/ci.yml "$TEMPLATE_DIR/.github/workflows/ci.yml"
```

Or view the commit history on GitHub using the provided compare URL.

### 3. Apply changes you want

Manually copy or merge changes from the template into your project. Be selective - not all template changes may apply to your project.

### 4. Mark as synced

```bash
python tools/pyproject_template/manage.py
# Select [5] Mark as synced to latest template
```

This updates your sync state and cleans up the template directory.

### 5. Commit the sync state

Follow the Issue → Branch → PR workflow:

```bash
# Create an issue
doit issue_create --type=chore --title='chore: sync template state'

# Create branch and commit
git checkout -b chore/<issue#>-sync-template-state
git add .config/pyproject_template/settings.toml
git commit -m 'chore: sync template state'
git push -u origin HEAD

# Create PR
doit pr_create --title='chore: sync template state'
```

## Settings File

The template sync state is stored in `.config/pyproject_template/settings.toml`:

```toml
[template]
commit = "7dc4dba86601ebb2a63fb9b60138af2da1d8d4be"
commit_date = "2025-01-15"
```

This tracks which template commit your project was last synced with.

### Configured Values File

`configure` writes `.config/pyproject_template/configured.toml` the first time it configures a
project (a later run replaces nothing, so it does not rewrite the file):

```toml
project_name = "My Tool"
gnome_connection_manager = "my_tool"
pypi_name = "my-tool"
description = "..."
author_name = "..."
author_email = "..."
maintainer_email = "..."
github_user = "..."
github_repo = "..."
```

`check` uses it to configure the template the way your project was configured. Commit
it, and edit it by hand if you rename the project. It is a file of its own so that `settings.toml`
is never rewritten. A missing, unreadable or partly filled file is not an error: each missing
value is inferred from your files. Cleanup keeps the file.

## CLI Options

```bash
# Quick actions
python tools/pyproject_template/manage.py create     # Create new project
python tools/pyproject_template/manage.py configure  # Re-run configuration
python tools/pyproject_template/manage.py check      # Check for updates
python tools/pyproject_template/manage.py repo       # Update repo settings
python tools/pyproject_template/manage.py sync       # Mark as synced

# Flags
python tools/pyproject_template/manage.py --dry-run  # Preview without changes
python tools/pyproject_template/manage.py --yes      # Non-interactive mode
```

## Project Detection

The script auto-detects your project context:

| Context | Recommended Action |
|---------|-------------------|
| No git repository | Create new project |
| Has git but unconfigured | Configure project |
| Template downloaded, not synced | Mark as synced |
| Template outdated | Check for updates |
| Up to date | No action needed |

## Troubleshooting

### "No reviewed template found"

Run "Check for template updates" first to download and review the template before marking as synced.

If the message says the extract came from a moving ref, an earlier check could not pin the template
to a commit — usually the unauthenticated GitHub API limit. Set `GITHUB_TOKEN` (for example
`GITHUB_TOKEN=$(gh auth token)`) and run the check again.

### "Could not resolve 'main' to a commit"

The check could not pin the template ref to a commit SHA, most often because the GitHub API
rate-limited an unauthenticated request. It stops before touching `tmp/extracted/`, so an earlier
reviewed template is still there for "Mark as synced". The check uses `GITHUB_TOKEN`, or
`gh auth token` when that is unset; log in with `gh auth login` or set the variable, then re-run it.

### Settings file not committed

Branch protection prevents direct commits to main. Follow the Issue → Branch → PR workflow shown after marking as synced.

### Package name validation fails

Python package names must be PEP 8 compliant: lowercase letters, numbers, and underscores only. The script will suggest a valid name.

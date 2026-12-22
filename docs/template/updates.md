---
title: Keeping Up to Date
description: Stay in sync with improvements to the pyproject-template
audience:
  - users
tags:
  - template
  - updates
---

# Keeping Up to Date

Stay in sync with improvements to the pyproject-template.

> **Tip:** The easiest way to check for updates is through the [Template Manager](manage.md):
> ```bash
> python tools/pyproject_template/manage.py
> ```
> Select option **[3] Check for template updates** to compare your project against the latest template, then **[5] Mark as synced** after applying changes.

> **Don't have the template management suite?** The automated
> [New Project Setup](new-project.md) removes the suite by default so your
> consumer project starts with a clean tree. Reinstall it at any time with:
> ```bash
> curl -sSL https://raw.githubusercontent.com/endavis/pyproject-template/main/bootstrap.py \
>     | python3 - --sync --yes
> ```
> This installs `tools/pyproject_template/` back into your project so you
> can use `manage.py`, `check_template_updates.py`, and the rest of the
> sync tooling described below.

## Which template version you get

`bootstrap.py` resolves the ref once, up front, and fetches every file from that single commit.
A run is therefore internally consistent: `main` moving mid-run cannot give you half of one commit
and half of another.

It prints the commit it pinned to:

```
  Pinned to commit 4ef5b9c1a2b3 (from 'main')
```

**Record that SHA.** It is the answer to "which template version is this project synced against",
and it is what makes a sync reproducible.

To pin deliberately — reviewing an update before taking it, or reproducing an earlier sync — set
`PYPROJECT_TEMPLATE_REF` to a branch, tag or full SHA:

```bash
PYPROJECT_TEMPLATE_REF=4ef5b9c... curl -sSL https://raw.githubusercontent.com/endavis/pyproject-template/main/bootstrap.py | python3 - --sync --yes
```

If `api.github.com` is unreachable or rate-limited, the run **warns and continues** against the
moving ref rather than failing. Pinning is a consistency improvement; refusing to bootstrap because
an API call failed would trade a small gain for a hard outage. Set `GITHUB_TOKEN` if you are being
rate-limited.

The drift check (`manage.py check`) does the opposite: it **stops with an error** when the ref
cannot be pinned, before anything under `tmp/extracted/` changes. An extract of a moving ref cannot
be recorded as a sync point, so continuing would only replace the reviewed extract `sync` needs. It
uses `GITHUB_TOKEN`, or `gh auth token` when that is unset; if neither is available and the
unauthenticated limit is spent, run `GITHUB_TOKEN=$(gh auth token) python tools/pyproject_template/manage.py check`.

## Update notice at session start

A project made from the template records the template commit it last synced to in
`.config/pyproject_template/settings.toml` (`[template].commit`). At the start of an AI CLI session,
`tools/hooks/ai/template-update-check.py` compares that commit to the head of the template's `main`
and prints one line when they differ:

```text
pyproject-template has updates since 1a2b3c4. Run the template-sync skill to review them.
```

- **Check:** `git ls-remote https://github.com/endavis/pyproject-template refs/heads/main` with a
  2-second timeout. It does not use the GitHub API, so it has no rate limit.
- **Cache:** only a failed check (offline, timeout) is cached, in `tmp/template-update-check.json`
  for 24 hours, so an offline machine pays the timeout once a day, not at every start. A successful
  check is never cached: it compares against the live head, so a project synced after the head
  moved gets no false notice. `doit code_cleanup` deletes the cache; the cost is one extra `ls-remote`.
- **Silent** when `settings.toml` is missing or records no commit, when the project is the template
  repo itself, when the check fails, and when opted out. The hook always exits 0.
- **Opt out:** set `PYPROJECT_TEMPLATE_UPDATE_CHECK=0` in the environment that launches the CLI.
- **Limitation:** a project synced to a commit that is not on `main` always shows as behind.
- **Hosts:** Claude Code, Codex CLI and Antigravity CLI are wired; Copilot CLI runs the Claude hook.
  Claude Code and Codex run it on new and resumed sessions and show the notice in yellow (plain when
  `NO_COLOR` is set and non-empty). Copilot CLI drops `systemMessage`, so the Claude output also
  carries an `additionalContext` line asking the model to relay the notice; Antigravity uses the same
  relay. A relayed notice is the model's wording and is not coloured. See [Command Blocking - Template Update Notice](../development/ai/command-blocking.md#template-update-notice)
  for the per-host evidence.

## Reporting a template bug upstream

A bug in a file the template shipped (`tools/doit/`, `tools/hooks/`, AI agent config, skills) is
fixed upstream, not locally, where the fix drifts and is lost on the next sync. The
`report-template-bug` skill walks an agent through it: diff the local file against the template at
the recorded commit (a difference is a local customization, so the bug is the project's own),
reproduce, check whether a newer template already fixes it, look for a duplicate, then file with:

```bash
doit issue_create --upstream --type=fix --title="fix: <subject>" --body-file=issue.md
```

- **Target:** `endavis/pyproject-template`, fixed. Refused in the template repository itself, and
  when `gh` cannot say which repository this is.
- **Validation:** the body is checked against the issue templates on the template's `main`, fetched
  with `gh api`. If the fetch fails or the YAML is malformed, nothing is filed.
- **Labels:** the upstream template's labels are passed to `gh issue create`. Whether GitHub applies
  labels set by a user without triage access on that repository is unverified.
- **Footer:** the recorded template commit, or "not recorded". The project's name appears only with
  `--include-origin`, because a project may be private.
- **Security:** content naming a vulnerability, exploit, bypass, injection and the like is refused,
  and nothing public is filed. Report it by the template's
  [security policy](https://github.com/endavis/pyproject-template/security/policy). Private
  vulnerability reporting was disabled on the template repository when this was written, so the
  policy page is the pointer, not a report form.

## When to Update

Consider checking for template updates when:

- A new template version is released
- You want new tooling or workflow improvements
- You're starting a new phase of development
- Security updates are announced

## Using check_template_updates.py

The `check_template_updates.py` script compares your project against the latest template and shows what's different.

### Basic Usage

```bash
python tools/pyproject_template/manage.py check
```

### What It Does

1. **Fetches the latest template** (or specified version)
2. **Opens CHANGELOG.md** so you can review what changed
3. **Compares files** and groups them by who changed them: the template at the commit recorded
   at your last sync, the template being checked and your project. The groups are changed in the
   template only, changed in both, added, removed or renamed, and your project only. The report
   only reads; nothing is changed. With `--no-three-way` it uses the plain categories instead:
   - **Modified**: Files that exist in both but differ
   - **Missing**: Files in template but not in your project
   - **Extra**: Files in your project but not in template
   - **Removed upstream**: Files the template deleted or renamed since your last sync that your
     project still has (reported only; nothing is deleted)
4. **Generates a diff** for each modified file
5. **Cleans up** temporary files

### CLI Options

```bash
# Compare against a specific template release instead of the latest
python tools/pyproject_template/manage.py check --template-version v2.2.0
```

`--template-version` accepts a **tag, a branch, or a commit SHA**; the default is `main`. Whatever
you give it is resolved to a commit before anything is downloaded, so a check runs against one
fixed snapshot rather than a branch that can move underneath it:

```
i Comparing against template ref: main
i Downloading from https://github.com/endavis/pyproject-template/archive/5853ced….zip...
```

That is the same identity `bootstrap.py` pins, so the SHA it prints can be passed straight to
`manage.py check --template-version <sha>` to diff against exactly what you synced. See
[ADR-9020](../decisions/9020-a-template-version-is-a-commit-sha.md).

The three-way comparison is the default: it compares the template at the commit recorded at your
last sync, the template being checked and your project (`--no-three-way` gives the plain report;
`--show-project-changes` lists the files only your project changed). Without a usable recorded
commit it prints the reason and shows the plain report. Both trees are first configured with your project's values
(`.config/pyproject_template/configured.toml`, else inferred from your files) and given the cleanup
edits your project went through, so a placeholder your project replaced is not a difference.

After `manage.py sync`, a template change you did not adopt is no longer listed: the recorded
commit moves to the one you reviewed, so that file is now "changed in your project only".
`--no-three-way` still lists it.

`--skip-changelog` and `--keep-template` are not exposed: `manage.py` already sets both, keeping the
downloaded template so you can run your own diffs and not opening an editor mid-run.

### Example Output

A real run, trimmed (the checked and recorded commits are made up). The paths in the `diff` lines
are the kept trees under `tmp/extracted/compare/`.

```
Comparing three versions: template a1b2c3d -> template f6a7b8c, and your project

Changed in the template only (1 files): safe to take
------------------------------------------------------------
  .github/workflows/ci.yml

Changed in both (2 files): needs a merge
------------------------------------------------------------
  .pre-commit-config.yaml
  dodo.py

Removed or renamed in the template (1 files)
------------------------------------------------------------
  tools/doit/old_task.py (renamed to tools/doit/new_task.py; same as the old version)

To see one file that changed on both sides:
  diff tmp/extracted/compare/old/.pre-commit-config.yaml tmp/extracted/compare/new/.pre-commit-config.yaml
  diff tmp/extracted/compare/old/.pre-commit-config.yaml .pre-commit-config.yaml
To preview the merge (writes to stdout, changes nothing):
  git merge-file -p .pre-commit-config.yaml tmp/extracted/compare/old/.pre-commit-config.yaml tmp/extracted/compare/new/.pre-commit-config.yaml

Changed in your project only: 2 files, nothing to do
```

With `--no-three-way` the report keeps its older shape: a list of modified, missing, extra and
removed-upstream files.

## Reviewing Changes

### Understanding the Categories

| Group | Meaning | Action |
|-------|---------|--------|
| **Changed in the template only** | Your file still equals the old template | Safe to take; adopt if it applies |
| **Changed in both** | You and the template changed it | Merge by hand; the report prints the `diff` and `git merge-file -p` commands |
| **Added in the template** | A file you do not have | Adopt if it applies to your project |
| **Removed or renamed in the template** | The template deleted or renamed it since your last sync | List under the plan for the repo admin to decide; never delete on your own |
| **Changed in your project only** | Nothing in the template changed | Nothing to do (`--show-project-changes` lists them) |

With `--no-three-way` the plain report uses these categories instead:

| Category | Meaning | Action |
|----------|---------|--------|
| **Modified** | File exists in both but content differs | Review diff, merge selectively |
| **Missing** | New file in template you don't have | Consider adding if useful |
| **Extra** | Your project-specific files | Keep as-is (expected) |
| **Removed upstream** | The template deleted or renamed it since your last sync | List under the plan for the repo admin to decide; never delete on your own |

### Files to Usually Update

These files typically should be kept in sync:

- `.github/workflows/*.yml` - CI/CD improvements
- `.pre-commit-config.yaml` - New hooks or version bumps
- `dodo.py` - New tasks or improvements
- `tools/pyproject_template/*.py` - Template tooling

### Breaking and behaviour changes

Before adopting drift, read **[Consumer Notes](consumer-notes.md)** — changes that arrive through
the sync path and need action. It currently carries a breaking change to `install_tools`
(`sha256` is now mandatory for non-GitHub hosts), a hook re-install that must be run once, and the
behaviour changes a project will notice without explanation.

### Files to Review Carefully

These may have project-specific customizations:

- `pyproject.toml` - Your dependencies differ
- `mkdocs.yml` - Your navigation differs
- `README.md` - Your content differs
- `.github/CONTRIBUTING.md` - May have project-specific rules
- `.github/repo-settings.toml` - Holds your repository's own settings values and branch rules; merge by
  hand or list it in `sync-exclude.toml`; see
  [Consumer Notes](consumer-notes.md#managepy-repo-and-the-wizard-apply-the-committed-settings-file)
- `tools/doit/install_tools.py` - Adopting this requires `sha256=` for any non-GitHub
  download; see [Consumer Notes](consumer-notes.md#install_tools-requires-sha256-for-untrusted-hosts)

### Files to Usually Skip

These are project-specific:

- `src/your_package/*` - Your code
- `tests/*` - Your tests
- `docs/*.md` - Your documentation content
- `CHANGELOG.md` - Your release history

## Merging Updates

### Manual Merge Process

1. **Run the comparison**:
   ```bash
   python tools/pyproject_template/manage.py check
   ```
   The downloaded template is kept under `tmp/` so you can diff against it.

2. **Review the CHANGELOG** to understand what changed and why

3. **For each modified file**, decide:
   - **Accept template version**: Copy from `tmp/pyproject-template-*/`
   - **Keep your version**: No action needed
   - **Merge selectively**: Manually combine changes

4. **For missing files**, decide:
   - **Add the file**: Copy from template
   - **Skip**: Not needed for your project

5. **Test your changes**:
   ```bash
   doit code_check
   ```

6. **Commit the updates**:
   ```bash
   git add -A
   git commit -m "chore: update from pyproject-template vX.Y.Z"
   ```

### Using Git Diff Tools

For complex merges, use your preferred diff tool:

```bash
# Compare specific file
diff -u your_file.py tmp/pyproject-template-*/your_file.py

# Use visual diff tool
code --diff your_file.py tmp/pyproject-template-*/your_file.py
```

## AI Agent Workflow

Every supported agent ships a `template-sync` command that drives this whole page:

| Agent | Invocation |
| :--- | :--- |
| Claude Code | `/template-sync [ref]` |
| GitHub Copilot CLI | `/template-sync` |
| Codex CLI | `$template-sync` |
| Antigravity CLI | describe the task; the skill activates on its description |

It opens a tracking issue, refreshes the management suite, runs the drift check, asks you about
the judgment calls it cannot settle from the repo, and posts its triage as a **plan comment on the
issue for you to approve before it changes anything**. Only after approval does it apply, run
`doit code_check`, and mark the sync point. See
[Slash Commands and Workflows](../development/ai/slash-commands.md#template-sync-ref).

The command follows the **[AI Sync Checklist](ai-sync-checklist.md)**, which remains the
authoritative step-by-step reference — read it when a step is ambiguous, or when driving a sync by
hand.

## Best Practices

1. **Update regularly** - Small, frequent updates are easier than large ones

2. **Read the CHANGELOG** - Understand what changed before merging

3. **Test after updating** - Always run `doit code_check` after merging changes

4. **Commit updates separately** - Keep template updates in their own commits

5. **Document deviations** - If you intentionally differ from template, note why

## Troubleshooting

### Script Can't Fetch Template

If you're behind a proxy or have network issues:

```bash
# Download template manually
wget https://github.com/endavis/pyproject-template/archive/refs/heads/main.zip
unzip main.zip -d tmp/

# Compare manually
diff -r your_project/ tmp/pyproject-template-main/
```

### Too Many Differences

If your project has diverged significantly:

1. Focus on critical files first (CI, pre-commit)
2. Skip content files (docs, README)
3. Consider a fresh migration if heavily outdated

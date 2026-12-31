---
title: AI Agent Sync Checklist
description: Step-by-step checklist for AI agents synchronizing downstream projects with pyproject-template
audience:
  - ai-agents
tags:
  - template
  - sync
  - ai
---

# AI Agent Checklist: Synchronize with pyproject-template

This checklist guides an AI agent through synchronizing a downstream project with the latest pyproject-template. It uses the official `manage.py` tooling documented in [Template Manager](manage.md), [Keeping Up to Date](updates.md), and [Tools Reference](tools-reference.md).

> **There is a command for this.** Every supported agent ships `template-sync`, which drives this
> checklist end to end — `/template-sync` in Claude Code and Copilot CLI, `$template-sync` in Codex,
> description-activated in Antigravity. It asks you about the calls it cannot settle from the repo
> and posts its triage as a plan comment on the tracking issue for you to approve **before** it
> changes anything. See
> [Slash Commands and Workflows](../development/ai/slash-commands.md#template-sync-ref).
> This page remains the authoritative procedure; read it when a step is ambiguous or you are
> driving a sync by hand.

**Prerequisites:**

- Downstream project already uses pyproject-template structure (doit tasks, CI workflows, pre-commit, etc.)
- Template repo: `endavis/pyproject-template`

---

## Pre-Flight

- [ ] Check this checklist and skill against the upstream copy:
  ```bash
  curl -sSL https://raw.githubusercontent.com/endavis/pyproject-template/main/.agents/skills/template-sync/SKILL.md \
    -o tmp/agents/<agent>/template-sync-upstream-SKILL.md
  diff tmp/agents/<agent>/template-sync-upstream-SKILL.md .agents/skills/template-sync/SKILL.md
  ```
  If they differ, follow the fetched version for this sync instead of this checklist's copy. The
  local skill copy is adopted later through the normal drift triage (Phase 2 onward), not by
  overwriting it here — `manage.py check` only warns about it and never writes it.
- [ ] Verify on `main` branch and clean working tree (`git status`)
- [ ] Run `doit code_check` to confirm current state passes
- [ ] Resolve the target ref (default `main`; a tag, branch or SHA also works) to a full commit
      SHA. The short SHA is its first 7 characters:
  ```bash
  gh api repos/endavis/pyproject-template/commits/<ref> --jq .sha
  ```
- [ ] Create a GitHub Issue for the sync work, naming the commit in the title:
  ```bash
  doit issue_create --type=chore --title="chore: synchronize with pyproject-template <short-sha>" \
    --body="## Description\nSynchronize project with pyproject-template <ref> (<full-sha>)."
  ```
- [ ] Create branch linked to the issue (e.g., `chore/<issue#>-sync-pyproject-template`)
- [ ] Read [Consumer Notes](consumer-notes.md) — the breaking and behaviour changes that
      arrive through this sync. Note which apply to this project before adopting any drift.

---

## Phase 1: Sync Template Management Tools (Always Run First)

Run `bootstrap --sync` at the start of **every** sync, not just the first time.
This ensures the tooling suite in `tools/pyproject_template/` matches the version of the template
you are about to adopt. Applying file diffs with a stale tooling version can produce incorrect results.

```bash
curl -sSL https://raw.githubusercontent.com/endavis/pyproject-template/main/bootstrap.py | python3 - --sync --yes
```

This will:

1. Overwrite the management suite in `tools/pyproject_template/` with the latest template version:
    - `__init__.py`, `utils.py`, `settings.py`, `check_template_updates.py`, `manage.py`, `configure.py`, `cleanup.py`
2. Detect project settings from `pyproject.toml` (first-time only creates `.config/pyproject_template/settings.toml`)
3. Verify the installation

**Version-skew caveat:** The drift checker (`check_template_updates.py`) compares your files against the
template version it was fetched with. If your local tooling is older than the template version you are
comparing against, the checker may miss or misreport differences. Always run `bootstrap --sync` before running
the drift check.

**Why the Pre-Flight step 0 above matters:** `bootstrap --sync` refreshes `tools/pyproject_template/`
but not this checklist or the `template-sync` skill copies themselves — those are downstream-owned
and only adopted through triage. Without the fetch-and-diff in Pre-Flight, a sync follows whatever
procedure the *previous* sync adopted, so a change to the sync procedure itself only takes effect one
sync late. `manage.py check` (Phase 2) backs this up: it warns, before the drift report, when either
local `SKILL.md` copy is stale, but it never writes those files.

**Template-owned tests:** The files listed in `TEMPLATE_OWNED_TEST_FILES` are excluded from the drift
report and shed by `cleanup --setup`; you do not need to adopt or maintain them. A test is
template-owned when **its target does not survive configuration** (ADR-9017) — which is broader than
"tooling tests". The list covers the management suite, and also `test_configure_paths.py`,
`test_readme_split.py` and `test_downstream_test_retention.py`, whose targets `configure.py`
consumes or destroys during setup. Everything else under `tests/` is yours to adopt, including the
`tools/doit/` and `tools/hooks/` tests, which cover code that ships to and runs in your project
(#731).

**New files you will see in this sync.** These are recent additions, all downstream-owned, so the
drift checker will offer them:

| File | Adopt? |
| :--- | :--- |
| `tests/agent_roster.py` | Yes — a helper, not a test. Required by the roster-aware tests below. |
| `tests/doc_scan.py` | Yes — a helper, not a test. Required by `test_markdown_links.py`, `test_documented_paths.py` and `test_instruction_pointers.py` below; adopt it together with them. |
| `tests/test_doc_commands_and_imports.py` | Yes, with `tests/doc_scan.py` — checks that the project's own CLI commands and package imports shown in code blocks exist. Mark a block that shows code the reader is meant to write with `<!-- doc-check: hypothetical -->` on the line before it. |
| `tests/test_cross_agent_contract.py` | Yes if you wire more than one AI agent; it derives its scope from the roster and checks nothing for agents you dropped. |
| `tests/test_instruction_pointers.py` | Yes — catches instruction files pointing at sections and commands that do not exist. |
| `tests/test_workflow_action_pinning.py` | Yes if you keep `.github/workflows/`. |
| `tests/test_hermetic_suite.py` | Yes — keeps the unit suite off real external binaries. |
| `tests/test_hypothesis_profiles.py` | Yes if you kept the Hypothesis profiles in `conftest.py`. |
| `tools/hooks/check_commit_issue_ref.py` + `tests/test_hook_commit_issue_ref.py` | Yes, together, and re-run `doit pre_commit_install` after — the hook needs the `commit-msg` type. |
| `tests/test_agents_md_allocation.py` | Yes, **then trim `RELOCATION_TARGETS`**. It names template paths including `docs/development/dependabot-automerge.md`; a project without that doc adopts a test that cannot pass. |

The last row is the general hazard: a test can be downstream-owned and still name structure your
project does not have. Read the constants at the top of a test before adopting it.

After running bootstrap:

- [ ] Review `.config/pyproject_template/settings.toml` and correct any values (first-time only)
- [ ] Decide: Track `.config/pyproject_template/` in git or add to `.gitignore` (first-time only)
- [ ] **Existing projects:** run `cleanup --setup` once to shed any template-owned tests adopted in an earlier sync
- [ ] Verify: `python tools/pyproject_template/manage.py --dry-run check`

---

## Phase 2: Run Template Update Check

Per [Template Manager](manage.md) "Workflow: Staying Up to Date":

```bash
python tools/pyproject_template/manage.py --yes check --template-version <sha>
```

Pass the full commit SHA resolved in Pre-Flight, so the check, the recorded sync point and the
issue/commit/PR titles all name the same commit even if upstream `main` moves during the sync.

This will (per [Tools Reference](tools-reference.md)):

1. Fetch the template at the given tag, branch or commit SHA (`--template-version <ref>`, ADR-9020); without the flag it fetches `main`
2. Compare the template at the recorded commit, the template at the target and the project, and group each file: **Changed in the template only** (safe to take), **Changed in both** (needs a merge), **Added in the template**, **Removed or renamed in the template** (reported only), and **Changed in your project only** (counted). Without a recorded commit it falls back to the plain report (**Modified**, **Missing**, **Extra**, **Removed upstream**); `--no-three-way` selects it
3. Keep the template at `tmp/extracted/pyproject-template-<commit-sha>/` for diff commands —
   the archive root is named for the **resolved commit** (ADR-9020), so locate it by glob rather
   than by a fixed name
4. Show GitHub compare URL for commit history since last sync
5. Save commit info to `.template_commit` for later `sync` marking

**Diff commands** (per documentation):

```bash
TEMPLATE_DIR=$(ls -d tmp/extracted/pyproject-template-*/ | head -1)
diff <file> "$TEMPLATE_DIR/<file>"
```

Review the output and proceed with Phases 3-8 to selectively apply changes.

---

## Phase 3: pyproject.toml Tool Configuration

Configuration changes often enable new doit tasks and workflows, so this phase comes first.

### 3.1 Add Missing Tool Sections

Check template's pyproject.toml for sections not present in the project:

- [ ] `[tool.vulture]` - Dead code detection configuration
- [ ] `[tool.pyright]` - LSP/type checking for AI code editors

### 3.2 Update Existing Sections

Compare each `[tool.*]` section and apply template improvements:

- [ ] `[tool.ruff]` - New rules, updated ignores
- [ ] `[tool.mypy]` - Configuration updates
- [ ] `[tool.pytest.ini_options]` - Version bumps, new options
- [ ] `[tool.coverage]` - Threshold changes, exclude patterns
- [ ] `[tool.bandit]` - New skips, exclude patterns
- [ ] `[tool.commitizen]` - Format updates

**Decision points (ask user):**

- Coverage `fail_under` threshold (project may intentionally differ)
- Cache directory locations (template uses defaults, project may customize)
- Extended ignores/excludes (project-specific suppressions should be preserved)

### 3.3 Dev Dependencies

Add any new dev dependencies required by new doit tasks:

- [ ] `vulture` (for `task_code_deadcode()`)
- [ ] `radon` (for `task_code_complexity()` and `task_code_maintainability()`)
- [ ] `pyright` (for `[tool.pyright]`)
- [ ] Any other new tools referenced by updated doit tasks

---

## Phase 4: GitHub Workflows (`.github/workflows/`)

For each workflow file flagged as **Modified** or **Missing**:

- [ ] Compare each workflow against the template version
- [ ] Apply updates (new permissions, action version bumps, new features)
- [ ] **Preserve project-specific divergences** (e.g., custom OS matrix, extra setup steps, project-specific env vars)
- [ ] Verify workflows still reference the correct package name

**Files typically synchronized:**

- `ci.yml` - Test matrix, action versions, triggers
- `breaking-change-detection.yml` - Permissions, PR comment reporting
- `release.yml` - Release automation
- `testpypi.yml` - Pre-release testing
- `pr-checks.yml` - PR validation
- `merge-gate.yml` - Merge requirements
- `mutation-start.yml` - Pull request check that the mutation run can start (with `tools/mutation_start_check.py` and its two tests); set its `paths:` to your `[tool.mutmut]` selection (a directory as `<dir>/**`)

**Check for ADRs:** If the project has ADRs documenting intentional divergences from template workflows, respect those decisions.

### 4.1 `codeql.yml`

- [ ] **Add/add conflict:** if this project already has its own `codeql.yml`, prefer the
      template's version when merging. Its `CodeQL` check-run name is what the replicated
      branch-protection ruleset's required status check expects; a differently named job
      leaves that required check permanently unsatisfied.
- [ ] **Disable CodeQL default setup, once.** If this repository ever had GitHub's own CodeQL
      **default setup** enabled (Settings → Code security → CodeQL analysis) -- which is likely
      for any repository that predates adopting `codeql.yml` -- run
      `python tools/pyproject_template/manage.py repo` after this sync lands. It checks and, if
      needed, disables default setup via the API; GitHub otherwise refuses to process SARIF from
      the advanced workflow while default setup stays enabled, and the `CodeQL` required check
      never passes. See [Consumer Notes → `manage.py repo` now disables CodeQL default
      setup](consumer-notes.md#managepy-repo-now-disables-codeql-default-setup).

---

## Phase 5: Doit Tasks (`tools/doit/`)

### 5.0 Breaking change: `install_tools` digests

- [ ] Does this project call `install_tool()` or `create_install_task()` with `url_template`
      for a **non-GitHub** host? If so, adopting `tools/doit/install_tools.py` aborts that
      install with `IntegrityError` until you pass `sha256=`.
- [ ] Take the digest from the publisher's checksums file, not from a download you have not
      verified. Per-platform digests use a dict keyed like `asset_patterns`.
- [ ] See [Consumer Notes](consumer-notes.md#install_tools-requires-sha256-for-untrusted-hosts).

### 5.1 Core Task Infrastructure

- [ ] Compare `tools/doit/__init__.py` for discovery mechanism updates
- [ ] Compare `tools/doit/base.py` for configuration changes (DOIT_CONFIG, helpers)

### 5.2 Quality Tasks

- [ ] Compare `tools/doit/quality.py` - check for new tasks:
    - `task_code_deadcode()` (uses vulture)
    - `task_code_complexity()` (uses radon cc)
    - `task_code_maintainability()` (uses radon mi)
    - Any new linting/formatting improvements

### 5.3 All Other Task Files

- [ ] Compare each of: `github.py`, `testing.py`, `security.py`, `maintenance.py`, `release.py`, `build.py`, `docs.py`, `git.py`, `install.py`, `adr.py`, `templates.py`
- [ ] Apply differences that are template improvements (not project-specific)
- [ ] Skip `template_clean.py` unless cleanup capability is desired

---

## Phase 6: AGENTS.md Updates

- [ ] Compare AGENTS.md between project and template
- [ ] Add new sections from template (e.g., Pre-Action Checks, Reasoning Examples)
- [ ] Update workflow commands and examples to match latest template patterns
- [ ] **Preserve all project-specific sections** (architecture, CLI, patterns, etc.)

---

## Phase 7: Pre-commit & Other Config

- [ ] After adopting `.pre-commit-config.yaml`, run `doit pre_commit_install` **again** —
      the config declares `commit-msg` among its hook types. An earlier
      install leaves it absent, and conventional-commit enforcement silently does not run.
      Verify with `ls .git/hooks/`.

- [ ] Compare `.pre-commit-config.yaml` - hook versions, new hooks
- [ ] Compare `.github/CONTRIBUTING.md` for updated processes
- [ ] Compare `.github/pull_request_template.md` for new checklist items
- [ ] Compare `.github/ISSUE_TEMPLATE/*.yml` for template updates
- [ ] Compare `.github/python-versions.json` for version support changes

---

## Phase 8: AI Hooks

AI coding assistants (Claude Code, Copilot, Codex, Antigravity) use hooks to block dangerous commands. See [AI Command Blocking](../development/ai/command-blocking.md) for details.

### 8.1 Hook Scripts

- [ ] Compare `tools/hooks/ai/block-dangerous-commands.py` and the `tools/hooks/ai/command_hook/` parts it loads for new blocked patterns
- [ ] Compare the `tools/hooks/ai/block-dangerous-commands.sh` launcher that every host starts
- [ ] Compare `tests/test_hook_dangerous_command_matrix.py` for new block/allow cases
- [ ] Run `doit code_test` to verify hooks work

### 8.2 AI Agent Configuration

- [ ] Compare `.claude/settings.json` for Claude Code hook configuration
- [ ] Compare `.codex/config.toml` for Codex CLI approval policies
- [ ] Compare `.codex/rules/*.rules` for Codex CLI exec-policy allow rules — a separate mechanism
      from `.codex/config.toml`'s hooks/approval policy; see
      [Command Blocking — Codex CLI](../development/ai/command-blocking.md#codex-cli)
- [ ] **Check the subagent model alias.** `.claude/settings.json` sets
      `CLAUDE_CODE_SUBAGENT_MODEL` to the alias `sonnet`, which follows the current
      Sonnet, so it does not go stale (#696, #1559). `tests/template/test_model_pins.py`
      fails if it becomes a full model ID or a non-alias; run `doit code_test` after
      syncing. Update `CURRENT_MODEL_IDS` there when the model family moves on.

**Note:** If these configuration files don't exist in the downstream project, copy them from the template to enable AI safety hooks.

---

## Phase 9: Validation

- [ ] Run `doit code_check` - all checks must pass
- [ ] Run `doit code_test` - all tests must pass
- [ ] Run `doit pre_commit_run` - all hooks must pass
- [ ] Run `doit code_lint` - no new linting issues
- [ ] Run `doit code_type_check` - no new type errors
- [ ] If new quality tasks added: run them and verify output is reasonable

---

## Phase 10: Mark as Synced

Per [Template Manager](manage.md) step [5]:

```bash
python tools/pyproject_template/manage.py --yes sync
```

This:

1. Reads the reviewed commit from `.template_commit` in the extracted template directory (saved
   during Phase 2). The commit recorded is the one that was **actually reviewed** — with
   `--template-version` that is the pinned ref, not the tip of `main` (#805)
2. Updates `.config/pyproject_template/settings.toml` with the template commit SHA and date
3. Cleans up the `tmp/extracted/` directory
4. Future runs of `manage.py check` will compare from this sync point

It does not commit or push. The changed `settings.toml` goes into this sync's own commit in Phase
11, along with everything else adopted — it is not a separate change and does not need its own PR
(#808).

---

## Phase 11: Commit & PR

- [ ] Stage all changes
- [ ] Commit with conventional format:
  ```
  chore: synchronize with pyproject-template <short-sha>

  Syncs the following template improvements:
  - endavis/pyproject-template#<PR1> (description)
  - endavis/pyproject-template#<PR2> (description)
  - <additional changes summary>
  ```
- [ ] Create PR, with the same title as the commit (the 7-character `<short-sha>` from Pre-Flight):
      `doit pr_create --title="chore: synchronize with pyproject-template <short-sha>" --body-file=<body>`
- [ ] PR body should reference the issue and list all synced template PRs

---

## Future Updates

Once `tools/pyproject_template/manage.py` is installed and sync state is tracked, future updates follow this simplified workflow:

1. **Check:** `python tools/pyproject_template/manage.py --yes check`
2. **Review:** Take the files changed in the template only, merge those changed in both, adopt added files that apply; list removed or renamed files for the repo admin. A change skipped at sync is not listed again afterwards
3. **Apply:** Manually merge relevant changes
4. **Validate:** `doit code_check`
5. **Mark synced:** `python tools/pyproject_template/manage.py --yes sync`
6. **Commit:** Follow issue → branch → PR workflow

---

## Key Principles

- **Selective merging:** Not all template changes apply to every project - review diffs carefully
- **Preserve divergences:** Projects may intentionally differ from template (document with ADRs)
- **Replace placeholders:** Any `__PACKAGE_NAME__` references in copied template content must be replaced with the actual package name
- **Validate before commit:** Always run `doit code_check` before staging - mandatory per project workflow
- **One PR per sync:** Keep all template synchronization changes in a single PR unless scope is too large
- **manage.py is the official tool:** Use it for checking updates and marking sync state
- **Drop stopgaps:** A local change made while waiting for an upstream fix (see [Reporting a template bug upstream](updates.md#reporting-a-template-bug-upstream)) links its upstream issue. When the sync brings in the fix, remove the stopgap.
- **Read the CHANGELOG:** Review template CHANGELOG to understand why changes were made before applying

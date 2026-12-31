---
title: Doit Tasks Reference
description: Complete reference for all doit automation tasks
audience:
  - users
  - contributors
tags:
  - doit
  - automation
  - reference
---

# Doit Tasks Reference

Complete reference for all available `doit` tasks in this project template.

## Quick Reference

```bash
# List all available tasks
doit list

# Get help for a specific task
doit help <task_name>

# Run a task
doit <task_name>
```

## Naming Rule

A task name is `<target>_<action>`: the first word names what the task acts on, the rest names what it does. Tasks for one target sort together in `doit list`, and the name tells you what a task touches before you read its help. `default` is the only exception, because `DOIT_CONFIG["default_tasks"]` wires it. Old names were removed with no aliases.

The rule and its list of targets live in `tools/doit/naming.py`. `tests/template/test_doit_naming.py` fails when a discovered task breaks it. The rationale and the full old-to-new migration table are in [ADR-9033](../decisions/9033-doit-task-names-lead-with-the-target-they-act-on.md).

| Target | Acts on |
|--------|---------|
| `adr` | Architecture decision records |
| `agent` | AI agent skills, commands and delegation context |
| `benchmark` | Performance benchmarks |
| `ci` | CI run data |
| `code` | Source code: tests, linting, formatting, analysis, commits |
| `deps` | Dependencies: updates, audits, licenses, SBOM, the environment check |
| `docs` | The documentation site |
| `install` | Installing the project and dev tools |
| `issue` | GitHub issues |
| `package` | The built distribution |
| `pr` | Pull requests |
| `pre_commit` | Pre-commit hooks |
| `pyproject` | `pyproject.toml` |
| `release` | Releases, versions and the changelog |
| `repo` | The GitHub repository: labels, Actions policy, environments, publishing setup |
| `shell` | Shell completions |
| `template` | Template cleanup |
| `worktree` | Git worktrees |

### Project naming targets

A downstream project adds its own targets, such as `web` for `web_build`, in its own `pyproject.toml` instead of editing `tools/doit/naming.py` (#1375):

```toml
[tool.pyproject-template.doit-naming]
extra-targets = ["web"]
```

Each target is lowercase words joined by `_`. Extra targets add to the template targets and cannot remove any. A target the template already has is accepted. A missing file, table or key changes nothing. A malformed setting makes `tests/template/test_doit_naming.py` fail with a message naming the file and the key.

## Task Categories

| Target | Tasks | Description |
|--------|-------|-------------|
| `adr` | `adr_create` | Create an ADR |
| `agent` | `agent_cmd`, `agent_context`, `agent_skills_sync` | Agent commands, delegation context and skills |
| `benchmark` | `benchmark_run`, `benchmark_save`, `benchmark_compare` | Performance benchmarks |
| `ci` | `ci_timings` | CI run timings |
| `code` | `code_test`, `code_coverage`, `code_mutate`, `code_format`, `code_format_check`, `code_lint`, `code_type_check`, `code_spell_check`, `code_check`, `code_complexity`, `code_maintainability`, `code_deadcode`, `code_security`, `code_commit`, `code_cleanup` | Testing, quality, analysis, security scan, commit and cleanup |
| `deps` | `deps_check`, `deps_update`, `deps_audit`, `deps_licenses`, `deps_sbom` | Dependency environment, updates, audit, licenses and SBOM |
| `docs` | `docs_serve`, `docs_build`, `docs_deploy`, `docs_toc` | Documentation management |
| `install` | `install_project`, `install_dev`, `install_direnv`, `install_gh`, `install_jq` | Project and dev tool installation |
| `issue` | `issue_create` | Create an issue |
| `package` | `package_build`, `package_publish`, `package_wheel_check` | Build, publish and verify the distribution |
| `pr` | `pr_create`, `pr_merge` | Create and merge pull requests |
| `pre_commit` | `pre_commit_install`, `pre_commit_run` | Pre-commit hooks |
| `pyproject` | `pyproject_format` | Format `pyproject.toml` |
| `release` | `release_create`, `release_tag`, `release_bump`, `release_changelog` | Version, changelog and release management |
| `repo` | `repo_labels_sync`, `repo_actions_policy`, `repo_settings_check`, `repo_settings_sync`, `repo_env_create`, `repo_env_list`, `repo_publish_setup` | Repository settings and environments |
| `shell` | `shell_completions`, `shell_completions_install` | Shell completions |
| `template` | `template_clean` | Template cleanup |
| `worktree` | `worktree_create` | Create a git worktree |
| (exception) | `default` | Runs when no task is named |

---

## Testing Tasks

### `code_test`

Run pytest with parallel execution for faster test runs.

```bash
doit code_test
```

**What it does:**
- Depends on `deps_check` first, which warns (without failing) if `uv.lock` has drifted (#1033)
- Runs `pytest -n <N> -q -rfE --tb=short` for parallel test execution with terse failure output: short tracebacks and a failure summary, no line per passing test (#1075)
- `<N>` is the number of CPUs this process may use (`usable_cpu_count()` in `tools/doit/testing.py`), not `-n auto`: when psutil is installed, xdist's `auto` counts the host's physical cores, which in a CPU-limited container exceeds the CPUs the run may use (#1343)
- When other pytest-xdist runs by the same user are live, `<N>` is `usable CPUs // (live xdist runs + 1)`, at least 1 (#1344). Runs are counted from live processes: `/proc` on Linux, `ps` on macOS; Windows and any failure count 0. Two runs that start in the same second can both see none. See [ADR-9032](../decisions/9032-doit-test-divides-xdist-workers-among-the-users-live-test-runs.md)
- Set `PYTEST_XDIST_AUTO_NUM_WORKERS=<k>` to bound the workers (a non-empty value switches the task to `-n auto`, which honors it); `implement-issues` sets it for each agent. On a machine with many sessions, set `PYTEST_XDIST_AUTO_NUM_WORKERS=<k>` in the shell profile or `.envrc.local`

**Equivalent command:**
```bash
uv run pytest -n <N> -q -rfE --tb=short
```
For per-test output, run pytest directly: `uv run pytest -n auto -v`.

### `code_coverage`

Run tests with coverage reporting.

```bash
doit code_coverage
```

**What it does:**
- Runs pytest with coverage tracking (parallel execution disabled for accuracy)
- Generates terminal, HTML, and XML coverage reports
- Reports are saved to `tmp/` directory

**Equivalent command:**
```bash
uv run pytest --cov=src --cov-report=term-missing --cov-report=html:tmp/htmlcov --cov-report=xml:tmp/coverage.xml -v
```

**Output locations:**
- Terminal: Shows coverage summary with missing lines
- HTML: `tmp/htmlcov/index.html`
- XML: `tmp/coverage.xml`

### `code_mutate`

Run mutation testing with mutmut.

```bash
doit code_mutate
```

**What it does:**
- Introduces small changes (mutations) to source code
- Runs the tests that exercise `src/` against each mutation (see [Which Tests Run](ci-cd-testing.md#which-tests-run))
- Records which mutations were killed (detected) vs survived (missed)
- Lists the mutations the tests did not kill

**Output:** Results are stored in the `mutants/` cache directory. Re-run `uv run mutmut results` at any time to re-display the text summary.

**When to use:**
- To evaluate how effective your test suite is at detecting bugs
- To identify areas where tests could be strengthened
- Informational only -- no enforced threshold

See [Mutation Testing](ci-cd-testing.md#mutation-testing) for details on interpreting results.

---

## Benchmarking Tasks

### `benchmark_run`

Run performance benchmarks.

```bash
doit benchmark_run
```

**What it does:**
- Runs pytest on `tests/benchmarks/` with `--benchmark-enable --benchmark-only`
- Benchmarks are disabled by default during normal test runs

**Equivalent command:**
```bash
uv run pytest tests/benchmarks/ --benchmark-enable --benchmark-only -v
```

### `benchmark_save`

Run benchmarks and save results as a baseline.

```bash
doit benchmark_save
```

**What it does:**
- Runs benchmarks and saves results to `tmp/benchmarks/`
- Each run saves a new numbered baseline (`0001_baseline`, `0002_baseline`, ...); `benchmark_compare`
  compares against the latest one

**Equivalent command:**
```bash
uv run pytest tests/benchmarks/ --benchmark-enable --benchmark-only --benchmark-save=baseline --benchmark-storage=tmp/benchmarks -v
```

### `benchmark_compare`

Run benchmarks and compare against the latest saved baseline.

```bash
doit benchmark_compare
```

**What it does:**
- Runs benchmarks and compares results against the most recent baseline saved by `benchmark_save`
- Shows performance regressions or improvements
- With no saved baseline, pytest-benchmark warns `Can't compare` and the run still passes

**Equivalent command:**
```bash
uv run pytest tests/benchmarks/ --benchmark-enable --benchmark-only --benchmark-compare --benchmark-storage=tmp/benchmarks -v
```

---

## Code Quality Tasks

### `code_format`

Format code with ruff.

```bash
doit code_format
```

**What it does:**
- Runs `ruff format` to format Python code
- Runs `ruff check --fix` to auto-fix linting issues

**Equivalent command:**
```bash
uv run ruff format src/ tests/ tools/ bootstrap.py examples/
uv run ruff check --fix src/ tests/ tools/ bootstrap.py examples/
```
`bootstrap.py` and `examples/` are appended only when present at the repo root — see
`optional_root_files` / `optional_root_dirs` in `tools/doit/base.py`.

### `code_format_check`

Check code formatting without making changes.

```bash
doit code_format_check
```

**What it does:**
- Checks if code is properly formatted (CI mode)
- Returns non-zero exit code if formatting is needed

**Equivalent command:**
```bash
uv run ruff format --check src/ tests/ tools/ bootstrap.py examples/
```
`bootstrap.py` and `examples/` are appended only when present at the repo root.

### `code_lint`

Run ruff linting checks.

```bash
doit code_lint
```

**What it does:**
- Runs ruff linter on source and test code
- Reports violations without auto-fixing, one line per violation (`--output-format=concise`, #1075)

**Equivalent command:**
```bash
uv run ruff check --output-format=concise src/ tests/ tools/ bootstrap.py examples/
```
`bootstrap.py` and `examples/` are appended only when present at the repo root.

### `code_type_check`

Run mypy type checking.

```bash
doit code_type_check
```

**What it does:**
- Runs mypy on `src/` directory
- Uses configuration from `pyproject.toml`

**Equivalent command:**
```bash
uv run mypy src/
```

### `code_check`

Run all quality checks in sequence.

```bash
doit code_check
```

**What it does:**
- Warns, without failing, if the environment has drifted from `uv.lock` (#1033)
- Runs format check, lint, type check, security, spelling, a wheel smoke test, a strict docs build, and tests
- Stops on first failure

**Task dependencies:**
- `deps_check`
- `code_format_check`
- `code_lint`
- `code_type_check`
- `code_deadcode`
- `code_security` (if available)
- `deps_audit`
- `code_spell_check`
- `package_wheel_check`
- `docs_build`
- `code_test`

### `deps_check`

Warn, without failing, when the installed environment has drifted from `uv.lock`.

```bash
doit deps_check
```

**What it does:**
- Runs `uv sync --all-extras --dev --check`
- If it exits non-zero, prints `environment does not match uv.lock — run: doit install_dev` and returns — it never
  fails the task and never runs `uv sync` itself

**Why it exists (#1033):** it replaces the `uv-sync-on-pull`/`uv-sync-on-checkout` pre-commit hooks,
which auto-ran `uv sync --all-extras --dev` on `git pull`/`git checkout`, before anyone had
reviewed the branch. `code_check` and `code_test` both depend on this task first, so the reminder runs only
when a developer runs `doit` themselves, on a branch they have already decided to trust.

**Equivalent command:**
```bash
uv sync --all-extras --dev --check
```

### `code_spell_check`

Check spelling in code and documentation.

```bash
doit code_spell_check
```

**What it does:**
- Runs codespell on all text files
- Uses configuration from `pyproject.toml` `[tool.codespell]`

**Configuration example:**
```toml
[tool.codespell]
skip = ".git,*.lock,tmp,htmlcov"
ignore-words-list = "crate"
```

### `pyproject_format`

Format `pyproject.toml` with pyproject-fmt.

```bash
doit pyproject_format
```

**What it does:**
- Formats and validates pyproject.toml structure
- Sorts dependencies alphabetically
- Standardizes formatting

---

## Code Analysis Tasks

### `code_complexity`

Analyze cyclomatic complexity with radon.

```bash
doit code_complexity
```

**What it does:**
- Analyzes all Python files for cyclomatic complexity
- Reports functions/methods with complexity grades (A-F)
- Grade A (1-5) is best, F (41+) indicates highly complex code

**Interpretation:**

| Grade | CC Score | Risk Level |
|-------|----------|------------|
| A | 1-5 | Low - simple, easy to test |
| B | 6-10 | Low - slightly complex |
| C | 11-20 | Moderate - more difficult to test |
| D | 21-30 | High - difficult to test |
| E | 31-40 | Very high - untestable |
| F | 41+ | Extremely high - error-prone |

**Target:** Keep all functions at grade B or better (CC ≤ 10).

**Equivalent command:**
```bash
uv run radon cc src/ -a -s
```

### `code_maintainability`

Analyze maintainability index with radon.

```bash
doit code_maintainability
```

**What it does:**
- Calculates maintainability index for all modules
- Higher scores indicate more maintainable code

**Interpretation:**

| Grade | MI Score | Meaning |
|-------|----------|---------|
| A | 20-100 | Highly maintainable |
| B | 10-19 | Moderately maintainable |
| C | 0-9 | Difficult to maintain |

**Target:** Keep all modules at grade A (MI ≥ 20).

**Equivalent command:**
```bash
uv run radon mi src/ -s
```

### `code_deadcode`

Detect unused code with vulture.

```bash
doit code_deadcode
```

**What it does:**
- Scans for unused functions, variables, imports, and classes
- Uses configuration from `pyproject.toml` `[tool.vulture]`
- Reports findings with confidence scores

**Configuration example:**
```toml
[tool.vulture]
min_confidence = 80
paths = ["src", "tests"]
ignore_names = ["test_*"]
ignore_decorators = ["@pytest.fixture"]
```

**Handling false positives:**
- Add to `ignore_names` in pyproject.toml
- Add to `ignore_decorators` for framework-specific patterns
- Use a whitelist file for complex cases

See [Coding Standards - Dead Code Detection](coding-standards.md#dead-code-detection) for details.

---

## Security Tasks

### `code_security`

Run static security analysis with bandit.

```bash
doit code_security
```

**What it does:**
- Scans Python code for security vulnerabilities
- Uses configuration from `pyproject.toml` `[tool.bandit]`
- Excludes tests, tmp, and .venv directories
- Prints one line per finding (`-q -f custom --msg-template ...`, #1075)

**Requires:** the `security` extra, which `doit install_dev` installs

### `deps_audit`

Run dependency vulnerability audit with pip-audit.

```bash
doit deps_audit
```

**What it does:**
- Scans all dependencies for known CVE vulnerabilities
- Reports any security advisories

**Requires:** the `security` extra, which `doit install_dev` installs

### `deps_licenses`

Check licenses of all dependencies.

```bash
doit deps_licenses
```

**What it does:**
- Lists all dependency licenses for compliance review
- Outputs in markdown table format

**Requires:** the `security` extra, which `doit install_dev` installs

### `deps_sbom`

Generate a Software Bill of Materials (SBOM) in CycloneDX format.

```bash
doit deps_sbom
```

**What it does:**
- Generates SBOM files from the project's dependency tree
- Produces both JSON and XML formats

**Output locations:**
- `tmp/sbom.json` -- CycloneDX JSON format
- `tmp/sbom.xml` -- CycloneDX XML format

**Requires:** the `security` extra, which `doit install_dev` installs

**When to use:**
- For regulatory compliance (e.g., US Executive Order 14028)
- For security auditing and vulnerability scanning
- Before releases (SBOMs are also auto-generated in CI release workflows)

See [SBOM Generation](release-and-automation.md#sbom-generation) for details on usage and CI integration.

---

## Documentation Tasks

### `docs_serve`

Serve documentation locally with live reload.

```bash
doit docs_serve
```

**What it does:**
- Starts MkDocs development server
- Watches for file changes and auto-reloads
- Available at http://127.0.0.1:8000

**Equivalent command:**
```bash
uv run mkdocs serve
```

### `docs_build`

Build static documentation site.

```bash
doit docs_build
```

**What it does:**
- Builds documentation to `site/` directory
- Ready for deployment

**Equivalent command:**
```bash
uv run mkdocs build
```

### `docs_deploy`

Deploy documentation to GitHub Pages.

```bash
doit docs_deploy
```

**What it does:**
- Builds documentation
- Pushes to `gh-pages` branch
- Requires GitHub Pages enabled in repository settings

**Equivalent command:**
```bash
uv run mkdocs gh-deploy
```

### `docs_toc`

Generate documentation table of contents.

```bash
doit docs_toc
```

**What it does:**
- Runs `tools/generate_doc_toc.py`
- Generates `docs/TABLE_OF_CONTENTS.md` from frontmatter
- Automatically runs as a pre-commit hook when docs change

---

## Dependency Tasks

### `install_project`

Install package with dependencies.

```bash
doit install_project
```

**What it does:**
- Syncs dependencies from lock file
- Installs package in editable mode
- Uninstalls the `dev` and `security` extras, `doit` included. Use it where you only run the
  program; to develop, use `install_dev`.

**Equivalent command:**
```bash
uv sync
```

### `install_dev`

Install package with development dependencies.

```bash
doit install_dev
```

**What it does:**
- Syncs all dependencies, including the `dev` and `security` extras
- Installs package in editable mode

**Equivalent command:**
```bash
uv sync --all-extras --dev
```

On a fresh clone `doit` is not installed yet, so the first sync is the equivalent command. The task
does not install the pre-commit hooks; run `doit pre_commit_install` for those.

> **Note:** `src/__PACKAGE_NAME__/_version.py` is a build-time artifact written
> by `hatch-vcs`. It is gitignored and untracked — `hatch-vcs` regenerates
> it on every build, but git treats it as untracked rather than a modified
> tracked file, so it does not appear in `git status`.

### `deps_update`

Update dependencies and verify with tests.

```bash
doit deps_update
```

**What it does:**
1. Updates all dependencies to latest compatible versions
2. Regenerates lock file
3. Runs test suite to verify nothing broke

**When to use:**
- Periodically to get security updates
- Before releases to ensure latest dependencies work
- After adding new dependencies

**Equivalent commands:**
```bash
uv lock --upgrade
uv sync --all-extras --dev
uv run pytest
```

---

## GitHub Workflow Tasks

### `issue_create`

Create a GitHub issue from a template.

```bash
# Interactive mode (opens $EDITOR)
doit issue_create --type=feat

# Non-interactive mode (for scripts/AI)
doit issue_create --type=feat --title="feat: add feature" --body="## Problem\n..."
doit issue_create --type=fix --title="fix: fix bug" --body-file=issue.md

# Print the body skeleton for a type, to fill in and pass as --body-file
doit issue_create --type=feat --print-template
```

**Issue types:**
- `feat` - New feature request
- `fix` - Bug report
- `refactor` - Code refactoring
- `docs` - Documentation improvement
- `chore` - Maintenance task

The title must be `<type>: <subject>` or `<type>(<scope>): <subject>`, where `<type>` is the
`--type` value; otherwise the task exits 1 before opening the editor or calling `gh`. The same
check applies to `--upstream`. The old names `--type=feature` and `--type=bug` are rejected with a
message naming the replacement (`feat`, `fix`).

**Options:**
- `--type` (required): Issue type
- `--title`: Issue title (non-interactive)
- `--body`: Issue body content (non-interactive)
- `--body-file`: File containing issue body (non-interactive)
- `--upstream`: File the issue on the template repository (`endavis/pyproject-template`) instead of
  this one, for a bug in template-shipped tooling in a project made from it. The body is validated
  against the upstream issue templates fetched from its `main` (a failed fetch stops with nothing
  filed), and the upstream template's labels are passed to `gh issue create -R`; whether GitHub
  applies them for a user without triage access is unverified. A footer records the recorded
  template commit (`[template].commit`) or "not recorded". Refused in the template repository itself,
  when the repository cannot be identified, and for content naming a security term (vulnerability,
  exploit, bypass, injection, ...): a security finding is never filed publicly, so draft it locally
  and follow the template's security policy. Without `--upstream` the command is unchanged.
  See [Reporting a template bug upstream](../template/updates.md#reporting-a-template-bug-upstream).
- `--include-origin`: With `--upstream`, add this repository's `owner/repo` to the footer. Off by
  default because a project may be private.
- `--print-template`: Print the type's body skeleton (its sections, without editor instructions) to
  stdout and exit; nothing is filed. With `--upstream` it prints the template repository's
  skeleton. A section left as comments only counts as empty, so an unfilled required section
  fails validation.

### `pr_create`

Create a pull request from a template.

```bash
# Interactive mode (opens $EDITOR)
doit pr_create

# Non-interactive mode
doit pr_create --title="feat: add feature" --body="## Description\n..."
doit pr_create --title="fix: bug fix" --body-file=pr.md

# Create draft PR
doit pr_create --draft

# Open against the unmerged branch this work builds on
doit pr_create --base=feat/42-add-parser

# Print the raw PR template, to fill in and pass as --body-file
doit pr_create --print-template
```

**Features:**
- Auto-detects issue number from branch name (e.g., `feat/42-add-feature`)
- Pre-fills template with branch information
- Validates required fields

**Options:**
- `--title`: PR title (non-interactive)
- `--body`: PR body content (non-interactive)
- `--body-file`: File containing PR body (non-interactive)
- `--draft`: Create as draft PR
- `--print-template`: Print the raw PR template to stdout and exit, before any git or GitHub call.
- `--base`: Open the PR against this branch instead of `main`, for work that builds on an unmerged
  branch. The up-to-date check then compares with `origin/<branch>`. After that branch merges,
  the PR must be rebased onto `main` and retargeted before `doit pr_merge` accepts it. The steps
  are in CONTRIBUTING.md, Development Workflow, step 4.
- `--no-push`: Skip the automatic push of a branch that has no upstream. The
  task pushes by default; with this flag it aborts instead.
- `--no-update-check`: Skip the check that aborts when the branch is behind
  `origin/main` (or `origin/<branch>` with `--base`). Use only when you know the branch is
  deliberately behind.

### `pr_merge`

Merge a pull request with properly formatted commit message.

```bash
# Merge PR for current branch
doit pr_merge

# Merge specific PR
doit pr_merge --pr=123

# Merge and automatically close linked issues
doit pr_merge --auto-close
```

**What it does:**
1. Finds PR associated with current branch (or uses `--pr`)
2. Stops, before merging or closing anything, if the PR is not open, targets a branch other than
   the repository's default branch, or has a title that is not in conventional commit format
3. Merges with conventional commit format: `<type>: <subject> (merges PR #XX, addresses #YY)`, passing `--match-head-commit` with the PR head it read, so a commit pushed after that read is not merged unreviewed; if the head moved, it stops, asks you to look at the new commits and run `doit pr_merge` again, and closes and deletes nothing
4. If `--auto-close` is set, closes each linked issue with a `Addressed in PR #XX` comment; otherwise prints the `gh issue close` commands as a reminder.
5. If a linked worktree has the PR's branch checked out, deletes the branch itself and removes the
   worktree (see below)
6. If it was run from the PR's base branch, fast-forwards that branch with
   `git pull --ff-only origin <base>`. Run from the PR's branch instead,
   `gh pr merge --delete-branch` switches to the base and pulls it. A pull that cannot fast-forward
   is reported, not fatal: the PR has already merged

The task does not check approvals or CI itself. GitHub refuses the merge when branch protection
requires them and they are not met.

**A PR that targets another branch:** GitHub merges a PR into its base branch. A PR opened against
another feature branch would squash into that branch, and `--auto-close` would close issues whose
work never reached `main`. The task names the base and stops. Merge the PR it builds on, rebase this
branch onto `main`, then retarget it with `gh pr edit <number> --base main`.

**Stacked PRs:** PRs in a GitHub native stack are not supported. GitHub merges them only through its
asynchronous merge API, so `gh pr merge` fails on them. The task recognizes that error and says so.
Unstack them with `gh stack unstack` (gh-stack extension), then merge them bottom first.

**A PR whose branch is in a worktree:** `gh pr merge --delete-branch` checks out `main` in the
checkout that has the PR's branch, then deletes the branch. In a linked worktree git refuses that
checkout while `main` is checked out anywhere else, and from any other checkout git refuses to
delete the branch. So when a linked worktree has the branch, the task merges without
`--delete-branch`. Once GitHub reports the PR as merged, it:

- deletes the branch on GitHub, unless the repository already deletes head branches on merge
- removes the worktree, if it is under `worktrees/`. It is kept, with the files listed, when it has
  modified or untracked files, which git refuses to remove, or an ignored file that cannot be
  rebuilt, such as `.envrc.local`, which git would delete without asking. `.venv/`, caches and
  build output are rebuilt, so they do not count. An ignored directory such as `tmp/agents/` is
  judged by the files in it, so one holding only `__pycache__` does not count either;
  it is also kept, with the mount points listed, when anything is mounted at or below it, in a
  rebuildable directory too: `git worktree remove` deletes the files inside a mount before it
  fails, on the remote machine for a network mount. Unmount first
- deletes the local branch if it still points at the commit the PR merged. A squash merge needs
  `git branch -D`, which would otherwise drop a commit that was never pushed
- removes the directories under `worktrees/` that the worktree leaves empty
- fast-forwards `main` in the main checkout, when that is where the task runs from

Run it from the main checkout, and pass `--pr`: without it, the task merges the PR for the main
checkout's own branch.

```bash
uv run doit pr_merge --pr=123 --auto-close
```

Run from inside the worktree, the task merges but cannot remove the directory it runs in, so it
prints the commands that do. A worktree outside `worktrees/`, such as one Claude Code made in
`.claude/worktrees/`, is left in place with its branch.

### Project rebuildable names

A project can name more ignored files that a run rebuilds, such as an app home under `tmp/`, so they
do not keep the worktree. List them in the **main checkout's** `pyproject.toml`; the worktree's copy
is not read:

```toml
[tool.pyproject-template.worktree]
rebuildable = ["app_home", "*_data"]
```

- Names match like the built-in ones: `fnmatch` on the last part of each path. They add to the
  built-ins and cannot remove any. The mount check is unchanged.
- A name is rejected when it is not a non-empty string, contains `/` or `\`, is `.` or `..`, or
  matches `tmp`, `agents`, `checkpoints` or `.envrc.local`. So `tmp`, `*`, `t*` and `.envrc*` are
  refused: deleting what they match would lose local env files or notes.
- A malformed setting (bad TOML, a non-table, a non-list, a rejected name) keeps the worktree. The
  task prints the error and the commands that remove it by hand.
- No file, table or key leaves the built-in names alone.

See [ADR-9031](../decisions/9031-a-project-adds-rebuildable-names-for-worktree-removal-in-pyprojecttoml.md) for why the setting lives under `[tool.pyproject-template]`.

**Options:**
- `--pr`: PR number to merge (defaults to PR for current branch)
- `--delete-branch` / `--keep-branch`: Delete the source branch after merge (the default), or keep
  it. Keeping it also keeps the branch's worktree and local branch, and the task says so. It does
  not stop GitHub: repository setup copies the template's "Automatically delete head branches"
  setting (`delete_branch_on_merge`, on in the template; see [New Project](../template/new-project.md)),
  which deletes the remote branch on merge whatever this option says. Turn that setting off to
  keep it.
- `--auto-close`: Close linked issues (parsed from the PR body; the form is described in [Linking Issues in PRs](release-and-automation.md#linking-issues-in-prs)) after a successful merge (default: `false`)

### `adr_create`

Create an Architecture Decision Record.

```bash
# Interactive mode (project-level 0XXX ADR)
doit adr_create

# Non-interactive mode
doit adr_create --title="Use Redis for caching" --body="## Status\nAccepted\n..."
doit adr_create --title="Use Redis" --body-file=adr.md

# Template-meta ADR (9XXX series) — decisions about the template itself
doit adr_create --title="Use some tool" --template
doit adr_create --title="Use some tool" --template --body-file=adr.md
```

**What it does:**
- Creates a new ADR in `docs/decisions/`
- Auto-numbers based on existing ADRs in the chosen series
- Uses ADR template format
- Starts the ADR with the template's frontmatter, with the title and date filled in. A body
  that starts with its own frontmatter keeps it, and `doit adr_create` sets its title. If the
  description is still the template's placeholder, it says so; write one sentence that says
  what was decided, because `docs/TABLE_OF_CONTENTS.md` lists it next to the title
- Replaces a body's first `# ADR-...` heading with the numbered one, including an `# ADR-NNNN:`
  placeholder
- Adds the ADR to the `## Index` table in `docs/decisions/README.md` (the series table for
  `--template` or the project one) and to the `- Decisions:` list under `nav:` in `mkdocs.yml`,
  in numeric order, in every input mode. Nav entries inside a nested group such as
  `Template Decisions` count, and the entry goes beside the nearest ADR of its own series, never
  right after a group header. Both edits are idempotent and keep comments. When a file
  is missing or restructured so an entry cannot be placed safely, it leaves the file as it is and
  prints a reminder naming the file. The nav label is `ADR-NNNN <title>`; shorten it by hand if you like

**Series:**
- Default (project-level, 0XXX): decisions specific to this project. Numbering starts at `0001`.
- `--template` (template-meta, 9XXX): decisions about the template's tooling, workflows, or conventions. Numbering starts at `9001`.

Both series share `docs/decisions/`; the numeric prefix distinguishes them. Template ADRs are inherited by downstream projects spawned from the template; project ADRs are not.

**Options:**
- `--title`: ADR title (non-interactive)
- `--body`: ADR body content (non-interactive)
- `--body-file`: File containing ADR body (non-interactive)
- `--template`: Create a template-meta ADR (9XXX series) instead of a project-level ADR

See [ADR Documentation](../decisions/README.md) for more information.

---

### `repo_labels_sync`

Reconcile GitHub labels with `.github/labels.yml` (idempotent).

```bash
# Preview changes without touching GitHub
doit repo_labels_sync --dry-run

# Create missing labels and update drift (no deletion)
doit repo_labels_sync

# Also delete labels present on GitHub but absent from the file
doit repo_labels_sync --prune

# Use a different labels file
doit repo_labels_sync --file=.github/labels.custom.yml
```

**What it does:**
- Reads `.github/labels.yml` (flat list of `{name, color, description}` entries).
- Fetches current labels from GitHub via `gh label list`.
- Creates, updates, or (with `--prune`) deletes labels to match the file.
- Color comparison is case-insensitive; running twice is a no-op.

**Options:**
- `--dry-run`: Print planned changes, make no API calls.
- `--prune`: Also delete labels on GitHub that are missing from the file (off by default).
- `--file=<path>`: Path to the labels file (default `.github/labels.yml`).

See [GitHub Repository Settings → Labels](github-repository-settings.md#labels) for the canonical label list and the file schema.

---

### `repo_actions_policy`

Create or update the repository Actions event policy the two dependabot workflows need (idempotent).

```bash
# Preview the planned create/update, no write call
doit repo_actions_policy --dry-run

# Create the policy, or update it when it differs
doit repo_actions_policy
```

**What it does:**
- Reads the `on:` block of `.github/workflows/dependabot-automerge.yml` and `.github/workflows/dependabot-blocked-label.yml` and builds the policy body, with `allowed_events` as the union of their events.
- Lists the repository's policies (`gh api repos/{owner}/{repo}/actions/policies`) and looks for the one named in the body.
- Creates it when missing, updates it when `enforcement`, the workflow paths or the allowed events differ, and makes no write call when it matches. Running twice is a no-op.
- The update call (`PUT .../actions/policies/<id>`) is unverified; only the GET, POST and DELETE calls were checked against GitHub.

**Token:** it needs a token that can administer the repository's Actions settings. A classic PAT got HTTP 403 "Resource not accessible by personal access token". On an HTTP 403 or 404 the task prints a hint and exits 1.

**Options:**
- `--dry-run`: Print the planned action, make no write call.

See [Dependabot Auto-merge → Required Actions event policy](dependabot-automerge.md#required-actions-event-policy).

---

### `repo_settings_check`

Compare the live repository with `.github/repo-settings.toml`. It changes nothing.

```bash
doit repo_settings_check
doit repo_settings_check --file=custom/repo-settings.toml
```

**What it does:**
- Reads and validates the settings file, then compares each value it names with the repository: the general settings, security features, code scanning, Pages source, fork pull request approval policy and rulesets. It also compares `.github/labels.yml` with the labels on GitHub and the derived Actions event policy with the live one.
- Prints each value that differs or is unknown, then a count of each state. Labels that exist only on GitHub are listed as information, not as differences.
- A value GitHub does not return, or an HTTP 403 or 404 on a side endpoint, is unknown and not a difference. Keys the file leaves out are not compared.
- Exits 0 when nothing differs, and 1 when a value differs, the file is missing or invalid, or a call fails. A missing file is named in the message.

**Options:**
- `--file=<path>`: Path to the settings file (default `.github/repo-settings.toml`).

See [GitHub Repository Settings → The settings file](github-repository-settings.md#the-settings-file).

---

### `repo_settings_sync`

Apply `.github/repo-settings.toml` to the repository. Needs a token with repository Administration.

```bash
doit repo_settings_sync --dry-run
doit repo_settings_sync
doit repo_settings_sync --file=custom/repo-settings.toml
```

**What it does:**
- Reads and validates the settings file, then sends in this order, rulesets last: `PATCH` of the general settings; the security settings (`PATCH` for secret scanning and push protection, `PUT` or `DELETE` on `vulnerability-alerts` for Dependabot alerts, `PUT` or `DELETE` on `automated-security-fixes`); CodeQL default setup off, only when it is configured; the Pages site, only when none exists and its branch does; `PUT` of the fork pull request approval policy; the rulesets.
- Matches an existing ruleset by name, then by the same target with the default branch in its conditions, and keeps that ruleset's own name.
- A key the file leaves out is not sent. `visibility`, `private`, `name`, `description` and `homepage` are never sent. `allow_forking` is sent only for an organization.
- Runs every step after a failed one. HTTP 403, 404 and 422 on the security settings and the fork pull request approval policy, a missing Pages branch and a 403 from CodeQL warn and do not fail.
- Exits 0 when no required step failed, and 1 when one did or the file is missing or invalid.

**Options:**
- `--dry-run`: Make the same reads, print each write as `would send: <METHOD> <endpoint> <json>` and send none.
- `--file=<path>`: Path to the settings file (default `.github/repo-settings.toml`).

`repo_labels_sync --dry-run` prints each `gh label` command and `repo_actions_policy --dry-run` prints its request, after the lines they already printed.

See [GitHub Repository Settings → Applying the file](github-repository-settings.md#applying-the-file).

---

### `agent_context`

Fetch GitHub data a delegated agent needs and write it to files it reads instead of calling `gh`
itself.

A delegated agent (another CLI invoked non-interactively, as `/multi-*` and the Codex bridge skills
do) does not have a trusted, un-sandboxed `gh` in every host. The **host** — the CLI the user is
driving, which does — runs this task before delegating, and the delegated prompt reads the files it
writes instead of shelling out to `gh` itself.

```bash
# Issue context: issue.json + comments.json
doit agent_context --kind=issue --n=985 --out=tmp/agents/claude/multi-plan-985

# PR context: pr.json + diff.txt
doit agent_context --kind=pr --n=42 --out=tmp/agents/claude/multi-review-42
```

**What it does:**
- `--kind=issue`: writes `issue.json` (`number`/`title`/`body`/`labels`/`assignees`) and
  `comments.json` (`{"comments": [...]}}`) from a single `gh issue view --json ...,comments` call.
- `--kind=pr`: writes `pr.json` (`number`/`title`/`body`/`baseRefName`/`headRefName`) from `gh pr
  view` and `diff.txt` from `gh pr diff`.
- A missing or inaccessible issue/PR aborts with a clear error and exit code 1 — never a silent
  empty file.

**Output location:** by convention, `--out` is `tmp/agents/<host>/<task>-<n>/` (for example
`tmp/agents/claude/multi-review-123/`), per [AGENTS.md — Temporary Files](../../AGENTS.md#temporary-files). The orchestrating
skill that creates the directory deletes it once every delegated agent has returned — this task
does not clean up after itself.

**Options:**
- `--kind` (required): `issue` or `pr`.
- `--n` (required): Issue or PR number.
- `--out` (required): Output directory, created if missing.

### `ci_timings`

Print how long each job and step of a CI run took, optionally against a baseline run and per test.
Used by the `ci-triage` skill to measure a slowdown instead of guessing.

```bash
doit ci_timings --run=45602796691
doit ci_timings --run=45602796691 --compare=45600000000
doit ci_timings --run=45602796691 --compare=45600000000 --tests
```

**What it does:**
- Reads the jobs of `--run` from the GitHub API (`gh api`, one page of 100 jobs, with a warning when
  the run has more) and prints each job and step with its duration. A step with no timestamps
  shows `-`.
- `--compare=<id>` adds the baseline run's durations and a signed delta, largest increase first.
- `--tests` (requires `--compare`) downloads the `junit-*` artifacts of both runs with
  `gh run download` into a temporary directory under `tmp/` (removed afterwards) and lists the 25
  tests whose duration changed most, per artifact.
- Run IDs must be digits only. A missing or unauthenticated `gh`, a failed `gh` call, or a run
  without `junit-*` artifacts (kept 14 days, uploaded since #1329) exits 1 with a message.

### `agent_cmd`

Resolve a cross-agent role to a subagent, an inline run, or a ready CLI command, from the
per-user config. See [Agent Roles and Models](ai/agent-roles.md).

```bash
doit agent_cmd --role=code --host=claude
doit agent_cmd --role=review --host=claude --cli=codex
doit agent_cmd --check
```

**What it does:**
- `--role` is one of `plan`, `plan_review`, `code`, `review`, `adversarial_review`; `--host` is
  the CLI the caller runs in (`claude`, `codex`, `copilot`, `agy` or `antigravity`).
- Reads `$XDG_CONFIG_HOME/pyproject-template/agents.toml` (else
  `~/.config/pyproject-template/agents.toml`) and the gitignored
  `.config/pyproject_template/agents.local.toml`, local over user.
- Prints one JSON line last on stdout: `{"mode": "subagent"}` (optionally with `model`, and on Codex `effort`),
  `{"mode": "inline"}`, or `{"mode": "cli", "cli": "...", "command": "..."}`. With no config the
  command is today's invocation.
- `--cli` fixes the target CLI; the role's model and effort apply only when its configured CLI
  matches.
- `--check` validates each configured model against `agy models`, `codex debug models` and
  `copilot help config`, and exits 1 on any error. It needs no `--role` or `--host`.
- Config errors and bad arguments go to stderr with exit code 1.

**Options:**
- `--role`: the role to resolve (see above). Required unless `--check`.
- `--host`: the CLI the caller runs in. Required unless `--check`.
- `--cli`: fix the target CLI.
- `--check`: validate the configured models.

See [Cross-Agent Delegation Matrix](ai/cross-agent-delegation.md) for the skills that call this
task before delegating, and `docs/decisions/` for the ADR that introduced it.

---

### `repo_env_create`

Create a GitHub environment by name (idempotent).

```bash
doit repo_env_create --name=pypi
doit repo_env_create --name=testpypi
```

**What it does:**
- Determines the current repository's `owner/repo` slug via `gh repo view`.
- Checks whether the environment already exists; if so, prints a `skipped` message and returns.
- Otherwise, creates the environment with no protection rules via `gh api -X PUT repos/<owner>/<repo>/environments/<name>`.

**Options:**
- `--name`: Environment name (required; the task aborts with a red error and exit 1 if empty).

**Requirements:**
- `gh` installed and authenticated with repo-admin permissions on the target repository.

See [GitHub Environments & Trusted Publishing](release-and-automation.md#github-environments-trusted-publishing) for the common use case (bootstrapping `testpypi` and `pypi` for OIDC publishing).

---

### `repo_env_list`

List GitHub environments for the current repository.

```bash
doit repo_env_list
```

**What it does:**
- Resolves the current `owner/repo` slug via `gh repo view`.
- Fetches environment names via `gh api repos/<owner>/<repo>/environments --jq .environments[].name`.
- Prints a bulleted list (alphabetical), or `No environments in <owner>/<repo>` when empty.

**Requirements:**
- `gh` installed and authenticated.

See [GitHub Environments & Trusted Publishing](release-and-automation.md#github-environments-trusted-publishing) for context on which environments should exist for a release-ready repository.

---

### `repo_publish_setup`

Bootstrap GitHub environments for PyPI/TestPyPI trusted publishing.

```bash
doit repo_publish_setup
```

**What it does:**
1. Resolves the `owner/repo` slug.
2. Creates (idempotently) the `testpypi` and `pypi` environments used by the release workflows for OIDC authentication.
3. Prints follow-up instructions for registering three trusted publishers — one per `(workflow, environment)` pair the template uses: `testpypi.yml` × `testpypi`, `release.yml` × `testpypi`, and `release.yml` × `pypi`. Registration is done on TestPyPI (`https://test.pypi.org/manage/account/publishing/`) and PyPI (`https://pypi.org/manage/account/publishing/`); both must be completed manually through the PyPI web UI.

**Requirements:**
- `gh` installed and authenticated with repo-admin permissions.

See [GitHub Environments & Trusted Publishing](release-and-automation.md#github-environments-trusted-publishing) for the rationale and the list of form fields to fill in during PyPI registration.

---

## Release Tasks

Releases follow a single PR-based flow: `doit release_create` opens a release PR,
and `doit release_tag` tags `main` once the PR is merged.

### `release_create`

Open a release PR with the version bump and changelog updates.

```bash
# Auto-detect the next version from conventional commits
doit release_create

# Force a specific increment
doit release_create --increment=major   # 1.0.0 → 2.0.0
doit release_create --increment=minor
doit release_create --increment=patch

# Cut a pre-release PR (TestPyPI)
doit release_create --prerelease=alpha  # 1.0.0 → 1.0.1a0
doit release_create --prerelease=beta
doit release_create --prerelease=rc

# Force a pre-release of a specific bump type (see issue #475)
doit release_create --prerelease=alpha --increment=minor  # 1.0.0 → 1.1.0a0
```

**What it does:**
1. Verifies you're on `main`
2. Validates `--prerelease` (must be empty, `alpha`, `beta`, or `rc`), `--issue` (must be empty or a number) and `--increment` (must be empty, `MAJOR`, `MINOR` or `PATCH`, in any case)
3. Checks for uncommitted changes
4. Pulls latest changes, then requires local `main` to equal `origin/main` (#1457)
5. Runs governance validations (commit subjects, issue links)
6. Runs all quality checks (`doit code_check`)
7. Asks commitizen for the next version (`cz bump --get-next`)
8. Creates a `release/vX.Y.Z` branch and updates `CHANGELOG.md`
9. Commits the changelog, pushes the branch, and opens PR `release: vX.Y.Z`

A project with a static version or a hand-written changelog gets two more
steps here — see [Release Automation — Downstream opt-ins](release-and-automation.md#downstream-opt-ins-static-version-and-hand-written-changelog).

**Options:**
- `--increment`: Force `MAJOR`, `MINOR`, or `PATCH` bump (auto-detects if empty).
- `--prerelease`: `alpha`, `beta`, or `rc`. Empty means a production release.
  Can be combined with `--increment` to force a pre-release of a specific
  bump type (see [issue #475](https://github.com/endavis/pyproject-template/issues/475)).
- `--issue`: Release issue number. Writes `Addresses #N` into the PR body, so `doit pr_merge`
  records it in the merge commit.
- `--accept-subjects`: Print commit subjects that are not conventional as a warning and
  continue, instead of failing. Merged history cannot be edited; see
  [Commit subject check](release-and-automation.md#commit-subject-check).

**Requirements:**
- Must be on `main` branch
- No uncommitted changes
- All checks must pass
- `--prerelease` additionally requires a baseline `v*` tag so commitizen
  has an anchor to bump from. Existing projects that predate the bootstrap
  auto-seed should seed one manually — see
  [Before your first pre-release](release-and-automation.md#before-your-first-pre-release).

See [Release Automation](release-and-automation.md) for the full flow.

### `release_tag`

Tag `main` after the release PR is merged, and — if `.github/workflows/release.yml`
exists — trigger the publish workflow it defines.

```bash
git checkout main
git pull
doit release_tag
```

**What it does:**
1. Verifies you're on `main`
2. Pulls latest changes
3. Finds the most recently merged `release: vX.Y.Z` PR
4. Extracts the version from the PR title (falls back to the branch name)
5. Creates the git tag `vX.Y.Z` on `main`
6. Pushes the tag. If `.github/workflows/release.yml` exists, it triggers the
   publish workflow and the printed next steps point at GitHub Actions and
   PyPI/TestPyPI. Otherwise nothing builds or publishes from the tag, and the
   task says so instead — the tag is the release (#993).

### `package_publish`

Build and publish package to PyPI.

```bash
doit package_publish
```

**What it does:**
1. Requires a clean working tree and a release tag on `HEAD` matching the project's
   `[tool.commitizen] tag_format`, empties `dist/`, then builds the package (`uv build`);
   any failure stops before publishing (#1457)
2. Publishes to PyPI (`uv publish`)

**Requirements:**
- PyPI credentials configured
- Package must build successfully

**Note:** Typically triggered by CI/CD after release tag is pushed, not run manually.

---

## Version Tasks

### `release_bump`

Bump version based on conventional commits.

```bash
doit release_bump
```

**What it does:**
- Analyzes commits since last tag
- Determines version bump (major/minor/patch) from commit types
- Updates version according to semantic versioning

**Commit type → Version bump:**
- `feat!` or `BREAKING CHANGE` → Major
- `feat` → Minor
- `fix`, `refactor`, `perf` → Patch

### `release_changelog`

Generate CHANGELOG from conventional commits.

```bash
doit release_changelog
```

**What it does:**
- Generates/updates `CHANGELOG.md` from commit history
- Groups changes by type (Features, Bug Fixes, etc.)
- Uses commitizen for generation

---

## Setup Tasks

### `pre_commit_install`

Install pre-commit hooks.

```bash
doit pre_commit_install
```

**What it does:**
- Installs every hook type declared by `default_install_hook_types` in `.pre-commit-config.yaml`:
  `pre-commit` and `commit-msg`
- Uninstalls `post-checkout` and `post-merge` if a previous run of this task installed them
  (`pre-commit uninstall -t post-checkout -t post-merge`; a no-op, exit 0, if they were never
  installed)
- Hooks run automatically on the matching git action

**Why `commit-msg` matters:** it carries conventional-commit validation and the check that a
commit's issue reference matches its branch (#741). A project that installed hooks *before* that
type was declared does not have it, and neither check runs — silently, because a hook that was
never installed cannot fail. Run this task again to pick it up, then confirm with `ls .git/hooks/`.

**Why `post-checkout`/`post-merge` are uninstalled, not fixed (#1033):** `pre-commit` reads
`.pre-commit-config.yaml` from whatever is checked out, so a hook of either type — ours, or one an
untrusted branch supplies in its own copy of the file — runs before anyone has reviewed that
branch. No change to what the hook does closes that; only not installing the type does. `doit
code_check` and `doit code_test` warn instead, without failing, when `uv.lock` has drifted from the installed
environment.

**Equivalent command:**
```bash
uv run pre-commit install   # installs the declared hook types
uv run pre-commit uninstall -t post-checkout -t post-merge   # removes the two that are not declared
```

### `pre_commit_run`

Run pre-commit on all files.

```bash
doit pre_commit_run
```

**What it does:**
- Runs all pre-commit hooks on all files
- Useful for checking entire codebase

**Equivalent command:**
```bash
uv run pre-commit run --all-files
```

### `shell_completions`

Generate shell completion scripts.

```bash
doit shell_completions
```

**What it does:**
- Generates completion scripts in `completions/` directory
- Creates `doit.bash` and `doit.zsh`

**Output:**
- `completions/doit.bash` - Bash completions
- `completions/doit.zsh` - Zsh completions

### `shell_completions_install`

Install shell completions to your shell config.

```bash
doit shell_completions_install
```

**What it does:**
1. Generates completion scripts
2. Adds source lines to `~/.bashrc` and/or `~/.zshrc`
3. Completions activate on next shell session

**After installation:**
```bash
source ~/.bashrc   # For Bash
source ~/.zshrc    # For Zsh
```

### `install_direnv`

Install direnv for automatic environment loading.

```bash
doit install_direnv
```

**What it does:**
- Installs direnv if not present
- Provides instructions for shell integration

**After installation:**
```bash
# Add to shell config (one-time)
echo 'eval "$(direnv hook bash)"' >> ~/.bashrc

# Allow direnv in project
direnv allow
```

This task uses the reusable install_tools framework — see [install_tools framework](install-tools-framework.md) for adding more tools.

### `install_jq`

Install jq, the JSON processor the Claude and agy statusline scripts depend on.

```bash
doit install_jq
```

**What it does:**
- Installs `jq` into `~/.local/bin` if not already on `PATH`
- Downloads the Linux or macOS binary directly from the `jqlang/jq` GitHub
  releases (not via brew, for cross-platform consistency with `install_gh`)
- A second run prints `[OK] jq already installed` and exits

Without `jq`, both statusline scripts print `statusline: jq not installed (run:
doit install_jq)` instead of rendering — see
[Statusline](ai/statusline.md#requirements).

This task uses the reusable install_tools framework with a per-OS `url_template`
— see [install_tools framework](install-tools-framework.md) for details.

### `code_commit`

Interactive commit with commitizen.

```bash
doit code_commit
```

**What it does:**
- Opens interactive commit prompt
- Ensures conventional commit format
- Guides through commit message creation

**Equivalent command:**
```bash
uv run cz commit
```

### `worktree_create`

Create a git worktree with its own environment, for working on a branch while the main checkout
holds other work. The `implement-issue` skill uses it to give every issue its own worktree
([ADR-9027](../decisions/9027-implement-issue-works-in-a-per-issue-worktree.md)).

```bash
doit worktree_create --branch=feat/42-add-export
```

**What it does:**
1. Checks the branch name with `git check-ref-format`
2. Fetches `origin/main` and creates `worktrees/<branch>` in the main checkout, on a new branch
   with no upstream, so `doit pr_create` pushes it
3. Runs `uv sync --all-extras --dev` inside the worktree with `VIRTUAL_ENV` unset, so the worktree
   gets its own `.venv` and the main checkout's is left alone
4. Prints how to work there, and how to merge its PR so that the worktree is removed

**Working in a worktree:**
- Run everything through `uv run` (for example `uv run doit code_check`), which uses the worktree's
  `.venv`. The shell's `VIRTUAL_ENV` and `PATH` still point at the main checkout's environment,
  so a bare `pytest` or `doit` runs from that environment instead.
- Never pass `--active` to `uv`. It installs the worktree's copy of the project into the main
  checkout's `.venv`.
- direnv users can run `direnv allow` in the worktree to switch the shell to its `.venv`.
- Merge its PR from the main checkout with `uv run doit pr_merge --pr=<number>`, which removes the
  worktree and its branch, then fast-forwards `main`. See [`pr_merge`](#pr_merge). To remove a worktree without merging, run
  `git worktree remove worktrees/<branch>` from the main checkout.

`worktrees/` is gitignored and skipped by the repository-wide test walkers, so `doit code_check` in the
main checkout does not scan the worktrees' copies. Worktrees do not go under `tmp/`, which
[`code_cleanup`](#code_cleanup) empties.

**Options:**
- `--branch`: Name of the branch to create (required). The worktree path is `worktrees/<branch>`.

---

## Maintenance Tasks

### `code_cleanup`

Clean build and cache artifacts (deep clean).

```bash
doit code_cleanup
```

**What it does:**
- Removes `build/`, `dist/`, `*.egg-info/`
- Removes `__pycache__/` directories
- Removes `tmp/` directory
- Removes `.pytest_cache/`, `.mypy_cache/`, `.ruff_cache/`
- Does not touch the shared uv cache (`~/.cache/uv`)

### `template_clean`

Remove template-specific files after project setup.

```bash
# Remove setup files only (keep update checking)
doit template_clean --setup

# Remove all template files
doit template_clean --all

# Preview what would be deleted
doit template_clean --dry-run
```

**Setup mode (`--setup`)** removes:
- `bootstrap.py`
- `tools/pyproject_template/setup_repo.py`
- `docs/template/new-project.md`
- `docs/template/migration.md`

**All mode (`--all`)** removes:
- All setup files (above)
- `tools/pyproject_template/` directory
- `docs/template/` directory

`.config/pyproject_template/` is kept. Both modes record the paths they remove in its
`sync-exclude.toml`; `--setup` also removes the two deleted pages from the `mkdocs.yml` nav and
regenerates `docs/TABLE_OF_CONTENTS.md`.

**Options:**
- `--setup`: Remove setup files only
- `--all`: Remove all template files
- `--dry-run`: Show what would be deleted

See [Template Tools Reference](../template/tools-reference.md#cleanuppy) for details.

### `package_build`

Build the package.

```bash
doit package_build
```

**What it does:**
- Builds source distribution (the package, `README.md`, `LICENSE`, `CHANGELOG.md` and `pyproject.toml`, per `[tool.hatch.build.targets.sdist]`) and wheel
- Output in `dist/` directory

**Equivalent command:**
```bash
uv build
```

### `package_wheel_check`

Install the built wheel into a throwaway venv and smoke-test it, so a packaging regression
(missing module, broken entry point, missing `py.typed` or data file, wrong version) fails before it ships. Part of `doit code_check`.

```bash
# Build a fresh wheel and check it
doit package_wheel_check

# Check the single *.whl already in dist/ instead of rebuilding
doit package_wheel_check --dist=dist

# Also require the wheel's version to be the one being released
doit package_wheel_check --dist=dist --expect-version=v1.2.0-rc.1
```

**What it does:**
- Builds a wheel (or reuses the single `*.whl` in `--dist`). It builds from a temporary clone of
  the working tree, uncommitted changes included, so the version hook rewrites the clone's
  `_version.py` and not the one in `src/`
- Confirms `py.typed` is in the wheel
- Confirms every tracked non-Python file under the package (`[tool.hatch.build.targets.wheel]`
  `packages`, listed by `git ls-files`) is in the wheel, and names each missing one. Outside a git
  checkout the tracked files are unknown, so this check is skipped with a note
- With `--expect-version`, confirms the wheel's `METADATA` version equals it
- Installs it into an isolated venv and imports the package, confirming it was loaded from the
  venv rather than the source tree
- Runs every `[project.scripts]` entry with `--help`

**Options:**
- `--dist`: Directory with an already-built wheel to check (e.g. `dist`), instead of building a
  fresh one. Fails if the directory has zero or more than one `*.whl`.
- `--expect-version`: The version being released, such as a tag (`v1.2.0-rc.1`). Both it and the
  wheel's version are normalised by PEP 440, so that tag matches a wheel versioned `1.2.0rc1`.
  Without it the version is not compared, because local and CI builds have development versions.

---

## Pre-commit Hooks

The following hooks run automatically on `git commit`:

| Hook | Purpose |
|------|---------|
| `ruff` | Lint and auto-fix Python code |
| `ruff-format` | Format Python code |
| `mypy` | Type checking |
| `bandit` | Security scanning (if installed) |
| `codespell` | Spell checking |
| `check-branch-name` | Enforce branch naming convention |
| `generate-doc-toc` | Update documentation TOC |
| `no-commit-to-main` | Prevent direct commits to main |
| `no-local-config` | Prevent committing local config files |
| `protect-dynamic-version` | Protect version configuration |
| `uv-lock-check` | Validate `uv.lock` is in sync with `pyproject.toml` when `pyproject.toml` is staged |
| `conventional-pre-commit` | Enforce conventional commit format |

### Dynamic Version Protection

The `protect-dynamic-version` hook prevents accidental changes to the `dynamic` field in `pyproject.toml`. This ensures version management remains git-tag-based.

**What it blocks:**
- Any changes to the `dynamic = ["version"]` line

**Why this matters:**
- Version is derived from git tags via hatch-vcs
- Modifying this breaks automated versioning
- See [Release Automation](release-and-automation.md#automated-versioning) for details

---

## See Also

- [Usage Guide](../usage/basics.md) - Development workflows
- [Release Automation](release-and-automation.md) - Release process details
- [Coding Standards](coding-standards.md) - Code quality guidelines
- [CI/CD Testing](ci-cd-testing.md) - Continuous integration

---

[Back to Documentation Index](../TABLE_OF_CONTENTS.md)

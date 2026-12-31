# Contributing to Gnome Connection Manager

Thank you for your interest in contributing to this project! We welcome contributions from everyone.

## Table of Contents

- [Code of Conduct](#code-of-conduct)
- [Getting Started](#getting-started)
- [Development Setup](#development-setup)
- [How to Contribute](#how-to-contribute)
- [Coding Standards](#coding-standards)
- [Testing Guidelines](#testing-guidelines)
- [Dependencies](#dependencies)
- [Commit Guidelines](#commit-guidelines)
- [Pull Request Process](#pull-request-process)
- [Release Process](#release-process)
- [Reporting Bugs](#reporting-bugs)
- [Requesting Features](#requesting-features)
- [Development Workflow](#development-workflow)
- [Questions?](#questions)
- [Thank You!](#thank-you)

## Code of Conduct

This project adheres to the Contributor Covenant [Code of Conduct](CODE_OF_CONDUCT.md). By participating, you are expected to uphold this code.

## Getting Started

1. Fork the repository on GitHub
2. Clone your fork locally
3. Set up the development environment (see below)
4. Create a new branch for your changes
5. Make your changes
6. Run tests and checks
7. Submit a pull request

## Development Setup

### Prerequisites

- Python 3.12 or higher
- [uv](https://github.com/astral-sh/uv) - Fast Python package installer
- [direnv](https://direnv.net/) - Automatic environment management (recommended)

### Initial Setup

```bash
# Clone your fork
git clone https://github.com/YOUR_USERNAME/gnome-connection-manager.git
cd gnome-connection-manager

# Set up direnv
direnv allow
# Optional: Create .envrc.local for personal settings
cp .envrc.local.example .envrc.local
```

Then build the environment as
[Setup Development Environment](../docs/DEVELOPING.md#setup-development-environment) says:
from `/usr/bin/python3`, with the system's site packages, where PyGObject is. Then install
the pre-commit hooks:

```bash
# Install pre-commit hooks
doit pre_commit_install
```

The development tools, `doit` included, live in the `dev` and `security` extras, and a plain
`uv sync` uninstalls them. Every sync after this first one is `doit install_dev`, which runs the
same command and keeps the `.venv`, as the Development Guide says.

### Available Commands

View all available development tasks:
```bash
doit list
```

Common commands:
```bash
doit code_test          # Run tests
doit code_coverage      # Run tests with coverage
doit code_lint          # Run linting
doit code_format        # Format code
doit code_type_check    # Run type checking
doit code_check         # Run all checks
doit benchmark_run     # Run performance benchmarks
doit code_cleanup       # Clean build artifacts
```

## How to Contribute

### Types of Contributions

We welcome many types of contributions:

- **Bug fixes** - Fix issues in the codebase
- **New features** - Add new functionality
- **Documentation** - Improve docs, docstrings, examples
- **Tests** - Add or improve test coverage
- **Refactoring** - Improve code quality without changing behavior
- **Performance** - Optimize performance

### Before You Start

1. **Check existing issues** - See if someone is already working on it
2. **Open an issue** - Discuss your proposed changes before starting work
3. **Get feedback** - Especially for large changes or new features

## Coding Standards

### Python Style

- **Python version:** 3.12+ with modern type hints
- **Line length:** Max 100 characters
- **Docstrings:** Google-style for all public APIs
- **Type hints:** Required for all public functions/methods
- **Naming:** `snake_case` for functions/variables, `PascalCase` for classes
- **File I/O:** Always pass `encoding="utf-8"` to `Path.read_text()`,
  `Path.write_text()`, text-mode `open()`, and `tempfile.NamedTemporaryFile()`.
  Omitting the kwarg falls back to `locale.getpreferredencoding()`, which is
  `cp1252` on Windows and breaks silently on non-ASCII content. Binary-mode
  calls (`"rb"`, `"wb"`, `"ab"`) and `tarfile.open(...)` do not take an
  encoding kwarg. Enforced by ruff's `PLW1514` rule.
- **Line endings:** LF everywhere. `.gitattributes` (`* text=auto eol=lf`) makes Git check
  files out with LF even with `core.autocrlf=true`, matching ruff's `line-ending = "lf"`
  (pyproject-template#1288). A checkout made before it landed keeps CRLF working files until you renormalize:
  run `git add --renormalize .`, then re-check out the files, or re-clone.

### Type Hints

Use modern type hint syntax:
```python
# Good
def process_items(items: list[str]) -> dict[str, int]:
    pass

# Bad
from typing import List, Dict
def process_items(items: List[str]) -> Dict[str, int]:
    pass
```

### Docstrings

Use Google-style docstrings. These are automatically extracted into the
[API Reference](https://github.com/endavis/pyproject-template/blob/main/docs/reference/api.md) documentation using mkdocstrings.

```python
def example_function(param1: str, param2: int = 10) -> bool:
    """Short description of the function.

    Longer description if needed, explaining the purpose,
    behavior, and any important details.

    Args:
        param1: Description of param1.
        param2: Description of param2. Defaults to 10.

    Returns:
        Description of return value.

    Raises:
        ValueError: When param2 is negative.

    Examples:
        >>> example_function("test", 5)
        True
        >>> example_function("", 10)
        False
    """
```

**Key points:**

- Type hints go in signatures, not duplicated in docstrings
- End descriptions with periods for consistency
- Include `Examples` section for complex functions (used by doctests)
- Document all public functions, classes, and methods
- Module-level docstrings describe the module's purpose

### Code Organization

Organize imports in three groups:
```python
# Standard library
import os
from pathlib import Path

# Third-party
import click
import pytest

# Local
from gnome_connection_manager import module
```

## Testing Guidelines

### Writing Tests

- Write tests for all new functionality
- Maintain or improve test coverage (target: ≥80%)
- Use descriptive test names: `test_function_does_something_when_condition`
- Use fixtures for common setup
- Load a module under test once per test module, not once per test: re-executing a module per test is several times slower under coverage on Python 3.14. See `tests/hook_loader.py` for the load-once-and-reset pattern
- Test edge cases and error conditions

### Running Tests

```bash
# Run all tests
doit code_test

# Run with coverage
doit code_coverage

# Run specific test file
uv run pytest tests/test_example.py

# Run specific test
uv run pytest tests/test_example.py::test_specific_function -v
```

### Test Structure

```python
import pytest

def test_feature_works_correctly():
    """Test that feature produces expected output."""
    # Arrange
    input_data = "test input"

    # Act
    result = function_to_test(input_data)

    # Assert
    assert result == expected_output


@pytest.mark.parametrize("input_value,expected", [
    ("value1", "expected1"),
    ("value2", "expected2"),
])
def test_feature_with_multiple_inputs(input_value, expected):
    """Test feature with various inputs."""
    assert function_to_test(input_value) == expected
```

## Dependencies

### Ask First

Get approval before you add any dependency: a runtime dependency, an entry in the `dev` or
`security` extra, or a type stub. Propose it first — name the package, what it is for, the table
it belongs in, and why the standard library or an existing dependency will not do. Contributors
propose it on the issue. AI agents ask the user and wait.

AI agents cannot run `uv add` at all. The dangerous-command hook,
[`block-dangerous-commands.py`](../tools/hooks/ai/block-dangerous-commands.py), blocks it in any
form — with flags, chained after another command, even `uv add --help` — and tells the agent to
suggest the package and let the user run the command. The script is wired into every supported
agent's hook configuration; see
[AI Command Blocking](../docs/development/ai/command-blocking.md#blocked-workflow-commands). The
hook matches the command, not the intent: writing the entry into `pyproject.toml` by hand is the
same change and needs the same approval.

### Where a Dependency Goes

| `pyproject.toml` table | Holds | Command |
| :--- | :--- | :--- |
| `[project] dependencies` | What code under `src/` imports at runtime. It ships to every user of the package, so keep it minimal. | `uv add <package>` |
| `[project.optional-dependencies] dev` | Tests, linting, type checking, docs, and `doit` tasks. Type stubs go here, even for a runtime package. | `uv add --optional dev <package>` |
| `[project.optional-dependencies] security` | The tools behind `doit deps_audit`, `doit code_security`, `doit deps_licenses` and `doit deps_sbom`. | `uv add --optional security <package>` |

There is no `[dependency-groups]` table. uv's `--dev` flags act on a `dev` dependency *group*,
not on the `dev` extra above.

Give every entry a `>=` lower bound, as the existing entries have, and commit `pyproject.toml`
and `uv.lock` together.

### Typing

GCM's mypy sets `ignore_missing_imports` for every module, which the template's does not, so
importing a package that ships neither inline types nor stubs does not fail: it is typed as `Any`.
Add its stub package to the `dev` extra where one exists, as `types-pyyaml` is there for `pyyaml`.

### Checks

Both tasks need the `security` extra, which `doit install_dev` installs with the other development
tools. Then run:

- `doit deps_audit` — `pip-audit` checks the locked dependencies for known vulnerabilities. GCM's
  task audits `uv.lock`, not the environment, which holds every package apt installed; see
  `task_deps_audit` in `tools/doit/gcm.py`.
- `doit deps_licenses` — `pip-licenses` lists every installed package by license. Confirm the new
  package, and anything it pulls in, is compatible with the project's license.

Without the extra, `doit deps_licenses` prints an install hint and exits 0, a pass that checked
nothing, and GCM's `doit deps_audit` fails, as it runs `pip-audit` directly. `doit code_check` runs
`deps_audit` but not `deps_licenses`.

## Commit Guidelines

Follow [Conventional Commits](https://www.conventionalcommits.org/):

### Commit Format

```
<type>: <subject>

[optional body]

[optional footer]
```

### Naming the Issue

A commit names its issue with `Addresses #N`, never a closing keyword (`close`, `fix`,
`resolve` in any tense, with or without a colon). `doit pr_merge` squashes the branch, and the
squash message carries every commit's message onto `main`, so `Fixes #N` would close the issue on
merge. Closing is `doit pr_merge --auto-close`'s job. The `check-commit-issue-ref` hook rejects a
message line where a closing keyword precedes an issue reference.

### Commit Types

- `feat`: New feature
- `fix`: Bug fix
- `docs`: Documentation changes
- `style`: Formatting, whitespace (no code change)
- `test`: Adding or updating tests
- `refactor`: Code refactoring
- `perf`: Performance improvements
- `chore`: Maintenance tasks (deps, tooling)
- `ci`: CI/CD changes
- `revert`: Reverting previous commits

### Examples

```bash
feat: add support for async operations

fix: handle None values in data processor

docs: update installation instructions

test: add tests for edge cases in parser
```

### Passing the Message

Short one-liners are fine inline:

```bash
git commit -m "fix: handle None values in data processor"
```

**Anything longer goes in a file.** Write the message, then pass it with `-F`:

```bash
# AI agents: use tmp/agents/<agent-type>/ and delete the file afterwards
git commit -F tmp/agents/claude/commit-752.md
```

This matches how every other long-form body in this project is passed —
`doit issue_create --body-file=`, `doit pr_create --body-file=`, `doit adr_create --body-file=`.

It is also the only reliable way to write a message *about* the enforcement system. A heredoc
(`git commit -F - <<EOF`) is scanned by the dangerous-command hook as command arguments, so a
message that merely names `--admin`, `gh issue create` or any other blocked pattern is refused as
if it invoked it. The hook is not taught to tell prose from commands — doing that means skipping
heredoc bodies for a list of trusted commands, and a mistake in such a list is a bypass rather than
an inconvenience (see [ADR-9019](../docs/decisions/9019-the-dangerous-command-hook-is-a-guardrail-not-a-security-boundary.md)).
Passing the message by file costs nothing and avoids the question entirely.

### Breaking Changes

For breaking changes, include `BREAKING CHANGE:` in the footer:

```
refactor: change API to use async/await

BREAKING CHANGE: All public methods are now async.
Update calling code to use `await`.
```

When griffe reports an API break, CI looks for that footer in the commit messages of the PR. The
PR description and the "Breaking change" checkbox do not count. The footer must start a line, in
exactly the case `BREAKING CHANGE:`, followed by text; the `BREAKING-CHANGE:` hyphen form is not
accepted.

A squash merge builds the commit body from the PR's commit messages, one `* <subject>` entry
each, so a footer lands in the middle of the body. `cz bump` still sees it: it reads every line
that starts with `BREAKING CHANGE:`. It does not see an indented or lower-case footer, or one
behind the entry's `* `. A `!` on a commit subject other than the PR title (the squash subject)
does not count either, so put the footer in a commit body
(`tests/test_squash_breaking_footer.py`).

### Signed Commits

Commits merged into `main` must have a verified signature: the `main` ruleset requires it (see
[Ruleset: `main`](../docs/development/github-repository-settings.md#ruleset-main)). This applies to every
commit on a pull request's branch, not only the final squash commit. GitHub checks the head
branch's commits before it allows a squash merge, so a single unsigned commit blocks the PR, even
for its author (see GitHub's
[Require signed commits](https://docs.github.com/en/repositories/configuring-branches-and-merges-in-your-repository/managing-rulesets/available-rules-for-rulesets#require-signed-commits)).

**Set up signing before your first commit.** GitHub accepts GPG, SSH and S/MIME signatures; follow
[About commit signature verification](https://docs.github.com/en/authentication/managing-commit-signature-verification/about-commit-signature-verification)
to create a key, add it to your GitHub account and tell Git about it. Then sign every commit by
default:

```bash
git config commit.gpgsign true
```

**Sign commits already on your PR branch** by rewriting them, then force-push your own branch:

```bash
# One commit
git commit --amend -S --no-edit

# Several commits: re-sign everything since main
git rebase --exec 'git commit --amend --no-edit -S' origin/main

git push --force-with-lease
```

Only force-push a branch you own, such as your fork's PR branch — never `main`. If you cannot sign
your commits, say so in the PR; a maintainer with permission to bypass the ruleset can merge it
instead.

### Exceptions

**Dependabot commits** are exempt from the full merge commit format. Dependabot automatically generates commits with:

```
chore(deps): bump <package> from X to Y (#PR)
```

This is acceptable because:
- Dependabot creates commit messages before the PR exists (cannot reference PR number)
- Automated dependency updates don't have linked issues
- The `chore(deps):` format follows conventional commits with a scope

## Pull Request Process

### Before Submitting

1. **Run all checks locally:**
   ```bash
   doit code_check
   ```

2. **Use conventional commit messages** - See [Commit Guidelines](#commit-guidelines).

   **Sign every commit** - An unsigned commit on the branch blocks the merge. See [Signed Commits](#signed-commits).

3. **Update `CHANGELOG.md`**, under `## [Unreleased]`, for a change a user would notice. It is written by hand: commit messages do not become its entries, and no release step generates them.

4. **Update documentation** (if needed)

5. **Update related ADRs** (if implementing an architectural decision) - Add your issue link to the Related section

6. **Self-review your code**

### PR Title

Use the same format as commits: `<type>: <subject>`

Examples:
- `feat: add support for custom validators`
- `fix: handle edge case in data parsing`
- `docs: improve API documentation`

### PR Description

Fill out the PR template (`.github/pull_request_template.md`):
- Provide a clear summary
- List specific changes
- Reference related issues
- Describe testing performed
- Note any breaking changes

### PR Review Process

1. **Automated checks** - CI must pass: `ci-complete` is a required check, and it passes only
   when the `test`, `lint`, `package` and `docs` jobs of `ci.yml` do
2. **Code review** - At least one maintainer approval required. Maintainers read a pull request from outside the project before running it or approving its CI run: see [Untrusted Branches](SECURITY.md#untrusted-branches)
3. **Address feedback** - Respond to review comments
4. **Add `ready-to-merge` label** - When PR is approved and CI passes (see below)
5. **Merge** - Maintainer will merge when approved

### Merge Gate and `ready-to-merge` Label

This repository uses a **merge gate** workflow to prevent premature merges. The `main` ruleset
requires two checks, and a PR cannot merge until both pass:

- **`ci-complete`**, the last job of `ci.yml`. It passes only when every other job of `ci.yml`
  does, and fails when one fails or is cancelled.
- **`require-label`**, the job of `merge-gate.yml`. It passes only while the PR has the
  `ready-to-merge` label.

The branch must also be up to date with `main`. A repository admin can bypass the ruleset.

A PR from a fork may have neither check until a maintainer approves its workflow runs.

**Why this exists:**
- Prevents merging while tests are still running or failing
- Provides explicit "ready" signal after review

**How it works:**
1. Open a PR - CI runs
2. Get code review and address feedback
3. Wait for **all** CI checks to pass
4. Add the `ready-to-merge` label to signal the PR is ready
5. Both required checks pass, allowing merge

**Important:**
- The `ready-to-merge` label should only be added after:
  - All CI checks have passed
  - Code review is complete and approved
  - All feedback has been addressed
- Adding the label early does not skip CI: `ci-complete` is required in its own right
- The label works alongside GitHub's approval requirement - both must be satisfied

**With approval workflows enabled:**

If your repository requires PR approvals (branch protection → "Require approvals"), the merge flow becomes:

1. CI checks pass
2. Reviewer approves the PR
3. Add `ready-to-merge` label (final "ship it" signal)
4. Merge allowed

The label and approval are independent checks - both must pass. The label serves as an explicit final confirmation after review and CI are complete.

### After Merge

- Delete your branch
- Update your fork with the latest changes
- Close any related issues with comment "Addressed in PR #XXX"

## Release Process

GCM is released by tag. A release is a `vX.Y.Z` tag on `main`. Pushing it starts the
workflow **Release packages**, `.github/workflows/release-packages.yml` (#563). It builds the
`.deb` and the `.rpm`, installs GCM in clean Ubuntu and Fedora containers and starts it there,
and if all of that passes, creates the tag's GitHub Release with both packages attached.

Nothing goes to PyPI. The template this project is built on publishes there, but a wheel
cannot supply GTK 3, VTE or PyGObject — those come from the distribution — so a PyPI install
would not produce a working application.

- **The version is static.** Four files carry it: `pyproject.toml`, `__version__` in
  `src/gnome_connection_manager/__init__.py`, `app_version` in
  `src/gnome_connection_manager/app.py` and `PKG_VERSION` in the `Makefile`. There is no
  `hatch-vcs` and no `dynamic = ["version"]`. `[tool.commitizen]` in `pyproject.toml`
  names the four, and `tests/test_release_check.py` fails if they disagree, or if commitizen's
  list and the test's part.
- **`CHANGELOG.md` is written by hand.** A release turns its `## [Unreleased]` into the
  release's own section, and never generates one. `[tool.commitizen]` says so with
  `update_changelog_on_bump = false`, which `tests/test_release_check.py` requires. Set to
  `true`, it would have step 2's `cz bump --files-only` write the changelog as well,
  from commit subjects. `false` is commitizen's default, and the template's
  `doit release_create` reads a missing key the same way since
  [pyproject-template#992](https://github.com/endavis/pyproject-template/pull/992), so
  the key changes nothing today: it records the decision where both read it (#311).
- **The packages are a `.deb` and an `.rpm`**, built by the `Makefile` with `fpm`. See the
  installation section of the README.

To cut a release, from an up-to-date `main`:

Before step 1, open the release's issue with `doit issue_create`. GCM files one per release,
though the PR checks no longer need one (a `release/v*` branch passes the issue-link check
in `.github/workflows/pr-checks.yml`): it is the release's record, and the check after the
tag is written on it.

1. Create the branch `release/vX.Y.Z`. A branch so named needs no issue number.
2. Write the version into the four files with `uv run cz bump --files-only --yes X.Y.Z`,
   then run `uv lock`. `uv.lock` records the version too, and the `uv-lock-check` hook
   refuses a commit of `pyproject.toml` without it.
3. In `CHANGELOG.md`, rename `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD`, and put a new,
   empty `## [Unreleased]` above it.
4. Commit as `chore: release X.Y.Z`, since the commit-msg hook refuses `release` as a
   commit's type. Open the PR with `doit pr_create --title="release: vX.Y.Z" --body-file=...`:
   the PR checks accept `release` in a title. Its body names the release's issue as
   `Addresses #N`, which closes nothing, with no closing keyword: none in the release
   commit, and none anywhere in the PR's body, negated or not (see Pull Request Process).
   Merge with `doit pr_merge` without `--auto-close`, which would close the issue `Addresses`
   names, so the issue stays open through the merge.
5. Once it is merged, run `doit release_tag` on `main`, before anything else is merged. It
   finds the merged `release/v*` PR, takes the version from its title, and tags the PR's
   merge commit, even if `main` has moved past it since
   ([pyproject-template#1192](https://github.com/endavis/pyproject-template/issues/1192)).
   It ends by naming the workflow the tag has started.
6. Check the release, and say what was seen in a comment on the release's issue:
   - `git ls-remote origin refs/tags/vX.Y.Z` should print the release PR's merge commit.
     If it prints another, something was merged between the PR and the tag.
   - The tag's run of **Release packages** should pass. It has installed both packages, and run
     the install line, on each distribution it names, so none of that is left to do by hand.
   - The release's page should have the version's section of `CHANGELOG.md` and both packages.
7. Close the release's issue by hand. Nothing else closes it: step 4 kept every closing
   keyword out of the PR.

**If the run fails,** there is a tag and no GitHub Release. The install line already installs
the new version, as it reads tags. What to do depends on where the fault is:

- **The network, or a distribution's mirror:** choose **Re-run failed jobs** on the run's page.
- **The workflow or its scripts:** fix them on `main`. Then choose **Run workflow** on the
  workflow's page and give it the tag: it takes the scripts from `main`, and GCM from the tag.
- **GCM or its packages:** fix it on `main` and make a new release. Don't move the tag:
  `install.sh` refuses a version whose tag has moved since it was installed.

`uv run cz bump --get-next --yes` prints the version commitizen proposes from the commits
since the last tag. Step 2 takes whichever version is chosen.

**Not `doit release_create`, as yet.** It is the template's. Before #324 it never wrote the
version into the files, and its `cz changelog --incremental`, tried on a copy of this
repository, replaced the hand-written `## [Unreleased]` with generated commit subjects
(#291). The version now vendored in `tools/doit/release.py` is meant to fit GCM: where
`version_provider` is not `scm`, as `pep621` is here, it runs `cz bump --files-only` and
`uv lock`; where `update_changelog_on_bump` is not true, as it is not here, it renames the
hand-written `## [Unreleased]`; and `--issue=N` writes `Addresses #N` into the PR body,
as step 4 does. It has not been run here, so
whether it cuts a GCM release as the steps above do is not known. Only a person can try
it: `tools/hooks/ai/block-dangerous-commands.py` refuses it from an agent. See
`docs/design/packaging.md` (Releases).
`release.yml` and `testpypi.yml` stay deliberately absent; see
[#115](https://github.com/endavis/gnome-connection-manager/issues/115) for what was
skipped and why. GCM's own workflow has another name, since `doit release_tag` and the
template's tests take a `release.yml` for one that publishes to PyPI. A person starts that
workflow by hand, and `tools/hooks/ai/block-dangerous-commands.py` refuses
`gh workflow run` of it from an agent.

## Reporting Bugs

Use the bug report template (`.github/ISSUE_TEMPLATE/bug_report.yml`):

1. Go to **Issues** → **New Issue** → **Bug Report**
2. Fill out all sections:
   - Clear description of the bug
   - Steps to reproduce
   - Expected vs actual behavior
   - Environment details (OS, Python version, package version)
   - Error messages or logs
3. Add relevant labels
4. Be responsive to follow-up questions

## Requesting Features

Use the feature request template (`.github/ISSUE_TEMPLATE/feature_request.yml`):

1. Go to **Issues** → **New Issue** → **Feature Request**
2. Fill out all sections:
   - Problem statement
   - Proposed solution
   - Alternative solutions considered
   - Use cases
   - Benefits
3. Be open to discussion and feedback
4. Be willing to implement it yourself (or help)

## Development Workflow

**MANDATORY RULE:** All changes must originate from a GitHub Issue, documentation changes included. The only exceptions are release PRs (`release/v*` branches, see [Release Process](#release-process)) and Dependabot PRs.

### Issue-Driven Development

Every code change must be linked to a GitHub Issue. This ensures:
- **Traceability:** Every change is linked to a documented need
- **Context:** Issues capture the "why" behind changes
- **Planning:** Better project management and prioritization
- **History:** Searchable record of decisions and rationale
- **Collaboration:** Clear communication about work in progress

### Workflow Steps

#### 1. **Issue:** Ensure GitHub Issue Exists

**Create the issue with doit:**
```bash
# Interactive: Opens $EDITOR with template
doit issue_create --type=feat       # For new features
doit issue_create --type=fix        # For bugs and defects
doit issue_create --type=refactor   # For code refactoring
doit issue_create --type=docs       # For documentation
doit issue_create --type=chore      # For maintenance tasks

# Non-interactive: For AI agents or scripts
doit issue_create --type=feat --title="feat: add export" --body-file=issue.md
doit issue_create --type=docs --title="docs: add guide" --body="## Description\n..."

# Print the body skeleton for a type (stdout only, files nothing), fill it in, pass as --body-file
doit issue_create --type=feat --print-template
```

The title must be `<type>: <subject>` or `<type>(<scope>): <subject>`, with the same `<type>` as
`--type`. The old `--type=feature` and `--type=bug` are rejected; use `feat` and `fix`.

File issues with `doit issue_create` only, never raw `gh`: it is what checks the title prefix and
the template's required sections, applies the labels below, and refuses security content. AI agents
follow the `create-issue` skill, which wraps these steps.

**Issue types auto-apply labels:**
- `feat` → `enhancement, needs-triage`
- `fix` → `bug, needs-triage`
- `refactor` → `refactor, needs-triage`
- `docs` → `documentation, needs-triage`
- `chore` → `chore, needs-triage`

**Required fields ensure complete information** - Fill all fields to provide context.

#### 2. **Branch:** Create Branch Linked to Issue

**Branch Format:** `<type>/<number>-<description>`

**Allowed Types:**
- `issue`, `feat`, `fix`, `docs`, `test`, `refactor`, `chore`, `ci`, `perf`, `hotfix`
- Special: `release/<version>` (no issue number required)

**Examples:**
```bash
feat/42-user-authentication
fix/123-handle-null-values
docs/41-update-guidelines
refactor/55-simplify-parser
```

**Create and link branch:**
```bash
# Option 1: GitHub CLI (auto-links)
gh issue develop <issue-number> --checkout

# Option 2: Manual (include issue number in name)
git checkout -b feat/42-add-feature
```

**Branch naming is enforced by pre-commit hooks.**

**When your checkout holds other work,** create the branch in a worktree instead:

```bash
doit worktree_create --branch=feat/42-add-feature
```

The worktree goes in `worktrees/feat/42-add-feature` (gitignored), with its own `.venv`. Inside it,
run everything through `uv run` (`uv run doit code_check`, `uv run doit pr_create`) and never pass `--active`,
which installs the worktree into the main checkout's `.venv`. Merge the PR from the main checkout
with `uv run doit pr_merge --pr=<number>`, which then removes the worktree and its branch and
fast-forwards `main`. See
[`doit worktree_create`](../docs/development/doit-tasks-reference.md#worktree_create).

#### 3. **Commit:** Use Conventional Commits

**Format:** `<type>: <subject>`

Humans at a terminal can use `doit code_commit` for interactive commit creation with commitizen.
AI agents use `git commit` with a message in this format (see [Passing the Message](#passing-the-message)), since commitizen's prompts need a terminal.

**Enforced by:**
- Pre-commit hooks (locally)
- CI checks (on PR)

#### 4. **Pull Request:** Submit PR from Branch to `main`

**Create PR using doit (recommended):**
```bash
# Interactive: Opens $EDITOR with template
doit pr_create

# Non-interactive: For AI agents or scripts
doit pr_create --title="feat: add export" --body-file=pr.md
doit pr_create --title="feat: add export" --body="## Description\n..."

# Create as draft
doit pr_create --draft

# Print the raw PR template (stdout only, no git or GitHub call), fill it in, pass as --body-file
doit pr_create --print-template
```

Features:
- Auto-detects issue number from branch name (e.g., `feat/42-description` → `Addresses #42`)
- Pre-fills the PR template with detected issue
- Validates required fields before creating

**Work that builds on an unmerged branch:** When issue B needs code from issue A's branch before A
merges, branch B from A and open B's PR against A's branch. The PR then shows only B's changes:

```bash
git checkout -b feat/43-use-parser feat/42-add-parser
doit pr_create --base=feat/42-add-parser --title="feat: use the parser" --body-file=pr.md
```

`doit pr_create` then checks that B is up to date with `origin/feat/42-add-parser` instead of
`origin/main`. While B targets A's branch, `ci.yml` and `merge-gate.yml` do not run on it (both
filter on `branches: [main]`), and `doit pr_merge` refuses it.

Merge A first. Then replay only B's own commits onto `main`, retarget the PR, and push:

```bash
lower_tip=$(gh pr view <A's PR number> --json headRefOid --jq .headRefOid)
git fetch origin
git rebase --onto origin/main "$lower_tip"
gh pr edit <B's PR number> --base main
git push --force-with-lease origin feat/43-use-parser
```

Do not use a plain `git rebase origin/main` here. A was squash-merged, so B still carries A's
original commits, and replaying them can conflict. Retarget before pushing: CI starts on the push,
not on the retarget. Until that push `ci-complete` is missing, so the PR cannot merge, and adding
the label does not start CI: `merge-gate.yml` runs on a label, `ci.yml` does not.

**PR Title:**
- Must follow conventional commit format: `<type>: <subject>`
- PR title becomes the merge commit message
- Examples: ✅ `feat: add validators`, ❌ `Add validators`

**PR Description Requirements (enforced by CI):**
- Minimum 50 characters
- Reference related issue: "Addresses #42"
- `Addresses #42` closes nothing, which is why it is used. A
  [closing keyword](https://docs.github.com/en/issues/tracking-your-work-with-issues/using-issues/linking-a-pull-request-to-an-issue)
  before an issue's number closes it, anywhere in the description and negated or not:
  "This does not close #291" closed #291 when #292 merged, before the release it tracked
  existed. To see what a PR will close: `gh pr view <n> --json closingIssuesReferences`.
- Describe what changed and why
- Include testing information

#### 5. **Merge:** Format Must Include PR and Issue Numbers

**Merge commit format:**
```
<type>: <subject> (merges PR #XX, addresses #YY)
```

**Examples - Correct:**
```
feat: add user authentication (merges PR #18, addresses #42)
fix: handle None values (merges PR #23, addresses #19)
docs: update installation guide (merges PR #29, addresses #25)
```

**Examples - Incorrect:**
```
❌ Merge pull request #18 from user/branch
❌ feat: Add Feature (capitalized subject)
❌ added feature (missing type)
❌ feat: add feature (missing PR reference)
```

**Using `doit pr_merge`:**

The `doit pr_merge` task enforces this format automatically:

```bash
# Merge PR for current branch
doit pr_merge

# Merge specific PR
doit pr_merge --pr=123

# Keep the branch (and its worktree) after merge (default deletes it)
doit pr_merge --keep-branch
```

`--keep-branch` only stops the task from deleting the branch. Repository setup copies the template's
"Automatically delete head branches" setting, which is on, so GitHub still deletes the remote
branch on merge unless you turn that setting off in the repository settings.

The task:
- Fetches PR title, number, and linked issues from GitHub
- Refuses a PR whose base is not the default branch, before merging or closing anything
- Validates PR title follows conventional commit format
- Constructs the merge commit subject automatically
- Uses squash merge with the formatted subject
- When a linked worktree has the PR's branch checked out, deletes the branch itself and removes a
  worktree under `worktrees/`. Run it from the main checkout, with `--pr`. See
  [`pr_merge`](../docs/development/doit-tasks-reference.md#pr_merge)
- Fast-forwards the base branch after the merge when it was run from that branch, which is where a
  worktree's PR is merged from

### Architecture Decision Records (ADRs)

When your PR implements or relates to an architectural decision, update the relevant ADR:

**When to update an ADR:**
- Your PR implements a decision documented in an existing ADR
- Your PR changes behavior described in an ADR
- Your issue is related to an architectural decision

**How to update:**
1. Find related ADRs in `docs/decisions/`
2. Add your issue to the "Related Issues" section: `- Issue #XX: Brief description`
3. Add links to implementation docs in "Related Documentation" section
4. Include the ADR update in your PR

**When to create a new ADR:**
- Introducing a new tool, framework, or library
- Changing development workflow or processes
- Making decisions that affect project architecture
- Decisions that future contributors should understand

**Which issue types may need ADRs:**
- **Feature**: Often - new features may introduce architectural decisions
- **Refactor**: Often - refactoring may change architecture or patterns
- **Bug**: Rarely - only if the fix reveals a significant design decision
- **Doc/Chore**: No - documentation and maintenance don't need ADRs

**The `needs-adr` label:**
Use the `needs-adr` label on issues that require an ADR. This signals that:
- The issue involves an architectural decision
- An ADR should be created as part of the PR
- The PR should not be merged without the ADR

**Create a new ADR:**
```bash
# Interactive (opens editor)
doit adr_create --title="Use Redis for caching"

# Non-interactive (for scripts/AI)
doit adr_create --title="Use Redis" --body-file=adr.md
doit adr_create --title="Use Redis" --body="## Status\nAccepted\n..."
```

**ADR requirements:**
- Every ADR must link to the GitHub Issues where the decision was discussed
- Every ADR must link to documentation in `docs/` that describes the implementation
- If no documentation exists, create it as part of the PR

ADRs provide context for why decisions were made, helping future contributors understand the project's evolution.

### Edge Cases

**Issue needs to be split during work:**
- Create new issues for discovered separate concerns
- Update original issue to reference the new issues
- Continue work on current branch or create new branches

**Issue is obsolete or duplicate:**
- Comment explaining why it's obsolete/duplicate
- Link to the duplicate issue if applicable
- Close with appropriate label (duplicate, wontfix)
- Delete branch if no work committed

**Work spans multiple sessions:**
- Update issue with progress comments
- Document decisions and approaches tried
- Push commits regularly
- Keep PR description updated

### Keeping Your Fork Updated

```bash
# Add upstream remote (one-time setup)
git remote add upstream https://github.com/endavis/gnome-connection-manager.git

# Fetch and merge upstream changes
git checkout main
git fetch upstream
git merge upstream/main
git push origin main
```

## Questions?

If you have questions:

1. Check the [README.md](../README.md) and [AGENTS.md](../AGENTS.md)
2. Search existing [Issues](https://github.com/endavis/gnome-connection-manager/issues)
3. Open a new issue with the "question" label
4. Join our discussions (if available)

## Thank You!

Your contributions make this project better for everyone. We appreciate your time and effort!

---

For more detailed information, see:
- [README.md](../README.md) - Project overview
- [AGENTS.md](../AGENTS.md) - Development guide for AI agents
- [Architecture Decision Records](../docs/decisions/README.md) - Documented architectural decisions
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) - Community guidelines
- [SECURITY.md](SECURITY.md) - Security policy

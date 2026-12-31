---
title: CI/CD Testing Guide
description: GitHub Actions pipelines for testing, linting, and coverage
audience:
  - contributors
tags:
  - ci-cd
  - testing
  - github-actions
---

# CI/CD Testing Guide

## Overview

CI runs lint/format, tests, coverage, and quality checks to guard against regressions. GitHub Actions pipelines target multiple Python versions and publish coverage artifacts/comments.

## Audience and Prerequisites

- **Audience:** Contributors and reviewers ensuring CI health
- **Prerequisites:** GitHub Actions access; local tools (`uv`, `doit`, pytest, ruff, mypy) to replicate checks

## When to Use This

- Before opening/merging PRs to mirror CI locally
- Understanding pipeline stages and coverage expectations
- Expanding tests or adjusting quality thresholds

## Quick Start

Local commands:
```bash
doit code_format && doit code_lint
doit code_test
doit code_coverage
```

## Python Version Support Policy

### Active Support

Only the **last 3 major Python versions** are actively supported. This means:
- Bug fixes and new features are tested against these versions
- CI runs these versions on every PR (using bookend strategy - oldest + newest)
- Documentation and examples target these versions

**Current active versions:** Python 3.12, 3.13, 3.14

### Passive Compatibility

Older Python versions may continue to work but are not actively maintained:
- We continue testing previous versions in CI via the `full-matrix` label
- Once a version fails CI tests, it is removed from the matrix and marked incompatible
- Users on older Python versions can use version-tagged releases (e.g., `v1.2.3-py310-final`)

### Version Lifecycle

| Stage | Description | CI Testing |
|-------|-------------|------------|
| **Active** | Last 3 major versions | Every PR (bookend strategy) |
| **Passive** | Older versions still passing | On-demand (`full-matrix` label) |
| **Deprecated** | Fails CI tests | Removed from matrix |

### CI Matrix Strategy

To balance test coverage with CI efficiency:

| Run | Python Versions Tested | Operating systems | Jobs |
|-----|----------------------|-------------------|------|
| Pull request (default) | Bookends (oldest + newest) | Linux on both; Windows on the newest only | 3 |
| `full-matrix` label | Every version, oldest through newest | all 3 (`all_os: true`) | 3 per version |
| Release and TestPyPI | Bookends | all 3 (`all_os: true`) | 6 |
| Nightly (`nightly-matrix.yml`, on `main`) | Bookends | all 3 (`all_os: true`) | 6 |

`ci.yml` takes an `all_os` boolean input (default `false`) beside `full_matrix`. A pull request leaves it off, so macOS and the older-Python Windows runs happen nightly and at release, not on every push. A nightly failure opens or updates an `automated` issue titled "Nightly OS matrix failed on main". A manual dispatch with `full_matrix` but not `all_os` tests only the middle versions, and its setup job fails when there are none (#1377).

The **bookend strategy** tests the oldest and newest supported versions. If both pass, intermediate versions are assumed compatible. Use the `full-matrix` label when:
- Making changes that might affect version compatibility
- Preparing a release
- Investigating compatibility issues

### Configuration

Python versions are configured in `.github/python-versions.json`:

```json
{
  "oldest": "3.12",
  "newest": "3.14"
}
```

The CI workflow automatically derives:
- **Bookends**: oldest + newest (tested on every PR)
- **Middle versions**: everything between (with the bookends, tested on every OS when the `full-matrix` label is added)

When updating supported versions, edit this config file - no workflow changes needed.

### Deprecation Process

When a Python version starts failing CI:

1. **Assess**: Determine if the failure is fixable without significant effort
2. **Decide**: Fix compatibility or deprecate the version
3. **Tag**: If deprecating, tag the last compatible release (e.g., `v1.2.3-py310-final`)
4. **Update**: Remove version from CI matrix and update `pyproject.toml` classifiers
5. **Document**: Update this documentation and release notes

## Pipeline Details (GitHub Actions)

### The pipeline that ships

`ci.yml` is the pipeline. It is not a starting point to copy — it is the workflow this project
runs, and it already does what a hand-rolled `tests.yml` would:

| | |
| :--- | :--- |
| **Matrix** | derived from `.github/python-versions.json` via `.github/actions/python-versions`, not hardcoded — so a version policy change moves one file |
| **Platforms** | `ubuntu-latest` and `windows-latest` on pull requests, plus `macos-latest` when `all_os` is set (see [CI Matrix Strategy](#ci-matrix-strategy)) |
| **Checks** | the `lint` and `docs` jobs run `doit` tasks, so CI and a local run cannot diverge; the `test` job calls `pytest` directly (see [Pipeline Jobs](#pipeline-jobs)) |
| **Coverage** | two gates: `package_name` **and** `tools/` together (`fail_under` under `[tool.coverage.report]`), and `package_name` alone (`fail_under` under `[tool.package_coverage]`), both in `pyproject.toml` |
| **Actions** | pinned to commit SHAs with a `# vX.Y.Z` comment (see [Action pinning](#action-pinning-and-workflow-permissions)) |
| **Interpreter** | every job that sets up Python and then runs uv sets `UV_PYTHON` to that version, so `uv sync` and `uv run` use it instead of the one in `.python-version`; a `Check the Python version` step fails the job if uv runs another one (#1261) |
| **uv cache** | `astral-sh/setup-uv` with `enable-cache: true`, keyed on `uv.lock`; no separate `actions/cache` step or `UV_CACHE_DIR`. It is faster than `actions/cache`, most of all on Windows (timings in #1266) |

Read `.github/workflows/ci.yml` for the current definition. This page previously carried a ~60-line
`tests.yml` sample to copy; it drifted from the real file in every dimension above — hardcoded
versions, raw `pytest` instead of `doit`, and mutable action tags this project's own tests forbid
(#772). A second pipeline alongside `ci.yml` was never the intent.

### Pipeline Jobs

`ci.yml` runs these jobs. Read the file for their steps.

| Job | What it runs |
| :--- | :--- |
| `setup` | Builds the test matrix from `.github/python-versions.json` |
| `test` | `pytest`, called directly, on each OS and Python version in the matrix. It does not measure coverage. It prints the duration of each test over 0.05s (`--durations-min=0.05`), writes a JUnit report and uploads it as the `junit-test-<os>-<python>` artifact (see [Run diagnostics](#run-diagnostics)). On Windows it then also runs `doit code_format_check`, `doit code_security` and `doit code_cleanup`, on Git's default line-ending settings (see [Windows doit tasks](#windows-doit-tasks)). |
| `coverage` | `pytest --cov` on the newest Python on `ubuntu-latest`, in parallel with `test`, plus the opt-in Codecov upload (the only job holding `id-token: write`). Right after the tests it runs `tools/package_coverage.py`, the gate over the package alone (see [What the gate measures, and why](#what-the-gate-measures-and-why)); it runs even when the combined gate failed, and a failure fails the job. It logs which coverage core ran (`COVERAGE_DEBUG=core`) and prints the duration of each test over 0.05s (`--durations-min=0.05`), and uploads its JUnit report as the `junit-coverage` artifact. Skipped on `full_matrix` runs; the PR's own CI run already measures coverage on the newest Python. |
| `lint` | `doit deps_check`, `doit code_format_check`, `doit code_lint`, `doit code_type_check`, `doit code_deadcode`, `doit code_security`, `doit code_spell_check`, `doit deps_audit` and `doit package_wheel_check`, on `ubuntu-latest`. Each runs even when one before it failed, so CI reports every failing check at once. A failure in any of them fails CI. |
| `docs` | `doit docs_build`, described below |
| `ci-complete` | Fails if any other job (`test`, `coverage`, `lint`, `docs`) failed or was skipped. The one exception is `coverage`, whose skip passes only on a `full_matrix` run. It gives the run one result to require ([ADR-9013](../decisions/9013-python-version-support-policy.md)). |

`tests/test_ci_jobs_doc.py` checks this table against `ci.yml`: the same jobs, and the same `doit` tasks in each.

#### Run diagnostics

Each job sets `timeout-minutes` (5 for `setup` and `ci-complete`, 10 for `lint` and `docs`, 20 for `test` and `coverage`), at least 8 times the slowest normal run, so a hung job fails in minutes instead of the 6-hour default (#1329).

Every other workflow job that runs steps sets it too (#1520), and `tests/test_workflow_timeouts.py` fails on a job that sets none (a job that calls a reusable workflow with `uses` cannot take the key). The limits are well above each job's usual time: 5 to 15 minutes for jobs that only call the GitHub API or build a package, 30 for `daily-check` and the release `build`, 60 for `benchmark` and the CodeQL `analyze`, and 240 for the mutation `mutate` job, whose `Run mutmut` step keeps its own 120. A project whose mutation, benchmark, CodeQL or daily-check runs take longer raises the value in its own workflow, and for mutation raises the step's limit and the job's together. A job that waits for an environment approval, as the publish jobs do, does not use its `timeout-minutes` while it waits.

- `test` and `coverage` pass `--junitxml=tmp/junit.xml`. `tools/junit_summary.py` writes the failed tests and the 10 slowest to the run's step summary, and the report is uploaded as an artifact kept 14 days, even when the job fails. In `test` both steps run before the Windows doit steps, because `doit code_cleanup` empties `tmp/`.
- Each job that installs dependencies logs `uv cache hit: true|false|unknown` after `setup-uv`, so a slow install can be told from a cold cache.

`doit ci_timings --run=<id> [--compare=<id>] [--tests]` turns a run's jobs and these JUnit artifacts into step and test duration tables, and the `ci-triage` skill uses it to triage a failure or a slowdown.

`tests/test_ci_workflow.py` (`TestRunDiagnostics`) guards these steps.

#### Windows doit tasks

`pytest` alone never ran a `doit` task on Windows, so three Windows-only failures reached `main`. The Windows `test` job checks out with Git's defaults (`core.autocrlf=true`; it no longer turns that off) and runs one task for each:

| Task | Catches |
| :--- | :--- |
| `doit code_format_check` | CRLF checkouts failing ruff's `line-ending = "lf"` (#1288) |
| `doit code_security` | A `install_check_or_skip` action string that cmd.exe cannot parse (#1291) |
| `doit code_cleanup` | A Rich panel with a non-cp1252 character crashing on a piped stdout (#1287) |

Linux runs the first two in the `lint` job already. `tests/test_ci_workflow.py` checks that the job sets no `autocrlf` and runs all three on Windows only.

#### Documentation Build Job

Runs `doit docs_build` once on `ubuntu-latest` using the project's newest supported Python version (read dynamically from `.github/python-versions.json`). This job gates PRs against hard-crash regressions in the mkdocs build pipeline — for example, plugin incompatibilities, broken macros, or malformed configuration. See issue [#349](https://github.com/endavis/pyproject-template/issues/349) for the historical incident that motivated this gate.

Note: This job does **not** currently run `mkdocs build --strict`, so doc-link warnings and other non-fatal mkdocs warnings do not fail the build. Tightening this to strict mode is a potential future improvement once the existing warning backlog is cleared.

```yaml
docs:
  needs: setup
  runs-on: ubuntu-latest
  steps:
    # checkout, setup-python (at needs.setup.outputs.newest) and uv setup —
    # all SHA-pinned; see .github/workflows/ci.yml for the current pins
    - name: Install dependencies
      run: uv sync --all-extras --dev
    - name: Build documentation
      run: uv run doit docs_build
```

### Tests of shipped assets must fit the project, not the template

The template wires four AI agents; most projects spawned from it keep one. Tests
that assert on agent wiring therefore derive the roster from what is on disk
rather than hardcoding all four:

```python
from agent_roster import present_agents, agent_is_present, skip_if_absent

AGENTS = present_agents()          # size a matrix to this project
skip_if_absent("codex")            # or skip a whole agent-specific test
```

`tests/agent_roster.py` keys presence on each agent's self-action skill directory,
not its config root — `.agents/` is read by both Codex and Antigravity, so its
existence cannot distinguish them.

Before this, `test_delegation_matrix.py` and four other files asserted that all
68 delegation files existed, so a project that dropped an unused agent got 56
failures on its first run (#690). Dropping an agent should narrow what the suite
checks, never red it.

The same principle does **not** license shedding these tests. They cover
`tools/doit/`, `tools/hooks/`, workflows and agent assets — code that ships to and
runs in the project, and that the gate below measures. Shedding them was measured
at 40.73% total and 8.27% on `tools/hooks/`, well under `fail_under` (#731).

### Shipped tooling under downstream mypy configs

A project spawned from the template owns its `[tool.mypy]` table and may change it, so
the tooling that ships (`tools/doit/`, `tools/hooks/`) must type-check under those
changes, not only under the template's own config. `test_mypy_config_variants.py`
guards this. For each variant it reads the live `[tool.mypy]` table from
`pyproject.toml`, changes the settings the variant declares, writes the result under
`tmp_path` and runs mypy over the same paths `doit code_type_check` uses. It fails on any mypy error.

It runs as an ordinary test, so `doit code_test`, `doit code_check` and the CI `test` jobs cover
it. It is skipped on Windows: `doit code_type_check` runs only in the Linux `lint` job, and
mypy evaluates `sys.platform` branches for the host with `warn_unreachable` on. It is
template-owned ([ADR-9017](../decisions/9017-template-tooling-and-its-tests-are-template-owned.md))
and shed on configuration.

To add a variant, append a `MypyVariant` to `VARIANTS` in that file, with a `reason`
that starts with the issue number. The current variants are:

- `subclassing-any-off`: `disallow_subclassing_any = false` (#1299).
- `doit-follow-untyped-imports`: `follow_untyped_imports = true` on the `doit.*`
  override (#1301).
- `tests-as-package`: `explicit_package_bases = true`, `mypy_path = "src"` and
  `ignore_missing_imports = true`, which model `tests/` as a package where bare-name
  helper imports resolve to `Any`, so a shipped test that returns one fails
  `no-any-return` (#1351).

### Action pinning and workflow permissions

**Every external action is pinned to a commit SHA**, with a `# vX.Y.Z` comment so the
file stays readable:

```yaml
- uses: actions/checkout@3d3c42e5aac5ba805825da76410c181273ba90b1 # v7.0.1
```

A major tag such as `@v7` is a moving pointer the publisher can re-aim at any commit, so
`uses: some/action@v7` is a standing instruction to run whatever they decide to put
there. A 40-character SHA is not re-pointable. Dependabot is configured for the
`github-actions` ecosystem, so pins are bumped through a reviewable PR rather than
changing silently — that trade is the point, and it is why pinning does not mean falling
behind.

First-party `actions/*` are pinned too. "GitHub publishes it" is not a security boundary,
and exempting them would leave most of the surface unpinned for no gain.

**One deliberate exemption:** `pypa/gh-action-pypi-publish@release/v1`. PyPA documents
that branch as the supported reference for trusted publishing and ships security fixes to
it, and the workflows using it hold `id-token: write`. The exemption and its reason live
in `PINNING_EXEMPT` in `tests/test_workflow_action_pinning.py`, which fails if it is ever
added to without a reason or left in place after the action stops being used.

**Permissions are least-privilege, and write is never reachable from a pull request.** A
same-repo PR branch runs its own code; if a write-capable `GITHUB_TOKEN` is in scope,
that code can use it — and workflow-scope `permissions:` apply to every trigger,
including `pull_request`. So a job needing write declares it at *job* scope and gates
itself on `github.event_name == 'push'`. `benchmark.yml` is the worked example: a
read-only `benchmark` job that runs everywhere, and a `store` job holding the only write
grant, gated on pushes to main.

`tests/test_benchmark_workflow.py` and `tests/test_workflow_action_pinning.py` enforce
both properties.

### Coverage Requirements

- **Enforced thresholds**: `fail_under` under `[tool.coverage.report]` (the package and `tools/`
  together) and `fail_under` under `[tool.package_coverage]` (the package alone), both in
  `pyproject.toml`
- **Measured scope**: `package_name` **and** `tools/` for the first, `package_name` for the second
- **Artifacts**: Upload HTML coverage reports for review
- **Integration**: Use Codecov or similar service for tracking

#### What the gate measures, and why

The gate covers `tools/` as well as the package. `src/package_name/` is the skeleton every
downstream project deletes and replaces; `tools/` is the code that runs releases, creates PRs and
blocks dangerous commands. Gating only the package produced a healthy-looking number over ~66
statements while several thousand statements of tooling went unmeasured.

The threshold is deliberately set to what the codebase actually achieves rather than to an
aspirational number pointed at the wrong target. **Ratchet it upward** as tooling coverage
improves; treat lowering it as a change that needs justification in the PR.

#### The package gate

The combined number is dominated by `tools/`, so it can pass with no package coverage at all
(#1527). A second check reads the same coverage data and reports the package alone:
`tools/package_coverage.py` runs `coverage report` with `--include` for the package and
`--fail-under` for its threshold. The package is the `packages` entry of
`[tool.hatch.build.targets.wheel]`, so a renamed package needs no second setting.

- **Threshold**: `fail_under` under `[tool.package_coverage]` in `pyproject.toml`. A project that
  sets none gets the script's default. It lives outside `[tool.coverage.*]` because coverage
  warns about keys it does not know. A value that is not a number from 0 to 100 fails the check.
- **Where it runs**: `doit code_coverage` runs it after the combined run, and the `coverage` job in
  `ci.yml` runs it right after the tests. Neither runs the tests a second time. In CI it runs even
  when the combined gate failed, so one run reports both.
- **It cannot pass on nothing**: it fails when there is no coverage data, or when no package file
  was measured.

The two gates are independent: either one failing fails `doit code_coverage` and CI.

One directory is omitted: `tools/pyproject_template/`. It is the template's own management
suite, deleted by both spawn routes, so leaving it in scope measured code downstream that is
never tested there — which put a spawned project 19 points under the gate (#731). Its tests
still run in template CI. Nothing else is omitted.

#### Template vs downstream

`cleanup --setup` / `--all` deletes `tools/pyproject_template/`, so the two shapes once measured
different code and reported different numbers.

**They no longer do.** #731 omitted that directory from the gate precisely so both shapes measure
the same statements with the same tests: a spawned project now sees the number this repository
sees, rather than one 19 points lower that it had no way to raise. There is one figure to track,
not two.

Run `doit code_coverage` for the current value. The gate is `fail_under` in `pyproject.toml`, and CI fails below it.

Statement counts and percentages are deliberately **not** quoted here. They move with every merge:
the figures this section used to carry were stale within days, and a number in prose that no test
reads is a number that will be wrong (#754). `pyproject.toml` holds the threshold, `doit code_coverage`
reports the measurement, and both are checked.

#### Keep coverage hermetic

These figures are reproducible on any machine. They were not always: tests reached
`setup_repo._check_token_permissions()` through the *real* `gh auth status`, so the branch that
runs depended on the developer's GitHub auth state — a machine holding a fine-grained PAT
measured 34 more covered statements than CI did, a 0.54pp swing.

When a test reaches an interactive or shell-dependent function only incidentally, the gate stops
being reproducible and a tight threshold becomes unreliable. Mock the subprocess or the input and
cover the branches deliberately.

Shedding `tools/pyproject_template/` *raises* the measured percentage, so a consumer inherits a
gate that already passes — one threshold holds in both shapes and `cleanup` needs no
coverage-specific rewrite. A downstream project that wants a
stricter gate over its own code raises `fail_under` under `[tool.package_coverage]`. Leave
`source` alone: narrowing it to the package would drop the gate on `tools/`, and the package gate
already covers the package.

**Example pytest configuration in `pyproject.toml`:**
```toml
[tool.pytest.ini_options]
testpaths = ["tests"]
python_files = ["test_*.py"]
python_classes = ["Test*"]
python_functions = ["test_*"]
addopts = [
    "--cov=src",
    "--cov-report=term-missing",
    "--cov-report=html",
    "--cov-report=xml",
]
# The threshold is `fail_under` under [tool.coverage.report]; pytest-cov reads it from there.
```

### PR Comments

This project does **not** post coverage comments on PRs, and no workflow here uses a
coverage-comment action. Coverage is reported by `doit code_coverage` locally and by the CI job's
output; the gate is `fail_under` in `pyproject.toml`.

If you add one to your own project, pin it to a commit SHA like every other external action — see
[Action pinning](#action-pinning-and-workflow-permissions). A previous version of this page
suggested `py-cov-action/python-coverage-comment-action@v3`, which was both unused here and
unpinned (#772).

Related: PRs no longer receive an automated benchmark regression comment either — that required
`contents: write` on the pull-request path and was removed with it. The benchmark still runs and
uploads its JSON.

## Local Development Workflow

### Running Tests Locally

```bash
# Run all tests
doit code_test

# Run specific test file
uv run pytest tests/test_config.py

# Run specific test
uv run pytest tests/test_config.py::test_load_config

# Run with verbose output
uv run pytest -v

# Run with coverage
doit code_coverage

# Generate HTML coverage report
uv run pytest --cov=src --cov-report=html
xdg-open htmlcov/index.html  # Open in browser
```

### Quality Checks

```bash
# Format code
doit code_format

# Check formatting (CI mode)
doit code_format_check

# Lint code
doit code_lint

# Type check
doit code_type_check

# Run all quality checks
doit code_check
```

### Coverage Analysis

```bash
# Run with coverage
doit code_coverage

# View coverage report
xdg-open tmp/htmlcov/index.html

# Check coverage threshold (pytest-cov applies `fail_under` from pyproject.toml)
pytest --cov=src
```

## Validation and Checks

### Pre-commit Integration

The template includes pre-commit hooks that run automatically:

```bash
# Install hooks
doit pre_commit_install

# Run manually on all files
doit pre_commit_run

# Update hook versions
uv run pre-commit autoupdate
```

**Hook stages in `.pre-commit-config.yaml`:**

**Pre-commit stage** (runs on every `git commit`):

| Hook | Purpose |
|------|---------|
| `trailing-whitespace` | Remove trailing whitespace |
| `end-of-file-fixer` | Ensure files end with a newline |
| `check-yaml` | Validate YAML syntax |
| `check-added-large-files` | Prevent large files from being committed |
| `check-toml` | Validate TOML syntax |
| `check-merge-conflict` | Detect merge conflict markers |
| `detect-private-key` | Prevent private keys from being committed |
| `ruff` | Lint and auto-fix Python code |
| `ruff-format` | Format Python code |
| `mypy` | Type checking (`doit code_type_check`: `src/`, `tools/`, `tests/`; options in `[tool.mypy]`) |
| `bandit` | Security scanning (skipped if not installed) |
| `codespell` | Spell checking |
| `actionlint` | Lint GitHub Actions workflow files (extra runner labels in `.github/actionlint.yaml`) |
| `check-branch-name` | Enforce branch naming convention |
| `generate-doc-toc` | Update documentation TOC when docs change |
| `no-commit-to-main` | Prevent direct commits to main branch |
| `no-local-config` | Prevent committing local config files |
| `protect-dynamic-version` | Protect `dynamic = ["version"]` in `pyproject.toml` |
| `uv-lock-check` | Validate `uv.lock` is in sync with `pyproject.toml` when `pyproject.toml` is staged |

**Commit-msg stage** (validates commit messages):

| Hook | Purpose |
|------|---------|
| `conventional-pre-commit` | Enforce conventional commit format |

**No post-merge / post-checkout stage.** Earlier versions ran `uv-sync-on-pull` and
`uv-sync-on-checkout` here, auto-running `uv sync --all-extras --dev` whenever `uv.lock` changed
after a `git pull` or branch switch. Removed in #1033: `pre-commit` reads `.pre-commit-config.yaml`
from whatever is checked out, so a `post-merge`/`post-checkout` hook — ours or one an untrusted
branch supplies in its own copy of the file — ran before anyone had reviewed that branch. `doit
pre_commit_install` now uninstalls both hook types from repos that installed them before this
change. `doit code_check` and `doit code_test` warn instead, without failing, when `uv.lock` has drifted from
the installed environment — see `tools/doit/base.py::warn_if_env_drifted`.

### Continuous Integration Checklist

Before pushing to CI:
- [ ] Run `doit code_format` to format code
- [ ] Run `doit code_lint` to check for issues
- [ ] Run `doit code_type_check` to verify types
- [ ] Run `doit code_test` to ensure tests pass
- [ ] Run `doit code_coverage` to check coverage threshold
- [ ] Run `doit docs_build` to verify the documentation build succeeds
- [ ] Review changes and commit messages

## Testing Best Practices

### Test Organization

```
tests/
├── unit/           # Unit tests (fast, isolated)
│   ├── test_config.py
│   ├── test_utils.py
│   └── test_models.py
├── integration/    # Integration tests (slower, with dependencies)
│   ├── test_api.py
│   └── test_database.py
├── fixtures/       # Test data and fixtures
│   └── sample_config.json
└── conftest.py     # Shared pytest fixtures
```

### Writing Good Tests

```python
import pytest
from myproject import Config, ConfigError

@pytest.fixture
def temp_config_file(tmp_path):
    """Create a temporary config file."""
    config_file = tmp_path / "config.json"
    config_file.write_text('{"key": "value"}', encoding="utf-8")
    return config_file

def test_config_load_success(temp_config_file):
    """Test successful config loading."""
    config = Config.load(str(temp_config_file))
    assert config.get("key") == "value"

def test_config_load_file_not_found():
    """Test config loading with missing file."""
    with pytest.raises(ConfigError, match="not found"):
        Config.load("nonexistent.json")

@pytest.mark.parametrize("value,expected", [
    ("true", True),
    ("false", False),
    ("1", True),
    ("0", False),
])
def test_parse_bool(value, expected):
    """Test boolean parsing with various inputs."""
    assert parse_bool(value) == expected
```

### Mocking External Dependencies

```python
from unittest.mock import Mock, patch
import pytest

def test_api_call_success():
    """Test successful API call."""
    with patch("requests.get") as mock_get:
        mock_get.return_value.json.return_value = {"status": "ok"}
        mock_get.return_value.status_code = 200

        result = fetch_data("https://api.example.com/data")
        assert result["status"] == "ok"
        mock_get.assert_called_once_with("https://api.example.com/data")

def test_api_call_failure():
    """Test API call failure handling."""
    with patch("requests.get") as mock_get:
        mock_get.side_effect = ConnectionError("Network error")

        with pytest.raises(APIError, match="Network error"):
            fetch_data("https://api.example.com/data")
```

## Examples

### Running Specific Tests

```bash
# Run all tests in a file
pytest tests/unit/test_config.py

# Run a specific test class
pytest tests/unit/test_config.py::TestConfigManager

# Run a specific test method
pytest tests/unit/test_config.py::TestConfigManager::test_load_config

# Run tests matching a pattern
pytest -k "test_config"

# Run tests with markers
pytest -m "slow"  # Run only tests marked as slow
pytest -m "not slow"  # Skip slow tests
```

### Coverage Analysis

```bash
# Generate coverage report
doit code_coverage

# View HTML coverage report
xdg-open tmp/htmlcov/index.html

# Check specific module coverage
pytest --cov=src/myproject/config --cov-report=term-missing

# Generate XML coverage for CI
pytest --cov=src --cov-report=xml
```

### Testing Multiple Python Versions

Using `tox`:

```ini
# tox.ini
[tox]
envlist = py312,py313,py314

[testenv]
deps =
    pytest
    pytest-cov
commands = pytest {posargs}
```

```bash
# Run tests on all environments
tox

# Run on specific environment
tox -e py314
```

## Merge Gate Workflow

The repository uses a merge gate to ensure PRs are only merged after explicit approval.

### How It Works

The merge gate is implemented in `.github/workflows/merge-gate.yml`:

```yaml
name: Merge Gate

on:
  pull_request:
    branches: [main]
    types: [opened, labeled, unlabeled, synchronize, reopened]

jobs:
  require-label:
    runs-on: ubuntu-latest
    steps:
      - name: Check for ready-to-merge label
        run: |
          if [[ "${{ contains(github.event.pull_request.labels.*.name, 'ready-to-merge') }}" != "true" ]]; then
            echo "::error::PR requires 'ready-to-merge' label before merging"
            exit 1
          fi
```

### The `ready-to-merge` Label

This label is a **pure merge gate** - it signals that a PR is approved for merge but does not trigger additional CI runs. The default CI matrix provides sufficient coverage.

**When to add the label:**
- All CI checks have passed
- Code review is complete and approved
- All review feedback has been addressed

**Adding the label:**
```bash
# Via GitHub CLI
gh pr edit <PR-NUMBER> --add-label "ready-to-merge"

# Or via GitHub web UI: PR page → Labels → ready-to-merge
```

### The `full-matrix` Label

Use this label to trigger comprehensive compatibility testing across all supported Python versions:

**When to use:**
- Changes that might affect Python version compatibility
- Preparing a release
- Investigating compatibility issues reported by users

```bash
# Add full-matrix label for comprehensive testing
gh pr edit <PR-NUMBER> --add-label "full-matrix"
```

Adding the label triggers the dedicated `.github/workflows/ci-full-matrix.yml`
workflow. That workflow is a thin dispatcher: it fires only on the `labeled`
event, confirms the label name is `full-matrix`, and then calls `ci.yml` via
`workflow_call` with `full_matrix: true` and `all_os: true`. The main `ci.yml` no longer fires on
label events itself, which keeps the per-PR `CI` check from being duplicated
every time a label is added to a PR.

### Branch Protection Integration

New projects get a ruleset on `main` that requires both checks, applied by the
setup wizard or `manage.py repo` (see
[GitHub Repository Settings](github-repository-settings.md#branch-protection-rulesets)).
To configure it by hand:

1. Go to **Settings** → **Rules** → **Rulesets**
2. Select or create the ruleset for `main`
3. Enable **Require status checks to pass**
4. Add `require-label` and `ci-complete` (job ids, not workflow names)

This ensures PRs cannot be merged until:
- The `ready-to-merge` label is present (`require-label`)
- All CI jobs pass (`ci-complete`, which needs every CI job)

### Interaction with Approval Workflows

The merge gate works alongside GitHub's approval requirement:

| Check | Type | Purpose |
|-------|------|---------|
| Approvals | GitHub built-in | Ensures code review is complete |
| CI checks | GitHub Actions | Tests the oldest and newest Python versions (Linux on both, Windows on the newest) |
| Merge gate | Custom workflow | Explicit "ready" signal via label |

**Recommended merge flow:**

```
PR opened → CI runs → Review/Approval → Add ready-to-merge label → Merge
```

**Optional full compatibility check:**

```
PR opened → CI runs → Add full-matrix label → Full CI runs (every supported version) → Review → Add ready-to-merge → Merge
```

## Property-Based Testing

### What Is Property-Based Testing?

Property-based testing verifies *invariant properties* of your code by feeding it hundreds of randomly generated inputs rather than a handful of hand-picked examples. If a property holds for every input the framework can dream up, you gain much higher confidence than example-based tests alone.

This project uses [Hypothesis](https://hypothesis.readthedocs.io/) for property-based testing.

### When to Use Property-Based Tests

| Good fit | Not a good fit |
|----------|----------------|
| Pure functions with clear contracts (validators, formatters, parsers) | Tests that require complex external state (databases, APIs) |
| Functions whose output must satisfy invariants (e.g., "always lowercase") | Behaviour that depends on side effects or ordering |
| Edge-case-heavy logic (string processing, numeric conversions) | Simple CRUD with no transformation logic |

### Writing Property Tests

```python
import pytest
from hypothesis import given, example
from hypothesis import strategies as st

@pytest.mark.property
@given(name=st.text(min_size=1))
@example("edge-case-value")
def test_output_is_always_lowercase(name: str) -> None:
    result = normalize(name)
    assert result == result.lower()
```

**Key decorators and strategies:**

| Element | Purpose |
|---------|---------|
| `@given(...)` | Declares the randomly generated inputs |
| `@example(...)` | Pins a specific input that must always be tested |
| `st.text()` | Generates arbitrary Unicode strings |
| `st.from_regex(r"...")` | Generates strings matching a regular expression |
| `st.integers()`, `st.floats()` | Numeric strategies |
| `@pytest.mark.property` | Custom marker to select/deselect property tests |

### Hypothesis Profiles

Two profiles are configured in `tests/conftest.py`:

| Profile | `max_examples` | `deadline` | Used when |
|---------|---------------|------------|-----------|
| `default` | 200 | Hypothesis default | Local development |
| `ci` | 50 | 500 ms | GitHub Actions CI |

The CI workflow sets `HYPOTHESIS_PROFILE: ci` so property tests run faster in pipelines.

### Running Property Tests

```bash
# Run only property tests
uv run pytest -m property -v

# Run with a specific seed for reproducibility
uv run pytest -m property --hypothesis-seed=12345

# Run with more examples locally
HYPOTHESIS_PROFILE=default uv run pytest -m property -v
```

### Debugging Failures

When a property test fails, Hypothesis prints the **minimal failing example**. To reproduce:

1. Copy the seed from the failure output (e.g., `--hypothesis-seed=98765`)
2. Re-run: `uv run pytest tests/template/test_properties.py --hypothesis-seed=98765 -v`
3. Hypothesis will reproduce the exact same sequence of inputs

Hypothesis also stores failing examples in a `.hypothesis/` directory (git-ignored) so they are replayed automatically on the next run.

## Mutation Testing

### What Is Mutation Testing?

Mutation testing evaluates the effectiveness of your test suite by introducing small changes (mutations) to your source code and checking whether the tests detect them. Each mutation represents a potential bug -- if your tests catch it (a "killed" mutant), that area is well tested. If they don't (a "survived" mutant), your tests may have a gap.

This project uses [mutmut](https://mutmut.readthedocs.io/) for mutation testing.

### Running Locally

```bash
# Run mutation testing (generates results and prints summary)
doit code_mutate

# View text results again without re-running
uv run mutmut results

# List every mutant with its status, killed ones included
uv run mutmut results --all true
```

`uv run mutmut results`, the last action of `doit code_mutate`, lists only the mutants the tests did not kill. `--all true` adds the killed ones. Neither prints a mutation score. The weekly CI run works the score out from the full list (see [CI Schedule](#ci-schedule)).

### Which Tests Run

mutmut does not run all of `tests/`. It copies `src/`, `tests/`, `pyproject.toml` and `uv.lock` into `mutants/` (git-ignored) and runs the tests there. A test that imports `tools` or reads any other file in the repository fails in that copy. mutmut passes `-x` to pytest, so the first such failure stops the run before any mutant is checked (#873).

`pytest_add_cli_args_test_selection` in `[tool.mutmut]` therefore lists only the tests that exercise `src/`. When you add a test file that imports the package, add it to that list. `tests/test_mutmut_config.py` fails until you do. It also fails if a listed file imports a module that mutmut does not copy, or no longer exists, and (a static scan, so a heuristic) if a listed file reads a repository file mutmut does not copy. A selected test that needs a data file gets it through `also_copy` in `[tool.mutmut]`, listing the narrowest directory that holds the file (#1272). mutmut 3.8 cannot copy a file entry whose parent directory it does not create, so a file under a subdirectory crashes the run before any test; a top-level file works, and `tests/test_mutmut_config.py` rejects the subdirectory case (#1275). The benchmarks in `tests/benchmarks/` are left out on purpose: they time the package and assert nothing, so they cannot kill a mutant.

### Memory Limit

A mutant can turn a loop into one that allocates without end. mutmut limits the CPU time of a mutant, not its memory, so such a mutant used up the memory of a CI runner and of a developer machine (#1553). `tests/conftest.py` therefore limits the address space (`RLIMIT_AS`) of every process that tests a mutant to 2 GB. A mutant that reaches it fails with `MemoryError` and counts as killed.

- The limit acts only when `mutmut` is in `sys.modules` while `conftest.py` loads, which holds in each process mutmut tests a mutant in, whichever `process_isolation` it uses. A plain `pytest` run is never limited.
- It never loosens a stricter limit already set, and it does nothing where the `resource` module is missing (Windows) or the system refuses the limit (macOS may).
- `MUTATION_MEMORY_LIMIT_MB` sets it in whole megabytes; `0` switches it off. An empty variable means the default. Any other value stops the run with an error naming the variable.
- The limit counts reserved address space, not memory in use. A project that uses numpy or many threads may need a higher value. Set the variable in the environment of `doit code_mutate` and of the `Run mutmut` step of `mutation.yml`. A project merges `tests/conftest.py` by hand, so a sync does not bring the block in (see [Consumer Notes](../template/consumer-notes.md)).
- It also applies to mutmut's stats run, so a suite that needs more than the limit stops there, before any mutant is checked.

`tests/test_mutation_memory_limit.py` proves the limit stops an allocation in a child process under a 512 MB limit, with an upper bound of 1 GB on what it allocates.

### Tests That Fail Under mutmut

mutmut runs every selected test on its rewritten copy of the package before it checks any mutant, and stops the whole run when one fails there (`failed to collect stats. runner returned 1`). It wraps each function of the package in a trampoline (the `mutmut.mutation.trampoline` module) that calls the original or a mutant. A test that passes in `ci.yml` can therefore fail on the rewritten code while the package is correct. These kinds of test do:

- A test that asserts a call stack or the caller's frame: the caller of a wrapped function is the trampoline, not the test.
- A test that asserts the file a warning is attributed to (`warnings.warn(..., stacklevel=N)` counts frames, and the trampoline is one more).
- A test that lists the public names of a module: the rewritten module has names that mutmut adds.

A test allows for the wrapper without weakening its normal run. The frame to skip is in the file of `sys.modules.get("mutmut.mutation.trampoline")`; that module is not loaded in a normal run, so `sys.modules.get` returns `None` there and nothing is skipped:

```python
import sys

trampoline = sys.modules.get("mutmut.mutation.trampoline")
skip = getattr(trampoline, "__file__", None)
frame = sys._getframe(1)
while frame.f_code.co_filename == skip and frame.f_back is not None:
    frame = frame.f_back
```

For the names of a module, ignore the names mutmut adds: `MutantDict`, `mutants_<function>__mutmut`, `x_<function>__mutmut_<N>` and `x_<function>__mutmut_orig` (measured on mutmut 3.10.0 with `dir()` of a rewritten module; the `_mutmut_*` ones are private). Or leave the test out of `pytest_add_cli_args_test_selection` when it checks nothing about the code mutmut mutates. The [pull request check](#pull-request-check) shows such a failure before the merge, not only in the weekly run.

### Interpreting Results

| Term | Meaning |
|------|---------|
| **Killed** | A mutation was detected by the test suite -- good coverage |
| **Survived** | A mutation was NOT detected -- potential test gap |
| **Timeout** | The mutation caused the tests to hang -- typically counted as killed |
| **Suspicious** | The mutation caused an unexpected result -- review manually |

The **mutation score** is the percentage of mutants killed out of total mutants generated. A higher score indicates a more thorough test suite. There is no enforced threshold -- use the score as a guide to identify areas that need better test coverage.

### Accepting Equivalent Mutants

A survivor the `mutation-triage` skill judges equivalent (no input tells it from the original) is recorded in `.config/mutation-accepted.toml`, so the tracking issue stops listing it (#1398). The template ships the file with only a commented-out example; a project adds its entries above or below it. With no entry, or no file, every survivor counts.

```toml
[[accepted]]
module = "package_name.exporters"
function = "xǁJsonLinesExporterǁexport"
reason = "Python's codec lookup is case-insensitive, so UTF-8 and utf-8 open the same codec."
diff = '''
-        with self.path.open("a", encoding="utf-8") as handle:
+        with self.path.open("a", encoding="UTF-8") as handle:
'''
```

- `module` and `function` are the mutant's name without the trailing `__mutmut_N`. For a method, `function` is `xǁClassǁmethod`.
- `diff` holds the `-` and `+` lines of `uv run mutmut show <name>`. Each line is compared with its prefix kept and the surrounding whitespace stripped, in order. The `---`, `+++` and `@@` lines are ignored. The match uses the diff and not the mutant's number, because mutmut renumbers a function's mutants when its code changes. An entry therefore keeps matching its mutant when the function is edited elsewhere, and stops matching it when the mutated line itself changes.
- `reason` is required and may not be blank. An entry without one, or with a missing, empty or wrongly typed field, or a `diff` with no changed line, makes `tools/mutation_issue.py` exit 1 with a message naming the file and the entry, before it calls `gh`.
- An entry that matches no survivor is stale. It never keeps the issue open. It is listed in the issue body, in the closing comment and in a `::warning::` line of the `report` job's log. Remove or fix it.
- The score still counts an accepted survivor as not killed. The issue names how many survivors are accepted, beside the score and in a bullet of its own.
- A survivor with no diff in the artifact, for instance because `mutmut show` failed for it, is never accepted. The issue says how many survivors could not be checked.

`# pragma: no mutate` is the other way to silence a mutant, and it silences every mutant on that line. Use it only when all of them are equivalent. The allowlist accepts one mutant and keeps its reason and diff in one reviewable file.

### CI Schedule

Mutation testing runs weekly in CI (Sunday midnight UTC) via the `.github/workflows/mutation.yml` workflow. It is informational: it does not block merges, and surviving mutants do not fail it. A run that cannot test the mutants at all does fail, and its **Mutation results** step prints mutmut's log. Until #873 the workflow ignored mutmut's exit code, and it stayed green through months of runs that checked no mutant.

The **Mutation results** step lists the mutants the tests did not kill, counts the mutants of each status and prints the mutation score. The counts and the score also appear in the run's summary, at the top of its page in the Actions tab, so you need not open the log. Until #878 the run showed only the surviving mutants, and gave no killed count or score. After it writes the log and the summary, the step fails when `mutmut results` itself failed (its error is printed), or when no mutant is `killed`, `survived` or `timeout`, the statuses that say a test ran (#1518). A run that kills every mutant, or is cut short after some, passes. When `Run mutmut` already failed, the step adds no error of its own.

Results are uploaded as the `mutation-results` artifact with 90-day retention. It holds `mutmut-results.txt`, which lists every mutant with its status, killed ones included, and `mutmut-diffs.txt`, the `mutmut show` output of each `survived` and `no tests` mutant, gathered by the **Gather survivor diffs** step. You can also trigger the workflow manually from the Actions tab using the `workflow_dispatch` event.

After a successful run, the `report` job runs `tools/mutation_issue.py` on the downloaded artifact (#1352). It keeps one open issue titled `🧬 Surviving mutants from the weekly mutation run`, labeled `automated` and `needs-triage`, that lists the mutants with status `survived` or `no tests`, with the score, the run URL and the date. Later runs update that issue and comment on it. The `report` job runs the script with `uv run --no-project`, so it installs no dependency and runs no project code. A survivor listed in `.config/mutation-accepted.toml` does not count as such a mutant (see [Accepting Equivalent Mutants](#accepting-equivalent-mutants)). A run whose only survivors are accepted ones comments on the issue and closes it, as does a run with no survivor, and both do nothing when no issue is open. An empty or missing results file changes nothing. A listing in which no mutant is `killed`, `survived` or `timeout`, such as all `not checked`, changes nothing either, unless it lists unaccepted survivors. A run whose `mutate` job failed skips `report`. Triage the listed mutants with the `mutation-triage` skill. `issues: write` is granted to `report` only.

### Pull Request Check

`.github/workflows/mutation-start.yml` runs `tools/mutation_start_check.py` on a pull request (#1547), so a selected test that fails on mutmut's rewritten code shows there and not in the weekly run. It runs only when the change can matter: its `paths:` filter lists `src/`, the tests in `pytest_add_cli_args_test_selection`, the `also_copy` paths, `tests/conftest.py`, `pyproject.toml`, `uv.lock` and the check itself. `tests/test_mutation_start_workflow.py` fails when a path of `[tool.mutmut]` is missing from the filter, so add a path to both when you add one to `[tool.mutmut]`. A selected directory is listed as `<dir>/**`, not as the bare directory; a broader `<dir>/**` that covers an entry is accepted too, unless the filter has a `!` pattern.

The script uses only the mutmut command line, so it does not depend on the package's name and works after configuration renames the package. It runs `mutmut run` with a name that matches no mutant. mutmut generates the mutants, runs every selected test on the rewritten code, saves its stats and stops at the name having checked no mutant, so seeing that name in the output proves the selected tests passed. The script then runs one covered mutant to prove the run can check one.

| Outcome | Result |
| :--- | :--- |
| A selected test fails on the rewritten code | The check fails and prints the test output. |
| The project has no mutants to test (`mutmut results` lists none and mutmut says no test covers any) | The check skips and passes. |
| Mutants exist but no selected test covers one, or mutmut stops for another reason | The check fails and prints mutmut's output. |
| The mutant is `killed`, `survived`, `timeout` or `caught by type check` | The check passes. A survivor is a test gap for the weekly run, not a failure here. |

Run it locally with `uv run python tools/mutation_start_check.py`. It stops without deleting anything when a `mutants/` directory exists, because mutmut would reuse its old stats: remove the directory first.

The check is not a required status check. `ci-complete` and `require-label` are the only required ones in `.github/repo-settings.toml`, and `ci-complete` waits for `ci.yml` jobs only, so a failing check shows on the pull request without blocking the [merge gate](#merge-gate-workflow). Like the weekly run, it is informational.

## Benchmark Tracking

### Overview

Benchmark results are tracked historically using [benchmark-action/github-action-benchmark](https://github.com/benchmark-action/github-action-benchmark). This enables performance trend visualization and automatic regression detection across commits.

### How It Works

The `benchmark.yml` workflow runs on three triggers:

| Trigger | Behavior |
|---------|----------|
| **Push to `main`** | Runs the benchmarks, uploads the `benchmark-results` artifact, and stores the results on the `gh-benchmarks` data branch for long-term tracking |
| **Pull request** | Runs the benchmarks and uploads the `benchmark-results` artifact. Nothing is stored, and nothing is posted on the PR |
| **Manual dispatch** | Runs the benchmarks and uploads the artifact only |

Only pushes to `main` store results. The `store` job holds the workflow's only write permission (`contents: write`) and never runs for a pull request, so code from a PR never gets a write-capable token (#695).

If `tests/benchmarks/` does not exist or contains no `test_*.py` files, the workflow skips all benchmark steps and finishes successfully. This allows downstream projects generated from pyproject-template to enable the workflow incrementally without CI failures before any benchmark tests are written.

### The `gh-benchmarks` Branch

Benchmark data is stored in a dedicated `gh-benchmarks` branch, separate from the main codebase. The `store` job's "Create benchmark data branch" step creates it, as an orphan branch with one empty commit, on the first push to `main` after the workflow is enabled.

- **Data directory:** `dev/bench/` within the branch
- **Format:** JSON files with benchmark metrics over time
- **Purpose:** Serves as the data source for trend charts and regression detection

### Pull Requests

A pull request gets no benchmark comment or comparison. Its run uploads the `benchmark-results` artifact, kept for 90 days, which you can download from the workflow run to compare by hand. For a before-and-after number to put in a PR, use the local `doit benchmark_save` and `doit benchmark_compare` loop.

### Alert Threshold

The alert threshold is set to `110%`: an alert fires when a benchmark is more than 10% slower than the previous stored result. The check runs in the `store` job, so it applies only to pushes to `main`. With `comment-on-alert: true`, the action leaves an alert comment. `fail-on-alert` is not set, and it defaults to `false`, so an alert never fails the workflow. To adjust the threshold, edit the `alert-threshold` value in `.github/workflows/benchmark.yml`.

### GitHub Pages (Optional)

The `gh-benchmarks` branch can optionally serve a trend chart via GitHub Pages:

1. Go to **Settings** > **Pages**
2. Set the source branch to `gh-benchmarks`
3. Set the directory to `/ (root)`
4. The trend chart will be available at `https://<owner>.github.io/<repo>/dev/bench/`

This step is optional and not required for the core tracking functionality.

## Troubleshooting

### Coverage Below Threshold

**Symptom**: `pytest --cov=src` fails the `fail_under` threshold in `pyproject.toml`
**Fix**:
- Add tests for new/changed code paths
- Use `pytest --cov=src --cov-report=html` to see uncovered lines
- Review coverage report: `xdg-open tmp/htmlcov/index.html`

### Ruff/Format Failures

**Symptom**: Formatting or linting errors in CI
**Fix**:
- Run `doit code_format` locally to auto-format
- Run `doit code_lint` to see all violations
- Address violations or add exceptions to `pyproject.toml`

### Mypy Type Errors

**Symptom**: Type checking fails
**Fix**:
- Add proper type annotations
- Use `# type: ignore[error-code]` sparingly with explanatory comments
- Review mypy output for specific issues

### Tests Fail in CI but Pass Locally

**Symptom**: Tests pass locally but fail in CI
**Fix**:
- Check for environment-specific dependencies
- Ensure all test dependencies are in `pyproject.toml`
- Look for timing issues or race conditions
- Check for file system or path differences

### Pre-commit Hooks Too Slow

**Symptom**: Pre-commit hooks take too long
**Fix**:
- Run the slow hook on its own to see what it costs: `uv run pre-commit run <hook-id> --all-files`. Never skip hooks with `--no-verify`.
- Run tests manually before pushing
- Consider running only fast unit tests in pre-commit
- Move integration tests to CI only

## Related Documentation

- [Coding Standards](coding-standards.md)
- [Release Automation](release-and-automation.md)

---

[Back to Documentation Index](../TABLE_OF_CONTENTS.md)

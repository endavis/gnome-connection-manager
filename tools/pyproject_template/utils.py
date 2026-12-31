"""
Shared utilities for pyproject-template tools.
"""

import json
import os
import re
import shutil
import subprocess  # nosec B404  # subprocess is required to run git and gh
import sys
import tarfile
import urllib.request
import zipfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

try:
    import tomllib  # py311+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

# Template repository info
TEMPLATE_REPO = "endavis/pyproject-template"
TEMPLATE_URL = f"https://github.com/{TEMPLATE_REPO}"

# Where `check` leaves the downloaded template, and the file inside it that
# records which commit was reviewed.
#
# The directory is named by GitHub's archive root, which is
# `pyproject-template-<ref>` for the ref that was fetched. Since #779 the ref is
# always a resolved commit SHA (ADR-9020), so the name carries the reviewed
# commit and must never be hardcoded: `manage.py` looked for a fixed
# `pyproject-template-main` that no longer exists, which silently killed the
# whole check -> sync handoff (#805).
EXTRACTED_DIR = Path("tmp/extracted")
TEMPLATE_COMMIT_FILE = ".template_commit"
_ARCHIVE_ROOT_GLOB = "pyproject-template-*"

# A full commit SHA, as GitHub names archive roots and as `.template_commit`
# records them.
SHA_RE = re.compile(r"^[0-9a-f]{40}$", re.IGNORECASE)


def find_extracted_template(project_root: Path | None = None) -> Path | None:
    """Return the extracted upstream template directory, or None if absent.

    Located by glob rather than by a fixed name: the archive root is named for
    the commit that was fetched, so the name differs on every run (#805). When
    more than one is present -- an interrupted earlier run -- the most recently
    modified wins, which is the one the current check produced.
    """
    root = (project_root or Path.cwd()) / EXTRACTED_DIR
    if not root.is_dir():
        return None

    candidates = [path for path in root.glob(_ARCHIVE_ROOT_GLOB) if path.is_dir()]
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.stat().st_mtime)


def extracted_template_commit(template_dir: Path) -> str | None:
    """Return the commit SHA *template_dir* was extracted from, or None.

    Read from the directory name, so it names what is actually on disk rather
    than what a second API call thinks the ref points at now. Returns None when
    the suffix is not a full SHA -- an extract of a moving ref, which an older
    `resolve_template_ref` produced when it could not reach the API (#1026). A
    moving ref is not a sync point, so recording it would be worse than
    recording nothing.
    """
    prefix = _ARCHIVE_ROOT_GLOB.rstrip("*")
    name = template_dir.name
    if not name.startswith(prefix):
        return None
    suffix = name[len(prefix) :]
    return suffix if SHA_RE.match(suffix) else None


# Tests that are template-owned: they live in the template's own CI, are
# excluded from the drift checker, and are shed from downstreams by cleanup
# and by configure.py. All three consumers — check_template_updates.py,
# cleanup.py and configure.py — import this list; never hardcode it in any of
# them (ADR-9017).
#
# The membership test is whether the test's *target* survives configuration.
# Tests covering tools/doit/ and tools/hooks/ are deliberately absent: that
# code ships to the spawned project, runs there, and is measured by the
# coverage gate in pyproject.toml (#731).
TEMPLATE_OWNED_TEST_FILES: list[str] = [
    "tests/template/test_pyproject_template_main.py",
    "tests/template/test_check_template_updates.py",
    "tests/template/test_three_way.py",
    "tests/template/test_cleanup.py",
    "tests/template/test_repo_settings.py",
    "tests/template/test_setup_repo.py",
    "tests/template/test_bootstrap.py",
    "tests/template/test_bootstrap_terminal.py",
    "tests/template/test_utils.py",
    "tests/template/test_utils_properties.py",
    # Targets consumed by configuration: configure.py is shed by cleanup (it
    # does not remove itself, #1178), and README.template.md is renamed onto
    # README.md.
    "tests/template/test_configure_paths.py",
    "tests/template/test_configure_keeps_suite.py",
    "tests/template/test_configure_migration_steps.py",
    "tests/template/test_readme_split.py",
    "tests/template/test_downstream_test_retention.py",
    # Targets docs/template/migration.md, which cleanup sheds in both modes.
    "tests/template/test_migration_guide.py",
    # Targets configure.py and setup_repo.py, both shed by configuration.
    "tests/template/test_author_maintainer_split.py",
    # Targets configure.py and manage.py, both shed by configuration.
    "tests/template/test_configure_repo_identity.py",
    # Imports tools.pyproject_template to apply configure's rewrite (#1269).
    "tests/template/test_documented_paths_survive_configure.py",
    # Reads the template's own [tool.mypy] table and type-checks the shipped
    # tooling under variants of it; shed with the template config (#1305).
    "tests/template/test_mypy_config_variants.py",
    # Asserts the template-shipped CHANGELOG.md is placeholder-free; a project
    # legitimately fills its own changelog (#1313).
    "tests/template/test_changelog_placeholder.py",
    # Targets reset_changelog, called only by the shed wizards (#1315).
    "tests/template/test_changelog_reset.py",
    # Imports cleanup's deletion lists to check hook entries against them (#1407).
    "tests/template/test_precommit_entries_survive_cleanup.py",
    # Compares configure_placeholders with run_configure (#1405).
    "tests/template/test_configuration_routes_agree.py",
    # Cleans a scratch project with cleanup --all and runs the shipped doc tests (#1406).
    "tests/template/test_shipped_doc_tests_after_cleanup.py",
    # Configures a scratch project with run_configure and runs its CLI (#1419).
    "tests/template/test_cli_version_distinct_names.py",
    # Targets is_template_changelog_state, called only by configure.py (#1447).
    "tests/template/test_changelog_kept_on_reconfigure.py",
    # Simulates CRLF text mode against the configuration writers (#1288, #1447).
    "tests/template/test_configuration_writes_lf.py",
    # The hook ships, but its line limit is the template maintainers' budget; a
    # project that extends the hook must not fail CI on it (#1467, ADR-9019).
    "tests/template/test_hook_size_limit.py",
    # Generates projects with run_configure and cleanup, then runs their own checks (#1466).
    "tests/template/test_generated_project_checks.py",
]

# Project-managed exclude file: paths or globs of upstream files the downstream
# project intentionally does not adopt. `cleanup --all` records the paths it
# deletes here, so the sync check and the shipped doc tests agree on them (#1406).
SYNC_EXCLUDE_FILE = Path(".config/pyproject_template/sync-exclude.toml")

# The four non-test paths `cleanup --setup` deletes. Exact paths, never globs: the
# project keeps the rest of `docs/template/` and `tools/pyproject_template/` (#1415).
SETUP_REMOVED_PATHS = [
    "bootstrap.py",
    "tools/pyproject_template/setup_repo.py",
    "docs/template/new-project.md",
    "docs/template/migration.md",
]

# The glob `cleanup --all` records for the template suite. `compare_files` ignores
# exactly this exclusion for suite files that still exist in the project, so a stale
# suite installed by `bootstrap.py --sync` is still reported as drift.
SUITE_EXCLUDE_PATTERN = "tools/pyproject_template/*"

# The exact entry `cleanup --setup` records for `setup_repo.py`. Like the suite glob,
# `compare_files` ignores it for a copy that is present (`bootstrap.py --sync`
# reinstalls it). The other `--setup` entries keep their meaning, skip this file, even
# when the file is present.
SUITE_ONLY_EXCLUDES = frozenset({SUITE_EXCLUDE_PATTERN, "tools/pyproject_template/setup_repo.py"})


CHANGELOG_RESET_CONTENT = """# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]
"""


def reset_changelog(root: Path) -> None:
    """Write *root*/CHANGELOG.md as the header plus an empty ``## [Unreleased]``.

    A spawned project starts its own release history. Release sections copied
    from the template would survive ``cz changelog --incremental`` into the
    project's first generated release (#1315). ``configure.py`` calls this
    only while ``is_template_changelog_state`` says the changelog is still the
    template's (#1447); re-running configuration on a configured project keeps
    the project's own text. ``setup_repo.py`` reaches it through
    ``run_configure``, so the two paths cannot disagree. A missing CHANGELOG.md
    is created: the project wants one.
    """
    (root / "CHANGELOG.md").write_text(CHANGELOG_RESET_CONTENT, encoding="utf-8", newline="\n")


def is_template_changelog_state(root: Path) -> bool:
    """Return True when *root* is not configured yet, so its changelog is the template's.

    The signal is ``[project].name`` in ``pyproject.toml``: it is the literal
    placeholder ``package_name`` in the template and ``run_configure`` rewrites
    it to the PyPI name on the first run, so it survives no later run. It holds
    for the wizard, ``manage.py configure`` and a GitHub "use this template"
    copy alike. Call it before any replacement runs.

    Limit: a project whose PyPI name is literally ``package_name`` looks
    unconfigured forever. When in doubt, a missing or unparsable file or name
    returns False, keeping the project's text.
    """
    project = load_toml_file(root / "pyproject.toml").get("project")
    if not isinstance(project, dict):
        return False
    return project.get("name") == "package_name"


def remove_template_owned_tests(root: Path) -> list[Path]:
    """Delete the template-owned test files under *root*, returning what was removed.

    The single shedding implementation for every path that turns the template
    into a real project: ``configure.py`` calls this (``setup_repo.py`` through
    ``run_configure``), and ``cleanup --setup`` sheds the same list through ``SETUP_FILES``. That
    keeps ADR-9017's "single authoritative list" claim true in practice rather
    than only in the constant.

    Tests covering ``tools/doit/`` and ``tools/hooks/`` are deliberately kept:
    that code ships to the spawned project, runs there, and is measured by the
    coverage gate in ``pyproject.toml``. All three paths used to remove
    ``tests/template/`` wholesale, which left the spawned project failing its
    own coverage gate at 33.98% against a ``fail_under`` of 54 (#731).
    """
    removed: list[Path] = []
    for rel in TEMPLATE_OWNED_TEST_FILES:
        path = root / rel
        if path.is_file():
            path.unlink()
            removed.append(path)

    # Drop the package directory only if shedding emptied it. A project that
    # keeps tooling tests keeps the package they live in.
    template_tests_dir = root / "tests" / "template"
    if template_tests_dir.is_dir():
        survivors = [
            entry
            for entry in template_tests_dir.iterdir()
            if entry.name not in {"__init__.py", "__pycache__"}
        ]
        if not survivors:
            shutil.rmtree(template_tests_dir)

    return removed


# Files to update during placeholder replacement (single source of truth)
# Used by configure.py (setup_repo.py configures through it)
FILES_TO_UPDATE: tuple[str, ...] = (
    "pyproject.toml",
    "README.md",
    "LICENSE",
    "dodo.py",
    "mkdocs.yml",
    "AGENTS.md",
    "CHANGELOG.md",
    ".github/workflows/ci.yml",
    ".github/workflows/release.yml",
    ".github/workflows/testpypi.yml",
    ".github/workflows/breaking-change-detection.yml",
    ".github/CONTRIBUTING.md",
    ".github/SECURITY.md",
    ".github/CODE_OF_CONDUCT.md",
    ".github/CODEOWNERS",
    ".github/pull_request_template.md",
    ".claude/CLAUDE.md",
    ".claude/lsp-setup.md",
    ".envrc",
    ".pre-commit-config.yaml",
    ".vscode/launch.json",
)


# ANSI color codes
class Colors:
    RED = "\033[0;31m"
    GREEN = "\033[0;32m"
    YELLOW = "\033[1;33m"
    BLUE = "\033[0;34m"
    CYAN = "\033[0;36m"
    BOLD = "\033[1m"
    NC = "\033[0m"  # No Color


class Logger:
    """Simple logging utility with colored output."""

    @staticmethod
    def info(msg: str) -> None:
        print(f"{Colors.BLUE}i{Colors.NC} {msg}")

    @staticmethod
    def success(msg: str) -> None:
        print(f"{Colors.GREEN}✓{Colors.NC} {msg}")

    @staticmethod
    def warning(msg: str) -> None:
        print(f"{Colors.YELLOW}⚠{Colors.NC} {msg}")

    @staticmethod
    def error(msg: str) -> None:
        print(f"{Colors.RED}✗{Colors.NC} {msg}", file=sys.stderr)

    @staticmethod
    def step(msg: str) -> None:
        print(f"\n{Colors.CYAN}▸{Colors.NC} {msg}")

    @staticmethod
    def header(msg: str) -> None:
        print(f"\n{Colors.BOLD}{msg}{Colors.NC}")
        print("━" * 60)


def prompt(question: str, default: str = "") -> str:
    """Prompt user for input with optional default value."""
    if default:
        p = f"{Colors.CYAN}?{Colors.NC} {question} [{Colors.GREEN}{default}{Colors.NC}]: "
        response = input(p).strip()
        return response or default
    while True:
        response = input(f"{Colors.CYAN}?{Colors.NC} {question}: ").strip()
        if response:
            return response
        Logger.warning("This field is required. Please enter a value.")


def prompt_confirm(question: str, default: bool = False) -> bool:
    """Prompt user for yes/no confirmation."""
    if default:
        p = f"{Colors.CYAN}?{Colors.NC} {question} [{Colors.GREEN}Y{Colors.NC}/n]: "
        response = input(p).strip().lower()
        return response in ("", "y", "yes")
    else:
        p = f"{Colors.CYAN}?{Colors.NC} {question} [y/{Colors.GREEN}N{Colors.NC}]: "
        response = input(p).strip().lower()
        return response in ("y", "yes")


def validate_package_name(name: str) -> str:
    """Validate and convert to valid Python package name."""
    # Convert to lowercase and replace invalid characters with underscores
    package_name = re.sub(r"[^a-z0-9_]", "_", name.lower())
    # Remove leading/trailing underscores
    package_name = package_name.strip("_")
    # Ensure it doesn't start with a number
    if package_name and package_name[0].isdigit():
        package_name = f"_{package_name}"
    return package_name


def validate_pypi_name(name: str) -> str:
    """Convert to valid PyPI package name (kebab-case)."""
    # Convert to lowercase and replace invalid characters with hyphens
    pypi_name = re.sub(r"[^a-z0-9-]", "-", name.lower())
    # Remove leading/trailing hyphens
    pypi_name = pypi_name.strip("-")
    # Collapse multiple hyphens
    pypi_name = re.sub(r"-+", "-", pypi_name)
    return pypi_name


def validate_email(email: str) -> bool:
    """Basic email validation."""
    pattern = r"^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$"
    return bool(re.match(pattern, email))


def command_exists(command: str) -> bool:
    """Check if a command exists in PATH.

    Args:
        command: The command name to check for.

    Returns:
        True if the command exists and is executable, False otherwise.
    """
    # shutil.which honours PATHEXT, so it finds `gh.exe` where `which` does not exist.
    return shutil.which(command) is not None


def github_token() -> str | None:
    """Return a GitHub token for API calls, or None when none is available.

    `GITHUB_TOKEN` wins. Otherwise `gh auth token` is asked, since `gh` is
    already a project prerequisite: the unauthenticated API allows 60 requests
    an hour, and a drift check that runs out of them cannot pin the template to
    a commit (#1026).
    """
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        return token
    try:
        result = subprocess.run(
            ["gh", "auth", "token"],
            capture_output=True,
            text=True,
            timeout=10,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    token = result.stdout.strip()
    return token if result.returncode == 0 and token else None


def github_api_request(
    url: str, accept: str = "application/vnd.github.v3+json"
) -> urllib.request.Request:
    """Build a GitHub API request, authenticated whenever a token is available.

    Every API call in the management suite is built here, so one token covers
    the whole check -> sync flow. Building them by hand let two of the three
    drift from the token: `check` got past the rate limit and `sync` then
    recorded `commit_date = "unknown"` (#1027).
    """
    request = urllib.request.Request(url, headers={"Accept": accept})
    token = github_token()
    if token:
        request.add_header("Authorization", f"token {token}")
    return request


def get_git_config(key: str, default: str = "") -> str:
    """Get a git configuration value.

    Args:
        key: The git config key to retrieve (e.g., "user.name", "user.email").
        default: Default value to return if the key is not found.

    Returns:
        The config value if found, otherwise the default value.

    Notes:
        The unscoped ``git config <key>`` lookup merges system, global, and
        local config — but only when the current working directory is inside
        a git repository. When called from outside any repo (e.g. the
        bootstrap wizard running from ``~/src`` before the project checkout
        exists), the unscoped call exits non-zero even for keys that are set
        in ``~/.gitconfig``. This function retries with ``--global`` on
        failure so that ``user.name`` and ``user.email`` resolve from the
        user's global identity regardless of CWD (see #470). Keys that only
        exist locally (e.g. ``remote.origin.url``) fail both calls and fall
        through to ``default``, which is the correct behavior.
    """
    try:
        result = subprocess.run(
            ["git", "config", key],
            capture_output=True,
            text=True,
        )
        if result.returncode == 0:
            return result.stdout.strip()
        # Unscoped lookup failed — retry with --global so that globally
        # configured values (user.name, user.email) resolve even when the
        # CWD is not inside a git repository.
        global_result = subprocess.run(
            ["git", "config", "--global", key],
            capture_output=True,
            text=True,
        )
        if global_result.returncode == 0:
            return global_result.stdout.strip()
        return default
    except (subprocess.SubprocessError, FileNotFoundError):
        return default


def is_github_url(url: str) -> bool:
    """Check if URL is from github.com using proper URL parsing.

    This prevents URL manipulation attacks like 'https://evil.com/github.com/...'

    Args:
        url: The URL to check.

    Returns:
        True if the URL is from github.com, False otherwise.
    """
    try:
        parsed = urlparse(url)
        return parsed.netloc == "github.com" or parsed.netloc.endswith(".github.com")
    except Exception:
        return False


def parse_github_url(url: str) -> tuple[str, str]:
    """Parse a GitHub URL and extract owner and repository name.

    Handles both formats:
    - https://github.com/owner/repo
    - git@github.com:owner/repo.git

    Args:
        url: The GitHub URL to parse.

    Returns:
        Tuple of (owner, repo) or ("", "") if parsing fails.
    """
    if not url:
        return "", ""

    # Remove .git suffix if present
    if url.endswith(".git"):
        url = url[:-4]

    # Normalize SSH format to HTTPS for parsing
    if url.startswith("git@github.com:"):
        url = url.replace("git@github.com:", "https://github.com/")

    # Validate it's a GitHub URL
    if not is_github_url(url):
        return "", ""

    # Extract owner and repo from path
    parts = url.rstrip("/").split("/")
    if len(parts) >= 2:
        return parts[-2], parts[-1]

    return "", ""


def load_toml_file(path: Path) -> dict[str, Any]:
    """Load and parse a TOML file.

    Args:
        path: Path to the TOML file.

    Returns:
        Parsed TOML data as a dictionary, or empty dict if file doesn't exist
        or parsing fails.
    """
    if not path.exists():
        return {}
    try:
        with path.open("rb") as f:
            return tomllib.load(f)
    except (tomllib.TOMLDecodeError, OSError):
        return {}


def get_first_author(pyproject_data: dict[str, Any]) -> tuple[str, str]:
    """Extract the first author's name and email from pyproject.toml data.

    Args:
        pyproject_data: Parsed pyproject.toml data.

    Returns:
        Tuple of (name, email) or ("", "") if no author found.
    """
    return _first_person(pyproject_data, "authors")


def get_first_maintainer(pyproject_data: dict[str, Any]) -> tuple[str, str]:
    """Extract the first maintainer's name and email from pyproject.toml data.

    PEP 621 separates ``authors`` from ``maintainers`` because they diverge the
    moment a project is adopted, forked or handed over: the author wrote it, the
    maintainer answers for it now. A greenfield project sets only ``authors``,
    where both roles are the same person -- callers are expected to fall back to
    :func:`get_first_author` when this returns empty, which keeps that case
    behaving exactly as it did before the distinction existed (#787).

    Args:
        pyproject_data: Parsed pyproject.toml data.

    Returns:
        Tuple of (name, email) or ("", "") if no maintainer found.
    """
    return _first_person(pyproject_data, "maintainers")


def _first_person(pyproject_data: dict[str, Any], key: str) -> tuple[str, str]:
    """Return (name, email) of the first entry in ``[project].<key>``."""
    people = pyproject_data.get("project", {}).get(key, [])
    if not people:
        return "", ""
    person = people[0]
    return person.get("name", ""), person.get("email", "")


# Marker tokens follow the ``__FOO__`` convention used in prose files
# (README, CHANGELOG, docs, .github prose, .claude/CLAUDE.md). They are always
# replaced via a blind string substitution because the surrounding double
# underscores make collisions with real code/prose structurally impossible.
_MARKER_TOKENS: frozenset[str] = frozenset(
    {
        "__PACKAGE_NAME__",
        "__PYPI_NAME__",
        "__PROJECT_NAME__",
        "__GH_OWNER__",
        "__AUTHOR_NAME__",
        "__AUTHOR_EMAIL__",
        "__DESCRIPTION__",
        "__REPO_NAME__",
        "__REPO_URL__",
        "__REPO_SLUG__",
    }
)

# Literal placeholder tokens that must use word-boundary regex when applied to
# Python source so that identifier substrings (e.g. ``validate_package_name``,
# ``my_username``) are not accidentally rewritten. These are the tokens that
# collide with natural identifier-like substrings. Multi-word tokens such as
# ``Your Name`` do not need this guard because they cannot appear inside a
# Python identifier.
_IDENTIFIER_LITERALS: frozenset[str] = frozenset(
    {
        "package_name",
        "package-name",
        "username",
    }
)


# Files whose text shows code: a ``package_name`` that is the name of a key or
# an argument (``package_name = "x"``, ``version_option(package_name="x")``) is
# not the placeholder, so these keep the ``(?!\s*=)`` guard (#1519).
_CODE_SHOWING_SUFFIXES: frozenset[str] = frozenset({".py", ".md", ".toml"})


# ``package_name`` that is not followed by ``=``, so keys and arguments survive.
_PACKAGE_NAME_NOT_A_KEY = re.compile(r"package_name(?!\s*=)")


def update_file(filepath: Path, replacements: dict[str, str]) -> None:
    """Update file with string replacements.

    Three replacement modes are applied per ``(old, new)`` pair:

    1. **Marker tokens** (``__FOO__``): blind string replace. Markers cannot
       collide with real identifiers or prose, so no guarding is required.
    2. **Identifier-like literals in Python source** (``.py`` files only):
       word-boundary regex replace so that ``validate_package_name`` and
       similar identifier substrings survive.
    3. **Everything else**: blind string replace.

    The ``package_name`` literal is additionally guarded by ``(?!\\s*=)`` in
    ``.py``, ``.md`` and ``.toml`` files, the files whose text shows code. It
    keeps ``package_name`` where it is the name of a key or an argument, such as
    ``package_name = "x"`` or ``version_option(package_name="x")``, and still
    replaces the value after it (#1519). Markdown and TOML get no word boundary,
    so a name such as ``my_package_name`` there is still rewritten.

    Binary files are skipped silently.
    """
    if not filepath.exists():
        return
    try:
        content = filepath.read_text(encoding="utf-8")
        suffix = filepath.suffix
        is_python = suffix == ".py"
        shows_code = suffix in _CODE_SHOWING_SUFFIXES
        for old, new in replacements.items():
            if old in _MARKER_TOKENS:
                # Markers are unambiguous; blind replace.
                content = content.replace(old, new)
            elif is_python and old in _IDENTIFIER_LITERALS:
                # Word-boundary regex protects identifier substrings such as
                # ``validate_package_name`` or ``my_username`` from being
                # rewritten when the bare token appears elsewhere.
                if old == "package_name":
                    # Additional guard preserves kwargs/TOML-keys:
                    # ``package_name="value"`` and ``package_name = "value"``.
                    pattern = r"\bpackage_name\b(?!\s*=)"
                else:
                    pattern = rf"\b{re.escape(old)}\b"
                content = re.sub(pattern, new, content)
            elif shows_code and old == "package_name":
                # No word boundary here, but keys and arguments keep their name.
                content = _PACKAGE_NAME_NOT_A_KEY.sub(new, content)
            else:
                content = content.replace(old, new)
        filepath.write_text(content, encoding="utf-8", newline="\n")
    except UnicodeDecodeError:
        pass  # Skip binary files


def update_test_files(test_dir: Path, package_name: str) -> None:
    """Update test files with limited replacements.

    Only replaces package_name for imports (from package_name import),
    preserving placeholder string values used as test fixtures for
    placeholder detection tests.

    Args:
        test_dir: Path to the tests directory
        package_name: The actual package name to use in imports
    """
    if not test_dir.exists():
        return

    # Limited replacements - only for imports, not string values
    test_replacements = {
        "package_name": package_name,
    }

    for py_file in test_dir.rglob("*.py"):
        update_file(py_file, test_replacements)


def download_and_extract_archive(url: str, target_dir: Path) -> Path:
    """Download and extract a zip/tar archive from a URL."""
    archive_path = target_dir / "archive.tmp"

    Logger.info(f"Downloading from {url}...")
    try:
        urllib.request.urlretrieve(url, archive_path)  # nosec B310  # fixed GitHub https URL, no user-supplied scheme
    except Exception as e:
        Logger.error(f"Failed to download archive: {e}")
        sys.exit(1)

    # Extract into a staging directory and swap it in only once extraction has
    # succeeded, so a failed run never destroys the extract a previous check
    # left for `sync` to record (#1026).
    final_dir = target_dir / "extracted"
    extract_dir = target_dir / "extracted.tmp"
    if extract_dir.exists():
        shutil.rmtree(extract_dir)
    extract_dir.mkdir(parents=True, exist_ok=True)

    Logger.info("Extracting archive...")

    try:
        if zipfile.is_zipfile(archive_path):
            with zipfile.ZipFile(archive_path, "r") as zf:
                # Filter out dangerous paths
                for info in zf.infolist():
                    if info.filename.startswith("/") or ".." in info.filename:
                        continue
                    extracted_path = Path(zf.extract(info, extract_dir))
                    # zf.extract drops Unix modes; restore them so executable
                    # scripts stay executable (#1199).
                    mode = (info.external_attr >> 16) & 0o777
                    if mode and not info.is_dir():
                        extracted_path.chmod(mode)
        elif tarfile.is_tarfile(archive_path):
            with tarfile.open(archive_path, "r:*") as tf:
                # Filter out dangerous members
                safe_members = [
                    m
                    for m in tf.getmembers()
                    if m.name and not (m.name.startswith("/") or ".." in m.name)
                ]
                tf.extractall(extract_dir, members=safe_members)  # nosec B202  # members are filtered above to drop absolute and parent-relative paths
        else:
            raise ValueError("Unknown archive format")
    except Exception as e:
        Logger.error(f"Failed to extract archive: {e}")
        shutil.rmtree(extract_dir, ignore_errors=True)
        sys.exit(1)
    finally:
        if archive_path.exists():
            archive_path.unlink()

    if final_dir.exists():
        shutil.rmtree(final_dir)
    extract_dir.rename(final_dir)

    # If the archive contains a single top-level directory, return that
    contents = list(final_dir.iterdir())
    if len(contents) == 1 and contents[0].is_dir():
        return contents[0]
    return final_dir


class GitHubCLI:
    """Wrapper for GitHub CLI commands."""

    @staticmethod
    def run(
        args: list[str], check: bool = True, capture: bool = True
    ) -> subprocess.CompletedProcess[str]:
        """Run a gh command."""
        cmd = ["gh", *args]
        try:
            result = subprocess.run(
                cmd,
                check=check,
                capture_output=capture,
                text=True,
            )
            return result
        except subprocess.CalledProcessError as e:
            if capture:
                Logger.error(f"Command failed: {' '.join(cmd)}")
                if e.stderr:
                    print(e.stderr, file=sys.stderr)
            raise

    @staticmethod
    def api(endpoint: str, method: str = "GET", data: dict[str, Any] | None = None) -> Any:
        """Make a GitHub API call."""
        args = ["api", endpoint, "-X", method]
        if data:
            args.append("--input")
            args.append("-")

        result = subprocess.run(
            ["gh", *args],
            input=json.dumps(data) if data else None,
            capture_output=True,
            text=True,
            check=True,
        )

        if result.stdout:
            return json.loads(result.stdout)
        return None

    @staticmethod
    def is_authenticated() -> bool:
        """Check if gh is authenticated."""
        try:
            result = subprocess.run(
                ["gh", "auth", "status"],
                capture_output=True,
                text=True,
            )
            return result.returncode == 0
        except FileNotFoundError:
            return False

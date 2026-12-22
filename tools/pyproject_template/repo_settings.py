#!/usr/bin/env python3
"""
repo_settings.py - apply a project's committed GitHub repository settings.

Nothing is read from the template repository's live settings (ADR-9020, ADR-9034, #1487).
The values come from files committed in the project: ``.github/repo-settings.toml``
(general settings, security features, branch rules, CodeQL default setup, Pages source),
``.github/labels.yml`` (labels) and the dependabot workflow files (Actions event policy).

This module only starts ``uv run doit ...`` as a subprocess, so it stays
standard-library-only: ``bootstrap.py`` runs ``manage.py`` with a bare ``sys.executable``.
The work is done by ``doit repo_settings_sync``, ``doit repo_labels_sync`` and
``doit repo_actions_policy``.

These functions are used by both setup_repo.py (initial setup) and
manage.py (updating existing repositories).
"""

from __future__ import annotations

import os
import shutil
import subprocess  # nosec B404  # subprocess is required to run git and gh
import sys
from pathlib import Path

# Support running as script or as module
_script_dir = Path(__file__).parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from utils import GitHubCLI, Logger  # noqa: E402  # sys.path is set up above


def check_admin_access(repo_full: str) -> bool:
    """Check that the authenticated token has Administration access to *repo_full*.

    Every step in :func:`update_all_repo_settings` needs the repository's
    **Administration** permission: the repository-settings ``PATCH``, the
    ruleset ``POST``/``PUT`` calls, and the CodeQL default setup ``GET``/``PATCH``.
    Checking once up front with a single ``GET /repos/{owner}/{repo}`` call turns a
    token that lacks it into one clear message instead of a 403 on every later step (#1034).

    Args:
        repo_full: Full repository name (owner/repo)

    Returns:
        True if the token has admin access, False otherwise.
    """
    Logger.step("Checking repository access...")

    try:
        response = GitHubCLI.api(f"repos/{repo_full}")
    except subprocess.CalledProcessError as e:
        Logger.error(f"Could not read repository settings for {repo_full}")
        if e.stderr:
            print(f"  Error: {e.stderr.strip()}")
        return False

    has_admin = bool((response or {}).get("permissions", {}).get("admin"))
    if not has_admin:
        Logger.error(f"The authenticated token lacks Administration access to {repo_full}.")
        Logger.info("Every step below needs it (repository settings, rulesets, CodeQL setup).")
        Logger.info(
            "Fine-grained PAT / GitHub App: grant the 'Administration' repository "
            "permission (read and write)."
        )
        Logger.info("Classic PAT / OAuth app: the 'repo' scope ('public_repo' for public repos).")
        return False

    Logger.success("Repository access confirmed")
    return True


DEFAULT_LABELS_FILE = ".github/labels.yml"


def _run_doit(args: list[str], repo_full: str) -> int:
    """Run ``uv run doit <args>`` with ``GH_REPO`` set to *repo_full*; return its exit code."""
    result = subprocess.run(
        ["uv", "run", "doit", *args],
        env={**os.environ, "GH_REPO": repo_full},
        check=False,
    )
    return result.returncode


def sync_labels_from_file(
    repo_full: str, file: str = DEFAULT_LABELS_FILE, *, dry_run: bool = False
) -> bool:
    """Reconcile the repository's labels against *file* (create AND update).

    Runs ``uv run doit repo_labels_sync`` in the project's own environment. It runs as a
    subprocess, not an import, so this module stays standard-library-only. There is no
    fallback: when ``uv`` or *file* is missing the step fails and says so, because the
    template's live labels are no longer read (#1487).

    Args:
        repo_full: Full repository name (owner/repo), passed to ``gh`` as
            ``GH_REPO``.
        file: Path to the labels YAML file (default: ``.github/labels.yml``).
        dry_run: Print the planned label commands and change nothing.

    Returns:
        True if the reconcile succeeded, False otherwise.
    """
    Logger.step("Reconciling labels...")

    if shutil.which("uv") is None or not Path(file).is_file():
        Logger.error(f"Cannot run `doit repo_labels_sync` (uv or {file} missing)")
        return False

    args = ["repo_labels_sync", f"--file={file}"]
    if dry_run:
        args.append("--dry-run")
    code = _run_doit(args, repo_full)
    if code != 0:
        Logger.warning(f"`doit repo_labels_sync` failed (exit {code})")
        Logger.info(f"Reconcile labels manually: uv run doit repo_labels_sync --file={file}")
        return False

    Logger.success("Labels reconciled")
    return True


ACTIONS_POLICY_WORKFLOWS = (
    ".github/workflows/dependabot-automerge.yml",
    ".github/workflows/dependabot-blocked-label.yml",
)
ACTIONS_POLICY_DOC = "docs/development/dependabot-automerge.md#required-actions-event-policy"


def configure_actions_event_policy(repo_full: str, *, dry_run: bool = False) -> bool:
    """Create or update the Actions event policy the dependabot workflows need.

    Runs ``uv run doit repo_actions_policy`` in the project's own environment, as
    :func:`sync_labels_from_file` does for labels, so this module stays
    standard-library-only. It never raises: a missing ``uv`` or workflow file, or a
    failed run (for example a token without the right to administer Actions
    settings), warns and names the manual steps (#1369).

    Args:
        repo_full: Full repository name (owner/repo), passed to ``gh`` as ``GH_REPO``.
        dry_run: Print the planned request and change nothing.

    Returns:
        True if the policy is in place, False otherwise.
    """
    Logger.step("Configuring Actions event policy...")

    if shutil.which("uv") is None or not any(Path(p).is_file() for p in ACTIONS_POLICY_WORKFLOWS):
        Logger.warning(
            "Cannot run `doit repo_actions_policy` (uv or the dependabot workflows missing)"
        )
        Logger.info(f"Create the policy by hand: {ACTIONS_POLICY_DOC}")
        return False

    code = _run_doit(["repo_actions_policy", *(["--dry-run"] if dry_run else [])], repo_full)
    if code != 0:
        Logger.warning(f"`doit repo_actions_policy` failed (exit {code})")
        Logger.info("Retry with a repo-admin token: uv run doit repo_actions_policy")
        Logger.info(f"Or create it by hand: {ACTIONS_POLICY_DOC}")
        return False

    Logger.success("Actions event policy in place")
    return True


DEFAULT_SETTINGS_FILE = ".github/repo-settings.toml"


def sync_settings_from_file(
    repo_full: str, file: str = DEFAULT_SETTINGS_FILE, *, dry_run: bool = False
) -> bool:
    """Apply *file* to the repository: ``uv run doit repo_settings_sync``.

    Sends the general settings, security features, CodeQL default setup off, the Pages
    site and the branch rules, rules last. There is no fallback: a missing ``uv`` or
    *file* fails the step, because nothing is read from the template's live settings.

    Args:
        repo_full: Full repository name (owner/repo), passed to ``gh`` as ``GH_REPO``.
        file: Path to the settings file (default: ``.github/repo-settings.toml``).
        dry_run: Print each request and send none.

    Returns:
        True if the sync succeeded, False otherwise.
    """
    Logger.step("Applying repository settings...")

    if shutil.which("uv") is None or not Path(file).is_file():
        Logger.error(f"Cannot run `doit repo_settings_sync` (uv or {file} missing)")
        return False

    args = ["repo_settings_sync", f"--file={file}"]
    if dry_run:
        args.append("--dry-run")
    code = _run_doit(args, repo_full)
    if code != 0:
        Logger.warning(f"`doit repo_settings_sync` failed (exit {code})")
        Logger.info(f"Retry with a repo-admin token: uv run doit repo_settings_sync --file={file}")
        Logger.info(f"Or review them by hand: https://github.com/{repo_full}/settings")
        return False

    Logger.success("Repository settings applied")
    return True


def update_all_repo_settings(repo_full: str, *, dry_run: bool = False) -> bool:
    """Apply the project's committed settings to *repo_full*.

    Steps, in order:

    1. Check that ``uv``, ``.github/repo-settings.toml`` and ``.github/labels.yml``
       exist. A missing one returns ``False`` before anything is sent.
    2. :func:`check_admin_access` (skipped in a dry run).
    3. :func:`sync_labels_from_file`
    4. :func:`configure_actions_event_policy`
    5. :func:`sync_settings_from_file` -- the branch rules go last.

    Every step after the checks runs even when an earlier one failed.

    Args:
        repo_full: Full repository name (owner/repo)
        dry_run: Print what would be sent and change nothing.

    Returns:
        True if every step succeeded, False otherwise.
    """
    missing = [
        name
        for name, present in (
            ("uv", shutil.which("uv") is not None),
            (DEFAULT_SETTINGS_FILE, Path(DEFAULT_SETTINGS_FILE).is_file()),
            (DEFAULT_LABELS_FILE, Path(DEFAULT_LABELS_FILE).is_file()),
        )
        if not present
    ]
    if missing:
        Logger.error(f"Cannot apply repository settings: missing {', '.join(missing)}")
        Logger.info("Nothing is read from the template repository's live settings.")
        return False

    if not dry_run and not check_admin_access(repo_full):
        return False

    results = [
        sync_labels_from_file(repo_full, dry_run=dry_run),
        configure_actions_event_policy(repo_full, dry_run=dry_run),
        sync_settings_from_file(repo_full, dry_run=dry_run),
    ]
    return all(results)

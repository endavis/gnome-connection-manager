#!/usr/bin/env python3
"""
Unified template management script with menu-driven interface.

Usage:
    # Interactive (default)
    python manage.py

    # Quick actions
    python manage.py create      # Create new project from template
    python manage.py configure   # Re-run configuration
    python manage.py check       # Check for template updates
    python manage.py repo        # Update repository settings
    python manage.py sync        # Mark as synced to latest template

    # Non-interactive
    python manage.py --yes       # Run recommended action non-interactively
    python manage.py --dry-run
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Support running as script or as module
_script_dir = Path(__file__).parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from check_template_updates import run_check_updates  # noqa: E402  # sys.path is set up above
from configure import load_defaults, run_configure  # noqa: E402  # sys.path is set up above
from settings import (  # noqa: E402  # sys.path is set up above
    PreflightWarning,
    ProjectContext,
    ProjectSettings,
    SettingsManager,
    TemplateState,
    get_template_commit,
    get_template_commits_since,
    get_template_latest_commit,
)
from utils import (  # noqa: E402  # sys.path is set up above
    TEMPLATE_COMMIT_FILE,
    Colors,
    Logger,
    extracted_template_commit,
    find_extracted_template,
    prompt,
    validate_package_name,
)

# Whether `check` compares three versions when neither flag is given (#1488, ADR-9035).
# `run_check_updates` itself keeps `three_way=False` for Python callers.
THREE_WAY_DEFAULT = True

THREE_WAY_HELP = (
    "group the differences by who changed them, comparing the template at the "
    "recorded commit, the template being checked and your project (the default). "
    "Both template trees are first configured with your project's values. "
    "--no-three-way gives the plain two-way report."
)


def _reviewed_template_is_ready() -> bool:
    """Whether a reviewed template with a recorded commit is waiting to be synced.

    Drives the menu's recommended action. Globs for the extracted archive rather
    than assuming a fixed name -- the name carries the reviewed commit, so it is
    different on every run (#805).
    """
    template_dir = find_extracted_template()
    return template_dir is not None and (template_dir / TEMPLATE_COMMIT_FILE).exists()


# Import cleanup utilities (optional - may not exist if already cleaned)
try:
    from cleanup import CleanupMode, cleanup_template_files, prompt_cleanup
except ImportError:
    CleanupMode = None
    cleanup_template_files = None
    prompt_cleanup = None


def print_banner() -> None:
    """Print the welcome banner."""
    print()
    print(f"{Colors.CYAN}pyproject-template{Colors.NC}")
    print()


def print_section(title: str) -> None:
    """Print a section header."""
    width = 60
    print(f"{Colors.BOLD}{'=' * width}{Colors.NC}")
    print(f"{Colors.BOLD}{title:^{width}}{Colors.NC}")
    print(f"{Colors.BOLD}{'=' * width}{Colors.NC}")
    print()


def print_warnings(warnings: list[PreflightWarning]) -> None:
    """Print preflight warnings."""
    if not warnings:
        return

    print_section("Warnings")
    for warning in warnings:
        print(f"  {Colors.YELLOW}!{Colors.NC} {warning.message}")
        if warning.suggestion:
            print(f"    {Colors.CYAN}({warning.suggestion}){Colors.NC}")
    print()


def print_settings(settings: ProjectSettings, context: ProjectContext) -> None:
    """Print detected settings."""
    print_section("Detected Settings")

    print(f"  Project name:      {settings.project_name or '(not set)'}")
    print(f"  Package name:      {settings.package_name or '(not set)'}")
    print(f"  PyPI name:         {settings.pypi_name or '(not set)'}")
    if settings.author_name or settings.author_email:
        author = f"{settings.author_name} <{settings.author_email}>"
    else:
        author = "(not set)"
    print(f"  Author:            {author}")
    if settings.github_user or settings.github_repo:
        github = f"{settings.github_user}/{settings.github_repo}"
    else:
        github = "(not set)"
    print(f"  GitHub:            {github}")
    print()

    # Context info
    if context.is_template_repo:
        print(f"  Context:           {Colors.CYAN}Template repository{Colors.NC}")
    elif context.is_existing_repo:
        print("  Context:           Existing repository")
    elif context.is_fresh_clone:
        print("  Context:           Fresh clone (needs setup)")
    else:
        print("  Context:           Not a git repository")
    print()


def print_template_status(
    template_state: TemplateState,
    latest_commit: tuple[str, str] | None,
    recent_commits: list[dict[str, str]] | None,
) -> None:
    """Print template sync status."""
    if template_state.is_synced() and template_state.commit:
        if latest_commit:
            latest_sha, _ = latest_commit
            if latest_sha[:12] == template_state.commit[:12]:
                print(
                    f"  Template status:   {Colors.GREEN}Up to date{Colors.NC} "
                    f"(synced: {template_state.commit_date})"
                )
            else:
                commits_behind = len(recent_commits) if recent_commits else "unknown"
                status = f"{Colors.YELLOW}{commits_behind} commits behind{Colors.NC}"
                print(f"  Template status:   {status} (last sync: {template_state.commit_date})")
                if recent_commits and len(recent_commits) > 0:
                    print()
                    print(f"  {Colors.CYAN}Recent changes:{Colors.NC}")
                    for commit in recent_commits[:5]:
                        msg = commit["message"][:50]
                        if len(commit["message"]) > 50:
                            msg += "..."
                        print(f"    - {msg}")
                    if len(recent_commits) > 5:
                        print(f"    ... and {len(recent_commits) - 5} more")
        else:
            print(f"  Template status:   Last sync: {template_state.commit_date}")
    else:
        print(f"  Template status:   {Colors.YELLOW}Never synced with template{Colors.NC}")
    print()


def get_recommended_action(
    context: ProjectContext,
    settings: ProjectSettings,
    template_state: TemplateState,
    latest_commit: tuple[str, str] | None,
    *,
    template_downloaded: bool,
) -> int | None:
    """Determine the recommended action based on context."""
    # No git repo - need to create new project
    if not context.has_git:
        return 1  # Create new project

    # Has git but placeholder values - need to configure
    if settings.has_placeholder_values():
        return 2  # Configure project

    # Template already downloaded and reviewed - recommend marking as synced
    if template_downloaded:
        return 5  # Mark as synced

    # Existing repo with outdated template
    if template_state.is_synced() and template_state.commit and latest_commit:
        latest_sha, _ = latest_commit
        if latest_sha[:12] != template_state.commit[:12]:
            return 3  # Check for updates

    # Existing repo but never synced - suggest checking updates
    if context.has_git and not template_state.is_synced():
        return 3  # Check for updates

    return None  # Up to date


def print_menu(recommended: int | None, dry_run: bool) -> None:
    """Print the menu options."""
    print(f"{Colors.BOLD}What would you like to do?{Colors.NC}")
    print()

    options = [
        (1, "Create new project from template (removes the template suite)"),
        (2, "Configure project"),
        (3, "Check for template updates"),
        (4, "Update repository settings"),
        (5, "Mark as synced to latest template"),
        (6, "Clean up template files"),
    ]

    for num, label in options:
        rec = f" {Colors.GREEN}<- recommended{Colors.NC}" if num == recommended else ""
        print(f"  [{num}] {label}{rec}")

    print()
    print("  [e] Edit settings")
    dry_status = "on" if dry_run else "off"
    print(f"  [d] Toggle dry-run (currently: {dry_status})")
    print("  [?] Help")
    print("  [q] Quit")
    print()


def print_help() -> None:
    """Print help text for menu options."""
    print()
    print(f"  {Colors.BOLD}[1] Create new project from template{Colors.NC}")
    print("      Create a new GitHub repo from the template, clone it,")
    print("      run configuration, then remove the template management suite")
    print("      (keeping the template sync record) and apply the branch rules")
    print("      (requires gh CLI authenticated)")
    print()
    print(f"  {Colors.BOLD}[2] Configure project{Colors.NC}")
    print("      Update placeholders in all files (project name, author,")
    print("      etc.) - run this after cloning the template")
    print()
    print(f"  {Colors.BOLD}[3] Check for template updates{Colors.NC}")
    print("      Group the differences from the latest template by who changed")
    print("      them, to selectively merge improvements (--no-three-way: plain list)")
    print()
    print(f"  {Colors.BOLD}[4] Update repository settings{Colors.NC}")
    print("      Apply the committed .github/repo-settings.toml, labels and rules")
    print("      (requires gh CLI authenticated and uv)")
    print()
    print(f"  {Colors.BOLD}[5] Mark as synced to latest template{Colors.NC}")
    print("      After manually reviewing and applying template updates,")
    print("      mark your project as synced to the latest template commit")
    print()
    print(f"  {Colors.BOLD}[6] Clean up template files{Colors.NC}")
    print("      Remove template-specific files no longer needed:")
    print("      - Setup only: Remove bootstrap.py, setup_repo.py, etc.")
    print("      - All: Remove all template tools (no future update checking)")
    print()
    input("Press enter to return to menu...")


def edit_settings(manager: SettingsManager) -> None:
    """Allow user to edit settings interactively."""
    print()
    Logger.header("Edit Settings")
    print("Enter new values (press Enter to keep current value)")
    print()

    settings = manager.settings

    new_name = prompt("Project name", settings.project_name)
    if new_name:
        settings.project_name = new_name

    new_package = prompt("Package name", settings.package_name)
    if new_package:
        settings.package_name = new_package

    new_pypi = prompt("PyPI name", settings.pypi_name)
    if new_pypi:
        settings.pypi_name = new_pypi

    new_desc = prompt("Description", settings.description)
    if new_desc:
        settings.description = new_desc

    new_author = prompt("Author name", settings.author_name)
    if new_author:
        settings.author_name = new_author

    new_email = prompt("Author email", settings.author_email)
    if new_email:
        settings.author_email = new_email

    new_gh_user = prompt("GitHub user", settings.github_user)
    if new_gh_user:
        settings.github_user = new_gh_user

    new_gh_repo = prompt("GitHub repo", settings.github_repo)
    if new_gh_repo:
        settings.github_repo = new_gh_repo

    manager.save()


def run_action(
    action: int,
    manager: SettingsManager,
    dry_run: bool,
    *,
    yes: bool = False,
    cleanup_mode: str | None = None,
    show_excluded: bool = False,
    template_version: str | None = None,
    three_way: bool | None = None,
    show_project_changes: bool = False,
) -> int:
    """Run the selected action."""
    if action == 1:
        return action_create_project(manager, dry_run, yes=yes)
    elif action == 2:
        return action_configure(manager, dry_run, yes=yes)
    elif action == 3:
        return action_check_updates(
            manager,
            dry_run,
            show_excluded=show_excluded,
            template_version=template_version,
            three_way=three_way,
            show_project_changes=show_project_changes,
        )
    elif action == 4:
        return action_repo_settings(manager, dry_run)
    elif action == 5:
        return action_mark_synced(manager, dry_run, yes=yes)
    elif action == 6:
        return action_template_cleanup(manager, dry_run, yes=yes, cleanup_mode=cleanup_mode)
    else:
        Logger.error(f"Unknown action: {action}")
        return 1


def action_create_project(manager: SettingsManager, dry_run: bool, *, yes: bool = False) -> int:
    """Create a new project from the template.

    Runs the same ``RepositorySetup.provision()`` sequence as the wizard, so the two
    routes cannot drift: configuration, development environment, Actions policy,
    removal of the template suite, branch rules, and the post-cleanup check.
    """
    del yes  # Kept for action_* signature uniformity; no confirmation prompts remain.
    Logger.header("Creating New Project from Template")

    settings = manager.settings

    if dry_run:
        Logger.info("Dry run: Would create new project")
        Logger.info(f"  - Create GitHub repo: {settings.github_user}/{settings.github_repo}")
        Logger.info("  - Configure repository settings, labels and Pages")
        Logger.info("  - Clone from template")
        Logger.info("  - Run configuration (stops here if it fails)")
        Logger.info("  - Set up the development environment")
        Logger.info("  - Create the Actions event policy")
        Logger.info("  - Remove the template suite and record the template sync state")
        Logger.info("  - Apply the branch rules (after the last push to main)")
        Logger.info("  - Re-run doit code_check")
        return 0

    try:
        from setup_repo import RepositorySetup

        setup = RepositorySetup()

        # Set config from manager settings (skip gather_inputs)
        setup.config = {
            "repo_owner": settings.github_user,
            "repo_name": settings.github_repo,
            "repo_full": f"{settings.github_user}/{settings.github_repo}",
            "description": settings.description,
            "package_name": settings.package_name,
            "pypi_name": settings.pypi_name,
            "author_name": settings.author_name,
            "author_email": settings.author_email,
            "visibility": "public",  # Default to public
        }

        # Configuration fails on a missing field or a bad email; find that out
        # before a repository exists.
        problems = setup.validate_config()
        if problems:
            for problem in problems:
                Logger.error(problem)
            Logger.error("Fix these settings (menu option e) and run create again")
            return 1

        setup.print_banner()
        setup.check_requirements()

        # Show configuration summary
        Logger.step("Configuration summary:")
        print(f"  Repository: {setup.config['repo_full']}")
        print(f"  Visibility: {setup.config['visibility']}")
        print(f"  Package name: {setup.config['package_name']}")
        print(f"  PyPI name: {setup.config['pypi_name']}")
        print(f"  Description: {setup.config['description']}")
        print(f"  Author: {setup.config['author_name']} <{setup.config['author_email']}>")
        print()

        exit_code = setup.provision()
        if exit_code != 0:
            return int(exit_code)

        Logger.success(f"Project created at {Path.cwd()}")

        return 0

    except Exception as e:
        Logger.error(f"Failed to create project: {e}")
        return 1


def action_check_updates(
    manager: SettingsManager,
    dry_run: bool,
    *,
    show_excluded: bool = False,
    template_version: str | None = None,
    three_way: bool | None = None,
    show_project_changes: bool = False,
) -> int:
    """Check for template updates (comparison only, does not modify files).

    `three_way` compares the template at the recorded commit, the template being
    checked and the project, and groups the files by who changed them (#1488,
    ADR-9035). None takes `THREE_WAY_DEFAULT`.

    `template_version` pins which template snapshot the project is compared
    against -- a tag, branch or SHA, resolved to a commit before anything is
    downloaded (#779, ADR-9020). Without it the comparison runs against `main`;
    this template publishes no releases, so there is no release to prefer (#781).

    The commit that was compared is recorded in the extracted directory for
    `action_mark_synced` to pick up. That handoff is the pair that was broken:
    each half worked and nothing checked that they met (#805).
    """
    Logger.header("Checking for Template Updates")

    result = run_check_updates(
        template_version=template_version,
        skip_changelog=True,
        keep_template=True,  # Keep template so user can run diff commands
        dry_run=dry_run,
        show_excluded=show_excluded,
        since_commit=manager.template_state.commit,
        three_way=THREE_WAY_DEFAULT if three_way is None else three_way,
        show_project_changes=show_project_changes,
    )
    if result != 0:
        # Nothing was downloaded -- most often the ref could not be pinned to a
        # commit -- so there is no review to record, and an earlier reviewed
        # extract must be left for `sync` as it was (#1026).
        return int(result)

    # The commit that was actually reviewed. Taken from the extracted archive's
    # own directory name, so it names what is on disk rather than whatever
    # `main` points at now -- with `--template-version` those are different
    # commits, and recording the wrong one defeats a staged upgrade (#805).
    template_dir = find_extracted_template()
    reviewed_commit = extracted_template_commit(template_dir) if template_dir else None

    # Show commit history link if we have a sync point (after the review section)
    if manager.template_state.commit and reviewed_commit != manager.template_state.commit:
        old_commit = manager.template_state.commit
        new_commit = reviewed_commit or "main"
        print()
        Logger.info("View template commit history since last sync:")
        print(
            f"  https://github.com/endavis/pyproject-template/compare/{old_commit}...{new_commit}"
        )

    # Save commit info to template directory for later sync
    if template_dir and reviewed_commit and not dry_run:
        # Only the date needs the API; the SHA came off the archive itself, so
        # a failed lookup costs the date and not the sync point. It must still
        # be non-empty -- `action_mark_synced` reads a strict two-line file and
        # would reject a blank second line as malformed.
        info = get_template_commit(reviewed_commit)
        commit_date = info[1] if info and info[1] else "unknown"
        commit_file = template_dir / TEMPLATE_COMMIT_FILE
        commit_file.write_text(
            f"{reviewed_commit}\n{commit_date}\n", encoding="utf-8", newline="\n"
        )
        print()
        Logger.info("After reviewing changes, use option [5] to mark as synced.")
    elif template_dir and not reviewed_commit and not dry_run:
        # The extract is not named for a commit, so there is no identity to
        # record. `resolve_template_ref` no longer falls back to a moving ref
        # (#1026); this guards an extract left by an older version of it.
        print()
        Logger.warning("Could not determine which commit was reviewed; skipping sync-point record.")
        Logger.info("Re-run the check with network access before marking as synced.")

    # Note: This only shows differences, it doesn't update files.
    # Template state is NOT updated here - only when user runs "Mark as synced".

    return int(result)


def action_configure(manager: SettingsManager, dry_run: bool, *, yes: bool = False) -> int:
    """Re-run configuration."""
    Logger.header("Running Configuration")

    # Prepare defaults from current settings
    defaults = {
        "project_name": manager.settings.project_name,
        "package_name": manager.settings.package_name,
        "pypi_name": manager.settings.pypi_name,
        "description": manager.settings.description,
        "author_name": manager.settings.author_name,
        "author_email": manager.settings.author_email,
        "github_user": manager.settings.github_user,
        "github_repo": manager.settings.github_repo,
        # Without these, load_defaults' template placeholder would fill the
        # empty keys below and SECURITY.md would keep a placeholder (#1268).
        "maintainer_name": manager.settings.maintainer_name or manager.settings.author_name,
        "maintainer_email": manager.settings.maintainer_email or manager.settings.author_email,
    }

    # Merge with pyproject.toml defaults
    pyproject_defaults = load_defaults(Path("pyproject.toml"))
    for key, value in pyproject_defaults.items():
        if not defaults.get(key):
            defaults[key] = value

    return int(
        run_configure(
            auto=yes,
            yes=yes,
            dry_run=dry_run,
            defaults=defaults,
        )
    )


def action_repo_settings(manager: SettingsManager, dry_run: bool) -> int:
    """Apply the project's committed repository settings.

    Reads ``.github/repo-settings.toml``, ``.github/labels.yml`` and the dependabot
    workflows from the current directory; nothing comes from the template repository.
    A dry run prints each request and sends none.
    """
    Logger.header("Updating Repository Settings")

    try:
        from repo_settings import update_all_repo_settings

        repo_full = f"{manager.settings.github_user}/{manager.settings.github_repo}"
        if dry_run:
            Logger.info("Dry run: printing the requests, sending none")

        success = update_all_repo_settings(repo_full=repo_full, dry_run=dry_run)
    except Exception as e:
        Logger.error(f"Failed to update repository settings: {e}")
        return 1

    if success:
        Logger.success(
            "Repository settings dry run complete" if dry_run else "Repository settings updated"
        )
        return 0
    if _settings_prerequisites_missing():
        # Nothing was sent: the settings file, the labels file or uv is missing.
        return 1
    # A partial failure keeps returning 0: a sync that landed most settings is not a
    # failed run just because, say, GitHub Pages is not available yet. The admin-check
    # and each step print their own error before returning here (#1034).
    Logger.warning("Some repository settings may not have been updated")
    return 0


def _settings_prerequisites_missing() -> bool:
    """Whether ``uv``, the settings file or the labels file is missing."""
    import shutil

    return shutil.which("uv") is None or not (
        Path(".github/repo-settings.toml").is_file() and Path(".github/labels.yml").is_file()
    )


def action_mark_synced(manager: SettingsManager, dry_run: bool, *, yes: bool = False) -> int:
    """Mark project as synced to reviewed template commit.

    Writes the sync point to `.config/pyproject_template/settings.toml` and
    removes the downloaded template. It does not touch git: see #808.
    """
    import shutil

    Logger.header("Mark as Synced to Template")

    # Check for downloaded template with commit info
    template_dir = find_extracted_template()
    commit_file = (template_dir / TEMPLATE_COMMIT_FILE) if template_dir else None

    if commit_file is None or not commit_file.exists():
        Logger.error("No reviewed template found.")
        if template_dir and extracted_template_commit(template_dir) is None:
            # The extract is of a moving ref, not a commit: an older check
            # could not pin the template and fell back to it (#1026).
            Logger.info(
                f"{template_dir} was extracted from a moving ref, not a commit, "
                "so it cannot be recorded as a sync point."
            )
            Logger.info(
                "This usually means the GitHub API was rate-limited. Set GITHUB_TOKEN "
                "(e.g. GITHUB_TOKEN=$(gh auth token)) and run option [3] again."
            )
            return 1
        Logger.info("Run option [3] 'Check for template updates' first to review changes.")
        return 1

    # Read commit info from the reviewed template
    lines = commit_file.read_text(encoding="utf-8").strip().split("\n")
    if len(lines) < 2:
        Logger.error("Invalid commit file format")
        return 1

    new_commit, new_date = lines[0], lines[1]
    current_commit = manager.template_state.commit

    if current_commit == new_commit:
        Logger.success(f"Already synced to this commit ({new_commit})")
        # Clean up template directory
        if template_dir.exists():
            shutil.rmtree(template_dir.parent)
            Logger.info("Cleaned up template directory")
        return 0

    print(f"Current sync point:  {current_commit or 'Not set'}")
    print(f"Reviewed template:   {new_commit} ({new_date})")
    print()

    if dry_run:
        Logger.info(f"Dry run: Would mark as synced to {new_commit}")
        return 0

    # Confirm with user (skip when yes=True to auto-confirm)
    if not yes:
        confirm = prompt(f"Mark as synced to {new_commit}?", "Y")
        if confirm.lower() not in ("y", "yes", ""):
            Logger.warning("Cancelled")
            return 0

    # Update template state
    manager.update_template_state(new_commit, new_date)

    # Recording the sync point writes one file. Committing it is the user's,
    # through the same Issue -> Branch -> PR flow as any other change.
    #
    # This used to stage, commit with hook verification disabled, and push --
    # on whatever branch happened to be checked out, which for a sync starting
    # from a clean `main` is `main` (#808). That skipped the very hooks this
    # project relies on, including the one that blocks commits to `main`, and it
    # did so from a prompt that only offered to "mark as synced".
    settings_file = ".config/pyproject_template/settings.toml"
    Logger.success(f"Marked as synced to {new_commit}")
    print()
    print(f"{Colors.BOLD}{Colors.YELLOW}*** IMPORTANT ***{Colors.NC}")
    print(f"{Colors.BOLD}Don't forget to commit the settings file:{Colors.NC}")
    print()
    print("  # 1. Create an issue")
    print("  doit issue_create --type=chore --title='chore: sync template state'")
    print()
    print("  # 2. Create branch, commit, and push")
    print("  git checkout -b chore/<issue#>-sync-template-state")
    print(f"  git add {settings_file}")
    print(f"  git commit -m 'chore: sync template state to {new_commit[:12]}'")
    print("  git push -u origin HEAD")
    print()
    print("  # 3. Create PR and merge")
    print("  doit pr_create --title='chore: sync template state'")
    print()

    # Clean up template directory
    if template_dir.exists():
        shutil.rmtree(template_dir.parent)
        Logger.info("Cleaned up template directory")

    return 0


def action_template_cleanup(
    manager: SettingsManager,
    dry_run: bool,
    *,
    yes: bool = False,
    cleanup_mode: str | None = None,
) -> int:
    """Clean up template-specific files."""
    Logger.header("Template File Cleanup")

    if prompt_cleanup is None or cleanup_template_files is None:
        Logger.error("Cleanup module not available (may have been removed already)")
        return 1

    if dry_run:
        Logger.info("Dry run: Would prompt for cleanup mode and show files to delete")
        return 0

    mode = None

    if cleanup_mode:
        # CLI-specified mode (cleanup module is guaranteed available after guard above)
        from cleanup import CleanupMode as CleanupModeEnum

        mode_map = {"setup": CleanupModeEnum.SETUP_ONLY, "all": CleanupModeEnum.ALL}
        mode = mode_map.get(cleanup_mode)
        if mode is None:
            Logger.error(f"Invalid cleanup mode: {cleanup_mode}. Use 'setup' or 'all'.")
            return 1
    elif yes:
        # Non-interactive without explicit mode: skip cleanup (safer default)
        Logger.info("Non-interactive mode: skipping cleanup (use --cleanup-mode to specify)")
        return 0
    else:
        # Interactive prompt
        mode = prompt_cleanup()
        if mode is None:
            Logger.info("Keeping all template files")
            return 0

    # Perform cleanup
    result = cleanup_template_files(mode, dry_run=False)

    if result.failed:
        Logger.warning("Some files could not be deleted")
        return 1

    Logger.success("Template cleanup complete")
    return 0


def offer_cleanup_prompt(*, yes: bool = False) -> None:
    """Offer to clean up template files after successful setup.

    This is called after "Configure project" completes. "Create new project"
    removes the template suite itself, so it does not offer it again.
    """
    if prompt_cleanup is None or cleanup_template_files is None:
        return  # Cleanup module not available

    if yes:
        return  # Non-interactive mode: skip cleanup

    print()
    response = prompt("Would you like to clean up template-specific files? (y/N)", "n")
    if response.lower() in ("y", "yes"):
        mode = prompt_cleanup()
        if mode is not None:
            cleanup_template_files(mode, dry_run=False)


def prompt_initial_settings(manager: SettingsManager) -> None:
    """Prompt for settings if none are configured."""
    if manager.settings.is_configured():
        return

    print_banner()
    print_section("Initial Setup")
    print("No project settings found. Let's set them up.\n")

    settings = manager.settings

    settings.project_name = prompt("Project name", settings.project_name) or settings.project_name

    # Auto-derive package_name (lowercase, underscores) and pypi_name (lowercase, hyphens)
    default_package = validate_package_name(settings.project_name)
    default_pypi = settings.project_name.lower().replace("_", "-")

    # Let user confirm/override package name with PEP 8 validation
    while True:
        package_input = prompt("Package name (PEP 8: lowercase, underscores only)", default_package)
        if not package_input:
            package_input = default_package

        # Validate PEP 8 compliance
        valid_name = validate_package_name(package_input)
        if package_input == valid_name:
            settings.package_name = package_input
            break
        else:
            Logger.warning(f"'{package_input}' is not PEP 8 compliant. Suggested: '{valid_name}'")
            # Offer the corrected version as new default
            default_package = valid_name

    settings.pypi_name = default_pypi
    settings.description = prompt("Description", settings.description) or settings.description
    settings.author_name = prompt("Author name", settings.author_name) or settings.author_name
    settings.author_email = prompt("Author email", settings.author_email) or settings.author_email
    settings.github_user = prompt("GitHub user", settings.github_user) or settings.github_user
    # Default github_repo to project_name
    settings.github_repo = settings.project_name

    # Don't save yet - settings are saved after setup completes in the correct directory
    # Clear warnings since we just collected settings
    manager.warnings = []
    print()


def interactive_menu(manager: SettingsManager, dry_run: bool = False, *, yes: bool = False) -> int:
    """Run the interactive menu loop."""
    # Prompt for initial settings if not configured
    prompt_initial_settings(manager)

    while True:
        print_banner()

        # Fetch latest template info
        latest_commit = get_template_latest_commit()
        recent_commits = None
        if manager.template_state.is_synced() and manager.template_state.commit and latest_commit:
            recent_commits = get_template_commits_since(manager.template_state.commit)

        # Display information
        print_warnings(manager.warnings)
        print_settings(manager.settings, manager.context)
        print_template_status(manager.template_state, latest_commit, recent_commits)

        # Get recommended action
        recommended = get_recommended_action(
            manager.context,
            manager.settings,
            manager.template_state,
            latest_commit,
            template_downloaded=_reviewed_template_is_ready(),
        )

        # Show menu
        print_menu(recommended, dry_run)

        # Get user input
        try:
            choice = input("Select option: ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return 0

        if choice == "q":
            return 0
        elif choice == "?":
            print_help()
        elif choice == "e":
            edit_settings(manager)
        elif choice == "d":
            dry_run = not dry_run
            Logger.info(f"Dry run mode: {'enabled' if dry_run else 'disabled'}")
        elif choice in ("1", "2", "3", "4", "5", "6"):
            action = int(choice)
            result = run_action(action, manager, dry_run, yes=yes)
            if result == 0:
                Logger.success("Action completed successfully")
                # Offer cleanup after a successful configure. Create already removed the
                # template suite, and cleanup is not offered after cleanup itself.
                if action == 2 and not dry_run:
                    offer_cleanup_prompt(yes=yes)
            else:
                Logger.error("Action failed")
            input("\nPress enter to return to menu...")
            # Refresh manager to detect new context (e.g., after creating project)
            manager = SettingsManager(root=Path.cwd())
        else:
            Logger.warning(f"Unknown option: {choice}")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command line arguments."""
    parser = argparse.ArgumentParser(
        prog="python -m tools.pyproject_template",
        description="Unified template management with menu-driven interface.",
    )

    # Subcommands for quick actions
    subparsers = parser.add_subparsers(dest="command", help="Quick action commands")

    subparsers.add_parser("create", help="Create new project from template")
    subparsers.add_parser("configure", help="Re-run configuration")
    check_parser = subparsers.add_parser("check", help="Check for template updates")
    check_parser.add_argument(
        "--show-excluded",
        action="store_true",
        default=argparse.SUPPRESS,
        help="List paths skipped via .config/pyproject_template/sync-exclude.toml",
    )
    check_parser.add_argument(
        "--template-version",
        metavar="TAG",
        default=argparse.SUPPRESS,
        help="Compare against a specific template release tag (e.g. v2.2.0) instead of the latest",
    )
    check_parser.add_argument(
        "--three-way",
        action=argparse.BooleanOptionalAction,
        default=argparse.SUPPRESS,
        help=THREE_WAY_HELP,
    )
    check_parser.add_argument(
        "--show-project-changes",
        action="store_true",
        default=argparse.SUPPRESS,
        help="With the three-way report: list the files changed only in your project",
    )
    subparsers.add_parser("repo", help="Update repository settings")
    subparsers.add_parser("sync", help="Mark as synced to latest template")
    cleanup_parser = subparsers.add_parser("cleanup", help="Clean up template-specific files")
    cleanup_parser.add_argument(
        "--cleanup-mode",
        choices=["setup", "all"],
        help="Cleanup mode: 'setup' removes setup files only, 'all' removes all template files",
    )

    # Global options
    parser.add_argument(
        "--yes",
        "-y",
        action="store_true",
        help="Non-interactive mode (use detected settings, no prompts)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be done without making changes",
    )
    parser.add_argument(
        "--update-only",
        action="store_true",
        help="Only check for updates (CI-friendly, fails if can't auto-detect)",
    )
    parser.add_argument(
        "--show-excluded",
        action="store_true",
        help="With 'check': list paths skipped via .config/pyproject_template/sync-exclude.toml",
    )
    parser.add_argument(
        "--three-way",
        action=argparse.BooleanOptionalAction,
        default=None,
        help="With 'check': " + THREE_WAY_HELP,
    )
    parser.add_argument(
        "--show-project-changes",
        action="store_true",
        help="With 'check' and the three-way report: list the files changed only in your project",
    )
    parser.add_argument(
        "--template-version",
        metavar="TAG",
        default=None,
        help=(
            "With 'check': compare against a specific template release tag (e.g. v2.2.0) "
            "instead of the latest. Pins the comparison so a staged upgrade takes one "
            "release at a time and two runs produce the same diff."
        ),
    )

    args = parser.parse_args(argv)
    # Both parsers may declare these; SUPPRESS means an unset flag leaves no
    # attribute at all, so fill the defaults once here rather than letting
    # either parser's default overwrite the other's value.
    if not hasattr(args, "show_excluded"):
        args.show_excluded = False
    if not hasattr(args, "template_version"):
        args.template_version = None
    if not hasattr(args, "three_way"):
        args.three_way = None
    if not hasattr(args, "show_project_changes"):
        args.show_project_changes = False
    return args


def main(argv: list[str] | None = None) -> int:
    """Main entry point."""
    args = parse_args(argv)

    # Initialize settings manager
    manager = SettingsManager(root=Path.cwd())

    # Handle quick action commands
    if args.command:
        command_map = {
            "create": 1,
            "configure": 2,
            "check": 3,
            "repo": 4,
            "sync": 5,
            "cleanup": 6,
        }
        action = command_map.get(args.command)
        if action:
            cleanup_mode = getattr(args, "cleanup_mode", None)
            check_options: dict[str, bool | None] = {}
            if args.three_way is not None:
                check_options["three_way"] = args.three_way
            if args.show_project_changes:
                check_options["show_project_changes"] = True
            return run_action(
                action,
                manager,
                args.dry_run,
                yes=args.yes,
                cleanup_mode=cleanup_mode,
                show_excluded=args.show_excluded,
                template_version=args.template_version,
                **check_options,  # type: ignore[arg-type]
            )
        return 1

    # Handle --update-only (CI mode)
    if args.update_only:
        if not manager.settings.is_configured():
            Logger.error("Cannot auto-detect settings. Run interactively first.")
            return 1
        return action_check_updates(
            manager,
            args.dry_run,
            show_excluded=args.show_excluded,
            template_version=args.template_version,
            three_way=args.three_way,
            show_project_changes=args.show_project_changes,
        )

    # Handle --yes (non-interactive mode)
    if args.yes:
        if not manager.settings.is_configured():
            Logger.error("Cannot run non-interactively without configured settings.")
            return 1

        # Run recommended action non-interactively
        latest_commit = get_template_latest_commit()
        recommended = get_recommended_action(
            manager.context,
            manager.settings,
            manager.template_state,
            latest_commit,
            template_downloaded=_reviewed_template_is_ready(),
        )
        if recommended:
            return run_action(recommended, manager, args.dry_run, yes=True)
        Logger.success("Project is up to date, no action needed.")
        return 0

    # Interactive mode
    return interactive_menu(manager, args.dry_run)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        print()
        Logger.warning("Cancelled by user")
        sys.exit(1)
    except Exception as e:
        Logger.error(f"Unexpected error: {e}")
        import traceback

        traceback.print_exc()
        sys.exit(1)

#!/usr/bin/env python3
"""
setup-repo.py - Automated GitHub Repository Setup from pyproject-template

This script automates the creation and configuration of a new GitHub repository
based on the pyproject-template. It handles repository creation, settings
configuration, branch protection, and placeholder replacement.

Usage:
    python3 setup-repo.py
    curl -sSL https://raw.githubusercontent.com/endavis/pyproject-template/main/bootstrap.py \
        | python3

Requirements:
    - GitHub CLI (gh) installed and authenticated
    - Git installed
    - Python 3.12+

Author: Generated from pyproject-template
License: MIT
"""

import os
import subprocess  # nosec B404  # subprocess is required to run git and gh
import sys
from pathlib import Path
from typing import Any

# Support running as script or as module
_script_dir = Path(__file__).parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

# isort: off
# Import cleanup helpers (used after development environment setup to
# remove the template management suite from the spawned consumer project).
from cleanup import (  # noqa: E402  # sys.path is set up above
    CleanupMode,
    cleanup_template_files,
)

# Import the one configuration implementation shared with configure.py, so the
# wizard and the manual route cannot drift apart (#1405).
from configure import run_configure  # noqa: E402  # sys.path is set up above

# Import repo settings functions (aliased to avoid shadowing class methods)
from repo_settings import (  # noqa: E402  # sys.path is set up above
    update_all_repo_settings as _update_all_repo_settings,
)

# Template sync record (the commit and date the project was made from)
from settings import (  # noqa: E402  # sys.path is set up above
    SETTINGS_FILE,
    get_template_latest_commit,
    write_template_state,
)

# Import shared utilities
from utils import (  # noqa: E402  # sys.path is set up above
    SYNC_EXCLUDE_FILE,
    TEMPLATE_REPO,
    Colors,
    GitHubCLI,
    Logger,
    command_exists,
    get_git_config,
    prompt,
    prompt_confirm,
    validate_email,
)
# isort: on

BOOTSTRAP_SYNC_COMMAND = (
    "curl -sSL https://raw.githubusercontent.com/endavis/pyproject-template/main/bootstrap.py "
    "| python3 - --sync --yes"
)


class ConfigurationFailed(Exception):  # noqa: N818  # a named outcome, not an error type
    """The clone could not be configured, so provisioning must stop.

    ``configured`` is ``True`` when the files were rewritten but committing or
    pushing them failed: the rewrite must not be run again, only the commit.
    """

    def __init__(self, reason: str, *, configured: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.configured = configured


class RepositorySetup:
    """Main class for repository setup orchestration."""

    # Use TEMPLATE_REPO from utils.py as the single source of truth
    TEMPLATE_FULL = TEMPLATE_REPO

    def __init__(self) -> None:
        self.config: dict[str, Any] = {}
        self.start_dir = os.getcwd()
        # (commit, date) of the template's main when the repository was created;
        # written to the sync record at cleanup. None when the lookup failed.
        self.template_commit: tuple[str, str] | None = None

    def print_banner(self) -> None:
        """Print welcome banner."""
        print()
        print(
            f"{Colors.CYAN}╔═══════════════════════════════════════════════════════════╗{Colors.NC}"
        )
        print(
            f"{Colors.CYAN}║                                                           ║{Colors.NC}"
        )
        print(
            f"{Colors.CYAN}║     Python Project Template - Repository Setup            ║{Colors.NC}"
        )
        print(
            f"{Colors.CYAN}║                                                           ║{Colors.NC}"
        )
        print(
            f"{Colors.CYAN}╚═══════════════════════════════════════════════════════════╝{Colors.NC}"
        )
        print()

    def check_requirements(self) -> None:
        """Check that all required tools are installed."""
        Logger.step("Checking requirements...")

        # Check for gh CLI
        if not command_exists("gh"):
            Logger.error("GitHub CLI (gh) is not installed")
            print("  Install from: https://cli.github.com/")
            sys.exit(1)

        gh_version = subprocess.run(
            ["gh", "--version"],
            capture_output=True,
            text=True,
        ).stdout.split("\n")[0]
        Logger.success(f"GitHub CLI found: {gh_version}")

        # Check gh authentication
        if not GitHubCLI.is_authenticated():
            Logger.error("GitHub CLI is not authenticated")
            print("  Run: gh auth login")
            sys.exit(1)
        Logger.success("GitHub CLI authenticated")

        # Check token type and permissions
        self._check_token_permissions()

        # Check for git
        if not command_exists("git"):
            Logger.error("Git is not installed")
            print("  Install from: https://git-scm.com/downloads")
            sys.exit(1)

        git_version = subprocess.run(
            ["git", "--version"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        Logger.success(f"Git found: {git_version}")

        # Check for uv
        if not command_exists("uv"):
            Logger.error("uv is not installed")
            print("  Install from: https://docs.astral.sh/uv/getting-started/installation/")
            sys.exit(1)

        uv_version = subprocess.run(
            ["uv", "--version"],
            capture_output=True,
            text=True,
        ).stdout.strip()
        Logger.success(f"uv found: {uv_version}")

    def _check_token_permissions(self) -> None:
        """Check GitHub token type and permissions."""
        Logger.info("Checking GitHub token permissions...")

        result = subprocess.run(
            ["gh", "auth", "status"],
            capture_output=True,
            text=True,
        )
        auth_info = result.stderr + result.stdout

        if "github_pat_" in auth_info or "gho_" in auth_info:
            Logger.warning("You're using a Personal Access Token (PAT)")
            print()
            print(f"  {Colors.YELLOW}Required permissions for fine-grained PAT:{Colors.NC}")
            print("  - Repository permissions:")
            print("    • Administration: Read and write")
            print("    • Contents: Read and write")
            print("    • Metadata: Read")
            print()
            print(f"  {Colors.YELLOW}To create/update your PAT:{Colors.NC}")
            print("  1. Go to: https://github.com/settings/tokens?type=beta")
            print("  2. Create new token or edit existing")
            print("  3. Select 'All repositories' or specific repos")
            print("  4. Add the permissions listed above")
            print("  5. Generate token and run: gh auth login")
            print()

            if not prompt_confirm("Do you have the required permissions configured?", default=True):
                Logger.error("Please configure your PAT with required permissions first")
                sys.exit(1)
        else:
            Logger.success("Token type appears to be OAuth (recommended)")

    def gather_inputs(self) -> None:
        """Gather repository configuration from user."""
        Logger.step("Gathering repository information...")
        print()

        # Repository name
        self.config["repo_name"] = prompt("Repository name")

        # Organization (optional)
        if prompt_confirm("Create in an organization?"):
            self.config["repo_owner"] = prompt("Organization name")
        else:
            # Get current user
            user_info = GitHubCLI.api("user")
            self.config["repo_owner"] = user_info["login"]

        self.config["repo_full"] = f"{self.config['repo_owner']}/{self.config['repo_name']}"

        # Visibility
        self.config["visibility"] = (
            "public" if prompt_confirm("Make repository public?", default=True) else "private"
        )

        # Package configuration
        print()
        Logger.info("Package configuration (used for placeholder replacement)")

        default_package = self.config["repo_name"].replace("-", "_")
        self.config["package_name"] = prompt(
            "Python package name (import name)", default=default_package
        )
        self.config["pypi_name"] = prompt("PyPI package name", default=self.config["repo_name"])
        self.config["description"] = prompt(
            "Package description",
            default="A Python project based on pyproject-template",
        )

        # Get git config for defaults
        git_name = get_git_config("user.name", "")
        git_email = get_git_config("user.email", "")

        self.config["author_name"] = prompt("Author name", default=git_name)
        while True:
            self.config["author_email"] = prompt("Author email", default=git_email)
            if validate_email(self.config["author_email"]):
                break
            Logger.warning("Invalid email format. Please try again.")
            git_email = ""

        # Confirmation
        print()
        Logger.step("Configuration summary:")
        print(f"  Repository: {self.config['repo_full']}")
        print(f"  Visibility: {self.config['visibility']}")
        print(f"  Package name: {self.config['package_name']}")
        print(f"  PyPI name: {self.config['pypi_name']}")
        print(f"  Description: {self.config['description']}")
        print(f"  Author: {self.config['author_name']} <{self.config['author_email']}>")
        print()

        if not prompt_confirm("Proceed with these settings?", default=True):
            Logger.warning("Setup cancelled by user")
            sys.exit(0)

    def validate_config(self) -> list[str]:
        """Return what is wrong with ``self.config`` before any GitHub call.

        Configuration runs in auto mode and fails on a missing field or an invalid
        email. Checking here keeps that failure from happening after the repository
        exists.
        """
        required = (
            "repo_owner",
            "repo_name",
            "package_name",
            "pypi_name",
            "description",
            "author_name",
            "author_email",
        )
        problems = [f"missing value for {key}" for key in required if not self.config.get(key)]
        email = self.config.get("author_email")
        if email and not validate_email(str(email)):
            problems.append(f"invalid author email: {email}")
        return problems

    def create_github_repository(self) -> None:
        """Create repository on GitHub from template (without cloning).

        The template commit is looked up first. GitHub generates the project from the
        template's ``main`` at creation, so this is the closest knowable value for the
        sync record (a template push in between can still make it one commit stale).
        """
        self.template_commit = get_template_latest_commit()
        if self.template_commit is None:
            Logger.warning(
                "Could not look up the template commit; the project will have no "
                "template sync record"
            )

        Logger.step("Creating repository on GitHub from template...")

        try:
            # Use REST API to create from template
            data = {
                "owner": self.config["repo_owner"],
                "name": self.config["repo_name"],
                "description": self.config["description"],
                "private": self.config["visibility"] == "private",
                "include_all_branches": False,
            }

            GitHubCLI.api(f"repos/{self.TEMPLATE_FULL}/generate", method="POST", data=data)
            Logger.success(f"Repository created: https://github.com/{self.config['repo_full']}")

        except subprocess.CalledProcessError as e:
            Logger.error("Failed to create repository from template")
            print()

            # Always show the actual error message
            if e.stderr:
                print(f"{Colors.RED}Error details:{Colors.NC}")
                print(f"  {e.stderr.strip()}")
                print()

            # Provide specific help for known errors
            if e.stderr and "Resource not accessible by personal access token" in e.stderr:
                print(f"{Colors.YELLOW}Solution:{Colors.NC}")
                print()
                print(f"1. {Colors.CYAN}Re-authenticate with OAuth (recommended):{Colors.NC}")
                print("   gh auth logout")
                print("   gh auth login")
                print("   # Choose: GitHub.com → HTTPS → Login with browser")
                print()
                print(f"2. {Colors.CYAN}Or update your fine-grained PAT:{Colors.NC}")
                print("   https://github.com/settings/tokens?type=beta")
                print("   Required permissions:")
                print("   - Administration: Read and write")
                print("   - Contents: Read and write")
                print("   - Metadata: Read")
                print()
            elif e.stderr and "name already exists" in e.stderr.lower():
                print(f"{Colors.YELLOW}Solution:{Colors.NC}")
                print(f"  A repository named '{self.config['repo_name']}' already exists.")
                print("  Choose a different name or delete the existing repository at:")
                print(f"  https://github.com/{self.config['repo_full']}/settings")
                print()

            sys.exit(1)

        # Wait a moment for repo to be fully ready
        import time

        time.sleep(2)

    def clone_repository(self) -> None:
        """Clone the repository locally and change to its directory."""
        Logger.step("Cloning repository locally...")

        try:
            GitHubCLI.run(
                ["repo", "clone", self.config["repo_full"], self.config["repo_name"]], capture=False
            )
            Logger.success("Repository cloned locally")
        except subprocess.CalledProcessError:
            Logger.error("Failed to clone repository")
            print(f"  You can try cloning manually: gh repo clone {self.config['repo_full']}")
            sys.exit(1)

        # Change to repo directory
        os.chdir(self.config["repo_name"])

    def configure_placeholders(self) -> None:
        """Configure the clone with ``configure.run_configure``, then commit and push.

        The replacement logic lives in ``configure.py`` only; this method supplies the
        wizard's answers and commits the result.

        Raises:
            ConfigurationFailed: Configuration returned non-zero or exited, or the
                commit or push failed. Nothing is committed in the first case.
        """
        Logger.step("Configuring project placeholders...")

        defaults = {
            # The repository name is the project's display name (the wizard's
            # "Package Name" mapping used it), and its own identity (#1268).
            "project_name": self.config["repo_name"],
            "package_name": self.config["package_name"],
            "pypi_name": self.config["pypi_name"],
            "description": self.config["description"],
            "author_name": self.config["author_name"],
            "author_email": self.config["author_email"],
            "maintainer_name": self.config["author_name"],
            "maintainer_email": self.config["author_email"],
            "github_user": self.config["repo_owner"],
            "github_repo": self.config["repo_name"],
        }

        try:
            exit_code = run_configure(auto=True, yes=True, defaults=defaults, show_next_steps=False)
        except SystemExit as e:
            raise ConfigurationFailed(str(e.code) if e.code else "configuration exited") from e
        if exit_code != 0:
            raise ConfigurationFailed(f"configuration returned exit code {exit_code}")

        Logger.success("Placeholders configured")

        try:
            subprocess.run(["git", "add", "."], check=True, capture_output=True)
            commit_msg = f"""
chore: configure project from template

- Set project name to {self.config["repo_name"]}
- Configure package as {self.config["package_name"]}
- Set author to {self.config["author_name"]}

🤖 Generated with setup-repo.py"""

            # Use --no-verify to bypass pre-commit hooks (like no-commit-to-main)
            # This is necessary because we are initializing the repo on main
            subprocess.run(
                ["git", "commit", "-m", commit_msg, "--no-verify"], check=True, capture_output=True
            )
            # A plain push sends no tags: the local v0.0.0 baseline stays local,
            # because pushing it would start the release workflow.
            subprocess.run(["git", "push"], check=True, capture_output=True)
        except (subprocess.CalledProcessError, OSError) as e:
            raise ConfigurationFailed(f"commit or push failed: {e}", configured=True) from e
        Logger.success("Changes committed and pushed")

    def report_configuration_failure(self, failure: ConfigurationFailed) -> None:
        """Print where the clone is and the commands that finish what is left.

        Every command printed here exists in the clone: ``manage.py configure``,
        ``cleanup.py --all`` and ``manage.py repo``.
        """
        clone = Path.cwd()
        commit = "git add -A && git commit -m 'chore: configure project from template'"
        Logger.error(f"Project configuration failed: {failure.reason}")
        print()
        print(f"  The repository exists and is cloned at: {clone}")
        print(
            "  Nothing after configuration ran: no suite cleanup, and no settings, "
            "labels or branch rules."
        )
        print()
        Logger.step("To finish, from the clone:")
        print()
        print(f"  cd {clone}")
        if not failure.configured:
            print("  python tools/pyproject_template/manage.py configure")
            print(
                "    (it prompts for each value; use the ones you gave: package "
                f"{self.config.get('package_name')}, PyPI name {self.config.get('pypi_name')})"
            )
        print(f"  {commit}")
        print("  git push")
        print()
        print("  Then remove the template management suite, and commit and push the removal:")
        print("  python tools/pyproject_template/cleanup.py --all")
        print()
        print("  Last, apply the settings, labels and branch rules, once nothing more")
        print("  will be pushed to main:")
        print("  python tools/pyproject_template/manage.py repo")
        print("    (it needs the template suite; after the cleanup above, reinstall it first)")
        print(f"  {BOOTSTRAP_SYNC_COMMAND}")
        print()

    def setup_development_environment(self) -> None:
        """Set up the development environment with dependencies and pre-commit hooks."""
        Logger.step("Setting up development environment...")

        try:
            # Install dependencies
            Logger.info("Installing dependencies with uv sync --all-extras...")
            result = subprocess.run(
                ["uv", "sync", "--all-extras"],
                capture_output=True,
                text=True,
            )
            if result.returncode != 0:
                Logger.warning("Failed to install dependencies")
                Logger.info("You can install manually with: uv sync --all-extras")
                return

            Logger.success("Dependencies installed")

            # Install pre-commit hooks
            Logger.info("Installing pre-commit hooks...")
            result = subprocess.run(
                ["uv", "run", "pre-commit", "install"],
                capture_output=True,
                text=True,
            )
            if result.returncode == 0:
                Logger.success("Pre-commit hooks installed")
            else:
                Logger.warning("Failed to install pre-commit hooks")
                Logger.info("You can install manually with: uv run pre-commit install")

            # Fix linting issues (including import ordering)
            # Note: We run ruff directly with --fix because doit code_lint only checks,
            # doesn't auto-fix. This fixes import ordering (I001) and other auto-fixable issues.
            Logger.info("Fixing linting issues with ruff...")
            subprocess.run(
                ["uv", "run", "ruff", "check", "--fix", "."],
                capture_output=True,
                text=True,
            )

            # Format pyproject.toml using doit task
            Logger.info("Formatting pyproject.toml...")
            subprocess.run(
                ["uv", "run", "doit", "pyproject_format"],
                capture_output=True,
                text=True,
            )

            # Format code using doit task
            Logger.info("Formatting code with ruff...")
            subprocess.run(
                ["uv", "run", "doit", "code_format"],
                capture_output=True,
                text=True,
            )

            # Run validation checks BEFORE committing
            Logger.info("Running validation checks (doit code_check)...")
            check_result = subprocess.run(
                ["uv", "run", "doit", "code_check"],
                capture_output=False,
                text=True,
            )

            if check_result.returncode != 0:
                Logger.error("Validation checks failed")
                print()
                print(f"{Colors.YELLOW}Please fix the issues above before continuing.{Colors.NC}")
                print("The formatting changes have been applied but not committed.")
                print()
                print("After fixing issues, you can commit with:")
                print("  git add .")
                print("  git commit -m 'chore: apply code formatting'")
                print("  git push")
                print()
                return

            Logger.success("All validation checks passed")

            # Check if there are any formatting changes to commit
            result = subprocess.run(
                ["git", "status", "--porcelain"],
                capture_output=True,
                text=True,
            )

            if result.stdout.strip():
                Logger.info("Committing formatting changes...")
                subprocess.run(["git", "add", "."], check=True, capture_output=True)
                commit_msg = """
chore: apply code formatting

- Fix linting issues with ruff
- Format pyproject.toml with pyproject-fmt
- Format code with ruff

🤖 Generated with setup-repo.py"""
                commit_result = subprocess.run(
                    ["git", "commit", "-m", commit_msg, "--no-verify"],
                    capture_output=True,
                    text=True,
                )
                if commit_result.returncode != 0:
                    Logger.error("Failed to commit formatting changes")
                    print()
                    print(f"{Colors.RED}Git commit error:{Colors.NC}")
                    if commit_result.stderr:
                        print(f"  {commit_result.stderr.strip()}")
                    if commit_result.stdout:
                        print(f"  {commit_result.stdout.strip()}")
                    print()
                    print(f"{Colors.YELLOW}Possible solutions:{Colors.NC}")
                    print("  1. Check pre-commit hook output above for specific issues")
                    print("  2. Fix any failing pre-commit checks manually")
                    print("  3. Run: git status")
                    print("  4. Review changes and commit manually")
                    print()
                    return

                push_result = subprocess.run(
                    ["git", "push"],
                    capture_output=True,
                    text=True,
                )
                if push_result.returncode != 0:
                    Logger.error("Failed to push formatting changes")
                    if push_result.stderr:
                        print(f"  Error: {push_result.stderr.strip()}")
                    print("  You can push manually later with: git push")
                    print(
                        "  Once the branch rules are applied, changes to main go through a "
                        "pull request; admins cannot push directly."
                    )
                else:
                    Logger.success("Formatting changes committed and pushed")
            else:
                Logger.success("No formatting changes needed")

        except subprocess.CalledProcessError as e:
            Logger.error("Development environment setup failed")
            print()
            print(f"{Colors.RED}Error details:{Colors.NC}")
            if e.stderr:
                print(f"  {e.stderr.strip()}")
            if e.stdout:
                print(f"  {e.stdout.strip()}")
            print()
            print(f"{Colors.YELLOW}You can complete setup manually with:{Colors.NC}")
            print("  cd", self.config["repo_name"])
            print("  uv sync --all-extras")
            print("  uv run pre-commit install")
            print("  uv run doit code_check")
            print()
        except Exception as e:
            Logger.error(f"Development environment setup failed: {e}")
            print()
            import traceback

            print(f"{Colors.RED}Full error:{Colors.NC}")
            traceback.print_exc()
            print()
            print(f"{Colors.YELLOW}You can complete setup manually with:{Colors.NC}")
            print("  cd", self.config["repo_name"])
            print("  uv sync --all-extras")
            print("  uv run pre-commit install")
            print("  uv run doit code_check")
            print()

    def _write_sync_record(self) -> bool:
        """Write the template sync record, returning whether one was written.

        ``CleanupMode.ALL`` keeps ``.config/pyproject_template``, so a ``settings.toml``
        carried over from the template tree is removed first, whether or not a record
        follows: it describes the template, not this project. Without a looked-up
        template commit there is nothing to record.
        """
        (Path.cwd() / SETTINGS_FILE).unlink(missing_ok=True)
        if self.template_commit is None:
            return False
        commit, commit_date = self.template_commit
        write_template_state(Path.cwd(), commit, commit_date)
        return True

    def cleanup_template_suite(self) -> None:
        """Remove the template management suite from the spawned consumer project.

        Consumer projects do not use or maintain the template's own tooling
        (``tools/pyproject_template/``, ``docs/template/``, ``bootstrap.py``).
        This step invokes :func:`cleanup_template_files` with
        :attr:`CleanupMode.ALL` to delete the suite, writes the template sync
        record (the commit and date the project was made from), then stages,
        commits, and pushes the deletions and the record in one commit so the
        consumer's default branch reflects a clean tree.

        Consumers who later want the template-sync suite back can re-install
        it with ``curl -sSL .../bootstrap.py | python3 - --sync --yes``.

        This method is defensive: any failure is logged as a warning and
        execution continues, so a cleanup failure does not block the user from
        using their freshly-spawned repository.
        """
        Logger.step("Removing template management suite from spawned project...")

        try:
            result = cleanup_template_files(CleanupMode.ALL, root=Path.cwd())

            # The record is written after the removal and committed together with it.
            recorded = self._write_sync_record()
            excludes_written = (Path.cwd() / SYNC_EXCLUDE_FILE).is_file()

            # If nothing was deleted and nothing recorded, there's nothing to commit.
            if (
                not result.deleted_files
                and not result.deleted_dirs
                and not recorded
                and not excludes_written
            ):
                Logger.info("No template files found to clean up")
                return

            # Stage deletions, commit, and push. --no-verify mirrors the
            # pattern used in configure_placeholders(); the no-commit-to-main
            # pre-commit hook would otherwise reject the commit on a freshly
            # spawned repo whose only branch is main.
            subprocess.run(["git", "add", "-A"], check=True, capture_output=True)
            # -f in case a project's ignore rules cover the directory. The
            # sync-exclude file is committed even when no sync record was written.
            to_add = [SETTINGS_FILE] if recorded else []
            if excludes_written:
                to_add.append(SYNC_EXCLUDE_FILE)
            for kept in to_add:
                subprocess.run(
                    ["git", "add", "-f", "--", kept.as_posix()],
                    check=True,
                    capture_output=True,
                )
            commit_msg = """
chore: remove template management suite

Auto-removed by setup_repo.py to keep the consumer project free of
template-only tooling:

- tools/pyproject_template/ (manage.py, setup_repo.py, configure.py,
  cleanup.py, check_template_updates.py, three_way.py, settings.py,
  repo_settings.py, utils.py, __init__.py)
- docs/template/
- bootstrap.py
- Template nav section in mkdocs.yml

Kept: .config/pyproject_template/settings.toml, the template commit and
date this project was made from, so the template can be synced later, and
.config/pyproject_template/sync-exclude.toml, which lists the removed paths
so the sync check and the doc tests know they are gone.

To reinstall the template-sync suite later, run:
  curl -sSL https://raw.githubusercontent.com/endavis/pyproject-template/main/bootstrap.py \\
      | python3 - --sync --yes

🤖 Generated with setup-repo.py"""

            subprocess.run(
                ["git", "commit", "-m", commit_msg, "--no-verify"],
                check=True,
                capture_output=True,
            )
            subprocess.run(["git", "push"], check=True, capture_output=True)
            Logger.success("Template management suite removed, committed, and pushed")

        except Exception as e:
            Logger.warning(f"Template suite cleanup failed: {e}")
            Logger.info(
                "You can remove the template suite manually later by running "
                "`python tools/pyproject_template/cleanup.py --all` from the project root."
            )
            import traceback

            traceback.print_exc()

    def verify_post_cleanup(self) -> None:
        """Run ``doit code_check`` after template suite cleanup; log on failure.

        The wizard already runs ``doit code_check`` inside
        :meth:`setup_development_environment`, but that runs *before*
        :meth:`cleanup_template_suite` removes ``bootstrap.py`` and the
        template management suite. Any task command that references files
        which cleanup just deleted would slip through undetected.

        This method re-runs ``uv run doit code_check`` in the cloned project
        directory after cleanup. Failure is treated leniently — matching the
        pattern in :meth:`setup_development_environment`: the wizard prints
        a clear diagnostic and continues to :meth:`print_manual_steps`. It
        does **not** ``sys.exit``, because the GitHub repo has already been
        created and partially configured; forcing an exit here would leave
        the user with a half-set-up remote and no friendly path forward.
        """
        Logger.step("Verifying project after cleanup (doit code_check)...")

        try:
            check_result = subprocess.run(
                ["uv", "run", "doit", "code_check"],
                capture_output=False,
                text=True,
            )
        except FileNotFoundError as e:
            # uv not on PATH in this shell; surface the diagnostic but
            # do not raise — the user can re-run manually.
            Logger.warning(f"Post-cleanup validation could not run: {e}")
            Logger.info(
                "Validation failed *after* cleanup — the repo was created but "
                "`doit code_check` currently fails; see output above"
            )
            return

        if check_result.returncode != 0:
            Logger.warning(
                f"Post-cleanup `doit code_check` returned non-zero exit status "
                f"{check_result.returncode}"
            )
            Logger.info(
                "Validation failed *after* cleanup — the repo was created but "
                "`doit code_check` currently fails; see output above"
            )
            return

        Logger.success("Post-cleanup validation checks passed")

    def apply_repository_settings(self) -> bool:
        """Apply the clone's committed settings, labels and Actions policy.

        Runs in the clone, after :meth:`cleanup_template_suite` (the last push to
        ``main``), so the files it reads are the generated project's own. The branch rules
        go last: they require signed commits and a pull request, which this wizard's own
        pushes are not. An aborted run therefore leaves the settings, labels and rules
        unapplied until ``manage.py repo`` is run (#1403, #1487). It never raises.

        Returns:
            True when every step succeeded.
        """
        return bool(_update_all_repo_settings(repo_full=self.config["repo_full"]))

    def print_manual_steps(self) -> None:
        """Print manual steps that need to be completed."""
        print()
        print(
            f"{Colors.CYAN}╔═══════════════════════════════════════════════════════════╗{Colors.NC}"
        )
        print(
            f"{Colors.CYAN}║                  Setup Complete! 🎉                       ║{Colors.NC}"
        )
        print(
            f"{Colors.CYAN}╚═══════════════════════════════════════════════════════════╝{Colors.NC}"
        )
        print()
        Logger.success(
            f"Repository created and configured: https://github.com/{self.config['repo_full']}"
        )
        print()

        Logger.step("Manual steps required:")
        print()
        print(f"  {Colors.YELLOW}[ ]{Colors.NC} Set up publishing (uses OIDC trusted publishers):")
        print("      uv run doit repo_publish_setup")
        print("      Publishing needs no token secret: PyPI and TestPyPI trust this repository.")
        print()
        print(f"  {Colors.YELLOW}[ ]{Colors.NC} The local v0.0.0 baseline tag stays local:")
        print("      Pushing it (git push origin v0.0.0) starts the release workflow.")
        print()
        print(f"  {Colors.YELLOW}[ ]{Colors.NC} Enable Codecov uploads (optional, uses OIDC):")
        print(
            f"      gh variable set CODECOV_ENABLED --body true --repo {self.config['repo_full']}"
        )
        print()
        print(f"  {Colors.YELLOW}[ ]{Colors.NC} Review and adjust repository settings:")
        print(f"      https://github.com/{self.config['repo_full']}/settings")
        print()
        print(f"  {Colors.YELLOW}[ ]{Colors.NC} Review branch protection rulesets:")
        print(f"      https://github.com/{self.config['repo_full']}/settings/rules")
        print()
        print(f"  {Colors.YELLOW}[ ]{Colors.NC} Invite collaborators (if needed):")
        print(f"      https://github.com/{self.config['repo_full']}/settings/access")
        print()

        Logger.info(
            "Template tooling was auto-removed. To reinstall the template-sync "
            "suite later, run: curl -sSL "
            "https://raw.githubusercontent.com/endavis/pyproject-template/main/bootstrap.py "
            "| python3 - --sync --yes"
        )
        print()

        Logger.step("You're all set!")
        print()
        repo_path = os.path.join(self.start_dir, self.config["repo_name"])
        print(f"  {Colors.GREEN}✓{Colors.NC} Repository cloned to: {repo_path}")
        print(f"  {Colors.GREEN}✓{Colors.NC} Dependencies installed")
        print(f"  {Colors.GREEN}✓{Colors.NC} Pre-commit hooks configured")
        print(f"  {Colors.GREEN}✓{Colors.NC} Code formatted and validated")
        print()
        print("  Navigate to your repository and start developing:")
        print(f"     cd {self.config['repo_name']}")
        print()

        Logger.info(
            f"Documentation: https://github.com/{self.config['repo_full']}/blob/main/README.md"
        )
        print()

    def provision(self) -> int:
        """Create, configure and finish the repository (shared by the wizard and create).

        ``self.config`` must be filled in (and valid: see :meth:`validate_config`).

        Order of operations:
        1. Create GitHub repository (fail fast if there are auth/permission issues)
        2. Clone repository locally
        3. Configure local files (one implementation, ``configure.run_configure``)
           and the development environment. A configuration failure stops here:
           nothing later runs, so no settings, labels or branch rules are applied.
        4. Remove template management suite from the consumer project and write
           the sync record (the wizard's last push to ``main``)
        5. Apply the committed settings, labels, Actions policy and branch rules
           (:meth:`apply_repository_settings`), after the last push to ``main``.
           The generated clone supplies every value; nothing is read from the
           template repository. An aborted run leaves them unapplied until
           ``manage.py repo`` is run.
        6. Re-run ``doit code_check`` to confirm the post-cleanup tree is valid

        Returns:
            0 on success, 1 when configuration failed.
        """
        # CodeQL scanning is NOT set up here: it runs from the committed
        # .github/workflows/codeql.yml workflow that the template generator
        # copies into the new repo automatically.
        self.create_github_repository()

        # Now clone and configure locally
        self.clone_repository()
        try:
            self.configure_placeholders()
        except ConfigurationFailed as failure:
            self.report_configuration_failure(failure)
            return 1
        self.setup_development_environment()

        # Remove the template management suite from the spawned project.
        # Consumers don't use or maintain the template's own tooling; they
        # can re-install it later with `bootstrap.py --sync` if desired.
        self.cleanup_template_suite()

        # Apply the settings, labels, Actions policy and branch rules last, after the
        # final push to main: the rules require signed commits and a pull request,
        # which this wizard's own pushes are not. The tasks run in the clone with
        # its installed environment, and its committed files supply every value
        # (#1403, #1487). An aborted run leaves them unapplied until `manage.py repo`.
        self.apply_repository_settings()

        # Re-run `doit code_check` after cleanup to catch any stale references
        # that survived the template-suite removal. Lenient — logs a
        # diagnostic and continues on failure so the wizard still reaches
        # print_manual_steps.
        self.verify_post_cleanup()

        self.print_manual_steps()
        return 0

    def run(self) -> None:
        """Run the complete setup process: gather answers, then :meth:`provision`."""
        self.print_banner()
        self.check_requirements()
        self.gather_inputs()
        exit_code = self.provision()
        if exit_code != 0:
            sys.exit(exit_code)


def main() -> None:
    """Main entry point."""
    try:
        setup = RepositorySetup()
        setup.run()
    except KeyboardInterrupt:
        print()
        Logger.warning("Setup cancelled by user")
        sys.exit(1)
    except Exception as e:
        print()
        Logger.error(f"Setup failed with unexpected error: {e}")
        print()
        print("This is likely a bug in the setup script.")
        print("Please report this issue with the error details above at:")
        print("  https://github.com/endavis/pyproject-template/issues")
        print()

        # Show traceback for debugging
        import traceback

        print("Full traceback:")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    print("This script should not be run directly.")
    print("Please use: python manage.py")
    sys.exit(1)

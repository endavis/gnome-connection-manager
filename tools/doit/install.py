"""Installation-related doit tasks."""

from typing import Any

from doit.tools import title_with_actions

from .base import warn_if_env_drifted
from .install_tools import create_install_task

_DIRENV_POST_INSTALL_MESSAGE = (
    "\nIMPORTANT: Add direnv hook to your shell:\n"
    "  Bash: echo 'eval \"$(direnv hook bash)\"'\n"
    "  Zsh:  echo 'eval \"$(direnv hook zsh)\"'"
)


def task_install_project() -> dict[str, Any]:
    """Install package with dependencies."""
    return {
        "actions": [
            "uv sync",
        ],
        "title": title_with_actions,
    }


def task_deps_check() -> dict[str, Any]:
    """Warn, without failing, when the installed environment has drifted from ``uv.lock``.

    `doit code_check` and `doit code_test` depend on this task first (#1033): it is the
    on-purpose replacement for the `uv-sync-on-pull`/`uv-sync-on-checkout`
    pre-commit hooks that used to run `uv sync` automatically on `git
    checkout`/`git pull`. It runs only when a developer runs a `doit` task on
    a branch they have already decided to trust, and never syncs by itself —
    it just names the command to run.
    """
    return {
        "actions": [warn_if_env_drifted],
        "title": title_with_actions,
        "verbosity": 2,
    }


def task_install_dev() -> dict[str, Any]:
    """Install package with dev dependencies."""
    return {
        "actions": [
            "uv sync --all-extras --dev",
        ],
        "title": title_with_actions,
    }


def task_install_gh() -> dict[str, Any]:
    """Install GitHub CLI for repository operations."""
    return create_install_task(
        name="gh",
        repo="cli/cli",
        asset_patterns={},
        # Asset names as published: gh_<version>_linux_{amd64,arm64}.tar.gz and
        # gh_<version>_macOS_{amd64,arm64}.zip (note the capital "macOS").
        url_template={
            "linux": "https://github.com/cli/cli/releases/download/v{version}/gh_{version}_linux_{arch}.tar.gz",
            "darwin": "https://github.com/cli/cli/releases/download/v{version}/gh_{version}_macOS_{arch}.zip",
        },
        extract_binaries=["gh"],
        version_cmd=["gh", "--version"],
        prefer_brew=False,
    )


def task_install_direnv() -> dict[str, Any]:
    """Install direnv for automatic environment loading."""
    return create_install_task(
        name="direnv",
        repo="direnv/direnv",
        asset_patterns={},
        # Asset names as published: direnv.linux-{amd64,arm64}, direnv.darwin-{amd64,arm64}.
        url_template={
            "linux": "https://github.com/direnv/direnv/releases/download/v{version}/direnv.linux-{arch}",
            "darwin": "https://github.com/direnv/direnv/releases/download/v{version}/direnv.darwin-{arch}",
        },
        version_cmd=["direnv", "--version"],
        prefer_brew=False,
        post_install_message=_DIRENV_POST_INSTALL_MESSAGE,
    )


def task_install_jq() -> dict[str, Any]:
    """Install jq for the statusline scripts and other JSON processing."""
    return create_install_task(
        name="jq",
        repo="jqlang/jq",
        asset_patterns={},
        url_template={
            "linux": "https://github.com/jqlang/jq/releases/download/{version}/jq-linux-{arch}",
            "darwin": "https://github.com/jqlang/jq/releases/download/{version}/jq-macos-{arch}",
        },
        version_cmd=["jq", "--version"],
        prefer_brew=False,
    )

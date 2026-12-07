"""Code quality-related doit tasks."""

from typing import Any

from doit.tools import title_with_actions

from .base import optional_root_dirs, optional_root_files, success_message


def task_code_lint() -> dict[str, Any]:
    """Run ruff linting."""
    extras = optional_root_files("bootstrap.py") + optional_root_dirs("examples")
    return {
        "actions": ["uv run ruff check --output-format=concise src/ tests/ tools/" + extras],
        "title": title_with_actions,
        "verbosity": 0,
    }


def task_code_format() -> dict[str, Any]:
    """Format code with ruff."""
    extras = optional_root_files("bootstrap.py") + optional_root_dirs("examples")
    return {
        "actions": [
            "uv run ruff format src/ tests/ tools/" + extras,
            "uv run ruff check --fix src/ tests/ tools/" + extras,
        ],
        "title": title_with_actions,
    }


def task_code_format_check() -> dict[str, Any]:
    """Check code formatting without modifying files."""
    extras = optional_root_files("bootstrap.py") + optional_root_dirs("examples")
    return {
        "actions": ["uv run ruff format --check src/ tests/ tools/" + extras],
        "title": title_with_actions,
        "verbosity": 0,
    }


def task_code_type_check() -> dict[str, Any]:
    """Run mypy type checking (uses pyproject.toml configuration)."""
    # Covers tools/ and tests/, not just tools/doit/: narrower scopes let real
    # errors in tools/hooks/ and tests/ pass a green `doit code_check`. See #700.
    return {
        "actions": ["uv run mypy src/ tools/ tests/" + optional_root_files("bootstrap.py")],
        "title": title_with_actions,
        "verbosity": 0,
    }


def task_code_deadcode() -> dict[str, Any]:
    """Detect dead code with vulture (uses pyproject.toml configuration)."""
    return {
        "actions": ["uv run vulture"],
        "title": title_with_actions,
    }


def task_code_complexity() -> dict[str, Any]:
    """Analyze cyclomatic complexity with radon (A-F grades, A is best)."""
    return {
        "actions": ["uv run radon cc src/ -a -s"],
        "title": title_with_actions,
    }


def task_code_maintainability() -> dict[str, Any]:
    """Analyze maintainability index with radon (A-F grades, A is best)."""
    return {
        "actions": ["uv run radon mi src/ -s"],
        "title": title_with_actions,
    }


def task_code_check() -> dict[str, Any]:
    """Run all checks (format, lint, type, dead code, security, audit, spell, wheel, docs, test).

    ``deps_check`` runs first (#1033): it warns, without failing, when the
    environment has drifted from ``uv.lock``, replacing the
    ``post-merge``/``post-checkout`` pre-commit hooks that used to auto-sync
    on checkout.
    """
    return {
        "actions": [success_message],
        "task_dep": [
            "deps_check",
            "code_format_check",
            "code_lint",
            "code_type_check",
            "code_deadcode",
            "code_security",
            "deps_audit",
            "code_spell_check",
            "package_wheel_check",
            "docs_build",
            "code_test",
        ],
        "title": title_with_actions,
    }

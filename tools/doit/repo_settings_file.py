"""Reader for ``.github/repo-settings.toml``, the managed repository settings (#1487).

Pure: it reads and validates the file and makes no ``gh`` call. Nothing here starts with
``task_``: ``discover_tasks()`` collects those names as tasks.

Every problem is collected and raised as one ``ValueError`` that names the file and each
key path. A key or table left out of the file is not managed.
"""

import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_SETTINGS_FILE = ".github/repo-settings.toml"

REPOSITORY_KEYS: dict[str, type] = {
    "has_issues": bool,
    "has_wiki": bool,
    "has_projects": bool,
    "has_discussions": bool,
    "allow_squash_merge": bool,
    "allow_merge_commit": bool,
    "allow_rebase_merge": bool,
    "allow_auto_merge": bool,
    "allow_update_branch": bool,
    "delete_branch_on_merge": bool,
    "squash_merge_commit_title": str,
    "squash_merge_commit_message": str,
    "merge_commit_title": str,
    "merge_commit_message": str,
    "web_commit_signoff_required": bool,
    "allow_forking": bool,
}

FORBIDDEN_KEYS: frozenset[str] = frozenset(
    {"visibility", "private", "name", "description", "homepage"}
)

_ALLOWED_VALUES: dict[str, frozenset[str]] = {
    "squash_merge_commit_title": frozenset({"PR_TITLE", "COMMIT_OR_PR_TITLE"}),
    "squash_merge_commit_message": frozenset({"PR_BODY", "COMMIT_MESSAGES", "BLANK"}),
    "merge_commit_title": frozenset({"PR_TITLE", "MERGE_MESSAGE"}),
    "merge_commit_message": frozenset({"PR_BODY", "PR_TITLE", "BLANK"}),
}

SECURITY_KEYS: tuple[str, ...] = (
    "secret_scanning",
    "secret_scanning_push_protection",
    "dependabot_security_updates",
    "vulnerability_alerts",
)
_SECURITY_VALUES = frozenset({"enabled", "disabled"})
_PAGES_PATHS = frozenset({"/", "/docs"})
_ACTIONS_VALUES: dict[str, frozenset[str]] = {
    "fork_pr_approval": frozenset(
        {
            "first_time_contributors_new_to_github",
            "first_time_contributors",
            "all_external_contributors",
        }
    ),
}
_TABLES = frozenset({"repository", "security", "code_scanning", "pages", "actions", "rulesets"})
_RULESET_KEYS = frozenset({"name", "target", "enforcement", "bypass_actors", "conditions", "rules"})
_NEVER_MANAGED = "belongs to one project and is never managed"


@dataclass(frozen=True)
class RepoSettings:
    """The validated content of the settings file. An empty table means not managed."""

    repository: dict[str, Any] = field(default_factory=dict)
    security: dict[str, str] = field(default_factory=dict)
    code_scanning: dict[str, str] = field(default_factory=dict)
    pages: dict[str, str] = field(default_factory=dict)
    actions: dict[str, str] = field(default_factory=dict)
    rulesets: tuple[dict[str, Any], ...] = ()


def _table(data: dict[str, Any], name: str, errors: list[str]) -> dict[str, Any]:
    """Return table *name*, or ``{}`` after recording an error when it is not a table."""
    value = data.get(name, {})
    if not isinstance(value, dict):
        errors.append(f"[{name}] must be a table")
        return {}
    return value


def _check_repository(table: dict[str, Any], errors: list[str]) -> None:
    for key, value in table.items():
        if key in FORBIDDEN_KEYS:
            errors.append(f"[repository].{key} {_NEVER_MANAGED}")
        elif key not in REPOSITORY_KEYS:
            errors.append(f"[repository].{key} is not a known setting")
        elif REPOSITORY_KEYS[key] is bool:
            if type(value) is not bool:
                errors.append(f"[repository].{key} must be true or false")
        elif not isinstance(value, str):
            errors.append(f"[repository].{key} must be a string")
        elif value not in _ALLOWED_VALUES[key]:
            allowed = ", ".join(sorted(_ALLOWED_VALUES[key]))
            errors.append(f"[repository].{key} must be one of: {allowed}")


def _check_choice(
    table: dict[str, Any], name: str, allowed: dict[str, frozenset[str]], errors: list[str]
) -> None:
    for key, value in table.items():
        if key not in allowed:
            errors.append(f"[{name}].{key} is not a known setting")
        elif not isinstance(value, str) or value not in allowed[key]:
            errors.append(f"[{name}].{key} must be one of: {', '.join(sorted(allowed[key]))}")


def _check_rulesets(raw: object, errors: list[str]) -> tuple[dict[str, Any], ...]:
    if raw is None:
        return ()
    if not isinstance(raw, list):
        errors.append("[[rulesets]] must be an array of tables")
        return ()
    names: set[str] = set()
    for index, ruleset in enumerate(raw):
        where = f"rulesets[{index}]"
        if not isinstance(ruleset, dict):
            errors.append(f"{where} must be a table")
            continue
        for key in ruleset:
            if key not in _RULESET_KEYS:
                errors.append(f"{where}.{key} is not a known ruleset key")
        for key in ("name", "target", "enforcement"):
            if not isinstance(ruleset.get(key), str) or not ruleset.get(key):
                errors.append(f"{where}.{key} is required and must be a string")
        name = ruleset.get("name")
        if isinstance(name, str):
            if name in names:
                errors.append(f"{where}.name '{name}' is used by another ruleset")
            names.add(name)
        rules = ruleset.get("rules")
        if not isinstance(rules, list):
            errors.append(f"{where}.rules is required and must be an array of tables")
            continue
        for rule_index, rule in enumerate(rules):
            if not isinstance(rule, dict) or not isinstance(rule.get("type"), str):
                errors.append(f"{where}.rules[{rule_index}].type is required and must be a string")
    return tuple(r for r in raw if isinstance(r, dict))


def load_repo_settings(path: Path) -> RepoSettings:
    """Read and validate the settings file at *path*.

    Raises:
        ValueError: The file is missing, is not valid TOML, or has problems. The message
            names the file and every key path that is wrong.
    """
    try:
        with path.open("rb") as fh:
            data = tomllib.load(fh)
    except FileNotFoundError as exc:
        raise ValueError(f"{path}: the settings file does not exist") from exc
    except (tomllib.TOMLDecodeError, OSError) as exc:
        raise ValueError(f"could not read {path}: {exc}") from exc

    errors: list[str] = []
    for key in data:
        if key in FORBIDDEN_KEYS:
            errors.append(f"{key} {_NEVER_MANAGED}")
        elif key not in _TABLES:
            errors.append(f"{key} is not a known table")

    repository = _table(data, "repository", errors)
    security = _table(data, "security", errors)
    code_scanning = _table(data, "code_scanning", errors)
    pages = _table(data, "pages", errors)
    actions = _table(data, "actions", errors)

    _check_repository(repository, errors)
    _check_choice(security, "security", dict.fromkeys(SECURITY_KEYS, _SECURITY_VALUES), errors)
    _check_choice(
        code_scanning, "code_scanning", {"default_setup": frozenset({"not-configured"})}, errors
    )
    for key, value in pages.items():
        if key == "branch":
            if not isinstance(value, str) or not value:
                errors.append("[pages].branch must be a branch name")
        elif key == "path":
            if not isinstance(value, str) or value not in _PAGES_PATHS:
                errors.append("[pages].path must be one of: /, /docs")
        else:
            errors.append(f"[pages].{key} is not a known setting")
    _check_choice(actions, "actions", _ACTIONS_VALUES, errors)
    rulesets = _check_rulesets(data.get("rulesets"), errors)

    if errors:
        raise ValueError(f"{path}: " + "; ".join(errors))
    return RepoSettings(
        repository=repository,
        security=security,
        code_scanning=code_scanning,
        pages=pages,
        actions=actions,
        rulesets=rulesets,
    )

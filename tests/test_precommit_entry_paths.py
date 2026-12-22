"""Guard that no ``.pre-commit-config.yaml`` hook entry names a missing path (#1407).

The mypy hook once named ``bootstrap.py``, which cleanup deletes, so every commit in a
configured project failed. The test names no template-only file, so it ships and holds
after cleanup too.
"""

from __future__ import annotations

import shlex
from pathlib import Path
from typing import Any

import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
CONFIG = REPO_ROOT / ".pre-commit-config.yaml"


def _entries(config: dict[str, Any]) -> list[tuple[str, str]]:
    """Return ``(hook id, entry)`` for every hook that declares an entry."""
    return [
        (hook["id"], hook["entry"])
        for repo in config.get("repos", [])
        for hook in repo.get("hooks", [])
        if "entry" in hook
    ]


def _missing_paths(config: dict[str, Any], root: Path) -> list[str]:
    """Return ``hook: path`` for each path-like entry token that does not exist under root."""
    missing: list[str] = []
    for hook_id, entry in _entries(config):
        for token in shlex.split(entry):
            if token.startswith("-") or any(c.isspace() for c in token):
                continue
            if ("/" in token or token.endswith(".py")) and not (root / token).exists():
                missing.append(f"{hook_id}: {token}")
    return missing


def test_hook_entries_name_no_missing_path() -> None:
    config = yaml.safe_load(CONFIG.read_text(encoding="utf-8"))
    assert _missing_paths(config, REPO_ROOT) == []


def test_missing_path_is_detected(tmp_path: Path) -> None:
    (tmp_path / "src").mkdir()
    config = {
        "repos": [
            {"hooks": [{"id": "mypy", "entry": "uv run mypy src/ gone.py"}]},
        ]
    }
    assert _missing_paths(config, tmp_path) == ["mypy: gone.py"]

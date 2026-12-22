"""The suite must collect and type-check when ``tests/`` has an ``__init__.py`` (#1448).

A project that adopts a ``tests/__init__.py`` makes pytest import the test files as
``tests.test_x`` and stop putting ``tests/`` itself on ``sys.path``. The shipped tests
import their shared helpers by bare name (``from agent_roster import ...``), so
collection failed with ``ModuleNotFoundError`` until ``pyproject.toml`` listed
``tests`` in pytest's ``pythonpath``. mypy is not configured by the template for that
layout (#1351); a project sets ``mypy_path`` and ``explicit_package_bases`` itself, or it
reports the helpers under two module names. The mypy test passes those two documented
options on the command line, so it does not depend on what the project's ``[tool.mypy]``
already says and never writes a duplicate TOML key.

These tests build a scratch project in ``tmp_path`` (the real ``pyproject.toml``, the
shared helpers, one probe test that imports them, and an ``__init__.py``) and run
pytest and mypy there in a subprocess, so the real suite is never collected twice.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
HELPERS = ("agent_roster.py", "doc_scan.py", "hook_loader.py")
PROBE = '''"""Probe: imports every shared helper by bare name."""

import agent_roster
import doc_scan
import hook_loader


def test_helpers_import() -> None:
    assert agent_roster and doc_scan and hook_loader
'''


@pytest.fixture
def package_layout(tmp_path: Path) -> Path:
    """A scratch project whose ``tests/`` is a package."""
    shutil.copy(REPO_ROOT / "pyproject.toml", tmp_path / "pyproject.toml")
    tests = tmp_path / "tests"
    tests.mkdir()
    (tests / "__init__.py").write_text("")
    for name in HELPERS:
        shutil.copy(REPO_ROOT / "tests" / name, tests / name)
    (tests / "test_probe.py").write_text(PROBE)
    return tmp_path


def _run(
    root: Path, *args: str, extra_env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    # A clean environment, so the outer run's options and current-test marker
    # do not leak into the inner one.
    env = {
        k: v for k, v in os.environ.items() if k not in {"PYTEST_ADDOPTS", "PYTEST_CURRENT_TEST"}
    }
    env.update(extra_env or {})
    return subprocess.run(
        [sys.executable, "-m", *args],
        cwd=root,
        env=env,
        capture_output=True,
        text=True,
        timeout=240,
        check=False,
    )


def test_collects_with_a_tests_package(package_layout: Path) -> None:
    result = _run(package_layout, "pytest", "--collect-only", "-q", "-p", "no:cacheprovider")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "test_probe.py::test_helpers_import" in result.stdout


@pytest.mark.skipif(
    sys.platform == "win32",
    reason=(
        "doit code_type_check runs only in the Linux lint job, and mypy evaluates "
        "sys.platform branches for the host with warn_unreachable on"
    ),
)
def test_type_checks_with_a_tests_package(package_layout: Path) -> None:
    # MYPYPATH is the command-line form of ``mypy_path = ["tests"]``.
    result = _run(
        package_layout,
        "mypy",
        "--no-incremental",
        "--explicit-package-bases",
        "tests/",
        extra_env={"MYPYPATH": "tests"},
    )
    assert result.returncode == 0, result.stdout + result.stderr

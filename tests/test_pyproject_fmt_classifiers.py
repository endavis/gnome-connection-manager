"""`pyproject-fmt` must not change the Python version classifiers (#1418).

`pyproject-fmt` derives `Programming Language :: Python :: 3.x` classifiers from
`requires-python` and from the newest Python it knows. That can be a version the
project does not support yet, which then fails
`tests/test_python_versions_agree.py`. `[tool.pyproject-fmt]
generate_python_version_classifiers = false` in `pyproject.toml` keeps the
declared classifiers.

This test runs `pyproject-fmt` on a copy of the real `pyproject.toml` and checks
the Python version classifiers come out unchanged.

Ships downstream: it reads only `pyproject.toml`, which is downstream-owned
config, and imports neither the package nor `tools/`.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent
PYPROJECT = REPO_ROOT / "pyproject.toml"
PREFIX = "Programming Language :: Python :: "


def _python_classifiers(path: Path) -> list[str]:
    with path.open("rb") as f:
        classifiers: list[str] = tomllib.load(f)["project"]["classifiers"]
    return [c for c in classifiers if c.startswith(PREFIX)]


@pytest.mark.skipif(
    importlib.util.find_spec("pyproject_fmt") is None,
    reason="pyproject-fmt (a dev dependency) is not installed",
)
def test_pyproject_fmt_keeps_python_version_classifiers(tmp_path: Path) -> None:
    copy = tmp_path / "pyproject.toml"
    copy.write_text(PYPROJECT.read_text(encoding="utf-8"), encoding="utf-8")
    before = _python_classifiers(copy)

    # Exit 1 means "file changed" (formatting), which is fine; 2+ is a real error.
    result = subprocess.run(
        [sys.executable, "-m", "pyproject_fmt", str(copy)],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr

    assert _python_classifiers(copy) == before

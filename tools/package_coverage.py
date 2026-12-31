#!/usr/bin/env python3
"""Fail when the project's own package is covered below its own threshold (#1527).

The combined gate, ``fail_under`` under ``[tool.coverage.report]``, measures the package and
``tools/`` together. ``tools/`` is most of the measured code, so that gate would pass with no
package coverage at all. This script reads the coverage data the test run left behind and
reports the package alone, failing below ``[tool.package_coverage] fail_under``. The setting
is not under ``[tool.coverage.*]`` because coverage warns about keys it does not know. It is
80 when the project does not set it.

The package is the ``packages`` entry of ``[tool.hatch.build.targets.wheel]``, so a renamed
package is found without a second setting.

``doit code_coverage`` runs this after its combined run, and the ``coverage`` job in
``.github/workflows/ci.yml`` runs it right after the tests. Neither runs the tests twice:
this only reads the ``.coverage`` data file.

Usage:
    python tools/package_coverage.py [--pyproject pyproject.toml]

Exit status: coverage's own (2 when the package is under its threshold), 1 for a setting that
is not a number from 0 to 100, for no coverage data, and for a package no test measured.
"""

from __future__ import annotations

import argparse
import os
import subprocess  # nosec B404  # subprocess is required to run coverage
import sys
import tomllib
from pathlib import Path
from typing import Any

DEFAULT_FAIL_UNDER = 80.0
SETTING = "[tool.package_coverage] fail_under"


class PackageCoverageError(Exception):
    """The setting, the package path or the coverage data cannot be used."""


def read_pyproject(path: Path) -> dict[str, Any]:
    """Return the parsed ``pyproject.toml``."""
    try:
        with path.open("rb") as fh:
            data: dict[str, Any] = tomllib.load(fh)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        raise PackageCoverageError(f"cannot read {path}: {exc}") from exc
    return data


def read_fail_under(config: dict[str, Any]) -> float:
    """Return the threshold, :data:`DEFAULT_FAIL_UNDER` when the project sets none.

    Raises:
        PackageCoverageError: the value is not a number from 0 to 100 (a bool is not one).
    """
    table = config.get("tool", {}).get("package_coverage", {})
    if "fail_under" not in table:
        return DEFAULT_FAIL_UNDER
    value = table["fail_under"]
    if isinstance(value, bool) or not isinstance(value, int | float) or not 0 <= value <= 100:
        raise PackageCoverageError(f"{SETTING} must be a number from 0 to 100, not {value!r}")
    return float(value)


def read_include(config: dict[str, Any]) -> str:
    """Return the ``--include`` patterns for the packages the wheel ships.

    Patterns use ``/`` on every platform: coverage matches ``/`` against both separators.

    Raises:
        PackageCoverageError: ``[tool.hatch.build.targets.wheel] packages`` is missing or empty.
    """
    wheel = config.get("tool", {}).get("hatch", {}).get("build", {}).get("targets", {})
    packages = wheel.get("wheel", {}).get("packages")
    if (
        not isinstance(packages, list)
        or not packages
        or not all(isinstance(p, str) and p for p in packages)
    ):
        raise PackageCoverageError(
            "[tool.hatch.build.targets.wheel] packages must list the package path"
        )
    return ",".join(f"{Path(p).as_posix().rstrip('/')}/*" for p in packages)


def _data_file() -> Path:
    """The coverage data file the test run wrote (``COVERAGE_FILE`` or ``.coverage``)."""
    return Path(os.environ.get("COVERAGE_FILE") or ".coverage")


def check(pyproject: Path) -> int:
    """Run ``coverage report`` over the package alone; return its exit status."""
    config = read_pyproject(pyproject)
    fail_under = read_fail_under(config)
    include = read_include(config)
    data_file = _data_file()
    if not data_file.is_file():
        raise PackageCoverageError(
            f"no coverage data at {data_file}: run the tests with coverage first"
        )
    command = [
        sys.executable,
        "-m",
        "coverage",
        "report",
        f"--include={include}",
        f"--fail-under={fail_under:g}",
    ]
    status = subprocess.run(command, check=False).returncode
    if status == 0:
        print(f"Package coverage meets {SETTING} = {fail_under:g} ({include}).")
    elif status == 2:
        print(f"Package coverage is under {SETTING} = {fail_under:g} ({include}).", file=sys.stderr)
    else:
        raise PackageCoverageError(
            f"coverage report failed (exit {status}): no file matching {include} was measured"
            f" in {data_file}"
        )
    return status


def main(argv: list[str] | None = None) -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pyproject", type=Path, default=Path("pyproject.toml"))
    args = parser.parse_args(argv)
    try:
        return check(args.pyproject)
    except PackageCoverageError as exc:
        print(f"Package coverage check: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

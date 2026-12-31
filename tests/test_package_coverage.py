"""Tests for tools/package_coverage.py, the coverage gate over the package alone (#1527)."""

from __future__ import annotations

import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.doit.testing import task_code_coverage
from tools.package_coverage import (
    DEFAULT_FAIL_UNDER,
    PackageCoverageError,
    main,
    read_fail_under,
    read_include,
)

ROOT = Path(__file__).resolve().parents[1]
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"
SCRIPT = "tools/package_coverage.py"

# Four of its five statements run on import, so the package is covered 80 percent.
MODULE = "a = 1\nb = 2\nc = 3\n\n\ndef f() -> int:\n    return 4\n"


def _pyproject(packages: str = '["src/pkg"]', setting: str = "") -> str:
    return f"[tool.hatch.build.targets.wheel]\npackages = {packages}\n{setting}"


def _project(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, pyproject: str, *, measure: bool = True
) -> Path:
    """A scratch project; with ``measure`` its package has been run under coverage."""
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    (tmp_path / "src" / "pkg" / "__init__.py").write_text("", encoding="utf-8")
    (tmp_path / "src" / "pkg" / "mod.py").write_text(MODULE, encoding="utf-8")
    (tmp_path / "run.py").write_text(
        "import sys\nsys.path.insert(0, 'src')\nimport pkg.mod\n", encoding="utf-8"
    )
    (tmp_path / "pyproject.toml").write_text(pyproject, encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    # CI's coverage job exports COVERAGE_DEBUG and COVERAGE_DEBUG_FILE (a path under the repo's
    # tmp/, which this scratch directory lacks), and pytest-cov sets COV_CORE_*. The child
    # coverage processes and the script's own `coverage report` would inherit them.
    for name in [n for n in os.environ if n.startswith(("COVERAGE_", "COV_CORE_"))]:
        monkeypatch.delenv(name)
    monkeypatch.setenv("COVERAGE_FILE", str(tmp_path / ".coverage"))
    if measure:
        subprocess.run([sys.executable, "-m", "coverage", "run", "run.py"], check=True)
    return tmp_path / "pyproject.toml"


def _config(text: str) -> dict[str, Any]:
    return tomllib.loads(text)


def test_threshold_defaults_when_unset() -> None:
    assert read_fail_under(_config(_pyproject())) == DEFAULT_FAIL_UNDER == 80.0


def test_threshold_is_read_from_its_own_table() -> None:
    config = _config(_pyproject(setting="[tool.package_coverage]\nfail_under = 92.5\n"))
    assert read_fail_under(config) == 92.5


@pytest.mark.parametrize("value", ["-1", "100.1", '"80"', "true", "[80]"])
def test_bad_threshold_is_rejected(value: str) -> None:
    config = _config(_pyproject(setting=f"[tool.package_coverage]\nfail_under = {value}\n"))
    with pytest.raises(PackageCoverageError, match=r"\[tool.package_coverage\] fail_under"):
        read_fail_under(config)


@pytest.mark.parametrize("value", ["0", "100"])
def test_threshold_ends_are_accepted(value: str) -> None:
    config = _config(_pyproject(setting=f"[tool.package_coverage]\nfail_under = {value}\n"))
    assert read_fail_under(config) == float(value)


def test_include_uses_the_wheel_packages() -> None:
    assert read_include(_config(_pyproject('["src/a", "src/b/"]'))) == "src/a/*,src/b/*"


@pytest.mark.parametrize("config", [{}, _config(_pyproject("[]")), _config(_pyproject("[1]"))])
def test_include_needs_a_package(config: dict[str, Any]) -> None:
    with pytest.raises(PackageCoverageError, match="packages"):
        read_include(config)


def test_passes_at_the_boundary(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    setting = "[tool.package_coverage]\nfail_under = 80\n"
    pyproject = _project(tmp_path, monkeypatch, _pyproject(setting=setting))
    assert main(["--pyproject", str(pyproject)]) == 0


def test_fails_just_above_the_boundary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    setting = "[tool.package_coverage]\nfail_under = 80.5\n"
    pyproject = _project(tmp_path, monkeypatch, _pyproject(setting=setting))
    assert main(["--pyproject", str(pyproject)]) == 2
    assert "[tool.package_coverage] fail_under = 80.5" in capsys.readouterr().err


def test_unset_threshold_is_80(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pyproject = _project(tmp_path, monkeypatch, _pyproject())
    assert main(["--pyproject", str(pyproject)]) == 0  # measured 80, default 80


def test_bad_threshold_fails_the_run(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    setting = "[tool.package_coverage]\nfail_under = 101\n"
    pyproject = _project(tmp_path, monkeypatch, _pyproject(setting=setting))
    assert main(["--pyproject", str(pyproject)]) == 1
    assert "0 to 100" in capsys.readouterr().err


def test_fails_without_coverage_data(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pyproject = _project(tmp_path, monkeypatch, _pyproject(), measure=False)
    assert main(["--pyproject", str(pyproject)]) == 1
    assert "no coverage data" in capsys.readouterr().err


def test_fails_when_no_package_file_was_measured(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    pyproject = _project(tmp_path, monkeypatch, _pyproject('["src/other"]'))
    assert main(["--pyproject", str(pyproject)]) == 1
    assert "was measured" in capsys.readouterr().err


def test_repo_setting_is_valid() -> None:
    with (ROOT / "pyproject.toml").open("rb") as fh:
        config = tomllib.load(fh)
    assert 0 <= read_fail_under(config) <= 100
    assert read_include(config).endswith("/*")


def test_doit_code_coverage_runs_the_package_check() -> None:
    actions = task_code_coverage()["actions"]
    assert actions[-1] == f"uv run python {SCRIPT}"
    assert sum("pytest" in a for a in actions) == 1, "the tests run once"


def test_ci_coverage_job_runs_the_package_check_after_the_tests() -> None:
    steps = yaml.safe_load(CI_YML.read_text(encoding="utf-8"))["jobs"]["coverage"]["steps"]
    runs = [str(s.get("run", "")) for s in steps]
    tests = [i for i, r in enumerate(runs) if "pytest" in r]
    check = [i for i, r in enumerate(runs) if SCRIPT in r]
    assert len(tests) == 1, "the coverage job runs the tests once"
    assert check == [tests[0] + 1], "the package check follows the tests directly"
    assert "always()" in steps[check[0]]["if"] or "!cancelled()" in steps[check[0]]["if"]

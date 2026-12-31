"""Every workflow job that runs steps sets ``timeout-minutes`` (#1520).

Without it a hung job runs until GitHub's own limit of 360 minutes. A job that
calls a reusable workflow with ``uses`` cannot take the key: the called
workflow's jobs carry their own. The test reads whatever workflows exist, so a
project made from the template, and a workflow it adds, are checked too.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOWS_DIR = Path(__file__).parent.parent / ".github" / "workflows"


def jobs_without_timeout(workflow: dict[Any, Any]) -> list[str]:
    """Return the names of the jobs that run steps and set no ``timeout-minutes``."""
    jobs = workflow.get("jobs") or {}
    return [
        name for name, job in jobs.items() if "uses" not in job and "timeout-minutes" not in job
    ]


def _workflow_files() -> list[Path]:
    return sorted([*WORKFLOWS_DIR.glob("*.yml"), *WORKFLOWS_DIR.glob("*.yaml")])


@pytest.mark.parametrize("path", _workflow_files(), ids=lambda p: p.name)
def test_every_job_sets_timeout_minutes(path: Path) -> None:
    workflow = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert jobs_without_timeout(workflow) == [], (
        f"{path.name}: set `timeout-minutes` on these jobs, or a hung job runs 360 minutes"
    )


def test_workflows_were_found() -> None:
    if not WORKFLOWS_DIR.is_dir():
        pytest.skip("this project has no .github/workflows")
    assert _workflow_files()


class TestJobsWithoutTimeout:
    """The check itself, run on small workflows."""

    def test_flags_a_job_without_the_key(self) -> None:
        workflow = {"jobs": {"a": {"runs-on": "x", "steps": []}}}
        assert jobs_without_timeout(workflow) == ["a"]

    def test_passes_a_job_with_the_key(self) -> None:
        workflow = {"jobs": {"a": {"runs-on": "x", "timeout-minutes": 5, "steps": []}}}
        assert jobs_without_timeout(workflow) == []

    def test_ignores_a_job_that_calls_a_workflow(self) -> None:
        workflow = {"jobs": {"a": {"uses": "./.github/workflows/ci.yml"}}}
        assert jobs_without_timeout(workflow) == []

    def test_a_workflow_without_jobs_passes(self) -> None:
        assert jobs_without_timeout({}) == []

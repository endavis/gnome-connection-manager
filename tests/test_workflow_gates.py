"""Tests for the properties that make each GitHub Actions workflow a gate (#1452).

The sibling ``test_*_workflow.py`` files check details of each workflow. These
tests state the properties a gate must keep, so an edit that turns a gate into a
step that always passes fails ``doit code_test``:

- ``merge-gate.yml`` runs on label and push events, and fails without the
  ``ready-to-merge`` label (its real script is run with bash).
- ``ci-complete`` in ``ci.yml`` always runs, needs every other job, and fails
  when a needed job failed or was cancelled (its real script is run with bash).
- No job or step of a gate workflow sets ``continue-on-error``.
- In ``release.yml`` every publishing job needs the tests, names an
  environment, and the tag filter is pinned to a vX.Y.Z glob.
- ``dependabot-automerge.yml`` acts only on dependabot's pull requests.

Each check takes the parsed workflow, so the tests can also run it on a
mutated copy and prove it fails once its property is removed. A project made
from the template may have removed a workflow; its tests are skipped then.
"""

from __future__ import annotations

import copy
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, ClassVar

import pytest
import yaml

WORKFLOWS_DIR = Path(__file__).parent.parent / ".github" / "workflows"

# Workflows a branch-protection or publishing decision rests on. Reusable
# workflows they call are added by ``_gate_workflow_names``.
GATE_WORKFLOWS = ("ci.yml", "merge-gate.yml", "pr-checks.yml", "release.yml")

needs_bash = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None,
    reason="runs the step's bash script; needs a POSIX bash",
)


def _load(name: str) -> dict[Any, Any]:
    """Parse a workflow, skipping the test when the project removed it.

    PyYAML parses the ``on`` key as the boolean ``True``; ``_triggers`` reads it.
    """
    path = WORKFLOWS_DIR / name
    if not path.exists():
        pytest.skip(f"{name} is not part of this project")
    data: dict[Any, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def _triggers(workflow: dict[Any, Any]) -> dict[str, Any]:
    triggers = workflow.get("on", workflow.get(True))
    assert isinstance(triggers, dict), "workflow 'on' must be a mapping"
    return {str(k): v for k, v in triggers.items()}


def _needs(job: dict[str, Any]) -> list[str]:
    needs = job.get("needs", [])
    return [needs] if isinstance(needs, str) else list(needs)


def _needs_closure(jobs: dict[str, Any], name: str) -> set[str]:
    """Return every job ``name`` depends on, directly or not."""
    seen: set[str] = set()
    todo = _needs(jobs[name])
    while todo:
        dep = todo.pop()
        if dep not in seen:
            seen.add(dep)
            todo.extend(_needs(jobs[dep]))
    return seen


def _run_bash(script: str, extra_env: dict[str, str] | None = None) -> int:
    return subprocess.run(
        ["bash", "-c", script],
        env={**os.environ, **(extra_env or {})},
        capture_output=True,
        text=True,
        check=False,
    ).returncode


def _single_run_script(job: dict[str, Any]) -> str:
    scripts = [str(s["run"]) for s in job["steps"] if "run" in s]
    assert len(scripts) == 1, "gate job must have exactly one run script"
    return scripts[0]


# --- merge-gate.yml ---------------------------------------------------------


def check_merge_gate_triggers(workflow: dict[Any, Any]) -> None:
    pr = _triggers(workflow).get("pull_request")
    assert isinstance(pr, dict), "merge gate must run on pull_request"
    types = set(pr.get("types", []))
    missing = {"opened", "reopened", "labeled", "unlabeled", "synchronize"} - types
    assert not missing, f"merge gate must run on {sorted(missing)}"


_CONTAINS = re.compile(r"\$\{\{\s*contains\([^}]*\)\s*\}\}")


def _merge_gate_exit_code(workflow: dict[Any, Any], label_present: bool) -> int:
    script = _single_run_script(workflow["jobs"]["require-label"])
    replaced, count = _CONTAINS.subn("true" if label_present else "false", script)
    assert count == 1, "merge gate script must test the label with one contains() expression"
    assert "ready-to-merge" in script
    return _run_bash(replaced)


def check_merge_gate_fails_without_label(workflow: dict[Any, Any]) -> None:
    assert _merge_gate_exit_code(workflow, label_present=True) == 0
    assert _merge_gate_exit_code(workflow, label_present=False) != 0


class TestMergeGate:
    def test_runs_when_label_changes_or_commits_are_pushed(self) -> None:
        check_merge_gate_triggers(_load("merge-gate.yml"))

    def test_job_is_not_skippable(self) -> None:
        job = _load("merge-gate.yml")["jobs"]["require-label"]
        assert "if" not in job
        assert "continue-on-error" not in job

    @needs_bash
    def test_script_fails_without_the_label_and_passes_with_it(self) -> None:
        check_merge_gate_fails_without_label(_load("merge-gate.yml"))

    def test_checks_reject_a_gate_without_its_property(self) -> None:
        workflow = _load("merge-gate.yml")
        no_unlabeled = copy.deepcopy(workflow)
        _triggers(no_unlabeled)["pull_request"]["types"].remove("unlabeled")
        no_unlabeled = {"on": _triggers(no_unlabeled), "jobs": no_unlabeled["jobs"]}
        with pytest.raises(AssertionError):
            check_merge_gate_triggers(no_unlabeled)

    @needs_bash
    def test_checks_reject_a_gate_that_always_passes(self) -> None:
        workflow = copy.deepcopy(_load("merge-gate.yml"))
        job = workflow["jobs"]["require-label"]
        job["steps"][0]["run"] = _CONTAINS.sub("true", job["steps"][0]["run"]).replace(
            "exit 1", "exit 0"
        )
        # The expression is gone, so the script no longer tests the label.
        with pytest.raises(AssertionError):
            check_merge_gate_fails_without_label(workflow)


# --- ci.yml: ci-complete ----------------------------------------------------


def check_ci_complete_shape(workflow: dict[Any, Any]) -> None:
    jobs = workflow["jobs"]
    job = jobs["ci-complete"]
    assert str(job.get("if", "")).strip() == "always()", "ci-complete must always run"
    left_out = set(jobs) - {"ci-complete"} - set(_needs(job))
    assert not left_out, f"ci-complete does not need {sorted(left_out)}"


_RESULT = re.compile(r"\$\{\{\s*needs\.([A-Za-z0-9_-]+)\.result\s*\}\}")


def _ci_complete_exit_code(
    workflow: dict[Any, Any], results: dict[str, str], full_matrix: str = ""
) -> int:
    script = _single_run_script(workflow["jobs"]["ci-complete"])
    return _run_bash(
        _RESULT.sub(lambda m: results[m.group(1)], script), {"FULL_MATRIX": full_matrix}
    )


def check_ci_complete_script(workflow: dict[Any, Any], tolerated_skips: set[str]) -> None:
    needed = _needs(workflow["jobs"]["ci-complete"])
    ok = dict.fromkeys(needed, "success")
    assert _ci_complete_exit_code(workflow, ok) == 0
    for name in needed:
        for result in ("failure", "cancelled"):
            code = _ci_complete_exit_code(workflow, {**ok, name: result})
            assert code != 0, f"ci-complete passes when '{name}' is {result}"
        skipped = {**ok, name: "skipped"}
        if name in tolerated_skips:
            # Tolerated only on a full_matrix run; empty means push or pull_request.
            code = _ci_complete_exit_code(workflow, skipped, "true")
            assert code == 0, f"ci-complete fails when '{name}' is skipped on full_matrix"
            for full_matrix in ("false", ""):
                code = _ci_complete_exit_code(workflow, skipped, full_matrix)
                assert code != 0, f"ci-complete passes when '{name}' is skipped, {full_matrix=!r}"
        else:
            for full_matrix in ("true", "false", ""):
                code = _ci_complete_exit_code(workflow, skipped, full_matrix)
                assert code != 0, f"ci-complete passes when '{name}' is skipped"


class TestCiComplete:
    # coverage is skipped on a full-matrix run (see test_ci_workflow.py); a
    # skip of any other job means setup failed, so it must fail the gate.
    TOLERATED_SKIPS: ClassVar[set[str]] = {"coverage"}

    def test_always_runs_and_needs_every_other_job(self) -> None:
        check_ci_complete_shape(_load("ci.yml"))

    @needs_bash
    def test_script_fails_when_a_needed_job_did_not_succeed(self) -> None:
        check_ci_complete_script(_load("ci.yml"), self.TOLERATED_SKIPS)

    def test_a_job_left_out_of_needs_is_rejected(self) -> None:
        workflow = copy.deepcopy(_load("ci.yml"))
        workflow["jobs"]["ci-complete"]["needs"].remove("docs")
        with pytest.raises(AssertionError, match="docs"):
            check_ci_complete_shape(workflow)

    def test_a_new_job_is_rejected_until_ci_complete_needs_it(self) -> None:
        workflow = copy.deepcopy(_load("ci.yml"))
        workflow["jobs"]["brand-new"] = {"runs-on": "ubuntu-latest", "steps": []}
        with pytest.raises(AssertionError, match="brand-new"):
            check_ci_complete_shape(workflow)

    def test_without_always_is_rejected(self) -> None:
        workflow = copy.deepcopy(_load("ci.yml"))
        del workflow["jobs"]["ci-complete"]["if"]
        with pytest.raises(AssertionError, match="always"):
            check_ci_complete_shape(workflow)


# --- continue-on-error ------------------------------------------------------


def _reusable_workflows(workflow: dict[Any, Any]) -> list[str]:
    prefix = "./.github/workflows/"
    return [
        str(job["uses"])[len(prefix) :]
        for job in workflow["jobs"].values()
        if str(job.get("uses", "")).startswith(prefix)
    ]


def _gate_workflow_names() -> list[str]:
    names: list[str] = []
    todo = [n for n in GATE_WORKFLOWS if (WORKFLOWS_DIR / n).exists()]
    while todo:
        name = todo.pop()
        if name not in names:
            names.append(name)
            todo.extend(_reusable_workflows(_load(name)))
    return sorted(names)


def _is_enabled(value: object) -> bool:
    """True unless the value is a literal false (an expression string may be true)."""
    return not (value is False or (isinstance(value, str) and value.strip().lower() == "false"))


def continue_on_error_sites(workflow: dict[Any, Any], only: set[str] | None = None) -> list[str]:
    """Return ``job`` / ``job/step`` names that set ``continue-on-error``."""
    found: list[str] = []
    for name, job in workflow["jobs"].items():
        if only is not None and name not in only:
            continue
        if "continue-on-error" in job and _is_enabled(job["continue-on-error"]):
            found.append(name)
        for index, step in enumerate(job.get("steps", [])):
            if "continue-on-error" in step and _is_enabled(step["continue-on-error"]):
                found.append(f"{name}/step {index}")
    return found


class TestNoContinueOnError:
    def test_no_job_or_step_in_a_gate_workflow_sets_it(self) -> None:
        names = _gate_workflow_names()
        if not names:
            pytest.skip("no gate workflow in this project")
        for name in names:
            assert continue_on_error_sites(_load(name)) == [], name

    def test_nothing_ci_complete_needs_sets_it(self) -> None:
        workflow = _load("ci.yml")
        closure = {"ci-complete"} | _needs_closure(workflow["jobs"], "ci-complete")
        assert continue_on_error_sites(workflow, closure) == []

    @pytest.mark.parametrize("value", [True, "true", "${{ matrix.experimental }}"])
    def test_detects_job_and_step_settings(self, value: object) -> None:
        workflow = {
            "jobs": {
                "a": {"continue-on-error": value, "steps": []},
                "b": {"steps": [{"run": "x"}, {"run": "y", "continue-on-error": value}]},
            }
        }
        assert continue_on_error_sites(workflow) == ["a", "b/step 1"]

    @pytest.mark.parametrize("value", [False, "false"])
    def test_literal_false_is_allowed(self, value: object) -> None:
        workflow = {"jobs": {"a": {"continue-on-error": value, "steps": []}}}
        assert continue_on_error_sites(workflow) == []


# --- release.yml ------------------------------------------------------------

RELEASE_TAG_FILTER = ["v[0-9]+.[0-9]+.[0-9]+"]


def check_release_tag_filter(workflow: dict[Any, Any]) -> None:
    push = _triggers(workflow).get("push")
    assert isinstance(push, dict), "release must run on push"
    assert push.get("tags") == RELEASE_TAG_FILTER, "tag filter changed"
    assert not {"branches", "branches-ignore", "tags-ignore", "paths"} & set(push)


def _publishing_jobs(workflow: dict[Any, Any]) -> list[str]:
    return [
        name
        for name, job in workflow["jobs"].items()
        if any("gh-action-pypi-publish" in str(s.get("uses", "")) for s in job.get("steps", []))
    ]


def check_release_publishing(workflow: dict[Any, Any]) -> None:
    jobs = workflow["jobs"]
    assert str(jobs["test"].get("uses", "")).endswith("/ci.yml"), "'test' must run ci.yml"
    publishing = _publishing_jobs(workflow)
    assert publishing, "release has no publishing job"
    for name in publishing:
        assert jobs[name].get("environment"), f"'{name}' names no environment"
        assert "test" in _needs_closure(jobs, name), f"'{name}' does not need the tests"


class TestReleaseGates:
    def test_tag_filter_is_not_wider_than_a_release_tag(self) -> None:
        check_release_tag_filter(_load("release.yml"))

    def test_publishing_jobs_need_the_tests_and_name_an_environment(self) -> None:
        check_release_publishing(_load("release.yml"))

    def test_wider_tag_filter_is_rejected(self) -> None:
        workflow = copy.deepcopy(_load("release.yml"))
        _triggers(workflow)["push"]["tags"] = ["v*"]
        workflow = {"on": _triggers(workflow), "jobs": workflow["jobs"]}
        with pytest.raises(AssertionError, match="tag filter"):
            check_release_tag_filter(workflow)

    def test_branch_trigger_is_rejected(self) -> None:
        workflow = copy.deepcopy(_load("release.yml"))
        _triggers(workflow)["push"]["branches"] = ["main"]
        workflow = {"on": _triggers(workflow), "jobs": workflow["jobs"]}
        with pytest.raises(AssertionError):
            check_release_tag_filter(workflow)

    def test_publish_without_environment_is_rejected(self) -> None:
        workflow = copy.deepcopy(_load("release.yml"))
        del workflow["jobs"]["publish"]["environment"]
        with pytest.raises(AssertionError, match="environment"):
            check_release_publishing(workflow)

    def test_publish_not_needing_the_tests_is_rejected(self) -> None:
        workflow = copy.deepcopy(_load("release.yml"))
        workflow["jobs"]["publish-testpypi"]["needs"] = "guard"
        with pytest.raises(AssertionError, match="tests"):
            check_release_publishing(workflow)


# --- dependabot-automerge.yml ----------------------------------------------

_DEPENDABOT_ACTOR = re.compile(
    r"github\.(?:actor|triggering_actor|event\.pull_request\.user\.login)\s*==\s*'dependabot\[bot\]'"
)


def check_acts_only_on_dependabot(workflow: dict[Any, Any]) -> None:
    jobs = workflow["jobs"]
    guarded = [
        name
        for name, job in jobs.items()
        if _DEPENDABOT_ACTOR.search(str(job.get("if", "")))
        and "||" not in str(job.get("if", ""))
        and not _needs(job)
    ]
    wide = _DEPENDABOT_ACTOR.search(str(workflow.get("if", ""))) is not None
    assert guarded or wide, "no job checks that the actor is dependabot"
    for name, job in jobs.items():
        if name in guarded:
            continue
        assert "always()" not in str(job.get("if", "")), f"'{name}' can run without the check"
        assert guarded and _needs_closure(jobs, name) & set(guarded), (
            f"job '{name}' does not depend on the dependabot check"
        )


class TestDependabotOnlyActsOnDependabot:
    def test_every_job_sits_behind_the_actor_check(self) -> None:
        check_acts_only_on_dependabot(_load("dependabot-automerge.yml"))

    def test_runs_on_pull_request_target_only(self) -> None:
        assert set(_triggers(_load("dependabot-automerge.yml"))) == {"pull_request_target"}

    def test_job_without_the_actor_check_is_rejected(self) -> None:
        workflow = copy.deepcopy(_load("dependabot-automerge.yml"))
        workflow["jobs"]["evaluate"]["if"] = "github.event_name == 'pull_request_target'"
        with pytest.raises(AssertionError, match="dependabot"):
            check_acts_only_on_dependabot(workflow)

    def test_actor_check_widened_with_or_is_rejected(self) -> None:
        workflow = copy.deepcopy(_load("dependabot-automerge.yml"))
        workflow["jobs"]["evaluate"]["if"] += " || github.actor == 'someone'"
        with pytest.raises(AssertionError, match="dependabot"):
            check_acts_only_on_dependabot(workflow)

    def test_job_that_does_not_depend_on_the_check_is_rejected(self) -> None:
        workflow = copy.deepcopy(_load("dependabot-automerge.yml"))
        workflow["jobs"]["enable-automerge"]["needs"] = []
        with pytest.raises(AssertionError, match="enable-automerge"):
            check_acts_only_on_dependabot(workflow)

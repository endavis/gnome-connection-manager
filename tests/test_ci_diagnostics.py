"""What CI leaves behind for the `ci-triage` skill and `doit ci_timings` to read (#608).

The skill sends a reader looking into a slower run to two things in it: the
`Log the uv cache result` line of a job's log, and the `junit-*` artifacts that
`doit ci_timings --run=<new> --compare=<old> --tests` compares test by test. Without the
artifacts that command reports that the run has none. `tests/test_ci_triage_skill.py` only looks
for the two names in `ci.yml`; these tests hold what the names are for.

Every job that sets uv up logs the cache result, and logs `unknown` where the setup step gave
none. The `test` job has pytest write a JUnit report, summarizes it on the run's page and
uploads it as an artifact that `tools/doit/ci.py` finds and reads, and it does all that after a
failed test run too, which is when a report is read. None of it may hide a failure: `Run tests`
still fails when pytest fails and when a test is skipped.

This reads `.github/workflows/ci.yml` as `tests/test_ci_fonts.py` does, and runs the scripts of
its steps where it can, as `tests/test_mutation_workflow.py` does, with a stub `uv` standing in
for pytest: the assertions are on what a step does, its exit status included, not on how its
script is spelled. It is not in `tests/test_ci_workflow.py`, which a sync replaces.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml

from tools.doit.ci import download_junit, list_junit_artifacts
from tools.junit_summary import main as summarize

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "ci.yml"

JOB = "test"
LOG_STEP = "Log the uv cache result"
TESTS_STEP = "Run tests"
SUMMARY_STEP = "Summarize the test results"
UPLOAD_STEP = "Upload the JUnit report"
REPORT = "tmp/junit.xml"

# The jobs of ci.yml that set uv up. A job added later with a setup-uv step is held to the same
# rule, as the scan takes every job that has one; it fails if one of these is not found.
JOBS_SETTING_UV_UP = {"test", "lint", "docs"}

# Where `doit ci_timings` asks GitHub for a run's artifacts and downloads them.
GH = "tools.doit.ci._run_gh_with_retry"

# The shape pytest writes for --junitxml, with a test that passed and one that failed (the names
# and times are made up). `tools/junit_summary.py` and `doit ci_timings` parse this shape.
REPORT_XML = (
    '<?xml version="1.0" encoding="utf-8"?>'
    '<testsuites name="pytest tests">'
    '<testsuite name="pytest" errors="0" failures="1" skipped="0" tests="2" time="2.6">'
    '<testcase classname="tests.test_a" name="test_ok" time="0.100" />'
    '<testcase classname="tests.test_a" name="test_bad" time="2.500">'
    '<failure message="assert 0 == 1">assert 0 == 1</failure>'
    "</testcase>"
    "</testsuite>"
    "</testsuites>"
)
TIMINGS = {"tests.test_a::test_ok": 0.1, "tests.test_a::test_bad": 2.5}

# The steps run under bash on the Linux runner, and the stub `uv` below is a shell script.
needs_bash = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the steps run under bash on the Linux runner, and the stub uv is a shell script",
)

# A `uv` for the `Run tests` step. It records its arguments, one to a line, in the file STUB_ARGS
# names, prints STUB_TEXT as pytest would print its report, and exits with STUB_STATUS.
UV_STUB = """\
#!/usr/bin/env bash
printf '%s\\n' "$@" > "$STUB_ARGS"
printf '%s' "$STUB_TEXT"
exit "$STUB_STATUS"
"""


def _jobs() -> dict[str, Any]:
    """Return every job of ci.yml, by name."""
    # yaml.safe_load returns Any; bind to an annotated local for warn_return_any.
    workflow: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    jobs: dict[str, Any] = workflow["jobs"]
    return jobs


def _steps() -> list[dict[str, Any]]:
    """Return the steps of the `test` job."""
    steps: list[dict[str, Any]] = _jobs()[JOB]["steps"]
    return steps


def _index(name: str) -> int:
    """Return the position in the `test` job of its one step named *name*."""
    found = [i for i, step in enumerate(_steps()) if step.get("name") == name]
    assert len(found) == 1, f"expected one step named {name!r} in {JOB!r}, found {len(found)}"
    return found[0]


def _step(name: str) -> dict[str, Any]:
    """Return the `test` job's one step named *name*."""
    return _steps()[_index(name)]


def _upload() -> dict[str, Any]:
    """Return the options of the step that uploads the JUnit report."""
    options: dict[str, Any] = _step(UPLOAD_STEP)["with"]
    return options


def _is_setup_uv(step: dict[str, Any]) -> bool:
    return str(step.get("uses", "")).startswith("astral-sh/setup-uv@")


def _jobs_setting_uv_up() -> dict[str, list[dict[str, Any]]]:
    """Return the steps of every job that has a `setup-uv` step, by job name.

    It fails when one of JOBS_SETTING_UV_UP is not among them, so a scan that found nothing
    cannot pass the tests that read what it returns.
    """
    found = {
        name: job["steps"]
        for name, job in _jobs().items()
        if any(_is_setup_uv(step) for step in job.get("steps", []))
    }
    missing = JOBS_SETTING_UV_UP - set(found)
    assert not missing, f"no setup-uv step in {sorted(missing)}; ci.yml has one in {sorted(found)}"
    return found


def _log_steps() -> dict[str, dict[str, Any]]:
    """Return the step named `Log the uv cache result` of each job that sets uv up, by job."""
    found: dict[str, dict[str, Any]] = {}
    for job, steps in _jobs_setting_uv_up().items():
        named = [step for step in steps if step.get("name") == LOG_STEP]
        assert len(named) == 1, (
            f"expected one step named {LOG_STEP!r} in {job!r}, found {len(named)}"
        )
        found[job] = named[0]
    return found


def _bash_options(step: dict[str, Any]) -> list[str]:
    """Return the options GitHub runs a step's script with under bash.

    A step that names no shell gets `-e` alone, and `shell: bash` adds `-o pipefail`: GitHub's
    workflow syntax says so under "Exit codes and error action preference". That is why `Run
    tests` sets pipefail itself, and why a test of it must not hand it the option.
    """
    shell = step.get("shell")
    assert shell in (None, "bash"), f"the step names the shell {shell!r}, which this does not run"
    return ["-e"] if shell is None else ["-e", "-o", "pipefail"]


def _run_step(
    step: dict[str, Any], folder: Path, env: dict[str, str], uv: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run *step*'s script as GitHub does, in *folder*, with only PATH and *env* to read.

    *uv* is the text of a script to put first on PATH as `uv`.
    """
    folder.mkdir(parents=True, exist_ok=True)
    path = os.environ["PATH"]
    if uv is not None:
        bin_dir = folder / "bin"
        bin_dir.mkdir(exist_ok=True)
        stub = bin_dir / "uv"
        stub.write_text(uv, encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
        path = f"{bin_dir}{os.pathsep}{path}"
    script = folder / "step.sh"
    script.write_text(step["run"], encoding="utf-8")
    return subprocess.run(
        ["bash", *_bash_options(step), str(script)],
        cwd=folder,
        env={"PATH": path, **env},
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )


def _run_tests_step(folder: Path, *, status: int, output: str) -> subprocess.CompletedProcess[str]:
    """Run `Run tests` in *folder*, with a `uv` that prints *output* and exits with *status*."""
    env = {
        "STUB_ARGS": str(folder / "uv-args.txt"),
        "STUB_TEXT": output,
        "STUB_STATUS": str(status),
    }
    return _run_step(_step(TESTS_STEP), folder, env, uv=UV_STUB)


def _uv_args(folder: Path) -> list[str]:
    """Return the arguments the stub `uv` was run with by `_run_tests_step`."""
    return (folder / "uv-args.txt").read_text("utf-8").splitlines()


# --- the uv cache line ---------------------------------------------------------------------


def test_each_job_that_sets_uv_up_logs_the_cache_result_straight_after() -> None:
    """The log step reads the setup step's output, so that step needs its id (#608).

    The log step must not run `uv run`: the step after it builds the environment from the system
    interpreter, and nothing may touch .venv before that.
    """
    problems: list[str] = []
    for job, steps in _jobs_setting_uv_up().items():
        for index, step in enumerate(steps):
            if not _is_setup_uv(step):
                continue
            if step.get("id") != "setup-uv":
                problems.append(f"{job}: the setup-uv step has id {step.get('id')!r}")
            after = steps[index + 1] if index + 1 < len(steps) else {}
            if after.get("name") != LOG_STEP:
                problems.append(f"{job}: the step after setup-uv is {after.get('name')!r}")
                continue
            output = str((after.get("env") or {}).get("CACHE_HIT"))
            if "steps.setup-uv.outputs.cache-hit" not in output:
                problems.append(f"{job}: CACHE_HIT is {output!r}, not the setup step's cache-hit")
            if "uv run" in after.get("run", ""):
                problems.append(f"{job}: the log step runs `uv run`")
    assert not problems, "\n".join(problems)


@needs_bash
@pytest.mark.parametrize(
    ("cache_hit", "logged"),
    [
        pytest.param("true", "uv cache hit: true", id="hit"),
        pytest.param("false", "uv cache hit: false", id="miss"),
        pytest.param("", "uv cache hit: unknown", id="no-output"),
    ],
)
def test_the_log_step_prints_the_cache_result_or_unknown(
    tmp_path: Path, cache_hit: str, logged: str
) -> None:
    """An output the setup step never set reaches the step as an empty string: `unknown`."""
    for job, step in _log_steps().items():
        result = _run_step(step, tmp_path / job, {"CACHE_HIT": cache_hit})

        assert result.returncode == 0, f"{job}: {result.stdout}{result.stderr}"
        assert result.stdout == f"{logged}\n", f"{job} printed {result.stdout!r}"


# --- the JUnit report ----------------------------------------------------------------------


@needs_bash
def test_pytest_writes_the_report_that_the_summary_and_the_upload_read(tmp_path: Path) -> None:
    """One path is named three times: pytest writes it, the summary reads it, the upload sends it."""
    result = _run_tests_step(tmp_path, status=0, output="3 passed in 0.10s\n")
    assert result.returncode == 0, result.stdout + result.stderr

    args = _uv_args(tmp_path)
    assert args[:2] == ["run", "pytest"], f"the step ran `uv {' '.join(args)}`"
    assert f"--junitxml={REPORT}" in args, f"pytest was run with {args}"
    assert REPORT in shlex.split(_step(SUMMARY_STEP)["run"]), "the summary does not read it"
    assert _upload()["path"] == REPORT, "the upload does not send it"


@needs_bash
@pytest.mark.parametrize(
    ("status", "output", "passes"),
    [
        pytest.param(0, "3 passed in 0.10s\n", True, id="passes"),
        pytest.param(1, "1 failed, 2 passed in 0.10s\n", False, id="fails"),
        pytest.param(
            0,
            "SKIPPED [1] tests/test_a.py:3: needs a display\n1 skipped, 2 passed in 0.10s\n",
            False,
            id="skips",
        ),
    ],
)
def test_the_step_fails_when_pytest_fails_or_a_test_is_skipped(
    tmp_path: Path, status: int, output: str, passes: bool
) -> None:
    """Writing the report changed nothing of what `Run tests` does, its exit status included.

    A failure must outlive `| tee`, which takes the step's own `set -o pipefail`, and a skip,
    which leaves pytest's exit status at 0, must fail the step all the same.
    """
    result = _run_tests_step(tmp_path, status=status, output=output)

    assert (result.returncode == 0) is passes, result.stdout + result.stderr
    assert (tmp_path / "tmp" / "pytest.log").read_text("utf-8") == output


def test_the_summary_step_runs_a_script_that_lists_the_report(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The step's own arguments, given to the script it names, put the failed tests on the page."""
    words = shlex.split(_step(SUMMARY_STEP)["run"])
    scripts = [word for word in words if word.endswith("junit_summary.py")]
    assert len(scripts) == 1, f"the summary step runs {words}"
    assert (REPO / scripts[0]).is_file(), f"{scripts[0]} is not in the repository"
    report = tmp_path / REPORT
    report.parent.mkdir()
    report.write_text(REPORT_XML, encoding="utf-8")
    page = tmp_path / "summary.md"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(page))

    assert summarize(words[words.index(scripts[0]) + 1 :]) == 0

    assert "tests.test_a::test_bad" in page.read_text("utf-8"), "the failed test is not listed"


def test_the_summary_and_the_upload_come_after_the_tests() -> None:
    tests = _index(TESTS_STEP)
    assert _index(SUMMARY_STEP) > tests
    assert _index(UPLOAD_STEP) > tests


def test_the_summary_and_the_upload_run_after_a_failed_test_run() -> None:
    """The report is read when the tests failed, so a step that runs on success only is no use."""
    assert _step(UPLOAD_STEP).get("if") == "always()"
    assert "always()" in str(_step(SUMMARY_STEP).get("if"))


def test_the_summary_waits_on_a_step_that_exists() -> None:
    """An `if` naming a step with no such id reads an empty outcome, and the summary never runs."""
    summary = _index(SUMMARY_STEP)
    named = set(re.findall(r"steps\.([\w-]+)\.", str(_steps()[summary].get("if"))))
    ids = {step["id"] for step in _steps()[:summary] if "id" in step}

    assert named, (
        "the summary runs `uv run`, so it must wait for the step that builds the environment"
    )
    assert named <= ids, (
        f"the summary waits on {sorted(named - ids)}, which no earlier step has as id"
    )


def test_a_failed_test_run_is_not_turned_green() -> None:
    """`continue-on-error` would undo the step's failure at the job level."""
    assert not _step(TESTS_STEP).get("continue-on-error")
    assert not _jobs()[JOB].get("continue-on-error")


# --- the artifact `doit ci_timings` reads --------------------------------------------------


def test_ci_timings_lists_the_artifact_that_the_test_job_uploads() -> None:
    name = _upload()["name"]
    listing = {
        "artifacts": [
            {"name": "coverage-report", "expired": False},
            {"name": name, "expired": False},
        ]
    }

    with patch(GH, return_value=MagicMock(stdout=json.dumps(listing))):
        assert list_junit_artifacts("1") == [name]


def test_the_artifact_name_is_the_same_on_every_run() -> None:
    """`doit ci_timings` pairs two runs' artifacts by name, so one with the run's id pairs none."""
    assert "${{" not in str(_upload()["name"])


def test_ci_timings_reads_the_report_that_the_step_uploads(tmp_path: Path) -> None:
    """`gh run download` leaves the artifact's files in a folder, and every `*.xml` there is read."""
    name, report = _upload()["name"], Path(_upload()["path"]).name

    def download(command: list[str], **_: object) -> MagicMock:
        folder = Path(command[command.index("-D") + 1])
        folder.mkdir(parents=True)
        (folder / report).write_text(REPORT_XML, encoding="utf-8")
        return MagicMock()

    with patch(GH, side_effect=download) as gh:
        tests = download_junit("1", [name], tmp_path)

    assert tests == {name: TIMINGS}
    assert gh.call_args.args[0][:6] == ["gh", "run", "download", "1", "-n", name]


@pytest.mark.parametrize(
    ("option", "value", "why"),
    [
        pytest.param(
            "retention-days",
            14,
            "`doit ci_timings` and the ci-triage skill both say the reports expire after 14 days",
            id="retention",
        ),
        pytest.param(
            "if-no-files-found",
            "warn",
            "a run whose environment was never built has no report, and an error for that would "
            "bury the failure that caused it",
            id="no-report",
        ),
        pytest.param(
            "overwrite",
            True,
            "the action's default is false, and a re-run of the job would then fail its upload "
            "on the name already taken",
            id="re-run",
        ),
    ],
)
def test_the_upload_options_are_what_ci_timings_and_a_re_run_need(
    option: str, value: object, why: str
) -> None:
    actual = _upload().get(option)

    assert actual == value and type(actual) is type(value), f"{option} is {actual!r}: {why}"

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

It also reads more than `ci.yml`. Every job of every workflow sets `timeout-minutes` (#640): a
job that hangs, as #118 did, otherwise runs until GitHub stops it. `_limit_problems` reads the
parsed workflows and says what is wrong, and is tried on small made-up workflows too, so that
each problem it names is seen to be named. A step that has a limit of its own, as `Run mutmut`
and `Run doit code_check` do so that the steps after them still run when only they hang, has one
under its job's. And the weekly mutation run installs fewer packages than `ci.yml`: the tests
name each one it leaves out, and why a test mutmut runs can do without it, so that a package
added to `ci.yml` fails them until someone decides (#624).
"""

from __future__ import annotations

import json
import os
import re
import shlex
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
import yaml

from tools.doit.ci import download_junit, list_junit_artifacts
from tools.junit_summary import main as summarize

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"
WORKFLOW = WORKFLOWS / "ci.yml"
MUTATION = WORKFLOWS / "mutation.yml"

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


# --- the time limit of every job -----------------------------------------------------------

# The longest limit a job or a step may set, in minutes. It is a rule of GCM's workflows, not a
# measurement: a job that needs more is split, or the rule is changed on purpose.
MOST_ALLOWED = 60


def _workflow_jobs(folder: Path = WORKFLOWS) -> dict[str, dict[str, Any]]:
    """Return the jobs of every workflow file in *folder*, `.yml` and `.yaml`, by file name."""
    found: dict[str, dict[str, Any]] = {}
    for path in sorted([*folder.glob("*.yml"), *folder.glob("*.yaml")]):
        workflow = yaml.safe_load(path.read_text("utf-8"))
        assert isinstance(workflow, dict), f"{path.name} is not a mapping"
        jobs = workflow.get("jobs")
        assert isinstance(jobs, dict), f"{path.name} has no jobs"
        found[path.name] = jobs
    return found


def _why_not_a_limit(value: object) -> str | None:
    """Return why *value* is not a limit GCM's workflows may set, or None where it is one.

    A limit is a whole number of minutes from 1 to MOST_ALLOWED. The type comes first, by
    `type(value) is int`: `True` is an int to Python and would pass the comparisons, and `"40"`
    is no number to this check.
    """
    if type(value) is not int:
        return f"{value!r} is not a whole number"
    if value < 1:
        return f"{value} is under 1"
    if value > MOST_ALLOWED:
        return f"{value} is over {MOST_ALLOWED}"
    return None


def _limit_problems(workflows: dict[str, dict[str, Any]]) -> list[str]:
    """Return what is wrong with the time limits in *workflows*, as `{file name: its jobs}`.

    - A job sets `timeout-minutes`, a whole number from 1 to MOST_ALLOWED.
    - A job that calls a reusable workflow, with `uses:`, sets none: actionlint refuses one
      there, and the called workflow's own jobs carry theirs.
    - A step that sets one sets such a number too, and strictly under its job's. The job's
      clock starts first, so a step's limit at or over it never fires.
    """
    problems: list[str] = []
    for file, jobs in workflows.items():
        for name, job in jobs.items():
            where = f"{file}: job {name!r}"
            if "uses" in job:
                if "timeout-minutes" in job:
                    problems.append(f"{where} calls a reusable workflow, which takes no limit")
                continue
            job_limit: int | None = None
            if "timeout-minutes" not in job:
                problems.append(f"{where} sets no timeout-minutes")
            elif (why := _why_not_a_limit(job["timeout-minutes"])) is not None:
                problems.append(f"{where} sets timeout-minutes: {why}")
            else:
                job_limit = job["timeout-minutes"]
            for position, step in enumerate(job.get("steps", []), start=1):
                if "timeout-minutes" not in step:
                    continue
                step_where = f"{where}, step {step.get('name', position)!r}"
                limit = step["timeout-minutes"]
                if (why := _why_not_a_limit(limit)) is not None:
                    problems.append(f"{step_where} sets timeout-minutes: {why}")
                elif job_limit is not None and limit >= job_limit:
                    problems.append(
                        f"{step_where} sets timeout-minutes {limit}, not under its job's "
                        f"{job_limit}: the job's clock starts first, so the step's never fires"
                    )
    return problems


def test_every_job_of_every_workflow_sets_a_time_limit() -> None:
    """No job set `timeout-minutes`, so one that hung ran until GitHub stopped it (#640).

    The suite runs real GTK programs, and #118 was a hang. This reads every workflow file, not
    ci.yml alone, so a job added to any of them is held to the rule: it needs a limit, a whole
    number of minutes up to MOST_ALLOWED, and a step's own limit is under its job's.
    """
    workflows = _workflow_jobs()

    assert {"ci.yml", "mutation.yml"} <= set(workflows), (
        f"read {sorted(workflows)}: a folder with no workflows would pass every job"
    )
    problems = _limit_problems(workflows)
    assert not problems, "\n".join(problems)


def _made_up(job: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Return a workflow file of the one job *job*, in the shape `_limit_problems` takes."""
    return {"made-up.yml": {"made-up-job": job}}


@pytest.mark.parametrize(
    "job",
    [
        pytest.param({"timeout-minutes": 40, "steps": [{"name": "s"}]}, id="a-limit"),
        pytest.param({"timeout-minutes": 1, "steps": []}, id="the-least"),
        pytest.param({"timeout-minutes": MOST_ALLOWED, "steps": []}, id="the-most"),
        pytest.param(
            {"timeout-minutes": 40, "steps": [{"name": "s", "timeout-minutes": 39}]},
            id="a-step-one-under-its-jobs",
        ),
        pytest.param({"uses": "./.github/workflows/called.yml"}, id="a-reusable-call-with-none"),
    ],
)
def test_a_job_within_the_rule_is_not_reported(job: dict[str, Any]) -> None:
    """A check an off-by-one too strict would fail what the rule allows (#640).

    The real workflows show some of these. A call of a reusable workflow that sets no limit is
    right too, and GCM has no such call for the real test to show it.
    """
    assert _limit_problems(_made_up(job)) == []


@pytest.mark.parametrize(
    ("job", "reported"),
    [
        pytest.param({"steps": []}, "sets no timeout-minutes", id="no-limit"),
        pytest.param({"timeout-minutes": None}, "None is not a whole number", id="a-null"),
        pytest.param({"timeout-minutes": 0}, "0 is under 1", id="zero"),
        pytest.param({"timeout-minutes": -5}, "-5 is under 1", id="negative"),
        pytest.param(
            {"timeout-minutes": MOST_ALLOWED + 1},
            f"{MOST_ALLOWED + 1} is over {MOST_ALLOWED}",
            id="over-the-most",
        ),
        pytest.param({"timeout-minutes": "40"}, "'40' is not a whole number", id="a-string"),
        pytest.param({"timeout-minutes": True}, "True is not a whole number", id="a-boolean"),
        pytest.param({"timeout-minutes": 40.5}, "40.5 is not a whole number", id="a-float"),
        pytest.param(
            {"uses": "./.github/workflows/called.yml", "timeout-minutes": 5},
            "calls a reusable workflow, which takes no limit",
            id="a-reusable-call-with-one",
        ),
        pytest.param(
            {"timeout-minutes": 40, "steps": [{"name": "s", "timeout-minutes": 40}]},
            "step 's' sets timeout-minutes 40, not under its job's 40",
            id="a-step-equal-to-its-jobs",
        ),
        pytest.param(
            {"timeout-minutes": 40, "steps": [{"name": "s", "timeout-minutes": 41}]},
            "step 's' sets timeout-minutes 41, not under its job's 40",
            id="a-step-over-its-jobs",
        ),
        pytest.param(
            {"timeout-minutes": 40, "steps": [{"name": "s", "timeout-minutes": "30"}]},
            "step 's' sets timeout-minutes: '30' is not a whole number",
            id="a-step-with-a-string",
        ),
        pytest.param(
            {"timeout-minutes": 40, "steps": [{"name": "s", "timeout-minutes": True}]},
            "step 's' sets timeout-minutes: True is not a whole number",
            id="a-step-with-a-boolean",
        ),
        pytest.param(
            {"timeout-minutes": 40, "steps": [{"name": "s", "timeout-minutes": 0}]},
            "step 's' sets timeout-minutes: 0 is under 1",
            id="a-step-of-zero",
        ),
        pytest.param(
            {"timeout-minutes": "40", "steps": [{"name": "s", "timeout-minutes": 30}]},
            "job 'made-up-job' sets timeout-minutes: '40' is not a whole number",
            id="a-step-under-a-job-with-a-string",
        ),
        pytest.param(
            {"steps": [{"name": "s", "timeout-minutes": 30}]},
            "sets no timeout-minutes",
            id="a-step-in-a-job-with-none",
        ),
    ],
)
def test_each_way_to_break_the_rule_is_reported_once(job: dict[str, Any], reported: str) -> None:
    """Each problem is reported, once, with the file and the job, on a workflow made up for it.

    The real workflows have none of these now, so without this nothing shows that the check can
    fail: one that read every job as fine would pass them all (#640). A step compared with a
    job whose limit is no number must not raise, and `True` must not pass for a limit of 1.
    """
    problems = _limit_problems(_made_up(job))

    assert len(problems) == 1, problems
    assert reported in problems[0], problems[0]
    assert "made-up.yml" in problems[0] and "made-up-job" in problems[0], problems[0]


def test_a_workflow_saved_as_yaml_is_read_too(tmp_path: Path) -> None:
    """A workflow saved as `.yaml` is one to GitHub, which a glob of `*.yml` left unread (#640)."""
    for name in ("a.yml", "b.yaml", "notes.txt"):
        (tmp_path / name).write_text("jobs:\n  one:\n    runs-on: x\n", encoding="utf-8")

    problems = _limit_problems(_workflow_jobs(tmp_path))

    assert [problem.split(":")[0] for problem in problems] == ["a.yml", "b.yaml"], problems


# The steps that have a limit of their own, under their job's: a job's limit ends the whole job,
# and the steps after a step that hung must still run, to report it.
STEPS_WITH_A_LIMIT = [
    pytest.param("daily-check.yml", "check", "Run doit code_check", id="daily-check"),
    pytest.param("mutation.yml", "mutate", "Run mutmut", id="mutation"),
]


@pytest.mark.parametrize(("file", "job", "step"), STEPS_WITH_A_LIMIT)
def test_a_step_the_later_steps_wait_on_has_a_limit_of_its_own(
    file: str, job: str, step: str
) -> None:
    """A step the steps after it report on has a limit under its job's, to end alone (#640).

    The job's limit cancels the whole job. The step's own limit, under the job's, is meant to
    end the step alone, so that the steps after it, which report the run, can still run. What
    GitHub does after each limit was not measured here.
    """
    found = _workflow_jobs()[file][job]
    named = [candidate for candidate in found["steps"] if candidate.get("name") == step]
    assert len(named) == 1, f"expected one step named {step!r} in {file}, found {len(named)}"

    own, jobs = named[0].get("timeout-minutes"), found.get("timeout-minutes")
    assert own is not None, f"{file}: {step!r} sets no timeout-minutes of its own"
    assert _why_not_a_limit(own) is None, f"{file}: {step!r} sets {_why_not_a_limit(own)}"
    assert _why_not_a_limit(jobs) is None, f"{file}: {job!r} sets {_why_not_a_limit(jobs)}"
    assert own < jobs, f"{file}: {step!r} has {own}, not under its job's {jobs}"


def test_a_hung_code_check_still_opens_its_issue() -> None:
    """The step that opens the issue runs on `failure()`, so it must follow the check (#640).

    GitHub's documentation has `failure()` true when a previous step of the job failed, and says
    a job that hits its limit is cancelled. The check step's own limit is meant to make a hang a
    failure of that step, which `failure()` then sees. That a step that hits its limit counts as
    failed was not measured here. `tests/test_daily_check_workflow.py` runs the step's script,
    and this holds the condition that lets it run.
    """
    steps = _workflow_jobs()["daily-check.yml"]["check"]["steps"]
    names = [step.get("name") for step in steps]
    assert "Run doit code_check" in names and "Open or update failure issue" in names, names

    report = steps[names.index("Open or update failure issue")]
    assert report.get("if") == "failure()", report.get("if")
    assert names.index("Open or update failure issue") > names.index("Run doit code_check")


# --- the packages the weekly mutation run installs -----------------------------------------

# What ci.yml installs and mutation.yml does not, each with why no test mutmut runs needs it.
# mutmut runs the tests `[tool.mutmut]` selects, and tests/test_vnc.py, the only one that needs
# gtk-vnc, TigerVNC's server and tools, and xsetroot, is not among them. A test that skips
# without a package cannot kill a mutant, so a package added to ci.yml is named here or
# installed there (#624).
LEFT_OUT = {
    "gir1.2-gtk-vnc-2.0": "gtk-vnc's GObject bindings, which only tests/test_vnc.py needs",
    "tigervnc-standalone-server": "Xtigervnc, the VNC server tests/test_vnc.py starts",
    "tigervnc-tools": "tigervncpasswd, which tests/test_vnc.py runs for its server's password file",
    "x11-xserver-utils": "xsetroot, which tests/test_vnc.py runs to colour its server's screen",
}

# The mount tests skip without sshfs and an sshd, which openssh-server gives.
MOUNT_TESTS = "tests/test_host_files.py"
MOUNT_PACKAGES = {"sshfs", "openssh-server"}
VNC_TESTS = "tests/test_vnc.py"


def _apt_packages(script: str) -> set[str]:
    """Return the packages the one `apt-get install` of *script* names, its options left out.

    A backslash at the end of a line continues the command, as the workflows write it.
    """
    commands = [
        line for line in script.replace("\\\n", " ").splitlines() if "apt-get install" in line
    ]
    assert len(commands) == 1, (
        f"expected one `apt-get install`, found {len(commands)} in:\n{script}"
    )
    words = commands[0].split("apt-get install", 1)[1].split()
    return {word for word in words if not word.startswith("-")}


def _install_step(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Return the one step called `Install the GTK stack` of *steps*."""
    named = [step for step in steps if step.get("name") == "Install the GTK stack"]
    assert len(named) == 1, f"expected one step named 'Install the GTK stack', found {len(named)}"
    return named[0]


def _mutation_packages() -> set[str]:
    """Return the packages the weekly mutation run installs, from its `Install the GTK stack`."""
    workflow: dict[str, Any] = yaml.safe_load(MUTATION.read_text("utf-8"))
    return _apt_packages(_install_step(workflow["jobs"]["mutate"]["steps"])["run"])


def _ci_packages() -> set[str]:
    """Return the packages ci.yml installs: its `SYSTEM_PACKAGES`, which its `test` job installs."""
    workflow: dict[str, Any] = yaml.safe_load(WORKFLOW.read_text("utf-8"))
    script: str = _install_step(workflow["jobs"]["test"]["steps"])["run"]
    assert "$SYSTEM_PACKAGES" in script, "ci.yml's test job no longer installs $SYSTEM_PACKAGES"
    names: str = workflow["env"]["SYSTEM_PACKAGES"]
    return set(names.split())


def _mutmut_selects(test_file: str) -> bool:
    """Return True where `[tool.mutmut]` selects *test_file*, by name or by a folder above it."""
    with (REPO / "pyproject.toml").open("rb") as f:
        selection: list[str] = tomllib.load(f)["tool"]["mutmut"][
            "pytest_add_cli_args_test_selection"
        ]
    target = REPO / test_file
    paths = [REPO / entry.split("::")[0] for entry in selection if not entry.startswith("-")]
    return any(target == path or path in target.parents for path in paths)


def test_the_package_reader_joins_continued_lines_and_drops_options() -> None:
    """A reader that stopped at the first line would read the job's list as its first words (#624).

    The mutation job's `apt-get install` runs over two lines, so the packages the tests below
    compare would be short ones, and the packages left out would seem to include its own.
    """
    script = "sudo apt-get update\nsudo apt-get install -y --no-install-recommends a b \\\n  c d\n"

    assert _apt_packages(script) == {"a", "b", "c", "d"}


def test_the_mutation_job_installs_nothing_that_ci_does_not() -> None:
    """ci.yml's list says what the suite needs: one only the job installs goes unchecked (#624)."""
    extra = _mutation_packages() - _ci_packages()

    assert not extra, (
        f"mutation.yml installs {sorted(extra)}, which ci.yml's SYSTEM_PACKAGES does not: "
        "add it there, so that one list says what the tests need, or drop it from mutation.yml"
    )


def test_the_mutation_job_leaves_out_exactly_the_packages_named_in_left_out() -> None:
    """A selected test that skips without a package cannot kill a mutant, and none was told (#624).

    The weekly run's `Install the GTK stack` listed fewer packages than ci.yml's, and nothing
    said which tests lost anything by it. Each package left out is named in LEFT_OUT with its
    reason, so one added to ci.yml fails here until someone decides.
    """
    left_out = _ci_packages() - _mutation_packages()

    unnamed = left_out - set(LEFT_OUT)
    assert not unnamed, (
        f"ci.yml installs {sorted(unnamed)}, which mutation.yml does not and LEFT_OUT does not "
        "excuse. A selected test that skips without one cannot kill a mutant: install it in "
        "mutation.yml's `Install the GTK stack` step, or name it in LEFT_OUT, with why no test "
        "mutmut runs needs it"
    )
    stale = set(LEFT_OUT) - left_out
    assert not stale, (
        f"LEFT_OUT names {sorted(stale)}, which mutation.yml installs or ci.yml does not: "
        "take it out of LEFT_OUT"
    )


def test_the_mutation_job_installs_what_the_mount_tests_look_for() -> None:
    """The mount tests skip for want of sshfs and an sshd, and a skip kills no mutant (#624).

    `tests/test_host_files.py` is one of the tests mutmut runs. They still skip there, for a
    reason of mutmut's own, but a package missing is a reason that can be removed.
    """
    missing = MOUNT_PACKAGES - _mutation_packages() if _mutmut_selects(MOUNT_TESTS) else set()

    assert not missing, (
        f"{MOUNT_TESTS} is selected, and looks for {sorted(MOUNT_PACKAGES)} before it skips: "
        f"install {sorted(missing)} in mutation.yml's `Install the GTK stack` step"
    )


def test_mutmut_does_not_run_the_tests_the_left_out_packages_are_for() -> None:
    """The premise of LEFT_OUT: mutmut runs no test that needs the packages the job leaves out.

    Were tests/test_vnc.py selected, its scenarios would skip in mutmut's stats run for want of
    them, and kill no mutant (#624).
    """
    assert not _mutmut_selects(VNC_TESTS), (
        f"{VNC_TESTS} is in [tool.mutmut]'s test selection, so the weekly run needs what it "
        f"needs: install {sorted(LEFT_OUT)} in mutation.yml's `Install the GTK stack` step, and "
        "empty LEFT_OUT"
    )

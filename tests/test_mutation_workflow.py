"""Tests for the mutation-testing workflow (#873, #878).

The workflow ran ``uv run mutmut run > ... || true``. mutmut 3 exits non-zero
only when it cannot test the mutants at all, never for surviving mutants, so
``|| true`` masked exactly the failure worth seeing: for months the weekly run
stopped while collecting stats, checked no mutant, and reported success.

The step's script is run for real here, with ``uv`` replaced by a stub that
exits with the status under test. The assertions are on what the step does,
not on how its script is spelled.

The results step is run the same way, against a stub that lists canned
``mutmut results`` output. The run used to show only the surviving mutants,
so it gave neither the killed count nor a mutation score (#878).

The same step passed a run that had checked no mutant (#624). It passed on a listing of
nothing, on one whose mutants were all ``not checked``, which is what a failed stats run
leaves, and when ``mutmut results`` itself crashed, as ``2>/dev/null || true`` threw away its
error and its exit status. It now fails each, still writing its log and its page. A listing
with a single killed, survived or timed-out mutant is a run that checked something, and passes.
"""

from __future__ import annotations

import os
import re
import stat
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOW_PATH = Path(__file__).parent.parent / ".github" / "workflows" / "mutation.yml"

# GitHub runs a Linux step's script as `bash -e {0}` unless the step names a
# shell. The Windows runner's `bash` resolves to wsl.exe with no distribution
# installed (see tests/test_statusline_gh_user.py), and this workflow runs on
# ubuntu-latest only.
needs_bash = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the step runs under bash on Linux; the Windows runner has no usable bash",
)


def _job() -> dict[str, Any]:
    """Return the workflow's only job."""
    # yaml.safe_load returns Any; bind to an annotated local for warn_return_any.
    data: dict[str, Any] = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    job: dict[str, Any] = data["jobs"]["mutate"]
    return job


def _jobs() -> dict[str, Any]:
    """Return every job of the workflow, by name."""
    data: dict[str, Any] = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    jobs: dict[str, Any] = data["jobs"]
    return jobs


def _steps() -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = _job()["steps"]
    return steps


def _step_index(command: str) -> int:
    """Return the index of the one step whose script runs *command*."""
    indexes = [i for i, step in enumerate(_steps()) if command in step.get("run", "")]
    assert len(indexes) == 1, f"expected one step running `{command}`, found {len(indexes)}"
    return indexes[0]


def _upload_paths(step: dict[str, Any]) -> list[str]:
    """Return the files an upload step names, one per line of its ``path``."""
    return [line.strip() for line in step["with"]["path"].splitlines() if line.strip()]


def _mutmut_run_index() -> int:
    """Return the index of the one step that runs ``mutmut run``."""
    return _step_index("mutmut run")


def _run_script(
    tmp_path: Path, index: int, uv_stub: str, env: dict[str, str] | None = None
) -> subprocess.CompletedProcess[str]:
    """Run step *index*'s script with *uv_stub* as ``uv`` and *env* added to its environment."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(uv_stub, encoding="utf-8")
    uv.chmod(uv.stat().st_mode | stat.S_IEXEC)
    script = tmp_path / "step.sh"
    script.write_text(_steps()[index]["run"], encoding="utf-8")
    return subprocess.run(
        ["bash", "-e", str(script)],
        cwd=tmp_path,
        env={"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}", **(env or {})},
        capture_output=True,
        text=True,
        timeout=10,
    )


def _run_step(tmp_path: Path, *, mutmut_status: int) -> subprocess.CompletedProcess[str]:
    """Run the mutmut step's script with a ``uv`` stub that exits *mutmut_status*."""
    stub = f"#!/bin/bash\necho 'stub mutmut output'\nexit {mutmut_status}\n"
    return _run_script(tmp_path, _mutmut_run_index(), stub)


# `uv run mutmut results [--all BOOLEAN]`, answered as mutmut 3.8 does: killed
# mutants are left out unless --all is true. It exits 0 once it has listed, as mutmut does
# whatever it listed. When STUB_RESULTS_FAIL is set it fails instead, after the listing, with
# that text on stderr: mutmut's crash, which prints its traceback there (#624).
_RESULTS_STUB = """\
#!/bin/bash
[ "$1 $2 $3" = "run mutmut results" ] || { echo "unexpected: uv $*" >&2; exit 2; }
shift 3
case " $* " in
  *" --all true "* | *" --all=true "*) cat "$STUB_RESULTS" ;;
  *) grep -v ': killed$' "$STUB_RESULTS" ;;
esac
if [ -n "$STUB_RESULTS_FAIL" ]; then
  echo "$STUB_RESULTS_FAIL" >&2
  exit 1
fi
exit 0
"""

# 74 of 80 killed, as in #878's local run. Two of the rest have "no tests", a
# status with a space in it.
_MUTANTS = {"killed": 74, "survived": 4, "no tests": 2}


def _results_lines(counts: dict[str, int]) -> list[str]:
    """Return ``mutmut results --all true`` lines for *counts* mutants of each status."""
    statuses = [status for status, count in counts.items() for _ in range(count)]
    return [
        f"    package_name.core.x_greet__mutmut_{n}: {status}"
        for n, status in enumerate(statuses, start=1)
    ]


def _run_results_step(
    tmp_path: Path, lines: list[str], fail: str = ""
) -> subprocess.CompletedProcess[str]:
    """Run the results step's script with a ``uv`` stub whose mutmut lists *lines*.

    A *fail* text makes that mutmut exit 1 after the listing, with the text on stderr.
    """
    listing = tmp_path / "listing.txt"
    listing.write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
    env = {
        "STUB_RESULTS": str(listing),
        "STUB_RESULTS_FAIL": fail,
        "GITHUB_STEP_SUMMARY": str(tmp_path / "step-summary.md"),
    }
    return _run_script(tmp_path, _step_index("mutmut results"), _RESULTS_STUB, env)


def _summary(result: subprocess.CompletedProcess[str]) -> str:
    """Return the log from the step's summary heading on."""
    assert result.returncode == 0, result.stdout + result.stderr
    _, found, summary = result.stdout.partition("=== Summary ===")
    assert found, f"no summary in the log:\n{result.stdout}"
    return summary


def _failed_summary(result: subprocess.CompletedProcess[str]) -> str:
    """Return the log from the summary heading on, of a step that failed by its own rule.

    The heading is in the log only when the script ran to its end, so a step that failed on
    an error of its own, before it wrote anything, does not pass for one that failed on purpose.
    """
    assert result.returncode == 1, result.stdout + result.stderr
    _, found, summary = result.stdout.partition("=== Summary ===")
    assert found, f"no summary in the log:\n{result.stdout}"
    return summary


def _the_error(result: subprocess.CompletedProcess[str]) -> str:
    """Return the log's one ``::error::`` annotation, which GitHub shows on the run."""
    errors = [line for line in result.stdout.splitlines() if line.startswith("::error::")]
    assert len(errors) == 1, (
        f"expected one ::error:: in the log, found {len(errors)}:\n{result.stdout}"
    )
    return errors[0]


def _page_rows(tmp_path: Path) -> dict[str, str]:
    """Return the count the run's page gives each status, which is the page's table."""
    page = (tmp_path / "step-summary.md").read_text(encoding="utf-8")
    return dict(re.findall(r"^\|\s*([a-z ]+?)\s*\|\s*(\d+)\s*\|$", page, re.MULTILINE))


@needs_bash
def test_a_mutmut_failure_fails_the_step(tmp_path: Path) -> None:
    """mutmut exits 1 when its stats run fails, and the step must fail with it."""
    result = _run_step(tmp_path, mutmut_status=1)

    assert result.returncode != 0
    assert "::error::" in result.stdout


@needs_bash
def test_a_completed_run_passes_the_step(tmp_path: Path) -> None:
    """Surviving mutants leave mutmut's exit status at 0; the run stays informational."""
    result = _run_step(tmp_path, mutmut_status=0)

    assert result.returncode == 0, result.stdout + result.stderr
    log = tmp_path / "tmp" / "mutmut-run-raw.log"
    assert "stub mutmut output" in log.read_text(encoding="utf-8")


def test_nothing_turns_a_failed_step_green() -> None:
    """``continue-on-error`` would undo the step's failure at the job level.

    That goes for the results step too, which fails a run that checked no mutant (#624): with
    ``continue-on-error`` there the job would pass as it did before, and ``report`` would run.
    """
    assert not _steps()[_mutmut_run_index()].get("continue-on-error")
    assert not _steps()[_step_index("mutmut results")].get("continue-on-error")
    assert not _job().get("continue-on-error")


def test_results_are_shown_and_uploaded_after_a_failure() -> None:
    """The steps after the run print its log and upload its results even when it fails."""
    later = _steps()[_mutmut_run_index() + 1 :]

    assert later, "no step prints or uploads the mutation results"
    assert all("always()" in str(step.get("if", "")) for step in later)


# test_property_tests_run_without_a_deadline is left out: it asserts the job sets
# HYPOTHESIS_PROFILE=ci, for the template's property tests and the Hypothesis profiles its
# conftest registers. GCM has neither, so its mutation.yml sets no profile (#324).


@needs_bash
def test_the_summary_counts_the_killed_mutants_and_gives_the_score(tmp_path: Path) -> None:
    """Run 36314365254 summarized its results as `6 survived`, with no killed count (#878)."""
    summary = _summary(_run_results_step(tmp_path, _results_lines(_MUTANTS)))

    assert re.search(r"^\s*74 killed$", summary, re.MULTILINE), summary
    assert re.search(r"^\s*4 survived$", summary, re.MULTILINE), summary
    assert re.search(r"^\s*2 no tests$", summary, re.MULTILINE), summary
    assert re.search(r"Mutation score: 92\.5%", summary), summary


@needs_bash
def test_the_uploaded_results_list_every_mutant(tmp_path: Path) -> None:
    """The artifact used to hold only the mutants the tests did not kill."""
    lines = _results_lines(_MUTANTS)
    _summary(_run_results_step(tmp_path, lines))
    (upload,) = [step for step in _steps() if "upload-artifact" in step.get("uses", "")]

    uploaded = tmp_path / next(p for p in _upload_paths(upload) if p.endswith("mutmut-results.txt"))
    assert uploaded.read_text(encoding="utf-8").splitlines() == lines


@needs_bash
def test_the_log_lists_only_the_mutants_not_killed(tmp_path: Path) -> None:
    """Triage works from the survivors (#830), and 74 killed lines would bury them."""
    lines = _results_lines(_MUTANTS)
    result = _run_results_step(tmp_path, lines)

    assert result.returncode == 0, result.stdout + result.stderr
    printed = set(result.stdout.splitlines())
    assert {line for line in lines if not line.endswith(": killed")} <= printed
    assert not {line for line in lines if line.endswith(": killed")} & printed


@needs_bash
def test_the_run_page_shows_the_score_and_the_counts(tmp_path: Path) -> None:
    """The step summary carries them, so a reader need not open the log."""
    _summary(_run_results_step(tmp_path, _results_lines(_MUTANTS)))
    page = (tmp_path / "step-summary.md").read_text(encoding="utf-8")

    rows = dict(re.findall(r"^\|\s*([a-z ]+?)\s*\|\s*(\d+)\s*\|$", page, re.MULTILINE))
    assert rows == {"killed": "74", "survived": "4", "no tests": "2"}
    assert re.search(r"Mutation score: 92\.5%", page), page


@needs_bash
def test_no_mutants_fails_the_step_and_gives_no_score(tmp_path: Path) -> None:
    """A listing of nothing passed the step, so only mutmut's own exit status could fail the run.

    The step must fail by itself with one error (#624), neither divide by zero nor report a
    percentage, and still write its page and the results file that the steps after it read.
    """
    result = _run_results_step(tmp_path, [])

    assert "%" not in _failed_summary(result)
    _the_error(result)
    page = (tmp_path / "step-summary.md").read_text(encoding="utf-8")
    assert "Mutation score: none" in page and "%" not in page, page
    assert (tmp_path / "tmp" / "mutmut-results.txt").read_text(encoding="utf-8") == ""


# Every status `mutmut results --all true` prints, in mutmut 3.10.0's stats.py, but the three that
# say a test ran against the mutant and gave a verdict: killed, survived and timeout. Several
# have a space in them.
_NO_VERDICT = (
    "not checked",
    "no tests",
    "skipped",
    "suspicious",
    "segfault",
    "caught by type check",
    "check was interrupted by user",
)


@needs_bash
@pytest.mark.parametrize(
    "counts",
    [
        *[pytest.param({status: 3}, id=status.replace(" ", "-")) for status in _NO_VERDICT],
        pytest.param(dict.fromkeys(_NO_VERDICT, 2), id="every-status-mixed"),
    ],
)
def test_a_listing_no_test_judged_fails_the_step(tmp_path: Path, counts: dict[str, int]) -> None:
    """Mutants no test judged are not a check: a failed stats run lists them all `not checked`.

    The step gave such a run `0.0%` and passed it (#624). It must fail, name how many mutants
    were listed, report no score, and still count them by status on its page.
    """
    result = _run_results_step(tmp_path, _results_lines(counts))
    total = sum(counts.values())

    assert "%" not in _failed_summary(result)
    error = _the_error(result)
    assert re.search(rf"\b{total}\b", error), error
    page = (tmp_path / "step-summary.md").read_text(encoding="utf-8")
    assert "Mutation score: none" in page and "%" not in page, page
    assert _page_rows(tmp_path) == {status: str(count) for status, count in counts.items()}


@needs_bash
@pytest.mark.parametrize(
    ("counts", "score"),
    [
        pytest.param({"killed": 10}, "100.0%", id="no-survivor"),
        pytest.param({"killed": 8, "survived": 2}, "80.0%", id="survivors"),
        pytest.param({"survived": 3}, "0.0%", id="survivors-only"),
        pytest.param({"timeout": 4}, "0.0%", id="timeouts-only"),
        pytest.param({"killed": 1, "not checked": 3}, "25.0%", id="one-among-many-not-checked"),
    ],
)
def test_a_listing_with_a_verdict_passes_the_step(
    tmp_path: Path, counts: dict[str, int], score: str
) -> None:
    """A run that checked a mutant passes, however many survived or were left unchecked.

    The step fails a run that checked none (#624), and only that: failing on a survivor would
    fail the weekly run for what it exists to report, and failing on a run cut short would hide
    the mutants it did judge. A run that killed every mutant lists only `killed`.
    """
    result = _run_results_step(tmp_path, _results_lines(counts))

    assert f"Mutation score: {score}" in _summary(result)
    assert "::error::" not in result.stdout, result.stdout


@needs_bash
@pytest.mark.parametrize(
    "lines",
    [
        pytest.param([], id="nothing-listed"),
        pytest.param(_results_lines({"killed": 3}), id="verdicts-listed-first"),
    ],
)
def test_a_failing_mutmut_results_fails_the_step(tmp_path: Path, lines: list[str]) -> None:
    """``2>/dev/null || true`` hid a crash of ``mutmut results``, and its listing passed (#624).

    A crash before any mutant was listed read as a run with nothing to report, and one after a
    few read as a run of those few. The step must fail with one error, print what mutmut said
    after it, and give no score, whatever the listing held when it failed.
    """
    crash = "Traceback (most recent call last): the stub mutmut crashed"
    result = _run_results_step(tmp_path, lines, fail=crash)

    _failed_summary(result)
    error = _the_error(result)
    assert crash in result.stdout, "mutmut's own message is not in the log"
    assert result.stdout.index(error) < result.stdout.index(crash), result.stdout
    page = (tmp_path / "step-summary.md").read_text(encoding="utf-8")
    assert "Mutation score: none" in page, page
    assert "%" not in result.stdout and "%" not in page


def test_report_runs_only_after_a_successful_mutate_job() -> None:
    """A failed mutmut run must leave the tracking issue alone (#1352)."""
    report = _jobs()["report"]

    assert report["needs"] == "mutate"
    assert "needs.mutate.result == 'success'" in report["if"]
    assert "always()" not in report["if"]


def test_only_report_can_write_issues() -> None:
    """``mutate`` runs project code, so it keeps read-only permissions."""
    data: dict[str, Any] = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    assert data["permissions"] == {"contents": "read"}
    writers = [n for n, j in _jobs().items() if "issues" in j.get("permissions", {})]
    assert writers == ["report"]
    assert _jobs()["report"]["permissions"]["issues"] == "write"
    assert "permissions" not in _jobs()["mutate"]


def test_report_reads_the_uploaded_artifact() -> None:
    """The download names the upload's artifact, and the script gets the file inside it."""
    (upload,) = [s for s in _steps() if "upload-artifact" in s.get("uses", "")]
    steps = _jobs()["report"]["steps"]
    (download,) = [s for s in steps if "download-artifact" in s.get("uses", "")]
    (run,) = [s for s in steps if "mutation_issue.py" in s.get("run", "")]

    assert download["with"]["name"] == upload["with"]["name"]
    assert f"{download['with']['path']}/mutmut-results.txt" in run["run"]
    assert any(p.endswith("mutmut-results.txt") for p in _upload_paths(upload))
    assert {"GH_TOKEN", "GH_REPO", "RUN_URL", "OWNER"} <= set(run["env"])


# `uv run mutmut show NAME`, as mutmut prints it: a `# name: status` line, then the diff.
# A mutant named in STUB_FAIL makes the stub fail.
_SHOW_STUB = """\
#!/bin/bash
[ "$1 $2 $3" = "run mutmut show" ] || { echo "unexpected: uv $*" >&2; exit 2; }
[ "$4" = "$STUB_FAIL" ] && exit 1
echo "# $4: survived"
echo "--- src/x.py"
echo "+++ src/x.py"
echo "-    a"
echo "+    b"
"""


def _run_gather(
    tmp_path: Path, lines: list[str] | None, fail: str = "none"
) -> subprocess.CompletedProcess[str]:
    """Run the gather step; *lines* None leaves the results file missing."""
    if lines is not None:
        (tmp_path / "tmp").mkdir()
        (tmp_path / "tmp" / "mutmut-results.txt").write_text(
            "".join(f"{line}\n" for line in lines), encoding="utf-8"
        )
    return _run_script(tmp_path, _step_index("mutmut show"), _SHOW_STUB, {"STUB_FAIL": fail})


@needs_bash
def test_the_gather_step_shows_only_the_mutants_not_killed(tmp_path: Path) -> None:
    result = _run_gather(tmp_path, _results_lines(_MUTANTS))

    assert result.returncode == 0, result.stdout + result.stderr
    diffs = (tmp_path / "tmp" / "mutmut-diffs.txt").read_text(encoding="utf-8")
    headers = [line for line in diffs.splitlines() if line.startswith("# ")]
    assert len(headers) == 6
    assert not any(h.startswith("# package_name.core.x_greet__mutmut_1:") for h in headers)
    assert "# package_name.core.x_greet__mutmut_75: survived" in headers


@needs_bash
def test_the_gather_step_writes_an_empty_file_without_results(tmp_path: Path) -> None:
    (tmp_path / "tmp").mkdir()
    result = _run_gather(tmp_path, None)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (tmp_path / "tmp" / "mutmut-diffs.txt").read_text(encoding="utf-8") == ""


@needs_bash
def test_the_gather_step_warns_and_goes_on_when_show_fails(tmp_path: Path) -> None:
    lines = _results_lines({"survived": 3})
    result = _run_gather(tmp_path, lines, fail="package_name.core.x_greet__mutmut_2")

    assert result.returncode == 0, result.stdout + result.stderr
    assert "::warning::" in result.stdout
    diffs = (tmp_path / "tmp" / "mutmut-diffs.txt").read_text(encoding="utf-8")
    assert diffs.count("# package_name.core.") == 2


def test_the_gather_step_runs_after_the_results_and_always() -> None:
    index = _step_index("mutmut show")

    assert index > _step_index("mutmut results")
    assert "always()" in str(_steps()[index].get("if", ""))


def test_both_files_are_uploaded() -> None:
    (upload,) = [s for s in _steps() if "upload-artifact" in s.get("uses", "")]

    assert _upload_paths(upload) == ["tmp/mutmut-results.txt", "tmp/mutmut-diffs.txt"]


def test_report_installs_nothing_and_pins_setup_uv_like_mutate() -> None:
    mutate_uv = next(s for s in _steps() if "setup-uv" in s.get("uses", ""))
    steps = _jobs()["report"]["steps"]
    (uv,) = [s for s in steps if "setup-uv" in s.get("uses", "")]
    (run,) = [s for s in steps if "mutation_issue.py" in s.get("run", "")]

    assert uv["uses"] == mutate_uv["uses"]
    assert uv["with"]["enable-cache"] is True
    assert run["run"].startswith("uv run --no-project python tools/mutation_issue.py")
    assert "--diffs tmp/mutmut-diffs.txt" in run["run"]
    assert "--accepted .config/mutation-accepted.toml" in run["run"]
    assert not any("uv sync" in s.get("run", "") for s in steps)

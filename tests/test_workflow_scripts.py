"""Scripts inside the CI and release workflows run for real (#1459).

Each test pulls a ``run:`` or ``github-script`` body out of the workflow and executes it
with bash or node: the ``ci.yml`` matrix script, the ``dependabot-blocked-label.yml``
steps (with a fake ``gh`` on ``PATH``), the ``breaking-change-detection.yml`` griffe step
(against a scratch git repository) and its comment script (with a mocked ``github``).
Structural tests cover the pins and the SBOM step.

Reads only ``.github/``, ``pyproject.toml`` and scratch directories, so it ships downstream.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import textwrap
import tomllib
from pathlib import Path
from typing import Any

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
WORKFLOWS = ROOT / ".github" / "workflows"

BASH = shutil.which("bash")
NODE = shutil.which("node")
posix_only = pytest.mark.skipif(
    sys.platform == "win32" or BASH is None,
    reason="runs the workflow's bash script with a POSIX shell and fake executables",
)

SHA = re.compile(r"^[0-9a-f]{40}$")


def _workflow(name: str) -> dict[Any, Any]:
    data: dict[Any, Any] = yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))
    return data


def _step(workflow: str, job: str, name: str) -> dict[str, Any]:
    steps: list[dict[str, Any]] = _workflow(workflow)["jobs"][job]["steps"]
    return next(s for s in steps if s.get("name") == name)


def _run_bash(
    script: str, tmp_path: Path, env: dict[str, str], path_prefix: Path | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a step body the way Actions does for ``shell: bash`` (``bash -e``)."""
    assert BASH is not None
    full_env = {**os.environ, **env}
    if path_prefix is not None:
        full_env["PATH"] = f"{path_prefix}{os.pathsep}{full_env['PATH']}"
    script_file = tmp_path / "step.sh"
    script_file.write_text(script, encoding="utf-8")
    return subprocess.run(
        [BASH, "-e", "-o", "pipefail", str(script_file)],
        env=full_env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
        cwd=tmp_path,
    )


def _git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-c", "commit.gpgsign=false", "-c", "user.name=t", "-c", "user.email=t@t", *args],
        cwd=repo,
        check=True,
        capture_output=True,
    )


# --- ci.yml matrix ---------------------------------------------------------


def _matrix(
    tmp_path: Path, oldest: str, newest: str, full: str = "false", all_os: str = "false"
) -> tuple[int, list[dict[str, str]], str]:
    script = _step("ci.yml", "setup", "Set matrix based on config and label")["run"]
    out = tmp_path / "github_output"
    out.write_text("", encoding="utf-8")
    result = _run_bash(
        script,
        tmp_path,
        {
            "OLDEST": oldest,
            "NEWEST": newest,
            "FULL_MATRIX": full,
            "ALL_OS": all_os,
            "GITHUB_OUTPUT": str(out),
        },
    )
    text = out.read_text(encoding="utf-8")
    include: list[dict[str, str]] = []
    for line in text.splitlines():
        if line.startswith("matrix="):
            include = json.loads(line.removeprefix("matrix="))["include"]
    return result.returncode, include, result.stdout


@posix_only
def test_matrix_lists_a_single_supported_version_once(tmp_path: Path) -> None:
    code, include, _ = _matrix(tmp_path, "3.12", "3.12")
    assert code == 0
    assert include == [
        {"os": "ubuntu-latest", "python-version": "3.12"},
        {"os": "windows-latest", "python-version": "3.12"},
    ]


@posix_only
def test_matrix_for_two_versions_keeps_both_bookends(tmp_path: Path) -> None:
    code, include, _ = _matrix(tmp_path, "3.12", "3.13")
    assert code == 0
    assert [(e["os"], e["python-version"]) for e in include] == [
        ("ubuntu-latest", "3.12"),
        ("ubuntu-latest", "3.13"),
        ("windows-latest", "3.13"),
    ]


@posix_only
def test_matrix_for_many_versions_keeps_the_bookends_only(tmp_path: Path) -> None:
    code, include, _ = _matrix(tmp_path, "3.12", "3.14")
    assert code == 0
    assert {e["python-version"] for e in include} == {"3.12", "3.14"}
    assert len(include) == 3


@posix_only
def test_matrix_for_a_single_version_with_all_os_lists_each_os_once(tmp_path: Path) -> None:
    code, include, _ = _matrix(tmp_path, "3.12", "3.12", full="true", all_os="true")
    assert code == 0
    assert len(include) == 3
    assert len({(e["os"], e["python-version"]) for e in include}) == 3


# --- dependabot-blocked-label.yml -----------------------------------------

FAKE_GH = textwrap.dedent(
    """\
    #!/usr/bin/env bash
    echo "gh $*" >> "$FAKE_GH_LOG"
    if [[ "$1 $2" == "pr view" ]]; then
      if [[ "$*" == *autoMergeRequest* ]]; then
        [[ -n "$FAKE_GH_FAIL_VIEW" ]] && { echo "view failed" >&2; exit 1; }
        echo "$FAKE_GH_AUTOMERGE"
      else
        [[ -n "$FAKE_GH_FAIL_VIEW" ]] && { echo "view failed" >&2; exit 1; }
        echo "$FAKE_GH_LABEL"
      fi
      exit 0
    fi
    if [[ "$1 $2" == "pr merge" && -n "$FAKE_GH_FAIL_MERGE" ]]; then
      echo "merge failed" >&2
      exit 1
    fi
    if [[ "$1 $2" == "pr edit" && -n "$FAKE_GH_FAIL_EDIT" ]]; then
      echo "edit failed" >&2
      exit 1
    fi
    exit 0
    """
)


def _fake_gh(tmp_path: Path) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    gh = bin_dir / "gh"
    gh.write_text(FAKE_GH, encoding="utf-8")
    gh.chmod(0o755)
    return bin_dir


def _blocked(
    tmp_path: Path, step: str, **fake: str
) -> tuple[subprocess.CompletedProcess[str], list[str]]:
    script = _step("dependabot-blocked-label.yml", "handle-blocked-label", step)["run"]
    log = tmp_path / "gh.log"
    log.write_text("", encoding="utf-8")
    env = {
        "PR_NUMBER": "7",
        "GITHUB_REPOSITORY": "o/r",
        "FAKE_GH_LOG": str(log),
        "FAKE_GH_AUTOMERGE": "",
        "FAKE_GH_LABEL": "",
        "FAKE_GH_FAIL_MERGE": "",
        "FAKE_GH_FAIL_EDIT": "",
        "FAKE_GH_FAIL_VIEW": "",
        **fake,
    }
    result = _run_bash(script, tmp_path, env, path_prefix=_fake_gh(tmp_path))
    return result, log.read_text(encoding="utf-8").splitlines()


@posix_only
def test_disable_auto_merge_runs_when_enabled(tmp_path: Path) -> None:
    result, calls = _blocked(tmp_path, "Disable auto-merge", FAKE_GH_AUTOMERGE="true")
    assert result.returncode == 0
    assert any(c.startswith("gh pr merge --disable-auto 7") for c in calls)


@posix_only
def test_disable_auto_merge_with_nothing_to_disable_succeeds(tmp_path: Path) -> None:
    result, calls = _blocked(tmp_path, "Disable auto-merge", FAKE_GH_AUTOMERGE="false")
    assert result.returncode == 0
    assert not any(c.startswith("gh pr merge") for c in calls)
    assert "nothing to disable" in result.stdout


@posix_only
def test_disable_auto_merge_failure_fails_the_step(tmp_path: Path) -> None:
    result, _ = _blocked(
        tmp_path, "Disable auto-merge", FAKE_GH_AUTOMERGE="true", FAKE_GH_FAIL_MERGE="1"
    )
    assert result.returncode != 0
    assert "merge failed" in result.stderr


@posix_only
def test_remove_label_runs_when_the_label_is_present(tmp_path: Path) -> None:
    result, calls = _blocked(tmp_path, "Remove ready-to-merge label", FAKE_GH_LABEL="true")
    assert result.returncode == 0
    assert any("--remove-label ready-to-merge" in c for c in calls)


@posix_only
def test_remove_label_with_no_label_succeeds(tmp_path: Path) -> None:
    result, calls = _blocked(tmp_path, "Remove ready-to-merge label", FAKE_GH_LABEL="false")
    assert result.returncode == 0
    assert not any(c.startswith("gh pr edit") for c in calls)
    assert "nothing to remove" in result.stdout


@posix_only
def test_remove_label_failure_fails_the_step(tmp_path: Path) -> None:
    result, _ = _blocked(
        tmp_path, "Remove ready-to-merge label", FAKE_GH_LABEL="true", FAKE_GH_FAIL_EDIT="1"
    )
    assert result.returncode != 0
    assert "edit failed" in result.stderr


@posix_only
@pytest.mark.parametrize("step", ["Disable auto-merge", "Remove ready-to-merge label"])
def test_a_failing_lookup_fails_the_step(tmp_path: Path, step: str) -> None:
    result, _ = _blocked(tmp_path, step, FAKE_GH_FAIL_VIEW="1")
    assert result.returncode != 0


def _blocked_steps() -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = _workflow("dependabot-blocked-label.yml")["jobs"][
        "handle-blocked-label"
    ]["steps"]
    return steps


def test_later_blocked_label_steps_run_after_an_earlier_failure() -> None:
    """A failed disable must not skip the label removal or the comment (#1459)."""
    disable, unlabel, comment = _blocked_steps()
    assert "if" not in disable
    assert unlabel["if"] == "always()"
    assert comment["if"] == "always()"
    assert "continue-on-error" not in {k for s in (disable, unlabel, comment) for k in s}, (
        "continue-on-error would end the job green; the job must stay red on a failure"
    )


def test_the_comment_reads_the_outcome_of_the_earlier_steps() -> None:
    disable, unlabel, comment = _blocked_steps()
    assert comment["env"]["DISABLE_OUTCOME"] == f"${{{{ steps.{disable['id']}.outcome }}}}"
    assert comment["env"]["UNLABEL_OUTCOME"] == f"${{{{ steps.{unlabel['id']}.outcome }}}}"


BLOCKED_HARNESS = textwrap.dedent(
    """\
    const fs = require('fs');
    const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
    const script = fs.readFileSync(cfg.script, 'utf8');
    const created = [];
    const github = { rest: { issues: {
      listComments: async () => ({ data: [] }),
      deleteComment: async () => {},
      createComment: async (a) => { created.push(a.body); },
    } } };
    const context = { repo: { owner: 'o', repo: 'r' } };
    Object.assign(process.env, cfg.env);
    const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
    new AsyncFunction('github', 'context', script)(github, context)
      .then(() => console.log(JSON.stringify({ created })));
    """
)


def _blocked_comment(tmp_path: Path, disable: str, unlabel: str) -> str:
    assert NODE is not None
    script = _blocked_steps()[2]["with"]["script"]
    (tmp_path / "script.js").write_text(script, encoding="utf-8")
    (tmp_path / "harness.js").write_text(BLOCKED_HARNESS, encoding="utf-8")
    env = {
        "PR_NUMBER": "7",
        "LABEL_NAME": "automerge-blocked",
        "DISABLE_OUTCOME": disable,
        "UNLABEL_OUTCOME": unlabel,
    }
    cfg = {"script": str(tmp_path / "script.js"), "env": env}
    (tmp_path / "cfg.json").write_text(json.dumps(cfg), encoding="utf-8")
    out = subprocess.run(
        [str(NODE), str(tmp_path / "harness.js"), str(tmp_path / "cfg.json")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        cwd=tmp_path,
    )
    created: list[str] = json.loads(out.stdout.strip().splitlines()[-1])["created"]
    assert len(created) == 1
    return created[0]


@pytest.mark.skipif(NODE is None, reason="node is not installed")
def test_comment_claims_success_only_when_both_steps_succeeded(tmp_path: Path) -> None:
    body = _blocked_comment(tmp_path, "success", "success")
    assert "Auto-merge disabled" in body


@pytest.mark.skipif(NODE is None, reason="node is not installed")
@pytest.mark.parametrize(
    ("disable", "unlabel", "named"),
    [
        ("failure", "success", "disable auto-merge"),
        ("success", "failure", "remove the `ready-to-merge` label"),
        ("failure", "failure", "disable auto-merge or remove"),
    ],
)
def test_comment_does_not_claim_a_step_that_failed(
    tmp_path: Path, disable: str, unlabel: str, named: str
) -> None:
    body = _blocked_comment(tmp_path, disable, unlabel)
    assert "Auto-merge disabled" not in body
    assert named in body
    assert "<!-- dependabot-automerge:status -->" in body


# --- breaking-change-detection.yml: griffe step ----------------------------

GRIFFE = shutil.which("griffe")


def _griffe_repo(tmp_path: Path, package: str, *, breaking: bool) -> Path:
    """A git repo whose ``origin/main`` ref holds f(a, b) and whose HEAD holds the change."""
    repo = tmp_path / "repo"
    pkg = repo / "src" / package
    pkg.mkdir(parents=True)
    (pkg / "__init__.py").write_text("def f(a, b): ...\n", encoding="utf-8")
    _git(repo, "init", "-q", "-b", "main")
    _git(repo, "add", ".")
    _git(repo, "commit", "-qm", "base")
    _git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")
    body = "def f(a): ...\n" if breaking else "def f(a, b): ...\ndef g(): ...\n"
    (pkg / "__init__.py").write_text(body, encoding="utf-8")
    _git(repo, "commit", "-qam", "change")
    return repo


def _fake_uv(tmp_path: Path) -> Path:
    """A ``uv`` that runs the griffe on PATH for ``uv run --no-sync griffe ...``."""
    assert GRIFFE is not None
    bin_dir = tmp_path / "uvbin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(f'#!/usr/bin/env bash\nshift 2\nexec "{GRIFFE}" "${{@:2}}"\n', encoding="utf-8")
    uv.chmod(0o755)
    return bin_dir


def _griffe_step(tmp_path: Path, *, breaking: bool, base_ref: str) -> dict[str, Any]:
    script = _step(
        "breaking-change-detection.yml", "detect-breaking-changes", "Check for breaking changes"
    )["run"]
    match = re.search(r"griffe check (\S+)", script)
    assert match is not None
    repo = _griffe_repo(tmp_path, match.group(1), breaking=breaking)
    out = tmp_path / "github_output"
    summary = tmp_path / "summary.md"
    out.write_text("", encoding="utf-8")
    summary.write_text("", encoding="utf-8")
    env = {"BASE_REF": base_ref, "GITHUB_OUTPUT": str(out), "GITHUB_STEP_SUMMARY": str(summary)}
    full_env = {**os.environ, **env}
    full_env["PATH"] = f"{_fake_uv(tmp_path)}{os.pathsep}{full_env['PATH']}"
    script_file = tmp_path / "griffe-step.sh"
    script_file.write_text(script, encoding="utf-8")
    assert BASH is not None
    result = subprocess.run(
        [BASH, "-e", "-o", "pipefail", str(script_file)],
        env=full_env,
        cwd=repo,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=False,
    )
    outputs = dict(
        line.split("=", 1)
        for line in out.read_text(encoding="utf-8").splitlines()
        if re.match(r"^(has_breaking|crashed)=", line)
    )
    return {
        "code": result.returncode,
        "outputs": outputs,
        "summary": summary.read_text(encoding="utf-8"),
        "stdout": result.stdout,
    }


griffe_available = pytest.mark.skipif(GRIFFE is None, reason="griffe is not installed")


@posix_only
@griffe_available
def test_griffe_step_reports_a_breaking_change(tmp_path: Path) -> None:
    r = _griffe_step(tmp_path, breaking=True, base_ref="main")
    assert r["code"] == 0
    assert r["outputs"] == {"has_breaking": "true", "crashed": "false"}
    assert "Parameter was removed" in r["summary"]


@posix_only
@griffe_available
def test_griffe_step_passes_when_nothing_breaks(tmp_path: Path) -> None:
    r = _griffe_step(tmp_path, breaking=False, base_ref="main")
    assert r["code"] == 0
    assert r["outputs"] == {"has_breaking": "false", "crashed": "false"}
    assert "No breaking changes detected" in r["summary"]


@posix_only
@griffe_available
def test_griffe_crash_is_not_reported_as_a_breaking_change(tmp_path: Path) -> None:
    r = _griffe_step(tmp_path, breaking=True, base_ref="no-such-branch")
    assert r["code"] != 0
    assert r["outputs"] == {"has_breaking": "false", "crashed": "true"}
    assert "not a breaking-change report" in r["summary"]
    assert "::error::griffe failed to run" in r["stdout"]


def test_griffe_comes_from_the_lock_file_not_an_unpinned_pip_install() -> None:
    steps = _workflow("breaking-change-detection.yml")["jobs"]["detect-breaking-changes"]["steps"]
    runs = "\n".join(str(s.get("run", "")) for s in steps)
    assert "pip install" not in runs
    assert "uv sync --frozen" in runs


def test_the_dev_extra_declares_griffe_directly() -> None:
    # The workflow runs `griffe check`. mkdocstrings-python 2.0.3 and later depend on
    # griffelib, which ships no `griffe` command, so the CLI must not rely on them (#1513).
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    dev = pyproject["project"]["optional-dependencies"]["dev"]
    names = {re.split(r"[\s\[<>=!~;]", dep, maxsplit=1)[0].lower() for dep in dev}
    assert "griffe" in names


def test_the_report_step_is_skipped_when_griffe_crashed() -> None:
    step = _step(
        "breaking-change-detection.yml", "detect-breaking-changes", "Report breaking changes"
    )
    assert "steps.griffe.outputs.crashed == 'false'" in step["if"]


# --- breaking-change-detection.yml: comment script -------------------------

HARNESS = textwrap.dedent(
    """\
    const fs = require('fs');
    const cfg = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
    const script = fs.readFileSync(cfg.script, 'utf8');
    const calls = [];
    const failed = [];
    const warnings = [];
    const forbid = (name) => async () => {
      calls.push(name);
      if (cfg.commentError) { const e = new Error('denied'); e.status = cfg.commentError; throw e; }
      return { data: [] };
    };
    const github = {
      rest: {
        issues: {
          listComments: forbid('list'), createComment: forbid('create'),
          updateComment: forbid('update'), deleteComment: forbid('delete'),
        },
        pulls: { listCommits: async () => {} },
      },
      paginate: async () => [{ commit: { message: 'feat: x' } }],
    };
    const context = {
      repo: { owner: 'o', repo: 'r' },
      payload: { pull_request: { number: 1, head: { repo: { full_name: cfg.headRepo } } } },
    };
    const core = {
      setFailed: (m) => failed.push(m),
      warning: (m) => warnings.push(m),
    };
    process.env.HAS_BREAKING = cfg.hasBreaking;
    process.env.GRIFFE_OUTPUT = 'x: f(b): Parameter was removed';
    const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
    new AsyncFunction('github', 'context', 'core', script)(github, context, core)
      .then(() => console.log(JSON.stringify({ ok: true, calls, failed, warnings })))
      .catch((e) => console.log(
        JSON.stringify({ ok: false, error: e.message, calls, failed, warnings })));
    """
)


def _run_report(
    tmp_path: Path, *, head_repo: str, comment_error: int | None, has_breaking: str
) -> dict[str, Any]:
    assert NODE is not None
    script = _step(
        "breaking-change-detection.yml", "detect-breaking-changes", "Report breaking changes"
    )["with"]["script"]
    (tmp_path / "script.js").write_text(script, encoding="utf-8")
    (tmp_path / "harness.js").write_text(HARNESS, encoding="utf-8")
    cfg = {
        "script": str(tmp_path / "script.js"),
        "headRepo": head_repo,
        "commentError": comment_error,
        "hasBreaking": has_breaking,
    }
    (tmp_path / "cfg.json").write_text(json.dumps(cfg), encoding="utf-8")
    out = subprocess.run(
        [NODE, str(tmp_path / "harness.js"), str(tmp_path / "cfg.json")],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        cwd=tmp_path,
    )
    result: dict[str, Any] = json.loads(out.stdout.strip().splitlines()[-1])
    return result


needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@needs_node
def test_fork_pr_still_fails_an_undocumented_break_when_the_comment_is_denied(
    tmp_path: Path,
) -> None:
    r = _run_report(tmp_path, head_repo="fork/r", comment_error=403, has_breaking="true")
    assert r["ok"] is True
    assert r["warnings"]
    assert len(r["failed"]) == 1


@needs_node
def test_fork_pr_with_no_break_does_not_fail_on_a_denied_comment(tmp_path: Path) -> None:
    r = _run_report(tmp_path, head_repo="fork/r", comment_error=403, has_breaking="false")
    assert r["ok"] is True
    assert r["failed"] == []


@needs_node
def test_same_repo_pr_still_fails_when_the_comment_is_denied(tmp_path: Path) -> None:
    r = _run_report(tmp_path, head_repo="o/r", comment_error=403, has_breaking="true")
    assert r["ok"] is False
    assert r["error"] == "denied"


@needs_node
def test_fork_pr_does_not_swallow_other_errors(tmp_path: Path) -> None:
    r = _run_report(tmp_path, head_repo="fork/r", comment_error=500, has_breaking="true")
    assert r["ok"] is False


# --- pins and SBOM ---------------------------------------------------------


@pytest.mark.parametrize("name", ["release.yml", "testpypi.yml"])
def test_publish_action_is_pinned_to_a_commit_with_a_version_comment(name: str) -> None:
    lines = [
        line
        for line in (WORKFLOWS / name).read_text(encoding="utf-8").splitlines()
        if "pypa/gh-action-pypi-publish@" in line
    ]
    assert lines, f"{name} no longer uses the publish action"
    for line in lines:
        match = re.search(r"@(\S+)\s+#\s*(v\d+\.\d+\.\d+)\s*$", line)
        assert match is not None, f"not pinned with a version comment: {line.strip()}"
        assert SHA.match(match.group(1)), f"not a commit SHA: {line.strip()}"


def test_sbom_describes_the_built_wheel_not_the_build_environment() -> None:
    step = _step("release.yml", "build", "Generate SBOM (JSON and XML)")
    run: str = step["run"]
    assert "dist/*.whl" in run, "the SBOM must be read from an environment holding the wheel"
    assert "uv venv" in run
    assert re.search(r"cyclonedx-py environment .*\\\n?.*sbom_env", run), (
        "cyclonedx-py must be given the scratch interpreter, not the build environment"
    )
    assert "dist/sbom." in run


def test_breaking_change_job_installs_the_locked_tools_without_the_project() -> None:
    """The pull request's own code is read by griffe, never built in this job (#1459)."""
    step = _step("breaking-change-detection.yml", "detect-breaking-changes", "Install dependencies")
    assert "uv sync --frozen" in step["run"]
    assert "--no-install-project" in step["run"]

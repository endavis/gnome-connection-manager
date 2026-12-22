"""The PR issue-link rule: `doit pr_merge` and the PR check find the same issues (#1458).

One list of bodies feeds both sides: `_extract_linked_issues` in Python, and the
`validate-issue-link` script of `.github/workflows/pr-checks.yml`, run under Node.
"""

import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

from tools.doit.github import _extract_linked_issues

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github" / "workflows" / "pr-checks.yml"
PR_TEMPLATE = ROOT / ".github" / "pull_request_template.md"
RELEASE_PY = ROOT / "tools" / "doit" / "release.py"

# (body, issues `doit pr_merge` finds). The PR check passes exactly when this is non-empty.
CASES: list[tuple[str, list[str]]] = [
    ("Addresses #123", ["123"]),
    ("Addresses #123\nAddresses #456", ["123", "456"]),
    ("Addresses #123\nAddresses #123", ["123"]),
    ("Addresses   #9", ["9"]),
    ("Addresses\n#9", ["9"]),
    ("Addresses #12abc", ["12"]),
    ("Intro\n\nAddresses #5\nMore", ["5"]),
    ("Addresses #1, #2", ["1"]),
    ("Addresses #1 and #2", ["1"]),
    ("Addresses #1\r\nAddresses #2\r\n", ["1", "2"]),
    ("text\r\nAddresses #3", ["3"]),
    ("```\nAddresses #123\n```", ["123"]),
    ("<!-- note -->\nAddresses #8", ["8"]),
    ("addresses #5", []),
    ("ADDRESSES #5", []),
    ("This PR Addresses #5", []),
    (" Addresses #5", []),
    ("Addresses: #5", []),
    ("Addresses owner/repo#5", []),
    ("Addresses #", []),
    ("See #5", []),
    ("Closes #5", []),
    ("Fixes #5", []),
    ("Part of #5", []),
    ("", []),
    ("<!-- Addresses #5 -->", []),
    ("<!--\nmulti\nAddresses #5\n-->", []),
    ("<!-- unclosed\nAddresses #5", []),
    ("<!-- Link to the issue this PR addresses -->\nAddresses #(issue)", []),
    ("a\rAddresses #5", []),
]

# What the failure message must say for a body with a near miss.
NEAR_MISSES: list[tuple[str, str]] = [
    ("addresses #5", "wrong case"),
    ("This PR Addresses #5", "middle of a line"),
    (" Addresses #5", "indented"),
    ("Closes #5", "Closes/Fixes"),
    ("Part of #5", "Closes/Fixes"),
    ("See #5", 'bare "#N"'),
]

HARNESS = """
const script = process.argv[1];
const pr = JSON.parse(process.argv[2]);
const failures = [];
const context = { payload: { pull_request: pr } };
const core = { setFailed: (m) => failures.push(m), info() {}, warning() {} };
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
new AsyncFunction('context', 'core', 'console', script)(context, core, { log() {} })
  .then(() => process.stdout.write(JSON.stringify(failures)));
"""

needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")


def _script() -> str:
    workflow = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    for job in workflow["jobs"].values():
        for step in job["steps"]:
            if step.get("name") == "Check for linked issue":
                script: str = step["with"]["script"]
                return script
    raise AssertionError("no step named 'Check for linked issue'")


def _failures(
    body: str | None, title: str = "feat: x", ref: str = "feat/1-x", user: str = "someone"
) -> list[str]:
    node = shutil.which("node")
    assert node is not None
    pr: dict[str, Any] = {
        "body": body,
        "title": title,
        "head": {"ref": ref},
        "user": {"login": user},
    }
    result = subprocess.run(
        [node, "-e", HARNESS, _script(), json.dumps(pr)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
        timeout=60,
    )
    failures: list[str] = json.loads(result.stdout)
    return failures


@pytest.mark.parametrize(("body", "expected"), CASES)
def test_pr_merge_finds_the_issues(body: str, expected: list[str]) -> None:
    assert _extract_linked_issues(body) == expected


@needs_node
@pytest.mark.parametrize(("body", "expected"), CASES)
def test_the_pr_check_agrees(body: str, expected: list[str]) -> None:
    assert (_failures(body) == []) is bool(expected)


@needs_node
def test_a_title_reference_does_not_pass() -> None:
    assert _failures("no link here", title="feat: x (#5)")


@needs_node
def test_a_missing_body_fails() -> None:
    assert _failures(None)


@needs_node
@pytest.mark.parametrize(("body", "hint"), NEAR_MISSES)
def test_the_failure_names_the_form_and_the_near_miss(body: str, hint: str) -> None:
    (message,) = _failures(body)
    assert "Addresses #123" in message
    assert "capital A" in message
    assert "start of the line" in message
    assert hint in message


@needs_node
def test_the_failure_without_a_near_miss_has_no_hints() -> None:
    (message,) = _failures("nothing relevant")
    assert "What to change" not in message


@needs_node
@pytest.mark.parametrize(
    ("ref", "user"),
    [("release/v1.2.3", "someone"), ("feat/1-x", "dependabot[bot]")],
)
def test_the_exemptions_pass_with_an_empty_body(ref: str, user: str) -> None:
    assert _failures("", ref=ref, user=user) == []


@needs_node
def test_other_branches_and_users_are_not_exempt() -> None:
    assert _failures("", ref="feature/release/v1", user="dependabot-fake")


def test_the_pr_template_with_the_placeholder_filled_is_accepted() -> None:
    body = PR_TEMPLATE.read_text(encoding="utf-8")
    assert "Addresses #(issue)" in body
    assert _extract_linked_issues(body) == []  # the unfilled template links nothing
    filled = body.replace("#(issue)", "#7")
    assert _extract_linked_issues(filled) == ["7"]


@needs_node
def test_the_pr_check_accepts_the_filled_pr_template() -> None:
    body = PR_TEMPLATE.read_text(encoding="utf-8")
    assert _failures(body) != []
    assert _failures(body.replace("#(issue)", "#7")) == []


def _release_related_issue(issue: int) -> str:
    """Evaluate the `related_issue` expression of `doit release_create` for an issue."""
    source = RELEASE_PY.read_text(encoding="utf-8")
    match = re.search(r'related_issue = (f"[^"\n]*") if issue else ""', source)
    assert match, "release.py no longer builds related_issue this way"
    value = eval(match.group(1), {"issue": issue})
    assert isinstance(value, str)
    return value


def test_the_release_pr_body_shape_is_accepted() -> None:
    body = f"## Description\nRelease v1\n{_release_related_issue(12)}\n## Type of Change\n"
    assert _extract_linked_issues(body) == ["12"]


@needs_node
def test_the_pr_check_accepts_the_release_pr_body_shape() -> None:
    body = f"## Description\nRelease v1\n{_release_related_issue(12)}\n## Type of Change\n"
    assert _failures(body) == []

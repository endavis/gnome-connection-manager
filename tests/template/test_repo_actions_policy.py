"""Tests for the ``repo_actions_policy`` doit task (#1369)."""

import io
import json
import subprocess
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml
from rich.console import Console

from tools.doit import discover_tasks
from tools.doit.github import (
    ACTIONS_POLICY_NAME,
    ACTIONS_POLICY_WORKFLOWS,
    _workflow_events,
    desired_actions_policy,
    sync_actions_policy,
    task_repo_actions_policy,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _console() -> tuple[Console, io.StringIO]:
    buf = io.StringIO()
    return Console(file=buf, width=200), buf


def _make_root(tmp_path: Path, files: dict[str, str] | None = None) -> Path:
    files = (
        files
        if files is not None
        else {
            ACTIONS_POLICY_WORKFLOWS[0]: "on:\n  pull_request_target:\n    types: [opened]\n",
            ACTIONS_POLICY_WORKFLOWS[1]: "on:\n  pull_request_target:\n",
        }
    )
    for rel, text in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def _writes(mock: MagicMock) -> list[list[str]]:
    return [c.args[0] for c in mock.call_args_list if "--method" in c.args[0]]


def _wire(mock: MagicMock, policies: list[dict[str, Any]]) -> None:
    """Stateful gh modelled on the live API (#1369).

    The list GET returns each policy with ``conditions`` and ``rules`` as
    ``null``; only ``GET .../actions/policies/<id>`` returns them in full.
    POST stores a policy.
    """

    def handler(cmd: list[str]) -> MagicMock:
        if "--method" not in cmd:
            endpoint = cmd[2]
            tail = endpoint.rsplit("/", 1)[-1]
            if tail.isdigit():
                match = next((p for p in policies if p["id"] == int(tail)), {})
                return MagicMock(returncode=0, stdout=json.dumps(match), stderr="")
            summaries = [{**p, "conditions": None, "rules": None} for p in policies]
            return MagicMock(returncode=0, stdout=json.dumps({"policies": summaries}), stderr="")
        method = cmd[cmd.index("--method") + 1]
        body = json.loads(mock.call_args.kwargs["input"])
        if method == "POST":
            policies.append({"id": 7, **body})
        return MagicMock(returncode=0, stdout="{}", stderr="")

    mock.register({("gh", "api"): handler})


class TestWorkflowEvents:
    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("on: pull_request_target\n", {"pull_request_target"}),
            ("on: [push, pull_request]\n", {"push", "pull_request"}),
            ("on:\n  push:\n  workflow_call:\n", {"push", "workflow_call"}),
            ("name: x\n", set()),
        ],
    )
    def test_forms(self, tmp_path: Path, text: str, expected: set[str]) -> None:
        path = tmp_path / "w.yml"
        path.write_text(text, encoding="utf-8")
        assert _workflow_events(path) == expected


class TestDesiredPolicy:
    def test_real_repo_matches_workflows_and_docs(self) -> None:
        desired = desired_actions_policy(REPO_ROOT)
        assert desired is not None
        allowed = set(desired["rules"][0]["parameters"]["allowed_events"])
        assert desired["conditions"]["workflow_path"]["include"] == list(ACTIONS_POLICY_WORKFLOWS)
        triggers: set[str] = set()
        for rel in ACTIONS_POLICY_WORKFLOWS:
            data = yaml.safe_load((REPO_ROOT / rel).read_text(encoding="utf-8"))
            on = data.get("on", data.get(True))
            triggers |= {on} if isinstance(on, str) else set(on)
        assert triggers <= allowed
        doc = (REPO_ROOT / "docs/development/dependabot-automerge.md").read_text(encoding="utf-8")
        block = doc.split("<<'JSON'\n", 1)[1].split("\nJSON", 1)[0]
        assert set(json.loads(block)["rules"][0]["parameters"]["allowed_events"]) == allowed

    def test_none_without_workflows(self, tmp_path: Path) -> None:
        assert desired_actions_policy(tmp_path) is None

    def test_only_existing_workflow(self, tmp_path: Path) -> None:
        root = _make_root(tmp_path, {ACTIONS_POLICY_WORKFLOWS[1]: "on: pull_request_target\n"})
        desired = desired_actions_policy(root)
        assert desired is not None
        assert desired["conditions"]["workflow_path"]["include"] == [ACTIONS_POLICY_WORKFLOWS[1]]


class TestSyncActionsPolicy:
    def test_creates_when_missing(self, tmp_path: Path, mock_subprocess: MagicMock) -> None:
        root = _make_root(tmp_path)
        _wire(mock_subprocess, [])
        console, buf = _console()
        assert sync_actions_policy(console=console, root=root) == "created"
        writes = _writes(mock_subprocess)
        assert len(writes) == 1
        assert "POST" in writes[0]
        assert json.loads(mock_subprocess.call_args.kwargs["input"]) == desired_actions_policy(root)
        assert "created" in buf.getvalue()

    def test_unchanged_makes_no_write(self, tmp_path: Path, mock_subprocess: MagicMock) -> None:
        root = _make_root(tmp_path)
        desired = desired_actions_policy(root)
        assert desired is not None
        current = {"id": 3, **dict(reversed(list(desired.items())))}
        _wire(mock_subprocess, [current])
        assert sync_actions_policy(console=_console()[0], root=root) == "unchanged"
        assert _writes(mock_subprocess) == []

    def test_idempotent_second_run(self, tmp_path: Path, mock_subprocess: MagicMock) -> None:
        root = _make_root(tmp_path)
        _wire(mock_subprocess, [])
        assert sync_actions_policy(console=_console()[0], root=root) == "created"
        assert sync_actions_policy(console=_console()[0], root=root) == "unchanged"
        assert len(_writes(mock_subprocess)) == 1

    @pytest.mark.parametrize("drift", ["include", "events", "enforcement"])
    def test_drift_updates(self, tmp_path: Path, mock_subprocess: MagicMock, drift: str) -> None:
        root = _make_root(tmp_path)
        current = json.loads(json.dumps(desired_actions_policy(root)))
        current["id"] = 3
        if drift == "include":
            current["conditions"]["workflow_path"]["include"] = ["x.yml"]
        elif drift == "events":
            current["rules"][0]["parameters"]["allowed_events"] = ["push"]
        else:
            current["enforcement"] = "disabled"
        _wire(mock_subprocess, [current])
        assert sync_actions_policy(console=_console()[0], root=root) == "updated"
        writes = _writes(mock_subprocess)
        assert len(writes) == 1
        assert "PUT" in writes[0]
        assert writes[0][-3].endswith("/actions/policies/3")
        assert json.loads(mock_subprocess.call_args.kwargs["input"]) == desired_actions_policy(root)

    def test_other_named_policy_ignored(self, tmp_path: Path, mock_subprocess: MagicMock) -> None:
        root = _make_root(tmp_path)
        _wire(mock_subprocess, [{"id": 1, "name": "other"}])
        assert sync_actions_policy(console=_console()[0], root=root) == "created"

    def test_dry_run_create_and_update(self, tmp_path: Path, mock_subprocess: MagicMock) -> None:
        root = _make_root(tmp_path)
        _wire(mock_subprocess, [])
        console, buf = _console()
        assert sync_actions_policy(dry_run=True, console=console, root=root) == "created"
        assert "would create" in buf.getvalue()
        assert "would send: POST repos/{owner}/{repo}/actions/policies {" in buf.getvalue()
        _wire(mock_subprocess, [{"id": 3, "name": ACTIONS_POLICY_NAME, "enforcement": "disabled"}])
        console, buf = _console()
        assert sync_actions_policy(dry_run=True, console=console, root=root) == "updated"
        assert "would update" in buf.getvalue()
        assert "would send: PUT repos/{owner}/{repo}/actions/policies/3 {" in buf.getvalue()
        assert _writes(mock_subprocess) == []

    def test_skipped_without_workflows(self, tmp_path: Path, mock_subprocess: MagicMock) -> None:
        assert sync_actions_policy(console=_console()[0], root=tmp_path) == "skipped"
        mock_subprocess.assert_not_called()

    @pytest.mark.parametrize("code", ["403", "404"])
    @pytest.mark.parametrize("phase", ["get", "post"])
    def test_refused_exits_with_hint(
        self, tmp_path: Path, mock_subprocess: MagicMock, code: str, phase: str
    ) -> None:
        root = _make_root(tmp_path)
        err = subprocess.CalledProcessError(1, ["gh"], stderr=f"gh: nope (HTTP {code})")

        def handler(cmd: list[str]) -> MagicMock | BaseException:
            if "--method" in cmd or phase == "get":
                return err
            return MagicMock(returncode=0, stdout='{"policies": []}', stderr="")

        mock_subprocess.register({("gh", "api"): handler})
        console, buf = _console()
        with pytest.raises(SystemExit) as exc:
            sync_actions_policy(console=console, root=root)
        assert exc.value.code == 1
        assert "required-actions-event-policy" in buf.getvalue()
        assert "administer" in buf.getvalue()

    def test_other_failure_exits_without_hint(
        self, tmp_path: Path, mock_subprocess: MagicMock
    ) -> None:
        root = _make_root(tmp_path)
        err = subprocess.CalledProcessError(1, ["gh"], stderr="HTTP 422 bad")
        mock_subprocess.register({("gh", "api"): err})
        console, buf = _console()
        with pytest.raises(SystemExit) as exc:
            sync_actions_policy(console=console, root=root)
        assert exc.value.code == 1
        assert "required-actions-event-policy" not in buf.getvalue()


class TestTask:
    def test_task_shape(self) -> None:
        task = task_repo_actions_policy()
        assert [p["long"] for p in task["params"]] == ["dry-run"]

    def test_task_discovered(self) -> None:
        assert "task_repo_actions_policy" in discover_tasks()

"""Behavioural tests for the dependabot auto-merge ``Decide eligibility`` step (#1443).

The inline script is extracted from the parsed workflow and run with Node against
an invented config, so the real repository config never affects the result.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest
import yaml

WORKFLOW_PATH = Path(__file__).parent.parent / ".github" / "workflows" / "dependabot-automerge.yml"
NODE = shutil.which("node")

HARNESS = """\
const fs = require('fs');
const script = fs.readFileSync(process.env.SCRIPT_FILE, 'utf8');
const labels = JSON.parse(fs.readFileSync(process.env.LABELS_FILE, 'utf8'));
const outputs = {};
const infos = [];
const core = {
  setOutput: (k, v) => { outputs[k] = v; },
  info: (m) => { infos.push(m); },
};
const context = { payload: { pull_request: { labels: labels.map(name => ({ name })) } } };
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
const fn = new AsyncFunction('core', 'context', 'require', script);
fn(core, context, require).then(
  () => { process.stdout.write(JSON.stringify({ outputs, infos })); },
  (err) => { process.stderr.write(String(err)); process.exit(1); },
);
"""

CONFIG = {
    "sensitive_dependencies": ["secretlib*", "*vault*"],
    "allowed_update_types": [
        "version-update:semver-patch",
        "version-update:semver-minor",
    ],
    "blocking_labels": ["hold-it"],
}


def _step(job: str, step_id: str | None = None, name: str | None = None) -> dict[str, Any]:
    data = yaml.safe_load(WORKFLOW_PATH.read_text(encoding="utf-8"))
    steps: list[dict[str, Any]] = data["jobs"][job]["steps"]
    for step in steps:
        if (step_id and step.get("id") == step_id) or (name and step.get("name") == name):
            return step
    raise AssertionError(f"step not found: {step_id or name}")


def _decide(
    tmp_path: Path,
    update_type: str,
    deps: str = "somelib",
    labels: list[str] | None = None,
    config: dict[str, Any] | None = None,
) -> dict[str, str]:
    script = _step("evaluate", step_id="decide")["with"]["script"]
    (tmp_path / ".github").mkdir(exist_ok=True)
    (tmp_path / ".github" / "automerge-config.json").write_text(
        json.dumps(CONFIG if config is None else config), encoding="utf-8"
    )
    script_file = tmp_path / "decide.js"
    script_file.write_text(script, encoding="utf-8")
    harness = tmp_path / "harness.js"
    harness.write_text(HARNESS, encoding="utf-8")
    labels_file = tmp_path / "labels.json"
    labels_file.write_text(json.dumps(labels or []), encoding="utf-8")
    env = {
        **os.environ,
        "UPDATE_TYPE": update_type,
        "DEPENDENCY_NAMES": deps,
        "SCRIPT_FILE": str(script_file),
        "LABELS_FILE": str(labels_file),
    }
    assert NODE is not None
    result = subprocess.run(
        [NODE, str(harness)],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    outputs: dict[str, str] = json.loads(result.stdout)["outputs"]
    return outputs


@pytest.mark.skipif(NODE is None, reason="node is required to run the inline github-script")
class TestDecideEligibility:
    """Run the real ``Decide eligibility`` script against an invented config."""

    def test_empty_update_type_is_not_eligible(self, tmp_path: Path) -> None:
        out = _decide(tmp_path, "")
        assert out["qualifies"] == "false"
        assert "unknown" in out["reason"]

    def test_patch_is_eligible(self, tmp_path: Path) -> None:
        assert _decide(tmp_path, "version-update:semver-patch")["qualifies"] == "true"

    def test_minor_is_eligible(self, tmp_path: Path) -> None:
        assert _decide(tmp_path, "version-update:semver-minor")["qualifies"] == "true"

    def test_major_is_not_eligible(self, tmp_path: Path) -> None:
        out = _decide(tmp_path, "version-update:semver-major")
        assert out["qualifies"] == "false"
        assert out["reason"] == "major version bump"

    def test_unlisted_type_is_not_eligible(self, tmp_path: Path) -> None:
        out = _decide(tmp_path, "version-update:semver-unknown")
        assert out["qualifies"] == "false"
        assert "allowlist" in out["reason"]

    def test_sensitive_dependency_is_not_eligible(self, tmp_path: Path) -> None:
        out = _decide(tmp_path, "version-update:semver-patch", deps="somelib,my-vault-client")
        assert out["qualifies"] == "false"
        assert "sensitive dependency" in out["reason"]

    def test_blocking_label_is_not_eligible(self, tmp_path: Path) -> None:
        out = _decide(tmp_path, "version-update:semver-patch", labels=["hold-it"])
        assert out["qualifies"] == "false"
        assert "hold-it" in out["reason"]

    def test_empty_update_type_with_empty_allowlist_is_not_eligible(self, tmp_path: Path) -> None:
        config = {**CONFIG, "allowed_update_types": []}
        out = _decide(tmp_path, "", config=config)
        assert out["qualifies"] == "false"

    def test_known_type_with_empty_allowlist_is_eligible(self, tmp_path: Path) -> None:
        config = {**CONFIG, "allowed_update_types": []}
        out = _decide(tmp_path, "version-update:semver-patch", config=config)
        assert out["qualifies"] == "true"


class TestStickyCommentText:
    """The success comment without an App token explains the Merge Gate."""

    def test_success_without_app_token_mentions_github_token(self) -> None:
        script: str = _step("enable-automerge", name="Post sticky status comment")["with"]["script"]
        start = script.index("if (succeeded) {")
        end = script.index("} else if (!appTokenConfigured)")
        branch = script[start:end]
        assert "Auto-merge enabled" in branch
        assert "!appTokenConfigured" in branch
        assert "GITHUB_TOKEN" in branch
        assert "remove and re-add" in branch

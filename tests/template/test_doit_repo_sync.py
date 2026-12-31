"""Tests for the settings check and the settings sync in tools/doit/repo_sync.py (#1487)."""

import io
import json
import subprocess
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock

import pytest
from rich.console import Console

from tools.doit import discover_tasks
from tools.doit.repo_settings_file import RepoSettings
from tools.doit.repo_sync import (
    DIFFERENT,
    SAME,
    UNKNOWN,
    check_repo_settings,
    compare,
    sync_repo_settings,
)


def _states(findings: list[Any]) -> dict[str, str]:
    return {f.path: f.state for f in findings}


class TestCompare:
    def test_equal_different_and_absent(self) -> None:
        found = _states(compare({"a": 1, "b": 2, "c": 3}, {"a": 1, "b": 9}, "x"))
        assert found == {"x.a": SAME, "x.b": DIFFERENT, "x.c": UNKNOWN}

    def test_extra_live_key_is_ignored(self) -> None:
        assert _states(compare({"a": 1}, {"a": 1, "z": 5}, "")) == {"a": SAME}

    def test_list_order_is_ignored(self) -> None:
        assert _states(compare({"l": ["a", "b"]}, {"l": ["b", "a"]}, "")) == {"l": SAME}

    def test_list_of_tables_matches_distinct_items(self) -> None:
        wanted = [{"context": "a"}, {"context": "b"}]
        live = [{"context": "b", "extra": 1}, {"context": "a"}]
        assert all(f.state == SAME for f in compare(wanted, live, "c"))

    @pytest.mark.parametrize("wanted", [[], [{"actor_id": 5}]], ids=["none-wanted", "one-wanted"])
    def test_extra_live_table_in_a_list_is_a_difference(self, wanted: list[dict[str, int]]) -> None:
        live = [{"actor_id": 5}, {"actor_id": 7}]
        found = compare({"bypass_actors": wanted}, {"bypass_actors": live}, "")
        extra = [f.live for f in found if f.state == "different"]
        assert extra == [item for item in live if item not in wanted]

    def test_extra_live_rule_is_a_difference(self) -> None:
        found = compare([{"type": "a"}], [{"type": "a"}, {"type": "b"}], "rules")
        assert DIFFERENT in {f.state for f in found}

    def test_missing_live_rule_is_a_difference(self) -> None:
        found = compare([{"type": "a"}, {"type": "b"}], [{"type": "a"}], "rules")
        assert DIFFERENT in {f.state for f in found}

    def test_rule_parameters_are_compared(self) -> None:
        wanted = [{"type": "a", "parameters": {"n": 1}}]
        live = [{"type": "a", "parameters": {"n": 2}}]
        assert DIFFERENT in {f.state for f in compare(wanted, live, "rules")}


REPO_REPLY: dict[str, Any] = {
    "has_issues": True,
    "has_wiki": False,
    "allow_forking": False,
    "owner": {"type": "User"},
    "security_and_analysis": {"secret_scanning": {"status": "enabled"}},
}

SETTINGS = RepoSettings(
    repository={"has_issues": True, "has_wiki": False, "allow_forking": True},
    security={"secret_scanning": "enabled"},
    code_scanning={"default_setup": "not-configured"},
    pages={"branch": "gh-pages", "path": "/"},
    actions={"fork_pr_approval": "all_external_contributors"},
    rulesets=(
        {
            "name": "main",
            "target": "branch",
            "enforcement": "active",
            "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
            "rules": [{"type": "deletion"}],
        },
    ),
)

RULESET_LIVE: dict[str, Any] = {
    "id": 1,
    "name": "main",
    "target": "branch",
    "enforcement": "active",
    "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
    "rules": [{"type": "deletion"}],
}


FORK_APPROVAL = "repos/{owner}/{repo}/actions/permissions/fork-pr-contributor-approval"


def _reply(payload: object) -> dict[str, Any]:
    return {"stdout": json.dumps(payload)}


def _refused(code: int) -> subprocess.CalledProcessError:
    return subprocess.CalledProcessError(1, ["gh"], stderr=f"gh: x (HTTP {code})")


def _wire(mock: MagicMock, overrides: dict[tuple[str, ...], Any] | None = None) -> None:
    routes: dict[tuple[str, ...], Any] = {
        ("gh", "api", "repos/{owner}/{repo}"): _reply(REPO_REPLY),
        ("gh", "api", "repos/{owner}/{repo}/code-scanning/default-setup"): _reply(
            {"state": "not-configured"}
        ),
        ("gh", "api", "repos/{owner}/{repo}/pages"): _reply(
            {"source": {"branch": "gh-pages", "path": "/"}}
        ),
        ("gh", "api", "repos/{owner}/{repo}/rulesets?includes_parents=false"): _reply(
            [{"id": 1, "name": "main", "target": "branch"}]
        ),
        ("gh", "api", "repos/{owner}/{repo}/rulesets/1"): _reply(RULESET_LIVE),
        ("gh", "api", FORK_APPROVAL): _reply({"approval_policy": "all_external_contributors"}),
    }
    routes.update(overrides or {})
    mock.register(routes)


def _run(tmp_path: Path, settings: RepoSettings = SETTINGS) -> tuple[int, str]:
    buf = io.StringIO()
    code = check_repo_settings(settings, root=tmp_path, console=Console(file=buf, width=200))
    return code, buf.getvalue()


@pytest.fixture(autouse=True)
def _no_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DOIT_GH_RETRIES", "0")


class TestCheck:
    def test_only_unknown_exits_zero(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(mock_subprocess)
        code, out = _run(tmp_path)
        assert code == 0
        # allow_forking is skipped for a user-owned repository, so nothing is unknown here.
        assert "0 different" in out

    def test_difference_exits_one(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(
            mock_subprocess,
            {("gh", "api", "repos/{owner}/{repo}"): _reply({**REPO_REPLY, "has_issues": False})},
        )
        code, out = _run(tmp_path)
        assert code == 1
        assert "repository.has_issues" in out

    def test_allow_forking_compared_for_organization(
        self, mock_subprocess: MagicMock, tmp_path: Path
    ) -> None:
        org = {**REPO_REPLY, "owner": {"type": "Organization"}}
        _wire(mock_subprocess, {("gh", "api", "repos/{owner}/{repo}"): _reply(org)})
        code, out = _run(tmp_path)
        assert code == 1
        assert "repository.allow_forking" in out

    @pytest.mark.parametrize("status", [403, 404])
    def test_refused_side_endpoints_are_unknown(
        self, mock_subprocess: MagicMock, tmp_path: Path, status: int
    ) -> None:
        base = "repos/{owner}/{repo}"
        _wire(
            mock_subprocess,
            {
                ("gh", "api", f"{base}/code-scanning/default-setup"): _refused(status),
                ("gh", "api", f"{base}/pages"): _refused(status),
                ("gh", "api", f"{base}/rulesets?includes_parents=false"): _refused(status),
                ("gh", "api", FORK_APPROVAL): _refused(status),
            },
        )
        code, out = _run(tmp_path)
        assert code == 0
        assert "4 unknown" in out

    @pytest.mark.parametrize(
        ("reply", "wanted", "code", "needle"),
        [
            ({"stdout": ""}, "enabled", 0, ""),
            (_refused(404), "disabled", 0, ""),
            ({"stdout": ""}, "disabled", 1, "security.vulnerability_alerts"),
            (_refused(404), "enabled", 1, "security.vulnerability_alerts"),
            (_refused(403), "enabled", 0, "1 unknown"),
        ],
    )
    def test_vulnerability_alerts_204_is_enabled_404_is_disabled(
        self,
        mock_subprocess: MagicMock,
        tmp_path: Path,
        reply: object,
        wanted: str,
        code: int,
        needle: str,
    ) -> None:
        _wire(mock_subprocess, {("gh", "api", f"{R}/vulnerability-alerts"): reply})
        settings = RepoSettings(security={"vulnerability_alerts": wanted})
        exit_code, out = _run(tmp_path, settings)
        assert exit_code == code
        assert needle in out

    def test_server_error_exits_one(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(
            mock_subprocess,
            {
                ("gh", "api", "repos/{owner}/{repo}/pages"): subprocess.CalledProcessError(
                    1, ["gh"], stderr="HTTP 500"
                )
            },
        )
        code, out = _run(tmp_path)
        assert code == 1
        assert "pages" in out

    def test_main_get_failure_exits_one(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(mock_subprocess, {("gh", "api", "repos/{owner}/{repo}"): _refused(404)})
        code, _ = _run(tmp_path)
        assert code == 1

    def test_no_ruleset_on_github_is_a_difference(
        self, mock_subprocess: MagicMock, tmp_path: Path
    ) -> None:
        _wire(
            mock_subprocess,
            {("gh", "api", "repos/{owner}/{repo}/rulesets?includes_parents=false"): _reply([])},
        )
        code, _ = _run(tmp_path)
        assert code == 1

    def test_ruleset_found_by_condition_under_another_name(
        self, mock_subprocess: MagicMock, tmp_path: Path
    ) -> None:
        _wire(
            mock_subprocess,
            {
                ("gh", "api", "repos/{owner}/{repo}/rulesets?includes_parents=false"): _reply(
                    [{"id": 1, "name": "other", "target": "branch"}]
                ),
            },
        )
        code, _ = _run(tmp_path)
        assert code == 0

    def test_never_writes(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(mock_subprocess)
        _run(tmp_path)
        for call in mock_subprocess.call_args_list:
            cmd = call.args[0]
            assert "--method" not in cmd
            assert cmd[:3] != ["gh", "label", "create"]
            assert cmd[:3] != ["gh", "label", "edit"]
            assert cmd[:3] != ["gh", "label", "delete"]

    def test_labels_compared_and_extras_listed(
        self, mock_subprocess: MagicMock, tmp_path: Path
    ) -> None:
        (tmp_path / ".github").mkdir()
        (tmp_path / ".github" / "labels.yml").write_text(
            "- name: bug\n  color: ff0000\n  description: broken\n- name: new\n", encoding="utf-8"
        )
        _wire(
            mock_subprocess,
            {
                ("gh", "label", "list"): _reply(
                    [
                        {"name": "bug", "color": "00ff00", "description": "broken"},
                        {"name": "only-live", "color": "000000", "description": ""},
                    ]
                )
            },
        )
        code, out = _run(tmp_path)
        assert code == 1
        assert "labels[bug].color" in out
        assert "labels[new]" in out
        assert "only-live" in out


class TestCheckForkPrApproval:
    SETTINGS_ONLY = RepoSettings(actions={"fork_pr_approval": "all_external_contributors"})

    @pytest.mark.parametrize(
        ("live", "code"),
        [("all_external_contributors", 0), ("first_time_contributors", 1)],
    )
    def test_same_and_different(
        self, mock_subprocess: MagicMock, tmp_path: Path, live: str, code: int
    ) -> None:
        _wire(mock_subprocess, {("gh", "api", FORK_APPROVAL): _reply({"approval_policy": live})})
        result, out = _run(tmp_path, self.SETTINGS_ONLY)
        assert result == code
        assert ("different: actions.fork_pr_approval" in out) is bool(code)

    @pytest.mark.parametrize(
        "reply", [_refused(403), _refused(404), _reply({})], ids=["403", "404", "no-key"]
    )
    def test_unreadable_is_unknown(
        self, mock_subprocess: MagicMock, tmp_path: Path, reply: object
    ) -> None:
        _wire(mock_subprocess, {("gh", "api", FORK_APPROVAL): reply})
        code, out = _run(tmp_path, self.SETTINGS_ONLY)
        assert code == 0
        assert "1 unknown" in out
        assert "unknown: actions.fork_pr_approval" in out

    def test_server_error_exits_one(self, mock_subprocess: MagicMock, tmp_path: Path) -> None:
        _wire(mock_subprocess, {("gh", "api", FORK_APPROVAL): _refused(500)})
        code, out = _run(tmp_path, self.SETTINGS_ONLY)
        assert code == 1
        assert "fork-pr-contributor-approval failed" in out

    def test_not_requested_without_the_table(
        self, mock_subprocess: MagicMock, tmp_path: Path
    ) -> None:
        _wire(mock_subprocess)
        _run(tmp_path, RepoSettings())
        assert all(FORK_APPROVAL not in call.args[0] for call in mock_subprocess.call_args_list)


def test_task_is_discovered_and_read_only() -> None:
    task = discover_tasks()["task_repo_settings_check"]()
    assert task["verbosity"] == 2
    assert [p["name"] for p in task["params"]] == ["file"]


# ---------------------------------------------------------------------------
# The write side: sync_repo_settings
# ---------------------------------------------------------------------------

R = "repos/{owner}/{repo}"
ORG_REPLY: dict[str, Any] = {**REPO_REPLY, "owner": {"type": "Organization"}}
SYNC_SETTINGS = RepoSettings(
    repository={"has_issues": True, "has_wiki": False, "allow_forking": True},
    security={
        "secret_scanning": "enabled",
        "secret_scanning_push_protection": "enabled",
        "dependabot_security_updates": "disabled",
    },
    code_scanning={"default_setup": "not-configured"},
    pages={"branch": "gh-pages", "path": "/"},
    actions={"fork_pr_approval": "all_external_contributors"},
    rulesets=(
        {
            "name": "main",
            "target": "branch",
            "enforcement": "active",
            "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
            "rules": [{"type": "deletion"}],
        },
    ),
)
Write = tuple[str, str, Any]


def _wire_sync(mock: MagicMock, overrides: dict[tuple[str, ...], Any] | None = None) -> None:
    """Reads reply as for a user-owned repository with CodeQL configured and no Pages site."""
    routes: dict[tuple[str, ...], Any] = {
        ("gh", "api", R): _reply(REPO_REPLY),
        ("gh", "api", f"{R}/code-scanning/default-setup"): _reply({"state": "configured"}),
        ("gh", "api", f"{R}/pages"): {"returncode": 1, "stderr": "gh: Not Found (HTTP 404)"},
        ("gh", "api", f"{R}/branches/gh-pages"): _reply({"name": "gh-pages"}),
        ("gh", "api", f"{R}/rulesets?includes_parents=false"): _reply([]),
        ("gh", "api", "--method"): {"returncode": 0},
    }
    # The first matching prefix wins, so an override goes before the general routes.
    first = overrides or {}
    mock.register({**first, **{k: v for k, v in routes.items() if k not in first}})


def _writes(mock: MagicMock) -> list[Write]:
    """Every write call: (method, endpoint, parsed body or None), in order."""
    found: list[Write] = []
    for call in mock.call_args_list:
        cmd = call.args[0]
        if "--method" in cmd:
            at = cmd.index("--method")
            raw = call.kwargs.get("input")
            found.append((cmd[at + 1], cmd[at + 2], json.loads(raw) if raw else None))
    return found


def _sync(settings: RepoSettings = SYNC_SETTINGS, *, dry_run: bool = False) -> tuple[int, str]:
    buf = io.StringIO()
    code = sync_repo_settings(settings, dry_run=dry_run, console=Console(file=buf, width=300))
    return code, buf.getvalue()


class TestSyncOrderAndBodies:
    def test_sends_every_step_in_order_with_rulesets_last(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        code, _ = _sync()
        assert code == 0
        writes = _writes(mock_subprocess)
        assert [(m, e) for m, e, _ in writes] == [
            ("PATCH", R),
            ("PATCH", R),
            ("DELETE", f"{R}/automated-security-fixes"),
            ("PATCH", f"{R}/code-scanning/default-setup"),
            ("POST", f"{R}/pages"),
            ("PUT", FORK_APPROVAL),
            ("POST", f"{R}/rulesets"),
        ]
        assert writes[0][2] == {"has_issues": True, "has_wiki": False}
        assert writes[1][2] == {
            "security_and_analysis": {
                "secret_scanning": {"status": "enabled"},
                "secret_scanning_push_protection": {"status": "enabled"},
            }
        }
        assert writes[3][2] == {"state": "not-configured"}
        assert writes[4][2] == {"source": {"branch": "gh-pages", "path": "/"}}
        assert writes[5][2] == {"approval_policy": "all_external_contributors"}

    def test_dependabot_enabled_sends_put(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        settings = RepoSettings(security={"dependabot_security_updates": "enabled"})
        assert _sync(settings)[0] == 0
        assert _writes(mock_subprocess) == [("PUT", f"{R}/automated-security-fixes", None)]

    @pytest.mark.parametrize(("value", "method"), [("enabled", "PUT"), ("disabled", "DELETE")])
    def test_vulnerability_alerts_sent_before_dependabot_security_updates(
        self, mock_subprocess: MagicMock, value: str, method: str
    ) -> None:
        _wire_sync(mock_subprocess)
        settings = RepoSettings(
            security={"dependabot_security_updates": "enabled", "vulnerability_alerts": value}
        )
        assert _sync(settings)[0] == 0
        assert _writes(mock_subprocess) == [
            (method, f"{R}/vulnerability-alerts", None),
            ("PUT", f"{R}/automated-security-fixes", None),
        ]

    def test_vulnerability_alerts_dry_run_prints_and_sends_nothing(
        self, mock_subprocess: MagicMock
    ) -> None:
        _wire_sync(mock_subprocess)
        settings = RepoSettings(security={"vulnerability_alerts": "enabled"})
        code, out = _sync(settings, dry_run=True)
        assert code == 0
        assert _writes(mock_subprocess) == []
        assert f"would send: PUT {R}/vulnerability-alerts" in out

    def test_no_repository_level_body_names_a_never_managed_key(
        self, mock_subprocess: MagicMock
    ) -> None:
        _wire_sync(mock_subprocess)
        _sync()
        for method, endpoint, body in _writes(mock_subprocess):
            if endpoint == R and method == "PATCH":
                assert body is not None
                assert not {"visibility", "private", "name", "description", "homepage"} & set(body)

    def test_allow_forking_only_for_an_organization(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess, {("gh", "api", R): _reply(ORG_REPLY)})
        _sync()
        assert _writes(mock_subprocess)[0][2] == {
            "has_issues": True,
            "has_wiki": False,
            "allow_forking": True,
        }

    def test_reads_only_the_target_repository(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        _sync()
        for call in mock_subprocess.call_args_list:
            assert all("endavis" not in part for part in call.args[0])
            assert any(part.startswith(R) for part in call.args[0])


class TestSyncDryRun:
    def test_makes_no_write_call_and_prints_each_request(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        code, out = _sync(dry_run=True)
        assert code == 0
        assert _writes(mock_subprocess) == []
        assert out.count("would send:") == 7

    def test_printed_requests_equal_the_real_requests(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        _, dry_out = _sync(dry_run=True)
        printed = [
            line.removeprefix("would send: ")
            for line in dry_out.splitlines()
            if line.startswith("would send: ")
        ]
        mock_subprocess.reset_mock()
        _sync()
        real = [
            f"{m} {e}" + (f" {json.dumps(b)}" if b is not None else "")
            for m, e, b in _writes(mock_subprocess)
        ]
        assert printed == real


class TestSyncRulesets:
    LIVE_OTHER: ClassVar[dict[str, Any]] = {**RULESET_LIVE, "name": "protect-main"}

    def _only_rulesets(self) -> RepoSettings:
        return RepoSettings(rulesets=SYNC_SETTINGS.rulesets)

    def test_updates_by_name(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(
            mock_subprocess,
            {
                ("gh", "api", f"{R}/rulesets?includes_parents=false"): _reply(
                    [{"id": 1, "name": "main", "target": "branch"}]
                ),
                ("gh", "api", f"{R}/rulesets/1"): _reply(RULESET_LIVE),
            },
        )
        assert _sync(self._only_rulesets())[0] == 0
        method, endpoint, body = _writes(mock_subprocess)[0]
        assert (method, endpoint, body["name"]) == ("PUT", f"{R}/rulesets/1", "main")

    def test_updates_by_condition_and_keeps_the_live_name(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(
            mock_subprocess,
            {
                ("gh", "api", f"{R}/rulesets?includes_parents=false"): _reply(
                    [{"id": 7, "name": "protect-main", "target": "branch"}]
                ),
                ("gh", "api", f"{R}/rulesets/7"): _reply({**self.LIVE_OTHER, "id": 7}),
            },
        )
        assert _sync(self._only_rulesets())[0] == 0
        method, endpoint, body = _writes(mock_subprocess)[0]
        assert (method, endpoint, body["name"]) == ("PUT", f"{R}/rulesets/7", "protect-main")

    def test_creates_when_none_matches(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        assert _sync(self._only_rulesets())[0] == 0
        method, endpoint, body = _writes(mock_subprocess)[0]
        assert (method, endpoint, body["name"]) == ("POST", f"{R}/rulesets", "main")

    def test_a_failed_listing_fails_the_run(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(
            mock_subprocess,
            {
                ("gh", "api", f"{R}/rulesets?includes_parents=false"): {
                    "returncode": 1,
                    "stderr": "HTTP 403",
                }
            },
        )
        assert _sync(self._only_rulesets())[0] == 1


class TestSyncSideEffects:
    def test_codeql_not_configured_sends_no_patch(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(
            mock_subprocess,
            {
                ("gh", "api", f"{R}/code-scanning/default-setup"): _reply(
                    {"state": "not-configured"}
                )
            },
        )
        assert _sync()[0] == 0
        assert f"{R}/code-scanning/default-setup" not in [e for _, e, _ in _writes(mock_subprocess)]

    def test_codeql_403_warns_with_the_causes_and_does_not_fail(
        self, mock_subprocess: MagicMock
    ) -> None:
        _wire_sync(
            mock_subprocess,
            {
                ("gh", "api", f"{R}/code-scanning/default-setup"): {
                    "returncode": 1,
                    "stderr": "HTTP 403",
                }
            },
        )
        code, out = _sync()
        assert code == 0
        assert "GitHub Advanced Security is not enabled" in out

    def test_existing_pages_site_is_left_alone(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(
            mock_subprocess,
            {("gh", "api", f"{R}/pages"): _reply({"source": {"branch": "other", "path": "/docs"}})},
        )
        assert _sync()[0] == 0
        assert f"{R}/pages" not in [e for _, e, _ in _writes(mock_subprocess)]

    def test_pages_refused_by_the_plan_warns_and_does_not_fail(
        self, mock_subprocess: MagicMock
    ) -> None:
        _wire_sync(
            mock_subprocess,
            {
                ("gh", "api", "--method", "POST", f"{R}/pages"): {
                    "returncode": 1,
                    "stderr": "gh: plan does not support Pages (HTTP 422)",
                }
            },
        )
        code, out = _sync()
        assert code == 0
        assert "HTTP 422" in out

    def test_failed_branch_lookup_is_not_read_as_a_missing_branch(
        self, mock_subprocess: MagicMock
    ) -> None:
        failed = {"returncode": 1, "stderr": "gh: Server Error (HTTP 500)"}
        _wire_sync(mock_subprocess, {("gh", "api", f"{R}/branches/gh-pages"): failed})
        code, out = _sync()
        assert code == 1
        assert "HTTP 500" in out
        assert f"{R}/pages" not in [e for _, e, _ in _writes(mock_subprocess)]

    def test_missing_pages_branch_warns_and_does_not_fail(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(
            mock_subprocess,
            {("gh", "api", f"{R}/branches/gh-pages"): {"returncode": 1, "stderr": "HTTP 404"}},
        )
        code, out = _sync()
        assert code == 0
        assert "does not exist yet" in out
        assert f"{R}/pages" not in [e for _, e, _ in _writes(mock_subprocess)]

    def test_security_422_warns_and_does_not_fail(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        calls: list[int] = []

        def patch_route(cmd: list[str]) -> MagicMock:
            calls.append(1)
            # The first PATCH is the repository, the second the security settings.
            failing = len(calls) == 2
            return MagicMock(returncode=1 if failing else 0, stdout="", stderr="HTTP 422")

        mock_subprocess.register({("gh", "api", "--method"): patch_route})
        code, out = _sync()
        assert code == 0
        assert "not available for this repository" in out

    def test_failed_repository_patch_exits_one_after_later_steps_ran(
        self, mock_subprocess: MagicMock
    ) -> None:
        _wire_sync(
            mock_subprocess,
            {("gh", "api", "--method"): {"returncode": 1, "stderr": "HTTP 500"}},
        )
        code, out = _sync()
        assert code == 1
        assert "PATCH repository settings failed" in out
        endpoints = [e for _, e, _ in _writes(mock_subprocess)]
        assert f"{R}/rulesets" in endpoints
        assert f"{R}/pages" in endpoints

    def test_a_key_left_out_sends_nothing(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        assert _sync(RepoSettings())[0] == 0
        assert _writes(mock_subprocess) == []


class TestSyncForkPrApproval:
    SETTINGS_ONLY = RepoSettings(actions={"fork_pr_approval": "first_time_contributors"})
    PUT: ClassVar[Write] = (
        "PUT",
        FORK_APPROVAL,
        {"approval_policy": "first_time_contributors"},
    )

    def test_sends_one_put(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        assert _sync(self.SETTINGS_ONLY)[0] == 0
        assert _writes(mock_subprocess) == [self.PUT]

    def test_dry_run_prints_and_sends_nothing(self, mock_subprocess: MagicMock) -> None:
        _wire_sync(mock_subprocess)
        code, out = _sync(self.SETTINGS_ONLY, dry_run=True)
        assert code == 0
        assert _writes(mock_subprocess) == []
        method, endpoint, body = self.PUT
        assert f"would send: {method} {endpoint} {json.dumps(body)}" in out

    @pytest.mark.parametrize("status", [403, 404, 422])
    def test_refusal_warns_and_does_not_fail(self, mock_subprocess: MagicMock, status: int) -> None:
        _wire_sync(
            mock_subprocess,
            {("gh", "api", "--method"): {"returncode": 1, "stderr": f"HTTP {status}"}},
        )
        code, out = _sync(self.SETTINGS_ONLY)
        assert code == 0
        assert "fork pull request approval: not available for this repository" in out

    def test_server_error_exits_one_and_rulesets_are_still_sent(
        self, mock_subprocess: MagicMock
    ) -> None:
        _wire_sync(
            mock_subprocess,
            {
                ("gh", "api", "--method", "PUT", FORK_APPROVAL): {
                    "returncode": 1,
                    "stderr": "HTTP 500",
                }
            },
        )
        code, out = _sync()
        assert code == 1
        assert "PUT fork pull request approval failed" in out
        assert ("POST", f"{R}/rulesets") in [(m, e) for m, e, _ in _writes(mock_subprocess)]


def test_sync_task_is_discovered() -> None:
    task = discover_tasks()["task_repo_settings_sync"]()
    assert task["verbosity"] == 2
    assert [p["name"] for p in task["params"]] == ["dry_run", "file"]


def test_send_is_the_only_writer() -> None:
    """Only ``_send`` builds a ``--method`` command."""
    import ast

    from tools.doit import repo_sync

    tree = ast.parse(Path(repo_sync.__file__).read_text(encoding="utf-8"))
    owners = {
        func.name
        for func in ast.walk(tree)
        if isinstance(func, ast.FunctionDef)
        for node in ast.walk(func)
        if isinstance(node, ast.Constant) and node.value == "--method"
    }
    assert owners == {"_send"}

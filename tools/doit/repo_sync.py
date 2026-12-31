"""Compare the repository's live settings with ``.github/repo-settings.toml`` (#1487).

The read side (``check_repo_settings``) makes only ``GET`` calls. The write side
(``sync_repo_settings``) sends through ``_send``, the one function that writes. A value
the file names is ``same``, ``different`` or ``unknown``. ``unknown`` means GitHub did
not return it: the key is absent from a reply, or a side endpoint answered HTTP 403 or
404. Unknown is not a difference. Only a key the file names is compared; extra live keys
are ignored.

Nothing here imports a ``task_*`` name: ``discover_tasks()`` collects those as tasks.
"""

import json
import subprocess  # nosec B404  # subprocess is required for doit tasks
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import quote

from doit.tools import title_with_actions
from rich.console import Console
from rich.panel import Panel

from tools.doit.base import verbatim
from tools.doit.github import (
    DEFAULT_LABELS_FILE,
    _fetch_actions_policies,
    _fetch_actions_policy,
    _fetch_github_labels,
    _load_labels_file,
    _policy_matches,
    _run_gh_with_retry,
    desired_actions_policy,
)
from tools.doit.repo_settings_file import (
    DEFAULT_SETTINGS_FILE,
    SECURITY_KEYS,
    RepoSettings,
    load_repo_settings,
)

_REPO = "repos/{owner}/{repo}"
_FORK_PR_APPROVAL = f"{_REPO}/actions/permissions/fork-pr-contributor-approval"
SAME = "same"
DIFFERENT = "different"
UNKNOWN = "unknown"

JsonValue = Any  # a JSON value from GitHub; an alias, so ANN401 does not flag it


class GhError(Exception):
    """A GitHub call failed in a way that is neither a value nor an unknown."""


@dataclass(frozen=True)
class Finding:
    """One compared value: where it is, its state, and the two values."""

    path: str
    state: str
    wanted: Any = None
    live: Any = None


def _refused(stderr: str) -> bool:
    return "HTTP 403" in stderr or "HTTP 404" in stderr


def _get(endpoint: str, *, required: bool = False) -> JsonValue:
    """``GET`` *endpoint* and return its JSON, or ``None`` for an HTTP 403 or 404.

    Raises:
        GhError: Any other failure, or a 403 or 404 when *required* is set.
    """
    result = _run_gh_with_retry(["gh", "api", endpoint], check=False)
    if result.returncode == 0:
        try:
            return json.loads(result.stdout or "null")
        except json.JSONDecodeError as exc:
            raise GhError(f"GET {endpoint}: the reply is not JSON: {exc}") from exc
    stderr = (result.stderr or "").strip()
    if _refused(stderr) and not required:
        return None
    raise GhError(f"GET {endpoint} failed: {stderr}")


def _scalar_list(items: list[Any]) -> bool:
    return all(not isinstance(i, (dict, list)) for i in items)


def _compare_rules(wanted: list[Any], live: list[Any], path: str) -> list[Finding]:
    """Compare rule lists by ``type``: a missing or additional type is a difference."""
    findings: list[Finding] = []
    live_by_type = {r.get("type"): r for r in live if isinstance(r, dict)}
    wanted_types = [r.get("type") for r in wanted if isinstance(r, dict)]
    for rule in wanted:
        rtype = rule.get("type") if isinstance(rule, dict) else None
        sub = f"{path}[{rtype}]"
        if rtype not in live_by_type:
            findings.append(Finding(sub, DIFFERENT, rtype, None))
        else:
            findings.extend(compare(rule, live_by_type[rtype], sub))
    for rtype in live_by_type:
        if rtype not in wanted_types:
            findings.append(Finding(f"{path}[{rtype}]", DIFFERENT, None, rtype))
    return findings


def compare(wanted: object, live: object, path: str) -> list[Finding]:
    """Compare *wanted* with *live* and return one finding per value.

    Only keys in *wanted* count. An absent live key is ``unknown``. Lists match
    regardless of order, each wanted item to one distinct live item. A live item that is
    left over is a difference: an additional bypass actor changes what a ruleset allows.
    """
    if isinstance(wanted, dict):
        if not isinstance(live, dict):
            return [Finding(path, UNKNOWN if live is None else DIFFERENT, wanted, live)]
        findings: list[Finding] = []
        for key, value in wanted.items():
            sub = f"{path}.{key}" if path else key
            if key not in live or (live[key] is None and value is not None):
                findings.append(Finding(sub, UNKNOWN, value, None))
            else:
                findings.extend(compare(value, live[key], sub))
        return findings
    if isinstance(wanted, list):
        if not isinstance(live, list):
            return [Finding(path, UNKNOWN if live is None else DIFFERENT, wanted, live)]
        if wanted and all(isinstance(i, dict) and "type" in i for i in wanted):
            return _compare_rules(wanted, live, path)
        if _scalar_list(wanted) and _scalar_list(live):
            state = SAME if sorted(map(str, wanted)) == sorted(map(str, live)) else DIFFERENT
            return [Finding(path, state, wanted, live)]
        remaining = list(live)
        findings = []
        for index, item in enumerate(wanted):
            for candidate in remaining:
                if all(f.state != DIFFERENT for f in compare(item, candidate, path)):
                    remaining.remove(candidate)
                    findings.append(Finding(f"{path}[{index}]", SAME, item, candidate))
                    break
            else:
                findings.append(Finding(f"{path}[{index}]", DIFFERENT, item, None))
        findings.extend(Finding(f"{path}[extra]", DIFFERENT, None, item) for item in remaining)
        return findings
    return [Finding(path, SAME if wanted == live else DIFFERENT, wanted, live)]


def _repository_findings(settings: RepoSettings, repo: dict[str, Any]) -> list[Finding]:
    wanted = dict(settings.repository)
    owner = repo.get("owner")
    if not (isinstance(owner, dict) and owner.get("type") == "Organization"):
        wanted.pop("allow_forking", None)
    return compare(wanted, repo, "repository")


def _security_findings(settings: RepoSettings, repo: dict[str, Any]) -> list[Finding]:
    raw = repo.get("security_and_analysis")
    live: dict[str, Any] = {}
    if isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, dict) and "status" in value:
                live[key] = value["status"]
    wanted = {k: v for k, v in settings.security.items() if k != "vulnerability_alerts"}
    findings = compare(wanted, live, "security")
    if "vulnerability_alerts" in settings.security:
        findings.append(_vulnerability_alerts_finding(settings.security["vulnerability_alerts"]))
    return findings


def _vulnerability_alerts_finding(wanted: str) -> Finding:
    """GET the alerts endpoint: 204 is enabled, 404 is disabled, anything else is unknown.

    Unlike the other side endpoints, a 404 here is a real value, not a refusal.
    """
    path = "security.vulnerability_alerts"
    result = _run_gh_with_retry(["gh", "api", f"{_REPO}/vulnerability-alerts"], check=False)
    if result.returncode == 0:
        live = "enabled"
    elif "HTTP 404" in (result.stderr or ""):
        live = "disabled"
    else:
        return Finding(path, UNKNOWN, wanted, None)
    return Finding(path, SAME if live == wanted else DIFFERENT, wanted, live)


def _code_scanning_findings(settings: RepoSettings) -> list[Finding]:
    if not settings.code_scanning:
        return []
    live = _get(f"{_REPO}/code-scanning/default-setup")
    if not isinstance(live, dict):
        return compare(settings.code_scanning, None, "code_scanning")
    return compare(settings.code_scanning, {"default_setup": live.get("state")}, "code_scanning")


def _pages_findings(settings: RepoSettings) -> list[Finding]:
    if not settings.pages:
        return []
    live = _get(f"{_REPO}/pages")
    source = live.get("source") if isinstance(live, dict) else None
    return compare(settings.pages, source, "pages")


def _actions_findings(settings: RepoSettings) -> list[Finding]:
    if not settings.actions:
        return []
    reply = _get(_FORK_PR_APPROVAL)
    # ``{}`` rather than ``None``, so an unknown finding names the key, not only the table.
    live = {"fork_pr_approval": reply.get("approval_policy")} if isinstance(reply, dict) else {}
    return compare(settings.actions, live, "actions")


def _covers_default_branch(ruleset: dict[str, Any]) -> bool:
    include = (ruleset.get("conditions") or {}).get("ref_name", {}).get("include", [])
    return "~DEFAULT_BRANCH" in include


def _find_live_ruleset(wanted: dict[str, Any], listed: list[Any]) -> dict[str, Any] | None:
    """Find the live ruleset by name, then by target plus ``~DEFAULT_BRANCH``."""
    entries = [r for r in listed if isinstance(r, dict) and "id" in r]
    for entry in entries:
        if entry.get("name") == wanted["name"]:
            full = _get(f"{_REPO}/rulesets/{entry['id']}")
            return full if isinstance(full, dict) else entry
    if not _covers_default_branch(wanted):
        return None
    for entry in entries:
        if entry.get("target") != wanted.get("target"):
            continue
        full = _get(f"{_REPO}/rulesets/{entry['id']}")
        if isinstance(full, dict) and _covers_default_branch(full):
            return full
    return None


def _ruleset_findings(settings: RepoSettings) -> list[Finding]:
    if not settings.rulesets:
        return []
    listed = _get(f"{_REPO}/rulesets?includes_parents=false")
    findings: list[Finding] = []
    for wanted in settings.rulesets:
        path = f"rulesets[{wanted['name']}]"
        if listed is None:
            findings.append(Finding(path, UNKNOWN, wanted["name"], None))
            continue
        live = _find_live_ruleset(wanted, listed if isinstance(listed, list) else [])
        if live is None:
            findings.append(Finding(path, DIFFERENT, wanted["name"], None))
            continue
        compared = {k: v for k, v in wanted.items() if k != "name"}
        findings.extend(compare(compared, live, path))
    return findings


def _label_findings(root: Path, console: Console) -> tuple[list[Finding], list[str]]:
    """Compare ``labels.yml`` with GitHub; also return the labels only GitHub has."""
    path = root / DEFAULT_LABELS_FILE
    if not path.is_file():
        return [], []
    wanted = _load_labels_file(path, console)
    live = _fetch_github_labels(console)
    findings: list[Finding] = []
    for label in wanted:
        name = label["name"]
        current = live.get(name)
        if current is None:
            findings.append(Finding(f"labels[{name}]", DIFFERENT, label, None))
            continue
        findings.extend(
            compare(
                {"color": label["color"], "description": label["description"]},
                {
                    "color": str(current.get("color", "")).lower(),
                    "description": current.get("description", ""),
                },
                f"labels[{name}]",
            )
        )
    known = {label["name"] for label in wanted}
    return findings, sorted(n for n in live if n not in known)


def _actions_policy_findings(root: Path) -> list[Finding]:
    desired = desired_actions_policy(root)
    if desired is None:
        return []
    path = "actions_policy"
    try:
        policies = _fetch_actions_policies()
        match = next((p for p in policies if p.get("name") == desired["name"]), None)
        if match is None:
            return [Finding(path, DIFFERENT, desired["name"], None)]
        current = _fetch_actions_policy(int(match["id"]))
    except subprocess.CalledProcessError as exc:
        stderr = (exc.stderr or "").strip()
        if _refused(stderr):
            return [Finding(path, UNKNOWN, desired["name"], None)]
        raise GhError(f"GET actions policies failed: {stderr}") from exc
    return [
        Finding(path, SAME if _policy_matches(current, desired) else DIFFERENT, desired["name"])
    ]


def check_repo_settings(settings: RepoSettings, *, root: Path, console: Console) -> int:
    """Compare *settings* with the live repository and return the exit code.

    Returns 0 when nothing is ``different`` (unknown values are counted and printed),
    1 on a difference or when a call fails. Makes no write call.
    """
    findings: list[Finding] = []
    extra_labels: list[str] = []
    try:
        repo = _get(_REPO, required=True)
        if not isinstance(repo, dict):
            raise GhError(f"GET {_REPO}: the reply is not an object")
        findings += _repository_findings(settings, repo)
        findings += _security_findings(settings, repo)
        findings += _code_scanning_findings(settings)
        findings += _pages_findings(settings)
        findings += _actions_findings(settings)
        findings += _ruleset_findings(settings)
        label_findings, extra_labels = _label_findings(root, console)
        findings += label_findings
        findings += _actions_policy_findings(root)
    except GhError as exc:
        console.print(verbatim(str(exc), "red"))
        return 1

    for finding in findings:
        if finding.state == SAME:
            continue
        color = "red" if finding.state == DIFFERENT else "yellow"
        console.print(
            verbatim(
                f"{finding.state}: {finding.path}: file {finding.wanted!r}, live {finding.live!r}",
                color,
            )
        )
    if extra_labels:
        console.print(verbatim(f"labels only on GitHub: {', '.join(extra_labels)}", "cyan"))
    counts = {s: sum(1 for f in findings if f.state == s) for s in (SAME, DIFFERENT, UNKNOWN)}
    console.print(
        verbatim(
            f"{counts[SAME]} same, {counts[DIFFERENT]} different, {counts[UNKNOWN]} unknown",
            "bold",
        )
    )
    return 1 if counts[DIFFERENT] else 0


def task_repo_settings_check() -> dict[str, Any]:
    """Compare the live repository with ``.github/repo-settings.toml``. Changes nothing.

    Exit 0 when no value differs (values GitHub does not return are counted as unknown),
    1 when a value differs, the file is missing or invalid, or a call fails.

    Examples:
        doit repo_settings_check
        doit repo_settings_check --file=custom/repo-settings.toml
    """

    def check_action(file: str = DEFAULT_SETTINGS_FILE) -> None:
        console = Console()
        console.print()
        console.print(
            Panel.fit("[bold cyan]Repository Settings Check[/bold cyan]", border_style="cyan")
        )
        console.print()
        try:
            settings = load_repo_settings(Path(file))
        except ValueError as exc:
            console.print(verbatim(str(exc), "red"))
            sys.exit(1)
        code = check_repo_settings(settings, root=Path(), console=console)
        if code:
            sys.exit(code)

    return {
        "actions": [check_action],
        "params": [
            {
                "name": "file",
                "long": "file",
                "type": str,
                "default": DEFAULT_SETTINGS_FILE,
                "help": f"Path to the settings file (default: {DEFAULT_SETTINGS_FILE})",
            },
        ],
        "title": title_with_actions,
        "verbosity": 2,
    }


def _send(
    method: str,
    endpoint: str,
    body: dict[str, Any] | None,
    *,
    dry_run: bool,
    console: Console,
) -> "subprocess.CompletedProcess[str] | None":
    """Send one write request. The only function in this module that writes.

    In a dry run it prints ``would send: <METHOD> <endpoint> <json>`` and returns
    ``None``. Otherwise it returns the finished ``gh`` process, whatever its exit code.
    ``--method`` is spelled out so ``_is_create_command`` recognizes a ``POST``.
    """
    if dry_run:
        text = f"would send: {method} {endpoint}"
        if body is not None:
            text += f" {json.dumps(body)}"
        console.print(verbatim(text, "dim"))
        return None
    cmd = ["gh", "api", "--method", method, endpoint]
    kwargs: dict[str, Any] = {"check": False}
    if body is not None:
        cmd += ["--input", "-"]
        kwargs["input"] = json.dumps(body)
    return _run_gh_with_retry(cmd, **kwargs)


def _failed(result: "subprocess.CompletedProcess[str] | None") -> bool:
    return result is not None and result.returncode != 0


def _stderr(result: "subprocess.CompletedProcess[str] | None") -> str:
    return ((result.stderr if result is not None else "") or "").strip()


def _report_failure(
    what: str, result: "subprocess.CompletedProcess[str] | None", console: Console
) -> None:
    console.print(verbatim(f"{what} failed: {_stderr(result)}", "red"))


def _is_organization(repo: object) -> bool:
    owner = repo.get("owner") if isinstance(repo, dict) else None
    return isinstance(owner, dict) and owner.get("type") == "Organization"


def _sync_repository(settings: RepoSettings, *, dry_run: bool, console: Console) -> bool:
    """Step 1: ``PATCH repos/{owner}/{repo}`` with ``[repository]``. Returns success."""
    if not settings.repository:
        return True
    body = dict(settings.repository)
    if "allow_forking" in body:
        try:
            repo = _get(_REPO, required=True)
        except GhError as exc:
            console.print(verbatim(str(exc), "red"))
            return False
        if not _is_organization(repo):
            body.pop("allow_forking")
    result = _send("PATCH", _REPO, body, dry_run=dry_run, console=console)
    if _failed(result):
        _report_failure("PATCH repository settings", result, console)
        return False
    return True


def _warn_unavailable(
    what: str, result: "subprocess.CompletedProcess[str] | None", console: Console
) -> bool:
    """Warn when *result* is a 403, 404 or 422; return True when it was one of them."""
    stderr = _stderr(result)
    if any(code in stderr for code in ("HTTP 403", "HTTP 404", "HTTP 422")):
        console.print(verbatim(f"{what}: not available for this repository ({stderr})", "yellow"))
        return True
    return False


def _sync_security(settings: RepoSettings, *, dry_run: bool, console: Console) -> bool:
    """Step 2: the secret-scanning keys, vulnerability alerts, then Dependabot security updates."""
    ok = True
    scanning = {
        key: {"status": settings.security[key]}
        for key in SECURITY_KEYS
        if key.startswith("secret_scanning") and key in settings.security
    }
    if scanning:
        result = _send(
            "PATCH", _REPO, {"security_and_analysis": scanning}, dry_run=dry_run, console=console
        )
        if _failed(result) and not _warn_unavailable("security settings", result, console):
            _report_failure("PATCH security settings", result, console)
            ok = False
    if "vulnerability_alerts" in settings.security:
        method = "PUT" if settings.security["vulnerability_alerts"] == "enabled" else "DELETE"
        result = _send(
            method, f"{_REPO}/vulnerability-alerts", None, dry_run=dry_run, console=console
        )
        if _failed(result) and not _warn_unavailable("vulnerability alerts", result, console):
            _report_failure(f"{method} vulnerability-alerts", result, console)
            ok = False
    if "dependabot_security_updates" in settings.security:
        method = (
            "PUT" if settings.security["dependabot_security_updates"] == "enabled" else "DELETE"
        )
        endpoint = f"{_REPO}/automated-security-fixes"
        result = _send(method, endpoint, None, dry_run=dry_run, console=console)
        if _failed(result) and not _warn_unavailable(
            "Dependabot security updates", result, console
        ):
            _report_failure(f"{method} automated-security-fixes", result, console)
            ok = False
    return ok


def _warn_codeql_403(action: str, console: Console) -> None:
    """Print the standard warning for a 403 from the default-setup endpoint."""
    for line, color in (
        (f"Could not {action} CodeQL default setup (HTTP 403)", "yellow"),
        ("This can mean any of:", "dim"),
        (
            "  - the token lacks the Administration permission (read for GET, write for PATCH)",
            "dim",
        ),
        ("  - GitHub Advanced Security is not enabled for this repository", "dim"),
        ("  - the repository is archived (PATCH only)", "dim"),
    ):
        console.print(verbatim(line, color))


def _sync_code_scanning(settings: RepoSettings, *, dry_run: bool, console: Console) -> bool:
    """Step 3: turn CodeQL default setup off, only when it is configured."""
    if not settings.code_scanning:
        return True
    endpoint = f"{_REPO}/code-scanning/default-setup"
    live = _run_gh_with_retry(["gh", "api", endpoint], check=False)
    if live.returncode != 0:
        if "HTTP 403" in (live.stderr or ""):
            _warn_codeql_403("check (GET)", console)
            return True
        _report_failure(f"GET {endpoint}", live, console)
        return False
    try:
        state = (json.loads(live.stdout or "null") or {}).get("state")
    except (json.JSONDecodeError, AttributeError):
        _report_failure(f"GET {endpoint}", live, console)
        return False
    if state != "configured":
        return True
    result = _send("PATCH", endpoint, {"state": "not-configured"}, dry_run=dry_run, console=console)
    if _failed(result):
        if "HTTP 403" in _stderr(result):
            _warn_codeql_403("disable (PATCH)", console)
            return True
        _report_failure("PATCH CodeQL default setup", result, console)
        return False
    return True


def _sync_pages(settings: RepoSettings, *, dry_run: bool, console: Console) -> bool:
    """Step 4: create the Pages site only when none exists and its branch does.

    An existing site is left alone.
    """
    if not settings.pages:
        return True
    live = _run_gh_with_retry(["gh", "api", f"{_REPO}/pages"], check=False)
    if live.returncode == 0:
        return True
    stderr = (live.stderr or "").strip()
    if "HTTP 404" not in stderr:
        if "HTTP 403" in stderr:
            console.print(verbatim(f"Pages: cannot read the site ({stderr}); left alone", "yellow"))
            return True
        _report_failure("GET pages", live, console)
        return False
    branch = settings.pages.get("branch")
    if branch:
        found = _run_gh_with_retry(
            ["gh", "api", f"{_REPO}/branches/{quote(str(branch))}"], check=False
        )
        if found.returncode != 0:
            if "HTTP 404" not in (found.stderr or ""):
                _report_failure(f"GET branch {branch!r}", found, console)
                return False
            console.print(
                verbatim(
                    f"Pages not enabled: the branch {branch!r} does not exist yet. "
                    "Run this again after it does.",
                    "yellow",
                )
            )
            return True
    result = _send(
        "POST", f"{_REPO}/pages", {"source": dict(settings.pages)}, dry_run=dry_run, console=console
    )
    if _failed(result) and not _warn_unavailable("Pages", result, console):
        _report_failure("POST pages", result, console)
        return False
    return True


def _sync_actions(settings: RepoSettings, *, dry_run: bool, console: Console) -> bool:
    """Step 5: ``PUT`` the approval policy for workflows from fork pull requests."""
    if "fork_pr_approval" not in settings.actions:
        return True
    body = {"approval_policy": settings.actions["fork_pr_approval"]}
    result = _send("PUT", _FORK_PR_APPROVAL, body, dry_run=dry_run, console=console)
    if _failed(result) and not _warn_unavailable("fork pull request approval", result, console):
        _report_failure("PUT fork pull request approval", result, console)
        return False
    return True


def _sync_rulesets(settings: RepoSettings, *, dry_run: bool, console: Console) -> bool:
    """Step 6: ``PUT`` the matching ruleset keeping its live name, or ``POST`` a new one."""
    if not settings.rulesets:
        return True
    try:
        listed = _get(f"{_REPO}/rulesets?includes_parents=false", required=True)
        entries = listed if isinstance(listed, list) else []
        ok = True
        for wanted in settings.rulesets:
            live = _find_live_ruleset(wanted, entries)
            body = dict(wanted)
            if live is not None:
                body["name"] = live.get("name", wanted["name"])
                result = _send(
                    "PUT", f"{_REPO}/rulesets/{live['id']}", body, dry_run=dry_run, console=console
                )
            else:
                result = _send("POST", f"{_REPO}/rulesets", body, dry_run=dry_run, console=console)
            if _failed(result):
                _report_failure(f"ruleset {body['name']!r}", result, console)
                ok = False
        return ok
    except GhError as exc:
        console.print(verbatim(str(exc), "red"))
        return False


def sync_repo_settings(settings: RepoSettings, *, dry_run: bool, console: Console) -> int:
    """Apply *settings* to the live repository and return the exit code.

    Order, rulesets last: repository, security, CodeQL, Pages, actions, rulesets. Every
    step runs after an earlier failure. Returns 1 when a required step failed, else 0.
    ``dry_run`` makes the same reads and prints each write instead of sending it.
    """
    steps = (
        _sync_repository,
        _sync_security,
        _sync_code_scanning,
        _sync_pages,
        _sync_actions,
        _sync_rulesets,
    )
    results = []
    for step in steps:
        try:
            results.append(step(settings, dry_run=dry_run, console=console))
        except GhError as exc:
            console.print(verbatim(str(exc), "red"))
            results.append(False)
    return 0 if all(results) else 1


def task_repo_settings_sync() -> dict[str, Any]:
    """Apply ``.github/repo-settings.toml`` to the repository. Needs repo admin.

    Sends the repository settings, security features, CodeQL default setup off, the Pages
    site (only when none exists), the fork pull request approval policy and the rulesets,
    in that order. A key the file leaves out is not sent. Labels and the Actions event
    policy have their own tasks.

    Examples:
        doit repo_settings_sync --dry-run
        doit repo_settings_sync
        doit repo_settings_sync --file=custom/repo-settings.toml
    """

    def sync_action(dry_run: bool = False, file: str = DEFAULT_SETTINGS_FILE) -> None:
        console = Console()
        console.print()
        mode = "(dry run)" if dry_run else ""
        console.print(
            Panel.fit(
                f"[bold cyan]Repository Settings Sync {mode}[/bold cyan]", border_style="cyan"
            )
        )
        console.print()
        try:
            settings = load_repo_settings(Path(file))
        except ValueError as exc:
            console.print(verbatim(str(exc), "red"))
            sys.exit(1)
        code = sync_repo_settings(settings, dry_run=dry_run, console=console)
        if code:
            sys.exit(code)

    return {
        "actions": [sync_action],
        "params": [
            {
                "name": "dry_run",
                "long": "dry-run",
                "type": bool,
                "default": False,
                "help": "Print each request instead of sending it",
            },
            {
                "name": "file",
                "long": "file",
                "type": str,
                "default": DEFAULT_SETTINGS_FILE,
                "help": f"Path to the settings file (default: {DEFAULT_SETTINGS_FILE})",
            },
        ],
        "title": title_with_actions,
        "verbosity": 2,
    }

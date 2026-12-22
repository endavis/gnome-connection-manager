"""Each host's configured dangerous-command command, run the way the host runs it.

The command strings are read from the real host config files, never hard-coded,
and run through ``sh -c`` against a copy of ``tools/hooks/ai`` placed in a
project path that contains a space. Only the payload text is passed to the
hook; no command from a payload is ever executed.
"""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path

import pytest
from agent_roster import REPO_ROOT, agent_is_present

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="the host commands run through a POSIX sh",
)

LAUNCHER_NAME = "block-dangerous-commands.sh"
HOOK_NAME = "block-dangerous-commands.py"
HOOK_DIR_REL = Path("tools") / "hooks" / "ai"
DANGEROUS = "git push --force origin HEAD:main"
SAFE = "git status"
HOSTS = ("claude", "codex", "antigravity", "copilot")


@dataclass(frozen=True)
class Entry:
    """One configured command and the directory the host runs it from."""

    host: str
    command: str
    cwd: str  # relative to the project root


def _bash_payload(command: str) -> str:
    return json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})


def _copilot_payload(command: str) -> str:
    return json.dumps({"toolName": "bash", "toolArgs": json.dumps({"command": command})})


def _agy_payload(command: str) -> str:
    return json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": command}}})


_PAYLOADS = {
    "claude": _bash_payload,
    "codex": _bash_payload,
    "antigravity": _agy_payload,
    "copilot": _copilot_payload,
}


def _is_dangerous_command(command: str) -> bool:
    return HOOK_NAME in command or LAUNCHER_NAME in command


def _claude_entries() -> list[Entry]:
    data = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    return [
        Entry("claude", hook["command"], ".")
        for group in data["hooks"]["PreToolUse"]
        for hook in group["hooks"]
        if _is_dangerous_command(hook["command"])
    ]


def _codex_entries() -> list[Entry]:
    data = tomllib.loads((REPO_ROOT / ".codex" / "config.toml").read_text(encoding="utf-8"))
    return [
        Entry("codex", hook["command"], ".")
        for group in data["hooks"]["PreToolUse"]
        for hook in group["hooks"]
        if _is_dangerous_command(hook["command"])
    ]


def _antigravity_entries() -> list[Entry]:
    data = json.loads((REPO_ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    return [
        Entry("antigravity", hook["command"], ".")
        for group in data["block-dangerous-commands"]["PreToolUse"]
        for hook in group["hooks"]
        if _is_dangerous_command(hook["command"])
    ]


def _copilot_entries() -> list[Entry]:
    data = json.loads(
        (REPO_ROOT / ".github" / "hooks" / "copilot-hooks.json").read_text(encoding="utf-8")
    )
    return [
        Entry("copilot", hook["bash"], hook.get("cwd", "."))
        for hook in data["hooks"]["preToolUse"]
        if _is_dangerous_command(hook["bash"])
    ]


_LOADERS = {
    "claude": (_claude_entries, 2),
    "codex": (_codex_entries, 2),
    "antigravity": (_antigravity_entries, 1),
    "copilot": (_copilot_entries, 1),
}


def _entries(host: str) -> list[Entry]:
    """Return the host's configured entries, skipping a host the project dropped."""
    if not agent_is_present(host):
        pytest.skip(f"{host} is not wired in this project")
    loader, expected = _LOADERS[host]
    entries = loader()
    assert len(entries) == expected, f"{host}: expected {expected} dangerous-command entries"
    return entries


def _git_env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_CONFIG_SYSTEM"] = os.devnull
    return env


@pytest.fixture
def project(tmp_path: Path) -> Path:
    """A git project whose path contains a space and holds a copy of the hook dir."""
    root = tmp_path / "my project"
    root.mkdir()
    shutil.copytree(
        REPO_ROOT / HOOK_DIR_REL,
        root / HOOK_DIR_REL,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    (root / ".github" / "hooks").mkdir(parents=True)
    subprocess.run(["git", "init", "-q"], cwd=root, env=_git_env(), check=True, capture_output=True)
    return root


def _run(
    entry: Entry,
    root: Path,
    payload: str,
    *,
    path_prefix: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    env = _git_env()
    env["CLAUDE_PROJECT_DIR"] = str(root)
    if path_prefix is not None:
        env["PATH"] = f"{path_prefix}{os.pathsep}{env['PATH']}"
    return subprocess.run(
        ["sh", "-c", entry.command],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
        cwd=root / entry.cwd,
        env=env,
    )


def _deny_objects(stdout: str) -> list[dict[str, object]]:
    return [json.loads(ln) for ln in stdout.splitlines() if ln.strip()]


@pytest.mark.parametrize("host", HOSTS)
def test_every_entry_names_the_launcher(host: str) -> None:
    for entry in _entries(host):
        assert LAUNCHER_NAME in entry.command
        assert HOOK_NAME not in entry.command


@pytest.mark.parametrize("host", HOSTS)
def test_allowed_payload_exits_zero_with_empty_stdout(host: str, project: Path) -> None:
    for entry in _entries(host):
        proc = _run(entry, project, _PAYLOADS[host](SAFE))
        assert proc.returncode == 0, proc.stderr
        assert proc.stdout.strip() == ""


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_blocked_payload_exits_two_with_stderr(host: str, project: Path) -> None:
    for entry in _entries(host):
        proc = _run(entry, project, _PAYLOADS[host](DANGEROUS))
        assert proc.returncode == 2
        assert "BLOCKED" in proc.stderr


@pytest.mark.parametrize("host", ["antigravity", "copilot"])
def test_blocked_payload_returns_native_deny_json(host: str, project: Path) -> None:
    for entry in _entries(host):
        proc = _run(entry, project, _PAYLOADS[host](DANGEROUS))
        assert proc.returncode == 0, proc.stderr
        objects = _deny_objects(proc.stdout)
        assert len(objects) == 1
        deny = objects[0]
        assert "deny" in {deny.get("decision"), deny.get("permissionDecision")}


@pytest.mark.parametrize("host", HOSTS)
def test_broken_hook_gives_one_deny_payload_and_exit_two(host: str, project: Path) -> None:
    (project / HOOK_DIR_REL / HOOK_NAME).write_text("def broken(:\n", encoding="utf-8")
    for entry in _entries(host):
        proc = _run(entry, project, _PAYLOADS[host](SAFE))
        assert proc.returncode == 2
        objects = _deny_objects(proc.stdout)
        assert len(objects) == 1
        assert objects[0]["decision"] == "deny"
        assert objects[0]["permissionDecision"] == "deny"
        assert "BLOCKED" in proc.stderr


@pytest.mark.parametrize("host", ["claude", "codex"])
def test_missing_launcher_still_exits_two_under_a_posix_mode_sh(
    host: str, project: Path, tmp_path: Path
) -> None:
    """An sh that returns 127 for a missing script must still end in exit 2."""
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("bash is not installed")
    shim_dir = tmp_path / "shim"
    shim_dir.mkdir()
    shim = shim_dir / "sh"
    shim.write_text(f'#!/bin/sh\nexec "{bash}" --posix "$@"\n', encoding="utf-8")
    shim.chmod(0o755)
    (project / HOOK_DIR_REL / LAUNCHER_NAME).unlink()
    for entry in _entries(host):
        proc = _run(entry, project, _PAYLOADS[host](SAFE), path_prefix=shim_dir)
        assert proc.returncode == 2


def test_claude_script_commands_keep_the_path_as_one_argument(tmp_path: Path) -> None:
    """The statusLine, SessionStart and PostToolUse commands survive a space in the path."""
    if not agent_is_present("claude"):
        pytest.skip("claude is not wired in this project")
    data = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    commands = [data["statusLine"]["command"]]
    for event in ("SessionStart", "PostToolUse"):
        commands += [h["command"] for g in data["hooks"][event] for h in g["hooks"]]
    project_dir = str(tmp_path / "my project")
    for command in commands:
        argv = shlex.split(command.replace("$CLAUDE_PROJECT_DIR", project_dir))
        assert any(arg.startswith(project_dir + "/") for arg in argv), command
        assert all(" " not in arg or arg.startswith(project_dir) for arg in argv), command

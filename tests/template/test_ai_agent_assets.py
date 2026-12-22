"""Tests for AI agent workflow assets checked into the template.

The shared skills are not listed here: `test_skills_sync.py` and `test_skill_structure.py` go
through `SHARED_SKILLS`, so a new skill is checked without a new test. Docs are checked for the
files, tools and skills they name, not for how a sentence is worded (#1486).
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import tomllib
from pathlib import Path
from typing import Any

import pytest
from agent_roster import ALL_AGENTS, agent_is_present, present_agents, skip_if_absent
from skill_doc import code_spans

REPO_ROOT = Path(__file__).resolve().parents[2]
AI_DOCS = REPO_ROOT / "docs" / "development" / "ai"

# The file that wires the dangerous-command hook for each agent.
HOOK_WIRING = {
    "claude": ".claude/settings.json",
    "codex": ".codex/config.toml",
    "copilot": ".github/hooks/copilot-hooks.json",
    "antigravity": ".agents/hooks.json",
}


GH_RULES = REPO_ROOT / ".codex" / "rules" / "gh.rules"

# The exact rules in `.codex/rules/gh.rules`: the read-only `gh` subcommands a
# delegated Codex run uses, and nothing that writes (#980).
GH_ALLOW_RULES = (
    'prefix_rule(pattern=["gh", "pr", ["view", "diff", "checks", "list"]], decision="allow")',
    'prefix_rule(pattern=["gh", "issue", ["view", "list"]], decision="allow")',
)


def test_codex_gh_rules_allow_only_read_only_subcommands() -> None:
    """`.codex/rules/gh.rules` carries exactly the read-only allow rules.

    Without them a headless Codex session has no path to run `gh` with network
    access at all; with a broader rule (bare `["gh"]`) a delegated run could
    write to GitHub — see docs/development/ai/command-blocking.md#codex-cli (#980).
    """
    skip_if_absent("codex")

    assert GH_RULES.is_file(), f"missing Codex exec-policy rule: {GH_RULES}"
    rules = [
        line
        for line in GH_RULES.read_text(encoding="utf-8").splitlines()
        if line and not line.startswith("#")
    ]
    assert rules == list(GH_ALLOW_RULES)


@pytest.mark.parametrize(
    ("command", "allowed"),
    [
        ("gh pr view 1", True),
        ("gh pr diff", True),
        ("gh pr checks 1", True),
        ("gh issue view 1 --json comments", True),
        ("gh pr comment 1 --body x", False),
        ("gh api -X DELETE repos/o/r", False),
        ("gh pr merge 1", False),
    ],
)
def test_codex_gh_rules_parse_and_match(command: str, allowed: bool) -> None:
    """Codex itself parses the rule file and allows reads but not writes."""
    skip_if_absent("codex")
    codex = shutil.which("codex")
    if codex is None:
        pytest.skip("codex CLI not installed")

    result = subprocess.run(
        [codex, "execpolicy", "check", "--rules", str(GH_RULES), *command.split()],
        capture_output=True,
        text=True,
        check=True,
    )
    decision = json.loads(result.stdout).get("decision")
    assert (decision == "allow") is allowed, result.stdout


def test_self_action_grid_exists() -> None:
    """Every wired agent has its self-action files.

    Plan and implement are no longer per-agent self-action files — they are
    replaced by the single shared `implement-issue` skill (#976). The grid is
    built from the agents this project keeps rather than pinned at the
    template's roster (#690).
    """
    actions = ("review", "adversarial-review")
    # Where each host keeps its self-action files. Copilot uses .github/skills/
    # rather than .claude/skills/ — see tests/test_delegation_matrix.py
    # ::_expected_path for why.
    layouts = {
        "claude": lambda a: REPO_ROOT / ".claude" / "commands" / "claude" / f"{a}.md",
        "copilot": lambda a: REPO_ROOT / ".github" / "skills" / f"copilot-{a}" / "SKILL.md",
        "codex": lambda a: REPO_ROOT / ".agents" / "skills" / f"codex-{a}" / "SKILL.md",
        "antigravity": lambda a: REPO_ROOT / ".agents" / "skills" / f"antigravity-{a}" / "SKILL.md",
    }

    for agent in present_agents():
        for action in actions:
            path = layouts[agent](action)
            assert path.exists(), f"Missing self-action file: {path}"


def test_retired_self_action_aliases_are_removed() -> None:
    """The old ghissue-plan/implement/close self-action aliases should be gone."""
    removed = [
        REPO_ROOT / ".claude" / "commands" / "ghissue-plan.md",
        REPO_ROOT / ".claude" / "commands" / "ghissue-implement.md",
        REPO_ROOT / ".claude" / "commands" / "ghissue-close.md",
        REPO_ROOT / ".agents" / "skills" / "ghissue-plan" / "SKILL.md",
        REPO_ROOT / ".agents" / "skills" / "ghissue-implement" / "SKILL.md",
    ]

    for path in removed:
        assert not path.exists(), f"Retired self-action file should not exist: {path}"


def test_retired_plan_implement_matrix_is_removed() -> None:
    """The per-agent plan/implement matrix and ghi-finalize are gone (#976).

    Replaced by the single shared `implement-issue` skill, which plans
    conditionally and drives an issue to an open PR in one run.
    """
    removed = [
        REPO_ROOT / ".claude" / "commands" / "ghi-finalize.md",
        REPO_ROOT / ".agents" / "skills" / "ghi-finalize" / "SKILL.md",
        REPO_ROOT / ".agents" / "skills" / "codex-plan" / "SKILL.md",
        REPO_ROOT / ".agents" / "skills" / "codex-implement" / "SKILL.md",
        REPO_ROOT / ".agents" / "skills" / "antigravity-plan" / "SKILL.md",
        REPO_ROOT / ".agents" / "skills" / "antigravity-implement" / "SKILL.md",
    ]
    for target in ("claude", "codex", "copilot", "antigravity"):
        for action in ("plan", "implement"):
            removed.append(REPO_ROOT / ".claude" / "commands" / target / f"{action}.md")
    for target in ("claude", "codex", "copilot", "antigravity"):
        for action in ("plan", "implement"):
            removed.append(REPO_ROOT / ".github" / "skills" / f"{target}-{action}" / "SKILL.md")
    for target in ("claude", "codex", "copilot", "antigravity"):
        for action in ("plan", "implement"):
            removed.append(
                REPO_ROOT / ".agents" / "skills" / f"delegate-{target}-{action}" / "SKILL.md"
            )

    for path in removed:
        assert not path.exists(), f"Retired plan/implement matrix file should not exist: {path}"


def test_retired_dual_agent_files_are_removed() -> None:
    """The old hardcoded dual-agent commands should be gone, replaced by multi-* orchestrators."""
    removed = [
        REPO_ROOT / ".claude" / "commands" / "ghissue-plan-both.md",
        REPO_ROOT / ".claude" / "commands" / "ghissue-review-both.md",
    ]

    for path in removed:
        assert not path.exists(), f"Retired file should not exist: {path}"


def test_retired_workflow_step_aliases_are_removed() -> None:
    """The old ghissue-finalize/ghissue-status workflow steps should be renamed to ghi-*."""
    removed = [
        REPO_ROOT / ".claude" / "commands" / "ghissue-finalize.md",
        REPO_ROOT / ".claude" / "commands" / "ghissue-status.md",
        REPO_ROOT / ".agents" / "skills" / "ghissue-finalize" / "SKILL.md",
    ]

    for path in removed:
        assert not path.exists(), f"Retired workflow step file should not exist: {path}"


def _codex_config() -> dict[str, Any]:
    config: dict[str, Any] = tomllib.loads(
        (REPO_ROOT / ".codex" / "config.toml").read_text(encoding="utf-8")
    )
    return config


def test_codex_config_keeps_shared_dangerous_command_hook() -> None:
    """Codex config should keep the shared dangerous-command hook wired for commands and edits."""
    skip_if_absent("codex")
    config = _codex_config()

    # `codex_hooks` is the deprecated spelling; Codex warns on it and would
    # silently stop running the hook if it were removed (#681).
    assert config["features"]["hooks"] is True
    assert "codex_hooks" not in config["features"]

    wired = [
        group["matcher"]
        for group in config["hooks"]["PreToolUse"]
        if any("block-dangerous-commands.sh" in hook["command"] for hook in group["hooks"])
    ]
    for tool in ("Bash", "apply_patch"):
        assert any(re.search(matcher, tool) for matcher in wired), f"no hook on {tool}"


def test_codex_config_uses_current_schema() -> None:
    """Codex config should avoid obsolete keys from older Codex releases."""
    skip_if_absent("codex")
    config = _codex_config()

    # A string: the old schema had an `[[approval_policy]]` table here.
    assert config["approval_policy"] == "on-request"
    assert "default_policy" not in config
    assert "shell_env_policy" not in config


@pytest.mark.parametrize("agent", ALL_AGENTS)
@pytest.mark.parametrize(
    "doc",
    [
        REPO_ROOT / "docs" / "development" / "AI_SETUP.md",
        AI_DOCS / "command-blocking.md",
        AI_DOCS / "enforcement-principles.md",
    ],
    ids=lambda p: p.name,
)
def test_docs_name_the_file_that_wires_the_hook(doc: Path, agent: str) -> None:
    """A reader must be able to find where the hook is wired for each agent."""
    skip_if_absent(agent)
    assert (REPO_ROOT / HOOK_WIRING[agent]).is_file()
    spans = code_spans(doc.read_text(encoding="utf-8"))
    assert any(HOOK_WIRING[agent] in span for span in spans)


def test_command_blocking_doc_names_every_tool_antigravity_hooks() -> None:
    """The matcher decides which tool calls are checked, so the doc lists the same tools."""
    skip_if_absent("antigravity")
    config = json.loads((REPO_ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    tools = {
        tool
        for group in config.values()
        for entry in group.get("PreToolUse", [])
        for tool in entry["matcher"].split("|")
    }
    assert tools
    spans = " ".join(code_spans((AI_DOCS / "command-blocking.md").read_text(encoding="utf-8")))
    assert {tool for tool in tools if not re.search(rf"\b{tool}\b", spans)} == set()


def test_antigravity_hooks_json_wires_shared_hook() -> None:
    """.agents/hooks.json should wire the shared dangerous-command hook on PreToolUse."""
    skip_if_absent("antigravity")

    hooks_path = REPO_ROOT / ".agents" / "hooks.json"
    assert hooks_path.exists(), f"Missing Antigravity hooks config: {hooks_path}"

    config = json.loads(hooks_path.read_text(encoding="utf-8"))
    commands = [
        handler.get("command", "")
        for group in config.values()
        for entry in group.get("PreToolUse", [])
        for handler in entry.get("hooks", [])
    ]
    assert any("block-dangerous-commands" in c for c in commands), (
        "Antigravity .agents/hooks.json must wire the shared dangerous-command hook on PreToolUse"
    )
    # The hook is agy's only gate (delegated invocations pass
    # --dangerously-skip-permissions), so its path must not depend on the CWD
    # agy happens to run handlers from. A bare "../tools/..." satisfied the
    # assertion above while resolving outside the repo from any other CWD.
    assert any("$(git rev-parse --show-toplevel)" in c for c in commands), (
        "Antigravity hook path must resolve independently of the handler CWD"
    )

    matchers = [
        entry.get("matcher", "")
        for group in config.values()
        for entry in group.get("PreToolUse", [])
    ]
    assert any("run_command" in m for m in matchers), (
        "Antigravity hook matcher must target the run_command tool"
    )


def test_copilot_hooks_json_pins_its_hook_path() -> None:
    """Copilot's wiring must keep an explicit cwd so its relative path resolves."""
    hooks_path = REPO_ROOT / ".github" / "hooks" / "copilot-hooks.json"
    assert hooks_path.exists(), f"Missing Copilot hooks config: {hooks_path}"

    config = json.loads(hooks_path.read_text(encoding="utf-8"))
    entries = config.get("hooks", {}).get("preToolUse", [])
    assert entries, "Copilot config must define a preToolUse hook"

    for entry in entries:
        assert "block-dangerous-commands" in entry.get("bash", ""), (
            "Copilot preToolUse hook must wire the shared dangerous-command hook"
        )
        # The path is relative, so the cwd pin is what makes it resolve.
        assert entry.get("cwd"), (
            "Copilot hook uses a relative path and must pin cwd, or it resolves "
            "against an unstated working directory"
        )


def test_stdout_contract_wirings_route_through_the_launcher() -> None:
    """Antigravity and Copilot must invoke the launcher, not the .py directly.

    Both block only on a stdout deny payload, so a hook that cannot start reads
    as "allow". The launcher denies in that case; calling the .py directly does
    not, because a script that never runs cannot emit its own deny.

    Only the hosts this project wires are checked (#690); the launcher itself is
    asserted either way, since it is what makes the contract fail closed.
    """
    wirings: list[tuple[str, list[str]]] = []

    if agent_is_present("antigravity"):
        agy = json.loads((REPO_ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
        wirings.append(
            (
                "Antigravity",
                [
                    handler.get("command", "")
                    for group in agy.values()
                    for entry in group.get("PreToolUse", [])
                    for handler in entry.get("hooks", [])
                ],
            )
        )

    if agent_is_present("copilot"):
        copilot = json.loads(
            (REPO_ROOT / ".github" / "hooks" / "copilot-hooks.json").read_text(encoding="utf-8")
        )
        wirings.append(
            (
                "Copilot",
                [e.get("bash", "") for e in copilot.get("hooks", {}).get("preToolUse", [])],
            )
        )

    for label, commands in wirings:
        assert any("block-dangerous-commands.sh" in c for c in commands), (
            f"{label} must route through the fail-closed launcher"
        )

    launcher = REPO_ROOT / "tools" / "hooks" / "ai" / "block-dangerous-commands.sh"
    assert launcher.exists(), f"Missing launcher: {launcher}"


def test_template_update_check_is_wired_for_session_start() -> None:
    """The template-update notice must be wired on each host probed to fire it (#1086).

    Copilot is deliberately not wired separately: probe showed it runs the Claude-format
    SessionStart hook in `.claude/settings.json`, so its own entry would print twice.
    Codex is wired with its own SessionStart block (#1149).
    """
    script = "template-update-check.py"
    assert (REPO_ROOT / "tools" / "hooks" / "ai" / script).exists()

    if agent_is_present("claude"):
        claude = json.loads((REPO_ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
        entries = claude["hooks"]["SessionStart"]
        commands = [h["command"] for e in entries for h in e["hooks"]]
        assert any(script in c and "--host=claude" in c for c in commands)
        assert all(e.get("matcher") == "startup|resume" for e in entries if script in str(e))

    if agent_is_present("antigravity"):
        agy = json.loads((REPO_ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
        handlers = [h for group in agy.values() for h in group.get("SessionStart", [])]
        assert any(
            script in h["command"] and "--host=antigravity" in h["command"] for h in handlers
        )
        assert any("$(git rev-parse --show-toplevel)" in h["command"] for h in handlers)

    if agent_is_present("copilot"):
        copilot = json.loads(
            (REPO_ROOT / ".github" / "hooks" / "copilot-hooks.json").read_text(encoding="utf-8")
        )
        assert "sessionStart" not in copilot.get("hooks", {}), (
            "Copilot already runs .claude/settings.json SessionStart hooks; a second entry "
            "would show the notice twice"
        )

    if agent_is_present("codex"):
        codex = tomllib.loads((REPO_ROOT / ".codex" / "config.toml").read_text(encoding="utf-8"))
        groups = codex["hooks"]["SessionStart"]
        wired = [g for g in groups if any(script in h["command"] for h in g["hooks"])]
        assert wired, "Codex SessionStart must run the template update check"
        assert all(g["matcher"] == "^(startup|resume)$" for g in wired)
        assert any("--host=codex" in h["command"] for g in wired for h in g["hooks"])

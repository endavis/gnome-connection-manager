"""The cross-agent workflow files must agree, not merely exist.

`test_delegation_matrix.py` checks that every command/skill file is present.
Presence is not agreement: the files encode a shared workflow contract that lets
a user switch agents mid-workflow without losing state. Until #692 nothing
checked that they still said the same things, so the contract held only by
manual discipline across dozens of files.

`plan`, `implement` and the `ghi-finalize` handoff were per-agent matrix files
until #976 replaced them with the single shared `implement-issue` skill
(`.agents/skills/implement-issue/SKILL.md`, generated for Claude by `doit
agent_skills_sync`). Its contract is checked directly against that one source rather
than per-agent, since there is only one file to agree with itself.

The three `multi-*` orchestrators used to hardcode one agent as the one running
inline (`(self)`) and carry their own copy of the non-interactive invocation
table per host, until #975 rewrote each as a single shared skill
(`.agents/skills/multi-{plan,review,adversarial-review}/SKILL.md`, generated
for Claude the same way) that identifies "self" generically: "the entry in the
table that matches the CLI running this skill is you." Their contract is
checked the same way `implement-issue`'s is — against the one shared source.

The contract itself is documented in
``docs/development/ai/cross-agent-delegation.md``; this module is its enforcement.
When the two disagree, the doc is the specification and this file is the bug.

A sentence that several files share is compared between the files, or with the doc, and
not with a copy in this module. So it can be reworded in all of them together, and a file
that is left behind still fails (#1486).

Per-agent exemptions are declared in `EXEMPTIONS` with a reason, because uniform
prose is not the goal — agreement on the contract is.

Assertions are scoped to the agents a project actually wires, following the
convention in `tests/agent_roster.py` (#690).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from agent_roster import agent_is_present, present_agents
from skill_doc import code_spans, prose, section

REPO_ROOT = Path(__file__).resolve().parents[1]

# Where each agent keeps its self-action workflow file for a given action.
SELF_ACTION_LAYOUTS = {
    "claude": lambda action: REPO_ROOT / ".claude" / "commands" / "claude" / f"{action}.md",
    "copilot": lambda action: REPO_ROOT / ".github" / "skills" / f"copilot-{action}" / "SKILL.md",
    "codex": lambda action: REPO_ROOT / ".agents" / "skills" / f"codex-{action}" / "SKILL.md",
    "antigravity": (
        lambda action: REPO_ROOT / ".agents" / "skills" / f"antigravity-{action}" / "SKILL.md"
    ),
}


def _bridge_action_file(source: str, target: str, action: str) -> Path:
    """Map a (source, target, action) cross-agent cell to its on-disk bridge file.

    Mirrors `tests/test_delegation_matrix.py::_expected_path` — kept as a separate,
    smaller copy here rather than imported, since nothing else in this module
    depends on that file and test modules in this repo do not import each other.
    """
    if source == "claude":
        return REPO_ROOT / ".claude" / "commands" / target / f"{action}.md"
    if source == "copilot":
        return REPO_ROOT / ".github" / "skills" / f"{target}-{action}" / "SKILL.md"
    if source in ("codex", "antigravity"):
        return REPO_ROOT / ".agents" / "skills" / f"delegate-{target}-{action}" / "SKILL.md"
    raise ValueError(f"unknown source agent: {source}")


def _bridge_files(action: str) -> dict[tuple[str, str], Path]:
    """Every distinct (source, target) bridge file for *action*, among wired agents."""
    agents = present_agents()
    return {
        (source, target): _bridge_action_file(source, target, action)
        for source in agents
        for target in agents
        if source != target
    }


# The single shared implement-issue skill source. Its generated Claude copy is
# asserted byte-identical by tests/template/test_skills_sync.py, so checking
# the source here is sufficient.
IMPLEMENT_ISSUE_FILE = REPO_ROOT / ".agents" / "skills" / "implement-issue" / "SKILL.md"

# The three shared multi-* orchestrator sources. Same reasoning as
# IMPLEMENT_ISSUE_FILE: each has one generated Claude copy, asserted
# byte-identical by tests/template/test_skills_sync.py, so checking the source
# is sufficient.
MULTI_AGENT_FILES: dict[str, Path] = {
    "multi-plan": REPO_ROOT / ".agents" / "skills" / "multi-plan" / "SKILL.md",
    "multi-review": REPO_ROOT / ".agents" / "skills" / "multi-review" / "SKILL.md",
    "multi-adversarial-review": (
        REPO_ROOT / ".agents" / "skills" / "multi-adversarial-review" / "SKILL.md"
    ),
}

# A `gh` subcommand invocation, the thing a delegated prompt must no longer contain (#985):
# the host now pre-fetches any GitHub data a delegated agent needs with `doit
# agent_context` and writes it to files under `tmp/agents/<host>/<task>-<n>/`, so the
# delegated prompt reads those instead of shelling out to `gh` itself. Matches `gh`
# followed by any subcommand (`gh issue`, `gh run`, `gh release`, ...) — not a bare
# mention of `gh` in prose, which several prompts carry when telling the agent NOT
# to run it (the closing backtick in "`gh` itself" keeps that from matching).
GH_COMMAND_PATTERN = re.compile(r"\bgh [a-z][a-z-]*\b")

# A delegated run prints this marker when it has no data to work on, and the host looks for
# it in the output. Without both halves the run still prints a confident plan or review, and
# nothing flags it: #980's original symptom.
DELEGATION_ERROR_MARKER = "DELEGATION-ERROR:"

# The link to the full description of what a headless Codex host cannot do (#984).
HEADLESS_LIMITS_LINK = "cross-agent-delegation.md#headless-codex-host-limits"

# Files that must state the headless-Codex-host limit in the same words.
HEADLESS_CODEX_HOST_FILES: dict[str, Path] = {
    **MULTI_AGENT_FILES,
    "implement-issue": IMPLEMENT_ISSUE_FILE,
    "implement-issues": REPO_ROOT / ".agents" / "skills" / "implement-issues" / "SKILL.md",
}

# The non-interactive invocation each CLI needs, copied verbatim from
# docs/development/ai/cross-agent-delegation.md's "Non-interactive flags per
# CLI" table. test_non_interactive_invocations_match_the_doc keeps this copy
# honest against that doc.
NON_INTERACTIVE_INVOCATIONS: dict[str, str] = {
    "claude": "claude -p '<prompt>'",
    "codex": "codex -a never --dangerously-bypass-hook-trust exec '<prompt>' < /dev/null",
    "copilot": "GITHUB_COPILOT_PROMPT_MODE_REPO_HOOKS=true copilot --allow-all -p '<prompt>'",
    "antigravity": (
        "agy -p '<prompt>' --dangerously-skip-permissions "
        '--add-dir "$(git rev-parse --show-toplevel)"'
    ),
}

# The six Codex bridge files that carry a *concrete* (not `<prompt>`-templated)
# exec string rather than a copy of NON_INTERACTIVE_INVOCATIONS["codex"]. Until
# #985 these inlined Hybrid C's "activate $codex-review/$codex-adversarial-review
# if available" fallback, which could still reach `gh pr view`/`gh pr diff`
# (#980); they now give Codex only the git-based inline steps, so there is no
# `gh` call left to guard and no self-action preference to inline.
CODEX_BRIDGE_FILES: dict[str, Path] = {
    "delegate-codex-review": (
        REPO_ROOT / ".agents" / "skills" / "delegate-codex-review" / "SKILL.md"
    ),
    "delegate-codex-adversarial-review": (
        REPO_ROOT / ".agents" / "skills" / "delegate-codex-adversarial-review" / "SKILL.md"
    ),
    "copilot-codex-review": REPO_ROOT / ".github" / "skills" / "codex-review" / "SKILL.md",
    "copilot-codex-adversarial-review": (
        REPO_ROOT / ".github" / "skills" / "codex-adversarial-review" / "SKILL.md"
    ),
    "claude-codex-review": REPO_ROOT / ".claude" / "commands" / "codex" / "review.md",
    "claude-codex-adversarial-review": (
        REPO_ROOT / ".claude" / "commands" / "codex" / "adversarial-review.md"
    ),
}

CROSS_AGENT_DELEGATION_DOC = REPO_ROOT / "docs" / "development" / "ai" / "cross-agent-delegation.md"

# The one doc that holds the focus-area checklists (#956). Every review surface, self-action
# and bridge alike, points at it in the same words instead of copying the checklists.
REVIEW_FOCUS_AREAS_DOC = "docs/development/ai/review-focus-areas.md"
FOCUS_AREAS = ("errors", "tests", "types", "comments")

REVIEW_ACTIONS = ("adversarial-review", "review")

# implement-issue carries its own contract — one shared file, not one per agent.
IMPLEMENT_ISSUE_CONTRACT: list[tuple[str, str]] = [
    ("plan-comment header", "Implementation Plan for"),
    ("branch-name pattern", "<type>/"),
    ("validation command", "doit code_check"),
    ("docs validation command", "doit docs_build"),
    ("pr command", "doit pr_create"),
    ("issue reference", "Addresses #"),
    ("merge-gate check", "require-label"),
]

# (action, agent, label) entries that legitimately omit an element, with the reason.
# An exemption is a documented architectural difference, not a licence to drift.
EXEMPTIONS: dict[tuple[str, str, str], str] = {}


def _words(text: str) -> str:
    """Return *text* with every run of whitespace as one space, so wrapping does not matter."""
    return " ".join(text.split())


def _paragraphs(text: str) -> list[str]:
    return [_words(paragraph) for paragraph in re.split(r"\n\s*\n", text)]


def _sentence(text: str, part: str) -> str | None:
    """Return the sentence of *text* that contains *part*, or None.

    A sentence may be the last one of a quoted prompt, so a quote after the period ends it too.
    """
    for paragraph in _paragraphs(text):
        for sentence in re.split(r"(?<=\.)(?: |')", paragraph):
            if part in sentence:
                return sentence
    return None


def _read_only_sentence() -> str:
    """Return the read-only constraint as the contract doc quotes it."""
    contract = section(
        CROSS_AGENT_DELEGATION_DOC.read_text(encoding="utf-8"), "## Workflow contract"
    )
    quoted = [line[2:] for line in contract.splitlines() if line.startswith("> ")]
    assert quoted, "the contract doc no longer quotes the read-only constraint"
    return _words(" ".join(quoted))


def _contract() -> list[tuple[str, str]]:
    """Return (label, text) for what every review and adversarial-review file must carry.

    The focus-area pointer is taken from the first wired agent's review file; the other files
    must use the same words.
    """
    _agent, reference = _self_action_files("review")[0]
    pointer = _sentence(reference.read_text(encoding="utf-8"), REVIEW_FOCUS_AREAS_DOC)
    assert pointer, f"{reference.relative_to(REPO_ROOT)} does not name {REVIEW_FOCUS_AREAS_DOC}"
    return [
        ("read-only constraint", _read_only_sentence()),
        ("review-focus-areas pointer", pointer),
    ]


def _self_action_files(action: str) -> list[tuple[str, Path]]:
    """Return (agent, path) for each wired agent's file for *action*."""
    return [(agent, SELF_ACTION_LAYOUTS[agent](action)) for agent in present_agents()]


def _contract_violations(action: str, agent: str, text: str) -> list[str]:
    """Return the contract elements *text* is missing for (*action*, *agent*).

    Shared by the real check and its non-vacuity companion, so the companion
    exercises the logic that actually runs rather than a restatement of it.
    """
    return [
        f"{agent}/{action} is missing the {label} ({needle!r})"
        for label, needle in _contract()
        if needle not in _words(text) and (action, agent, label) not in EXEMPTIONS
    ]


def test_the_read_only_constraint_rules_out_every_write() -> None:
    """Nothing enforces this rule, so the words for the three writes are checked."""
    constraint = _read_only_sentence()
    assert [word for word in ("edit", "commit", "push") if word not in constraint] == []


def test_the_focus_area_pointer_names_every_area() -> None:
    """The four names are the headings that `test_review_focus_areas.py` requires in the doc."""
    pointer = dict(_contract())["review-focus-areas pointer"]
    assert [area for area in FOCUS_AREAS if f"`{area}`" not in pointer] == []


@pytest.mark.parametrize("action", REVIEW_ACTIONS)
def test_self_action_files_carry_the_contract(action: str) -> None:
    """Every wired agent's file for *action* carries the contract, word for word.

    A constraint that is paraphrased per host drifts into a weaker version on one surface, and
    whichever agent is driving decides which version applies.
    """
    missing: list[str] = []

    for agent, path in _self_action_files(action):
        if not path.is_file():
            missing.append(f"{agent}: {path.relative_to(REPO_ROOT)} does not exist")
            continue
        missing += _contract_violations(action, agent, path.read_text(encoding="utf-8"))

    assert not missing, (
        "cross-agent contract violations:\n  "
        + "\n  ".join(missing)
        + "\n\nThe contract is specified in docs/development/ai/cross-agent-delegation.md. "
        "Reword all the files and the doc together, or none. "
        "If an agent legitimately differs, declare it in EXEMPTIONS with a reason."
    )


@pytest.mark.parametrize("action", REVIEW_ACTIONS)
def test_bridge_files_carry_the_review_focus_areas_pointer(action: str) -> None:
    """Every cross-agent bridge file for *action* points at the shared focus-area doc.

    The matching check for the bridge files, so the pointer cannot drift on the delegated
    path while holding on every self-action one.
    """
    if len(present_agents()) < 2:
        pytest.skip("no cross-agent bridges in this project")
    pointer = dict(_contract())["review-focus-areas pointer"]
    missing = [
        f"{source}->{target}/{action}: {path.relative_to(REPO_ROOT)}"
        for (source, target), path in _bridge_files(action).items()
        if not path.is_file() or pointer not in _words(path.read_text(encoding="utf-8"))
    ]
    assert not missing, (
        f"these cross-agent bridge files do not carry the pointer {pointer!r}: {missing}"
    )


def test_implement_issue_file_carries_its_contract() -> None:
    """The shared `implement-issue` skill carries every literal the workflow promises.

    There is one source file (`.agents/skills/implement-issue/SKILL.md`); its
    generated Claude copy is asserted byte-identical to it by
    `tests/template/test_skills_sync.py`, so checking the source is sufficient.
    """
    assert IMPLEMENT_ISSUE_FILE.is_file(), (
        f"missing implement-issue skill: {IMPLEMENT_ISSUE_FILE.relative_to(REPO_ROOT)}"
    )
    text = IMPLEMENT_ISSUE_FILE.read_text(encoding="utf-8")
    missing = [
        f"{label} ({needle!r})" for label, needle in IMPLEMENT_ISSUE_CONTRACT if needle not in text
    ]
    assert not missing, f"implement-issue skill is missing: {missing}"


def test_implement_issue_sends_bug_fixes_to_the_coder() -> None:
    """Step 4 gives a bug fix to the Coder brief, however small it is (#1130).

    Nothing enforces this, so the paragraph that names the Coder's subagent must name it.
    """
    step4 = section(IMPLEMENT_ISSUE_FILE.read_text(encoding="utf-8"), "### Step 4:")
    coder = [p for p in _paragraphs(step4) if "`implement-worker`" in p and "Coder brief" in p]
    assert any("bug fix" in paragraph for paragraph in coder)


def test_implement_issues_per_issue_prompt_rules_out_inline_coding() -> None:
    """The per-issue prompt switches Step 4's inline exception off (#1130).

    Nothing enforces this, so the clause of the prompt about inline coding must name the
    subagent that codes instead.
    """
    path = REPO_ROOT / ".agents" / "skills" / "implement-issues" / "SKILL.md"
    step3 = section(path.read_text(encoding="utf-8"), "### Step 3:")
    prompt = "\n".join(line[2:] for line in step3.splitlines() if line.startswith("> "))
    clauses = re.split(r"[.;] ", _words(prompt))
    assert any("inline" in clause and "`implement-worker`" in clause for clause in clauses)


def test_implement_issue_leaves_the_merge_to_the_user() -> None:
    """One paragraph names the three actions that the skill never takes (ADR-9006).

    The command hook blocks the label (`test_hook_dangerous_command_matrix.py`) and the Merge
    Gate blocks a merge without it. Nothing stops an agent from closing the issue.
    """
    paragraphs = _paragraphs(IMPLEMENT_ISSUE_FILE.read_text(encoding="utf-8"))
    about_the_label = [p for p in paragraphs if "`ready-to-merge`" in p and "never" in p]
    assert any(
        re.search(r"\bmerges?\b(?!-)", p.replace("`ready-to-merge`", ""))
        and re.search(r"\bcloses?\b", p)
        for p in about_the_label
    )


def test_implement_issue_briefs_hand_no_gh_command() -> None:
    """The Planner and Coder briefs must read context files rather than call `gh` (#985).

    Both briefs run as a subagent, or get handed to a delegated agent's CLI; their caller
    (`implement-issue` itself, or `multi-plan`) fetches the issue with `doit
    agent_context` first. The surrounding skill (Step 1's precondition check, Step 3's
    `gh issue comment`) still calls `gh` directly — it runs in the host, not delegated — so
    this is scoped to the two brief sections only.
    """
    text = IMPLEMENT_ISSUE_FILE.read_text(encoding="utf-8")
    planner_start = text.index("## Planner brief")
    coder_start = text.index("## Coder brief")
    per_host_start = text.index("## Per-host subagent notes")
    review_start = text.index("## Plan-review brief")
    planner_brief = text[planner_start:review_start]
    review_brief = text[review_start:coder_start]
    coder_brief = text[coder_start:per_host_start]

    assert not GH_COMMAND_PATTERN.search(planner_brief), "Planner brief still invokes gh"
    assert not GH_COMMAND_PATTERN.search(review_brief), "Plan-review brief still invokes gh"
    assert not GH_COMMAND_PATTERN.search(coder_brief), "Coder brief still invokes gh"


def test_the_contract_scanner_detects_a_violation() -> None:
    """Feeding the checker a file with none of the contract must flag every element.

    Without this, `test_self_action_files_carry_the_contract` could pass because
    the checker finds nothing to complain about rather than because the files
    comply. Uses an agent with no exemptions so nothing is silently skipped.
    """
    empty = "an unrelated document with none of the contract in it"

    for action in REVIEW_ACTIONS:
        violations = _contract_violations(action, "copilot", empty)
        assert len(violations) == len(_contract()), (
            f"scanner found {len(violations)} of {len(_contract())} missing elements "
            f"for {action!r}; the needles are too weak to assert on"
        )


def test_the_sentence_reader_stops_at_the_sentence() -> None:
    text = "## Title\n\nOne. Read `docs/a.md` and\n  go on. Three."
    assert _sentence(text, "docs/a.md") == "Read `docs/a.md` and go on."
    assert _sentence("run 'First. Read b.md.' < /dev/null", "b.md") == "Read b.md."
    assert _sentence(text, "c.md") is None


def test_exemptions_are_real_and_documented() -> None:
    """Every exemption must name a live agent/action and actually be needed.

    Stops the exemption table from outliving the difference it excuses — the way
    an allowlist quietly becomes a list of things nobody checks.
    """
    stale: list[str] = []
    for (action, agent, label), reason in EXEMPTIONS.items():
        assert reason.strip(), f"exemption ({action}, {agent}, {label}) needs a reason"
        if not agent_is_present(agent):
            continue
        path = SELF_ACTION_LAYOUTS[agent](action)
        needle = dict(_contract())[label]
        if path.is_file() and needle in _words(path.read_text(encoding="utf-8")):
            stale.append(f"({action}, {agent}, {label}) — the file now carries {needle!r}")

    assert not stale, f"these exemptions are no longer needed and should be removed: {stale}"


# --- multi-* orchestrator contract (#975) ---


def test_non_interactive_invocations_match_the_doc() -> None:
    """NON_INTERACTIVE_INVOCATIONS must still match cross-agent-delegation.md.

    That doc is the specification (see module docstring); if this copy drifts
    from it, this test — not the doc — is the bug to fix.
    """
    doc_text = CROSS_AGENT_DELEGATION_DOC.read_text(encoding="utf-8")
    missing = [
        f"{agent}: {invocation!r}"
        for agent, invocation in NON_INTERACTIVE_INVOCATIONS.items()
        if invocation not in doc_text
    ]
    assert not missing, (
        f"these invocations no longer match {CROSS_AGENT_DELEGATION_DOC.relative_to(REPO_ROOT)}: "
        f"{missing}"
    )


def test_multi_agent_files_carry_every_invocation() -> None:
    """Each multi-* skill's invocation table must carry all four CLIs' commands verbatim.

    A headless run can't reliably go and read cross-agent-delegation.md mid-skill
    (see module docstring), so each multi-* file carries its own copy of the
    table — this is what keeps that copy from drifting.
    """
    missing: list[str] = []
    for name, path in MULTI_AGENT_FILES.items():
        if not path.is_file():
            missing.append(f"{name}: {path.relative_to(REPO_ROOT)} does not exist")
            continue
        text = path.read_text(encoding="utf-8")
        for agent, invocation in NON_INTERACTIVE_INVOCATIONS.items():
            if invocation not in text:
                missing.append(f"{name} is missing the {agent} invocation ({invocation!r})")

    assert not missing, "multi-* invocation table violations:\n  " + "\n  ".join(missing)


def test_multi_agent_files_do_not_hardcode_a_self_agent() -> None:
    """No multi-* file may hardcode one agent as the one running inline.

    The old per-agent files each had a branch like "If `codex` is in the agent
    list (self):". The shared file replaces that with "the entry in the table
    that matches the CLI running this skill is you" — see the module docstring.
    """
    hardcoded = [
        name
        for name, path in MULTI_AGENT_FILES.items()
        if path.is_file() and "(self)" in path.read_text(encoding="utf-8")
    ]
    assert not hardcoded, (
        f"these multi-* files hardcode an agent as (self), which only one CLI can be: {hardcoded}"
    )


def _self_removal(name: str) -> str:
    """Return the last paragraph of a multi-* skill's Step 0, which drops the host itself."""
    step0 = section(MULTI_AGENT_FILES[name].read_text(encoding="utf-8"), "### Step 0:")
    return _paragraphs(step0.strip())[-1]


def test_multi_agent_files_remove_self_before_delegating() -> None:
    """Every multi-* skill drops its own CLI from the agent list in Step 0, in the same words.

    A headless Codex host once reviewed inline and also called itself through its CLI
    (#975 run 6), so the skill filters the list before any call (#986). Nothing enforces the
    rule. It may name no agent: the file is shared, so one CLI cannot be special.
    """
    rules = {name: _self_removal(name) for name in MULTI_AGENT_FILES}
    assert len(set(rules.values())) == 1, f"the rule differs between the skills: {rules}"
    rule = next(iter(rules.values()))
    assert [word for word in ("remove", "own", "list") if word not in rule] == []
    assert [agent for agent in NON_INTERACTIVE_INVOCATIONS if f"`{agent}`" in rule] == []


def test_multi_review_files_carry_the_read_only_sentence() -> None:
    """`multi-review` and `multi-adversarial-review` carry the constraint word for word."""
    divergent = [
        name
        for name in ("multi-review", "multi-adversarial-review")
        if _read_only_sentence() not in _words(MULTI_AGENT_FILES[name].read_text(encoding="utf-8"))
    ]
    assert not divergent, (
        f"these multi-* files word the read-only constraint differently: {divergent}"
    )


def _exec_prompt(line: str) -> str | None:
    """Extract the single-quoted prompt from a `codex ... exec '...' < /dev/null` line.

    Returns ``None`` if *line* does not have the expected shape, so a caller can
    distinguish "no prompt found" from "empty prompt".
    """
    marker = "trust exec '"
    start = line.find(marker)
    if start == -1:
        return None
    start += len(marker)
    end = line.rfind("' < /dev/null")
    if end == -1 or end < start:
        return None
    return line[start:end]


def test_codex_bridge_files_close_stdin() -> None:
    """The six Codex bridge files' exec line must still close Codex's stdin (#980).

    `codex exec` waits forever on stdin otherwise, when the caller's own stdin is a
    pipe or socket rather than a terminal.
    """
    missing: list[str] = []
    for name, path in CODEX_BRIDGE_FILES.items():
        if not path.is_file():
            missing.append(f"{name}: {path.relative_to(REPO_ROOT)} does not exist")
            continue
        text = path.read_text(encoding="utf-8")
        exec_lines = [line for line in text.splitlines() if "trust exec '" in line]
        if not exec_lines or not all(line.endswith("' < /dev/null") for line in exec_lines):
            missing.append(f"{name}: a codex exec line does not end in < /dev/null")

    assert not missing, "Codex bridge file violations:\n  " + "\n  ".join(missing)


def test_codex_bridge_files_hand_codex_no_gh_command() -> None:
    """The six Codex bridge files' delegated prompt must never invoke `gh` (#985).

    The host no longer needs Codex to fetch its own GitHub data for these two
    actions — the inline steps are git-only — so there is nothing left for
    Hybrid C's old self-action-skill fallback (which did call `gh`) to guard.
    """
    violations: list[str] = []
    for name, path in CODEX_BRIDGE_FILES.items():
        if not path.is_file():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            prompt = _exec_prompt(line)
            if prompt is not None and GH_COMMAND_PATTERN.search(prompt):
                violations.append(name)

    assert not violations, f"these bridge files still hand Codex a gh command: {violations}"


def _delegated_prompt(text: str) -> str:
    """Return the blockquote that a multi-* skill hands to the other agents."""
    return "\n".join(line[2:] for line in text.splitlines() if line.startswith("> "))


def test_hosts_check_for_the_delegation_error_marker() -> None:
    """Every file that hands Codex a prompt tells the host to look for the marker (#980).

    The mention must be outside the prompt itself: in the prompt it is the other half.
    """
    files = {**MULTI_AGENT_FILES, **CODEX_BRIDGE_FILES}
    missing = []
    for name, path in files.items():
        text = path.read_text(encoding="utf-8")
        host = "\n".join(line for line in prose(text).splitlines() if not line.startswith("> "))
        if DELEGATION_ERROR_MARKER not in code_spans(host):
            missing.append(name)
    assert not missing, f"these files never check for {DELEGATION_ERROR_MARKER}: {missing}"


def test_prompts_that_read_a_context_directory_print_the_marker() -> None:
    """The other half: a run without its context files says so instead of guessing (#985)."""
    prompts = {
        name: _delegated_prompt(path.read_text(encoding="utf-8"))
        for name, path in MULTI_AGENT_FILES.items()
    }
    readers = {name: prompt for name, prompt in prompts.items() if "<context-dir>" in prompt}
    assert readers
    assert [n for n, prompt in readers.items() if DELEGATION_ERROR_MARKER not in prompt] == []


def test_multi_agent_delegated_prompts_hand_no_gh_command() -> None:
    """Every multi-* skill's delegated (blockquoted) prompt must never invoke `gh` (#985).

    Step 3 of `multi-plan`/`multi-review` now fetches GitHub data once with `doit
    agent_context` before delegating; the blockquoted prompt each hands to the
    other agents must read the resulting context directory rather than call `gh`
    itself. `multi-adversarial-review`'s prompt never needed `gh` in the first
    place and is asserted here too, so it cannot regress.
    """
    violations: list[str] = []
    for name, path in MULTI_AGENT_FILES.items():
        if not path.is_file():
            continue
        if GH_COMMAND_PATTERN.search(_delegated_prompt(path.read_text(encoding="utf-8"))):
            violations.append(name)

    assert not violations, f"these multi-* delegated prompts still invoke gh: {violations}"


def test_headless_codex_host_files_state_the_limit_in_the_same_words() -> None:
    """Each skill that a headless Codex host could start links to the limits (#984).

    The sentence with the link must be the same in each, so the limit cannot read differently
    per skill. `test_instruction_pointers.py` checks that the anchor exists.
    """
    stated = {
        name: _sentence(path.read_text(encoding="utf-8"), HEADLESS_LIMITS_LINK)
        for name, path in HEADLESS_CODEX_HOST_FILES.items()
    }
    assert [name for name, sentence in stated.items() if sentence is None] == []
    assert len(set(stated.values())) == 1, f"the limit differs between the skills: {stated}"


def test_gh_command_pattern_catches_any_subcommand_but_not_prose() -> None:
    """The no-`gh` tests are only as strong as this pattern (#985 review)."""
    for command in ("gh issue view 1", "gh run list", "gh release create", "gh secret set X"):
        assert GH_COMMAND_PATTERN.search(command), command
    for mention in ("instead of running `gh`.", "rather than calling `gh` itself"):
        assert not GH_COMMAND_PATTERN.search(mention), mention


def test_implement_issue_step_6_honours_caller_stop_after_push() -> None:
    """Step 6 lets an implement-issues per-issue agent stop after the push (#1139).

    Nothing enforces this, so one paragraph must name the caller, the command it leaves out
    and the step it skips.
    """
    step6 = section(IMPLEMENT_ISSUE_FILE.read_text(encoding="utf-8"), "### Step 6:")
    parts = ("`implement-issues`", "push", "`doit pr_create`", "Step 7")
    assert any(all(part in p for part in parts) for p in _paragraphs(step6))


def test_agent_cmd_base_commands_match_non_interactive_invocations() -> None:
    """With no config, `doit agent_cmd` must return today's invocation for every CLI (#1150)."""
    from tools.doit.agent_cmd import BASE_COMMANDS, build_command

    expected = {
        ("agy" if k == "antigravity" else k): v for k, v in NON_INTERACTIVE_INVOCATIONS.items()
    }
    assert expected == BASE_COMMANDS
    assert {cli: build_command(cli) for cli in BASE_COMMANDS} == expected


@pytest.mark.parametrize("action", REVIEW_ACTIONS)
def test_bridge_files_resolve_through_agent_cmd(action: str) -> None:
    """Every cross-agent bridge file for *action* resolves its model with `doit agent_cmd`."""
    missing = [
        f"{source}->{target}/{action}: {path.relative_to(REPO_ROOT)}"
        for (source, target), path in _bridge_files(action).items()
        if not path.is_file() or "doit agent_cmd --role=" not in path.read_text(encoding="utf-8")
    ]
    assert not missing, f"these bridge files do not call `doit agent_cmd --role=`: {missing}"


def test_multi_agent_and_implement_issue_resolve_through_agent_cmd() -> None:
    """`multi-*` and `implement-issue` resolve roles with `doit agent_cmd --role=`."""
    files = {**MULTI_AGENT_FILES, "implement-issue": IMPLEMENT_ISSUE_FILE}
    missing = [
        name
        for name, path in files.items()
        if "doit agent_cmd --role=" not in path.read_text(encoding="utf-8")
    ]
    assert not missing, f"these skills do not call `doit agent_cmd --role=`: {missing}"

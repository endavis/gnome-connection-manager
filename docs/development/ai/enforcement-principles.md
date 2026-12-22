---
title: AI Enforcement Principles
description: How we enforce AI agent behavior in code and settings
audience:
  - contributors
  - ai-agents
tags:
  - ai
  - enforcement
  - hooks
---

# AI Enforcement Principles

## Core Principle

> **All processes are enforced in code or settings as much as possible.**

AI agents do not follow `AGENTS.md` consistently. Instructions alone are insufficient for reliable behavior - enforcement must be automated.

### Why Instructions Alone Are Insufficient

Even when `AGENTS.md` explicitly states "use `doit pr_create` instead of `gh pr create`", AI agents frequently ignore this guidance. The reasons include:

- **Context window limitations**: Instructions may fall out of context during long conversations
- **Training data bias**: Models default to commonly-used patterns from their training
- **Ambiguous interpretation**: Agents may rationalize exceptions ("this is just a quick fix")
- **No consequences**: Without enforcement, violations go unnoticed

**Solution**: Shift from "tell the agent what to do" to "prevent the agent from doing the wrong thing."

That shift is never complete. Rationalizations like "the user probably wants me to proceed" or "it's just documentation, so tests aren't needed" have no command to intercept, so they stay instruction-side. `AGENTS.md` carries the concrete list —
[Examples: Prohibited vs. Correct Reasoning](https://github.com/endavis/pyproject-template/blob/main/AGENTS.md#examples-prohibited-vs-correct-reasoning)
— which is this document's complement, not a duplicate of it: this page covers what can be
enforced, that section covers what cannot.

## Enforcement Options

Listed in order of preference:

### 1. GitHub Repository Settings (Most Universal)

GitHub-level enforcement applies to **all** contributors - humans and AI agents alike. This is the strongest form of enforcement because it cannot be bypassed locally.

**Branch Rulesets** (Settings → Rules → Rulesets):
- Require pull request before merging
- Require status checks to pass (`ci-complete`, `require-label`)
- Require linear history (no merge commits)
- Restrict force pushes and deletions
- Require signed commits

**Example**: Required status checks ensure CI passes before merge:
```
Branch protection for 'main':
├─ Require status checks: ci-complete, require-label
├─ Require branches to be up to date
└─ Restrict who can push: (none - all changes via PR)
```

Use GitHub settings when:
- The rule applies to all contributors (not just AI)
- You need server-side enforcement that can't be bypassed
- The rule maps to a GitHub-native feature

### 2. Pre-commit Hooks (Local Git Enforcement)

Pre-commit hooks run locally before commits are created. They enforce rules for all local development but can be bypassed with `--no-verify` (which AI hooks block).

**Example**: Branch naming and commit message enforcement (`.pre-commit-config.yaml`):
```yaml
- repo: local
  hooks:
    - id: no-commit-to-main
      name: Prevent commits to main branch
      entry: bash -c 'if [[ "$(git branch --show-current)" == "main" ]]; then exit 1; fi'
      language: system

- repo: https://github.com/compilerla/conventional-pre-commit
  hooks:
    - id: conventional-pre-commit
      stages: [commit-msg]
```

Use pre-commit hooks when:
- The rule should apply to all local development
- Immediate feedback is valuable (before push)
- The rule can be expressed as a file or commit check

### 3. AI Agent Hooks (PreToolUse/BeforeTool)

Hooks intercept AI tool calls before execution, allowing custom logic to block dangerous patterns. Use when:
- You need to block AI-specific behaviors
- You need pattern matching (not just exact commands)
- You need context-aware decisions (e.g., checking current git branch)

**Example**: Block dangerous commands (`.claude/settings.json`):

```json
{
  "hooks": {
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [
          {
            "type": "command",
            "command": "sh \"$CLAUDE_PROJECT_DIR/tools/hooks/ai/block-dangerous-commands.sh\" || exit 2"
          }
        ]
      }
    ]
  }
}
```

See [AI Command Blocking](command-blocking.md) for implementation details.

### 4. AI Agent Settings (Allowlists/Denylists)

Settings-based enforcement in agent config files:
- Is declarative and version-controlled
- Works across AI tools that support the setting format
- Requires no custom code

**Example**: Codex CLI environment policy (`.codex/config.toml`):

```toml
approval_policy = "on-request"

[shell_environment_policy]
inherit = "core"
include_only = [
    "PATH",
    "HOME",
    "USER",
    "UV_CACHE_DIR",
    "VIRTUAL_ENV",
    "PYTHONPATH",
]
```

`include_only` implicitly withholds any environment variable not on the list — including secrets
the agent has no reason to read. `approval_policy = "on-request"` (also in that file) lets the model
decide when to ask for approval; it is not a deny list and blocks nothing by pattern.

### 5. Agent-Specific Configuration (Last Resort)

When hooks aren't available for a particular agent, fall back to agent-specific configuration files. This is the least maintainable because:
- Each agent requires separate configuration
- Patterns may need different syntax per agent
- Changes must be replicated across all agent configs

**Example**: Codex CLI command rules (`.codex/rules/gh.rules`):

```text
prefix_rule(pattern=["gh", "pr", ["view", "diff", "checks", "list"]], decision="allow")
prefix_rule(pattern=["gh", "issue", ["view", "list"]], decision="allow")
```

These rules only **allow** read-only `gh` commands to run outside Codex's network-less sandbox. The
repository has no Codex deny rules; Codex blocks dangerous commands through the shared hook wired in
`.codex/config.toml` (see [AI Command Blocking](command-blocking.md)).

## Currently Enforced Processes

### By GitHub Repository Settings

| Rule | Setting | Effect |
|------|---------|--------|
| All changes via PR | Branch ruleset | Direct push to `main` blocked server-side |
| CI must pass | Required status check | Merge blocked until the `ci-complete` job succeeds |
| Merge gate label | Required status check | Merge blocked until the `require-label` job succeeds |
| Linear history | Branch ruleset | Merge commits rejected |

> **Note**: GitHub settings require repository admin access to configure. See Settings → Rules → Rulesets.
> New projects get this ruleset from `.github/repo-settings.toml` (see [GitHub Repository Settings](../github-repository-settings.md#branch-protection-rulesets)); this repository's own live settings are separate.

### By AI Agent Enforcement (Claude, Copilot, Codex, Antigravity)

These patterns are blocked across all AI agents. Claude and Copilot both use the shared hook at `tools/hooks/ai/block-dangerous-commands.py` (wired via `.claude/settings.json` and `.github/hooks/copilot-hooks.json` respectively). Codex uses the shared hook through `.codex/config.toml`; that file has no deny rules, so the hook is the only Codex block. Antigravity uses the shared hook through `.agents/hooks.json`, blocking via a stdout `{"decision":"deny"}` contract that holds even under `--dangerously-skip-permissions`.

| Pattern | Command | Claude | Copilot | Codex | Antigravity |
|---------|---------|--------|---------|-------|-------------|
| `--admin` flag | `gh pr merge --admin` | Hook | Hook | Hook | Hook |
| `--no-verify` flag | `git commit --no-verify`, `git push --no-verify` | Hook | Hook | Hook | Hook |
| `--hard` flag | `git reset --hard` | Hook | Hook | Hook | Hook |
| `rm -rf /` or `rm -rf ~` | Any shell | Hook | Hook | Hook | Hook |
| Recursive forced `rm` of `/`, the home directory or `.git` | Any shell | Hook | Hook | Hook | Hook |
| `git clean -f`, `git stash clear` | Any shell | Hook | Hook | Hook | Hook |
| `git commit -n`, `SKIP=<hook>` before `git commit` or `git push` | Any shell | Hook | Hook | Hook | Hook |
| `gh api -X PUT .../pulls/<n>/merge` | Any shell | Hook | Hook | Hook | Hook |
| `sudo rm` | Any shell | Hook | Hook | Hook | Hook |
| Force push to protected branch | `git push --force origin main` | Hook | Hook | Hook | Hook |
| Delete protected branch | `git push origin --delete main`, `git branch -D main` | Hook | Hook | Hook | Hook |
| Merge commit on protected branch | `git merge` (without `--ff-only`) on `main` | Hook | Hook | Hook | Hook |
| `gh pr create` | Use `doit pr_create` instead | Hook | Hook | Hook | Hook |
| `gh issue create` | Use `doit issue_create` instead | Hook | Hook | Hook | Hook |
| `uv add` | User runs manually | Hook | Hook | Hook | Hook |
| `doit release_create*` | User runs manually | Hook | Hook | Hook | Hook |
| Release publishing: version-tag push, `gh release create`, release workflow run, `cz bump`, `uv publish`, `twine upload`, `doit package_publish`, `doit release_bump` | User runs manually | Hook | Hook | Hook | Hook |

> **Note**: "Hook" = `block-dangerous-commands.py` through each agent's hook wiring.

### By Pre-commit Hooks (All Developers and Agents)

| Rule | Hook | Effect |
|------|------|--------|
| No commits to `main` | `no-commit-to-main` | Blocks commit with guidance message |
| Branch naming convention | `check-branch-name` | Requires `<type>/<issue#>-<description>` format |
| No local config files | `no-local-config` | Blocks `*.local` and `*.local.*` files (allows `*.local.example`) |
| Protect dynamic version | `protect-dynamic-version` | Blocks changes to `dynamic =` in pyproject.toml |
| Conventional commits | `conventional-pre-commit` | Requires `<type>: <subject>` format |
| Code formatting | `ruff-format` | Auto-fixes formatting issues |
| Linting | `ruff` | Auto-fixes linting issues |
| Type checking | `mypy` | Blocks commits with type errors |
| Security scan | `bandit` | Blocks commits with security issues |
| Spelling | `codespell` | Blocks commits with spelling errors |
| GitHub Actions linting | `actionlint` | Blocks commits with invalid workflow syntax |
| Private key detection | `detect-private-key` | Blocks commits containing secrets |
| Large file prevention | `check-added-large-files` | Blocks commits with large files |

### By GitHub Workflows (CI/CD)

| Rule | Workflow | Effect |
|------|----------|--------|
| All CI checks must pass | `ci.yml` | Required status check for merge |
| `ready-to-merge` label required | `merge-gate.yml` | Blocks merge without label |
| Full test matrix on merge | `ci.yml` | Runs all Python versions when labeled |
| Minimum test coverage | `ci.yml` + `pyproject.toml` | `fail_under` fails CI when coverage drops below the gate; `pyproject.toml` holds the current value |

### By Settings (Agent-Specific)

| Rule | Setting | Agent |
|------|---------|-------|
| Withhold environment variables not on the allow list | `.codex/config.toml` `[shell_environment_policy]` | Codex |

## Selecting an Enforcement Method

```
Does the rule apply to ALL contributors (humans + AI)?
├─ Yes
│  ├─ Can GitHub enforce it? (branch rules, status checks)
│  │  └─ Yes → Use GitHub settings (Option 1)
│  └─ Is it a commit/file check?
│     └─ Yes → Use pre-commit hooks (Option 2)
└─ No (AI-specific rule)
   ├─ Does it need pattern matching or context?
   │  └─ Yes → Use AI hooks (Option 3)
   └─ Can agent settings handle it?
      ├─ Yes → Use agent settings (Option 4)
      └─ No → Use agent-specific config (Option 5)
```

**Principles**:

| # | Principle | Description |
|---|-----------|-------------|
| 1 | Prefer universal enforcement | GitHub settings > pre-commit > AI hooks |
| 2 | Prefer shared enforcement | One hook for multiple agents is better than separate configs |
| 3 | Block by default | Allowlists are safer than denylists |
| 4 | Fail closed | If enforcement fails, block the action rather than allow it |
| 5 | Test enforcement | Hook tests run in CI via `doit code_check`; no manual step |

## Block and Redirect Pattern

When blocking a command, provide an approved alternative when possible. This project uses `doit` wrappers that enforce rules the raw commands don't:

| Blocked Command | Alternative | What the Alternative Enforces |
|-----------------|-------------|-------------------------------|
| `gh issue create` | `doit issue_create --type=<type>` | Issue template format, required sections, auto-labeling |
| `gh pr create` | `doit pr_create` | PR template format, proper description structure |
| `doit release_create` | User runs manually | Human approval for releases |
| `git push` of a version tag, `gh release create`, `uv publish`, `cz bump` and the other release commands | User runs manually | Human approval for releases |
| `uv add` | User runs manually | Human approval for new dependencies |

**Why wrappers instead of just blocking?**

1. **Enforces structure**: `doit issue_create` validates required sections, `doit pr_create` ensures proper format
2. **Reduces friction**: Agents can still complete tasks, just through compliant paths
3. **Consistent output**: All issues/PRs follow the same template regardless of who creates them
4. **Audit trail**: Wrapper can add metadata, logging, or additional checks

**When to use "user runs manually" instead of a wrapper:**

- High-consequence operations (releases, dependency changes)
- Operations that should be rare and deliberate
- When human judgment is required that can't be encoded in a wrapper

## TODO: Potential Future Enforcement

The following AGENTS.md rules are currently instruction-only and could benefit from automated enforcement:

### Low Priority / Difficult to Automate

| Rule | Current State | Why Difficult |
|------|---------------|---------------|
| "One logical change per commit" | Instruction only | Requires human judgment to define "logical." Conventional commits enforcement ensures message describes one change type. |
| "Stop on error" | Instruction only | Requires understanding agent intent |
| "Questions != Instructions" | Instruction only | Requires natural language understanding |
| "Summary before commit" | Instruction only | Requires conversation context analysis |
| "Pre-commit validation before staging" | Instruction only | Would require tracking agent's intended workflow |

## Related Documentation

- [AI Command Blocking](command-blocking.md) - Hook implementation details
- [AGENTS.md](../../../AGENTS.md) - Full AI agent instructions
- [AGENTS.md — Examples: Prohibited vs. Correct Reasoning](https://github.com/endavis/pyproject-template/blob/main/AGENTS.md#examples-prohibited-vs-correct-reasoning)
  - The instruction-side complement: rationalizations that no hook can intercept
- [AI Setup Guide](../AI_SETUP.md) - Setting up AI coding assistants

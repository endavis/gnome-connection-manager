---
name: security-triage
description: Use when `doit code_check`, `doit code_security` or `doit deps_audit` reports a bandit or pip-audit finding, or when asked to triage, fix or justify a security scan result. For each bandit finding, fixes the pattern when it can or justifies it with a per-ID `# nosec <ID>  # <reason>` — never a bare `# nosec` and never a new `[tool.bandit] skips` entry without asking. For each pip-audit finding, upgrades to a fixed version or assesses reachability, and stops to ask before accepting `--ignore-vuln`. Confirms the security extra is installed and the scanner actually ran before trusting a clean result, then validates with `doit code_check`.
---

# Security Triage

Triage a finding from `doit code_security` (bandit) or `doit deps_audit` (pip-audit): fixed, justified with a
named reason, or escalated to the user. Never silenced by a suppression nobody can account for.

The scanner to focus on, `bandit` or `pip-audit`, comes from the user's request or from the task
that needs it. If neither says, triage both.

Before Step 1, read `.github/CONTRIBUTING.md` and locate the "### Checks" section. It documents the
`security` extra both scanners need. This skill is the rest of the procedure: bandit's `# nosec`
convention and pip-audit's advisory handling were unwritten before it (#834).

## Instructions

### Step 1: Run both scanners

Run `doit code_security` and `doit deps_audit` (or `doit code_check`, which runs both along with everything else).

Both need the `security` extra. Without it they print an install hint and exit 0, a pass that
checked nothing. If you see the hint, run `doit install_dev` — never `uv sync --extra security`
alone, which syncs to exactly that extra and uninstalls the `dev` extra's tools `doit code_check` itself
needs — and run the task again. Triage nothing until you have seen a real scan.

A sample under `tmp/agents/<agent>/` is not a stand-in for the real file: `[tool.bandit]
exclude_dirs` in `pyproject.toml` excludes `tmp`, so a bandit run scoped to a repo-relative
`tmp/...` path reports zero findings regardless of what the sample contains. That is a second way
to get a clean result you have not earned — triage the finding against the real flagged file, under `src/`, `tools/` or
`bootstrap.py`.

### Step 2: Triage a bandit finding

For each finding bandit reports:

1. **Fix it**, if the pattern can go: list-form `subprocess` arguments instead of a string with
   `shell=True`, `yaml.safe_load` instead of `yaml.load`, a validated path instead of an unvalidated
   one.
2. **Justify it**, if the flagged code is safe: add `# nosec <ID>  # <reason>`, naming only the test
   IDs bandit reported on that line. A per-ID suppression is precise — `# nosec B602` clears only
   B602, and bandit still reports every other test ID on that line. **Never a bare `# nosec`.** It
   silences every finding on the line, not only the one you meant to justify.
3. **Stop and ask before adding a new `skips` entry.** `[tool.bandit] skips` in `pyproject.toml`
   disables a test repository-wide, for every file, not just the line in front of you.

### Step 3: Triage a pip-audit finding

For each vulnerability pip-audit reports:

1. **Locate it.** pip-audit audits the whole environment, so most findings are transitive, not a
   `pyproject.toml` entry. Check `[project] dependencies` and the `dev`/`security` extras for the
   package first. If it is not there, run `uv tree --invert --package <package>` to see what pulls
   it in.
2. **Direct dependency, fixed version exists:** hand the user the exact command for the table it is
   already in — `uv add "<package>>=<fixed version>"` for `[project] dependencies`,
   `uv add --optional dev "<package>>=<fixed version>"` for the `dev` extra, or
   `uv add --optional security "<package>>=<fixed version>"` for the `security` extra, matching
   `add-dependency`'s placement table. You cannot run this yourself; the dangerous-command hook
   blocks `uv add` for every agent, the same as it does for a brand-new dependency. The wrong flag
   lands the package in the wrong table — a `dev` or `security` package with no flag becomes a
   runtime dependency.
3. **Transitive dependency, fixed version exists:** run `uv lock --upgrade-package <package>`
   yourself — the hook does not block `uv lock`, and unlike `uv add` it changes `uv.lock` alone,
   adding no new dependency. Confirm with `git diff uv.lock` that the fixed version landed. If a
   parent's own constraint blocks the fix, stop and report it. Never add the transitive package as
   a new direct dependency just to force its version — that is a new dependency, and it goes
   through `add-dependency`.
4. If no fixed version exists at all, **assess reachability**: does this project actually call the
   vulnerable code path, or is the package present only for a feature this project does not use?
5. **Stop and ask before ignoring a pip-audit advisory.** Adding `--ignore-vuln` to `doit deps_audit` is
   the user's decision, not yours to make by editing `tools/doit/security.py`.

### Step 4: Validate

Run `doit code_check`. Stop at the first failure and report it. Never edit a test to make it pass, and
never weaken a bandit or pip-audit finding just to get a clean run — an unjustified suppression is
the same shortcut this check exists to catch.

### Step 5: Record

The reason for every `# nosec`, every accepted advisory, and every pip-audit upgrade belongs in the
PR description, not only in this conversation: which finding, why it is safe or fixed, whether
Step 3 upgraded a direct or a transitive package, and what Step 2 or Step 3 ruled out. A reviewer
should not have to re-run the scanner to find out why the project still trips a bandit test or
still depends on a package with an open advisory. Before posting pasted output or a log excerpt in an issue, pull request or comment, remove tokens, private paths, host names, e-mail addresses and private project names.

The reason for a `# nosec`, or for accepting an advisory of a public package, stays in the pull
request. A finding about this project's own code or tooling that is not fixed goes the private way,
never a public issue or pull request: file a private draft security advisory, as
[AGENTS.md — Contribution Workflow](../../../AGENTS.md#contribution-workflow) and
[SECURITY.md](../../../.github/SECURITY.md) describe.

When the task is done, return to the `implement-issue` run, or commit and open a PR per
`.github/CONTRIBUTING.md` — either way, make sure the PR body carries this record.

## Notes

- Keep the reason out of the ID list. Bandit reads every word between `nosec` and the next `#` as
  a candidate test ID, so `# nosec B404 - reason words` prints a `Test in comment` warning per
  word. A second `#` ends the list: `# nosec B404  # reason words`. Keep reasons short.
- Never name an ID listed in `[tool.bandit] skips` in a `# nosec`: bandit never runs that test, so
  the comment is dead text. Delete the whole comment.
- Never put a `# nosec` in a file bandit never reads, as `[tool.bandit] exclude_dirs` lists the
  top-level `tests/` and `examples/` directories, anchored as `tests/*` because bandit
  substring-matches a bare name: nothing there is scanned, so the comment suppresses nothing.
- Remove a `# nosec` when bandit prints `nosec encountered (<ID>), but no failed test`: it
  suppresses nothing, either because the code no longer matches the test or because the comment is
  on a different line from the one bandit reports. Move it to that line, or delete it.
  `tests/test_security_triage_skill.py` fails on this warning.
- Write scratch files to `tmp/agents/<agent>/` with the issue number in the name, and delete them
  when the task is done.

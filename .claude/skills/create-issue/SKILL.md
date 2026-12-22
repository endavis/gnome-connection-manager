---
name: create-issue
description: Use when the user asks you to file, open or create an issue, or when you decide to file one yourself mid-task, for example after a review finding or a bug you will not fix in this change. Searches for a duplicate, picks the type, stops on a security finding, fills the issue template skeleton from `doit issue_create --print-template`, writes a conventional title and files with `doit issue_create --body-file`. Never runs `gh issue create`.
---

# Create an Issue

File an issue that passes `doit issue_create` validation the first time, by reading the issue
template before writing the body.

## When to use

- The user asks you to file, open or create an issue.
- You decide to file one yourself while working, for example for a review finding or a follow-up
  that is out of scope for the current change.

Not for a bug in template-shipped tooling in a project made from the template; use
`report-template-bug`.

## Instructions

### Step 1: Search for a duplicate

```bash
gh issue list --search "<keywords>" --state all
```

If an issue already covers it, comment on that issue (ask the user to confirm) instead of filing a
new one.

### Step 2: Pick the type and screen for security

Pick one type: `feat`, `fix`, `refactor`, `docs` or `chore`.

If the issue is a security finding (a vulnerability, a bypass, an injection, a leaked secret),
never file it publicly. Stop and follow the private advisory path in `.github/SECURITY.md`.

### Step 3: Fill in the template

Print the skeleton for the type and write the filled-in body to
`tmp/agents/<agent>/issue-<context>.md`, where `<context>` names the task so concurrent runs do
not collide:

```bash
uv run doit issue_create --type=<type> --print-template
```

Fill in every required section. State only what you have verified; a claim needs its command and
output (the `verified-claims` rule). Before posting pasted output or a log excerpt in an issue, pull request or comment, remove tokens, private paths, host names, e-mail addresses and private project names.

### Step 4: Write the title

Use `<type>: <subject>` or `<type>(<scope>): <subject>`, with the same type as Step 2.

### Step 5: File it

```bash
uv run doit issue_create --type=<type> --title="<type>: <subject>" --body-file=tmp/agents/<agent>/issue-<context>.md
```

If validation fails, fix the body and run it again: do not file by hand. Report the issue number
and URL, then delete the file you wrote under `tmp/agents/<agent>/`.

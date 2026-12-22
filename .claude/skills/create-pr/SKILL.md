---
name: create-pr
description: Use when a branch is pushed and a pull request must be opened for it, whether the user says "open a PR", "create the PR" or "create-pr", or implement-issue or implement-issues reaches its PR step. Refuses main, finds the issue number, rebases on origin/main only when behind, pushes, writes the PR body from the PR template with Addresses #N, opens it with doit pr_create and deletes the temp file. Never adds the ready-to-merge label, merges or closes the issue.
---

# Create PR

Open the pull request for the current branch. The PR body is written by hand from the template
that `doit pr_create` carries, so every PR has the same structure. Invoking this skill is consent
to push the branch and open its PR. It is not consent to add `ready-to-merge`, merge or close the
issue.

## Instructions

Run from the branch's worktree (or the checkout that has the branch). Use `uv run` for `doit`.

### Step 1: Refuse main and find the issue

```bash
git branch --show-current
```

Stop if the branch is `main`: a PR is never opened from it. Take the issue number `<n>` from the
branch name (`<type>/<n>-<short-description>`), from the user's message, or from the commit
messages (`git log origin/main..HEAD`). If none is clear, ask.

### Step 2: Rebase only when behind

```bash
git fetch origin main
git merge-base --is-ancestor origin/main HEAD
```

If the check succeeds, skip the rebase. Otherwise `git rebase origin/main`. Resolve a conflict
only when the resolution keeps both sides' changes unaltered; any other conflict gets
`git rebase --abort` and a stop that asks the user.

### Step 3: Push

```bash
git push -u origin <branch>
```

After a rebase use `git push --force-with-lease origin <branch>`, always naming the branch.

### Step 4: Write the PR body

```bash
uv run doit pr_create --print-template
```

`doit` prints a banner line before the template, so never redirect this output into the body
file. Read the output and write the body file by hand to `tmp/agents/<host>/pr-body-issue-<n>.md`
(`<host>` is `claude`, `codex`, `copilot` or `antigravity`). The body:

- follows the template's structure, with every section filled in
- includes `Addresses #<n>`
- has the checklist items checked only when they are true
- has any pasted output cleaned first. Before posting pasted output or a log excerpt in an issue, pull request or comment, remove tokens, private paths, host names, e-mail addresses and private project names.
- ends with the host's attribution footer, when the host defines one

### Step 5: Open the PR

```bash
uv run doit pr_create --title="<type>: <subject>" --body-file=tmp/agents/<host>/pr-body-issue-<n>.md
```

The title follows the commit format in `.github/CONTRIBUTING.md`. Then delete the body file:

```bash
rm tmp/agents/<host>/pr-body-issue-<n>.md
```

Report the PR URL.

## Ask-first / stop

Stop and report, never work around it, when the branch is `main`, a rebase conflict needs a
judgment, a push is rejected, or `doit pr_create` refuses or errors. Ask the user how to proceed.

## Never

- Never add the `ready-to-merge` label or edit the PR's labels.
- Never merge the PR or close the issue; those remain the user's, through `merge-pr`.
- Never use `--admin`, `--force` or `--no-verify`, or any other flag that overrides a block; `--force-with-lease` on your own PR branch after a rebase is the documented update, not an override.
- Never open a PR from `main`.

## Output format

Report:

- the PR URL
- whether the branch was rebased
- the issue it addresses

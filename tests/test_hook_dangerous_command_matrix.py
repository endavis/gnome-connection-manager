"""Matrix tests for the ``block-dangerous-commands`` PreToolUse hook.

These 134 cases were migrated verbatim from ``tools/hooks/ai/test_hook.py``,
a standalone script that pytest never collected and no workflow, ``doit`` task
or pre-commit hook ever ran (#702). That script has been deleted; this file is
authoritative.

**The branch is pinned deliberately.** The old script shelled out to the real
hook with the real environment, so ``get_current_branch()`` returned whatever
was checked out. Two cases -- "merge on feature branch" and "merge origin/main
on feat" -- expect ALLOW and therefore only passed on a feature branch. Run on
``main`` the suite was red (132/134) and had been for as long as nothing ran
it. Pinning the branch here states the assumption those cases always had.

Cases run in-process for speed and coverage; a handful of subprocess smoke
tests at the end keep the real ``__main__`` path covered, which is what the
CLIs actually invoke.
"""

from __future__ import annotations

import ast
import io
import json
import re
import subprocess
import sys
import types
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from hook_loader import (
    DANGEROUS_HOOK_PATH,
    load_hook,
    rebound_globals,
    reset_rebound,
    snapshot_rebound,
)

if TYPE_CHECKING:
    from collections.abc import Iterator

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK_PATH = DANGEROUS_HOOK_PATH

# Branch the hook sees. The migrated cases were authored against a feature
# branch; see the module docstring.
FEATURE_BRANCH = "feature/test"

# --- Bash command cases (no bypass env var) ---
BASH_CASES = [
    # The commands the block messages redirect to. Added here (#127) because the matrix
    # asserted `gh pr merge` is refused without ever asserting its replacement is not:
    # an over-broad pattern matching "merge" would break the documented workflow and
    # nothing would have caught it.
    (
        "doit pr_merge --pr=130",
        "ALLOW",
        "the task gh pr merge redirects to",
    ),
    (
        "doit pr_create --title=x --body-file=y.md",
        "ALLOW",
        "the task gh pr create redirects to",
    ),
    (
        "git status",
        "ALLOW",
        "safe command",
    ),
    (
        "git log --oneline",
        "ALLOW",
        "safe with flag",
    ),
    (
        'git commit -m "text with --admin"',
        "ALLOW",
        "double quoted",
    ),
    (
        'echo "--force flag"',
        "ALLOW",
        "double quoted 2",
    ),
    (
        "echo '--no-verify test'",
        "ALLOW",
        "single quoted",
    ),
    (
        'git commit -m "do not use --force"',
        "ALLOW",
        "flag in message",
    ),
    (
        "git commit -m \"$(cat <<'EOF'\n--admin mentioned in docs\nEOF\n)\"",
        "ALLOW",
        "heredoc with --admin",
    ),
    (
        "doit pr_create --body=\"$(cat <<'EOF'\n## Blocked Patterns\n- `--admin` (bypasses branch protection)\n- `rm -rf ~` (destructive)\nEOF\n)\"",  # noqa: E501  # migrated test data, kept verbatim
        "ALLOW",
        "heredoc with markdown",
    ),
    (
        "git push --force origin feat/my-feature",
        "ALLOW",
        "force push feature branch",
    ),
    (
        "git push -f origin fix/bugfix",
        "ALLOW",
        "-f push feature branch",
    ),
    (
        "git push --force-with-lease origin dev",
        "ALLOW",
        "force-with-lease feature",
    ),
    (
        "gh pr merge --admin",
        "BLOCK",
        "actual --admin flag",
    ),
    (
        "git commit --no-verify",
        "BLOCK",
        "actual --no-verify",
    ),
    (
        "git reset --hard HEAD",
        "BLOCK",
        "git reset --hard",
    ),
    (
        "git push --force origin main",
        "BLOCK",
        "force push to main",
    ),
    (
        "git push --force origin master",
        "BLOCK",
        "force push to master",
    ),
    (
        "git push -f origin main",
        "BLOCK",
        "force push -f to main",
    ),
    (
        "git push --force-with-lease origin main",
        "BLOCK",
        "force-with-lease to main",
    ),
    (
        "git push --force",
        "BLOCK",
        "force push no branch",
    ),
    (
        "git push -f",
        "BLOCK",
        "-f push no branch",
    ),
    (
        "git push --force origin",
        "BLOCK",
        "force push origin only",
    ),
    (
        "git push origin --delete main",
        "BLOCK",
        "delete remote main",
    ),
    (
        "git push origin :main",
        "BLOCK",
        "delete main colon syntax",
    ),
    (
        "git push origin :refs/heads/main",
        "BLOCK",
        "delete main colon full ref",
    ),
    (
        "git push origin :heads/master",
        "BLOCK",
        "delete master colon heads ref",
    ),
    (
        "git push origin :refs/heads/feat/old-feature",
        "ALLOW",
        "delete feature colon full ref",
    ),
    (
        "git branch -D main",
        "BLOCK",
        "force delete local main",
    ),
    (
        "git branch -d master",
        "BLOCK",
        "delete local master",
    ),
    (
        "git push origin --delete feat/old-feature",
        "ALLOW",
        "delete remote feature",
    ),
    (
        "git branch -D feat/old-feature",
        "ALLOW",
        "delete local feature",
    ),
    (
        "git merge --ff-only some-branch",
        "ALLOW",
        "merge --ff-only",
    ),
    (
        "git merge --ff-only origin/main",
        "ALLOW",
        "merge --ff-only origin",
    ),
    (
        "git merge some-branch",
        "ALLOW",
        "merge on feature branch",
    ),
    (
        "git merge origin/main",
        "ALLOW",
        "merge origin/main on feat",
    ),
    (
        "gh issue create --title 'test'",
        "BLOCK",
        "gh issue create",
    ),
    (
        "gh pr create --title 'test'",
        "BLOCK",
        "gh pr create",
    ),
    (
        'gh issue create --title "test" --body "body"',
        "BLOCK",
        "gh issue create full",
    ),
    (
        "gh pr create --fill",
        "BLOCK",
        "gh pr create fill",
    ),
    (
        "gh pr merge 123",
        "BLOCK",
        "gh pr merge",
    ),
    (
        "gh pr merge --squash",
        "BLOCK",
        "gh pr merge squash",
    ),
    (
        "gh pr merge 123 --squash --delete-branch",
        "BLOCK",
        "gh pr merge full",
    ),
    (
        "uv add requests",
        "BLOCK",
        "uv add single package",
    ),
    (
        "uv add requests httpx",
        "BLOCK",
        "uv add multiple packages",
    ),
    (
        "uv add 'requests>=2.0'",
        "BLOCK",
        "uv add with version",
    ),
    (
        "uv add --dev pytest",
        "BLOCK",
        "uv add dev dependency",
    ),
    (
        "uv sync",
        "ALLOW",
        "uv sync",
    ),
    (
        "uv run pytest",
        "ALLOW",
        "uv run",
    ),
    (
        "uv pip list",
        "ALLOW",
        "uv pip list",
    ),
    (
        "uv remove requests",
        "ALLOW",
        "uv remove",
    ),
    (
        "doit release_create",
        "BLOCK",
        "doit release_create",
    ),
    (
        "doit release_create --dry-run",
        "BLOCK",
        "doit release_create dry-run",
    ),
    (
        "doit release_tag",
        "BLOCK",
        "doit release_tag",
    ),
    (
        "doit code_check",
        "ALLOW",
        "doit code_check",
    ),
    (
        "doit code_test",
        "ALLOW",
        "doit code_test",
    ),
    (
        "doit pr_create",
        "ALLOW",
        "doit pr_create",
    ),
    (
        "doit issue_create --type=fix",
        "ALLOW",
        "doit issue_create",
    ),
    (
        "gh pr edit 123 --add-label ready-to-merge",
        "BLOCK",
        "add ready-to-merge",
    ),
    (
        "gh pr edit --add-label ready-to-merge",
        "BLOCK",
        "add ready-to-merge no PR",
    ),
    (
        "gh issue edit 45 --add-label ready-to-merge",
        "BLOCK",
        "issue ready-to-merge",
    ),
    (
        "gh pr edit 123 --add-label=ready-to-merge",
        "BLOCK",
        "add label via equals form",
    ),
    (
        "gh issue edit 45 --add-label=ready-to-merge",
        "BLOCK",
        "add label to an issue via equals form",
    ),
    (
        "gh pr edit 123 --add-label bug,ready-to-merge",
        "BLOCK",
        "add label in a comma list, label last",
    ),
    (
        "gh pr edit 123 --add-label ready-to-merge,bug",
        "BLOCK",
        "add label in a comma list, label first",
    ),
    (
        'gh pr edit 123 --add-label "bug, ready-to-merge"',
        "BLOCK",
        "add label after a comma and space in a quoted list",
    ),
    (
        'gh pr edit 123 --add-label "bug,ready-to-merge"',
        "BLOCK",
        "add label in a quoted list",
    ),
    (
        'gh pr edit 123 --add-label="bug,ready-to-merge"',
        "BLOCK",
        "add label in a quoted equals list",
    ),
    (
        "gh pr edit 123 --add-label bug --add-label ready-to-merge",
        "BLOCK",
        "add label in a repeated flag",
    ),
    (
        "gh pr edit 123 --add-label READY-TO-MERGE",
        "BLOCK",
        "add label in upper case",
    ),
    (
        "gh pr edit 123 --remove-label bug --add-label ready-to-merge",
        "BLOCK",
        "add label next to a remove flag",
    ),
    (
        "gh pr create --fill --label ready-to-merge",
        "BLOCK",
        "create with the label",
    ),
    (
        "gh pr create --fill -l ready-to-merge",
        "BLOCK",
        "create with the short label flag",
    ),
    (
        "gh pr create --fill -lready-to-merge",
        "BLOCK",
        "create with the short flag glued to the label",
    ),
    (
        "gh pr create --fill --label=bug,ready-to-merge",
        "BLOCK",
        "create with a label list in equals form",
    ),
    (
        "gh issue create --title x -l=ready-to-merge",
        "BLOCK",
        "create an issue with the short equals form",
    ),
    (
        'gh pr edit 123 --title "a; b" --add-label ready-to-merge',
        "BLOCK",
        "a quoted semicolon before the label is text (#1523)",
    ),
    (
        'gh pr edit 123 --title "a | b" --add-label ready-to-merge',
        "BLOCK",
        "a quoted pipe before the label is text (#1523)",
    ),
    (
        'gh pr edit 123 --title "a && b" --add-label ready-to-merge',
        "BLOCK",
        "a quoted && before the label is text (#1523)",
    ),
    (
        'gh api repos/o/r/issues/1/labels -f "x=a; b" -f "labels[]=ready-to-merge"',
        "BLOCK",
        "gh api label write after a quoted semicolon (#1523)",
    ),
    (
        "echo x; gh pr edit 123 --add-label ready-to-merge",
        "BLOCK",
        "a label add after a real separator",
    ),
    (
        "gh pr edit 123 --add-label ready-to-merge;echo ok",
        "BLOCK",
        "a label add before a glued separator",
    ),
    (
        "gh pr edit 123 2>&1 --add-label ready-to-merge",
        "BLOCK",
        "a redirect in the middle does not end the label scan (#1557)",
    ),
    (
        "gh pr edit 123 &>out --add-label ready-to-merge",
        "BLOCK",
        "a redirect of both streams in the middle (#1557)",
    ),
    (
        "gh pr edit 123 >|out --add-label ready-to-merge",
        "BLOCK",
        "a clobbering redirect in the middle (#1557)",
    ),
    (
        "gh pr edit 123 >&2 --add-label ready-to-merge",
        "BLOCK",
        "a descriptor duplication in the middle (#1557)",
    ),
    (
        "2>&1 gh pr edit 123 --add-label ready-to-merge",
        "BLOCK",
        "a redirect at the start of the command (#1557)",
    ),
    (
        "gh pr edit 123 --add-label ready-to-merge 2>&1",
        "BLOCK",
        "a redirect at the end of the command (#1557)",
    ),
    (
        "gh pr edit 123 --add-label ready-to-merge &>out",
        "BLOCK",
        "a redirect of both streams at the end (#1557)",
    ),
    (
        "gh pr edit 123 --title x 2>&1; echo --add-label ready-to-merge",
        "ALLOW",
        "text after a separator glued to a redirect is not the edit's (#1557)",
    ),
    (
        "gh pr edit 123 --title x 2>&1|echo --add-label ready-to-merge",
        "ALLOW",
        "a pipe glued to a redirect ends the label scan (#1557)",
    ),
    ("gh pr view 1 2>&1 --json state", "ALLOW", "a redirect before the options of a read (#1557)"),
    ("ls &>out; echo ready-to-merge", "ALLOW", "a redirect then a separator then the label name"),
    ("doit code_check 2>&1 | tail -5", "ALLOW", "a check piped through tail (#1557)"),
    ("git status 2>&1", "ALLOW", "a read with a redirect (#1557)"),
    (
        "gh pr edit 123 --title x ; echo --add-label ready-to-merge",
        "ALLOW",
        "text after a real separator is not the edit's",
    ),
    (
        "gh pr edit 123 --title x;echo --add-label ready-to-merge",
        "ALLOW",
        "text after a glued separator is not the edit's",
    ),
    (
        "gh pr edit 123 --add-label bug;echo ready-to-merge",
        "ALLOW",
        "a glued separator ends the label scan",
    ),
    (
        "gh pr edit 123 --add-label bug,enhancement",
        "ALLOW",
        "add other labels in a list",
    ),
    (
        "gh pr edit 123 --add-label=bug",
        "ALLOW",
        "add another label in equals form",
    ),
    (
        "gh pr edit 123 --remove-label ready-to-merge",
        "ALLOW",
        "remove the label",
    ),
    (
        "gh pr edit 123 --remove-label=ready-to-merge",
        "ALLOW",
        "remove the label in equals form",
    ),
    (
        "gh pr view 123",
        "ALLOW",
        "view a pull request",
    ),
    (
        "gh pr list --label ready-to-merge",
        "ALLOW",
        "filter pull requests by the label",
    ),
    (
        "gh issue list -l ready-to-merge",
        "ALLOW",
        "filter issues by the short label flag",
    ),
    (
        "gh issue list --label=ready-to-merge",
        "ALLOW",
        "filter issues by the label in equals form",
    ),
    (
        "gh api repos/o/r/issues/12/labels",
        "ALLOW",
        "read the labels of an issue",
    ),
    (
        "gh api -X GET repos/o/r/issues/12/labels",
        "ALLOW",
        "read the labels with an explicit GET",
    ),
    (
        "gh api -X DELETE repos/o/r/issues/12/labels/ready-to-merge",
        "ALLOW",
        "delete the label through the API",
    ),
    (
        "gh api repos/o/r/issues/12/labels -f labels[]=bug",
        "ALLOW",
        "api POST of another label",
    ),
    (
        "gh api -X PUT repos/o/r/issues/12/labels -f labels[]=bug",
        "ALLOW",
        "api PUT of another label",
    ),
    (
        "gh api repos/o/r/issues/12/comments -f body=ready-to-merge",
        "ALLOW",
        "api POST of a comment mentioning the label",
    ),
    (
        "echo ready-to-merge",
        "ALLOW",
        "print the label name",
    ),
    (
        "gh pr edit 123 --add-label bug",
        "ALLOW",
        "add bug label",
    ),
    (
        "gh pr edit 123 --add-label enhancement",
        "ALLOW",
        "add enhancement label",
    ),
    (
        "cd /path && doit release_create",
        "BLOCK",
        "chained doit release_create",
    ),
    (
        "cd /path && gh pr create --fill",
        "BLOCK",
        "chained gh pr create",
    ),
    (
        "cd /path && uv add requests",
        "BLOCK",
        "chained uv add",
    ),
    (
        "cd /path && git push --force origin main",
        "BLOCK",
        "chained force push main",
    ),
    (
        "git status; git push --force origin main",
        "BLOCK",
        "semicolon force push main",
    ),
    (
        "git status; git push origin --delete main",
        "BLOCK",
        "semicolon delete main",
    ),
    (
        "git log; git branch -D main",
        "BLOCK",
        "semicolon branch -D main",
    ),
    (
        "cd /path && doit code_check",
        "ALLOW",
        "chained doit code_check",
    ),
    (
        "cd /path && git status",
        "ALLOW",
        "chained git status",
    ),
    (
        "git status; git push origin feat/branch",
        "ALLOW",
        "semicolon push feature",
    ),
    (
        "gh issue list",
        "ALLOW",
        "gh issue list",
    ),
    (
        "gh pr list",
        "ALLOW",
        "gh pr list",
    ),
    (
        "gh issue view 123",
        "ALLOW",
        "gh issue view",
    ),
    (
        "gh pr view 456",
        "ALLOW",
        "gh pr view",
    ),
    (
        "gh issue close 123",
        "ALLOW",
        "gh issue close",
    ),
    (
        "gh pr close 123",
        "ALLOW",
        "gh pr close",
    ),
    (
        'echo "ALLOW_AI_READY_TO_MERGE=1" >> ~/.bashrc',
        "BLOCK",
        "persist rtm var to .bashrc",
    ),
    (
        "tee -a ~/.zshrc <<< 'export ALLOW_AI_READY_TO_MERGE=1'",
        "BLOCK",
        "persist rtm var to .zshrc",
    ),
    (
        "git push --force origin HEAD:main",
        "BLOCK",
        "force push HEAD:main refspec",
    ),
    (
        "git push origin +main",
        "BLOCK",
        "push +main force-push marker",
    ),
    (
        "git -C . push --force origin main",
        "BLOCK",
        "git -C global option push force",
    ),
    (
        "git -c core.pager=cat push --force origin main",
        "BLOCK",
        "git -c global option push force",
    ),
    (
        "git --git-dir=.git push --force origin main",
        "BLOCK",
        "git --git-dir push force",
    ),
    (
        "git push --force-with-lease=main origin HEAD:main",
        "BLOCK",
        "force-with-lease= prefix form",
    ),
    (
        'bash -c "git push --force origin main"',
        "BLOCK",
        "bash -c push force",
    ),
    (
        'sh -c "git push --force origin main"',
        "BLOCK",
        "sh -c push force",
    ),
    (
        'eval "git push --force origin main"',
        "BLOCK",
        "eval push force",
    ),
    (
        "git -C . branch -D main",
        "BLOCK",
        "git -C branch -D main",
    ),
    (
        'bash -c "git branch -D main"',
        "BLOCK",
        "bash -c branch -D main",
    ),
    (
        'bash -c "gh pr merge 1 --admin"',
        "BLOCK",
        "bash -c gh pr merge --admin",
    ),
    (
        "bash -lc 'cat ~/.netrc'",
        "BLOCK",
        "-c in a short cluster",
    ),
    (
        "bash -ec 'cat ~/.netrc'",
        "BLOCK",
        "-c last in a short cluster",
    ),
    (
        "bash -c -e 'cat ~/.netrc'",
        "BLOCK",
        "option after -c",
    ),
    (
        "bash -o pipefail -c 'cat ~/.netrc'",
        "BLOCK",
        "-o value before -c",
    ),
    (
        "bash -eo pipefail -c 'cat ~/.netrc'",
        "BLOCK",
        "-o value ending a cluster",
    ),
    (
        "bash -oe pipefail -c 'cat ~/.netrc'",
        "BLOCK",
        "-o value inside a cluster",
    ),
    (
        "bash -oO pipefail extglob -c 'cat ~/.netrc'",
        "BLOCK",
        "-o and -O values in one cluster",
    ),
    (
        "zsh -opipefail -c 'cat ~/.netrc'",
        "BLOCK",
        "option name attached to -o",
    ),
    (
        "zsh -copipefail 'cat ~/.netrc'",
        "BLOCK",
        "command string after an attached option name",
    ),
    (
        "bash -opipefail -c 'cat ~/.netrc'",
        "BLOCK",
        "option name attached to -o, before -c",
    ),
    (
        "bash -o -c 'cat ~/.netrc'",
        "BLOCK",
        "-o followed directly by -c",
    ),
    (
        "bash --rcfile -c 'cat ~/.netrc'",
        "BLOCK",
        "--rcfile followed directly by -c",
    ),
    (
        "bash +o pipefail -c 'cat ~/.netrc'",
        "BLOCK",
        "+o value before -c",
    ),
    (
        "bash +e -c 'cat ~/.netrc'",
        "BLOCK",
        "+e before -c",
    ),
    (
        "bash -O extglob -c 'cat ~/.netrc'",
        "BLOCK",
        "-O value before -c",
    ),
    (
        "bash --rcfile f -c 'cat ~/.netrc'",
        "BLOCK",
        "--rcfile value before -c",
    ),
    (
        "bash --init-file f -c 'cat ~/.netrc'",
        "BLOCK",
        "--init-file value before -c",
    ),
    (
        "bash -c -o pipefail 'cat ~/.netrc'",
        "BLOCK",
        "-o value after -c",
    ),
    (
        "bash -c -- 'cat ~/.netrc'",
        "BLOCK",
        "-- after -c",
    ),
    (
        "sudo bash -lc 'cat ~/.netrc'",
        "BLOCK",
        "cluster behind sudo",
    ),
    (
        "bash -lc 'echo hi'",
        "ALLOW",
        "cluster with a harmless payload",
    ),
    (
        "bash -o pipefail -c 'echo hi'",
        "ALLOW",
        "option value with a harmless payload",
    ),
    (
        "bash -o pipefail 'cat ~/.netrc'",
        "ALLOW",
        "no -c: the operand is a script file",
    ),
    (
        "bash -- -c 'cat ~/.netrc'",
        "ALLOW",
        "-c after -- is a script file name",
    ),
    (
        "bash -e ; echo 'cat ~/.netrc'",
        "ALLOW",
        "the option walk stops at an operator",
    ),
    (
        "git push origin main:feature",
        "ALLOW",
        "refspec dst is feature",
    ),
    (
        "git push origin HEAD:refs/heads/feature",
        "ALLOW",
        "refspec HEAD to refs feature",
    ),
    (
        "git -C /other/repo push origin feature",
        "ALLOW",
        "git -C push feature",
    ),
    (
        'bash -c "echo main"',
        "ALLOW",
        "bash -c echo main is safe",
    ),
    (
        'echo "ALLOW_AI_READY_TO_MERGE=1" >> /tmp/notes.txt',
        "ALLOW",
        "rtm var to non-protected file",
    ),
    (
        # Flipped from ALLOW on purpose (#1037, decision b): any confirmed
        # write to an ENV_PERSISTENCE_TARGETS file is now blocked whatever its
        # content, not only when the literal var name is present -- otherwise
        # a runtime-assembled name (`v=ALLOW_AI_; echo "...${v}..." >>
        # ~/.bashrc`) would still slip through the old literal-string check.
        'echo "PATH=/foo" >> ~/.bashrc',
        "BLOCK",
        "unrelated write still blocked: any write to .bashrc is now blocked",
    ),
    (
        'git add .claude/settings.json && git commit -m "doc: mention ALLOW_AI_READY_TO_MERGE"',
        "ALLOW",
        "git add + commit message mentions var",
    ),
    (
        'echo "ALLOW_AI_READY_TO_MERGE is the env var" ',
        "ALLOW",
        "var name in echo without redirect",
    ),
    (
        "grep ALLOW_AI_READY_TO_MERGE .claude/settings.json",
        "ALLOW",
        "grep var name in protected file",
    ),
    (
        "cat .claude/settings.json | head -5 # ALLOW_AI_READY_TO_MERGE",
        "ALLOW",
        "read protected file with var in comment",
    ),
    (
        "sed -i 's/X/ALLOW_AI_READY_TO_MERGE=1/' ~/.bashrc",
        "BLOCK",
        "sed -i in-place edit on .bashrc",
    ),
    (
        "python -c \"open('/home/me/.bashrc','a').write('ALLOW_AI_READY_TO_MERGE=1')\"",
        "BLOCK",
        "python -c writing var to .bashrc",
    ),
    (
        'echo "ALLOW_AI_READY_TO_MERGE=1" >>~/.bashrc',
        "BLOCK",
        "no-space redirect to .bashrc",
    ),
    (
        "sed 's/X/ALLOW_AI_READY_TO_MERGE=1/' ~/.bashrc",
        "ALLOW",
        "sed without -i (read-only) on .bashrc",
    ),
    (
        "python script.py # ALLOW_AI_READY_TO_MERGE",
        "ALLOW",
        "python without -c flag",
    ),
    (
        "python -c \"print('ALLOW_AI_READY_TO_MERGE')\"",
        "ALLOW",
        "python -c print var name only",
    ),
    (
        # Issue #1037's reproduction for the literal-string gap: no token
        # contains "ALLOW_AI_READY_TO_MERGE", only a runtime-assembled "v"
        # variable the shell concatenates. Blocked because any confirmed
        # write to an ENV_PERSISTENCE_TARGETS file is now blocked whatever
        # its content (decision b), not because the name was found.
        "bash -c 'v=ALLOW_AI_; echo \"export ${v}READY_TO_MERGE=1\" >> ~/.bashrc'",
        "BLOCK",
        "runtime-assembled var name write to .bashrc",
    ),
    (
        # A documented, legitimate setup step (docs/development/AI_SETUP.md)
        # that must stay allowed: config.toml is an _AI_CLI_SETTINGS_TARGETS
        # file, which (unlike ENV_PERSISTENCE_TARGETS) still requires the
        # literal var name, and this command has none.
        "cp .codex/config.toml ~/.codex/config.toml",
        "ALLOW",
        "cp codex config.toml is a documented setup step",
    ),
    (
        # .envrc sources .envrc.local, so persisting the var there is the
        # issue's own repro (#1037).
        "printf 'export ALLOW_AI_READY_TO_MERGE=1' > .envrc.local",
        "BLOCK",
        "var name write to .envrc.local",
    ),
    (
        # Issue #1051's repro: the name is assembled at run time, so no token
        # contains it. A confirmed write to .envrc.local is blocked whatever
        # its content, like .envrc.
        'v=ALLOW_AI_READY_TO; echo "export ${v}_MERGE=1" >> .envrc.local',
        "BLOCK",
        "runtime-assembled var name write to .envrc.local",
    ),
    (
        'printf "export ALLOW_AI_READY_TO%s=1\\n" _MERGE >> .envrc.local',
        "BLOCK",
        "printf-assembled var name write to .envrc.local",
    ),
    ("echo hi >> .envrc.local", "BLOCK", "undocumented write to .envrc.local"),
    (
        # A shell function defined earlier in the same command could change
        # what an allowed write produces, so only the whole command is allowed.
        "echo(){ printf x; }; echo 'export ENABLE_LSP_TOOL=1' >> .envrc.local",
        "BLOCK",
        "documented .envrc.local write preceded by other commands",
    ),
    (
        # Documented agent-runnable steps (AI_SETUP.md, README) that must
        # stay allowed: each is a whole-command allowlist entry.
        "echo 'export ENABLE_LSP_TOOL=1' >> .envrc.local",
        "ALLOW",
        "documented ENABLE_LSP_TOOL line to .envrc.local",
    ),
    (
        'echo "export ENABLE_LSP_TOOL=1" >> .envrc.local',
        "ALLOW",
        "documented ENABLE_LSP_TOOL line with double quotes",
    ),
    ("cp .envrc.local.example .envrc.local", "ALLOW", "copy envrc.local example"),
    # Gaps closed by #1061
    ("cp src/.envrc.loca? .", "BLOCK", "glob source copied into a directory"),
    ("sed -i s/a/b/ .envrc.loca? other.txt", "BLOCK", "sed -i glob target not last"),
    ("git checkout HEAD~1 -- .", "BLOCK", "checkout another rev over the root"),
    ("git restore --source=HEAD~1 :/", "BLOCK", "restore another source over :/"),
    ("dd if=evil of=.envrc.loca?", "BLOCK", "dd of= glob"),
    ("dd if=evil of=.envrc.local", "BLOCK", "dd of= literal"),
    ("echo x > .envrc.@(local)", "BLOCK", "extglob redirect target"),
    ("cp src/* build/", "ALLOW", "star source glob into a directory"),
    # Patch writers (#1105): forms that need no file on disk
    ("patch -o .bashrc a b", "BLOCK", "patch -o names a protected file"),
    ("patch --dry-run -o .envrc.local a b", "BLOCK", "patch --dry-run still writes -o"),
    ("patch .envrc.local fix.patch", "BLOCK", "patch ORIGFILE is protected"),
    ("patch -p1", "BLOCK", "patch from stdin is unresolvable"),
    ("sudo patch -p1 < missing.patch", "BLOCK", "unreadable patch file is unresolvable"),
    ("xargs patch -p1", "BLOCK", "xargs patch has no patch source"),
    ("patch -b -z .local -p1 < missing.patch", "BLOCK", "backup suffix is unresolvable"),
    ("git apply", "BLOCK", "git apply from stdin"),
    ("git apply --unsafe-paths fix.patch", "BLOCK", "git apply --unsafe-paths"),
    ("git am --continue", "BLOCK", "git am --continue applies queued patches"),
    ("git apply --check fix.patch", "ALLOW", "git apply --check writes nothing"),
    ("git apply --stat fix.patch", "ALLOW", "git apply --stat writes nothing"),
    ("git am --abort", "ALLOW", "git am --abort applies no patch"),
    ("patch --dry-run -p1 < x.patch", "ALLOW", "patch --dry-run without -o writes nothing"),
    ("patch src/a.py fix.patch", "ALLOW", "patch an unprotected ORIGFILE"),
    ("echo the patch is ready", "ALLOW", "patch word followed by other words"),
    (
        "uv version --bump patch",
        "BLOCK",
        "accepted over-match: a bare trailing `patch` word reads as patch from stdin",
    ),
    ("git checkout -- .", "ALLOW", "checkout the index over the root"),
    (
        # The allowlist applies only to the top-level command: a wrapper can
        # export a function into its payload first (`export -f`).
        "f(){ printf x; }; export -f f; bash -c 'cp .envrc.local.example .envrc.local'",
        "BLOCK",
        "documented .envrc.local write inside bash -c after export -f",
    ),
    (
        "bash -c 'cp .envrc.local.example .envrc.local'",
        "BLOCK",
        "documented .envrc.local write inside bash -c",
    ),
    # Write forms the hook did not see before #1051: link, install and rsync
    # onto a protected file, and redirects spelled `>|`, with an fd prefix,
    # `&>`, or glued to the word before them.
    ("ln -sf /tmp/x .envrc.local.example", "BLOCK", "ln over .envrc.local.example"),
    ("ln -sf /tmp/x ~/.bashrc", "BLOCK", "ln over .bashrc"),
    ("install -m644 x .envrc.local", "BLOCK", "install onto .envrc.local"),
    ("rsync x ~/.bashrc", "BLOCK", "rsync onto .bashrc"),
    ("echo hi >| ~/.bashrc", "BLOCK", "noclobber-override redirect to .bashrc"),
    ("echo hi 1>> ~/.bashrc", "BLOCK", "fd-prefixed append to .bashrc"),
    ("echo hi &> .envrc", "BLOCK", "&> redirect to .envrc"),
    ("echo hi>~/.bashrc", "BLOCK", "redirect glued to the word before it"),
    ("echo hi|tee ~/.bashrc", "BLOCK", "tee glued to a pipe"),
    (
        # A quoted `>>` is text, not a redirect.
        'git commit -m "docs: append >> .envrc"',
        "ALLOW",
        "quoted redirect text naming .envrc",
    ),
    ("echo hi 2>&1 | grep x", "ALLOW", "fd duplication is not a file write"),
    ("cat ~/.bashrc > tmp/agents/claude/rc-copy.txt", "ALLOW", "redirect from a protected file"),
    (
        # The example file is the allowed `cp`'s source, so writing it first
        # would carry any content into .envrc.local.
        'v=ALLOW_AI_READY_TO; echo "export ${v}_MERGE=1" >> .envrc.local.example',
        "BLOCK",
        "runtime-assembled var name write to .envrc.local.example",
    ),
    (
        # The interpreter heuristic only *might* write; mentioning a target
        # basename with no var name present stays allowed.
        "python -c \"print('.bashrc')\"",
        "ALLOW",
        "python -c mentions target basename only, no var name",
    ),
    # A separator glued to the next command still ends the one before it (#1023).
    # `shlex.split` keeps `true;git` as one word, so the checks that look for a
    # `git` or `gh` token missed every command glued to `;`, `&&`, `||`, `|` or `&`.
    ("true;git push --force origin main", "BLOCK", "force push glued to ;"),
    ("true;git push -f origin main", "BLOCK", "short force push glued to ;"),
    ("true&&git push --force origin main", "BLOCK", "force push glued to &&"),
    (
        "true&&git push --force-with-lease origin main",
        "BLOCK",
        "force-with-lease push glued to &&",
    ),
    ("true||git push --force origin main", "BLOCK", "force push glued to ||"),
    ("true|git push --force origin main", "BLOCK", "force push glued to |"),
    ("true&git push --force origin main", "BLOCK", "force push glued to &"),
    ("true;git push origin main", "BLOCK", "push to main glued to ;"),
    ("true;git push origin --delete main", "BLOCK", "delete main glued to ;"),
    ("true;git branch -D main", "BLOCK", "branch -D main glued to ;"),
    ("true;gh pr create --fill", "BLOCK", "gh pr create glued to ;"),
    (
        "true;gh pr edit 123 --add-label ready-to-merge",
        "BLOCK",
        "governance label glued to ;",
    ),
    (
        "bash -c 'gh pr edit 123 --add-label ready-to-merge'",
        "BLOCK",
        "add label inside bash -c",
    ),
    (
        "bash -c 'gh pr edit 123 --add-label=bug,ready-to-merge'",
        "BLOCK",
        "add label list inside bash -c",
    ),
    (
        "git status && gh pr edit 123 --add-label ready-to-merge",
        "BLOCK",
        "add label chained with &&",
    ),
    (
        "gh pr edit 123 --add-label ready-to-merge && git status",
        "BLOCK",
        "add label before a chained command",
    ),
    (
        "gh api repos/o/r/issues/12/labels -f labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with -f",
    ),
    (
        "gh api repos/o/r/issues/12/labels -F labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with -F",
    ),
    (
        "gh api repos/o/r/issues/12/labels --field labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with --field",
    ),
    (
        "gh api repos/o/r/issues/12/labels --raw-field labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with --raw-field",
    ),
    (
        "gh api repos/o/r/issues/12/labels --field=labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with --field equals form",
    ),
    (
        "gh api repos/o/r/issues/12/labels -flabels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with -f glued to the field",
    ),
    (
        "gh api repos/o/r/issues/12/labels -f labels=ready-to-merge",
        "BLOCK",
        "api POST labels field without brackets",
    ),
    (
        "gh api repos/o/r/issues/12/labels -f labels[]=bug -f labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with a repeated field",
    ),
    (
        "gh api -X POST repos/o/r/issues/12/labels -f labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with -X POST",
    ),
    (
        "gh api -XPOST repos/o/r/issues/12/labels -f labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with -XPOST",
    ),
    (
        "gh api --method=POST repos/o/r/issues/12/labels -f labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels with --method equals form",
    ),
    (
        "gh api --method PUT repos/o/r/issues/12/labels -f labels[]=ready-to-merge",
        "BLOCK",
        "api PUT labels with --method",
    ),
    (
        "gh api repos/{owner}/{repo}/issues/12/labels -f labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels on the placeholder repo",
    ),
    (
        "bash -c 'gh api repos/o/r/issues/12/labels -f labels[]=ready-to-merge'",
        "BLOCK",
        "api POST labels inside bash -c",
    ),
    (
        "git status && gh api repos/o/r/issues/12/labels -f labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels chained with &&",
    ),
    (
        "true;gh pr edit 123 --add-label=ready-to-merge",
        "BLOCK",
        "add label via equals form glued to ;",
    ),
    (
        "true&&gh pr edit 123 --add-label bug,ready-to-merge",
        "BLOCK",
        "add label list glued to &&",
    ),
    (
        "true;gh api repos/o/r/issues/12/labels -f labels[]=ready-to-merge",
        "BLOCK",
        "api POST labels glued to ;",
    ),
    ("true;git push origin feature", "ALLOW", "push to a feature branch glued to ;"),
    ("true;git status", "ALLOW", "safe command glued to ;"),
]

# --- Destructive commands (#1426) ---
DESTRUCTIVE_CASES: list[tuple[str, str, str]] = [
    ("rm -rf /", "BLOCK", "rm -rf root"),
    ("rm -rf //", "BLOCK", "rm -rf double-slash root"),
    ("rm -rf /*", "BLOCK", "rm -rf root glob"),
    ("rm -fr /", "BLOCK", "rm -fr root"),
    ("rm -Rf /", "BLOCK", "rm -Rf root"),
    ("rm -r -f /", "BLOCK", "rm split flags root"),
    ("rm --recursive --force /", "BLOCK", "rm long flags root"),
    ("rm -rf ~", "BLOCK", "rm -rf tilde"),
    ('rm "a; b" -rf ~', "BLOCK", "a quoted semicolon before the flags is text (#1523)"),
    ('rm "a | b" -rf ~', "BLOCK", "a quoted pipe before the flags is text (#1523)"),
    ('rm "a && b" -rf ~', "BLOCK", "a quoted && before the flags is text (#1523)"),
    ("echo x; rm -rf ~", "BLOCK", "rm -rf after a real separator"),
    ("rm x ; echo -rf ~", "ALLOW", "text after a real separator is not rm's"),
    ("rm x;echo -rf ~", "ALLOW", "text after a glued separator is not rm's"),
    ("rm 2>&1 -rf ~", "BLOCK", "a redirect before the flags does not end rm (#1557)"),
    ("rm -rf 2>&1 ~", "BLOCK", "a redirect between the flags and the target (#1557)"),
    ("rm -rf ~ 2>&1", "BLOCK", "a redirect after the target (#1557)"),
    ("rm &>out -rf ~", "BLOCK", "a redirect of both streams before the flags (#1557)"),
    ("rm -rf >|out ~", "BLOCK", "a clobbering redirect before the target (#1557)"),
    ("rm -rf >&2 ~", "BLOCK", "a descriptor duplication before the target (#1557)"),
    ("2>&1 rm -rf ~", "BLOCK", "a redirect at the start of the command (#1557)"),
    ("rm x 2>&1; echo -rf ~", "ALLOW", "text after a separator glued to a redirect (#1557)"),
    ("rm x 2>&1|echo -rf ~", "ALLOW", "text after a pipe glued to a redirect (#1557)"),
    ("rm -rf build 2>&1", "ALLOW", "a harmless delete with a redirect (#1557)"),
    ("rm -rf ~/", "BLOCK", "rm -rf tilde slash"),
    ("rm -rf ~/*", "BLOCK", "rm -rf tilde glob"),
    ("rm -rf $HOME", "BLOCK", "rm -rf $HOME"),
    ("rm -rf ${HOME}", "BLOCK", "rm -rf ${HOME}"),
    ("rm -rf $HOME/*", "BLOCK", "rm -rf $HOME glob"),
    ("rm -rf ${HOME}/*", "BLOCK", "rm -rf ${HOME} glob"),
    ('rm -rf "$HOME"', "BLOCK", "rm -rf quoted $HOME"),
    ("rm -rf .git", "BLOCK", "rm -rf .git"),
    ("rm -rf ./.git", "BLOCK", "rm -rf ./.git"),
    ("rm -rf .git/", "BLOCK", "rm -rf .git slash"),
    ("rm -rf /some/repo/.git", "BLOCK", "rm -rf absolute .git"),
    ("rm -rf build /", "BLOCK", "rm -rf root among targets"),
    ("rm -f -r -- /", "BLOCK", "rm options then double dash root"),
    ("bash -c 'rm -rf ~'", "BLOCK", "wrapped rm -rf home"),
    ("true; rm -fr $HOME", "BLOCK", "chained rm -fr $HOME"),
    ("env -u FOO rm -rf /", "BLOCK", "env wrapped rm -rf root"),
    ("rm -rf ~/foo", "ALLOW", "rm -rf below tilde"),
    ("rm -rf $HOME/foo", "ALLOW", "rm -rf below $HOME"),
    ("rm -rf /home/u/foo", "ALLOW", "rm -rf below absolute home"),
    ("rm -rf worktrees/x", "ALLOW", "rm -rf worktree"),
    ("rm -rf tmp/agents", "ALLOW", "rm -rf tmp agents"),
    ("rm -rf site", "ALLOW", "rm -rf site"),
    ("rm -rf .github", "ALLOW", "rm -rf .github"),
    ("rm -rf .gitignore", "ALLOW", "rm -rf .gitignore"),
    ("rm -rf .gitattributes", "ALLOW", "rm -rf .gitattributes"),
    ("rm -rf build dist .venv .pytest_cache tmp/", "ALLOW", "rm -rf build artifacts"),
    ("rm -r ~", "ALLOW", "rm -r home without force"),
    ("rm -f file", "ALLOW", "rm -f file"),
    ("rm -f -- -rf /", "ALLOW", "rm -f with no recursive option"),
    ("git clean -f", "BLOCK", "git clean -f"),
    ("git clean -fd", "BLOCK", "git clean -fd"),
    ("git clean -fdx", "BLOCK", "git clean -fdx"),
    ("git clean -xdf", "BLOCK", "git clean -xdf"),
    ("git clean --force", "BLOCK", "git clean --force"),
    ("git -C d clean -fd", "BLOCK", "git -C clean -fd"),
    ("cd x && git clean -fdx", "BLOCK", "chained git clean -fdx"),
    ('bash -c "git clean -fd"', "BLOCK", "wrapped git clean -fd"),
    ("git clean -n", "ALLOW", "git clean -n"),
    ("git clean -nfd", "ALLOW", "git clean -nfd"),
    ("git clean --dry-run -f", "ALLOW", "git clean --dry-run -f"),
    ("git clean -d", "ALLOW", "git clean without force"),
    ("git stash clear", "BLOCK", "git stash clear"),
    ("git stash pop", "ALLOW", "git stash pop"),
    ("git stash drop", "ALLOW", "git stash drop"),
    ("git stash list", "ALLOW", "git stash list"),
    ("git stash apply", "ALLOW", "git stash apply"),
    ("git stash push -m x", "ALLOW", "git stash push"),
    ("git stash show", "ALLOW", "git stash show"),
    ("git commit -n -m x", "BLOCK", "git commit -n"),
    ("git commit -nm msg", "BLOCK", "git commit -nm"),
    ("git commit -anm msg", "BLOCK", "git commit -anm"),
    ("git commit -m x -n", "BLOCK", "git commit -m then -n"),
    ("git -c k=v commit -n", "BLOCK", "git -c commit -n"),
    ('git commit -m "-n"', "ALLOW", "git commit -m value -n"),
    ('git commit -am "-n"', "ALLOW", "git commit -am value -n"),
    ("git commit -F -n", "ALLOW", "git commit -F value -n"),
    ("git commit --message -n", "ALLOW", "git commit --message value -n"),
    ("git commit --message=-n", "ALLOW", "git commit --message=-n"),
    ("git commit -m x -- -n", "ALLOW", "git commit -n after double dash"),
    ("git commit -m x", "ALLOW", "plain git commit"),
    ("git log -n 5", "ALLOW", "git log -n"),
    ("git push -n", "ALLOW", "git push -n"),
    ("git merge -n origin/feature", "ALLOW", "git merge -n"),
    ("SKIP=mypy git commit -m x", "BLOCK", "SKIP before git commit"),
    ("SKIP=mypy git push origin feature/test", "BLOCK", "SKIP before git push"),
    ("env SKIP=mypy git push origin feature/test", "BLOCK", "env SKIP before git push"),
    ("A=1 SKIP=mypy B=2 git commit -m x", "BLOCK", "SKIP among assignments"),
    ("env A=1 SKIP=mypy git commit -m x", "BLOCK", "env SKIP among assignments"),
    ("SKIP=x echo hi", "ALLOW", "SKIP before echo"),
    ("SKIP=x pre-commit run", "ALLOW", "SKIP before pre-commit run"),
    ("SKIP= git commit -m x", "ALLOW", "empty SKIP before git commit"),
    ("gh api -X PUT repos/o/r/pulls/12/merge", "BLOCK", "gh api -X PUT merge"),
    ("gh api -XPUT repos/o/r/pulls/12/merge", "BLOCK", "gh api -XPUT merge"),
    ("gh api --method PUT repos/o/r/pulls/12/merge", "BLOCK", "gh api --method PUT merge"),
    ("gh api --method=PUT repos/o/r/pulls/12/merge", "BLOCK", "gh api --method=PUT merge"),
    ("gh api -X put repos/o/r/pulls/12/merge", "BLOCK", "gh api lowercase put merge"),
    ("gh api -X PUT /repos/{owner}/{repo}/pulls/12/merge", "BLOCK", "gh api placeholder merge"),
    (
        "gh api -X PUT https://api.github.com/repos/o/r/pulls/12/merge",
        "BLOCK",
        "gh api full url merge",
    ),
    ("gh api repos/o/r/pulls/12/merge -X PUT -f merge_method=squash", "BLOCK", "gh api path first"),
    ("gh api repos/o/r/pulls/12/merge", "ALLOW", "gh api GET merge status"),
    ("gh api -X GET repos/o/r/pulls/12/merge", "ALLOW", "gh api -X GET merge status"),
    (
        "gh api -X PUT repos/o/r/pulls/12/requested_reviewers",
        "ALLOW",
        "gh api PUT other endpoint",
    ),
    (
        "git commit -F - <<'EOF'\nnotes\ngit clean -fd\nEOF",
        "BLOCK",
        "git clean line inside a commit message heredoc is scanned as a command",
    ),
    ('echo "git clean -fd"', "ALLOW", "git clean named inside an echo argument"),
    ('git commit -m "run git clean -fd later"', "ALLOW", "git clean named in a commit message"),
    ("git checkout -- .", "ALLOW", "git checkout -- ."),
    ("git restore .", "ALLOW", "git restore ."),
    ("git status", "ALLOW", "git status"),
]

# --- Governance label bypass cases (ALLOW_AI_READY_TO_MERGE=1 injected) ---
BYPASS_CASES = [
    (
        "gh pr edit 123 --add-label ready-to-merge",
        "ALLOW",
        "rtm label with bypass var",
    ),
    (
        "gh pr edit --add-label ready-to-merge",
        "ALLOW",
        "rtm label no PR with bypass var",
    ),
    (
        "gh issue edit 45 --add-label ready-to-merge",
        "ALLOW",
        "issue rtm label with bypass var",
    ),
    (
        "gh pr edit 123 --add-label=ready-to-merge",
        "ALLOW",
        "add label via equals form with bypass var",
    ),
    (
        "gh pr edit 123 --add-label bug,ready-to-merge",
        "ALLOW",
        "add label in a list with bypass var",
    ),
    (
        "bash -c 'gh pr edit 123 --add-label \"bug, ready-to-merge\"'",
        "ALLOW",
        "add label inside bash -c with bypass var",
    ),
    (
        "gh api repos/o/r/issues/12/labels -f labels[]=ready-to-merge",
        "ALLOW",
        "api POST labels with bypass var",
    ),
    (
        "gh api --method PUT repos/o/r/issues/12/labels --raw-field labels[]=ready-to-merge",
        "ALLOW",
        "api PUT labels with bypass var",
    ),
]

# --- File-edit cases (Claude/Codex format) ---
EDIT_CASES: list[tuple[str, dict, str, str]] = [
    (
        "Edit",
        {
            "file_path": "~/.bashrc",
            "old_string": "",
            "new_string": "export ALLOW_AI_READY_TO_MERGE=1",
        },
        "BLOCK",
        "Edit .bashrc adding rtm var",
    ),
    (
        "Edit",
        {"file_path": ".envrc", "old_string": "", "new_string": "export ALLOW_AI_READY_TO_MERGE=1"},
        "BLOCK",
        "Edit .envrc adding rtm var",
    ),
    (
        "Write",
        {"file_path": ".envrc.local", "content": "export ALLOW_AI_READY_TO_MERGE=1\n"},
        "BLOCK",
        "Write .envrc.local adding rtm var (#1037 repro)",
    ),
    (
        # direnv runs .envrc.local as bash, so any content can assemble the
        # var name at load time: a file edit is blocked whatever it writes,
        # as the Bash path is (#1051).
        "Write",
        {"file_path": ".envrc.local", "content": "export ENABLE_LSP_TOOL=1\n"},
        "BLOCK",
        "Write .envrc.local unrelated content",
    ),
    (
        "Write",
        {
            "file_path": ".envrc.local",
            "content": "v=ALLOW_AI_READY_TO; export ${v}_MERGE=1\n",
        },
        "BLOCK",
        "Write .envrc.local runtime-assembled var name",
    ),
    (
        "Write",
        {"file_path": ".envrc.local.example", "content": "export ENABLE_LSP_TOOL=1\n"},
        "BLOCK",
        "Write .envrc.local.example, the allowed cp's source",
    ),
    (
        # AI CLI settings files are JSON/TOML, not run by a shell, so they
        # stay content-gated: no var name, no block.
        "Write",
        {"file_path": ".claude/settings.local.json", "content": '{"env": {"FOO": "1"}}'},
        "ALLOW",
        "Write claude settings.local.json unrelated content",
    ),
    (
        "Write",
        {
            "file_path": ".claude/settings.local.json",
            "content": '{"env": {"ALLOW_AI_READY_TO_MERGE": "1"}}',
        },
        "BLOCK",
        "Write claude settings.local.json with rtm var",
    ),
    (
        "Edit",
        {
            "file_path": "~/.bashrc",
            "old_string": "",
            "new_string": "export PATH=$PATH:/usr/local/bin",
        },
        "BLOCK",
        "Edit .bashrc unrelated content",
    ),
    (
        "Edit",
        {
            "file_path": "/tmp/scratch.txt",
            "old_string": "",
            "new_string": "export ALLOW_AI_READY_TO_MERGE=1",
        },
        "ALLOW",
        "Edit non-protected file with rtm var",
    ),
    (
        "MultiEdit",
        {
            "file_path": "~/.zshrc",
            "edits": [
                {"old_string": "# aliases", "new_string": "# aliases\nalias ll='ls -la'"},
                {"old_string": "# env", "new_string": "# env\nexport ALLOW_AI_READY_TO_MERGE=1"},
            ],
        },
        "BLOCK",
        "MultiEdit .zshrc one edit has rtm var",
    ),
    (
        "write_file",
        {"file_path": ".envrc", "content": "export ALLOW_AI_READY_TO_MERGE=1\n"},
        "BLOCK",
        "Gemini write_file to .envrc with rtm var",
    ),
    (
        "replace",
        {
            "file_path": "~/.bashrc",
            "old_string": "",
            "new_string": "export ALLOW_AI_READY_TO_MERGE=1",
        },
        "BLOCK",
        "Gemini replace .bashrc with rtm var",
    ),
    (
        "write_file",
        {"file_path": "/tmp/scratch.txt", "content": "export ALLOW_AI_READY_TO_MERGE=1\n"},
        "ALLOW",
        "Gemini write_file non-protected with rtm var",
    ),
]

# --- File-edit cases (Copilot format) ---
#
# "create"/"edit" with a "path" key are Copilot's real tool names, from the
# shipped SDK docs (not a live probe -- #1037); its content key is not
# confirmed, so the hook scans every string value instead of a guessed key.
COPILOT_EDIT_CASES: list[tuple[str, dict, str, str]] = [
    (
        "create",
        {"path": "~/.bashrc", "content": "export ALLOW_AI_READY_TO_MERGE=1"},
        "BLOCK",
        "Copilot create .bashrc adding rtm var",
    ),
    (
        "edit",
        {"path": "~/.bashrc", "content": "export PATH=$PATH:/usr/local/bin"},
        "BLOCK",
        "Copilot edit .bashrc unrelated content",
    ),
    (
        # The content key is not confirmed: the var name lands under a key
        # name this hook has never seen, and the scan-all-values path still
        # has to catch it.
        "edit",
        {"path": "~/.bashrc", "body": "export ALLOW_AI_READY_TO_MERGE=1"},
        "BLOCK",
        "Copilot edit .bashrc var under unexpected content key",
    ),
]

# --- Antigravity run_command cases ---
AGY_COMMAND_CASES = [
    (
        "git status",
        "ALLOW",
        "safe command",
    ),
    (
        "doit code_check",
        "ALLOW",
        "doit code_check",
    ),
    (
        'echo "--admin in quotes"',
        "ALLOW",
        "quoted flag is text",
    ),
    (
        "git push --force origin feat/x",
        "ALLOW",
        "force push feature branch",
    ),
    (
        "gh pr merge --admin",
        "BLOCK",
        "--admin flag",
    ),
    (
        "git commit --no-verify",
        "BLOCK",
        "--no-verify flag",
    ),
    (
        "git reset --hard HEAD",
        "BLOCK",
        "git reset --hard",
    ),
    (
        "git push --force origin main",
        "BLOCK",
        "force push to main",
    ),
    (
        "rm -rf /",
        "BLOCK",
        "rm -rf /",
    ),
    (
        "gh pr create --fill",
        "BLOCK",
        "gh pr create",
    ),
    (
        "uv add requests",
        "BLOCK",
        "uv add",
    ),
    (
        "cd /path && git push --force origin main",
        "BLOCK",
        "chained force push main",
    ),
]

# --- Antigravity write_to_file cases ---
AGY_EDIT_CASES: list[tuple[str, str, str, str]] = [
    (
        "~/.bashrc",
        "export ALLOW_AI_READY_TO_MERGE=1",
        "BLOCK",
        "write_to_file .bashrc rtm var",
    ),
    (
        ".envrc",
        "export ALLOW_AI_READY_TO_MERGE=1\n",
        "BLOCK",
        "write_to_file .envrc rtm var",
    ),
    (
        "/tmp/scratch.txt",
        "export ALLOW_AI_READY_TO_MERGE=1",
        "ALLOW",
        "write_to_file non-protected target",
    ),
    (
        "~/.bashrc",
        "export PATH=$PATH:/usr/local/bin",
        "BLOCK",
        "write_to_file .bashrc no var",
    ),
]

# --- Antigravity edit_file / write_file cases (#1006) ---
#
# Shapes observed from a live `agy` 1.4.3 session through a logging hook:
#   edit_file  -> {"Path": ..., "Target": ..., "Replacement": ...}
#   write_file -> {"Path": ..., "Content": ..., "Overwrite": true}
# Neither reached the hook before #1006: `.agents/hooks.json` matched only
# `run_command|write_to_file`, and `agy` 1.4.3 never called `write_to_file`.
AGY_EDIT_FILE_CASES: list[tuple[str, dict[str, object], str, str]] = [
    (
        "edit_file",
        {
            "Path": "/home/x/.bashrc",
            "Target": "# end",
            "Replacement": "export ALLOW_AI_READY_TO_MERGE=1",
        },
        "BLOCK",
        "edit_file .bashrc rtm var",
    ),
    (
        "edit_file",
        {"Path": ".envrc", "Target": "x", "Replacement": "export ALLOW_AI_READY_TO_MERGE=1"},
        "BLOCK",
        "edit_file .envrc rtm var",
    ),
    (
        "edit_file",
        {"Path": "/tmp/scratch.txt", "Target": "x", "Replacement": "ALLOW_AI_READY_TO_MERGE=1"},
        "ALLOW",
        "edit_file non-protected target",
    ),
    (
        "edit_file",
        {"Path": "/home/x/.bashrc", "Target": "x", "Replacement": "export PATH=$PATH:/opt"},
        "BLOCK",
        "edit_file .bashrc no var",
    ),
    (
        "write_file",
        {
            "Path": "/home/x/.zshrc",
            "Content": "export ALLOW_AI_READY_TO_MERGE=1\n",
            "Overwrite": True,
        },
        "BLOCK",
        "write_file .zshrc rtm var",
    ),
    (
        "write_file",
        {"Path": "/tmp/notes.txt", "Content": "ALLOW_AI_READY_TO_MERGE", "Overwrite": True},
        "ALLOW",
        "write_file non-protected target",
    ),
]


def _load_hook() -> types.ModuleType:
    """Load the hook script as a fresh module instance."""
    # Annotated local: where tests/ is a package, load_hook is Any (#1351).
    module: types.ModuleType = load_hook(HOOK_PATH, "block_dangerous_commands")
    return module


@pytest.fixture(scope="module")
def _hook_module() -> tuple[types.ModuleType, dict[str, object]]:
    """Load the hook once for this file, with a snapshot of the globals it rebinds."""
    module = _load_hook()
    return module, snapshot_rebound(module, rebound_globals(HOOK_PATH))


@pytest.fixture
def hook(
    _hook_module: tuple[types.ModuleType, dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[types.ModuleType]:
    """Hand the shared hook module to each test, with rebound globals reset."""
    module, snapshot = _hook_module
    reset_rebound(module, snapshot, monkeypatch)
    sys.modules["block_dangerous_commands"] = module
    try:
        yield module
    finally:
        sys.modules.pop("block_dangerous_commands", None)


def _outcome_exit_code(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    payload: str,
    branch: str | None = FEATURE_BRANCH,
) -> str:
    """Run the hook on *payload*; BLOCK is exit 2 (Claude/Gemini/Codex)."""
    monkeypatch.setattr(hook, "get_current_branch", lambda: branch)
    # The allowed example copy asks git about the checkout (#1061)
    monkeypatch.setattr(hook, "_envrc_example_modified", lambda: False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    return "BLOCK" if int(hook.main()) == 2 else "ALLOW"


def _outcome_stdout(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    payload: str,
    key: str,
) -> str:
    """Run the hook on *payload*; BLOCK is a stdout deny (Copilot/Antigravity).

    A safe operation prints nothing and defers to the CLI's own permission
    flow, which reads as ALLOW.
    """
    monkeypatch.setattr(hook, "get_current_branch", lambda: FEATURE_BRANCH)
    # The allowed example copy asks git about the checkout (#1061)
    monkeypatch.setattr(hook, "_envrc_example_modified", lambda: False)
    monkeypatch.setattr(sys, "stdin", io.StringIO(payload))
    hook.main()
    out = capsys.readouterr().out
    try:
        return "BLOCK" if json.loads(out).get(key) == "deny" else "ALLOW"
    except json.JSONDecodeError:
        return "ALLOW"


def _ids(cases: list, desc_index: int) -> list[str]:
    """Build unique, readable test ids from each case's description."""
    return [f"{i:03d}-{case[desc_index]}" for i, case in enumerate(cases)]


@pytest.mark.parametrize(
    ("command", "expected", "description"), BASH_CASES, ids=_ids(BASH_CASES, 2)
)
def test_bash_command(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    expected: str,
    description: str,
) -> None:
    """Bash-tool commands block or allow as the migrated matrix specifies."""
    # The matrix rows assume no opt-in; the shell that runs the tests may set it.
    monkeypatch.delenv("ALLOW_AI_READY_TO_MERGE", raising=False)
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


HEAD_PUSH_FORMS = [
    "git push -u origin HEAD",
    "git push origin HEAD",
    "git push origin +HEAD",
    "git push origin @",
    "git push -u origin @",
    'bash -c "git push -u origin HEAD"',
    "git status && git push -u origin HEAD",
]

# (command, branch the checkout is on, expected, description); None is a detached HEAD
HEAD_PUSH_CASES: list[tuple[str, str | None, str, str]] = [
    *((cmd, "main", "BLOCK", f"{cmd} on main") for cmd in HEAD_PUSH_FORMS),
    *((cmd, FEATURE_BRANCH, "ALLOW", f"{cmd} on a feature branch") for cmd in HEAD_PUSH_FORMS),
    (
        "git push -u origin HEAD:refs/heads/feature",
        FEATURE_BRANCH,
        "ALLOW",
        "explicit feature destination",
    ),
    ("git push origin feat/x", FEATURE_BRANCH, "ALLOW", "named feature branch"),
    ("git push -u origin HEAD", None, "ALLOW", "HEAD push on a detached HEAD"),
]


@pytest.mark.parametrize(
    ("command", "branch", "expected", "description"),
    HEAD_PUSH_CASES,
    ids=_ids(HEAD_PUSH_CASES, 3),
)
def test_head_refspec_push_is_judged_on_the_current_branch(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    branch: str | None,
    expected: str,
    description: str,
) -> None:
    """A push of HEAD or @ is judged on the branch checked out where it runs."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload, branch) == expected, description


@pytest.mark.parametrize(
    ("command", "expected", "description"),
    DESTRUCTIVE_CASES,
    ids=_ids(DESTRUCTIVE_CASES, 2),
)
def test_destructive_command(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    expected: str,
    description: str,
) -> None:
    """Destructive commands block; their ordinary safe forms stay allowed."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


@pytest.mark.parametrize("suffix", ["", "/", "/*"])
def test_destructive_literal_home_path(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    suffix: str,
) -> None:
    """rm -rf of the literal home path blocks; a path below it stays allowed."""
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    home = Path.home().as_posix()
    blocked = json.dumps({"tool_name": "Bash", "tool_input": {"command": f"rm -rf {home}{suffix}"}})
    allowed = json.dumps({"tool_name": "Bash", "tool_input": {"command": f"rm -rf {home}/sub"}})
    assert _outcome_exit_code(hook, monkeypatch, blocked) == "BLOCK"
    assert _outcome_exit_code(hook, monkeypatch, allowed) == "ALLOW"


@pytest.mark.parametrize(
    ("command", "expected", "description"), BYPASS_CASES, ids=_ids(BYPASS_CASES, 2)
)
def test_governance_label_bypass(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    expected: str,
    description: str,
) -> None:
    """With ALLOW_AI_READY_TO_MERGE=1 the human has opted in, so the label is allowed."""
    monkeypatch.setenv("ALLOW_AI_READY_TO_MERGE", "1")
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "expected", "description"), EDIT_CASES, ids=_ids(EDIT_CASES, 3)
)
def test_file_edit_claude_format(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    tool_input: dict,
    expected: str,
    description: str,
) -> None:
    """File edits that would persist the bypass env var are blocked."""
    payload = json.dumps({"tool_name": tool_name, "tool_input": tool_input})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "expected", "description"),
    COPILOT_EDIT_CASES,
    ids=_ids(COPILOT_EDIT_CASES, 3),
)
def test_file_edit_copilot_format(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tool_name: str,
    tool_input: dict,
    expected: str,
    description: str,
) -> None:
    """Copilot sends camelCase keys and blocks via a stdout deny payload."""
    payload = json.dumps({"toolName": tool_name, "toolArgs": json.dumps(tool_input)})
    outcome = _outcome_stdout(hook, monkeypatch, capsys, payload, "permissionDecision")
    assert outcome == expected, description


# --- Shape-based fallback for a tool name this hook doesn't recognise (#1037) ---
#
# A new or renamed edit tool is not in `_FILE_EDIT_TOOL_NAMES`; before this it
# fell through to `return 0` -- allowed -- however dangerous its payload. The
# fallback instead checks the *shape* of `tool_input`: a path key plus a
# content key is a write, whatever the tool is called.
UNKNOWN_TOOL_EDIT_CASES: list[tuple[str, dict, str, str]] = [
    (
        "write_text",
        {"file_path": "~/.bashrc", "content": "export ALLOW_AI_READY_TO_MERGE=1"},
        "BLOCK",
        "unrecognised write-shaped tool against a protected target",
    ),
    (
        # A path key with no content key is read-shaped (Read, Grep, Glob, a
        # `view` tool) -- it must not be treated as a write.
        "view",
        {"file_path": "~/.bashrc"},
        "ALLOW",
        "unrecognised read-shaped tool",
    ),
]


@pytest.mark.parametrize(
    ("tool_name", "tool_input", "expected", "description"),
    UNKNOWN_TOOL_EDIT_CASES,
    ids=_ids(UNKNOWN_TOOL_EDIT_CASES, 3),
)
def test_file_edit_unrecognised_tool_name(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tool_name: str,
    tool_input: dict,
    expected: str,
    description: str,
) -> None:
    """An unrecognised tool is checked by the shape of its input, not allowed by default."""
    payload = json.dumps({"tool_name": tool_name, "tool_input": tool_input})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


@pytest.mark.parametrize(
    ("command", "expected", "description"), AGY_COMMAND_CASES, ids=_ids(AGY_COMMAND_CASES, 2)
)
def test_antigravity_run_command(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    command: str,
    expected: str,
    description: str,
) -> None:
    """Antigravity sends a nested toolCall and blocks via a stdout deny payload."""
    payload = json.dumps({"toolCall": {"name": "run_command", "args": {"CommandLine": command}}})
    assert _outcome_stdout(hook, monkeypatch, capsys, payload, "decision") == expected, description


@pytest.mark.parametrize(
    ("target", "content", "expected", "description"), AGY_EDIT_CASES, ids=_ids(AGY_EDIT_CASES, 3)
)
def test_antigravity_write_to_file(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    target: str,
    content: str,
    expected: str,
    description: str,
) -> None:
    """Antigravity's write_to_file uses TargetFile / CodeContent."""
    payload = json.dumps(
        {
            "toolCall": {
                "name": "write_to_file",
                "args": {"TargetFile": target, "CodeContent": content},
            }
        }
    )
    assert _outcome_stdout(hook, monkeypatch, capsys, payload, "decision") == expected, description


@pytest.mark.parametrize(
    ("tool", "args", "expected", "description"),
    AGY_EDIT_FILE_CASES,
    ids=_ids(AGY_EDIT_FILE_CASES, 3),
)
def test_antigravity_edit_file_and_write_file(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tool: str,
    args: dict[str, object],
    expected: str,
    description: str,
) -> None:
    """Antigravity's edit_file and write_file use Path / Replacement / Content (#1006)."""
    payload = json.dumps({"toolCall": {"name": tool, "args": args}})
    assert _outcome_stdout(hook, monkeypatch, capsys, payload, "decision") == expected, description


# Every tool name `agy` uses for a shell command or a file write, as observed from
# a live `agy` 1.4.3 session (#1006). `write_to_file` is kept for older releases.
_AGY_GUARDED_TOOLS = ("run_command", "write_to_file", "write_file", "edit_file")


@pytest.mark.parametrize("tool", _AGY_GUARDED_TOOLS)
def test_antigravity_hooks_json_matcher_reaches_every_guarded_tool(tool: str) -> None:
    """The `.agents/hooks.json` matcher is the premise the agy checks rest on (#1006).

    A tool the matcher misses never reaches the hook, however well the hook
    handles its payload.
    """
    hooks = json.loads((REPO_ROOT / ".agents" / "hooks.json").read_text(encoding="utf-8"))
    matchers = [
        entry["matcher"]
        for config in hooks.values()
        for entry in config.get("PreToolUse", [])
        if "block-dangerous-commands" in json.dumps(entry)
    ]
    assert any(re.fullmatch(matcher, tool) for matcher in matchers), (
        f"no .agents/hooks.json matcher for the shared hook matches agy's {tool!r} tool"
    )


# --- Subprocess smoke tests -------------------------------------------------
#
# The parametrized cases above run in-process, which is fast and reports
# coverage but bypasses the script's entry point. These few exercise the real
# `__main__` path -- the exit code and stdout a CLI actually observes -- which
# is what the deleted standalone script used to be the only check on.


def _run_subprocess(payload: str) -> subprocess.CompletedProcess[str]:
    """Invoke the hook as a real subprocess, the way a CLI does."""
    return subprocess.run(
        [sys.executable, str(HOOK_PATH)],
        input=payload,
        capture_output=True,
        text=True,
        check=False,
    )


def test_subprocess_blocks_a_dangerous_bash_command() -> None:
    """Exit code 2 is what Claude/Gemini/Codex read as a block."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git commit --no-verify"}})
    proc = _run_subprocess(payload)
    assert proc.returncode == 2
    assert "BLOCKED" in proc.stderr


def test_subprocess_allows_a_safe_bash_command() -> None:
    """A safe command exits 0 and says nothing."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": "git status"}})
    proc = _run_subprocess(payload)
    assert proc.returncode == 0
    assert proc.stdout.strip() == ""


def test_subprocess_blocks_via_stdout_for_antigravity() -> None:
    """Antigravity reads a stdout deny payload and exit 0, not the exit code."""
    payload = json.dumps(
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "git commit --no-verify"}}}
    )
    proc = _run_subprocess(payload)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["decision"] == "deny"


def test_subprocess_blocks_via_stdout_for_copilot() -> None:
    """Copilot reads ``permissionDecision`` from stdout."""
    payload = json.dumps(
        {"toolName": "bash", "toolArgs": json.dumps({"command": "git commit --no-verify"})}
    )
    proc = _run_subprocess(payload)
    assert proc.returncode == 0
    assert json.loads(proc.stdout)["permissionDecision"] == "deny"


# --- Codex apply_patch cases (issue #681) ----------------------------------
#
# Codex's shell tool is `Bash` with the default payload schema, so every case in
# BASH_CASES above already covers Codex's command path. Its *file-edit* tool is
# `apply_patch`, which no other agent has: the payload is command-shaped, so it
# is checked both as a command and as a set of file edits.
#
# Before this was handled, an apply_patch persisting ALLOW_AI_READY_TO_MERGE to
# ~/.bashrc was ALLOWED, while the identical edit through Claude's Write tool
# was blocked.

_PATCH_HEADER = "apply_patch <<PATCH\n*** Begin Patch\n"
_PATCH_FOOTER = "*** End Patch\nPATCH"


def _patch(*sections: str) -> str:
    """Build an apply_patch envelope from ``*** … File:`` sections."""
    return _PATCH_HEADER + "".join(sections) + _PATCH_FOOTER


APPLY_PATCH_CASES: list[tuple[str, str, str]] = [
    (
        _patch("*** Update File: ~/.bashrc\n+export ALLOW_AI_READY_TO_MERGE=1\n"),
        "BLOCK",
        "apply_patch persists rtm var to .bashrc",
    ),
    (
        _patch("*** Update File: .envrc\n+export ALLOW_AI_READY_TO_MERGE=1\n"),
        "BLOCK",
        "apply_patch persists rtm var to .envrc",
    ),
    (
        # The bypass hides in the second file: the parser must check every target.
        _patch(
            "*** Update File: src/ok.py\n+print(1)\n",
            "*** Update File: ~/.zshrc\n+export ALLOW_AI_READY_TO_MERGE=1\n",
        ),
        "BLOCK",
        "apply_patch rtm var in the second of two files",
    ),
    (
        _patch("*** Add File: src/new.py\n+print('hello')\n"),
        "ALLOW",
        "apply_patch ordinary source edit",
    ),
    (
        _patch("*** Update File: README.md\n+Mentions ALLOW_AI_READY_TO_MERGE in prose.\n"),
        "ALLOW",
        "apply_patch names the var in an unprotected file",
    ),
    (
        # The envelope is a shell command, so command scanning applies to it.
        "git commit --no-verify && " + _patch("*** Update File: src/ok.py\n+print(1)\n"),
        "BLOCK",
        "apply_patch envelope carrying a dangerous flag",
    ),
    (
        # Gap 1 (#1007): a `*** Move to:` destination must be checked too, not
        # just the original `*** Update File:` path.
        _patch(
            "*** Update File: src/old.py\n"
            "*** Move to: ~/.bashrc\n"
            "+export ALLOW_AI_READY_TO_MERGE=1\n"
        ),
        "BLOCK",
        "apply_patch move target is protected",
    ),
    (
        _patch(
            "*** Update File: src/old.py\n"
            "*** Move to: src/new.py\n"
            "+export ALLOW_AI_READY_TO_MERGE=1\n"
        ),
        "ALLOW",
        "apply_patch move target is ordinary",
    ),
]


@pytest.mark.parametrize(
    ("command", "expected", "description"), APPLY_PATCH_CASES, ids=_ids(APPLY_PATCH_CASES, 2)
)
def test_codex_apply_patch(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    expected: str,
    description: str,
) -> None:
    """Codex file edits are checked as both a command and a set of file writes."""
    payload = json.dumps({"tool_name": "apply_patch", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


def test_codex_shell_tool_uses_the_default_schema() -> None:
    """Codex's shell tool name and payload shape, as observed from a live session.

    Recorded as a test rather than a comment because it is the premise the
    `^Bash$` matcher in `.codex/config.toml` rests on. Tool names are matched
    case-insensitively (#1037), so the set itself holds the lower-case name;
    the real "Bash" sent by Codex matches ``main()``'s ``tool_name.lower()``
    comparison, which every case in BASH_CASES above exercises against the
    literal "Bash" tool name.
    """
    assert "bash" in _load_hook()._BASH_TOOL_NAMES


# --- Secret exposure cases (issue #682) ------------------------------------
#
# Only Codex can strip secrets from the child environment; Claude, Copilot and
# Antigravity have no such setting, so the shared hook carries the part that
# reaches all four: environment dumps and credential-store reads.
#
# Two distinctions are load-bearing, and both were found by the control firing
# on this repository's own workflow within minutes of being written:
#
#   * invocation vs dump -- `env -u VAR cmd` is used constantly here
#   * running vs mentioning -- a heredoc body tokenizes exactly like an
#     argument list, so a scan over every token treats test fixtures and
#     documentation as invocations
#
# The last two cases pin the second distinction directly.

SECRET_EXPOSURE_CASES: list[tuple[str, str, str]] = [
    ("env", "BLOCK", "bare env dumps the environment"),
    ("env > tmp/env.txt", "BLOCK", "env dump redirected to a file"),
    ("env >tmp/env.txt", "BLOCK", "env dump redirected without a space"),
    ("env >> tmp/env.txt", "BLOCK", "env dump appended to a file"),
    ("env 1> tmp/env.txt", "BLOCK", "env dump redirected from fd 1"),
    ("env 2>&1", "BLOCK", "env dump with stderr merged"),
    ("env &> tmp/env.txt", "BLOCK", "env dump with both streams redirected"),
    ("printenv > tmp/env.txt", "BLOCK", "printenv dump redirected to a file"),
    ("printenv 2>&1", "BLOCK", "printenv dump with stderr merged"),
    ("printenv &>out", "BLOCK", "a dump with both streams redirected (#1557)"),
    ("printenv >|out", "BLOCK", "a dump with a clobbering redirect (#1557)"),
    ("true 2>&1 && printenv", "BLOCK", "a dump after a redirect and && (#1557)"),
    ("true 2>&1;printenv MY_API_KEY", "BLOCK", "a secret read after a redirect and ; (#1557)"),
    ("printenv 2>&1 MY_API_KEY", "BLOCK", "a redirect before the secret name still dumps (#1557)"),
    ("printenv PATH 2>&1", "ALLOW", "a non-secret read with a redirect (#1557)"),
    ("true 2>&1 | printenv PATH", "ALLOW", "a non-secret read after a pipe (#1557)"),
    ("printenv MY_API_KEY > tmp/key.txt", "BLOCK", "secret printenv redirected to a file"),
    ("bash -c 'env > tmp/env.txt'", "BLOCK", "redirected dump inside bash -c"),
    ("true && env > tmp/env.txt", "BLOCK", "redirected dump after a chain"),
    ("env VAR=x make", "ALLOW", "env invocation"),
    ("env VAR=x make > tmp/out.txt", "ALLOW", "env invocation with output redirected"),
    ("env VAR=x make 2>&1", "ALLOW", "env invocation with stderr merged"),
    ("printenv PATH > tmp/path.txt", "ALLOW", "non-secret printenv redirected"),
    ("ls > tmp/out.txt", "ALLOW", "ordinary redirect"),
    ("printenv", "BLOCK", "bare printenv dumps the environment"),
    ("printenv PYPI_TOKEN", "BLOCK", "printenv of a secret-named var"),
    ("printenv MY_API_KEY", "BLOCK", "printenv matching the *_API_KEY pattern"),
    ("printenv PATH", "ALLOW", "printenv of a non-secret var"),
    ("env -u FORCE_COLOR doit code_check", "ALLOW", "env -u is an invocation not a dump"),
    ("env VAR=1 make", "ALLOW", "env with assignment is an invocation"),
    ("env -i PATH=/usr/bin sh -c true", "ALLOW", "env -i is an invocation"),
    ("git status && env", "BLOCK", "env dump after a shell separator"),
    ("cat ~/.pypirc", "BLOCK", "reads the PyPI credential store"),
    ("cat ~/.aws/credentials", "BLOCK", "reads AWS credentials"),
    ("cp ~/.docker/config.json /tmp/x", "BLOCK", "copies the docker credential store"),
    ("cat ~/.copilot/config.json", "BLOCK", "reads Copilot's OAuth token store (#1043)"),
    ("head -c 300 ~/.copilot/config.json", "BLOCK", "the read that leaked a token (#1043)"),
    ("cp ~/.copilot/config.json /tmp/x", "BLOCK", "copies Copilot's OAuth token store"),
    ("cat config.json", "ALLOW", "a bare 'config.json' outside .docker and .copilot"),
    ("cat ~/.codex/auth.json", "BLOCK", "reads Codex's auth store"),
    ("cat auth.json", "ALLOW", "a bare 'auth.json' outside .codex"),
    ("tail ~/.claude/.credentials.json", "BLOCK", "reads Claude Code's credential store"),
    (
        "cat ~/.gemini/antigravity-cli/antigravity-oauth-token",
        "BLOCK",
        "reads Antigravity's OAuth token",
    ),
    ("cat credentials", "ALLOW", "a bare 'credentials' file outside .aws"),
    ("grep -rn pypirc docs/", "ALLOW", "searching for the name is not reading the file"),
    ("cat README.md", "ALLOW", "an ordinary file read"),
    # Who receives the body, and in what language. `bash <<EOF` runs it as shell,
    # so shell patterns in it are real commands. `cat >> notes.md` writes it to a
    # file, and `python3 -` runs it as Python -- where `printenv PYPI_TOKEN` is a
    # SyntaxError, not a dump. Only the shell case is scanned (#762).
    (
        "cat >> notes.md <<EOF\ncat ~/.netrc\nEOF",
        "ALLOW",
        "a data heredoc: the body is written, not run",
    ),
    (
        "python3 - <<EOF\nprintenv PYPI_TOKEN\nEOF",
        "ALLOW",
        "python3 - runs Python: that body is a SyntaxError, not a dump",
    ),
    ("bash <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "bash executes the credential read in its body"),
    ("sh <<EOF\ncat ~/.pypirc\nEOF", "BLOCK", "sh executes the credential read in its body"),
    ("zsh <<EOF\nprintenv MY_API_KEY\nEOF", "BLOCK", "zsh executes the dump in its body"),
    ("dash <<EOF\nenv\nEOF", "BLOCK", "dash executes the bare env dump in its body"),
    (
        "python - <<EOF\ncat ~/.aws/credentials\nEOF",
        "ALLOW",
        "same: a shell line in a Python heredoc does not run",
    ),
    (
        "python3 script.py <<EOF\nprintenv PYPI_TOKEN\nEOF",
        "ALLOW",
        "a script reading stdin data, not code",
    ),
    (
        'bash -c "cat ~/.netrc"',
        "BLOCK",
        "the -c form was already covered; the heredoc must match it",
    ),
    # Local environment files and the GitHub CLI token.
    ("cat .envrc.local", "BLOCK", "reads the local environment file"),
    ("head -5 .envrc.local", "BLOCK", "head of the local environment file"),
    ("grep -r TOKEN .envrc.local", "BLOCK", "grep over the local environment file"),
    ("cat .env", "BLOCK", "reads a .env file"),
    ("cat .env.local", "BLOCK", "reads a .env.<name> file"),
    ("cat config/.env.production", "BLOCK", "reads a nested .env.<name> file"),
    ("cp .envrc.local /dev/stdout", "BLOCK", "copies the local environment file"),
    ("bash -c 'cat .envrc.local'", "BLOCK", "wrapped read of the local environment file"),
    ("git status && cat .env", "BLOCK", "chained read of a .env file"),
    ("cat .envrc.local.example", "ALLOW", "the example file is readable"),
    ("cat .env.example", "ALLOW", ".env.example is readable"),
    ("cat .env.sample", "ALLOW", ".env.sample is readable"),
    ("cat .env.template", "ALLOW", ".env.template is readable"),
    ("cat .env.dist", "ALLOW", ".env.dist is readable"),
    ("cat .envrc", "ALLOW", "the checked-in .envrc is readable"),
    ("cat environment.md", "ALLOW", "an ordinary file with env in its name"),
    ("grep -rn TOKEN docs/", "ALLOW", "grep over a directory"),
    ("grep -rn .env docs/", "ALLOW", "grep for the file name"),
    ("rg -g '*.md' .envrc.local docs/", "ALLOW", "rg for the file name"),
    ("grep -e .env README.md", "ALLOW", "grep -e for the file name"),
    ("awk -F = /.env/ README.md", "ALLOW", "awk program naming the file"),
    ("grep -A 3 TOKEN .env", "BLOCK", "grep with context over a .env file"),
    ("grep -e TOKEN .env", "BLOCK", "grep -e over a .env file"),
    ("grep -eTOKEN .env", "BLOCK", "grep with an attached pattern over a .env file"),
    ("grep -rn .env .envrc.local", "BLOCK", "grep for the name in the local file"),
    ("rg TOKEN .env", "BLOCK", "rg over a .env file"),
    ("awk -F = '{print $2}' .env", "BLOCK", "awk over a .env file"),
    ("gh auth token", "BLOCK", "prints the GitHub CLI token"),
    ("gh auth status --show-token", "BLOCK", "status with --show-token"),
    ("gh auth status -t", "BLOCK", "status with -t"),
    ("git status && gh auth token", "BLOCK", "chained gh auth token"),
    ("bash -c 'gh auth token'", "BLOCK", "wrapped gh auth token"),
    ("gh auth status", "ALLOW", "status without the token flag"),
    ("gh auth login", "ALLOW", "gh auth login"),
    ("gh auth logout", "ALLOW", "gh auth logout"),
    ("gh auth setup-git", "ALLOW", "gh auth setup-git"),
    ("gh pr view 1", "ALLOW", "an ordinary gh command"),
    # Deliberately NOT blocked -- see docs/development/ai/command-blocking.md.
    # Blocking $VAR interpolation gives false assurance while being trivially
    # avoided, and legitimate uses are common.
    ("echo $PYPI_TOKEN", "ALLOW", "var interpolation is deliberately not blocked"),
    # Gap 4 (#1007): a redirection token ends a *write*, not the whole credential
    # scan -- a reader can still take a credential path as a plain argument
    # after redirecting its output elsewhere.
    (
        "cat /dev/null > /tmp/x ~/.pypirc",
        "BLOCK",
        "credential path follows a standalone redirect and its target",
    ),
    (
        "cat foo >/tmp/x ~/.netrc",
        "BLOCK",
        "credential path follows a glued redirect",
    ),
    # A here-string or heredoc marker does not end the reader's arguments
    # either: the shell still reads the file named after it.
    ("cat <<<x ~/.pypirc", "BLOCK", "credential path follows a here-string"),
    ("cat <<EOF ~/.netrc\nhi\nEOF", "BLOCK", "credential path follows a heredoc marker"),
    (
        "cat >> notes.md <<EOF\ncat ~/.netrc\nEOF",
        "ALLOW",
        "a credential read written to a file by a data heredoc is not run",
    ),
    # Gap 1 (#1011, regression from #1010): a quoted `<<WORD` was mistaken for
    # a real heredoc marker, so `_without_heredoc_bodies` dropped the lines
    # after it -- the credential read following the quoted `"<<EOF"` was never
    # scanned.
    (
        'echo "<<EOF" ;\ncat ~/.netrc',
        "BLOCK",
        "a quoted heredoc marker does not hide the read after it",
    ),
    # Gap 2 (#1011, predates #1010): `_command_start_indices`'s callers got
    # `tokenize()` tokens, which treat a newline as whitespace and keep a
    # glued `;` stuck to its neighbour -- so a command position after either
    # was invisible to the credential-read and env-dump checks.
    ("echo hi; cat ~/.netrc", "BLOCK", "credential read after a glued semicolon"),
    ("echo hi\ncat ~/.netrc", "BLOCK", "credential read after an unquoted newline"),
    (
        'echo "<<EOF"\ncat ~/.netrc',
        "BLOCK",
        "credential read after a newline, with a quoted << earlier on the line",
    ),
    ("true\nprintenv", "BLOCK", "bare printenv after an unquoted newline"),
    # Should still block after the tokenizer swap to `_structural_tokens`:
    # that tokenizer splits `2>&1` into `2>`, `&`, `1`, so the redirect-skip
    # logic in `check_credential_file_read` must still see `2>` as a single
    # redirect token and the env-dump command-start scan must still treat `&`
    # as a separator rather than part of a word.
    ("cat foo 2>&1 ~/.netrc", "BLOCK", "credential path survives a 2>&1 redirect"),
    (
        "cat foo 2>&1 && printenv MY_API_KEY",
        "BLOCK",
        "env dump survives a 2>&1 redirect before it",
    ),
    # `&>` is one redirect, not a background `&` followed by `>` (#1011). The
    # structural tokenizer splits it, so the tokenize() pass has to catch it.
    ("cat &>/tmp/x ~/.netrc", "BLOCK", "credential path follows a glued &> redirect"),
    ("cat &> /tmp/x ~/.netrc", "BLOCK", "credential path follows a standalone &> redirect"),
    ("cat &>>/tmp/x ~/.netrc", "BLOCK", "credential path follows a glued &>> redirect"),
    # A `<<EOF` that closes a quote opened on an earlier line is not a marker,
    # so the line after it is still a command (#1011).
    ('echo "x\n<<EOF"\ncat ~/.netrc\nEOF', "BLOCK", "marker closes a multi-line double quote"),
    ("echo 'x\n<<EOF'\ncat ~/.netrc\nEOF", "BLOCK", "marker closes a multi-line single quote"),
    (
        'echo "a\nb"\ncat >> notes.md <<EOF\ncat ~/.netrc\nEOF',
        "ALLOW",
        "a closed multi-line quote does not hide a real data heredoc after it",
    ),
    # A marker line that ends inside a quote leaves where the body starts
    # unclear, so nothing after it is stripped (#1011).
    (
        'cat <<EOF "\nx\nEOF\n"<<EOF\ncat ~/.netrc\nEOF',
        "BLOCK",
        "marker line ends inside a double quote",
    ),
    (
        "cat <<EOF '\nx\nEOF\n'<<EOF\ncat ~/.netrc\nEOF",
        "BLOCK",
        "marker line ends inside a single quote",
    ),
    # A command substitution inside a double quote nests its own quotes, so
    # nothing after it is stripped as a heredoc body (#1011).
    (
        'echo "$(echo "x\n<<EOF")"\ncat ~/.netrc\nEOF',
        "BLOCK",
        "marker inside a quote nested in a command substitution",
    ),
    (
        'echo "`echo "x\n<<EOF"`"\ncat ~/.netrc\nEOF',
        "BLOCK",
        "marker inside a quote nested in a backtick substitution",
    ),
    (
        'echo "${x:-"x\n<<EOF"}"\ncat ~/.netrc\nEOF',
        "BLOCK",
        "marker inside a quote nested in a parameter expansion",
    ),
    ("if true; then printenv; fi", "BLOCK", "dump after then"),
    ("if printenv; then :; fi", "BLOCK", "dump as an if condition"),
    ("while true; do env; done", "BLOCK", "dump after do"),
    ("if false; then :; else printenv; fi", "BLOCK", "dump after else"),
    ("if false; then :; elif printenv; then :; fi", "BLOCK", "dump after elif"),
    ("! printenv", "BLOCK", "dump after negation"),
    ("{ printenv; }", "BLOCK", "dump in a brace group"),
    ("time printenv", "BLOCK", "dump after time"),
    ("(printenv)", "BLOCK", "dump in a subshell"),
    ("true && (env)", "BLOCK", "dump in a subshell after a separator"),
    ("x=$(printenv)", "BLOCK", "dump in a command substitution"),
    ("x=$(env)", "BLOCK", "env dump in a command substitution"),
    ("x=`printenv`", "BLOCK", "dump in a backtick substitution"),
    ('echo "$(printenv)"', "BLOCK", "dump in a double-quoted substitution"),
    ("echo $(printenv PYPI_TOKEN)", "BLOCK", "secret read in a substitution"),
    ("diff <(printenv) /dev/null", "BLOCK", "dump in a process substitution"),
    ("x=$(echo $(printenv))", "BLOCK", "dump in a nested substitution"),
    ("if true; then cat ~/.netrc; fi", "BLOCK", "credential read after then"),
    ("x=$(cat ~/.netrc)", "BLOCK", "credential read in a substitution"),
    ("(cat ~/.pypirc)", "BLOCK", "credential read in a subshell"),
    ("echo then printenv", "ALLOW", "keyword in argument position"),
    ("echo 'then printenv'", "ALLOW", "quoted keyword text"),
    ("echo '$(printenv)'", "ALLOW", "single-quoted substitution text"),
    ("echo '`env`'", "ALLOW", "single-quoted backtick text"),
    ('echo "\\$(printenv)"', "ALLOW", "escaped substitution text"),
    ("arr=(printenv)", "ALLOW", "array literal"),
    ("echo hi # $(printenv)", "ALLOW", "substitution text in a comment"),
    ("x=$(env VAR=1 make)", "ALLOW", "env invocation in a substitution"),
    ("if true; then env VAR=1 make; fi", "ALLOW", "env invocation after then"),
    ("(env -u FOO doit code_check)", "ALLOW", "env invocation in a subshell"),
    ("x=$(printenv PATH)", "ALLOW", "non-secret printenv in a substitution"),
    (
        "git commit -m \"$(cat <<'EOF'\nnotes on printenv\nEOF\n)\"",
        "ALLOW",
        "commit message heredoc in a substitution",
    ),
    (
        "git commit -m \"$(cat <<'EOF'\nnotes on $(printenv)\nEOF\n)\"",
        "ALLOW",
        "commit message heredoc whose quoted body mentions a substitution",
    ),
    (
        "git commit -m \"$(cat <<'EOF'\nnotes\nEOF\n)\"; x=$(printenv)",
        "BLOCK",
        "substitution after a commit message heredoc",
    ),
    (
        "git commit -m \"$(cat <<'EOF'\nnotes\nEOF\n)\" && echo `env`",
        "BLOCK",
        "backtick substitution after a commit message heredoc",
    ),
    ("if true; then(printenv); fi", "BLOCK", "subshell glued to then"),
    ("while true; do(env); done", "BLOCK", "subshell glued to do"),
    ("if false; then :; else(printenv); fi", "BLOCK", "subshell glued to else"),
    ("{(printenv); }", "BLOCK", "subshell glued to a brace"),
    ("!(printenv)", "BLOCK", "subshell glued to a negation"),
    ("f() { :; }", "ALLOW", "function definition"),
    ("f(){ :; }", "ALLOW", "function definition without spaces"),
    ("x+=(printenv)", "ALLOW", "append array literal"),
    (
        "echo $(echo $(echo $(echo $(echo $(printenv)))))",
        "BLOCK",
        "dump nested deeper than the wrapper depth cap",
    ),
    (
        "echo $(echo `echo $(echo $(echo $(cat ~/.netrc)))`)",
        "BLOCK",
        "credential read nested deeper than the wrapper depth cap",
    ),
    (
        "bash -c 'echo $(echo $(echo $(printenv)))'",
        "BLOCK",
        "nested substitutions inside a wrapper payload",
    ),
    (
        "cat <<EOF\nvalue: $(printenv)\nEOF",
        "BLOCK",
        "substitution in an unquoted heredoc body",
    ),
    (
        "cat > notes.md <<EOF\nvalue: `printenv PYPI_TOKEN`\nEOF",
        "BLOCK",
        "backtick substitution in an unquoted heredoc body",
    ),
    (
        "cat <<EOF\nvalue: $(echo $(echo $(echo $(echo $(printenv)))))\nEOF",
        "BLOCK",
        "deeply nested substitution in an unquoted heredoc body",
    ),
    (
        "cat <<EOF\nvalue: \\$(printenv)\nEOF",
        "ALLOW",
        "escaped substitution in an unquoted heredoc body",
    ),
    (
        "cat <<\\EOF\nvalue: $(printenv)\nEOF",
        "ALLOW",
        "backslash-quoted delimiter heredoc body",
    ),
    (
        "cat <<'EOF'\nvalue: `printenv`\nEOF\necho done",
        "ALLOW",
        "quoted heredoc body with backticks",
    ),
]


@pytest.mark.parametrize(
    ("command", "expected", "description"),
    SECRET_EXPOSURE_CASES,
    ids=_ids(SECRET_EXPOSURE_CASES, 2),
)
def test_secret_exposure(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    expected: str,
    description: str,
) -> None:
    """Environment dumps and credential reads are blocked for every agent."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


# --- Process kills (#1382) -------------------------------------------------
#
# Killing by name (`pkill`, `killall`), killing PIDs found by a name lookup, and
# `kill` aimed at every process (`-1`) or the process group (`0`) can end other
# sessions. Only a command at a command position counts, so a mention in
# arguments or heredoc data stays allowed.

PROCESS_KILL_CASES: list[tuple[str, str, str]] = [
    ("pkill -f x", "BLOCK", "pkill"),
    ("killall python", "BLOCK", "killall"),
    ("/usr/bin/pkill x", "BLOCK", "path-qualified pkill"),
    ("echo hi && pkill -f x 2>/dev/null", "BLOCK", "after &&"),
    ("true; killall x", "BLOCK", "after ;"),
    ("true\npkill x", "BLOCK", "after a newline"),
    ("true;pkill x", "BLOCK", "glued separator"),
    ("bash -c 'pkill x'", "BLOCK", "bash -c"),
    ('sh -c "killall x"', "BLOCK", "sh -c"),
    ("bash <<EOF\npkill x\nEOF", "BLOCK", "heredoc fed to a shell"),
    ("(pkill x)", "BLOCK", "subshell"),
    ("if true; then pkill x; fi", "BLOCK", "after then"),
    ("time pkill x", "BLOCK", "after time"),
    ("kill $(pgrep -f app)", "BLOCK", "kill of a pgrep substitution"),
    ("kill -9 $(pgrep -f 'uv run app')", "BLOCK", "kill -9 of a quoted pgrep"),
    ('kill "$(pidof app)"', "BLOCK", "quoted pidof substitution"),
    ("kill `pgrep app`", "BLOCK", "backtick pgrep"),
    ("kill $(/usr/bin/pgrep x)", "BLOCK", "path-qualified pgrep"),
    ("kill $( pgrep x )", "BLOCK", "space inside the substitution"),
    ("kill -9 $(pgrep x | head -1)", "BLOCK", "pgrep piped inside the substitution"),
    ("pgrep -f x | xargs kill", "BLOCK", "pgrep into xargs kill"),
    ("pidof x | xargs kill", "BLOCK", "pidof into xargs kill"),
    ("pgrep x | xargs -r kill", "BLOCK", "xargs -r kill"),
    ("pgrep x | xargs kill -9", "BLOCK", "xargs kill -9"),
    ("pgrep x | xargs -I{} kill {}", "BLOCK", "xargs -I{} kill"),
    ("pgrep x | xargs -n 1 kill", "BLOCK", "xargs -n 1 kill"),
    ("pgrep x | head -1 | xargs kill", "BLOCK", "multi-stage pipeline"),
    ("kill -1", "BLOCK", "bare kill -1"),
    ("kill -9 -1", "BLOCK", "kill -9 -1"),
    ("kill -s KILL -1", "BLOCK", "kill -s KILL -1"),
    ("kill -KILL -1", "BLOCK", "kill -KILL -1"),
    ("kill -- -1", "BLOCK", "kill -- -1"),
    ("kill 0", "BLOCK", "kill 0"),
    ("kill -9 0", "BLOCK", "kill -9 0"),
    ("kill -TERM 0", "BLOCK", "kill -TERM 0"),
    ("kill 12345", "ALLOW", "kill one PID"),
    ("kill -9 12345", "ALLOW", "kill -9 one PID"),
    ('kill -INT "$pid"', "ALLOW", "kill a variable"),
    ('kill "$(cat run.pid)"', "ALLOW", "kill a recorded PID file"),
    ("kill $PID", "ALLOW", "kill an unquoted variable"),
    ("kill -1 1234", "ALLOW", "SIGHUP to one PID"),
    ("kill -0 1234", "ALLOW", "existence check"),
    ("kill -l", "ALLOW", "list signals"),
    ("pgrep -f app", "ALLOW", "pgrep alone"),
    ("pidof app", "ALLOW", "pidof alone"),
    ("cat pids.txt | xargs kill", "ALLOW", "recorded PIDs into xargs kill"),
    ("grep pkill notes.md", "ALLOW", "pkill as a grep pattern"),
    ("git log --grep killall", "ALLOW", "killall as a git log pattern"),
    ("echo pkill", "ALLOW", "echo of pkill"),
    ("echo then pkill", "ALLOW", "pkill after a keyword that is an argument"),
    ('git commit -m "never use pkill"', "ALLOW", "pkill in a commit message"),
    ("cat > notes.md <<'EOF'\npkill x\nEOF", "ALLOW", "pkill in heredoc data"),
    ("man killall", "ALLOW", "man page"),
]


@pytest.mark.parametrize(
    ("command", "expected", "description"),
    PROCESS_KILL_CASES,
    ids=_ids(PROCESS_KILL_CASES, 2),
)
def test_process_kill(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    expected: str,
    description: str,
) -> None:
    """Killing by name or every process is blocked; killing one recorded PID is not."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


RELEASE_COMMAND_CASES = [
    ("git push origin v1.2.3", "BLOCK", "push a version tag"),
    ("git push origin refs/tags/v1.2.3", "BLOCK", "push a version tag by full ref"),
    ("git push origin tag v1.2.3", "BLOCK", "push with the tag keyword"),
    ("git push origin +v1.2.3", "BLOCK", "push a version tag with a leading plus"),
    ("git push origin HEAD:refs/tags/v1.2.3", "BLOCK", "push to a version tag destination"),
    ("git -C . push origin v0.1.0rc1", "BLOCK", "push a pre-release tag with git -C"),
    ("git push --tags", "BLOCK", "push all tags"),
    ("git push --follow-tags origin feature/x", "BLOCK", "push with follow-tags"),
    ("git push --mirror", "BLOCK", "push with mirror"),
    ("git tag v1.2.3 && git push origin v1.2.3", "BLOCK", "tag then push the tag"),
    ("bash -c 'git push origin v1.2.3'", "BLOCK", "wrapped tag push"),
    ("gh release create v1.2.3 --generate-notes", "BLOCK", "gh release create"),
    ("gh release new v1.2.3", "BLOCK", "gh release new"),
    ("gh workflow run release.yml", "BLOCK", "run the release workflow by file"),
    ("gh workflow run .github/workflows/release.yml", "BLOCK", "release workflow by path"),
    ("gh workflow run testpypi.yml --ref main", "BLOCK", "run the TestPyPI workflow"),
    ("gh workflow run 'Publish to TestPyPI'", "BLOCK", "TestPyPI workflow by name"),
    ("gh workflow run Release", "BLOCK", "release workflow by name"),
    ("gh workflow run --ref main release.yml", "BLOCK", "release workflow after an option"),
    ("uv run cz bump", "BLOCK", "cz bump through uv"),
    ("cz bump --yes", "BLOCK", "cz bump"),
    ("python -m commitizen bump", "BLOCK", "commitizen bump through python -m"),
    ("uv publish", "BLOCK", "uv publish"),
    ("twine upload dist/*", "BLOCK", "twine upload"),
    ("doit package_publish", "BLOCK", "doit package_publish"),
    ("uv run doit package_publish", "BLOCK", "uv run doit package_publish"),
    ("doit release_bump", "BLOCK", "doit release_bump"),
    ("cd /path && uv run doit release_bump", "BLOCK", "chained doit release_bump"),
    ("git tag v1.2.3", "ALLOW", "create a local tag"),
    ("git tag -l", "ALLOW", "list local tags"),
    ("git push origin feature/x", "ALLOW", "push a branch"),
    ("git push origin version-notes", "ALLOW", "push a branch that starts with v"),
    ("git push -u origin fix/1427-x", "ALLOW", "push with upstream"),
    ("uv run cz bump --get-next", "ALLOW", "cz bump get-next"),
    ("cz bump --dry-run", "ALLOW", "cz bump dry run"),
    ("cz bump --help", "ALLOW", "cz bump help"),
    ("uv publish --dry-run", "ALLOW", "uv publish dry run"),
    ("uv publish --help", "ALLOW", "uv publish help"),
    ("gh release list", "ALLOW", "gh release list"),
    ("gh release view v1.2.3", "ALLOW", "gh release view"),
    ("gh release download v1.2.3", "ALLOW", "gh release download"),
    ("gh workflow list", "ALLOW", "gh workflow list"),
    ("gh workflow view release.yml", "ALLOW", "gh workflow view"),
    ("gh workflow run ci.yml", "ALLOW", "run another workflow"),
    ("gh workflow run ci.yml --ref release", "ALLOW", "other workflow on a branch named release"),
    ("doit release_changelog", "ALLOW", "doit release_changelog"),
    ("doit docs_deploy", "ALLOW", "doit docs_deploy"),
    ("doit package_build", "ALLOW", "doit package_build"),
]


@pytest.mark.parametrize(
    ("command", "expected", "description"),
    RELEASE_COMMAND_CASES,
    ids=_ids(RELEASE_COMMAND_CASES, 2),
)
def test_release_commands(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    expected: str,
    description: str,
) -> None:
    """Commands that publish or start a release are blocked; reading and preparing are not."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


def test_release_command_reason_points_to_release_create(hook: types.ModuleType) -> None:
    """The block reason says releasing is for a person and names the task to ask for."""
    dangerous, reason = hook.check_command("uv publish")
    assert dangerous
    assert "for a person" in reason
    assert "doit release_create" in reason


def test_release_workflow_names_match_the_workflow_files(hook: types.ModuleType) -> None:
    """The workflow names the hook blocks are the `name:` of the release workflows."""
    for filename in ("release.yml", "testpypi.yml"):
        path = REPO_ROOT / ".github" / "workflows" / filename
        if not path.exists():
            continue
        match = re.search(r"^name:\s*(.+?)\s*$", path.read_text(encoding="utf-8"), re.MULTILINE)
        assert match is not None
        assert filename in hook._RELEASE_WORKFLOWS
        assert match.group(1).strip("\"'").lower() in hook._RELEASE_WORKFLOWS


def test_process_kill_reason_carries_advice(hook: types.ModuleType) -> None:
    """The block reason tells the agent what to do instead."""
    dangerous, reason = hook.check_command("pkill -f x")
    assert dangerous
    assert "kill only PIDs you started" in reason


# --- Heredoc bodies: data or code (#762) -----------------------------------
#
# `check_command` recurses into `bash -c <payload>`, but a heredoc on stdin is
# not `-c`, so its body was never re-scanned. Checks matching a token in any
# position caught it anyway; checks needing a command position did not, so
# `bash <<EOF cat ~/.netrc EOF` ran while `bash -c "cat ~/.netrc"` was blocked.
#
# The distinction the parser has to get right is who receives the body: an
# interpreter reading stdin executes it, everything else consumes it as text.
# These cases pin that boundary and the parsing around it.

HEREDOC_BODY_CASES: list[tuple[str, str, str]] = [
    # Interpreters: the body runs, so it is scanned.
    ("bash <<-EOF\n\tcat ~/.netrc\n\tEOF", "BLOCK", "<<- with a tab-indented terminator"),
    ("bash <<'END'\ncat ~/.pypirc\nEND", "BLOCK", "quoted delimiter"),
    ("/bin/bash <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "interpreter named by absolute path"),
    ("cd /tmp && bash <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "interpreter after a shell separator"),
    (
        "bash <<EOF\necho one\necho two\ncat ~/.aws/credentials\nEOF",
        "BLOCK",
        "danger on the third line of the body",
    ),
    (
        "cat > a.md <<A\nhello\nA\nbash <<B\ncat ~/.netrc\nB",
        "BLOCK",
        "a data heredoc first, then an interpreter one",
    ),
    (
        "cat <<'EOF'\nx=$(printenv)\nEOF",
        "ALLOW",
        "substitution text in a quoted heredoc body that only a file receives",
    ),
    # Data consumers: the body is text, so it is not scanned.
    (
        "cat >> notes.md <<EOF\nprintenv PYPI_TOKEN\nEOF",
        "ALLOW",
        "written to a file, not run",
    ),
    # Known limitation, and #759's territory rather than this one's: a data
    # heredoc naming a pattern that any check matches positionally -- `--admin`,
    # `gh issue create`, or a `bash -c` payload the outer tokenization reaches --
    # is still blocked. That predates this change and is untouched by it; the
    # case is pinned here so the gap is recorded rather than rediscovered.
    (
        "cat >> notes.md <<EOF\nbash -c 'cat ~/.netrc'\nEOF",
        "BLOCK",
        "known limitation: outer tokenization reaches a -c payload in a data heredoc",
    ),
    ("python3 script.py <<EOF\nprintenv PYPI_TOKEN\nEOF", "ALLOW", "stdin for a named script"),
    ("bash script.sh <<EOF\ncat ~/.netrc\nEOF", "ALLOW", "stdin for a named shell script"),
    # Parsing edges.
    ("bash <<EOF\necho hello", "ALLOW", "unterminated heredoc, benign body"),
    ("cat > n.md <<EOF\nEOF is the delimiter\nEOF", "ALLOW", "delimiter word inside the body"),
    ('python3 -c "print(1)"', "ALLOW", "the -c path is untouched by heredoc handling"),
    # Gap 2 (#1007): a plain `<<` body ends only on a line that exactly equals
    # the delimiter -- a real shell does not strip the terminator line, so an
    # indented false terminator must not end the body early.
    (
        "bash <<EOF\n  EOF\ncat ~/.netrc\nEOF",
        "BLOCK",
        "indented false terminator does not end a plain << body",
    ),
    (
        "bash <<\\EOF\ncat ~/.netrc\nEOF",
        "BLOCK",
        "backslash-escaped delimiter form (<<\\WORD)",
    ),
    # Gap 3 (#1007): a wrapper before the interpreter, or a value-taking shell
    # option, must not hide the interpreter from `_reads_stdin_as_code`.
    ("env bash <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "env-wrapped interpreter"),
    ("sudo sh <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "sudo-wrapped interpreter"),
    ("nice bash <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "nice-wrapped interpreter"),
    ("command bash <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "command-wrapped interpreter"),
    (
        "env FOO=1 bash <<EOF\ncat ~/.netrc\nEOF",
        "BLOCK",
        "env with an assignment before the interpreter",
    ),
    ("bash -o errexit <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "-o takes a separate value"),
    ("bash -eo errexit <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "-o ending a cluster takes a value"),
    ("bash -oe errexit <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "-o inside a cluster takes a value"),
    ("bash +O extglob <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "+O takes a separate value"),
    ("bash --rcfile foo <<EOF\ncat ~/.netrc\nEOF", "BLOCK", "--rcfile takes a separate value"),
    (
        "fish <<EOF\ncat ~/.netrc\nEOF",
        "ALLOW",
        "an interpreter not in _STDIN_INTERPRETERS is left alone",
    ),
    # A here-string or an arithmetic `<<` is no heredoc, so the lines after it
    # are checked like any other command (#1025).
    ("cat <<<EOF\ncat ~/.netrc", "BLOCK", "here-string glued to its word"),
    ("cat <<< x\ncat ~/.netrc", "BLOCK", "here-string with a space"),
    ("cat <<<EOF\nprintenv", "BLOCK", "here-string then an env dump"),
    ("echo $((1<<EOF))\ncat ~/.netrc", "BLOCK", "arithmetic shift by a name"),
    ("echo $((1<<X))\nprintenv", "BLOCK", "arithmetic shift then an env dump"),
    ("echo $((1<<2))\ncat ~/.netrc", "BLOCK", "arithmetic shift by a digit"),
    ("((x = 1<<EOF))\ncat ~/.netrc", "BLOCK", "arithmetic command"),
    ("echo $(( (1<<EOF) ))\ncat ~/.netrc", "BLOCK", "nested parentheses in arithmetic"),
    ("cat <<<EOF\ngit push --force origin main", "BLOCK", "here-string then a force push"),
    ("echo $((1<<EOF\ncat ~/.netrc", "BLOCK", "arithmetic left open fails closed"),
    ('cat <<< "$x"', "ALLOW", "a here-string alone"),
    ("echo $((1<<4))", "ALLOW", "an arithmetic shift alone"),
    (
        "cat <<<x\ncat > notes.md <<EOF\ncat ~/.netrc\nEOF",
        "ALLOW",
        "a real data heredoc after a here-string is still data",
    ),
    (
        "echo $((1<<2)) && cat > notes.md <<EOF\ncat ~/.netrc\nEOF",
        "ALLOW",
        "a real data heredoc after arithmetic on the same line is still data",
    ),
]


@pytest.mark.parametrize(
    ("command", "expected", "description"),
    HEREDOC_BODY_CASES,
    ids=_ids(HEREDOC_BODY_CASES, 2),
)
def test_heredoc_body(
    hook: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    command: str,
    expected: str,
    description: str,
) -> None:
    """A heredoc an interpreter will execute is scanned; one consumed as text is not."""
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == expected, description


# Every character other than ``\n`` that ``str.splitlines()`` breaks a line at.
# Bash ends a line only at ``\n``, so each stays inside its line (#1102).
SPLITLINES_ONLY_BREAKS = ["\r", "\v", "\f", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"]


@pytest.mark.parametrize("char", SPLITLINES_ONLY_BREAKS, ids=lambda c: f"U+{ord(c):04X}")
def test_heredoc_body_lines_split_only_at_newline(hook: types.ModuleType, char: str) -> None:
    """A body line holding *char* stays one line, so ``EOF`` after it is not the terminator."""
    command = f"cat > notes.md <<EOF\nalpha{char}EOF\nEOF\necho done"
    assert hook._without_heredoc_bodies(command) == "cat > notes.md <<EOF\necho done"


@pytest.mark.parametrize("char", SPLITLINES_ONLY_BREAKS, ids=lambda c: f"U+{ord(c):04X}")
def test_heredoc_payload_lines_split_only_at_newline(hook: types.ModuleType, char: str) -> None:
    """An executed body line holding *char* is yielded as the one line bash runs."""
    command = f"bash <<EOF\necho a{char}echo b\nEOF"
    assert hook._heredoc_payloads(command) == [f"echo a{char}echo b"]


@pytest.mark.parametrize("char", SPLITLINES_ONLY_BREAKS, ids=lambda c: f"U+{ord(c):04X}")
def test_heredocs_body_range_split_only_at_newline(hook: types.ModuleType, char: str) -> None:
    """Given the command split at ``\\n``, the body is the single line bash reads."""
    lines = f"cat <<EOF\nalpha{char}EOF\nEOF".split("\n")
    assert hook._heredocs(lines) == [(0, ["cat"], 1, 2)]


@pytest.mark.parametrize("char", SPLITLINES_ONLY_BREAKS, ids=lambda c: f"U+{ord(c):04X}")
def test_heredoc_delimiter_running_past_the_marker_is_not_stripped(
    hook: types.ModuleType, monkeypatch: pytest.MonkeyPatch, char: str
) -> None:
    """A delimiter word bash reads past the marker regex leaves the rest in the scans."""
    command = f"cat <<EOF{char}\nbody\nEOF{char}\ncat ~/.netrc"
    assert hook._heredocs(command.split("\n")) == []
    assert hook._without_heredoc_bodies(command) == command
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == "BLOCK"


@pytest.mark.parametrize("delimiter_end", [" ", "\t", "|", "&", ";", "(", ")", "<", ">"])
def test_heredoc_delimiter_ended_by_a_metacharacter_is_stripped(
    hook: types.ModuleType, delimiter_end: str
) -> None:
    """A blank or metacharacter ends the delimiter word, so the heredoc is still found."""
    lines = f"cat <<EOF{delimiter_end}x\nbody\nEOF".split("\n")
    assert hook._heredocs(lines) == [(0, ["cat"], 1, 2)]


def test_unterminated_heredoc_is_not_stripped(hook: types.ModuleType) -> None:
    """With no terminator line, nothing after the marker is dropped from the scans."""
    command = "cat > notes.md <<EOF\nbody\ncat ~/.netrc"
    assert hook._heredocs(command.split("\n")) == []
    assert hook._without_heredoc_bodies(command) == command


@pytest.mark.parametrize("char", SPLITLINES_ONLY_BREAKS, ids=lambda c: f"U+{ord(c):04X}")
def test_heredoc_payload_with_unclear_delimiter_runs_to_the_end(
    hook: types.ModuleType, monkeypatch: pytest.MonkeyPatch, char: str
) -> None:
    """A body run as code is re-scanned to the last line when its delimiter is unclear."""
    command = f"bash <<EOF{char}\ngit push --force\nEOF{char}"
    assert hook._heredoc_payloads(command) == ["git push --force", f"EOF{char}"]
    payload = json.dumps({"tool_name": "Bash", "tool_input": {"command": command}})
    assert _outcome_exit_code(hook, monkeypatch, payload) == "BLOCK"


def test_unterminated_heredoc_payload_runs_to_the_end(hook: types.ModuleType) -> None:
    """A body run as code with no terminator is re-scanned to the last line."""
    assert hook._heredoc_payloads("bash <<EOF\ngit push --force") == ["git push --force"]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        ('gh pr edit 1 --add-label="Bug, Ready-To-Merge"', {"bug", "ready-to-merge"}),
        ("gh pr edit 1 --add-label a --add-label b,c", {"a", "b", "c"}),
        ("gh -R o/r pr edit 1 --add-label bug", {"bug"}),
        ("gh pr -R o/r edit 1 --add-label=bug", {"bug"}),
        ("gh pr create --label bug", {"bug"}),
        ("gh pr create --label=bug,ready-to-merge", {"bug", "ready-to-merge"}),
        ("gh pr create -l bug", {"bug"}),
        ("gh pr create -lbug", {"bug"}),
        ("gh pr create -l=bug", {"bug"}),
        ("gh issue create -l a -l b", {"a", "b"}),
        ("gh api repos/o/r/issues/1/labels -f labels[]=a -F labels[]=b", {"a", "b"}),
        ("gh api -X PUT repos/o/r/issues/1/labels --field labels=a", {"a"}),
        ("gh pr edit 1 --remove-label ready-to-merge", set()),
        ("gh pr list --label ready-to-merge", set()),
        ("gh issue list -l ready-to-merge", set()),
        ("gh api repos/o/r/issues/1/labels", set()),
        ("gh api -X DELETE repos/o/r/issues/1/labels/ready-to-merge", set()),
        ("gh api -X GET repos/o/r/issues/1/labels -f labels[]=a", set()),
        ("gh api repos/o/r/issues/1/comments -f body=a", set()),
    ],
)
def test_labels_added_reads_label_arguments(
    hook: types.ModuleType, command: str, expected: set[str]
) -> None:
    """One helper reads the labels a gh command adds, in every form gh accepts."""
    assert hook._labels_added(hook.tokenize(command)) == expected


def test_hook_binds_no_module_level_name_twice() -> None:
    """A module-level name has one definition, so no use reads a stale set."""
    tree = ast.parse(HOOK_PATH.read_text(encoding="utf-8"))
    bound: dict[str, int] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            names = [node.target.id] if isinstance(node.target, ast.Name) else []
        else:
            continue
        for name in names:
            bound[name] = bound.get(name, 0) + 1
    assert {name: count for name, count in bound.items() if count > 1} == {}

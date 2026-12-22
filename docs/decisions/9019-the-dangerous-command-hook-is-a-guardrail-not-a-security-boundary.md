---
title: "ADR-9019: The dangerous-command hook is a guardrail, not a security boundary"
description: The dangerous-command hook guards against a non-adversarial agent, not a determined one
date: 2026-08-29
audience:
  - contributors
tags:
  - adr
  - ai
  - hooks
  - security
---

# ADR-9019: The dangerous-command hook is a guardrail, not a security boundary

## Status
Accepted

## Decision
The dangerous-command hook is a **guardrail against a non-adversarial agent, not a boundary
against a determined one.** ADR-9005 decided to block commands at the tool level; this decides
*what* it should block and *how far* it should go to do it.

**Three categories, deliberately different in value:**

| category | examples | what it is doing | tolerance |
| :--- | :--- | :--- | :--- |
| **1. Workflow redirect** | `gh pr create` → `doit pr_create`, `gh issue create`, `uv add`, `doit release_create`, `ready-to-merge` | process compliance; the *message* is the product | false positives cheap; false negatives cost a template |
| **2. Damage guardrail** | `rm -rf ~`, `git reset --hard`, force-push or delete a protected branch, `--no-verify`, `--admin` | irreversible harm from a careless agent | highest value per line; both error kinds matter |
| **3. Accidental exposure** | `env`, `printenv SECRET`, `~/.netrc`, `~/.aws/credentials` | tripwire against a secret reaching a transcript | trivially avoided by design; precision here buys little |

All three assume the agent is **not trying to evade the hook**. An agent that types `rm -rf ~` meant
it as a shortcut. This assumption is what makes pattern matching a reasonable instrument at all, and
it is the reason none of the categories justify unbounded effort.

**Scope of that assumption.** The ordinary ways to write a blocked command are in scope, and the
hook should stop them: quoting, option order, `--opt=value` against `--opt value`, git global
options before the subcommand, and an absolute path to the command. An agent produces
these by accident. A shape deliberately built to hide a command from the hook is out of scope; see
the bypass-report bullet under Consequences.

**Two layers of scanning, and each stays in its lane:**

- **Precise layer** — the command line proper, plus payloads that are *provably shell*:
  `bash/sh/zsh/dash -c <payload>`, `eval`, a heredoc fed to a shell's stdin (`bash <<EOF`), and the
  bodies of command substitutions, process substitutions and subshells.
  These are re-scanned by `check_command` with every check, including the position-sensitive ones
  (`check_env_dump`, `check_credential_file_read`).
- **Crude layer** — a flat `shlex` token scan over the whole command string, matching a pattern in
  any position. A catch-all tripwire.

**Rules that follow, and are the operative part of this decision:**

1. **Never trade crude-layer coverage for precision.** The over-matching is the feature: it needs no
   allowlist, so it covers interpreters nobody has thought about.
2. **Add a payload to the precise layer only when the payload is shell.** Not Python, Perl, Ruby or
   JavaScript: shell patterns inside those are string literals, and the real risk in them
   (`os.system("cat ~/.netrc")`) is not shell-shaped, so scanning buys false positives and no
   coverage.
3. **Crude-layer false positives are fixed by convention, not by making the crude layer smarter.**
   A heredoc that names a blocked pattern in prose is blocked; the answer is to pass the text by
   file (#759), not to teach the scanner to recognise prose.
4. **Do not spend complexity on category 3.** It is already documented as not-a-boundary. Precision
   there is false assurance.

## Rationale
The principle already existed in `command-blocking.md`, stated for one case:

> `$VAR` interpolation is deliberately **not** blocked: legitimate uses are common, and blocking it
> would give false assurance while being trivially avoided.

That is the correct test. It had never been generalised, so each new question — *should the hook see
inside a heredoc?* — was re-argued from scratch and answered inconsistently. The immediate cause of
this ADR is two issues that pointed in opposite directions (#759, over-blocking prose; #762,
under-blocking executed bodies) and turned out to be the same design question.

**Both plausible "fix the false positive" routes were measured, and both cost real coverage:**

| candidate | what it un-blocks |
| :--- | :--- |
| strip heredoc bodies whose receiver consumes them as data | `perl <<EOF` / `rm -rf ~`, `ruby <<EOF` / `--admin`, `node <<EOF` / `git push --force origin main`, `ssh host <<EOF` / `rm -rf ~` |
| make wrapper detection position-aware | `xargs bash -c`, `find -exec bash -c`, `timeout 5 bash -c` |

Every one of those is blocked today **only** because the crude layer over-matches. Trading four
category-2 blocks for one cosmetic false positive is the wrong direction, and a *more correct* shell
parser makes it worse, not better: a parser that understood heredoc ownership would stop flagging
`perl <<EOF` / `rm -rf ~` unless it also modelled Perl, and that regress is unbounded.

Rule 2 was learned the same way. An earlier draft of #762 included `python3 - <<EOF` as an
interpreter whose body should be scanned. It is not:

```console
$ python3 - <<'PY'
printenv PATH
PY
SyntaxError: invalid syntax
```

The body is Python. `printenv PYPI_TOKEN` there does not dump anything, it crashes — so the
pre-existing test case marking it `ALLOW` and labelling it "heredoc *mentioning* a dump" was right,
and the draft that flipped it to `BLOCK` was wrong.

## Consequences
- **Known false positives are accepted and recorded** rather than engineered away: prose naming a
  blocked pattern inside `cat > file <<EOF`, `gh ... --body-file - <<EOF`, or a `bash -c` payload
  quoted inside a data heredoc. Conventions the repo already has — the Write tool over
  `cat <<EOF`, `--body-file=<path>` over `-` — avoid all of them.
- **#762 is the last precision addition of its kind.** It closes a real inconsistency and makes the
  enforced-processes table true, but everything it newly blocks is category 3; every category-2
  pattern in a shell heredoc was already caught by the crude layer. Under rule 4 it would not be
  proposed today, and this ADR exists partly so the next one is not.
- **Future "should the hook catch X" is answered by category and rule**, not re-argued. If X is
  category 3 and needs new parsing, the answer is no.
- **A heredoc-boundary misread is fixed in the boundary finder, not by scanning bodies too.**
  #1025 showed a here-string (`<<<`) or an arithmetic shift (`$((1<<EOF))`) read as a heredoc
  start, hiding the lines after it from the credential and env-dump checks. The finder was fixed,
  because an ordinary `cmd <<< "$x"` hits it. The fail-closed alternative, re-running those checks
  on the full command with bodies included, was declined: it re-blocks every data heredoc whose body
  names a credential read or an env dump, ten recorded `ALLOW` cases among them.
- **A bypass report is actionable only when an agent could produce the shape by accident.** A
  shape built to slip past the hook (`cat <<<EOF` then `cat ~/.netrc` on the next line) is a
  category-3 gap by construction; the parse bug under it may be worth fixing, the bypass is not.
  Ending the cycle of shape-by-shape fixes (#1007, #1011, #1023, #1025) needs a real shell parser,
  which is a separate decision.
- **The hook does not protect its own files.** The entry file, the parts in `command_hook/`, the
  launcher and the hook wiring in each agent's settings can be edited, emptied or removed like any
  other file. Changing the hook is ordinary work in this repository, and blocking it would block
  that work; an agent that sets out to switch the hook off is outside the scope above. A part that
  cannot load makes the hook deny (below); any other change to these files takes effect as
  written, so review it as you would any change to the hook (#1503).
- **The hook stays small enough to audit, and a test checks it.** Every agent depends on it; the
  cost of a subtle mistake in it is higher than the cost of the false positives it produces. The
  hook is the entry file `tools/hooks/ai/block-dangerous-commands.py`, which every host still
  starts, plus the parts in `tools/hooks/ai/command_hook/` beside it (#1489). The parts hold the
  lexer, the shared command reader, the payload readers and the rule categories: protected
  files (`env_files.py`), git (`git_rules.py`), GitHub (`github_rules.py`), destructive commands
  (`destructive.py`), process kills (`processes.py`) and secret exposure (`exposure.py`). The persistence checks are in
  `persistence.py`, with the files they write to found by `write_targets.py` and the patch files
  they read by `patch_files.py`. The entry
  file keeps what tests patch on it (`get_current_branch`, `_envrc_example_modified`,
  `_parse_input`, `_PAYLOAD_CWD`, `_PATCH_READ_LIMIT`), `SECRET_ENV_PATTERNS`, `check_command` and
  the host contracts. It passes the pieces a rule needs from it as arguments (`branch_at`,
  `is_secret_name`, `example_modified`, the start directory, the patch read limit), so a patch on the entry file still reaches the rule.
- **A part that cannot load denies.** The entry file loads the parts in one `try` that also binds
  the names it takes from them, so a missing, unreadable, empty, truncated or raising part ends in
  `_fail_closed`: both deny keys on stdout, a message on stderr and exit 2. The reason names the
  directory and the part. Imported by a test, the same failure raises. The entry file copied
  without the directory denies every command and edit it receives. The parts import only from the
  parts above them and use no `global` statement.
- **Two limits, both in a test.** A test counts the lines (`len(text.splitlines())`, read as UTF-8)
  of the entry file and of every part. `HOOK_FILE_LINE_LIMIT = 1000` applies to each file, so no
  part becomes the new single file; `HOOK_LINE_LIMIT = 5800` applies to all of them together. The
  total rose from 5400 because the split adds module headers, imports, the name bindings and the
  loader, about 370 lines. The limits are the present sizes rounded up. They are not targets. When
  the hook goes over, the failure says what this record asks: make something smaller or remove
  something first, or raise the limit in the same change with the reason written here. The test also
  requires this record to contain both limits as written, so a raise cannot skip the record. The
  per-file limit was lowered from 3900 to 2400 once the rule categories moved into parts, and to
  1000 once the persistence checks moved too; the largest file is now under that.
- **The size test is template-owned.** The hook ships to projects, and a project may extend it. The
  file survives configuration, but the limit is the template maintainers' budget, so the test is
  listed in `TEMPLATE_OWNED_TEST_FILES` and a project that extends the hook does not fail CI on it.
  This reads [ADR-9017](9017-template-tooling-and-its-tests-are-template-owned.md)'s rule (a test is
  template-owned when its target does not survive configuration) as covering the limit as well as
  the file.
- This constrains contributors who will reasonably want to close a demonstrated gap. The constraint
  is deliberate: a demonstrated gap in category 3 is not sufficient reason to add parsing.

## Related Issues
- Issue #762: interpreter heredoc bodies escaped the position-sensitive checks — the precise-layer
  addition this ADR bounds
- Issue #759: the hook scans heredoc bodies, so commit messages naming a blocked pattern are
  refused — the crude-layer false positive this ADR declines to fix in the matcher
- Issue #678: git global options, refspecs and shell wrappers — an earlier round of the same
  precise-versus-crude question
- Issue #1025: a here-string or arithmetic `<<` misread as a heredoc start — the boundary-finder
  fix, and the fail-closed body scan this ADR declines
- Issue #1037: Copilot and unrecognised edit tools fell through to allow, and the Bash
  env-persistence check needed the literal var name — both closed as coverage gaps in ordinary
  use, not as evasions this ADR puts out of scope
- Issue #1146: command starts after shell keywords, and substitution and subshell bodies, are
  provably shell and join the precise layer
- Issue #1467: the size rule became a checked limit, the scope of the evasion assumption was made
  explicit, and the size test was assigned to the template
- Issue #1489: the hook became an entry file plus parts in `command_hook/`, with a limit per file
  and one for the total
- Issue #1503: the record says that the hook does not protect its own files
- ADR-9005: the decision to block at the tool level, which this scopes

## Related Documentation
- [AI Command Blocking](../development/ai/command-blocking.md) — the pattern tables, the deny
  contracts, and the category-3 threat model this generalises
- [AI Enforcement Principles](../development/ai/enforcement-principles.md) — why enforcement lives
  in code rather than instructions, and the Block and Redirect pattern category 1 depends on
- [ADR-9005](9005-ai-agent-command-restrictions.md) — the mechanism decision this builds on
- [ADR-9017](9017-template-tooling-and-its-tests-are-template-owned.md) — the ownership rule the
  size test applies

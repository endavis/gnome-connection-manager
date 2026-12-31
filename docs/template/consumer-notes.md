---
title: Consumer Notes
description: Breaking changes and behaviour changes that arrive when a project syncs from the template.
---

# Consumer Notes

Changes that **reach a downstream project through the sync path** and need action, or need
explaining when someone notices them. Newest first.

This page exists because the alternative failed. The `sha256` change below was documented in
ADR-9015 and in the install-tools reference, and neither is read during a sync — so a project
syncing `tools/doit/install_tools.py` got a runtime abort with no prior warning. Per-topic docs are
the right home for *how a thing works*; this is the home for *what will change under you*.

Read it after `bootstrap.py --sync` and before adopting drift. It is also linked from
[Files to Review Carefully](updates.md#files-to-review-carefully) and the
[AI Sync Checklist](ai-sync-checklist.md).

## Breaking

### `manage.py repo` and the wizard apply the committed settings file

**What changed.** Repository settings, security features, branch rules, CodeQL default setup and
the Pages source are in `.github/repo-settings.toml`. `manage.py repo` and the setup wizard apply
that file and no longer read the template repository's live settings or labels (#1487, ADR-9034).
`doit repo_settings_sync` applies it on its own; `doit repo_settings_check` compares it with the
live repository and changes nothing.

**Who breaks.** A project that syncs `tools/pyproject_template/` without the new files:
`manage.py repo` now returns 1 before sending anything when `.github/repo-settings.toml`,
`.github/labels.yml` or `uv` is missing. It no longer changes the repository description, and the
label step no longer falls back to the template's labels.

**What to do.**

1. Adopt `.github/repo-settings.toml`, `.github/labels.yml`, `tools/doit/repo_settings_file.py`,
   `tools/doit/repo_sync.py` and `tools/doit/github.py` together.
2. Run `doit repo_settings_check` and edit the file to keep your own values. A key you leave out is
   not managed.
3. Preview with `doit repo_settings_sync --dry-run`, then apply it with `doit repo_settings_sync`.
4. Know that the wizard now applies the settings, labels and branch rules after its last push to
   `main`, so an aborted run leaves all three unapplied until `manage.py repo` is run.

### Every doit task was renamed to `<target>_<action>`, with no aliases

**What changed.** Every doit task except `default` is now named for the target it acts on, then
the action: `issue` became `issue_create`, `pr` became `pr_create`, `check` became `code_check`,
`test` became `code_test`, `skills_sync` became `agent_skills_sync`, and so on. The old names are
removed, not aliased (#1370, #1372, ADR-9033).

**Who breaks.** Everything outside the synced files that still calls an old name:

- shell aliases, scripts and muscle memory;
- CI and hooks that are not part of the template's synced workflows;
- your own docs, skills and agent instructions, including lines you customized that a 3-way merge
  cannot rename, and a local copy of the `template-sync` skill older than the rename, which is
  the first thing a syncing agent reads.

**What it looks like.** doit refuses the old name:

```
ERROR: Invalid parameter: "check". Must be a command, task, or a target.
```

and `doit code_check` fails on any doc that still names an old task, through the new
`tests/test_doc_doit_commands.py`:

```
FAILED tests/test_doc_doit_commands.py::test_doc_names_only_real_doit_tasks[docs/development/ci-cd-testing.md]
```

The assertion message lists the old names it found in that file.

**The fix.** Replace each old name with its new one from the
[ADR-9033 migration table](../decisions/9033-doit-task-names-lead-with-the-target-they-act-on.md#migration-table),
then run `doit code_check` until the doc test passes. `doit list` shows the new names.

### `/claude:plan`, `/claude:implement`, `/ghi-finalize` and the per-agent plan/implement matrix are gone

**What changed.** The three-step chain — `/<ai>:plan`, `/<ai>:implement`, `/ghi-finalize` — and the
28-file per-agent plan/implement matrix (`.claude/commands/{claude,codex,copilot,antigravity}/{plan,implement}.md`,
`.github/skills/*-{plan,implement}/`, `.agents/skills/{codex,antigravity}-{plan,implement}/`,
`.agents/skills/delegate-*-{plan,implement}/`) are all removed, along with `.claude/commands/ghi-finalize.md`
and `.agents/skills/ghi-finalize/`. One shared skill, `implement-issue`
(`.agents/skills/implement-issue/SKILL.md`, generated for Claude by `doit agent_skills_sync`), replaces
all of it: say "implement issue N" and it decides whether to plan, posts the plan without an
approval wait, implements with tests, validates, commits, pushes, opens the PR, and fixes CI for up
to 3 rounds.

**Who breaks.** Any project or script invoking `/claude:plan`, `/claude:implement`, `/ghi-finalize`,
or any host's `plan`/`implement` self-action or cross-agent bridge (`$codex-plan`, `/copilot-implement`,
`antigravity-plan`, `delegate-*-plan`, `delegate-*-implement`, and so on). Any customization of one
of those files is lost — there is nothing left to move it into, since the replacement is a single
behavior, not a per-agent file.

**What it looks like.** The commands and skills simply no longer exist; a host will report it does
not recognize the slash command or skill name.

**The fix.** Use "implement issue N" (or "implement issue N with \<agent\>" to hand the coding step
to a specific agent) instead of the old three-step chain. `tests/agent_roster.py`'s presence markers
moved from each agent's `*-plan` directory to its `*-review` directory — if you keyed any local
tooling off the old marker paths, update it to `*-review`.

**Why it is not optional.** The old chain required two separate approval waits (plan, then commit)
and carried 28 nearly-identical files across four agents. `implement-issue` collapses both the
approval waits and the duplication; see
[ADR-9024](../decisions/9024-one-implement-issue-skill-takes-an-issue-to-a-green-pr.md) and
[Cross-Agent Delegation Matrix](../development/ai/cross-agent-delegation.md).

### `install_tools` requires `sha256` for untrusted hosts

**What changed.** A download from any host outside `IMPLICITLY_TRUSTED_HOSTS` — `github.com`,
`objects.githubusercontent.com`, `raw.githubusercontent.com`, `api.github.com` — must now be
accompanied by an expected digest. Without one the install aborts with `IntegrityError` before the
file is made executable.

**Who breaks.** Any caller passing `url_template` for a non-GitHub host. That is precisely the case
`url_template` was introduced for (ADR-9015 names `releases.hashicorp.com`, terraform and opentofu),
so the projects most likely to hit this are the ones the feature was built for.

**What it looks like.**

```
IntegrityError: https://releases.hashicorp.com/... is outside ['api.github.com',
'github.com', 'objects.githubusercontent.com', 'raw.githubusercontent.com'] and no
sha256 was given. Pass sha256= to install_tool()/create_install_task() naming the
digest you expect
```

**The fix.** Pass the digest you expect. `sha256` accepts a single string, or a dict keyed the same
way as `asset_patterns` when the digest differs per platform:

```python
create_install_task(
    name="terraform",
    url_template="https://releases.hashicorp.com/terraform/{version}/terraform_{version}_{os}_{arch}.zip",
    sha256={"linux-x86_64": "…", "darwin-arm64": "…"},
)
```

Publishers of this kind ship a checksums file alongside the release; take the digest from there
rather than computing it from a download you have not yet verified.

**Why it is not optional.** `url_template` fetches from arbitrary third parties, which is exactly
where an implicit trust assumption should not be extended. See
[install-tools framework](../development/install-tools-framework.md) and ADR-9015.

## Needs a one-off action

### `[tool.hatch.version] tag-pattern` accepts `v` tags only

The template's pattern was `^(?:v|d)(?P<version>.+)$`; it is now `^v(?P<version>.+)$`, matching
commitizen's `tag_format = "v$version"` (#1526). Nothing in the release flow makes a `d` tag. If
your project does use `d` tags, keep your own pattern in `pyproject.toml` when you adopt the
change; the shipped tag-pattern test then fails, so change or drop that test too. A
project with another `tag_format` sets the pattern to match it. A project with a static version has
no `[tool.hatch.version]` and needs nothing.

### The source distribution holds the package, not the repository

`pyproject.toml` gains `[tool.hatch.build.targets.sdist]` with an anchored include list: the
package, `README.md`, `LICENSE`, `CHANGELOG.md` and `pyproject.toml`, and no tests (#1525). Before,
hatchling packed nearly every tracked file, about 500, into the sdist. The generated
`_version.py` is still included, and a test builds the sdist and checks its contents.
After syncing `pyproject.toml`, keep your package name in the list. A project whose sdist needs more
files, such as its tests or a data directory outside the package, adds them to `include`, with a
leading `/` so a nested file of the same name does not match.

### `package_wheel_check` checks the version and the data files

`doit package_wheel_check` now fails when a tracked non-Python file under the package is missing
from the wheel, and takes `--expect-version` to compare the wheel's version with a release tag
(#1531). `release.yml` and `testpypi.yml` pass the tag. A project that syncs `tools/doit/build.py`
may see `data file missing from wheel` for a file its build leaves out, such as one excluded by its
hatch settings: add it to the wheel, or untrack it. Outside a git checkout the data check is skipped
with a note. A project that syncs only the workflows without `build.py` gets an unknown-option error,
so adopt `tools/doit/build.py` with them.

### Doc pages are checked for the project's own commands and imports

**Who.** Any project that adopts `tests/test_doc_commands_and_imports.py` (with `tests/doc_scan.py`).

**What changed.** The new test reads the code blocks of `README.md` and `docs/**/*.md` (not `docs/template/` or `docs/decisions/`). A shell line that runs a `[project.scripts]` entry must use a command the click group has, and a `from <package> import ...` or `import <package>` in a Python block must resolve (#1534). Before this, a page could keep a command or import the project had lost and stay green.

**What to do.** A synced project whose pages are stale fails until it fixes, marks or deletes them. A block that shows code the reader is meant to write, such as a command or module a guide has them add, takes `<!-- doc-check: hypothetical -->` on the line before its fence; the comment does not show on the site. A marker that covers nothing wrong fails as unneeded, so remove it when the code becomes real. A project that replaced the skeleton must rewrite `docs/usage/`, `docs/examples/` and the pages that import `greet`. An entry point that is not a click group is skipped, with the reason reported.

### The two deployment pages are deleted, and `examples/` is tested

**Who.** Any project that synced before this change.

**What changed.** The two pages in the `deployment` directory of `docs`, `development.md` and
`production.md`, are deleted (#1524). They ran `-m <package>` and `uvicorn <package>.app:app`, which the template does not
have, and described deployment material that belongs to your application, not to the template. The
two pages' accurate parts moved: the Python pinning troubleshooting to
[Installation](../getting-started/installation.md#wrong-python-in-the-project-environment) and the
TestPyPI install to [Release Automation](../development/release-and-automation.md#pre-releases-testpypi).
`examples/cli_usage.py` now calls the real CLI, `docs/usage/basics.md` no longer shows commands the
CLI lacks, and `tests/test_examples.py` runs every script directly under `examples/`.

**What to do.** A sync reports a removed file and never deletes it, so your project keeps its own
copy of both pages until you delete them. Delete that `deployment` directory, its `Deployment` entry in
`mkdocs.yml`, and the two lines in `docs/TABLE_OF_CONTENTS.md` (`doit docs_toc` rewrites it), or
keep the pages and fix them for your application. Adopt `tests/test_examples.py` with the
examples. A project that replaced the skeleton modules must replace `examples/`, `docs/examples/`
and `docs/usage/` too; a stale script now fails that test.

### A second coverage gate covers the package alone

**Who.** Every project that syncs `tools/doit/testing.py`, `tools/package_coverage.py`,
`.github/workflows/ci.yml` and the `[tool.package_coverage]` table of `pyproject.toml`.

**What changed.** The combined `fail_under` under `[tool.coverage.report]` is unchanged, and still
covers the package and `tools/`. `doit code_coverage` and the `coverage` job now also run
`tools/package_coverage.py`, which reports the package alone and fails below
`[tool.package_coverage] fail_under` (#1527). The combined number is mostly `tools/`, so it could
pass with no package coverage at all. Details: [CI/CD and testing](../development/ci-cd-testing.md#the-package-gate).

**What fails.** A project whose own package is covered below the threshold fails `doit code_coverage`
and CI on its next sync, with a message naming the setting. A project that sets none gets the
script's default.

**What to do.** Either add tests for the package, or set the threshold your project can hold in
`pyproject.toml`:

```toml
[tool.package_coverage]
fail_under = 60
```

A project that narrowed `[tool.coverage.run] source` to its package now has two gates over the same
code. Restore `source` to the package and `tools`, so the combined gate covers `tools/` again, and
keep the package's threshold in `[tool.package_coverage]`.

### `[security]` gains `vulnerability_alerts`

`.github/repo-settings.toml` accepts `vulnerability_alerts = "enabled"` or `"disabled"` (#1505).
`doit repo_settings_sync` turns Dependabot alerts on or off before it sets Dependabot security
updates, and `doit repo_settings_check` compares it. A key you leave out is not managed. After
syncing `tools/doit/repo_settings_file.py` and `tools/doit/repo_sync.py`, set the key in your own
file or leave it out.

### `[actions]` gains `fork_pr_approval`

`.github/repo-settings.toml` accepts an `[actions]` table with `fork_pr_approval` (#1578), which
says which fork pull request authors need approval before their workflows run. The template's file
sets `"all_external_contributors"`, so adopting it applies that stricter policy on the next
`doit repo_settings_sync` or `manage.py repo`. To opt out, remove the key: the live value is left as
it is, and no earlier value is restored. Sync `tools/doit/repo_settings_file.py` and
`tools/doit/repo_sync.py` together with the TOML file, because the old reader rejects `[actions]` as
an unknown table. `pull_request_target` workflows are not covered by this setting.

### The dangerous-command hook is now an entry file plus a `command_hook/` directory

**Who.** Every project that copies `tools/hooks/ai/block-dangerous-commands.py`.

**What changed.** The hook's lexer, command reader and payload readers moved into
`tools/hooks/ai/command_hook/` (#1489). `block-dangerous-commands.py` is still the file every host
starts, and the launcher is unchanged.

**What to do.** Take `tools/hooks/ai/command_hook/` together with `block-dangerous-commands.py`,
from the same template version. If the directory or a file in it is missing, the hook blocks every
command and edit it receives, and the reason names the missing part. A copy of the hook kept
elsewhere needs the directory too. A project that changed the hook moves its changes to the module
that now holds that code.

### A package `tests/` directory needs `tests` on pytest's path and its own mypy options

**Who.** Projects whose `tests/` directory holds an `__init__.py` file.

**What changed.** The shipped tests import shared helpers by bare name (`from agent_roster import ...`). With an `__init__.py` in `tests/`, pytest stopped putting `tests/` on `sys.path`, so collection failed with `ModuleNotFoundError`. `pyproject.toml` now sets `pythonpath = [".", "tests"]` under `[tool.pytest.ini_options]` (#1448). The template's `[tool.mypy]` table is unchanged: a package `tests/` sets its own mypy options (#1351).

**What to do.** Keep the pytest `pythonpath` setting. For mypy, add one of these to `[tool.mypy]`; each was checked with `mypy src/ tools/ tests/` on a copy of the template with an `__init__.py` in `tests/`:

- `mypy_path = ["src", "tests"]` and `explicit_package_bases = true`, which resolve the helpers.
- `mypy_path = "src"`, `explicit_package_bases = true` and `ignore_missing_imports = true`, which treat the helpers as `Any`.

### `--delete-branch=false` never worked: `pr_merge` takes `--keep-branch`

**Who.** Anyone who followed the docs to keep a branch after a merge.

**What changed.** doit rejected `--delete-branch=false` ("must not have an argument"). `doit pr_merge`
now takes `--keep-branch` (#1451). It also keeps the branch's worktree and local branch, and says so.

**What to do.** Replace `--delete-branch=false` in your scripts and docs. If the repository setting
"Automatically delete head branches" is on, GitHub deletes the remote branch anyway.

### The dangerous-command hook now starts through a launcher on Claude and Codex

**What changed.** `.claude/settings.json` and `.codex/config.toml` now start the dangerous-command
hook through `tools/hooks/ai/block-dangerous-commands.sh`, as Copilot and Antigravity already did
(#1429). The launcher turns an abnormal hook exit into a deny.

**What to do.** Sync the launcher together with `.claude/settings.json` and `.codex/config.toml`.
If you customised those two files, re-apply the new command by hand. In Codex, review and trust
the changed hooks again in an interactive session: Codex stores trust per hook by hash (see
[Codex requires hook trust](../development/ai/command-blocking.md#codex-requires-hook-trust)).

### The AI guardrails treat `.envrc.local` and `.env` files as credential files

**Who.** Projects whose agents read `.envrc.local`, `.env` or `.env.<name>`, or run `gh auth token`.

**What changed.** `tools/hooks/ai/block-dangerous-commands.py` now blocks file readers (`cat`, `head`,
`grep` and the others it lists) pointed at those files, and blocks `gh auth token` and
`gh auth status --show-token`. `.envrc.local.example`, `.env.example`, `.env.sample`, `.env.template`,
`.env.dist` and `.envrc` stay readable, and so do `cp .envrc.local.example .envrc.local` and the documented
`echo ... >> .envrc.local` line. `.claude/settings.json` gains `permissions.deny` rules for the Read tool
on the same files (#1428).

**What to do.** Adopt the sync of both files. If you already have a `permissions` block in
`.claude/settings.json`, merge the `deny` entries into it. An agent that needs a value from one of these
files should ask you for it, or you can run the command yourself.

### `--version` crashes when the PyPI name differs from the import name

**Who.** A project configured with a PyPI name that differs from its import name, such as
`my-tool` and `mytool`. Names that differ only in `-` and `_` are not affected.

**What changed.** The shipped CLI used `@click.version_option(gnome_connection_manager="gnome_connection_manager")`, which
configuration turned into the import name. click looks that up as an installed distribution, so
`--version` raised `RuntimeError: 'mytool' is not installed` and `tests/test_cli.py::test_version_option`
failed (#1419). The template now passes `version=__version__`, which needs no lookup.

**What to do.** In `src/<your_package>/cli.py`, add `from <your_package> import __version__` and
change the decorator to `@click.version_option(version=__version__)`. Adopt the sync of
`docs/usage/cli.md` if you keep it.

### `cleanup --all` now records the removed paths in `sync-exclude.toml`

**Who.** Any project that already ran `cleanup --all` (or the wizard, which runs it), and so has
no `tools/pyproject_template/`, `docs/template/` or `tools/doit/template_clean.py`.

**What changed.** `cleanup --all` keeps `.config/pyproject_template/` and records the paths it
removes in `sync-exclude.toml` (#1406). The shipped doc tests read that file: a doc may name a
shed task such as `template_clean`, and a file deleted but not yet committed is no longer
scanned. Before this, those tests failed in a cleaned project.

**What to do.** Create or extend `.config/pyproject_template/sync-exclude.toml` with the five
patterns `docs/template/*`, `tools/pyproject_template/*`, `tools/doit/template_clean.py`,
`bootstrap.py` and `README.template.md`, keeping any entries you already have. Then adopt the
updated shipped tests and helper (`tests/doc_scan.py`, `tests/test_doc_doit_commands.py`,
`tests/test_instruction_pointers.py`, `tests/test_security_triage_skill.py`) through a normal sync.

### `cleanup --setup` now records the removed paths, fixes the nav and the TOC

**Who.** Any project that ran `cleanup --setup`, and so has no `bootstrap.py`,
`tools/pyproject_template/setup_repo.py`, `docs/template/new-project.md` or
`docs/template/migration.md`.

**What changed.** `cleanup --setup` now records those four exact paths in `sync-exclude.toml`,
removes only the two deleted pages from the `mkdocs.yml` nav and regenerates
`docs/TABLE_OF_CONTENTS.md` (#1415). Before this, `test_documented_paths_exist` failed on the
four paths and `mkdocs build --strict` failed on the two nav lines. In the drift check an entry is
ignored for a file that is present only for `setup_repo.py` (and the `cleanup --all` suite glob), so
a copy `bootstrap.py --sync` reinstalls is reported; the other three entries keep meaning "skip
this file".

**What to do.** Add the four paths to `.config/pyproject_template/sync-exclude.toml`, keeping any
entries you have, delete the two `mkdocs.yml` nav lines for the new-project and migration pages, and run `uv run python tools/generate_doc_toc.py`. Then adopt the updated
shipped tests through a normal sync.

### `manage.py repo` now requires `ci-complete` as well as `require-label`

**Who.** Any project that runs `python tools/pyproject_template/manage.py repo` after syncing.
New projects created by the wizard already get the new rules.

**What changed.** The `main` ruleset it applies is now defined in code (`MAIN_RULESET`) rather
than copied from the template's live rulesets. It requires the `require-label` and `ci-complete`
status checks (strict), and repository admins may bypass it on pull requests only (#1403).

**What to do.** Confirm `ci-complete` exists first: your `.github/workflows/ci.yml` must have a
`ci-complete` job (`if: always()`, `needs` every CI job) and run on `pull_request` to `main`
with no path filter. Otherwise no PR can merge, because the required check never reports. Then
run `manage.py repo`. The run replaces the ruleset it matches (by name, or by covering the
default branch) with `MAIN_RULESET`, so re-add any local differences afterwards.

### `manage.py repo` now disables CodeQL default setup

**Who.** Any repository that enabled GitHub's own CodeQL **default setup** (Settings →
Code security → CodeQL analysis) before adopting the committed `.github/workflows/codeql.yml`
advanced workflow. That is every repository that synced the template rather than being created
fresh from it, if it ever used GitHub's own CodeQL setup.

**What changed.** `update_all_repo_settings()` now checks `GET
/repos/{owner}/{repo}/code-scanning/default-setup` and, if `state` is `configured`, disables it
with `PATCH ... {"state": "not-configured"}`. GitHub refuses to process SARIF uploaded by an
advanced workflow while default setup stays enabled, so every `CodeQL` check run failed until
someone disabled it by hand (endavis/bastproxy#9).

**What it looks like if you don't run `manage.py repo`.** The `Analyze (*)` jobs in
`.github/workflows/codeql.yml` keep succeeding, but the `CodeQL` summary job fails with:

```
Code Scanning could not process the submitted SARIF file:
CodeQL analyses from advanced configurations cannot be processed when the default setup is enabled
```

Since the template's ruleset requires the `CodeQL` check, this blocks every PR from merging.

**The fix.** Run `python tools/pyproject_template/manage.py repo` once after adopting
`codeql.yml` (if `tools/pyproject_template/` was already cleaned up, disable default setup by
hand instead, at `https://github.com/<owner>/<repo>/settings/security_analysis`). The same run now
also starts with an admin-access check (`check_admin_access()`) and fails with one clear message
if the token lacks the repository's Administration permission, rather than a 403 on every later
step -- see [GitHub Repository Settings → Required
Permissions](../development/github-repository-settings.md#required-permissions).

**Why it is not optional.** A synced repository that already had default setup enabled cannot
merge any PR once `codeql.yml` is adopted, until this runs (or the equivalent manual change).

### `multi-plan`, `multi-review` and `multi-adversarial-review` moved to shared skills

**Who.** Any project that customized `.claude/commands/multi-{plan,review,adversarial-review}.md` or
`.copilot/commands/multi-{plan,review,adversarial-review}.md` (the latter was dead — Copilot never
read it) by hand.

**What changed.** These files are gone. Each orchestrator is now written once, in
`.agents/skills/multi-{plan,review,adversarial-review}/SKILL.md`, and `doit agent_skills_sync` generates
the Claude copy at `.claude/skills/multi-{plan,review,adversarial-review}/SKILL.md` — the same
mechanism the other 14 shared workflow skills already used. Each file previously hardcoded one
agent as the one running inline ("if `codex` is in the agent list (self)"); it now says "the entry
in the table that matches the CLI running this skill is you," so the same file works unmodified from
any of the four hosts. `multi-plan` also changed its plan format: it now runs `implement-issue`'s
Planner brief for every agent instead of its own inline planning steps, which drops the old
`### Risks and Considerations` section from the posted plans.

**The fix.** Move any local customization into the three `.agents/skills/multi-*/SKILL.md` files,
then run `doit agent_skills_sync` to regenerate the Claude copies. The slash names are unchanged:
`/multi-plan`, `/multi-review`, `/multi-adversarial-review` still work in Claude, now as skills.

### Thirteen Claude commands moved to shared skills

**Who.** Any project that customized a file under `.claude/commands/`: `add-dependency.md`, `checkpoint.md`,
`restore.md`, `template-sync.md`, `template-migrate.md`, `mutation-triage.md`, `property-tests.md`,
`deprecate-api.md`, `python-version-bump.md`, `security-triage.md`, `dead-code-triage.md`,
`perf-change.md` or `ghi-status.md` by hand.

**What changed.** These 13 files are gone from `.claude/commands/`. Each is now written once, in
`.agents/skills/<name>/SKILL.md`, and a new `doit agent_skills_sync` task generates the Claude copy at
`.claude/skills/<name>/SKILL.md` — byte-identical to the source, with no Claude-only frontmatter so
Claude can auto-invoke it the same way Codex, Antigravity and Copilot do. The slash names are
unchanged: `/add-dependency` and the rest still work in Claude, now as skills.

**The fix.** Move any local customization into `.agents/skills/<name>/SKILL.md`, then run
`doit agent_skills_sync` to regenerate the Claude copy. Do not hand-edit the file under
`.claude/skills/` — the sync task, and `doit agent_skills_sync --check`, treat it as generated output and
will overwrite or flag it. `ghi-finalize` was removed in a later change — see
[the entry above about the plan/implement matrix](#claudeplan-claudeimplement-ghi-finalize-and-the-per-agent-planimplement-matrix-are-gone).
The `multi-*` orchestrators moved out of `.claude/commands/` too, in a later change — see
[the entry above about them](#multi-plan-multi-review-and-multi-adversarial-review-moved-to-shared-skills).

### Give every document under `docs/` frontmatter

**Who.** Every project with a document under `docs/` that has no frontmatter block, or has one that
does not parse. That includes any ADR written before `doit adr_create` started writing the block.

**Why.** `tests/test_docs_frontmatter.py` fails `doit code_check` for each such document.
`docs/TABLE_OF_CONTENTS.md` is generated from these blocks, and a document without one is listed
bare and reaches no audience section.

**The fix.** Start each document with a block that has at least a `description`, and quote any value
that holds `: ` — every ADR title does:

```yaml
---
title: "ADR-0001: Use Redis for caching"
description: Cache sessions in Redis
audience:
  - contributors
tags:
  - adr
---
```

`uv run pytest tests/test_docs_frontmatter.py` names each document that still needs one, and for a
block that does not parse, why. An ADR must also replace the template's placeholder description.

### Re-run `doit pre_commit_install`

**Who.** Every project that ran it *before* adopting the `.pre-commit-config.yaml` that declares
`default_install_hook_types`.

**Why.** The config now declares two hook types, and `commit-msg` is newly among them. A project
that installed hooks earlier has no `commit-msg` hook on disk, so **neither conventional-commit
enforcement nor the branch/issue check runs for it** — silently, because nothing fails when a hook
that was never installed does not fire.

```bash
doit pre_commit_install
```

Verify with `ls .git/hooks/` — `commit-msg` and `pre-commit` should be present.

**#1033: this also removes `post-merge`/`post-checkout` if your project installed them.** Those two
hook types ran `uv sync --all-extras --dev` automatically after a `git pull` or branch switch. They
are gone, not fixed: `pre-commit` reads `.pre-commit-config.yaml` from whatever is checked out, so a
hook of either type — ours, or one an untrusted branch supplies in its own copy of the file — runs
before anyone has reviewed that branch. Running `doit pre_commit_install` again uninstalls both
types (`pre-commit uninstall -t post-checkout -t post-merge`, a no-op if they were never installed).
`doit code_check` and `doit code_test` now warn instead, without failing, when `uv.lock` has drifted from the
installed environment.

### The pre-commit mypy hook runs `doit code_type_check`

**Who.** Any project that ran `cleanup --setup` or `cleanup --all` and has not yet synced
`.pre-commit-config.yaml`.

**What changed.** The `mypy` hook's entry was `uv run mypy src/ tools/ tests/ bootstrap.py`.
Cleanup deletes `bootstrap.py`, so mypy exited 2 with `bootstrap.py: error: Cannot read file`
on every commit that included a Python file. The entry is now `uv run doit code_type_check`,
which treats `bootstrap.py` as optional (#1407).

**What to do.** Adopt the `.pre-commit-config.yaml` change from the sync. If you keep a local
copy, replace the `mypy` hook's `entry` with `uv run doit code_type_check`.

## Behaviour you will notice

### The mutation start filter test wants a glob for a selected directory

**Who.** Projects that keep `tests/test_mutation_start_workflow.py` and select directories in `pytest_add_cli_args_test_selection`.

**What changed.** The test wants a selected directory under `paths:` as `<dir>/**`; before, it wanted the entry as written (#1570). It also ignores options and `::` node ids, and accepts an entry that a broader `<dir>/**` covers, unless the filter has a `!` pattern.

**What to do.** In `.github/workflows/mutation-start.yml`, change a bare directory under `paths:` to `<dir>/**`.

### A mutation run limits the memory of each test process

**Who.** Projects that run `doit code_mutate` or the weekly `mutation.yml`, and that merge `tests/conftest.py` by hand.

**What changed.** `tests/conftest.py` limits the address space of a process that tests a mutant to 2 GB (#1553). It acts only when mutmut is running the tests, and never loosens a stricter limit already set. A mutant that allocates without end now fails with `MemoryError` and counts as killed, where it used to use up the memory of the machine. `MUTATION_MEMORY_LIMIT_MB` sets the limit in megabytes and `0` switches it off; any other value that is not a whole number stops the run with an error. Windows has no such limit, and macOS may refuse it. See [CI/CD and Testing](../development/ci-cd-testing.md#memory-limit).

**What to do.** Your own `conftest.py` is not replaced by a sync: add the template's `_limit_memory` block to it by hand. A project that uses numpy or many threads may need a higher value, because the limit counts reserved address space; set `MUTATION_MEMORY_LIMIT_MB` in the environment of `doit code_mutate` and of the `Run mutmut` step.

### A pull request check starts a mutation run

**Who.** Projects that keep `.github/workflows/mutation.yml` and its `[tool.mutmut]` table.

**What changed.** mutmut runs every selected test on its rewritten copy of the package before it checks a mutant, and one test that fails there stops the weekly run, after the merge. Tests that assert a call stack or the caller's frame, the file a warning is attributed to, or the public names of a module do this while the package is correct. `.github/workflows/mutation-start.yml` now runs `tools/mutation_start_check.py` on a pull request that changes `src/`, the selected tests, `pyproject.toml` or `uv.lock` (#1547). The script uses only the mutmut command line, so it needs no package name. It fails when a selected test fails on the rewritten code, and skips when the project has no mutants to test. It is not a required status check. [CI/CD and Testing](../development/ci-cd-testing.md#tests-that-fail-under-mutmut) lists the kinds of test and how to allow for the wrapper.

**What to do.** Take `.github/workflows/mutation-start.yml`, `tools/mutation_start_check.py` and `tests/test_mutation_start_check.py` and `tests/test_mutation_start_workflow.py` together. In the workflow, replace the test paths under `paths:` with your `pytest_add_cli_args_test_selection` entries (a directory as `<dir>/**`) and add your `also_copy` paths; the workflow test fails when one is missing. Fix a test the check reports, or leave it out of the selection. Run `uv run python tools/mutation_start_check.py` to try it locally; remove a `mutants/` directory first.

### Every workflow job has a time limit

**Who.** Projects that keep the template's workflows under `.github/workflows/`, and any that add a workflow of their own.

**What changed.** The jobs that had no `timeout-minutes` now have one (#1520), and `tests/test_workflow_timeouts.py` fails on any job that runs steps without it, in a template workflow or your own. A job that exceeds its limit is cancelled and fails. The limits are in [CI/CD and Testing](../development/ci-cd-testing.md#run-diagnostics): 5 to 15 minutes for API-only and build jobs, 30 for `daily-check`, 60 for `benchmark` and CodeQL `analyze`, and 240 for the mutation `mutate` job.

**What to do.** If your benchmark, mutation, CodeQL or daily-check run takes longer than its limit, raise `timeout-minutes` in your copy of the workflow; for mutation raise the `Run mutmut` step's limit with it. Give a workflow job of your own a `timeout-minutes`, or the new test fails.

### `check` groups files by who changed them

**Who.** Anyone who runs `manage.py check` before a sync.

**What changed.** `manage.py check` now compares three versions by default. It downloads the template at the commit your `settings.toml` records, and lists each file as changed in the template only, in both, added, removed or renamed, or changed in your project only. It makes no GitHub API call and changes nothing. Without a recorded commit, or if the old archive cannot be downloaded, it says why and shows the plain report (#1488). `--no-three-way` gives the old report, and `--show-project-changes` lists the files only your project changed. A change you skip at `sync` is not listed again: `sync` records the reviewed commit, so the skipped file is then "changed in your project only". `--no-three-way` still lists it.

**What to do.** Nothing; use `--no-three-way` if a script reads the old report. Both template trees are first configured with your project's values, so a placeholder you replaced is not a difference. `configure` now records those values in `.config/pyproject_template/configured.toml` the first time it configures a project; commit it, and edit it by hand if you rename the project. A project configured earlier has no such file, and the values are inferred from `pyproject.toml`, `mkdocs.yml`, `.github/SECURITY.md` and the git remote; the check names any it cannot find.

### Skill tests check commands and structure instead of wording

**Who.** Any project that syncs the tests for the shared skills, or has skills of its own in `SHARED_SKILLS`.

**What changed.** `tests/test_skill_structure.py` now checks every shared skill: the command hook allows each command in its code blocks, each `doit` command names a real task and real options, steps are numbered in order and each referenced step exists, each quoted section heading exists in a file that the same paragraph names, each `[tool.…]` table exists in `pyproject.toml`, and the list in `docs/development/ai/slash-commands.md` names the same skills as `SHARED_SKILLS`. The other skill tests no longer look for exact sentences. `tests/test_security_triage_skill.py` now also fails on a `# nosec` that names no test ID. The tests for docs pages and agent files follow the same rule: they compare files with each other and check the commands, files and skills that a page names. `tests/test_ai_setup_skill_sources.py` fails when the Codex or Copilot section of `AI_SETUP.md` or `slash-commands.md` names a skill that does not exist (#1486).

**What to do.** Take `tests/skill_doc.py` together with the skill tests. In `slash-commands.md`, the list starts with "The workflow skills" instead of a number; keep it equal to `SHARED_SKILLS`. Add the test ID to a `# nosec` that has none. If you removed a tool table that a skill names, remove it from the skill too. Remove `/copilot-plan`, `/codex-implement` and the other plan and implement names from the two docs if you still have them: those skills were replaced by `implement-issue`.

### `install_gh` finds the macOS file, and a failed download keeps the installed tool

**Who.** Anyone who runs `doit install_gh`, and any project that syncs `tools/doit/install_tools.py` or calls `download_github_release_binary`, `download_and_extract_archive` or `install_tool`.

**What changed.** `install_gh` now asks for `gh_<version>_linux_<arch>.tar.gz` on Linux and `gh_<version>_macOS_<arch>.zip` on macOS, for amd64 and arm64. Before, macOS asked for a file that is not published. Every download now goes to a temporary file in the install directory, is checked against the digest there, gets its executable bit, and only then replaces the final path. A failed download or digest check removes the temporary file and leaves the version installed before as it was (#1468). The rules for when a digest is required are unchanged.

**What to do.** Nothing, unless a test of yours asserts that `urlretrieve` was called with the final path: it is now called with a temporary file beside it. A project with its own `install_gh` can pass `url_template` as a `{"linux": ..., "darwin": ...}` mapping.

### The piped new-project command reads its answers from the terminal

**Who.** Anyone who starts a new project with `curl ... bootstrap.py | python3`.

**What changed.** The wizard used to stop at its first question with `EOFError`, because the script itself was on standard input. `bootstrap.py` now reads the answers from the controlling terminal. With no terminal, or on Windows, it stops before changing anything and says what to run (#1450). `--sync` is unchanged.

**What to do.** Nothing at a terminal. In CI or a container without one, download the script and run it: `curl -sSLo bootstrap.py https://raw.githubusercontent.com/endavis/pyproject-template/main/bootstrap.py && python3 bootstrap.py`.

### The status lines cache the GitHub login in `tmp/`

**Who.** Any project that syncs `.claude/statusline-command.sh`, `tools/statusline/agy-statusline.sh`
or `tools/doit/git.py`.

**What changed.** Neither status line runs `gh api user` on every refresh any more (#1454). Both use a
new helper, `tools/statusline/gh-login.sh`, which keeps the login in `tmp/.statusline-gh-login` for a
day, stops a lookup after 3 seconds, and waits 5 minutes after a failed one. A missing `tmp/` is created
only when git ignores it. Worktree removal by `doit pr_merge` treats these files as rebuildable.

**What to do.** Sync the helper with the two scripts; without it the login is left out. Nothing else.

### `release_create`, `release_tag` and `package_publish` check their inputs

**Who.** Any project that uses these doit tasks.

**What changed.** `release_create` stops when local `main` differs from `origin/main` after its pull.
`release_tag` picks the latest merged `release/` PR into `main` instead of the first one listed.
`package_publish` needs a clean tree and a release tag on `HEAD` matching your `tag_format`, and
empties `dist/` before building (#1457).

**What to do.** Keep no local commits on `main` when you run `release_create`; merge them through a pull
request first. Run `package_publish` only from the checked-out release tag.

### `release.yml` runs only for a `vX.Y.Z` tag

**Who.** Any project that syncs `.github/workflows/release.yml`.

**What changed.** A new first job, `guard`, fails unless the run is for a tag named exactly
`vX.Y.Z`. Before, a manual run from a branch built and published that commit and created a GitHub
release named after the branch (#1442). Every other job depends on the guard.

**What to do.** Nothing for a tag push. To run a release again, start the workflow by hand and choose
the tag as its ref. A branch is refused, even one named `v1.2.3`. A second run for a tag whose GitHub
release exists fails at `gh release create`.

### Dependabot auto-merge no longer treats an unknown update type as eligible

**Who.** Any project that uses `.github/workflows/dependabot-automerge.yml`.

**What changed.** A dependabot PR whose update type is empty is now skipped for human review instead of
qualifying (#1443). When auto-merge is enabled without the App token, the sticky comment now says the
`ready-to-merge` label was added with `GITHUB_TOKEN`, so the Merge Gate does not run again by itself.

**What to do.** Adopt the workflow and its docs from the sync. Without the App token, remove and re-add
`ready-to-merge` on the PR to start the Merge Gate.

### The command hook blocks more destructive and hook-skipping commands

**Who.** Any project that uses the AI command hook (`tools/hooks/ai/block-dangerous-commands.py`) and
whose agent runs these commands.

**What changed.** The hook now judges these by what they do, not by how the options are spelled. It
blocks a recursive forced `rm` of `/`, the home directory (`~`, `$HOME`, the literal path) or the
repository's `.git`; `git clean` with force (a dry run stays allowed); `git stash clear`;
`git commit -n`; `SKIP=<hook>` before `git commit` or `git push`; and `gh api -X PUT` on a pull
request's `/merge` endpoint, which points to `doit pr_merge`. `rm -rf` of any other path, `git checkout -- .`,
`git restore .` and `git stash pop` are still allowed.

**What to do.** Adopt the hook and its tests from the sync. Run a blocked command yourself when you mean it,
for example `git clean -fd` in your own terminal, or use the `doit` task the block message names.

### `doit release_create` checks every commit subject since the last tag

**Who.** Any project that cuts releases with `doit release_create`.

**What changed.** The governance step used to check only merge commits, so squash-merged history was
never checked. It now checks the first-parent subject of every commit since the last tag. A subject
without a conventional type blocks the release; a conventional subject with no PR reference warns.

**What to do.** Nothing for conventional history. If the check lists subjects on `main`, which cannot
be edited, run `doit release_create --accept-subjects` to continue with a warning.

### Breaking-change detection requires a `BREAKING CHANGE:` footer in a commit

The `Breaking Change Detection` workflow used to accept any mention of "breaking change" in the PR
description. It now reads the PR's commit messages and looks for a `BREAKING CHANGE: <text>` footer, the
form commitizen uses. A PR that passed on the old wording fails when griffe reports an API break and no
commit carries the footer. Fix it by adding the footer, as its own paragraph and in exactly that case, to a
commit message.

### Small CI and release workflow fixes

**Who.** Any project that syncs `breaking-change-detection.yml`, `release.yml`, `testpypi.yml`, `ci.yml` or `dependabot-blocked-label.yml`.

**What changed.** Breaking-change detection installs griffe from `uv.lock` (`uv sync --frozen --extra dev`, `griffe` is a direct `dev` dependency; dependabot's uv updates move it), fails the job with its own message when griffe crashes instead of reporting a breaking change, and on a fork PR writes the result to the job summary when it cannot comment. The publish action is pinned to a commit. The release SBOM lists the package and its runtime dependencies only. `ci.yml` lists a single supported Python once. The blocked-label workflow fails on a real `gh` error (#1459).

**What to do.** Add `griffe` to the `dev` extra, as this template's `pyproject.toml` does, and run `uv lock`. Newer `mkdocstrings-python` releases depend on `griffelib`, which has no `griffe` command, so the workflow fails with `Failed to spawn: griffe` without it (#1513).

### The uv cache is uv's default, no longer `tmp/.uv_cache`

`tools/doit/base.py` no longer sets `UV_CACHE_DIR`, so uv uses `~/.cache/uv` (or
`$XDG_CACHE_HOME/uv`), shared by every checkout, worktree and project. After syncing, the old
`tmp/.uv_cache` is orphaned; `doit code_cleanup` removes it. A `UV_CACHE_DIR` you set is still honoured
and should be absolute and on the same filesystem as your checkouts. Never edit files under
`site-packages` in place: they are hard links into the shared cache. See
[uv cache](../development/release-and-automation.md#uv-cache) and
[ADR-9022](../decisions/9022-worktrees-live-in-worktrees-each-with-its-own-environment.md).

### `doit release_create` follows your `[tool.commitizen]` version and changelog settings

`doit release_create` used to assume the template's setup: version from the tag, changelog generated by
`cz changelog`. It now reads two keys (issue #971):

- **`version_provider` other than `scm`** — no new key needed. The release branch also runs
  `cz bump --files-only` and `uv lock`, and the release PR carries `pyproject.toml`, every
  `version_files` path and `uv.lock`. Previously those files stayed at the old version.
- **`update_changelog_on_bump` not set to `true`** — including a missing key, which is commitizen's
  own default. The changelog is treated as hand-written: `## [Unreleased]` is renamed to the new
  version, and the release aborts if that section is missing or empty. Previously `cz changelog`
  rewrote the file, dropping hand-written entries. If you want a generated changelog, set the key
  to `true` — the template's own `pyproject.toml` does.

Release PRs on `release/v*` branches are now exempt from Validate Issue Link, and
`doit release_create --issue=N` links a release issue. See
[Downstream opt-ins](../development/release-and-automation.md#downstream-opt-ins-static-version-and-hand-written-changelog).

### Reset the placeholder `CHANGELOG.md` before your first `doit release_create`

Template sync does not touch `CHANGELOG.md`. Projects made from an older template carry its
placeholder: `0.1.0` bullets, a `## [0.1.0] - YYYY-MM-DD` section and `username/package_name` link
references. With `update_changelog_on_bump = true`, `cz changelog --incremental` keeps all of it, so
it lands in your first generated release (issue #1313). Reset `CHANGELOG.md` to its header followed
by an empty `## [Unreleased]` heading before that release.

### Conventional-commit enforcement is live

It was configured but dormant while `commit-msg` was never installed. Commit messages that
previously succeeded are now rejected unless they match `<type>: <subject>`. See
[Commit Guidelines](../../.github/CONTRIBUTING.md#commit-guidelines).

### The dangerous-command hook blocks more

`tools/hooks/ai/block-dangerous-commands.py` now scans heredoc bodies that a POSIX shell executes,
so `bash <<EOF` carrying a blocked pattern aborts where it previously ran. It fails safe — the newly
blocked shapes are ones the hook already intended to catch — but a command that worked before may
stop. See [AI Command Blocking](../development/ai/command-blocking.md#heredocs).

### Long commit messages go in a file

A commit message passed by heredoc is scanned as command arguments, so a message that merely *names*
a blocked pattern is refused. Write it to `tmp/agents/<agent-type>/` and pass `git commit -F <file>`;
the block now says so rather than giving a generic reason. The same hint now covers any data
heredoc whose body alone trips a block. See
[Passing the Message](../../.github/CONTRIBUTING.md#commit-guidelines).

### PRs get no benchmark regression comment

The benchmark still runs and uploads its JSON. The comment required `contents: write` on the pull
request path and was removed with it; read the workflow artifact instead.

### Dependabot proposes exact-version action bumps

GitHub Actions are SHA-pinned, so dependabot now proposes `from 6.3.0 to 7.0.0` rather than
major-to-major `from 6 to 7`. The pin is the point — review the SHA, not only the version.

### Delegated agent prompts read a pre-fetched file instead of calling `gh`

A new `doit agent_context` task (`tools/doit/github.py`) fetches an issue's or PR's GitHub data
once — `--kind=issue` writes `issue.json`/`comments.json`; `--kind=pr` writes `pr.json`/`diff.txt` —
and writes it under `tmp/agents/<host>/<task>-<n>/`. `implement-issue`'s Planner and Coder briefs,
`multi-plan`'s and `multi-review`'s per-agent delegated prompt, and the six Codex review/adversarial-
review bridge files now read those files instead of running `gh issue view`/`gh pr view`/`gh pr
diff` themselves, so a delegated agent no longer needs its own GitHub network access. No command,
flag, or file was removed — the prompt text and the six bridge files changed what they say, and the
new task is additive. If you customized any of those skill files downstream, re-apply your
customization on top of the context-file convention rather than the old inline `gh` calls. See
[`doit-tasks-reference.md` — `agent_context`](../development/doit-tasks-reference.md#agent_context)
and [Cross-Agent Delegation Matrix — Context-file
convention](../development/ai/cross-agent-delegation.md#context-file-convention).

### The doc-link and doc-path tests honor `sync-exclude.toml` and skip git-ignored markdown

`tests/test_markdown_links.py`, `tests/test_documented_paths.py` and `tests/test_instruction_pointers.py`
now discover markdown through `git ls-files` instead of walking the filesystem with a hardcoded
skip list, and skip a link or documented-path target that matches a pattern in
`.config/pyproject_template/sync-exclude.toml`. If you adopted a shared skill or a 9xxx ADR that
links to a template-only page you chose not to adopt (`docs/template/*.md`,
`src/package_name/core.py`, and so on), add that path to `sync-exclude.toml` rather than editing
the adopted file. A new helper module, `tests/doc_scan.py`, ships alongside the three tests and
must be adopted with them — see
[AI Sync Checklist](ai-sync-checklist.md#phase-1-sync-template-management-tools-always-run-first).
See [ADR-9026](../decisions/9026-doc-scanning-tests-honor-sync-excludetoml-and-discover-markdown-via-git.md).

### `doit release_tag`'s next steps depend on `release.yml`

Without `.github/workflows/release.yml`, `doit release_tag` no longer tells you to monitor GitHub
Actions or check TestPyPI/PyPI — it says the tag is the release, since nothing builds or publishes
from it. If you patched this locally (as gnome-connection-manager did in endavis/gnome-connection-manager#306), drop your patch; the
template now carries the condition.

### `doit pyproject_format` adds a classifier for a Python you do not support

**Who.** Any project that runs `doit pyproject_format` (the new-project wizard does).

**What changed.** `pyproject-fmt` derives `Programming Language :: Python :: 3.x` classifiers from
`requires-python` and the newest Python it knows, so it added `3.15` while the supported range ended
at `3.14`. `tests/test_python_versions_agree.py` then failed, and so did `doit code_check` (#1418).
The template now sets `generate_python_version_classifiers = false`, and a new test,
`tests/test_pyproject_fmt_classifiers.py`, checks the classifiers survive `pyproject-fmt`.

**What to do.** Add this to your `pyproject.toml`, and adopt the new test:

```toml
[tool.pyproject-fmt]
generate_python_version_classifiers = false
```

If `doit pyproject_format` already added an unsupported classifier, delete that line. The task also
reports as failed whenever it changes the file, because `pyproject-fmt` exits 1 then; that is expected.

### The usage helper passes request headers to `curl` on standard input

**Who.** Projects that wired in `tools/statusline/claude-usage.sh`.

**What changed.** The helper now calls `curl --config -` and writes the request headers to its standard
input, so they are not command-line arguments (#1431). Output, the 5-second limit, the cache and the `?`
fallback are unchanged.

**What to do.** Nothing, unless you edited that script: copy the new `curl` call, and adopt the updated
`tests/test_statusline_claude_usage.py`.

### Skills post generated text from a file

**Who.** Projects that keep their own copies of the planning, review or merge skills.

**What changed.** Skills and commands that post generated text (a plan, a review, a merge note) with
`gh issue comment` or `gh pr comment` now write it with the host's file tool to
`tmp/agents/<host>/<name>-<number>.md`, pass `--body-file=<path>`, then delete the file
(#1430). `tests/test_skills_body_file.py` scans the skill,
command and prompt files and fails on an inline `--body` or `-b` in those commands.

**What to do.** If your project keeps its own copies of these skills or commands, change each
posting step to write the text to `tmp/agents/<host>/` and use `--body-file`, then adopt the test.

### The command hook covers every release command

**Who.** Projects whose AI agents publish packages or start releases.

**What changed.** The command hook leaves these to a person (#1427): pushing a version tag, `git push --tags`,
`gh release create`, `gh workflow run` for the release or TestPyPI workflows, `cz bump`, `uv publish`,
`twine upload`, `doit package_publish` and `doit release_bump`. See
[AI Command Blocking](../development/ai/command-blocking.md#blocked-workflow-commands).

**What to do.** Run those commands yourself. If you renamed `release.yml` or `testpypi.yml`, edit
`_RELEASE_WORKFLOWS` in `tools/hooks/ai/block-dangerous-commands.py`.

### A failed `gh` create is no longer repeated

**Who.** Projects that run `doit issue_create`, `doit pr_create` or the Actions-policy setup.

**What changed.** The `gh` retry now treats a 5xx number as a failure only when it is an HTTP status, so an
issue number or hash in an error no longer triggers it (#1446). A create (`gh issue create`,
`gh pr create`, `gh api` with POST) is retried only when the connection was never made (could not resolve
host, connection refused). After an HTTP 5xx, a reset or a timeout it is sent once, because the server may
have made it, and the task tells you to check before running it again.

**What to do.** After such a message, look for the issue or PR on GitHub, then run the task again only if it is missing.

### `check` lists files the template removed or renamed

**Who.** Any project that runs `manage.py check` and has a recorded sync commit.

**What changed.** `check` now has a section for files the template deleted or renamed since your last
sync that your project still has, each marked as the same as or different from the template's old
version (#1453). Before, a file the template dropped never appeared, because the check only walked the
template's current files. It asks GitHub's compare API, and downloads the recorded commit when that
answer cannot be trusted. When neither works, or no sync commit is recorded, it prints one note and
carries on.

**What to do.** Nothing is deleted for you. Triage each file in the sync plan; the repo admin decides
whether to remove it. A file is listed only until your next sync.

### The PR issue-link check accepts only `Addresses #N` at the start of a line

**Who.** Projects whose PRs link their issue some other way, and that keep the template's `pr-checks.yml`.

**What changed.** The Validate Issue Link check used to pass on `addresses #N` anywhere in the body, any bare `#N`, or a `#N` in the title, while `doit pr_merge` found only a line starting with `Addresses #N`. The check now accepts exactly what `doit pr_merge` finds, and HTML comments in the body are ignored by both (#1458). A PR that used another form, such as `addresses #N` in the middle of a line, a bare `#N` or the number in the title, now fails the check.

**What to do.** Write `Addresses #N` at the start of a line in the PR body, capital A, one line per issue. See [Linking Issues in PRs](../development/release-and-automation.md#linking-issues-in-prs).

### Five small tooling corrections

**Who.** Any project that runs `doit code_cleanup`, `doit install_direnv`, `manage.py check` or the Claude/Codex ruff hook, or that copied `[tool.commitizen]` from the template (#1460).

**What changed.**

- `doit code_cleanup` deletes only `.coverage` and `.coverage.<suffix>` data files. A `.coveragerc` stays.
- `doit install_direnv` downloads the published asset for Linux and macOS, amd64 and arm64, and no longer tries Homebrew first.
- `manage.py check` reads the package name from the recorded settings, then `pyproject.toml`, and uses the first directory under `src/` only as a fallback. `command_exists` in the template tooling uses `shutil.which`.
- The hook that formats an edited file runs `uv run --no-sync`, so it never changes the environment. It still does nothing when ruff or the environment is missing.
- `bump_pattern` and `bump_map` are gone from the template's `[tool.commitizen]`. The installed commitizen produced the same next version and changelog without them in every case tried, `!` and `BREAKING CHANGE:` footers included.

**What to do.** Nothing is required. If your own `pyproject.toml` still carries the two commitizen keys you may delete them, unless you rely on a custom value.

## Adding to this page

An entry belongs here when a downstream project would be **surprised** by the change: it breaks a
call that worked, requires a one-off action, or alters behaviour someone will notice without an
explanation to hand. Ordinary improvements do not need an entry.

Put the *reasoning* in the ADR or the per-topic doc and link it. This page answers "what changes
under me, and what do I do about it" — nothing else.

# All Documents

Complete index of all documentation, organized by audience and as a full alphabetical list.

> These lists are auto-generated from document frontmatter.
> Run `python tools/generate_doc_toc.py` to update.

## By Audience

### Using GCM
<!-- BEGIN:tag=gcm-guide -->
- [Gnome Connection Manager](index.md) - What GCM is, and where to start reading
- [Hosts and folders in GCM](HOSTS-AND-FOLDERS.md) - The server tree: making and moving folders, putting it in the order you want, and what export and import carry; the host dialog, commands on this computer, RDP, VNC, web and command hosts, a host's files over SFTP and SSHFS, and its log folder
- [Running GCM on Windows with WSL](WSL-SETUP.md) - Setting GCM up on Ubuntu 24.04 under WSL: installing it with one line, starting it from a Windows shortcut, one SSH agent for consoles, mounts and Nautilus through keychain and D-Bus, SFTP and SSHFS, setting the scale by hand on a high-DPI screen, and the faults that are WSLg's
- [Using terminals in GCM](TERMINAL-USAGE.md) - Selection, copy and paste, session recording, OSC 52, the buffer viewer, tab titles, consoles in windows of their own, typing into several consoles at once, tabs that need your attention, sessions that end or drop, font zoom, the shortcut table, snippets, a host's first connection, and what GCM does with a gcm.conf it cannot read or cannot write
<!-- END:tag=gcm-guide -->

### Working on GCM
<!-- BEGIN:tag=gcm-dev -->
- [ADR-0001: A stable id on every host record](decisions/0001-a-stable-id-on-every-host-record.md) - Why each saved host carries a random id, and what that makes possible
- [ADR-0002: Folders are records, not a path string](decisions/0002-folders-are-records-not-a-path-string.md) - Why the folder tree is stored as records keyed by id, with group kept as a derived path
- [ADR-0003: The msgids are English, and Spanish is a catalog](decisions/0003-the-msgids-are-english-and-spanish-is-a-catalog.md) - Why GCM's messages are written in English, and why that is what a locale with no catalog needs
- [ADR-0004: A save merges what each GCM changed](decisions/0004-a-save-merges-what-each-gcm-changed.md) - Why a save applies this GCM's changes to the gcm.conf it finds instead of writing its whole list, the rule, and what it still does not do
- [Clipboard and OSC 52](design/clipboard.md) - How GCM sets the clipboard for a program's OSC 52 writes, and why: one copy from a pair, and a write set again where WSLg's Weston ignored it
- [Connection Manager - Feature Specification](SPEC.md) - A statement of behaviour, written as a spec for a Qt 6 port that is not being built
- [Connection Types](design/connection-types.md) - How GCM opens each kind of host, and why: the registry of connection types, a type's own settings, command hosts, RDP through FreeRDP or Windows Remote Desktop, and web and VNC hosts
- [Developing on a Headless Machine](HEADLESS-DEVELOPMENT.md) - Coding GCM and running its full test suite on an Ubuntu 26.04 VM or LXC container with no screen, which steps each needs, and what stays on the Windows machine
- [Development Guide](DEVELOPING.md) - Setting up an environment, the task runner, running and writing the tests, and the traps of GitHub's tools
- [Gnome Connection Manager - Modern Project Structure](PROJECT_STRUCTURE.md) - What lives where, and where the modernization work stands
- [Menus and Window Placement](design/menus-and-windows.md) - Where GCM puts a pop-up menu so that it stays on the screen, which window each window it opens is placed over, what GTK reports of a window's place, size and monitor, and why
- [Packaging, the Installer and Releases](design/packaging.md) - Why the .deb and the .rpm declare what they do and run no script, how install.sh installs and updates GCM, what a release is, and how its packages are tested, with what was measured of each
- [Probing GCM Outside the Test Suite](PROBING.md) - Recipes for measuring GCM against real GTK, VTE, Wayland and packages without installing anything, from an Xvfb of a probe's own to a fresh Ubuntu, sshd, TigerVNC, headless sway and WSLg, with the traps each one hides
- [Session Logs, Recording and Transcripts](design/recording.md) - What GCM writes of a session and reads back, and why: the relay a session runs under, the names of a session's files, and the transcript rebuilt from a raw recording
- [Tab Names and Colours](design/tabs.md) - What a host's tab is called and the colour it is marked with, in the tab, the server tree and the Hosts menu, and why
- [Template Files and Syncs](design/template-sync.md) - Where each file of pyproject-template stands in GCM, the record and the ids that hold it to the tree, the order of a sync, and what was measured and rejected
- [Translations and the Spanish Catalog](design/translations.md) - Why the msgids are English, what glibc, Python's gettext and GtkBuilder were measured to do, how tests/test_i18n.py reads the catalogs, and the Spanish catalog's style rules
<!-- END:tag=gcm-dev -->

### Using the project template

These come from [pyproject-template](https://github.com/endavis/pyproject-template), which
this project's tooling is vendored from. "Users" here means users of the template, not of GCM.

<!-- BEGIN:audience=users -->
- [Doit Tasks Reference](development/doit-tasks-reference.md) - Complete reference for all doit automation tasks
- [GitHub Repository Settings](development/github-repository-settings.md) - Complete reference for all GitHub repository settings the template expects
- [Keeping Up to Date](template/updates.md) - Stay in sync with improvements to the pyproject-template
- [Migration Guide](template/migration.md) - Migrate existing Python projects to use this template
- [New Project Setup](template/new-project.md) - Create a new Python project from this template
- [Template Management](template/manage.md) - Unified interface for creating projects, checking updates, and syncing
- [Template Tools Reference](template/tools-reference.md) - Complete reference for all template tools in tools/pyproject_template/
- [Using This Template](template/index.md) - Overview of using pyproject-template for your Python projects
<!-- END:audience=users -->

### For Contributors
<!-- BEGIN:audience=contributors -->
- [ADR-0001: A stable id on every host record](decisions/0001-a-stable-id-on-every-host-record.md) - Why each saved host carries a random id, and what that makes possible
- [ADR-0002: Folders are records, not a path string](decisions/0002-folders-are-records-not-a-path-string.md) - Why the folder tree is stored as records keyed by id, with group kept as a derived path
- [ADR-0003: The msgids are English, and Spanish is a catalog](decisions/0003-the-msgids-are-english-and-spanish-is-a-catalog.md) - Why GCM's messages are written in English, and why that is what a locale with no catalog needs
- [ADR-0004: A save merges what each GCM changed](decisions/0004-a-save-merges-what-each-gcm-changed.md) - Why a save applies this GCM's changes to the gcm.conf it finds instead of writing its whole list, the rule, and what it still does not do
- [ADR-9001: Use uv for package management](decisions/9001-use-uv-for-package-management.md) - Use uv for dependency management, virtual environments and package installation
- [ADR-9002: Use doit for task automation](decisions/9002-use-doit-for-task-automation.md) - Use doit as the task runner for testing, linting, building and other routine operations
- [ADR-9003: Use ruff for linting and formatting](decisions/9003-use-ruff-for-linting-and-formatting.md) - Use ruff as the one tool for linting and formatting, in place of flake8, black and isort
- [ADR-9004: Auto-discover doit tasks from modules](decisions/9004-auto-discover-doit-tasks.md) - Import every task_* function under tools/doit/ automatically instead of listing each one in dodo.py
- [ADR-9005: AI agent command restrictions via hooks](decisions/9005-ai-agent-command-restrictions.md) - Block dangerous commands such as --force, --admin and --no-verify at the tool level, through each AI agent's hooks
- [ADR-9006: Merge-gate workflow requiring ready-to-merge label](decisions/9006-merge-gate-workflow.md) - A merge-gate workflow, enforced by branch protection, keeps a PR from merging until it carries the ready-to-merge label
- [ADR-9007: Use mypy for static type checking](decisions/9007-use-mypy-for-type-checking.md) - Use mypy in strict mode, run by doit code_check, the pre-commit hooks and CI
- [ADR-9008: PR-based development workflow](decisions/9008-pr-based-development-workflow.md) - Every change goes Issue → Branch → Commit → PR → Merge, and nothing is committed to main directly
- [ADR-9009: Use pre-commit hooks for quality gates](decisions/9009-use-pre-commit-hooks-for-quality-gates.md) - Run quality and safety checks through the pre-commit framework before every commit
- [ADR-9010: Use conventional commits format](decisions/9010-use-conventional-commits-format.md) - Write every commit message, merge commits included, in the Conventional Commits format
- [ADR-9011: Use pytest for testing](decisions/9011-use-pytest-for-testing.md) - Use pytest, with pytest-xdist for parallel runs and pytest-cov for coverage
- [ADR-9012: Use mkdocs with Material theme for documentation](decisions/9012-use-mkdocs-with-material-theme-for-documentation.md) - Build the documentation with MkDocs and the Material theme, and host it on GitHub Pages
- [ADR-9013: Python version support policy with bookend CI strategy](decisions/9013-python-version-support-policy.md) - Support the last three Python versions, testing the oldest and newest on every PR and older ones on demand
- [ADR-9014: Use click for application CLI](decisions/9014-use-click-for-application-cli.md) - Build the package's user-facing command-line interface with click, registered as a console script
- [ADR-9015: install_tools framework: archive extraction and custom URLs](decisions/9015-install-tools-framework-archive-extraction-and-custom-urls.md) - Extend the install_tools framework with archive extraction and custom download URLs, keeping it backward compatible
- [ADR-9016: Unify ADR directories under docs/decisions](decisions/9016-unify-adr-directories.md) - Keep every ADR in docs/decisions/, numbering template decisions 9XXX and project decisions from 0001
- [ADR-9017: Template tooling and its tests are template-owned](decisions/9017-template-tooling-and-its-tests-are-template-owned.md) - A test under tests/template/ is template-owned when its target does not survive configuration
- [ADR-9018: AGENTS.md carries only shared, always-on instructions](decisions/9018-agentsmd-carries-only-shared-always-on-instructions.md) - Content belongs in AGENTS.md only when it holds for every agent and must be in effect at all times
- [ADR-9019: The dangerous-command hook is a guardrail, not a security boundary](decisions/9019-the-dangerous-command-hook-is-a-guardrail-not-a-security-boundary.md) - The dangerous-command hook guards against a non-adversarial agent, not a determined one
- [ADR-9020: A template version is a commit SHA](decisions/9020-a-template-version-is-a-commit-sha.md) - A template version is a commit SHA, not a release tag or a branch name
- [ADR-9021: A PR may target the unmerged branch it builds on](decisions/9021-a-pr-may-target-the-unmerged-branch-it-builds-on.md) - A PR may target the unmerged branch it builds on, but it merges only into main
- [ADR-9022: Worktrees live in worktrees/, each with its own environment](decisions/9022-worktrees-live-in-worktrees-each-with-its-own-environment.md) - A worktree lives in worktrees/<branch>, is created with doit worktree_create, and has its own environment
- [ADR-9023: Shared workflow skills are written once in .agents/skills/ and generated for Claude](decisions/9023-shared-workflow-skills-live-in-agents-skills-generated-for-claude.md) - Shared workflow skills live once in .agents/skills/ and doit agent_skills_sync generates Claude's copy
- [ADR-9024: One implement-issue skill takes an issue to a green PR](decisions/9024-one-implement-issue-skill-takes-an-issue-to-a-green-pr.md) - One shared implement-issue skill replaces /claude:plan, /claude:implement, /ghi-finalize and the per-agent plan/implement matrix
- [ADR-9025: Delegated agents receive GitHub data from the host and run without network](decisions/9025-delegated-agents-receive-github-data-from-the-host-and-run-without-network.md) - The host fetches GitHub issue/PR data with doit agent_context and writes it to files, so delegated agent prompts read those instead of calling gh
- [ADR-9026: Doc-scanning tests honor sync-exclude.toml and discover markdown via git](decisions/9026-doc-scanning-tests-honor-sync-excludetoml-and-discover-markdown-via-git.md) - The shipped doc-link and doc-path tests discover markdown via git ls-files instead of rglob, and skip a target excluded in sync-exclude.toml
- [ADR-9027: implement-issue works in a per-issue worktree](decisions/9027-implement-issue-works-in-a-per-issue-worktree.md) - implement-issue always works in a per-issue worktree under worktrees/, so several issues can run at once
- [ADR-9028: implement-issues runs issues in parallel background agents](decisions/9028-implement-issues-runs-issues-in-parallel-background-agents.md) - implement-issues runs implement-issue for several issues at once, one worktree and one nested-capable background agent each, capped at 2 by default
- [ADR-9029: implement-issue host plan and Coder checking budget](decisions/9029-implement-issue-host-plan-and-coder-checking-budget.md) - The implement-issue host may write the plan after posting findings, with a review pass, and the Coder runs a bounded set of checks while Step 5 runs the one full doit code_check
- [ADR-9030: Cross-agent roles resolve through a per-user config](decisions/9030-cross-agent-roles-resolve-through-a-per-user-config.md) - Cross-agent roles resolve through one doit task reading a layered per-user config, subagent first, with Codex subagents taking a model and effort and Copilot subagent models resolving to the CLI
- [ADR-9031: A project adds rebuildable names for worktree removal in pyproject.toml](decisions/9031-a-project-adds-rebuildable-names-for-worktree-removal-in-pyprojecttoml.md) - doit pr_merge reads extra rebuildable names from [tool.pyproject-template.worktree] in the main checkout's pyproject.toml, rejecting over-broad names
- [ADR-9032: doit code_test divides xdist workers among the user's live test runs](decisions/9032-doit-test-divides-xdist-workers-among-the-users-live-test-runs.md) - doit code_test starts usable CPUs divided by (the user's live xdist runs + 1) workers, at least 1, unless PYTEST_XDIST_AUTO_NUM_WORKERS is set
- [ADR-9033: doit task names lead with the target they act on](decisions/9033-doit-task-names-lead-with-the-target-they-act-on.md) - Every doit task is named <target>_<action>; default is the only exception and the old names are removed with no aliases
- [ADR-9034: Managed repository settings live in one versioned file](decisions/9034-managed-repository-settings-live-in-one-versioned-file.md) - The managed repository settings are kept in one TOML file in version control, with labels and the Actions policy left where they are
- [ADR-9035: The recorded template commit is the base of a three-way sync check](decisions/9035-the-recorded-template-commit-is-the-base-of-a-three-way-sync-check.md) - The check compares the template at the recorded commit, the template at the checked commit and the project, and only reports
- [Agent Roles and Models](development/ai/agent-roles.md) - How to choose which CLI and model runs each cross-agent role (plan, plan review, code, review, adversarial review) from a per-user config
- [AI Agent Setup Guide](development/AI_SETUP.md) - Configure Claude, Copilot, Codex, and Antigravity for this project
- [AI Agent Token-Efficiency Add-Ons](development/ai/token-efficiency-add-ons.md) - Opt-in catalogue of external tools for reducing token usage in Claude Code sessions
- [AI Architectural Conventions](development/ai/architectural-conventions.md) - Imperative-form architectural rules AI agents must follow when generating code
- [AI Command Blocking](development/ai/command-blocking.md) - Hooks that block dangerous commands from AI agents
- [AI Enforcement Principles](development/ai/enforcement-principles.md) - How we enforce AI agent behavior in code and settings
- [Architecture Decision Records](decisions/README.md) - What an ADR is, the two numbering series, the ADR format, and how to create one with doit adr_create
- [CI/CD Testing Guide](development/ci-cd-testing.md) - GitHub Actions pipelines for testing, linting, and coverage
- [Claude Code Statusline](development/ai/statusline.md) - Custom statusline showing git branch, Python version, and project info
- [Clipboard and OSC 52](design/clipboard.md) - How GCM sets the clipboard for a program's OSC 52 writes, and why: one copy from a pair, and a write set again where WSLg's Weston ignored it
- [Connection Manager - Feature Specification](SPEC.md) - A statement of behaviour, written as a spec for a Qt 6 port that is not being built
- [Connection Types](design/connection-types.md) - How GCM opens each kind of host, and why: the registry of connection types, a type's own settings, command hosts, RDP through FreeRDP or Windows Remote Desktop, and web and VNC hosts
- [Cross-Agent Delegation Matrix](development/ai/cross-agent-delegation.md) - Commands that let any supported AI CLI hand a review task to any other; plan and implement are handled by the shared implement-issue skill instead
- [Dependabot Auto-merge](development/dependabot-automerge.md) - How the dependabot auto-merge workflow evaluates, enables, and skips PRs
- [Developing on a Headless Machine](HEADLESS-DEVELOPMENT.md) - Coding GCM and running its full test suite on an Ubuntu 26.04 VM or LXC container with no screen, which steps each needs, and what stays on the Windows machine
- [Development Guide](DEVELOPING.md) - Setting up an environment, the task runner, running and writing the tests, and the traps of GitHub's tools
- [Doit Tasks Reference](development/doit-tasks-reference.md) - Complete reference for all doit automation tasks
- [First 5 Minutes with an AI Agent](development/ai/first-5-minutes.md) - Narrative walkthrough of the AI agent workflow from issue to merge
- [GitHub Repository Settings](development/github-repository-settings.md) - Complete reference for all GitHub repository settings the template expects
- [Gnome Connection Manager - Modern Project Structure](PROJECT_STRUCTURE.md) - What lives where, and where the modernization work stands
- [install_tools Framework](development/install-tools-framework.md) - Reusable framework for installing developer tools from GitHub releases or other URLs into ~/.local/bin
- [LSP Tool and Diagnostic Noise](development/ai/lsp-tool.md) - What the LSP tool gives an AI agent, why pyright diagnostics arrive stale, and the two opt-outs agents can flip on themselves
- [Menus and Window Placement](design/menus-and-windows.md) - Where GCM puts a pop-up menu so that it stays on the screen, which window each window it opens is placed over, what GTK reports of a window's place, size and monitor, and why
- [Optional Extensions](development/extensions.md) - Additional tools and extensions for testing, security, and more
- [Packaging, the Installer and Releases](design/packaging.md) - Why the .deb and the .rpm declare what they do and run no script, how install.sh installs and updates GCM, what a release is, and how its packages are tested, with what was measured of each
- [Per-Stack Rule Files](development/ai/rule-files.md) - How to author, load and mirror the short self-check rule files in .claude/rules/
- [Probing GCM Outside the Test Suite](PROBING.md) - Recipes for measuring GCM against real GTK, VTE, Wayland and packages without installing anything, from an Xvfb of a probe's own to a fresh Ubuntu, sshd, TigerVNC, headless sway and WSLg, with the traps each one hides
- [Python Project Coding Standards](development/coding-standards.md) - Guidelines for exceptions, typing, structure, testing, and documentation
- [Release Automation & Security](development/release-and-automation.md) - Automated versioning, release management, and security tooling
- [Review Focus Areas](development/ai/review-focus-areas.md) - Checklists for the errors, tests, types and comments focus areas available to every review and adversarial-review surface
- [Ruff Auto-Fix on Edit Hook](development/ai/ruff-fix-hook.md) - PostToolUse hook that runs ruff --fix on edited Python files
- [Session Logs, Recording and Transcripts](design/recording.md) - What GCM writes of a session and reads back, and why: the relay a session runs under, the names of a session's files, and the transcript rebuilt from a raw recording
- [Slash Commands and Workflows](development/ai/slash-commands.md) - Reference for the slash commands and dual-agent workflow this project ships with
- [Tab Names and Colours](design/tabs.md) - What a host's tab is called and the colour it is marked with, in the tab, the server tree and the Hosts menu, and why
- [Template Files and Syncs](design/template-sync.md) - Where each file of pyproject-template stands in GCM, the record and the ids that hold it to the tree, the order of a sync, and what was measured and rejected
- [Template Tools Reference](template/tools-reference.md) - Complete reference for all template tools in tools/pyproject_template/
- [Tooling Roles and Architectural Boundaries](development/tooling-roles.md) - What each tool is for, who uses it, and where runtime code ends and dev tooling begins
- [Translations and the Spanish Catalog](design/translations.md) - Why the msgids are English, what glibc, Python's gettext and GtkBuilder were measured to do, how tests/test_i18n.py reads the catalogs, and the Spanish catalog's style rules
<!-- END:audience=contributors -->

### For AI Agents
<!-- BEGIN:audience=ai-agents -->
- [Agent Roles and Models](development/ai/agent-roles.md) - How to choose which CLI and model runs each cross-agent role (plan, plan review, code, review, adversarial review) from a per-user config
- [AI Agent Setup Guide](development/AI_SETUP.md) - Configure Claude, Copilot, Codex, and Antigravity for this project
- [AI Agent Sync Checklist](template/ai-sync-checklist.md) - Step-by-step checklist for AI agents synchronizing downstream projects with pyproject-template
- [AI Agent Token-Efficiency Add-Ons](development/ai/token-efficiency-add-ons.md) - Opt-in catalogue of external tools for reducing token usage in Claude Code sessions
- [AI Architectural Conventions](development/ai/architectural-conventions.md) - Imperative-form architectural rules AI agents must follow when generating code
- [AI Command Blocking](development/ai/command-blocking.md) - Hooks that block dangerous commands from AI agents
- [AI Enforcement Principles](development/ai/enforcement-principles.md) - How we enforce AI agent behavior in code and settings
- [Architecture Decision Records](decisions/README.md) - What an ADR is, the two numbering series, the ADR format, and how to create one with doit adr_create
- [Claude Code Statusline](development/ai/statusline.md) - Custom statusline showing git branch, Python version, and project info
- [Cross-Agent Delegation Matrix](development/ai/cross-agent-delegation.md) - Commands that let any supported AI CLI hand a review task to any other; plan and implement are handled by the shared implement-issue skill instead
- [First 5 Minutes with an AI Agent](development/ai/first-5-minutes.md) - Narrative walkthrough of the AI agent workflow from issue to merge
- [LSP Tool and Diagnostic Noise](development/ai/lsp-tool.md) - What the LSP tool gives an AI agent, why pyright diagnostics arrive stale, and the two opt-outs agents can flip on themselves
- [Review Focus Areas](development/ai/review-focus-areas.md) - Checklists for the errors, tests, types and comments focus areas available to every review and adversarial-review surface
- [Ruff Auto-Fix on Edit Hook](development/ai/ruff-fix-hook.md) - PostToolUse hook that runs ruff --fix on edited Python files
- [Slash Commands and Workflows](development/ai/slash-commands.md) - Reference for the slash commands and dual-agent workflow this project ships with
- [Tooling Roles and Architectural Boundaries](development/tooling-roles.md) - What each tool is for, who uses it, and where runtime code ends and dev tooling begins
<!-- END:audience=ai-agents -->

## Complete Index
<!-- BEGIN:all -->
- [ADR-0001: A stable id on every host record](decisions/0001-a-stable-id-on-every-host-record.md) - Why each saved host carries a random id, and what that makes possible
- [ADR-0002: Folders are records, not a path string](decisions/0002-folders-are-records-not-a-path-string.md) - Why the folder tree is stored as records keyed by id, with group kept as a derived path
- [ADR-0003: The msgids are English, and Spanish is a catalog](decisions/0003-the-msgids-are-english-and-spanish-is-a-catalog.md) - Why GCM's messages are written in English, and why that is what a locale with no catalog needs
- [ADR-0004: A save merges what each GCM changed](decisions/0004-a-save-merges-what-each-gcm-changed.md) - Why a save applies this GCM's changes to the gcm.conf it finds instead of writing its whole list, the rule, and what it still does not do
- [ADR-9001: Use uv for package management](decisions/9001-use-uv-for-package-management.md) - Use uv for dependency management, virtual environments and package installation
- [ADR-9002: Use doit for task automation](decisions/9002-use-doit-for-task-automation.md) - Use doit as the task runner for testing, linting, building and other routine operations
- [ADR-9003: Use ruff for linting and formatting](decisions/9003-use-ruff-for-linting-and-formatting.md) - Use ruff as the one tool for linting and formatting, in place of flake8, black and isort
- [ADR-9004: Auto-discover doit tasks from modules](decisions/9004-auto-discover-doit-tasks.md) - Import every task_* function under tools/doit/ automatically instead of listing each one in dodo.py
- [ADR-9005: AI agent command restrictions via hooks](decisions/9005-ai-agent-command-restrictions.md) - Block dangerous commands such as --force, --admin and --no-verify at the tool level, through each AI agent's hooks
- [ADR-9006: Merge-gate workflow requiring ready-to-merge label](decisions/9006-merge-gate-workflow.md) - A merge-gate workflow, enforced by branch protection, keeps a PR from merging until it carries the ready-to-merge label
- [ADR-9007: Use mypy for static type checking](decisions/9007-use-mypy-for-type-checking.md) - Use mypy in strict mode, run by doit code_check, the pre-commit hooks and CI
- [ADR-9008: PR-based development workflow](decisions/9008-pr-based-development-workflow.md) - Every change goes Issue → Branch → Commit → PR → Merge, and nothing is committed to main directly
- [ADR-9009: Use pre-commit hooks for quality gates](decisions/9009-use-pre-commit-hooks-for-quality-gates.md) - Run quality and safety checks through the pre-commit framework before every commit
- [ADR-9010: Use conventional commits format](decisions/9010-use-conventional-commits-format.md) - Write every commit message, merge commits included, in the Conventional Commits format
- [ADR-9011: Use pytest for testing](decisions/9011-use-pytest-for-testing.md) - Use pytest, with pytest-xdist for parallel runs and pytest-cov for coverage
- [ADR-9012: Use mkdocs with Material theme for documentation](decisions/9012-use-mkdocs-with-material-theme-for-documentation.md) - Build the documentation with MkDocs and the Material theme, and host it on GitHub Pages
- [ADR-9013: Python version support policy with bookend CI strategy](decisions/9013-python-version-support-policy.md) - Support the last three Python versions, testing the oldest and newest on every PR and older ones on demand
- [ADR-9014: Use click for application CLI](decisions/9014-use-click-for-application-cli.md) - Build the package's user-facing command-line interface with click, registered as a console script
- [ADR-9015: install_tools framework: archive extraction and custom URLs](decisions/9015-install-tools-framework-archive-extraction-and-custom-urls.md) - Extend the install_tools framework with archive extraction and custom download URLs, keeping it backward compatible
- [ADR-9016: Unify ADR directories under docs/decisions](decisions/9016-unify-adr-directories.md) - Keep every ADR in docs/decisions/, numbering template decisions 9XXX and project decisions from 0001
- [ADR-9017: Template tooling and its tests are template-owned](decisions/9017-template-tooling-and-its-tests-are-template-owned.md) - A test under tests/template/ is template-owned when its target does not survive configuration
- [ADR-9018: AGENTS.md carries only shared, always-on instructions](decisions/9018-agentsmd-carries-only-shared-always-on-instructions.md) - Content belongs in AGENTS.md only when it holds for every agent and must be in effect at all times
- [ADR-9019: The dangerous-command hook is a guardrail, not a security boundary](decisions/9019-the-dangerous-command-hook-is-a-guardrail-not-a-security-boundary.md) - The dangerous-command hook guards against a non-adversarial agent, not a determined one
- [ADR-9020: A template version is a commit SHA](decisions/9020-a-template-version-is-a-commit-sha.md) - A template version is a commit SHA, not a release tag or a branch name
- [ADR-9021: A PR may target the unmerged branch it builds on](decisions/9021-a-pr-may-target-the-unmerged-branch-it-builds-on.md) - A PR may target the unmerged branch it builds on, but it merges only into main
- [ADR-9022: Worktrees live in worktrees/, each with its own environment](decisions/9022-worktrees-live-in-worktrees-each-with-its-own-environment.md) - A worktree lives in worktrees/<branch>, is created with doit worktree_create, and has its own environment
- [ADR-9023: Shared workflow skills are written once in .agents/skills/ and generated for Claude](decisions/9023-shared-workflow-skills-live-in-agents-skills-generated-for-claude.md) - Shared workflow skills live once in .agents/skills/ and doit agent_skills_sync generates Claude's copy
- [ADR-9024: One implement-issue skill takes an issue to a green PR](decisions/9024-one-implement-issue-skill-takes-an-issue-to-a-green-pr.md) - One shared implement-issue skill replaces /claude:plan, /claude:implement, /ghi-finalize and the per-agent plan/implement matrix
- [ADR-9025: Delegated agents receive GitHub data from the host and run without network](decisions/9025-delegated-agents-receive-github-data-from-the-host-and-run-without-network.md) - The host fetches GitHub issue/PR data with doit agent_context and writes it to files, so delegated agent prompts read those instead of calling gh
- [ADR-9026: Doc-scanning tests honor sync-exclude.toml and discover markdown via git](decisions/9026-doc-scanning-tests-honor-sync-excludetoml-and-discover-markdown-via-git.md) - The shipped doc-link and doc-path tests discover markdown via git ls-files instead of rglob, and skip a target excluded in sync-exclude.toml
- [ADR-9027: implement-issue works in a per-issue worktree](decisions/9027-implement-issue-works-in-a-per-issue-worktree.md) - implement-issue always works in a per-issue worktree under worktrees/, so several issues can run at once
- [ADR-9028: implement-issues runs issues in parallel background agents](decisions/9028-implement-issues-runs-issues-in-parallel-background-agents.md) - implement-issues runs implement-issue for several issues at once, one worktree and one nested-capable background agent each, capped at 2 by default
- [ADR-9029: implement-issue host plan and Coder checking budget](decisions/9029-implement-issue-host-plan-and-coder-checking-budget.md) - The implement-issue host may write the plan after posting findings, with a review pass, and the Coder runs a bounded set of checks while Step 5 runs the one full doit code_check
- [ADR-9030: Cross-agent roles resolve through a per-user config](decisions/9030-cross-agent-roles-resolve-through-a-per-user-config.md) - Cross-agent roles resolve through one doit task reading a layered per-user config, subagent first, with Codex subagents taking a model and effort and Copilot subagent models resolving to the CLI
- [ADR-9031: A project adds rebuildable names for worktree removal in pyproject.toml](decisions/9031-a-project-adds-rebuildable-names-for-worktree-removal-in-pyprojecttoml.md) - doit pr_merge reads extra rebuildable names from [tool.pyproject-template.worktree] in the main checkout's pyproject.toml, rejecting over-broad names
- [ADR-9032: doit code_test divides xdist workers among the user's live test runs](decisions/9032-doit-test-divides-xdist-workers-among-the-users-live-test-runs.md) - doit code_test starts usable CPUs divided by (the user's live xdist runs + 1) workers, at least 1, unless PYTEST_XDIST_AUTO_NUM_WORKERS is set
- [ADR-9033: doit task names lead with the target they act on](decisions/9033-doit-task-names-lead-with-the-target-they-act-on.md) - Every doit task is named <target>_<action>; default is the only exception and the old names are removed with no aliases
- [ADR-9034: Managed repository settings live in one versioned file](decisions/9034-managed-repository-settings-live-in-one-versioned-file.md) - The managed repository settings are kept in one TOML file in version control, with labels and the Actions policy left where they are
- [ADR-9035: The recorded template commit is the base of a three-way sync check](decisions/9035-the-recorded-template-commit-is-the-base-of-a-three-way-sync-check.md) - The check compares the template at the recorded commit, the template at the checked commit and the project, and only reports
- [Agent Roles and Models](development/ai/agent-roles.md) - How to choose which CLI and model runs each cross-agent role (plan, plan review, code, review, adversarial review) from a per-user config
- [AI Agent Setup Guide](development/AI_SETUP.md) - Configure Claude, Copilot, Codex, and Antigravity for this project
- [AI Agent Sync Checklist](template/ai-sync-checklist.md) - Step-by-step checklist for AI agents synchronizing downstream projects with pyproject-template
- [AI Agent Token-Efficiency Add-Ons](development/ai/token-efficiency-add-ons.md) - Opt-in catalogue of external tools for reducing token usage in Claude Code sessions
- [AI Architectural Conventions](development/ai/architectural-conventions.md) - Imperative-form architectural rules AI agents must follow when generating code
- [AI Command Blocking](development/ai/command-blocking.md) - Hooks that block dangerous commands from AI agents
- [AI Enforcement Principles](development/ai/enforcement-principles.md) - How we enforce AI agent behavior in code and settings
- [Architecture Decision Records](decisions/README.md) - What an ADR is, the two numbering series, the ADR format, and how to create one with doit adr_create
- [CI/CD Testing Guide](development/ci-cd-testing.md) - GitHub Actions pipelines for testing, linting, and coverage
- [Claude Code Statusline](development/ai/statusline.md) - Custom statusline showing git branch, Python version, and project info
- [Clipboard and OSC 52](design/clipboard.md) - How GCM sets the clipboard for a program's OSC 52 writes, and why: one copy from a pair, and a write set again where WSLg's Weston ignored it
- [Connection Manager - Feature Specification](SPEC.md) - A statement of behaviour, written as a spec for a Qt 6 port that is not being built
- [Connection Types](design/connection-types.md) - How GCM opens each kind of host, and why: the registry of connection types, a type's own settings, command hosts, RDP through FreeRDP or Windows Remote Desktop, and web and VNC hosts
- [Consumer Notes](template/consumer-notes.md) - Breaking changes and behaviour changes that arrive when a project syncs from the template.
- [Cross-Agent Delegation Matrix](development/ai/cross-agent-delegation.md) - Commands that let any supported AI CLI hand a review task to any other; plan and implement are handled by the shared implement-issue skill instead
- [Dependabot Auto-merge](development/dependabot-automerge.md) - How the dependabot auto-merge workflow evaluates, enables, and skips PRs
- [Developing on a Headless Machine](HEADLESS-DEVELOPMENT.md) - Coding GCM and running its full test suite on an Ubuntu 26.04 VM or LXC container with no screen, which steps each needs, and what stays on the Windows machine
- [Development Guide](DEVELOPING.md) - Setting up an environment, the task runner, running and writing the tests, and the traps of GitHub's tools
- [Doit Tasks Reference](development/doit-tasks-reference.md) - Complete reference for all doit automation tasks
- [First 5 Minutes with an AI Agent](development/ai/first-5-minutes.md) - Narrative walkthrough of the AI agent workflow from issue to merge
- [GitHub Repository Settings](development/github-repository-settings.md) - Complete reference for all GitHub repository settings the template expects
- [Gnome Connection Manager](index.md) - What GCM is, and where to start reading
- [Gnome Connection Manager - Modern Project Structure](PROJECT_STRUCTURE.md) - What lives where, and where the modernization work stands
- [Hosts and folders in GCM](HOSTS-AND-FOLDERS.md) - The server tree: making and moving folders, putting it in the order you want, and what export and import carry; the host dialog, commands on this computer, RDP, VNC, web and command hosts, a host's files over SFTP and SSHFS, and its log folder
- [install_tools Framework](development/install-tools-framework.md) - Reusable framework for installing developer tools from GitHub releases or other URLs into ~/.local/bin
- [Keeping Up to Date](template/updates.md) - Stay in sync with improvements to the pyproject-template
- [LSP Tool and Diagnostic Noise](development/ai/lsp-tool.md) - What the LSP tool gives an AI agent, why pyright diagnostics arrive stale, and the two opt-outs agents can flip on themselves
- [Menus and Window Placement](design/menus-and-windows.md) - Where GCM puts a pop-up menu so that it stays on the screen, which window each window it opens is placed over, what GTK reports of a window's place, size and monitor, and why
- [Migration Guide](template/migration.md) - Migrate existing Python projects to use this template
- [New Project Setup](template/new-project.md) - Create a new Python project from this template
- [Optional Extensions](development/extensions.md) - Additional tools and extensions for testing, security, and more
- [Packaging, the Installer and Releases](design/packaging.md) - Why the .deb and the .rpm declare what they do and run no script, how install.sh installs and updates GCM, what a release is, and how its packages are tested, with what was measured of each
- [Per-Stack Rule Files](development/ai/rule-files.md) - How to author, load and mirror the short self-check rule files in .claude/rules/
- [Probing GCM Outside the Test Suite](PROBING.md) - Recipes for measuring GCM against real GTK, VTE, Wayland and packages without installing anything, from an Xvfb of a probe's own to a fresh Ubuntu, sshd, TigerVNC, headless sway and WSLg, with the traps each one hides
- [Python Project Coding Standards](development/coding-standards.md) - Guidelines for exceptions, typing, structure, testing, and documentation
- [Release Automation & Security](development/release-and-automation.md) - Automated versioning, release management, and security tooling
- [Review Focus Areas](development/ai/review-focus-areas.md) - Checklists for the errors, tests, types and comments focus areas available to every review and adversarial-review surface
- [Ruff Auto-Fix on Edit Hook](development/ai/ruff-fix-hook.md) - PostToolUse hook that runs ruff --fix on edited Python files
- [Running GCM on Windows with WSL](WSL-SETUP.md) - Setting GCM up on Ubuntu 24.04 under WSL: installing it with one line, starting it from a Windows shortcut, one SSH agent for consoles, mounts and Nautilus through keychain and D-Bus, SFTP and SSHFS, setting the scale by hand on a high-DPI screen, and the faults that are WSLg's
- [Session Logs, Recording and Transcripts](design/recording.md) - What GCM writes of a session and reads back, and why: the relay a session runs under, the names of a session's files, and the transcript rebuilt from a raw recording
- [Slash Commands and Workflows](development/ai/slash-commands.md) - Reference for the slash commands and dual-agent workflow this project ships with
- [Tab Names and Colours](design/tabs.md) - What a host's tab is called and the colour it is marked with, in the tab, the server tree and the Hosts menu, and why
- [Template Files and Syncs](design/template-sync.md) - Where each file of pyproject-template stands in GCM, the record and the ids that hold it to the tree, the order of a sync, and what was measured and rejected
- [Template Management](template/manage.md) - Unified interface for creating projects, checking updates, and syncing
- [Template Tools Reference](template/tools-reference.md) - Complete reference for all template tools in tools/pyproject_template/
- [Tooling Roles and Architectural Boundaries](development/tooling-roles.md) - What each tool is for, who uses it, and where runtime code ends and dev tooling begins
- [Translations and the Spanish Catalog](design/translations.md) - Why the msgids are English, what glibc, Python's gettext and GtkBuilder were measured to do, how tests/test_i18n.py reads the catalogs, and the Spanish catalog's style rules
- [Using terminals in GCM](TERMINAL-USAGE.md) - Selection, copy and paste, session recording, OSC 52, the buffer viewer, tab titles, consoles in windows of their own, typing into several consoles at once, tabs that need your attention, sessions that end or drop, font zoom, the shortcut table, snippets, a host's first connection, and what GCM does with a gcm.conf it cannot read or cannot write
- [Using This Template](template/index.md) - Overview of using pyproject-template for your Python projects
<!-- END:all -->

---

## Contributing to Documentation

When adding new documentation:

1. Add frontmatter with `title`, `description`, `audience`, and `tags`:
   ```yaml
   ---
   title: My New Guide
   description: Short description for the index
   audience:
     - users
     - contributors
   tags:
     - setup
     - getting-started
   ---
   ```

2. Place the file in the appropriate directory

3. Run `python tools/generate_doc_toc.py` to update this index

4. The pre-commit hook will also run automatically on commit

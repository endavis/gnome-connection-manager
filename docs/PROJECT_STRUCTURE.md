---
title: "Gnome Connection Manager - Modern Project Structure"
description: "What lives where, and where the modernization work stands"
audience:
  - contributors
tags:
  - gcm
  - gcm-dev
  - development
  - structure
---

# Gnome Connection Manager - Modern Project Structure

## ✅ Completed Setup

### Project Layout
```
gnome-connection-manager/
├── pyproject.toml          # Modern Python project configuration
├── .python-version         # The Python uv uses: /usr/bin/python3
├── .gitignore             # Comprehensive Python gitignore
├── dodo.py                # Task runner entry point (doit)
├── AGENTS.md              # Notes for contributors and coding agents, module by module
├── .config/pyproject_template/  # The template commit GCM is at, and what GCM does with its files
├── src/
│   └── gnome_connection_manager/
│       ├── __init__.py           # Package root
│       ├── __main__.py           # Entry point
│       ├── main.py               # Application launcher
│       ├── app.py                # Main application code: windows, dialogs, consoles
│       ├── relay.py              # PTY relay for OSC 52 and raw recording, its own process
│       ├── ui/                   # UI components (future)
│       └── utils/                # Logic with no widgets in it, tested without a display
│           ├── activity.py       # When a console busy out of sight has gone quiet
│           ├── afterlogin.py     # When a host's commands after login are typed
│           ├── childpython.py    # How GCM starts its Python children
│           ├── configfile.py     # Reading and writing gcm.conf and an export; what a save keeps
│           ├── configpaths.py    # Which directory holds gcm.conf
│           ├── connections.py    # The connection types, one class per kind of host
│           ├── crypto.py         # Encryption of stored passwords
│           ├── folders.py        # The folder tree hosts are filed under
│           ├── hosts.py          # The host record, read from and written to gcm.conf
│           ├── keyfile.py        # The key file: read, made whole, and what a password is read with
│           ├── logpaths.py       # Session log names and layout, and tab labels
│           ├── menuplacement.py  # Where a pop-up menu goes so that it stays on the screen
│           ├── merge.py          # A save's merge with what another GCM saved since this one read gcm.conf
│           ├── osc52.py          # OSC 52 clipboard writes found in a byte stream
│           ├── placeholders.py   # A host's values filled into a command
│           ├── remotefiles.py    # A host's files: its sftp:// address, sshfs mounts
│           ├── shortcuts.py      # Custom keys, font scale, a snippet's key
│           ├── snippets.py       # The snippet library
│           ├── store.py          # gcm.conf and an export as data: what a load reads, what a save writes
│           ├── tabcolors.py      # The colour a host's tabs and tree row are marked with
│           ├── tabnames.py       # What a host's tab is called
│           ├── trace.py          # GCM_TRACE: trace lines for drags and menus
│           ├── transcript.py     # A readable transcript from a raw recording
│           ├── updates.py        # Whether a newer GCM has been released
│           ├── urlregex.py       # Link and file:line patterns
│           ├── vtehtml.py        # VTE's HTML export, for the buffer viewer
│           └── wslg.py           # Whether WSLg cannot draw GCM's window
├── data/                  # Non-Python assets
│   ├── ui/
│   │   ├── gnome-connection-manager.glade
│   │   ├── donate.gif
│   │   └── icon.png
│   ├── scripts/
│   │   ├── ssh.expect     # Types a stored password for ssh, telnet and FreeRDP
│   │   ├── gcm-winsize    # Passes a tab's size on to the program ssh.expect runs
│   │   └── gcm-askpass    # ssh's askpass, for a mount with a stored password
│   ├── style.css
│   └── icon.png
├── docs/                  # The guides, this page, the design notes and decision records
├── tests/                 # The pytest suite
├── tools/                 # build_mo.py, packages.py, packaged_command.py, release_check.py, install_test.sh, start_installed.sh, sandbox.py, screenshot.py, template_record.py, wslg_windows.py, generate_doc_toc.py, junit_summary.py, mutation_issue.py, mutation_start_check.py, package_coverage.py, the doit tasks
│                          # (GCM's in doit/gcm.py), and the vendored hooks and template tooling
└── lang/                  # Translations
```

### Tools & Configuration

**Package Manager:** uv (modern, fast Python package manager)
- Virtual environment built from `/usr/bin/python3` with `--system-site-packages`, for GTK
- Development dependencies: ruff, mypy, pytest

**Code Quality:**
- `ruff` - Linting & formatting (replaces black, flake8, isort)
- `mypy` - Type checking
- `pytest` - Testing framework

**Entry Points:**
- `gnome-connection-manager` - Main command
- `gcm` - Short alias
- `python -m gnome_connection_manager` - Module execution

### Quick Start

Build the environment as [Setup Development Environment](DEVELOPING.md#setup-development-environment) says, then:

```bash
# Run application
uv run python -m gnome_connection_manager

# Development tasks (doit)
doit app_launch    # Run the app
doit code_check     # Lint, typecheck, test
doit code_format    # Format code
```

### What's Next?

#### Phase 1: Refactor - Code Quality ✅ COMPLETE
- [x] Modern Python project structure
- [x] uv dependency management
- [x] Fix imports in app.py
- [x] Add basic type hints (15+ key functions)
- [x] Run ruff auto-fixes and formatting
- [x] Fix undefined-name errors (107 fixed)
- [x] Fix None comparisons (51 fixed: `== None` → `is None`)
- [x] Modernize string formatting (88 fixed: `%s` → f-strings)
- [x] Fix type comparisons (9 fixed: `type()` → `isinstance()`)
- [x] Fix bare except clauses (26 fixed - added specific exception types)
- [x] Fix import locations (13 fixed - moved imports to top)
- [x] Pathlib conversions for os.path.join (9 fixed - `os.path.join` → pathlib)
- [x] Clean up unused variables (6 fixed)
- [x] Fix Gdk version requirement warning
- [x] Additional pathlib conversions (13 fixed - os.path.exists, os.makedirs, etc.)
- [x] Code simplifications (13 fixed - ternary operators, context managers, etc.)
- [x] Bugbear issues (5 fixed - lambda bindings, unused variables, etc.)

**Progress:** complete. `ruff check src/ tests/ tools/` reports nothing, and `doit code_check`
enforces that along with the formatter, so the figures that used to be quoted here are kept
by the gate rather than by this page.

#### Phase 2: Modernize (Future)
- [x] Convert to GtkApplication framework (single-instance `GcmApplication` with action handling)
- [x] Replace SimpleGladeApp with direct GtkBuilder (`GladeComponent` helper inside `app.py`)
- [x] Add GAction/GMenu system (application/menubar exported through `Gio.Menu`)
- [x] Proper logging instead of prints (structured logging via `logging`, configurable with `GCM_LOG_LEVEL`)
- [x] Add comprehensive test suite (`doit code_test`; `tests/conftest.py` stubs `gi`, and the
      tests that need a real toolkit drive GTK and VTE under their own Xvfb)

#### Phase 3: GTK4 (Long-term)
- [ ] Port to GTK4
- [ ] Menu → PopoverMenu
- [ ] Add Libadwaita
- [ ] Modern UI patterns

### System Requirements

**GTK Dependencies (must be installed via system packages):**
```bash
# Ubuntu/Debian
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-vte-2.91 expect

# Fedora
sudo dnf install python3-gobject gtk3 vte291 expect
```

**Python:** 3.12+, the system's own `/usr/bin/python3`

### Benefits of New Structure

1. **Standard Python layout** - src/ layout prevents import issues
2. **Modern tooling** - uv is 10-100x faster than pip
3. **Type safety** - mypy for gradual typing
4. **Code quality** - ruff for fast linting/formatting
5. **Proper packaging** - Can publish to PyPI
6. **Development workflow** - doit tasks for common operations
7. **Reproducible** - uv.lock pins every dependency

### Migration Notes

- Old `gnome_connection_manager.py` → `src/gnome_connection_manager/app.py`
- Utilities moved to `src/gnome_connection_manager/utils/`
- Data files moved to `data/`
- Entry points configured in `pyproject.toml`
- Import paths need updating in app.py (next step)

### Remaining Code Quality Issues

Both are deliberate, and `pyproject.toml` records the exemption rather than this page:
- [ ] N801: Class name `conf` - Used extensively throughout codebase, requires widespread refactoring
- [ ] SIM115: One file operation without context manager - Intentional design for logging (file must remain open)

Both are intentionally deferred: `conf` is used throughout, so renaming it is a wide
refactor for no behaviour change, and the logging file has to outlive the `with` block that
would close it.

**For Future Phases:**
- [ ] Rename modules to follow Python naming conventions (Phase 2)
- [ ] GTK deprecation warnings (will be addressed in GTK4 migration - Phase 3)
- [ ] Complete type hint coverage (Ongoing)

---

**Status:** Phase 1 is complete and Phase 2 is most of the way there — the application
framework, the menus, logging and the test suite are all in. What is left of Phase 2 is the
module renaming; Phase 3, the GTK4 port, has not started. The lint and formatting gates are
enforced by `doit code_check` rather than tracked here, because a number written into prose goes
stale and this page's did.

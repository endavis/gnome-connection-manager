---
title: "Development Guide"
description: "Setting up an environment, the task runner, running and writing the tests, and the traps of GitHub's tools"
audience:
  - contributors
tags:
  - gcm
  - gcm-dev
  - development
---

# Development Guide

This guide covers the modern Python project structure for Gnome Connection Manager.

## Project Structure

```
gnome-connection-manager/
├── src/gnome_connection_manager/  # Main package
│   ├── __init__.py               # Package initialization
│   ├── __main__.py               # CLI entry point
│   ├── main.py                   # Application launcher
│   ├── app.py                    # Main application (legacy code)
│   ├── relay.py                  # PTY relay for OSC 52 and raw recording
│   ├── ui/                       # UI components
│   └── utils/                    # Logic with no widgets in it, a module per concern
├── data/                         # Non-code assets
│   ├── ui/                      # Glade UI files
│   ├── scripts/                 # The Expect script, its size helper, and ssh's askpass
│   └── style.css                # GTK CSS
├── lang/                         # Translations
├── tests/                        # Test suite
├── pyproject.toml               # Project metadata & config
├── dodo.py                      # Task runner entry point (doit)
└── README.md                    # User documentation
```

## Getting Started

### Prerequisites

1. **System Packages** (required for GTK):
   ```bash
   # Ubuntu/Debian
   sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-3.0 gir1.2-vte-2.91 expect

   # Fedora
   sudo dnf install python3-gobject gtk3 vte291 expect
   ```

   The programs some kinds of host and some features use, such as FreeRDP for RDP hosts
   and `sshfs` for mounting a host's files, are optional. The README's
   [Optional programs](../README.md#optional-programs) lists them, and
   [Project structure](PROJECT_STRUCTURE.md) has each module.

2. **uv** (Python package manager):
   ```bash
   curl -LsSf https://astral.sh/uv/install.sh | sh
   ```

3. **doit** (task runner) -- a dev dependency, installed by the setup step below.
   No separate install is needed.

> Use the doit tasks for day-to-day development (`doit app_launch`, `doit code_check`, etc.).
> When you need to run a command that doesn't have a task, wrap it with `uv run ...`
> so the project environment is used.

### Setup Development Environment

GCM reaches GTK and VTE through PyGObject, which the system's packages (Prerequisites, above)
install for the system's own `python3`. So the environment is built from `/usr/bin/python3`,
with that Python's site packages in reach, as CI builds it. From a clone, before any other
`uv` command:

```bash
# Create the virtual environment, with the system's site packages (for GTK)
uv venv --system-site-packages --python /usr/bin/python3 --clear

# Install the development dependencies, the security tools among them
uv sync --all-extras --dev

# Check that PyGObject is in reach: this prints nothing
uv run python -c "import gi"

# Activate environment
source .venv/bin/activate
```

- **`--clear`** replaces a `.venv` that is there, which `uv venv` otherwise refuses to
  (`A virtual environment already exists`), so the same lines build it again.
- **Nothing to set.** `.python-version` names `/usr/bin/python3`, so a later `uv run`, `uv sync`
  or `doit install_dev` keeps `.venv` on that Python. A shell's own `UV_PYTHON` comes before
  the file: one that names another Python makes the next `uv run` replace `.venv` with one on
  a Python of uv's own, where `import gi` fails. Unset it, or set it to `/usr/bin/python3`.
  A version manager that reads the file, such as pyenv, may not understand a path: not tried.
- **A `uv run` or `uv sync` before these commands** makes a `.venv` without the system's site
  packages, and `import gi` fails with `ModuleNotFoundError: No module named 'gi'`. Run the
  commands above then: `--clear` replaces it.
- **The system's Python must be 3.12 or newer**, as `requires-python` says, and CI's is Ubuntu
  24.04's 3.12.3. Where `/usr/bin/python3` is older, or is not there, uv stops with an error
  and leaves `.venv` as it was. Measured with uv 0.13.10, with `/nonexistent/bin/python3` in
  the file, where the error does not say that the path comes from `.python-version`:

  ```text
  error: No interpreter found at path `/nonexistent/bin/python3`
  ```

  And with a Python 3.11.18 at the path:

  ```text
  Using CPython 3.11.18 interpreter at: /home/runner/.local/share/uv/python/cpython-3.11-linux-x86_64-gnu/bin/python3.11
  error: The Python request from `.python-version` resolved to Python 3.11.18, which is incompatible with the project's Python requirement: `>=3.12` (from `project.requires-python`)
  Use `uv python pin` to update the `.python-version` file to a compatible version
  ```

  Do not take that last line's advice: `uv python pin` writes a version over the path, and
  where the system has no Python of that version, uv makes one of its own, which has no `gi`.
  PyGObject is built for the system's `python3`, so use a release whose `python3` is 3.12 or
  newer.

- **`doit install_venv`** runs the same two commands, both with `UV_PYTHON=/usr/bin/python3`
  whatever the shell sets, and then checks `include-system-site-packages = true` in
  `.venv/pyvenv.cfg` and a working `import gi`; where either fails it says what is wrong and
  the commands to run, and exits 1. Where the shell's `UV_PYTHON` names another Python, it
  ends by saying so. It needs a `doit` that runs, so it is for a `.venv` that has `doit` and
  no `gi`. In a fresh clone, or after a `uv run` has replaced `.venv`, run the commands above.
- A machine with no screen, such as an Ubuntu 26.04 container, needs more: see
  [Developing without a screen](HEADLESS-DEVELOPMENT.md).

## Development Workflow

### Running the Application

```bash
# Using doit (preferred)
doit app_launch

# Or directly through uv
uv run python -m gnome_connection_manager
```

A GCM run from a checkout uses that checkout's `data/`, and sets no variable for it. One
thing can change that: a GCM up to 2.3.0 gives its tabs `GCM_DATA_DIR`, `GCM_GLADE_DIR` and
`GCM_SCRIPTS_DIR`, and `app.py` takes its data folder from the first. So from a console of
such a GCM, `doit app_launch` runs on that GCM's files (#636). Take all three away, so that
the consoles of the GCM you start have none either:

```bash
env -u GCM_DATA_DIR -u GCM_GLADE_DIR -u GCM_SCRIPTS_DIR doit app_launch
```

`doit app_sandbox`, below, drops them itself. The tabs of a GCM newer than 2.3.0 hold them
only if it was started with them.

To try GCM without touching your own `~/.config/gcm`, run it against a throwaway
configuration instead:

```bash
doit app_sandbox                          # a folder of 30 hosts and one of 3
doit app_sandbox --fresh --many 5 --few 2 # rebuild it, with other counts
doit app_sandbox --local 3                # a "Local hosts" folder of 3 local shells
doit app_sandbox --scale 2                # GDK_DPI_SCALE=2
doit app_sandbox --wait                   # GCM in the foreground, its output on the terminal
doit app_sandbox --trace=drag,menu --wayland-debug   # GCM_TRACE and WAYLAND_DEBUG=client, in its log
doit app_sandbox --xvfb                   # GCM on an Xvfb of its own, in the foreground (implies --wait)
```

Its HOME is `tmp/sandbox_cache` in the checkout, so each worktree has one and `doit pr_merge`
removes it with the worktree. It is written once and kept; `--fresh` rebuilds it. A fresh
sandbox opens with a `local` tab. The remote hosts have `<name>.invalid` addresses and the
ssh agent is dropped from GCM's environment, so none reaches a machine; they only fill menus.
The `--local` hosts have no address and each opens a shell. Update checks are off in it (turn
them on in Preferences to try one). Its windows are titled `GCM sandbox`, and it runs beside
your own GCM (`NON_UNIQUE`); check which you are quitting. A check of titles starts from a
changed Dynamic title.

By default GCM runs detached: the task prints its PID and a log, and returns, so other doit
tasks work meanwhile. The log is `tmp/sandbox_cache/logs/gcm-<time>.log`, with a Python stack
on a crash (`PYTHONFAULTHANDLER=1`); a sandbox kept without `--fresh` keeps its old logs, and
`doit pr_merge` removes them with the worktree, so copy what you need first. `--wait` keeps
GCM in the foreground and gives the task its exit status, but then the checkout's other doit
tasks fail with `DatabaseException` until GCM quits. Quit GCM and unmount anything mounted in
the sandbox (Mounted tab, or `fusermount -u`) before `doit pr_merge`: `git worktree remove`
deletes through a mount, and `--fresh` refuses while one is there.

`--xvfb` is for a machine with no screen, or a check for tracebacks (#509). The task starts an
Xvfb that only this run uses, prints `DISPLAY=:N (Xvfb PID p)`, and runs GCM on it in the
foreground with `DISPLAY` set, `GDK_BACKEND=x11`, and `WAYLAND_DISPLAY` and your
`GDK_DPI_SCALE` removed (`--scale` still applies), so no window reaches your desktop. It implies
`--wait`, so the checkout's other doit tasks fail while it runs, and the task's status is GCM's.
GCM and the Xvfb are both stopped however the task ends: GCM quits, Ctrl+C, `kill` of the
task, or `timeout`. A `kill -9` of doit's own process runs no handler, and the Xvfb ends with
doit all the same, and GCM, its display gone, with it (#628). It needs the `xvfb` package.

```bash
timeout 12 uv run doit app_sandbox --xvfb --fresh
```

Agents: say before starting one on a real display, as it opens over the developer's work and
takes the focus, and batch what you check.

For a probe outside the test suite, on an Xvfb of its own, a fresh Ubuntu, an sshd, TigerVNC,
headless sway or WSLg, see [Probing GCM Outside the Test Suite](PROBING.md).

### Listing WSLg's windows

Under WSL, `doit wslg_list` lists the windows of WSLg's own `msrdc.exe` through
`powershell.exe`: title, place, size, visible or hidden, DPI and class (#510). It is for the
grey rectangle a failed tab drag can leave on the Windows desktop (#401). The process is
matched by its whole path, `C:\Program Files\WSL\msrdc.exe`, since a Remote Desktop client
is `msrdc.exe` too. Anywhere but WSL it prints `Not WSL` and exits non-zero. Run on WSL
with GCM open (#510), it listed GCM's window, as #401's lister did, and left out the Windows
App's `msrdc.exe`, a Remote Desktop client.

### Taking the README's screenshot

`doit docs_screenshot` writes `docs/images/screenshot.png`, the picture the README shows, from the
checkout (#546). It runs GCM on an Xvfb of its own, under a scratch HOME in English, with a
seeded tree of hosts and four tabs, so nothing reaches your desktop or your `~/.config/gcm`.
The console of each tab shows the checkout's `git log` and `git status -sb`, so commit first.
The file is replaced only after a run that exited 0 within 60 s, printed no traceback and
wrote a 1180x700 PNG; after any other run it is as it was. `--out <file>` writes the PNG
elsewhere, which is how to try the command without replacing the README's shot. The Xvfb is
stopped however the run ends in Python: a failure, Ctrl+C or the deadline. Unlike
`doit app_sandbox --xvfb` (#527), it has no handler for a SIGTERM sent to doit alone, and the
Xvfb then ends with doit (#628). `tools/screenshot.py` holds the code, and
[Probing GCM Outside the Test Suite](PROBING.md) what the shot is made of and how a run
compared with the committed one.

### Logging

Logs are emitted via Python's `logging` module. Adjust verbosity by setting `GCM_LOG_LEVEL` before running:

```bash
GCM_LOG_LEVEL=DEBUG uv run python -m gnome_connection_manager
```

#### Tracing a drag or a menu

`GCM_TRACE` switches on trace lines for the areas it names, `drag`, `menu`, `keys`, `actions`,
`links`, `config`, `notifications`, or `all` (`GCM_TRACE=drag,menu`). It is apart from `GCM_LOG_LEVEL`: that never turns a trace on, and
a trace never changes it. With it unset nothing is written and nothing is installed. A name
that is no area is warned of once. The areas are switched on when the application activates,
before the main window reads `gcm.conf`, so the `config` area's reads and refusals are traced;
the `environment` line and the signals follow once the window is shown.

```bash
GCM_TRACE=drag uv run python -m gnome_connection_manager 2> gcm-trace.log
doit app_sandbox --trace=drag,menu --wayland-debug   # one log: tmp/sandbox_cache/logs/gcm-<time>.log
```

Each line starts with the stamp `WAYLAND_DEBUG` uses, `[%7u.%03u]`: the realtime clock in
microseconds modulo 2**32, so it wraps every 71.6 minutes. With `--wayland-debug` (or
`WAYLAND_DEBUG=client`) the protocol's lines and GCM's fall in the order they were written, in
one stream. A trace starts with one `environment` line: GTK's version, the display, the
scale, the theme, the font asked for and the family found, `GDK_BACKEND`, `GDK_SCALE`,
`GDK_DPI_SCALE`, `WAYLAND_DEBUG`, the configuration directory and the checkout's commit.

- **A mark.** Write a label on the first line of `trace-mark` beside `gcm.conf`, then
  `kill -USR1 <pid>` (the sandbox prints the PID): a `=== MARK <label> ===` line, then every
  notebook's tabs. Tabs whose label is not in their notebook are listed unless a drag is on.
- **The Python stack.** `kill -USR2 <pid>` prints every thread's stack to stderr and GCM goes
  on. It is written by `faulthandler` in C, so it answers a hung main loop, which
  `py-spy dump --pid` does not on a machine at Yama `ptrace_scope` 1.
- **A crash under WSL** leaves a core in `%LOCALAPPDATA%\Temp\wsl-crashes\`. Read the Python
  stack with `uvx --from py-spy py-spy dump --core <file>`, and the native one with gdb.

A line holds a notebook's number and place, a tab's name as its host is named, a button
number, counts and pixel figures, a drag result's name, and the facts above. It never holds a
menu item's label, a key, a console's text or title, a search or a setting's value. A call
site passes `trace.note` a lambda, which is not called while the area is off and whose
failure is caught, so a trace changes no handler's result.

The areas of #513, and what each never holds:

- **`keys`**: the route of a key at the window (a remote desktop, a console given it first,
  left to the accelerators), the console's name, and the action or `[shortcuts]` command a
  key runs. A key that is nobody's, which is ordinary typing, writes no line. Never a key
  given to a console, a prefix key, the key after one, a `[keys]` sequence or what it sends,
  or a snippet's text.
- **`actions`**: each application action activated or changed, by name, and the way a quit
  came (`request_quit` or `delete-event`) with whether it asked. Never a parameter or state.
- **`links`**: each link matcher added (kind, tag, console, caller), the search regex set and
  cleared, and a Ctrl+click's tag and handler. Never the search, a URL or console text.
- **`config`**: a host section gcm.conf refused (its name, the error's class, its number of
  options), and what a save wrote and carried. Never a value or an error's message.
- **`notifications`**: each attention (bell, quiet, ended) and which notification services
  own their name on the session bus, or `bus not reached`. Never the notification's text.

### Code Quality

```bash
# Format code
doit code_format
# or: uv run ruff format src/

# Lint code
doit code_lint
# or: uv run ruff check src/

# Type check
doit code_type_check
# or: uv run mypy src/

# Run all checks
doit code_check
```

### Testing

```bash
# Run tests
doit code_test
# or: uv run pytest

# Run with coverage
doit code_coverage
```

A dev dependency that brings a pytest plugin needs a `-p` for it in `addopts` in
`pyproject.toml`, which loads only the plugins it names: the virtualenv sees the system's
packages too, and a plugin of theirs, libtmux's, stopped pytest before it collected a test
(#671). A test that starts a pytest in a folder of its own, which reads no `pyproject.toml`,
passes it `plugin_options()` from `tests/child_pytest.py`.

Some tests drive real GTK/VTE and open real windows. If `Xvfb` is installed the suite
runs them on a private display of its own, so nothing maps on your desktop or steals
keyboard and pointer focus mid-run:

```bash
sudo apt install xvfb
```

Without it the tests that need a display skip, and the rest of the suite runs. When no Xvfb
starts, the run clears `DISPLAY` and `WAYLAND_DISPLAY`, sets `GDK_BACKEND=x11` and says once
on stderr why, whether Xvfb is not installed or is installed and did not start, so none of
those tests' windows reaches your real display (#603). `doit code_test` shows pytest's
output only when the run fails, so a passing run there shows neither that line nor the
skips: `uv run pytest -rs` shows both. CI installs `xvfb` and fails on a skip, so an image
without it fails there. To run those tests on your own display instead -- which is what
you want when measuring against the compositor GCM actually ships on -- set:

```bash
GCM_TEST_REAL_DISPLAY=1 doit code_test
```

The suite's Xvfb ends with the pytest that started it, one ended by `kill -9` included
(#628), so a killed run leaves no server running and no display number taken. It is started
through `setpriv --pdeathsig=TERM`, from util-linux, which Ubuntu installs by default; where
there is none, it starts as it did, and a killed run leaves it. Under `-n` the workers end a
few seconds after a killed controller, and their own displays with them.

Note that WSLg sets both `DISPLAY` and `WAYLAND_DISPLAY`. It sets no scale, but a launcher
that scales GCM for a high-DPI screen, as
[Running GCM on Windows with WSL](WSL-SETUP.md#setting-the-scale-on-a-high-dpi-screen)
describes, may export `GDK_SCALE` or `GDK_DPI_SCALE`, and a shell in one of GCM's tabs
inherits them. The private display replaces `DISPLAY` and drops the rest: GTK prefers
Wayland whenever `WAYLAND_DISPLAY` is set, and on X11 `GDK_SCALE` is applied, in whole
numbers, so 2 or 2.25 would report a 960x540 workarea for a 1920x1080 screen. Dropping
`WAYLAND_DISPLAY` is not enough to keep GTK off Wayland. Measured with GTK 3.24.52 on
Ubuntu 26.04 (#603): with `DISPLAY`, `WAYLAND_DISPLAY` and `GDK_BACKEND` all unset, GDK 3
still connected to `wayland-0` in `XDG_RUNTIME_DIR`, and with `GDK_BACKEND=x11` it did not.
So the run pins `GDK_BACKEND=x11` as well, with an Xvfb and without one, and
`tests/test_conftest.py` fails a hook that does not.

#### What the full suite needs

CI installs these, beside the GTK packages and Xvfb above, and so runs every test (the
`SYSTEM_PACKAGES` in `.github/workflows/ci.yml`):

```bash
sudo apt install gettext libxtst6 \
    gir1.2-gtk-vnc-2.0 tigervnc-standalone-server tigervnc-tools x11-xserver-utils \
    sshfs openssh-server
```

- `libxtst6` gives the tests that move the pointer and type their `libXtst.so.6`.
- `gettext`'s `msgfmt` is what a translation test checks the fallback compiler against.
  Without it, that test is skipped.
- `tests/test_vnc.py` needs gtk-vnc's GObject bindings, TigerVNC's server and tools, and
  `xsetroot` from `x11-xserver-utils`, and is skipped without them.
- The mounts in `tests/test_host_files.py` need `sshfs`, FUSE, and an `sshd` with its
  `sftp-server`, and are skipped without them. The tests run an `sshd` of their own, as
  you, on 127.0.0.1, and look for it on `PATH`, then in `/usr/sbin` and `/sbin`.

The weekly mutation run (`.github/workflows/mutation.yml`) installs the same, bar the VNC
packages: `gir1.2-gtk-vnc-2.0`, `tigervnc-standalone-server`, `tigervnc-tools` and
`x11-xserver-utils` are for `tests/test_vnc.py` alone, which is not among the tests mutmut
runs. It installs `sshfs` and `openssh-server`, but the tests of
`tests/test_host_files.py` that mount a host through a real `sshd` still skip there, as
mutmut's process has no real `gi` (#326). So those packages remove a missing package as
the reason for a skip, and no more. `tests/test_ci_diagnostics.py` holds that list to
`SYSTEM_PACKAGES` and names each package left out with its reason, so a package added to
CI's list fails it until the weekly run installs it or the test names it (#624).

To run the mounts without installing an ssh server, unpack its packages and put them on
`PATH`. The tests find `sftp-server` beside the `sshd` they run:

```bash
mkdir -p ~/tmp/sshd && cd ~/tmp/sshd
apt-get download openssh-server openssh-sftp-server
for deb in *.deb; do dpkg -x "$deb" root; done
cd -
PATH="$HOME/tmp/sshd/root/usr/sbin:$PATH" doit code_test
```

#### A scenario: a script that runs the real GTK

`tests/conftest.py` stubs all of `gi`, so a test that wants the real GTK, a dialog drawn or a
key typed into a console, starts a Python of its own on a script and reads what the script
wrote. The script is a string in the test file, or a file under `tests/helpers/`. It holds:

- **A HOME of its own**, set before it imports `app`, which reads it as it is imported: a
  `tempfile.mkdtemp()`, or the test's `tmp_path`. The scenario's configuration is then not
  the developer's.
- **The pins**: `gi.require_version` for Gtk and Vte, and for Gdk before any import of it. A
  script that imports Gdk with only Gtk pinned gets GTK 4's Gdk where its typelib is installed
  (#604), and `tests/test_gdk_pin.py` holds every script to the pin.
- **The update check off**, `app.conf.CHECK_UPDATES = False`, after it imports `app` and before
  it builds a window: with it on, a scenario longer than 2 s asked GitHub for the tags
  (#316). `test_no_scenario_runs_the_check` in `tests/test_updates.py` fails on a script that
  leaves it on.
- **`OK` at its end**, printed once it got through everything: the word `run_script` looks for.

`run_script` in `tests/scenario.py` starts the script from the repository's folder with the
arguments after it, and judges how it ended:

```python
result = run_script(_SCRIPT, scenario, env=environment, timeout=90)
assert glib_complaints(result.stderr) == []
```

The test fails unless the script ends within `timeout` seconds (120 where none is given) with
exit status 0, prints `OK` at the start of a line of its standard output, and prints no
traceback to its standard error. The last is the one that finds bugs: PyGObject prints what a
signal handler raises and carries on, so a scenario exits 0 having printed `OK` while GCM's
code raised (#622). A failure says what was wrong, says in plain words when the time ran out,
and shows the exit status and the end of each output. What comes back is the
`CompletedProcess`, for a test that looks further, as `glib_complaints` does at the criticals
GLib reported.

- `raises="KeyError"` is for a scenario that means to raise, and names the exception: the test
  fails too where that one never came, or another came beside it.
- `word=` is what the script prints at its end where that is not `OK`, and `word=None` where
  the test reads the output itself, as the JSON a script printed last.
- `status=` is the exit status the script is to end with where that is not 0:
  `-signal.SIGKILL` for one that ends itself by SIGKILL.

A scenario that types real keys or moves a real pointer runs on a display of its own: on the
suite's, other workers' windows take them (AGENTS.md, on XTest). `with own_display() as
environment:` starts an Xvfb for the length of the block, and gives the environment to pass as
`env=`: this process's with that display and `GDK_BACKEND=x11`, and without `WAYLAND_DISPLAY`,
`GDK_SCALE`, `GDK_DPI_SCALE` and `XDG_CONFIG_HOME`. A server that does not come up fails the
test, as the developer's display is no fallback (#603). A test that talks to its script while
it runs uses `with running_script(...) as running:` instead: `running.written()` is what the
script has written so far to standard output and to standard error, where the script prints
what it wants seen with `flush=True`, and `running.finish()` takes the checks of `run_script`.
A block left without having called it runs `finish()` with its defaults, so that the checks
cannot be left out.

Each script gets a folder of its own as its `TMPDIR`, and the helper removes it once the script
and everything it left running have ended, however they ended: the scenarios make their HOME
with `tempfile.mkdtemp()`, and nothing removed it (#631). The folder is made by
`tempfile.mkdtemp()` too, so that its path is short: a socket's path holds 108 bytes, and
pytest's `tmp_path` is too long for one. One with a mount in it is left, as emptying it would
delete what the mount shows, and a `TMPDIR` that a test names in `env` is kept.

pytest keeps every test's `tmp_path` for its last three runs, and removes the older ones itself.
Its setting `tmp_path_retention_policy = "failed"` keeps a failed test's alone, and is left out
on purpose: measured on 9.1.1, a path is then used again by a later test of the same process,
and `test_imported_by_a_test_a_broken_copy_raises`, the template's, fails on it.

`tests/test_status_bar.py` is a short example, and `tests/test_scenario.py` holds the helper's
own tests, among them `test_every_gtk_script_goes_through_the_helper`, which fails a test file
that starts a script with the real GTK by hand.

#### Writing a test that can fail

- **Read the caller before you test a fallback.** f36024f added a test that a terminal
  with no host logs to `session/`, while in that commit's `addTab` the log started before
  the host was set. So the fallback was every terminal's path, and every text log went to
  `logs/session/` (#111). The suite stayed green, as the other logging test set the host
  itself, and a revert check would not have caught it: the test ran real code, and only
  its scenario was wrong. Confirm in the caller that a fallback is the rare path, and test
  the caller's order too, as `test_addtab_sets_the_host_before_it_starts_logging` does
  since f12ab87.
- **A comment that says what a caller does needs a test.** The same commit wrote
  "terminal.host is set in addTab before any branching" in `set_terminal_logger`. It was
  false until f12ab87 made it true, and nothing checked it. A precondition worth a comment
  is one nothing else enforces: check it against the caller, and assert it in a test.
- **Restore a mutated file through git, or in a `finally`**, and compare it with the
  baseline afterwards. A restore typed back by hand once left a mutant applied, after the
  run was killed out of memory.
- **Check that a run selected the test.** `-k` matches part of a test's name, its
  parametrize id included: `-k xdg_open` selected `test_a_web_host_needs_only_xdg_open`,
  not `test_the_registry_against_real_gtk[xdg-open-reaches-the-browser]`, whose id is
  spelt with hyphens. Two mutants "survived" such a run, which never ran the scenario
  (#232). Select a test by its node id, and read which test ran, with `-v` or a
  `--collect-only -q` first: both selections here ran one test.

### Building

```bash
# Build wheel and sdist
doit package_build
# or: uv build

# Install locally for testing
doit install_project
# or: uv pip install -e .
```

## Code Style

This project uses:
- **ruff** for linting and formatting (replaces flake8, isort, black)
- **mypy** for type checking
- **pytest** for testing

Configuration is in `pyproject.toml`.

### GTK-specific Style Notes

- GTK uses camelCase for signals and methods: `on_button_clicked`
- Keep camelCase for GTK callbacks (linter configured to allow this)
- Use snake_case for Python functions
- Type hints are encouraged but optional during migration

### Messages and translations

Write a message in English: the text in `_("...")` and in the glade file is the msgid, and a
locale with no catalog shows it ([ADR-0003](decisions/0003-the-msgids-are-english-and-spanish-is-a-catalog.md)).
A new message, or one reworded, needs its entry in every `lang/*.po`, and `doit code_test` fails
until each has it. `doit lang_compile` compiles them.

## Project Configuration

All configuration lives in `pyproject.toml`:
- Project metadata
- Dependencies
- Tool configurations (ruff, mypy, pytest)
- Entry points

## Migration Status

This project is in the process of modernization:
- ✅ Modern Python project structure (src/ layout)
   - ✅ uv for dependency management
   - ✅ Development tools configured (ruff, mypy, pytest)
   - 🔄 Gradual type hint addition
   - 📋 GTK4 migration (future)
   - ✅ GtkApplication framework (single-instance app + GActions)

## Useful Commands

```bash
# Quick reference
doit list         # List all tasks
doit app_launch       # Run the app
doit code_check        # Run all quality checks
doit code_coverage     # Test with coverage report
doit code_cleanup      # Remove build and cache artifacts
doit lang_compile    # Compile .po files
```

## Contributing

1. Run `doit code_check` before committing
2. Add type hints to new code
3. Write tests for new features
4. Update documentation
5. Follow existing GTK patterns

### On GitHub

- **An investigation gets an issue of its own**, with its results posted there. A tool
  worth keeping reaches main through an issue and a PR of its own, with tests, never on a
  branch meant never to be merged: a comment on #283 cites a log on such a branch, and the
  branch is gone.
- **Prove a merged PR's checks passed with `gh pr checks`**, which shows the latest run of
  each. `gh pr view --json statusCheckRollup` keeps the `require-label` run that failed
  before the label beside the one that passed: on PR #570 it held `FAILURE` and `SUCCESS`.
  For a commit with no PR, take the latest run of each name from
  `gh api repos/{owner}/{repo}/commits/<sha>/check-runs`.
- **`gh issue view N --comments` prints the comments alone**, without the issue's body,
  and nothing at all, with exit 0, for an issue that has none. That was measured with gh
  2.95.0 where its output is not a terminal, as in an agent's shell. Read an issue with
  `gh issue view N --json title,body,comments`.
- **An agent cannot file an issue in a repository outside `endavis/*`**, so it prefills
  that repository's issue form through a link, for the developer to open.
  `tools/hooks/ai/block-dangerous-commands.py` refuses `gh issue create`, and on
  2026-11-04 `gh issue create`, with the token `gh` has here, failed there with
  `Resource not accessible by personal access token (createIssue)`, filing what became
  microsoft/wslg#1527. Build the link as
  `/issues/new?template=<form>.yml&title=…&<field-id>=…`, with the field ids from the
  form's YAML, and check it with `curl -s -o /dev/null -w '%{http_code}' '<link>'` before
  handing it over. Without a login, GitHub answered a link of 6,000 characters with 302,
  and links of 7,000 and 8,000 characters with 500 (2026-11-11). A 302 shows only that
  GitHub took the link's length, not that its field ids are right. Put long code in a
  comment on a GCM issue, and link to it from the form.
- **Every job sets `timeout-minutes`.** A job with none runs as long as GitHub lets it, six
  hours by GitHub's documentation. The suite runs real GTK programs, and #118 was a hang.
  `tests/test_ci_diagnostics.py` reads every workflow file and fails a job with no limit,
  one over 60, one that is not a whole number, and a step whose limit is not under its
  job's: the job's clock starts first, so a step's limit at or over it never fires. A job
  that calls a reusable workflow with `uses:` takes none. Set a new job's limit well above
  its slowest run, which `doit ci_timings` or
  `gh api repos/{owner}/{repo}/actions/runs/<run>/jobs` gives, and put that time in the
  commit message, not in the workflow, where it goes stale (#640). GCM's limits are in its
  workflow files: the numbers in `docs/development/ci-cd-testing.md` are the template's.

## Resources

- [GTK Documentation](https://docs.gtk.org/gtk3/)
- [PyGObject Guide](https://pygobject.readthedocs.io/)
- [uv Documentation](https://docs.astral.sh/uv/)
- [Ruff Documentation](https://docs.astral.sh/ruff/)

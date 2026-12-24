---
title: "Packaging, the Installer and Releases"
description: "Why the .deb and the .rpm declare what they do and run no script, how install.sh installs and updates GCM, what a release is, and how its packages are tested, with what was measured of each"
audience:
  - contributors
tags:
  - gcm
  - gcm-dev
  - design
---

# Packaging, the Installer and Releases

Design notes for how GCM reaches a machine: the `.deb` and the `.rpm` the `Makefile` builds,
which `tools/packages.py` reads, the one-line installer `install.sh`, and a release, and for
which files each way of starting it runs on. They say why each choice was made, what was
measured and with which versions, and what was rejected. How to cut a release is
`.github/CONTRIBUTING.md` (Release Process). These notes were moved here from `AGENTS.md`
(#430).

## The packages run no script

No package runs a script (#273). The `.deb`'s `postinst` ran `xdg-desktop-menu`, which
needs xdg-utils, only suggested, and a menu folder to write to. Measured in Ubuntu
24.04: without xdg-utils it exited 127, and without `/usr/share/desktop-directories` 3,
each leaving the package half-configured, and where `/usr/local/share/applications`
existed it put a copy of the entry there that no package owns. The entry needs none:
dpkg's desktop-file-utils trigger, and Fedora's file trigger, update the desktop
database for `/usr/share/applications`. `tests/test_packages.py` fails on a script in
either recipe.

## The rpm's names

The `rpm` recipe names the `.deb`'s packages by Fedora's names, and each release installs
them on Fedora 44 and 45: `python3-gobject` holds the cairo integration, `freerdp` installs
FreeRDP 3 as `xfreerdp`, `fuse-sshfs` is sshfs, `gvfs` holds the sftp backend, and
`openssh-clients` is the ssh client (#626). fpm has no option for an rpm's weak
dependencies, so they are `--rpm-tag 'Recommends: …'` and `'Suggests: …'`, which rpm
4.18.2 reads back, measured.

The `.rpm` requires `gobject-introspection` for one file, `cairo-1.0.typelib`, which GTK's
own typelib needs (#563). Debian's `gir1.2-gtk-3.0` brings its counterpart in, and Fedora's
packages do not: installed on Fedora 44 without it, GCM exited with status 1, saying
`Typelib file for namespace 'cairo', version '1.0' not found`. On Fedora 45 it started, as
something else the install brought in had it. Neither package names a VNC viewer, which
GCM runs only where gtk-vnc, which both install, is missing (#302, #273). A package
added to a recipe goes in the README's tables, under both names, and
`tests/test_packages.py` fails until it is.

## What the packages declare

`tools/packages.py` gives what the `.deb` and the `.rpm` declare, read from the Makefile's
`deb` and `rpm` recipes, the one list of what GCM needs and can use (#273). Given the
two built packages, it holds what fpm wrote into them to the recipes, as CI's `package`
job does, and `--names deb` lists every package the `.deb` names, which that job asks
apt for. `tests/test_packages.py` holds the README's tables and `tests/test_install.py`'s
lists to the same reading. What the packages hold, besides what they declare, is checked
by the same command: see the next section.

Both recipes require the Python that `pyproject.toml`'s `requires-python` names, in one
form: the quoted word `-d 'python3 >= 3.12'`, with 3.12 as today's floor (#564). They
declared `python3` with no version, which Ubuntu 22.04's Python 3.10 satisfies. apt refuses
a `.deb` that needs a newer `python3` than the one installed, and says why: `apt-get -s install`
of a `.deb` needing 3.99 exited 100 and printed
`Depends: python3 (>= 3.99) but 3.12.3-0ubuntu2.1 is to be installed`.
`tests/test_packages.py` holds both recipes to `requires-python` in
`test_the_packages_require_the_python_pyproject_requires`, so a raise of the floor that
misses the Makefile fails there, and its message names the line to write.

`install.sh` splits a recipe at every space, quoted or not, and takes the word after each
option without its quotes, so from `'python3 >= 3.12'` it takes `python3` and asks apt for
the package alone. The Python's version is checked from the `pyproject.toml` of the version
it installs, as the section on the installer says. A version inside an alternative,
`'a >= 1|b'`, would lose the alternatives after it, so
`test_every_package_is_one_word_install_sh_can_read` allows a version on a package alone.
`tools/packages.py` takes the same word where it wants a name: `unversioned` gives it, and
`names` gives apt `python3`, not `>=` and `3.12`.

A built `.deb` is read back in dpkg's form. Measured with dpkg 1.22.6, `dpkg-deb -f` gives
a relation in one form whatever spacing the control file had: a `Depends` written
`python3 (>=3.12),python3-gi,  a|b` comes back as `python3 (>= 3.12), python3-gi, a | b`.
`as_written` turns that into the recipe's word, `python3 >= 3.12`, as it turns `a | b` into
`a|b`. It converts only `>=`, the one operator the recipes' words allow, so a `.deb` holding
`python3 (>> 3.12)` matches no word and is reported. The other direction, converting the
recipe's word into dpkg's form to compare, was rejected. Its reason was to fail a `.deb`
holding the bare `python3 >= 3.12`, and dpkg already does. With it in the control file,
`dpkg-deb --build` exits 2, saying the `Depends` field has a syntax error after the
reference to package `python3`. Built with `--nocheck`, `dpkg-deb -f` exits 2 with the same
error, and `apt-get -s install` exits 100. So that direction is no stricter, and it needs a
second conversion running the other way. `_run` runs with `check=True`, so CI's check fails
on such a `.deb` as well, and its log names the exit status and not dpkg-deb's message,
since `_run` captures stderr.

fpm 1.18.0 takes `-d 'python3 >= 3.12'` for both packages. The `.deb`'s reads back through
`dpkg-deb -f` as `python3 (>= 3.12)`, and the `.rpm`'s through `rpm -qp --requires` as
`python3 >= 3.12`. That was measured by CI's `package` job, which holds each package to that
form and passed on PR #565.

## What the packages hold

`tools/packages.py` also holds each built package to the files the tree says it must contain
(#626). A package was held only to what it declares, so #545 passed CI: both left out
`data/ui/icon.png`, and GCM drew its logo and window icon as a 16x16 stand-in. It is the one
command that checks what they declare, `python3 tools/packages.py <the .deb> <the .rpm>`: it
prints every problem of either package, each line naming `deb` or `rpm`, and exits 1 on any.
It needs a git checkout, and runs git in the Makefile's folder, so it works from any
working directory. CI's package job runs it on the two it builds.

What a package must hold is computed from `git ls-files -s -z`, and not from a second list by
hand, so a file added to the tree is asked for at once. Every file git tracks under `data/`
goes to `/usr/share/gnome-connection-manager`, where `BASE_PATH` and `LANG_DIR` in
`src/gnome_connection_manager/app.py` look for them. Every module under
`src/gnome_connection_manager/` goes to `/usr/share/gnome-connection-manager/python`, a folder
of GCM's own: see the next section. Each locale source in `lang/`, `de_DE.po` for German, has its compiled
catalog, `lang/de/LC_MESSAGES/gcm-lang.mo` under the data folder, named by the part before the
first `_` as the Makefile's `translate` cuts it. Each command of `pyproject.toml`, in
`project.scripts` and `project.gui-scripts`, is in `/usr/bin`, and the desktop entry is in
`/usr/share/applications` with the icon its `Icon=` names in `/usr/share/pixmaps`.

A file asked for must be a regular file: a link or a folder in its place is reported. A script
must be executable by every user, which is all three execute bits, since a package is installed
for everyone and a script at 0744 is the owner's alone. Only what git has executable under
`data/`, and the commands, are asked for it: git has `src/gnome_connection_manager/app.py`
executable too, which nothing needs from an installed module. The package is held to git's
mode, so a `chmod -x` in the `install` recipe, or a copy that loses the bit, is reported. A
removed `chmod +x` line is not, as `cp` gives the copy the source's mode: both packages built
without the line for `data/scripts/ssh.expect` passed the check, measured.

Anything else under the packages' folders is reported unless the tree explains it, and four
kinds of file are explained. `ALSO_HELD` names three, each with its reason, and each pattern
must match the whole path, since a `.po~` begins with one that matches and a prefix match
would let it through. They are the `.po` sources, which the Makefile's `cp -r lang` copies
with the folder; pip's `gnome_connection_manager-<version>.dist-info/`, its record of what it
installed; and, in the `.deb` alone, `changelog.gz`, which fpm adds though the recipe names
none. The fourth is the `.pyc` pip compiles as it installs,
`__pycache__/<module>.cpython-312.pyc`: the packages ship them, as the recipes do not exclude
them, and `explained` takes one only where the module beside it is asked for. So a
`__pycache__` in the data folder, a `.pyc` whose module is gone, another package's files in
GCM's `python` folder and a file in `/usr/local` are each reported, and so is the
`.deb`'s `changelog.gz` in the `.rpm`.

A file the packages leave out on purpose goes in `LEFT_OUT`, with its reason. Its path is then
not asked for, so a package that holds it anyway is reported. It is empty, as no tracked file
under `data/` or `src/gnome_connection_manager/` is left out, and a test holds each entry to a
tracked path. Directories are not judged: a stray file in one is reported by itself, and a
package holds folders the tree knows nothing of. Names, modes and types are read, and not
contents, so a package holding an old or an empty copy of a file passes.

Each list is read as the tool gives it, measured in Ubuntu 24.04 with dpkg 1.22.6, rpm 4.18.2
and Python 3.12. `held_by_deb` runs `dpkg-deb --fsys-tarfile` and reads it with `tarfile`. Its
members are named `./usr/bin/gcm`, the root `.` is one, and `TarInfo.mode` has no type bits, so
it adds `S_IFREG`, `S_IFDIR` or `S_IFLNK` from the member's type: without them a link or a
folder in a file's place could not be told from it. `held_by_rpm` runs
`rpm -qp --qf '[%{FILEMODES} %{FILENAMES}\n]'`, which prints `33277 /usr/bin/gcm`: an integer
that has the type bits, a space and the path, so only the first space splits it, as a name may
hold one. The `.rpm` lists files only, and the `.deb` its folders too.

The decisions are pure functions of what they are given. `tests/test_packages.py` gives
`wanted_files` and `content_problems` made-up lists, and `held_by_deb` and `held_by_rpm` what
dpkg-deb and rpm print, written out, as neither can be counted on where the suite runs. Only
the tests of the real tree run git.

It was shown to fail on the real packages, built with `make deb rpm` from copies of the tree
in Ubuntu 24.04 with fpm 1.18.0. Unchanged, it passes both and prints `Both packages declare
what the Makefile says, and hold what the tree says.` With `cp data/ui/icon.png $(DATADIR)/ui/`
taken out of the `install` recipe, it exits 1 and prints, for each package,
`/usr/share/gnome-connection-manager/ui/icon.png: missing, and data/ui/icon.png asks for it`.
With the `chmod +x` of `data/scripts/ssh.expect` made `chmod -x`, it names that script for
both, with `mode 0664 is not executable by all`. With a `__pycache__/x.cpython-312.pyc` staged
under the data folder's `scripts/` and a file under `usr/local/bin/`, it reports those two for
each package and nothing else.

## Where the packages put the modules

In `/usr/share/gnome-connection-manager/python`, a folder of GCM's own, in both packages (#563).
They were in `/usr/lib/python3/dist-packages`, where Debian's pip puts them, in the `.rpm` too, as
both recipes run one `install`. Fedora's Python does not look there, so the `.rpm` never started:
measured on Fedora 44 and 45, `gnome-connection-manager` ended with `ModuleNotFoundError: No module
named 'gnome_connection_manager'`.

Fedora's own folder has the version of Python in its name, so a package built for one release would
not start on the next. A folder of GCM's own works on every release. A layout for each package was
rejected: with one, there is one `install` recipe, and one list of files to check.

`pip3 install --target` fills the folder. The commands pip writes would not find it, so each
command of `pyproject.toml` in `/usr/bin` is a copy of `tools/packaged_command.py` instead, which puts
the folder first on the path. The relay and the update check need nothing for it:
`childpython.module_command` gives them the folder the running GCM came from. Measured with OSC 52
on, the installed GCM's console ran under the relay, with bash as its child.

The `.pyc` files in the packages are of the Python they were built with, 3.12, and of no use to
another. On Fedora 45, whose Python is 3.15, GCM's window still showed 0.4 s after it was started.

## The installer

`install.sh` is the one-line installer (#294), served from `main` and piped to bash. It
clones the repository bare into `~/.local/share/gnome-connection-manager/repo`, adds
each version as a worktree under `versions/`, and moves the link `current` to the one
in use. An update never changes a version's files, since a running GCM reads its glade
file for every dialog and runs `data/scripts/ssh.expect` for each tab. The launcher it
writes, `~/.local/bin/gnome-connection-manager`, resolves `current` once and holds a
shared `flock` on that version while GCM runs, and drops the `GCM_*_DIR` variables, as
it has since v2.1.0. It is the one place that knows its files are the version's own, so
the GCM it starts never takes another's. Since #636 only a tab of a GCM up to 2.3.0 gives
them (see Which files a GCM runs on). An update keeps the version it replaces, as `previous`,
and removes an older one only if it can lock it exclusively. Measured: `flock(1)`
creates a file at a path that does not exist, so it is given only folders found; and
git exits 128 in a folder that is gone, `Unable to read current working directory`, so
the script works from `/`, as it may remove the one it was run from. The packages come
from the version's own `Makefile`, the `deb` recipe's `-d` and `--deb-recommends`, and
git. Its `--deb-suggests` are GCM's optional programs (#302), which `want_optional`
offers, asking once for all those missing. It asks on `/dev/tty`, since piped, the
script's input is the script, and with no terminal it asks nothing and installs none.
On a yes they are installed in an `apt-get install` of their own, after what GCM needs,
so that apt failing on one leaves GCM installed. Everything runs from a `main` called
on the last line, in braces: a download cut short just after `main` would run it
without its arguments. GLib's `get_executable` reads a quoted Exec up to the first
space, quote included, measured, so the desktop entry quotes the launcher's path only
where it must.

A failing `apt-get update` is said and ends nothing (#638). `install_packages` makes the
command the condition of an `if`, prints `apt-get update failed. Going on with the package
lists apt has.` and goes on, and the `apt-get install` after it says whether apt can supply
what GCM needs: where it cannot, that command's failure still ends the run, after apt's own
message. Why an update fails, and when apt exits non-zero for it, are apt's to say, and the
exit status is apt's: apt was not run against a source that fails, so neither the message nor
this note names a cause, and the tests' fake exits 100. The command has no function round it.
Measured with bash 5.3.9 under `set -euo pipefail`: a function called plainly ends the
script at its first failing command, while one called in an `if` condition, before `||` or
after `!` runs with `set -e` off inside it and returns its last command's status, and as the
last operand of `||` it runs with `set -e` on. So a function called in that `if` would run
with `set -e` off, and one that grew a second command would go on past its failure.
`answered_yes`, which both questions use, is called before `&&` or `||`, so `set -e` is off
inside it too: it holds one `read` and the test, whose status is its own.
`confirm_unchecked` and `lock_install` are called plainly, so that a `die`, or a lock's file
that cannot be opened, ends the run.

`--uninstall` takes the lock an install takes, `lock_install`, so that the two never run
together (#638). The lock's file, `install.lock`, is in the folder the uninstall removes,
and `lock_install` no longer makes that folder. Measured with bash 5.3.9, `exec 9>` of a
file in a folder that is not there ended the script, called plainly under `set -e`. So `main`
makes the folder just before it takes the lock, and `uninstall` takes the lock only where
the folder is: with nothing installed it makes nothing, as before, and asks nothing. It takes
the lock before it looks for a running GCM, as an install at work could add a version in
between.

The lock's file goes last, with the folder. Measured with a stand-in for the two orders, not
`install.sh`: one process held the lock and removed a folder holding 40,000 files in each of
`versions` and `repo/objects`, while a second tried the lock as `lock_install` does, again
and again (GNU `rm` 9.7 on tmpfs under Linux 7.0, five runs of each). With one `rm -rf` of
the folder, the second got a lock, on a new file, 202 to 290 times a run, all but one or two
of them while `versions` or `repo` was still there, and `rm` exited 1. With `versions` and
`repo` removed first, it was refused 221 to 320 times a run, never got a lock, and `rm`
exited 0. So `uninstall` removes those two, and `repo.new`, which a clone cut short leaves,
before the folder. That shrinks the window to the last small entries and does not close it,
as a lock inside the folder it guards cannot be closed. Moving the folder aside first was
rejected: a removal cut short would leave a folder that no later uninstall looks for.

Without `flock`, `in_use` calls every version in use. `prune` relies on that, since unable
to tell it keeps them all, and `uninstall` cannot take that answer for a GCM running, or it
could never go on. So `uninstall` decides by `command -v flock` and not through `in_use`.
Without `flock`, `confirm_unchecked` says that the script cannot tell whether GCM, or another
run of `install.sh`, is running, and asks on `/dev/tty` whether to remove GCM now, as
`want_optional` asks its question, with `answered_yes` reading both answers. Only `y` or
`yes` goes on. A no ends the run with nothing removed, and so does a run with no terminal to
ask on, which says why. It asks wherever the folder exists, a clone with no version in it
too, since nothing else shows an install at work. A GCM running still stops an uninstall
wherever `flock` is there. Where `flock` is missing, `prune` and `report` still say that a
GCM is running: what `prune` does there, keeping every version, is the safe course, and
their wording is not changed here.

`check_python` refuses a version that needs a newer Python than the launcher runs (#564).
The launcher's first line names `PYTHON`, which is `/usr/bin/python3`, and `check_python`
asks that same variable for its version, so the Python checked and the Python run cannot
drift apart. `PYTHON` has no override as `GCM_REPO_URL` has: the launcher always runs it, so
checking another would check the wrong one. The floor is the `requires-python = ">=X.Y"` line
of the version's own `pyproject.toml`, which every release has, read by `python_floor` with
`sed`. Not from the recipe's `'python3 >= 3.12'`, which is in no release yet, and not with
`tomllib`, which is new in 3.11 and may be newer than the Python being checked. The Python is
asked its version with `print("%d.%d" % sys.version_info[:2])`, which has no f-string for an
old Python to fail to parse, and an answer that is not `X.Y` refuses the version too. The two
are compared as numbers, major and then minor. Nothing is checked where there is no
`/usr/bin/python3`, as without apt, where `install_packages` has named `python3` among what
GCM needs and the install goes on as it did, nor where the version has no `pyproject.toml` or
no floor in that form.

`main` calls it twice, on lines of their own. The first call is after `add_version` and
before `install_packages`, so that where `python3` is installed and too old the install stops
before apt installs GCM's packages. Two things can still run before it: `need_git`, which
comes before the clone since the floor cannot be read without it, so where git is missing
sudo and apt install it first, and `fetch_repo` and `add_version`, which clone and add the
version's worktree. The second call is after `install_packages`, so that a `python3` apt
installed in that run is checked as well, and the packages apt installed stay, as
`--uninstall` keeps them. Both come before `use_version`, so a refusal changes none of `current`,
`previous`, `channel`, the launcher and the desktop entry. A refused version's worktree stays
under `versions/`, as after a run cut short: the next run that succeeds prunes it, and
`--uninstall` removes it. Reading the floor with `git show` before `add_version` was
rejected. It would leave no worktree when `python3` is too old, but a refused fresh install
still leaves the clone, and the message names `--uninstall`, so it would save a few files at
the cost of a second way to read the floor. Nothing ran on an actual Ubuntu 22.04, as there
was none to run it on: the tests answer for the Python with a fake that says 3.10.

## Testing the installer

`tests/test_install.py` pipes it to bash against a repository of the test's own, with
`sudo`, `apt-get` and `dpkg-query` faked and `awk` as mawk, which a new Ubuntu has.
Each scenario runs in a session of its own, with no terminal: measured, run from a
developer's terminal without that, the script asked its question there. One that
answers it runs on a pty of its own, which `TAKE_TERMINAL` makes its controlling
terminal.

The Python it checks (#564) is a fake in most of the scenarios about it. `Rig.install` takes
`python=`, which replaces the script's one `PYTHON=/usr/bin/python3` line in the text it
pipes, and `fake_python` makes the interpreter: a `#!/bin/sh` script that prints a version
whatever it is asked, or fails. It goes in a folder of the test's own and never in the
home, whose path holds a space on purpose: the launcher's first line names it, and a
shebang cannot hold a space. Where apt is to install it, `FAKE_PYTHON_FROM` and
`FAKE_PYTHON_TO` have the fake `apt-get` copy one into place when it installs `python3`,
matched as a word of its own and not as the start of `python3-gi`, as `FAKE_GIT_TO` does for
git. The upstream holds the real `pyproject.toml`, so every scenario that swaps nothing
checks the real floor against the real `/usr/bin/python3`: each needs it to meet
`requires-python`, and a raise of the floor fails them all where it is older. `Rig.release`
takes `pyproject=` as it takes `makefile=`, and `None` removes the file. A function of the
script is tested through the seam an install uses: `Rig.run_functions` asserts that the text
ends with the line that runs `main`, replaces that line with the calls under test and pipes
the rest to bash, so `set -euo pipefail` holds and nothing is cut out of the script. One
test holds `python_floor`'s `sed` to `tomllib`'s reading of the real `pyproject.toml`.

A machine with no `flock` is a `PATH` of `programs_without(rig.root, "flock")`, a folder of
links to every program in `/usr/bin` and `/bin` but that one (#638). `FAKE_APT_UPDATE_FAIL`,
when it is not empty, has the fake `apt-get` fail an `update` with exit status 100, after
logging it. `Rig.install_on_terminal` takes `ok=False`, as `Rig.install` does, for a run that
is to exit 1 after its question. `NOTING_RM` is a fake `rm` that a test puts in front of the
real one once GCM is installed. Before each removal of `FAKE_RM_FOLDER`, GCM's folder, or of
anything in it, it notes in `FAKE_LOG` whether `install.lock` is held, as `flock` finds it
from a process of its own, and what the folder still holds. It matches that path and not the
name, as the launcher's path ends in the same one, and it asks `flock` only of a lock file
that is there, since `flock` makes one that is not. The test that uses it reads its notes from
the log, which holds the fake `apt-get`'s calls as well, so it does not assert that the log
is empty.

## Which files a GCM runs on

GCM reads its glade file, style sheet and scripts from a `data` folder, which `BASE_PATH` in
`src/gnome_connection_manager/app.py` names: the folder `GCM_DATA_DIR` names, else the
`data` next to `src` in a checkout, else `/usr/share/gnome-connection-manager`, where the
packages put it. That is the one variable GCM reads for them. No code reads `GCM_GLADE_DIR` or
`GCM_SCRIPTS_DIR`: in each tag from v2.0.0 to v2.3.0, `git grep` over `src`, `data`, `tools`,
the `Makefile` and `install.sh` finds each only in the `setdefault` call in
`src/gnome_connection_manager/main.py` that set it, and in lists of what to drop, the
launcher's in `install.sh` from v2.1.0 and `UNSET` in `tools/sandbox.py` in v2.3.0. A
`GCM_DATA_DIR` that names a folder that is not there falls back to the packages' folder, not
to the checkout's `data`, as it always has; that was left as it is.

Until 2.3.0, `main.run` set all three with `setdefault`, to the folders `BASE_PATH` finds
itself (#636). Every program GCM starts inherits its environment, a console above all, so a
shell in a tab held the three, and a GCM started from that shell read `GCM_DATA_DIR`: it
took the first one's glade file, style sheet and scripts for its own, so that with two
versions the code and its data no longer matched. The test suite clears the three for the
same reason (#547), and so does the launcher. Measured in real GCM started through
`main.run`, with a HOME of its own on an Xvfb of its own (Ubuntu 26.04, GTK 3.24.52, VTE
0.84, Python 3.14.4): with none of the three set, its startup console held all three, and
with the three set to an installed 2.3.0's `data`, `data/ui` and `data/scripts`, `BASE_PATH`
was that version's `data`.

So `main.run` sets nothing now, and nothing replaces what it set: `BASE_PATH` finds the same
folder itself, so no value is lost, and paths passed inside the process instead would be
paths nothing reads. Every place that starts a program was read for the three, and none
names them: consoles with and without the relay, the commands before and after a session, a
command host, the update check, sshfs and its askpass, the file manager, the editor and the
browser each give the program GCM's own environment or a copy of it. Dropping the three from
each of those was rejected: it is a line in each place, to take away what nothing reads, and
a place left out would hand them on again. Measured the same way after the change, with none
of the three set the console holds none, and `BASE_PATH` is the checkout's `data`.

A value a user set still works, and still reaches the consoles. GCM changes the environment
of the programs it starts only for what a terminal must have: `TERM`, `COLORTERM`,
`VTE_VERSION`, and `SHELL` where there is none (`pass_shell_on`). A `GCM_DATA_DIR` set in a
profile, to run GCM on other files, reaches a GCM started from a console as it does from any
other terminal, and GCM cannot tell it from the one a GCM up to 2.3.0 gave. Measured, with the
three set to that installed 2.3.0's files, `BASE_PATH` is its `data` and the console holds
the three as given. Removing them once `app.py` has read them was rejected: it loses the
user's value, and it makes importing the module change the environment (#118).

A GCM started from a tab of a GCM up to 2.3.0 therefore behaves by how it is started:

| Started with | Files it uses |
|---|---|
| `install.sh`'s launcher, or the desktop entry that runs it | Its own. The launcher drops the three, as it has since v2.1.0. |
| `doit app_sandbox`, `doit docs_screenshot`, the test suite | Its own. Each drops the three too: `UNSET` in `tools/sandbox.py`, and `tests/conftest.py`. |
| A package's `gnome-connection-manager` or `gcm` | The older GCM's, which is the right folder where that one is the package too. |
| `doit app_launch`, `python -m gnome_connection_manager`, a checkout's `gcm` | The older GCM's, as they were. |

Started from a tab of this GCM or a newer one, or from any other terminal, each uses its own
files, unless the user set `GCM_DATA_DIR`.

The last two rows stay as they were, because the value cannot be told from one a person
set. All three set and agreeing proves nothing: a wrapper may set all three, as `main.py`
named them together. Searching the processes above GCM, in `/proc/<pid>/environ`, was
rejected: those environments can hold a password, and the search needs the shell to still be
a descendant of the GCM that gave them. The case ends once the GCM the tab belongs to is
updated. Until then, `env -u GCM_DATA_DIR -u GCM_GLADE_DIR -u GCM_SCRIPTS_DIR` in front of
the command starts GCM on its own files, and naming all three leaves its consoles with none:
the changelog, `docs/DEVELOPING.md` and `docs/PROBING.md` say so. `doit app_launch` is left
as it is for the same reason. This is not a breaking change: no option, `gcm.conf` line or
command changes, and no document for GCM's users names the variables.

`tests/test_main.py` holds all of it. `test_run_leaves_the_environment_as_it_found_it` runs
`run` against a stub of `app.main` with none of the three set, with `GCM_DATA_DIR` alone and
with all three: what `app.main` sees is what `run` was given. The stub cannot see a write in
`app.py`, so `test_gcm_sets_none_of_the_three_variables` walks every file under `src/` for a
string constant that names one, docstrings aside, and finds only `app.py`'s read of
`GCM_DATA_DIR`. `test_where_gcm_takes_its_files_from_against_real_gtk` imports `app` in a
process of its own for each way `BASE_PATH` is found, and
`test_a_gcm_and_what_it_starts_against_real_gtk` starts real GCM through `main.run` with a
shell that reports which of the three it holds. GCM runs it as its startup console, and as
the command before connecting, the command line and the command after disconnecting of a
command host, the last three under the relay. The test is run once with none of the three
set and once with the three a user set, and each program must hold exactly what GCM was given.

## Releases

A release is a `vX.Y.Z` tag on `main`, made through a `release/vX.Y.Z` PR as
`.github/CONTRIBUTING.md` (Release Process) describes (#291). The tag starts the workflow that
tests the packages and publishes them, which is the next section. `cz bump --files-only`
writes the version into the four files `tests/test_release_check.py` keeps equal, which
`[tool.commitizen]` in `pyproject.toml` names, and the test fails if the two lists part.
The same section's `update_changelog_on_bump = false` keeps `CHANGELOG.md` hand-written
(#311). Measured, `true` has `cz bump --files-only` write the changelog too, from commit
subjects. False is commitizen's default, and the template's `doit release_create` reads a
missing key so since pyproject-template#992, so only `tests/test_release_check.py` would
notice the key go. Not `doit release_create`, as yet. Before #324 it wrote no version, and its
`cz changelog --incremental`, tried on a copy, replaced `CHANGELOG.md`'s hand-written
`## [Unreleased]` with commit subjects. `--dry-run` showed only the new section, which
hid that. The version #324 synced is meant to bump a static version with
`cz bump --files-only` and to keep a hand-written changelog (pyproject-template#992),
which is GCM's case, but it has not been tried here. `doit release_tag` tags the release PR's
merge commit, even if `main` has moved past it since (pyproject-template#1192), and the tag is
checked with `git ls-remote`. A person runs it:
`tools/hooks/ai/block-dangerous-commands.py` refuses it from an agent. GCM files an issue
for each release though the PR checks no longer need one, and keeps it open through the
merge, with no closing keyword in the PR, to close it by hand once the release is checked:
the check of the tag, of the workflow's run and of the release's page is recorded on it.

## The release workflow

`.github/workflows/release-packages.yml` runs when a `vX.Y.Z` tag is pushed, or by hand for a tag
that exists (#563). A person starts it by hand, and the command hook refuses `gh workflow run` of
it from an agent, as it does `cz bump`: `_RELEASE_WORKFLOWS` in
`tools/hooks/ai/command_hook/github_rules.py` names it (#714). It makes no tag. Its three jobs each
need the ones before to pass:

1. **`build`** holds the tag to the four files that carry the version, takes the version's section
   of `CHANGELOG.md` for the release's text, both with `tools/release_check.py`, and builds the two
   packages with the commands of CI's `package` job.
2. **`install`** runs `tools/install_test.sh` in seven clean containers at once: one for each package
   and distribution, two for the install line, and one where the install line must refuse.
3. **`release`** creates the GitHub Release with both packages attached. It alone may write to the
   repository, and `--verify-tag` stops it where the tag is not there, as `gh` would then make one.

The owner decided these on 2026-11-09:

- **It runs for a tag, not for a PR.** CI's `package` job goes on building the packages and reading
  them, and installs none.
- **The versions:** Ubuntu 24.04 and 26.04, the two LTS releases whose Python GCM can use, and
  Fedora 44 and 45, the newest two. Not Ubuntu's interim releases, which have an LTS on either
  side, and not Debian, which GCM does not claim to support.
- **They are written out, never `latest`,** so that a release's test can be run again and a new
  distribution release comes in on purpose.

**When to move the versions:** with each Fedora release, about twice a year, and with each Ubuntu
LTS. They are in the workflow's matrix, in `tests/test_release_packages_workflow.py` and in the
README's section on installing a package. When GCM needs a newer Python, the oldest Ubuntu moves
from the installs to the refusal.

### What a container shows

The containers are started with `docker run` on the runner, and not as a job's `container:`, which
adds node and wants git. So each is the image as it comes, and what GCM needs has to come from the
package or from `install.sh`, with one gap: the start needs Xvfb and `xwininfo`, and a requirement
that a package forgot and one of those brings in goes unnoticed. The header of
`tools/install_test.sh` has the command that runs one by hand. The script refuses to run outside a
container, as it installs packages and adds a user. It ends an install that hangs after 10 minutes,
since the job's own limit would take the container away, and what the install had printed with it.

An installed package's GCM is started by an ordinary user, since a file only root can read would
pass otherwise. The install line runs as root, with the workflow's checkout for its repository, as
a clean container has no `sudo`.

`tools/start_installed.sh` starts GCM on an Xvfb with a scratch HOME. It fails on a traceback, on a
warning or a critical in GLib's format, on GCM ending by itself, and where after 60 seconds no main
window shows or no login shell runs on a terminal under GCM. GCM itself passes over the first two,
measured: without its glade file it printed a traceback and exited with 0, and without
`data/ui/icon.png` it went on after `Gtk-WARNING **: Could not load image 'icon.png'`. The
`.deb` of the commit before #545's fix, 1157243, fails on that warning.

Two lines are no failure. GCM prints `System doesn't support transparency` on an Xvfb. And on Ubuntu
26.04 and both Fedoras, the image loaders print `WARNING: Glycin running without sandbox.`, as they
cannot make their sandbox inside a container. Those loaders are children of GCM's too, so the console
is told from them by its shell and its terminal.

**The refusal is run twice in a row,** since `check_python` asks for the Python's version twice.
`ubuntu:22.04` has no `python3`, so the first run refuses only after apt has installed one. The second
finds it there, as on anybody's machine, and has to refuse before it asks apt for anything.
`DEBIAN_FRONTEND` is `noninteractive`, as that image's `tzdata` asks for a time zone: with nobody to
answer, both jobs that ran without it waited until they were cancelled.

What none of this shows is GCM on Wayland, in a real desktop's session or started from its menu, nor a
session with a host.

### When it was tried

On 2026-12-24 the whole workflow ran on this change's own tree, as v2.3.0, with a draft in the
release's place, deleted afterwards. It passed in 3 minutes and 5 seconds
([its run](https://github.com/endavis/gnome-connection-manager/actions/runs/51567845229)). Before
that, the packages of `main` and of v2.3.0 were installed the same way, which is how the `.rpm`'s
two faults were found
([that run](https://github.com/endavis/gnome-connection-manager/actions/runs/51564031340)).
v2.3.0 itself cannot pass: its `.rpm` does not start on Fedora, and its `install.sh` came before
the refusal.

## What the installer installs

`install.sh` installs the newest of those tags, so a release reaches every install the
next time it runs, and the script itself reaches new installs as soon as it merges. A
package the `.deb` needs goes in the Makefile's `deb` recipe, which the script reads,
and in `PACKAGES` in `tests/test_install.py`, which checks what it installs. An
optional program goes there as `--deb-suggests`, and in `OPTIONAL`. Alternatives are
one quoted word, `'freerdp3-x11|freerdp2-x11'`, as the script reads the recipe a word
at a time: it counts any one installed as enough, else installs the first, and the
others go in `ALTERNATIVES`. Measured with fpm 1.18.0, dpkg 1.22.6 and apt 2.8.3, fpm
writes one into the control file as given, and dpkg and apt read `a|b` as they read
`a | b`, which is how `dpkg-deb -f` gives it back. A run following
`release` reads the recipe of the release it installs, so a change there reaches it
only with the next release.

The ssh client is recommended and not required (#626). GCM starts without one: with
`/usr/bin/ssh` moved away, the main window of the installed `.deb` showed in Ubuntu 24.04. And
no kind of host but SSH runs `ssh`, as `src/gnome_connection_manager/utils/connections.py`
has them: telnet, RDP, VNC, web, command and local hosts each run another program. Opening one
of those with no `ssh` was not tried. So the `.deb` recommends `openssh-client` and the `.rpm`
`openssh-clients`. `install.sh` reads the recipe's `-d` and `--deb-recommends` alike, so it
installs the client with what GCM needs, in the same `apt-get install`. It skips one that is
installed, as it does any package, and one apt cannot find ends the run after apt's own
message, as a dependency does: `test_a_failing_apt_get_install_still_ends_the_run` holds that
for a dependency and for the client.

Without `ssh` GCM says what is missing (#700). It said nothing. Measured in Ubuntu 24.04 with
`/usr/bin/ssh` moved away and hosts opened in a real GCM: the tab of an SSH host with no stored
password stayed empty, as `note_child_pid` dropped the spawn's error, and the tab of one with a
stored password showed Tcl's `couldn't execute "/usr/bin/ssh"`, from `data/scripts/ssh.expect`.
Now:

- `Ssh.missing` and `Telnet.missing` look for `programs.ssh` and `programs.telnet`, as the other
  types' look for their programs, and `addTab` says what is missing before it opens a tab. It asks
  the kind the host opens as, which `for_host` gives, and not the type the host names: the Local
  button's host is of type ssh and has no address, and opens a shell that needs no `ssh`.
- A host with a stored password runs `data/scripts/ssh.expect`, which runs `/usr/bin/ssh` and
  nothing else, or `/usr/bin/telnet` for Telnet. Where the program is only in another folder,
  `missing` finds it and that host still shows Expect's own error.
- A start that fails all the same, as Reconnect's does once `ssh` has gone, shows in its tab. VTE
  gives `note_child_pid` the error and sends no `child-exited`, so the tab stayed empty and
  counted as running, and the command after disconnecting never ran. `note_child_pid` now feeds
  the tab the error's message and emits `child-exited` with the wait status of an exit with 127,
  which a shell gives for a command it cannot find. The handlers of a session's end do the rest:
  the tab is shown as ended, the commands after login stop waiting, the command after
  disconnecting runs, and Close console decides on the status. The command before connecting,
  which runs in the tab through `sh`, then connects nothing, as it does for any status but 0.
  Where the tab was closed before VTE answered, the callback is given no terminal, whether the
  start worked or failed, and `note_child_pid` does nothing. VTE 0.84 and VTE 0.76 were measured
  to give the same in all of this, and `tests/test_local_commands.py` holds the failed start.
- The relay starts the program in a child of its own, so VTE has started something whatever the
  program, and reports no error. Its child now writes `<program>: <reason>` on its standard
  error before it exits with 127, which it did in silence.

# Gnome Connection Manager (GCM)

A tabbed SSH, telnet and local-shell manager for GTK 3 desktops, which keeps remote
desktops, web consoles and any command line as hosts too. Keep your hosts in a folder
tree, open them in tabs and split panes, and get sensible terminal behaviour — copy and
paste that does not fight you, session logging, and shortcuts you can change.

![The GCM window: a folder tree of hosts on the left, four console tabs on the right](docs/images/screenshot.png)

Requires Python 3.12+ and GTK 3.

---

## What it does

**Connections**

- SSH, Telnet and local shell sessions, each in a tab, with horizontal and vertical splits
- Remote desktops over RDP, through FreeRDP in a window of its own or full screen, the
  desktop resized with the window and scaled for a high-DPI screen, with the stored
  password typed at FreeRDP's prompt
- Remote desktops over VNC, drawn in the tab by gtk-vnc, or run in a VNC viewer where
  gtk-vnc is not installed
- Web consoles, such as a server's management console or a switch's admin page, opened in
  your browser
- Any command line as a host, such as `mosh`, `kubectl exec` or `ipmitool … sol
  activate`, run in a tab with the host's values filled in
- Passwords stored encrypted, plus private keys, SSH agent forwarding, X11 forwarding,
  compression and a keep-alive interval
- Port forwarding per host: local forwards and dynamic (SOCKS) forwards, several at a time
- An SSH host's files, opened over SFTP in your file manager, or mounted with SSHFS at
  `~/mnt/<host name>`. A mounted host is ticked in the tree, and a **Mounted** tab beside
  the tree lists every mount, to open or unmount
- Commands run on this computer before connecting and after disconnecting, such as a VPN
  brought up and taken down, with the host's values filled in
- A dropped session reconnected by itself, a set number of times, when Preferences asks
  for it
- Cluster mode: type once and send it to every console you have selected, with **Hide
  input** for a password
- Commands sent automatically after login, with a delay syntax, and a checkbox that turns
  them off without discarding them

**Organising hosts**

- A folder tree you can nest as deep as you like, rearranged by dragging, or sorted back
  to name order one folder at a time
- Per-host terminal type, colours, and backspace/delete behaviour
- Import and export the whole list, encrypted with a password you choose

**Terminals**

- Session logs per host, laid out to mirror your folder tree; optional raw recording that
  replays as a readable transcript
- A searchable buffer viewer, in colour, for reading scrollback without the mouse
- Copy and paste that does not clobber the clipboard, with optional OSC 52 so a program on
  the far end can set it
- `Ctrl+click` a link to open it in your browser, or a `file:line` in output to open it in
  your editor
- Drop files on a terminal to insert shell-quoted paths
- Per-terminal font zoom, and tab labels that follow the program's title
- Snippets: text you keep by name, in folders, typed into a console from a menu, a search
  as you type, or a key of its own, with the host's values filled in and any value it
  needs asked for first
- A console moved to a window of its own, to keep it on another monitor, and back again
- A tab you are not watching is marked when its output stops, when it rings the bell, or
  when its session ends, so an agent CLI working in another tab shows when it is done
- Every shortcut configurable, plus custom byte sequences bound to keys of your choice

---

## Documentation

- [Using terminals in GCM](docs/TERMINAL-USAGE.md) — selection when an application has
  taken the mouse, what Copy All copies, pasting, session recording and transcripts, OSC 52,
  the buffer viewer, tab titles, consoles in windows of their own, typing into several
  consoles at once, tabs that need your attention, sessions that end or drop, font zoom,
  the shortcut table, snippets, and what GCM does with a `gcm.conf` it cannot
  read or cannot write
- [Hosts and folders in GCM](docs/HOSTS-AND-FOLDERS.md) — the server tree: making and moving
  folders, putting it in the order you want, and what export and import carry; the host
  dialog, commands on this computer, RDP, VNC, web and command hosts, and a host's files
  over SFTP and SSHFS
- [Running GCM on Windows with WSL](docs/WSL-SETUP.md) — Ubuntu 24.04 under WSL:
  installing GCM from a clone, a Windows shortcut that starts it, one SSH agent for
  consoles, mounts and Nautilus through keychain and D-Bus, Nautilus and sshfs, setting
  the scale by hand on a high-DPI screen, and the faults that are WSLg's
- [Developing](docs/DEVELOPING.md) and [Project structure](docs/PROJECT_STRUCTURE.md) — how
  to set up an environment, and what lives where
- [Architecture decisions](docs/decisions/) — the records behind host ids and the folder tree
- [Specification](docs/SPEC.md) — a statement of behaviour, written as a spec for a Qt 6
  port that is **not** being built. Its own §14 measures the port and concludes against it,
  so read the behaviour and ignore the framework

---

## Installation

On Ubuntu, or another system with apt, one line installs the newest release:

```bash
wget -qO- https://raw.githubusercontent.com/endavis/gnome-connection-manager/main/install.sh | bash
```

It uses `wget` because a new Ubuntu desktop has it, and does not have `curl`. Where `curl`
is installed, `curl -fsSL <the same address> | bash` does the same.

GCM is then in your desktop's menu, and `gnome-connection-manager` starts it in a
terminal. The script, [install.sh](install.sh), has apt install whichever of the
[packages GCM needs](#runtime-dependencies) are missing, through `sudo`, which asks for
your password. First it asks whether to install the missing
[optional programs](#optional-programs) too, and names them. Everything else goes in your
home:

- `~/.local/share/gnome-connection-manager`: a clone of this repository, with each version
  installed in a folder of its own.
- `~/.local/bin/gnome-connection-manager`: the command, which starts the version in use.
- `~/.local/share/applications/gnome-connection-manager.desktop`: the menu entry.

Ubuntu's `~/.profile` puts `~/.local/bin` on your `PATH` when you log in, once the folder
exists. The script says so if it is not there yet: until you log in again, start GCM as
`~/.local/bin/gnome-connection-manager`.

Where `/usr/bin/python3` is older than the version asks for in the `requires-python` of its
`pyproject.toml`, as Ubuntu 22.04's Python 3.10 is, the script stops before apt installs GCM's
packages and says why, and the version in use stays as it was.

### Updating

Run the same line again. It installs the newest release beside the one you have, and the
menu and the command start the new one from then on. A GCM already running goes on with
the version it started with until it is closed. An update keeps the version it replaces,
and removes older ones that no running GCM was started from.

With **Check updates** on, GCM says when a newer release exists, as
[Update check](#update-check) describes.

### Choosing a version

Give the script an argument after `bash -s --`:

```bash
wget -qO- https://raw.githubusercontent.com/endavis/gnome-connection-manager/main/install.sh | bash -s -- main
```

| Argument | Installs |
|---|---|
| `release` | The newest release, a `vX.Y.Z` tag. The default. |
| `main` | The newest commit on `main`, with every change as it merges. |
| `vX.Y.Z` | That release. |

Run with no argument, the line follows `release` or `main`, whichever was given last.

### Uninstalling

```bash
wget -qO- https://raw.githubusercontent.com/endavis/gnome-connection-manager/main/install.sh | bash -s -- --uninstall
```

This removes the clone, the command and the menu entry, and refuses while GCM is running.
It keeps GCM's configuration, with your hosts, in `~/.config/gcm` or `~/.gcm`, and the
packages apt installed.

It also refuses while another run of the script is installing GCM. Where `flock` is not
installed, it cannot tell whether GCM is running, or whether another run is installing it, so
it says so and asks whether to remove GCM now, and goes on only if you answer `y` or `yes`.
With no terminal to ask on, it removes nothing.

### Installing a .deb or an .rpm instead

A package installs GCM for every user of the computer. Download it from the newest release on the
[Releases page](https://github.com/endavis/gnome-connection-manager/releases), then install it
from the folder it is in:

| On | Run |
|---|---|
| Ubuntu 24.04 or newer | `sudo apt install ./gnome-connection-manager_*_all.deb` |
| Fedora 44 or newer | `sudo dnf install ./gnome-connection-manager-*.noarch.rpm` |

Releases up to November 2026 have no packages. Each one since is published only after both have
been installed, and GCM started from them, on Ubuntu 24.04 and 26.04 and on Fedora 44 and 45.

A package does not update itself. GCM says when a newer release exists, as
[Update check](#update-check) describes, and installing that release's package replaces the old one.

### Building the packages

```bash
sudo apt install git ruby ruby-dev build-essential gettext python3-pip rpm -y
sudo gem install fpm
git clone https://github.com/endavis/gnome-connection-manager.git
cd gnome-connection-manager
make deb rpm
```

`make` prints the name of each package it wrote to the current directory. `make deb` builds the
`.deb` alone, and does not need `rpm`.

### Runtime dependencies

The `.deb` depends on these, and the install line has apt install them, with
`gir1.2-gtk-vnc-2.0`, `openssh-client` and `git`. It reads the list, and the optional
programs it offers, from the `Makefile` of the version it installs, so a version that needs
another package gets it. The `.rpm` requires the same, under Fedora's names.

| Package | Fedora | Purpose |
|---|---|---|
| `python3` | `python3` | Python 3 runtime |
| `python3-gi` | `python3-gobject` | GTK 3 Python bindings |
| `python3-gi-cairo` | `python3-gobject` | Cairo integration |
| `gir1.2-gtk-3.0` | `gtk3` and `gobject-introspection` | GTK 3 typelib, and cairo's, which it needs |
| `gir1.2-vte-2.91` | `vte291` | VTE terminal widget |
| `python3-pyaes` | `python3-pyaes` | AES encryption for stored passwords |
| `expect` | `expect` | SSH password injection |

### Optional programs

Each is used by one kind of host or one feature, and GCM says what is missing when it is
needed, except for the ssh client: without it the tab of an SSH host stays empty, or shows
`couldn't execute "/usr/bin/ssh"` where a password is stored. Only `gir1.2-gtk-vnc-2.0` and
`openssh-client` are installed with GCM without asking: the install line names them, and the
`.deb` recommends them, which apt installs unless it is set to leave recommendations out.

The install line offers `freerdp3-x11`, unless `freerdp2-x11` is installed, `xdg-utils`,
`sshfs`, `nautilus` and `gvfs-backends`. It asks once, for all of them, whether to install
those that are missing, and names them. Enter alone answers no. It asks on the terminal,
so where there is none, as over `ssh` without one, it installs none of them and says so.
Each run asks again while one is missing. It does not offer a VNC viewer, which GCM runs
only without gtk-vnc. The `.deb` suggests the same packages, FreeRDP as
`freerdp3-x11 | freerdp2-x11`, which apt names when it installs GCM, and leaves out. The
`.rpm` recommends `gtk-vnc2` and `openssh-clients` and suggests the rest, under Fedora's names,
and names no VNC viewer either.

| Package (Ubuntu 24.04) | Fedora | For |
|---|---|---|
| `freerdp3-x11` or `freerdp2-x11` | `freerdp` | RDP hosts, through `xfreerdp3` or `xfreerdp` |
| `gir1.2-gtk-vnc-2.0` | `gtk-vnc2` | VNC hosts drawn in their tab |
| `openssh-client` | `openssh-clients` | SSH hosts, through `ssh` |
| `tigervnc-viewer` or `xtightvncviewer` | `tigervnc` | VNC hosts without gtk-vnc, through `vncviewer`, `xtigervncviewer` or `xtightvncviewer` |
| `xdg-utils` | `xdg-utils` | Web hosts and links, opened in your browser through `xdg-open` |
| `sshfs` | `fuse-sshfs` | **Mount with SSHFS** |
| `nautilus` and `gvfs-backends`, or another file manager that opens `sftp:` addresses | `nautilus` and `gvfs` | **Open in File Manager**, and **Open Folder** and **Open over SFTP** in the **Mounted** tab |

---

## Configuration

GCM stores its configuration in `~/.config/gcm/gcm.conf`, honouring `$XDG_CONFIG_HOME`
where that is set. An installation that already has `~/.gcm/` from an older version goes
on using it, in place — nothing is copied or moved, and moving the directory yourself is
all it takes to switch.

Preferences covers the settings. A few are edited in the file by hand — the `[keys]` block
has no dialog at all — and GCM writes `[options]` from memory whenever it saves, closing
the window included, so **edit the file with GCM closed** or your change will be written
over. [Using terminals in GCM](docs/TERMINAL-USAGE.md) gives each setting with its
Preferences control, and says what GCM does with a file it cannot read or cannot write.

### Language

GCM uses the system locale by default, and shows English wherever it has no translation for
it: under the `C` and `C.UTF-8` locales, and in a language it is not translated into. To
override:

```bash
LANG=en_US.UTF-8 gnome-connection-manager
```

### Logging

```bash
GCM_LOG_LEVEL=DEBUG gnome-connection-manager
```

The first line it prints names the configuration directory in use.

### Update check

With **Check updates** on in Preferences, the default, GCM asks GitHub for this
repository's release tags two seconds after it starts, and says so when one is newer than
the version running. It asks for the list of tags and nothing more, and says nothing when
GitHub cannot be reached. Turn it off in Preferences, or with `check-updates = False`
under `[options]` in `gcm.conf`. [Updating](#updating) says how to install the new one.

---

## Running from source

GCM uses [uv](https://github.com/astral-sh/uv) for dependency management and
[doit](https://pydoit.org/) as a task runner. doit is a dev dependency, which the setup
installs — there is nothing separate to install.

```bash
git clone <this repository>
cd gnome-connection-manager
```

Then build the environment as
[Setup Development Environment](docs/DEVELOPING.md#setup-development-environment) says:
from `/usr/bin/python3`, with the system's site packages, where PyGObject is. Then:

```bash
uv run doit app_launch
```

Day to day:

```bash
doit app_launch   # Launch the app
doit code_check    # Format, lint, typecheck, tests
doit code_test     # Run the pytest suite
doit list     # Every task
```

See [docs/DEVELOPING.md](docs/DEVELOPING.md) for the full development guide,
[docs/PROJECT_STRUCTURE.md](docs/PROJECT_STRUCTURE.md) for the layout and where the work
stands, and [.github/CONTRIBUTING.md](.github/CONTRIBUTING.md) for the issue-branch-PR
workflow.

---

## License

[GPLv3](https://www.gnu.org/licenses/gpl-3.0.html)

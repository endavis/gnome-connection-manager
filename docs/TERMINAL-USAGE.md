---
title: "Using terminals in GCM"
description: "Selection, copy and paste, session recording, OSC 52, the buffer viewer, tab titles, consoles in windows of their own, typing into several consoles at once, tabs that need your attention, sessions that end or drop, font zoom, the shortcut table, snippets, a host's first connection, and what GCM does with a gcm.conf it cannot read or cannot write"
audience:
  - gcm-users
tags:
  - gcm
  - gcm-guide
  - terminal
  - clipboard
  - shortcuts
---

# Using terminals in GCM

Copy, paste, selection and scrollback behave differently depending on what is running
inside the tab. Most of what looks like broken copy/paste is a full-screen application
holding the mouse, or the alternate screen having no scrollback of its own. This page
covers both, and the rest of what happens in a tab: recording it, finding a console and
moving it to a window of its own, typing into several consoles at once, what happens when
a session ends or its connection drops, the shortcut table and how to change it, and
snippets.

`gcm.conf` is in `~/.config/gcm/` — or wherever `$XDG_CONFIG_HOME` points — on a new
installation. One that already had `~/.gcm/` from an older version goes on using it, in
place: nothing is copied or moved, and moving the directory there yourself is all it takes
to switch.

Where a section gives an `[options]` line of that file, it also names the control in
Preferences that sets it. Edit `[options]` with GCM closed: GCM writes that section
whenever it saves, and closing the window is a save, so a line you edit while it runs is kept
only where GCM has not changed that setting itself since it read the file. Leave comments out
too: a save drops them, and `;` after a
value is read as part of the value rather than as a comment. A value GCM cannot read, such
as that, is listed in a notice when GCM starts. The setting stays at its default, and the
line is kept as written until you correct it or change the setting in Preferences.

## Selecting text

Click and drag selects, as in any terminal. `Ctrl+Shift+C` copies the selection.

Tick **Copy selection to clipboard** on the General tab of Preferences if you would
rather skip that second step — every selection goes to the clipboard the moment you
finish dragging, and `Ctrl+Shift+C` becomes unnecessary. It is off by default, and
turning it on applies straight away, in sessions already open too. In `gcm.conf`:

```ini
[options]
auto-copy-selection = true
```

Edit that with GCM closed.

Double-clicking selects a word. What counts as one word is set by **Word separator** on
the General tab of Preferences, which despite its name holds the characters that count
as *part of* a word, over and above letters and digits. GCM's default includes `/`, `.`,
`:`, `@` and `~`, so a double-click takes a whole path, URL or `user@host` rather than
stopping at the first punctuation. In `gcm.conf`, with its default:

```ini
[options]
word-separators = -A-Za-z0-9,./?%&#:_=+@~
```

Edit that with GCM closed; through Preferences it applies straight away, in sessions
already open too. Emptying it hands the decision back to VTE's own idea of a word, which
stops at punctuation.

### When an application has taken the mouse

Full-screen applications can enable mouse reporting, which routes click and drag to the
application instead of the terminal. Dragging then scrolls a pane or moves a cursor
rather than selecting text, and it looks like selection has stopped working.

**Hold `Shift` while dragging** to force a local selection. `Shift` bypasses mouse
reporting and hands the drag back to the terminal.

What you get is an ordinary terminal selection, not a special mode: `Ctrl+Shift+C`
copies it, **Copy selection to clipboard** in Preferences picks it up on its own if you
have that ticked, and it behaves like any other selection everywhere else. The only
unusual part is the `Shift` needed to make it.

Not every full-screen application does this — see [What agent CLIs
do](#what-agent-clis-do) below. If plain dragging already selects, nothing has taken the
mouse and `Shift` is unnecessary.

### Reaching scrollback

`Shift+PageUp` and `Shift+PageDown` move through the scrollback a page at a time. These
work while an application is running, which the plain keys may not, because unmodified
`PageUp`/`PageDown` are usually delivered to the application.

## What Copy All actually copies

**Copy All** (`Ctrl+Shift+A`) copies a different amount depending on which screen is
active. This is a property of how terminals work, not a limitation of GCM:

| Active screen | Copy All returns |
|---|---|
| Primary (a shell, ordinary command output) | The whole scrollback buffer |
| Alternate (a full-screen application) | The visible screen only |

Full-screen applications run on the *alternate screen*, which has no scrollback of its
own. There is nothing above the visible rows to copy, so Copy All returns just what you
can see.

Your primary-screen scrollback is not lost while a full-screen application runs — it is
only unreachable. Quitting the application switches back and the scrollback is intact.

## Copying when nothing is selected

`Ctrl+Shift+C` with nothing selected does nothing at all by default, and that is on
purpose: an unguarded copy would take the clipboard over and serve an empty string,
destroying whatever was on it.

Tick **Copy screen if there is no selection** on the General tab of Preferences and the
copy falls back to the visible screen instead. That is the case it exists for: inside a
full-screen application the mouse belongs to the program, so there is often no selection
to make, and the visible screen is all there is to take anyway. It is off by default. In
`gcm.conf`, with its default:

```ini
[options]
copy-screen-if-no-selection = 0
```

Edit that with GCM closed; through Preferences it applies straight away, in sessions
already open too.

It is a fallback on **Copy**, not a separate command — there is no menu item and no
shortcut of its own — and it never disturbs a selection you do have: with something
selected, Copy copies the selection exactly as before. Trailing blank space is trimmed
off what it takes.

## What cannot be recovered

Content that scrolls **inside** a full-screen application never reaches the terminal as
lines. The application redraws its own viewport in place, so the terminal only ever sees
the current frame. Once the application has drawn over it, that content is gone as far as
the terminal is concerned, and no terminal emulator can retrieve it.

When you need the full record of a session, use the application's own export — a
`/export` command, a session transcript, or a `--print` style flag — rather than the
terminal's scrollback.

GCM's own [session log](#session-logs) records what the terminal displayed, so it
captures ordinary command output but is subject to the same limitation for full-screen
applications.

## The terminal's menu

A terminal has a menu of actions on it, and several sections below point to it. While
**Paste on right click** is ticked on the General tab of Preferences, as it is by
default, a right-click pastes, and **Ctrl+right-click** opens the menu. Untick it and a
plain right-click opens the menu too.

## Pasting

Paste is `Ctrl+Shift+V`, or a right-click while **Paste on right click** is ticked on the
General tab of Preferences, as it is by default. Untick it and a right-click opens
[the terminal's menu](#the-terminals-menu) instead.

Pasted text that ends in a newline submits itself the moment it lands, which turns a
prompt you meant to review into a command that already ran. GCM strips trailing newlines
before delivering a paste. Multi-line content still pastes as multiple lines; only the
final terminator is removed.

Large or multi-line pastes show a preview first, so a wrong clipboard does not flood the
session. **Paste as One Line**, in the Edit menu and [the terminal's
menu](#the-terminals-menu), joins the lines instead, for when you want a multi-line
snippet to arrive as one command.

The stripping is **Strip the trailing newline when pasting** on the General tab of
Preferences, and the preview is **Confirm pasting more than N lines (0 disables)** and
**Confirm pasting more than N bytes (0 disables)**. A change to any of these, or to
**Paste on right click**, applies straight away, in sessions already open too. In
`gcm.conf`, with their defaults:

```ini
[options]
paste-strip-trailing-newline = true
paste-confirm-lines = 5
paste-confirm-bytes = 8192
```

Edit that with GCM closed.

Applications that support bracketed paste are told the content is a paste rather than
typing, which stops a shell from executing each line as it arrives. GCM preserves that
framing.

## Session logs

A session log is a text file of what a console displayed. Whether a session is logged is
set in one of two places:

- **A saved host**, SSH or any other type whose tab is a terminal, is logged while
  **Enable Logging** is ticked on the Terminal tab of its host dialog.
- **A local console** is logged while **Log local console sessions** is ticked in
  Preferences.

Either applies to sessions opened after the change. To start or stop the log of a tab
that is already open, use **Log Session** in the Terminal menu, or **Enable logging** in
the tab's right-click menu or [the terminal's menu](#the-terminals-menu). A log switched
on part-way through starts there: what the tab showed before is not in it.

Logs are laid out under **Logs path** in Preferences (default: a `logs` directory beside
`gcm.conf`), mirroring your host tree:

```
<log-path>/<group>/<host name>/<user>-<YYYYMMDD>-<NNN>.log
```

```
~/.config/gcm/logs/Home Tech/OPNsense/OPNA/endavis/OPNA-TS/root-20260823-001.log
~/.config/gcm/logs/1. Projects/pyproject-template/session-20260823-001.log
```

The name comes from the **host entry**, never the tab label, so renaming a tab does not
change where its session is logged. Hosts with no user set use `session` as the filename.
A local console has no host entry, so its logs go in a folder of their own:

```
<log-path>/local/session-<YYYYMMDD>-<NNN>.log
```

The `-NNN` counter distinguishes repeated sessions on the same day. Each log opens with a
header naming the host and where it connected (`user@host:port`), so a file stays
identifiable after it is moved or renamed.

To see a host's logs, right-click the host in the server tree and choose **Open Log
Folder**, or select it there and choose the same in the **Servers** menu. The folder opens in
the file manager that [**Open in File Manager**](HOSTS-AND-FOLDERS.md#a-hosts-files) uses.

A host has no log folder before its first logged or recorded session. GCM then says where it
looked, and if **Enable Logging** is off for that host, how to turn it on. It looks where the
host's folder and name put its logs now. Logs made before you renamed or moved the host stay
where they were, in the folder it had then.

A session log is UTF-8 whatever the locale, as is every text file that **Save Buffer**, the
buffer viewer's **Save As** and **Save Transcript** write.

## Recording a session in full

The session log records what the terminal *displayed*, so anything redrawn in place —
a progress bar, a full-screen application's frames — collapses to its final state.

Raw recording captures the byte stream instead, exactly as it arrived. Turn it on with
**Record the raw session** on the General tab of Preferences. It applies to sessions
opened after that; one already running is not recorded. In `gcm.conf` the setting is:

```ini
[options]
raw-session-log = true
```

Edit that with GCM closed. GCM writes `[options]` whenever it saves, so a line you edit while
it runs is kept only where GCM has not changed that setting itself since it read the file.

It records every session in a terminal tab, a saved host's and a local console's alike,
and it does not follow the [logging settings](#session-logs). A host with
**Enable Logging** unticked, or a local console while **Log local console sessions** is
off, is recorded all the same, with no text log beside the recording. So unticking a
host's **Enable Logging** does not keep its sessions off disk while recording is on.

It writes two files beside the session's log, or where that log would go, under the same
number:

```
<log-path>/<group>/<name>/<user>-<YYYYMMDD>-<NNN>.raw      the bytes, exactly as they arrived
<log-path>/<group>/<name>/<user>-<YYYYMMDD>-<NNN>.timing   one line per write: <delay> <bytes>
```

A local console's are in `<log-path>/local/`, named `session-<YYYYMMDD>-<NNN>` as its log
would be.

A tab keeps its number while it is open, so reconnecting it adds to the same recording,
the way its text log carries on in the same file. A new tab takes the first number that
no `.log`, `.raw` or `.timing` file in that directory uses yet, and creates its file at
once, so two tabs opened together never share a number.

The timing file is what makes the recording replayable. Concatenated bytes lose the
write boundaries, and those are what separate one frame from the next — without them a
whole full-screen session reads back as just its final screen. The counts cut the stream
back into the original writes; the delays replay it at its original speed.

The format matches `script -t`, so `scriptreplay` can play a recording directly. It skips
the first line of a typescript, which ours does not have, so feed it a blank one:

```sh
{ printf '\n'; cat session.raw; } > /tmp/replay.raw
scriptreplay --timing=session.timing --typescript=/tmp/replay.raw
```

**A raw file is not something you read.** Measured, a full-screen application's stream
is around 90% escape sequences. It is a faithful record for replaying or post-processing,
not a transcript — the text log remains the readable one. Recordings are also larger, and
contain everything the terminal received.

Like OSC 52, this runs sessions under a small relay process. With both preferences off,
sessions are spawned exactly as before.

### Turning a recording into a transcript

A recording is faithful but not readable. **Save Transcript** rebuilds a linear log of
what was actually displayed — what you usually want after a session with a full-screen
application in it. It is in the Edit menu, in [the terminal's
menu](#the-terminals-menu), and in a tab's right-click menu; from a tab it transcribes
*that* tab's session, so you do not have to switch to a console first.

It replays the recording through a hidden terminal, so it only works on a session that
was recorded: turn recording on before the session, not after. The transcript is
offered as a text file beside the recording.

It is worth knowing what it can and cannot recover:

- **Anything outside a full-screen application is exact.** Ordinary shell output is
  reconstructed line for line from the terminal's own scrollback, with no guessing.
- **What `clear` and `reset` erase is kept.** Both empty the scrollback, so the
  transcript reads what each is about to erase before it does. Some programs clear only
  to print the same screen again, as Gemini CLI does when its window is resized. Output
  that begins with 20 words or more of what a clear erased is taken for such a redraw,
  and the erased lines it prints again are left out, so the screen is in the transcript
  once. Erased lines it does not print again are kept. The price is that output of 20
  words or more printed again straight after `clear`, the same file shown twice, say, is
  in the transcript once, as its second copy.
- **Inside a full-screen application it is a best effort.** There is no scrollback on the
  alternate screen, so the only record of what scrolled past is the difference between
  one frame and the next. Content that scrolled, and pages that were turned, come back,
  with a blank screen between two pages too; a page can still be lost where the next one
  was caught with only a line or two drawn. It errs towards missing a line rather than
  repeating one — a transcript that repeats a status bar every frame is worse than one
  with a gap.
- **The last screen is included**, because it was never scrolled past. Titles and status
  bars that were on it appear in the transcript; they were on the screen. So is the last
  page of an application that blanks the screen before it leaves, as one does under
  `TERM=xterm-r6` or `rxvt`.
- **The terminal's current size is used**, however much larger it is than the screen, as
  a tab zoomed out can be. A session that was resized part-way through replays at today's
  size, and long lines may wrap differently than they did.

Replay takes a while on a long session. The terminal parses about 60 frames a second and
feeding it faster just makes it skip frames, so the progress dialog can cancel — you get
a transcript of everything replayed so far.

`scriptreplay` remains the way to watch a recording play back at its original speed; the
transcript is for reading and grepping afterwards.

## Letting applications set the clipboard (OSC 52)

Applications ask a terminal to set the system clipboard with an escape sequence called
OSC 52. `tmux` (with `set-clipboard on`), neovim, helix and lazygit all use it — it is
how a copy inside a full-screen application reaches your desktop clipboard, including
over SSH.

VTE does not implement OSC 52, so this is **off by default**. Turn it on with **Let
applications write to the clipboard (OSC 52)** on the General tab of Preferences.

With it on, sessions run under a small relay process that watches the output for the
sequence and hands the payload to GCM. With it off, sessions are spawned exactly as
before — the relay is not involved at all. So turning it on applies to sessions opened
after that: one already running was not started under the relay. Turning it off stops
clipboard writes immediately, including from sessions that were already running when it
was on. In `gcm.conf`:

```ini
[options]
osc52-clipboard = true
```

Edit that with GCM closed.

Two deliberate restrictions, because the sequence is written by whatever runs in the
terminal, **including a remote host**:

- **The read direction is ignored.** `OSC 52` can also ask the terminal to send the
  clipboard *back* to the application. GCM never answers, as most terminals do not — a
  remote host must not be able to read your clipboard.
- **Only the clipboard and primary selections are honoured.** Cut buffers are ignored.

**A copy written twice is set once.** A program can write a copy as two writes of one text,
one for the empty target and one for `c`, a few milliseconds apart or in one go. GCM reads
both as the clipboard, and puts the text on it once: a write of the text it has just set,
less than a second before, is left out. The same text a second or more later is a copy of
its own, and so is any other text, however soon after.

This matters under WSLg
([#393](https://github.com/endavis/gnome-connection-manager/issues/393)). Its compositor,
Weston, ignores a second set of the clipboard that follows no input to GCM, and says
nothing. GCM then went on pasting the program's text where you had copied something else in
Windows since. GCM sets a pair once, so there is no second set to ignore.

**A write Weston ignored is set again**
([#412](https://github.com/endavis/gnome-connection-manager/issues/412),
[#413](https://github.com/endavis/gnome-connection-manager/issues/413)). Weston ignores the
same way a write that follows a copy you made in Windows with no input to GCM since, a write
of another text with no input since the one before it, and a write of the same text more than
a second after it. Windows then keeps the older text while GCM pastes the program's, and GCM
goes on pasting it after you copy again in Windows. A write is still set at once. Under WSLg
GCM also sees whether Weston asked for its text, which it does when it takes a set. If it
has not by the time the keyboard next enters or leaves one of GCM's windows, GCM sets the
text again. That set is newer than a copy made in Windows before it, and Weston took it each
time it was measured. So a copy a program writes after you copied in Windows, or after its
own earlier copy, reaches Windows when the keyboard next enters or leaves GCM's window. In
the runs measured, Windows had it when it was read 2 s after that; a shorter time was not
tried. Switching to a Windows application and back is such a change. That was measured from
a script that forced a native Windows window to the foreground and then GCM's window back:
GCM was given the keyboard's leave, and then its enter. A click was not measured.

GCM takes the desktop to be WSLg when its display is a Wayland one, the kernel names
Microsoft and the folder `/mnt/wslg` is there. A write is set again at most twice, and not
within a quarter of a second of the last set. Elsewhere a write is set once, as it was
before: only WSLg's compositor was measured. Its limits:

- **A copy you make in Windows after a write Weston ignored, and before the keyboard next
  changes window, is replaced by the write at that change.** Before, Windows kept your later
  copy and GCM pasted the program's text. Now both paste the program's text.
- **Until that change, a program that reads Windows' clipboard without the keyboard moving
  gets the older text.** `powershell.exe Get-Clipboard` and `win32yank.exe -o`, run in a GCM
  tab, are two. GCM's paste and such a program agree again at the next change of window.
- **A write that comes while GCM is not in use, after a copy in Windows, reaches Windows when
  the keyboard comes back to GCM, not before.** Pasting in Windows meanwhile gives your copy.
- **A change of window within a quarter of a second of an ignored write is skipped,** and the
  next one sets the write.
- **Two writes of different texts less than about 50 milliseconds apart** might leave the
  second without a set again. That has not been seen.

## Viewing the buffer without the mouse

`Ctrl+Shift+F`, **Edit → View Buffer**, or **View buffer** in [the terminal's
menu](#the-terminals-menu) opens the scrollback in a plain text window.

This is the answer when selection is awkward: an application holding the mouse cannot
interfere, ordinary keyboard selection works, and `Ctrl+A` / `Ctrl+C` do what you expect.
Type in the search box to highlight every match; `Enter`, `F3` or `Ctrl+G` step through
them, `Shift` with either goes backwards, and the search wraps. `Escape` closes the window.

Buttons cover **Copy Selection** (falls back to everything when nothing is selected),
**Copy All**, **Save As** and **Refresh** — the window is a snapshot, so refresh after new
output arrives.

Inside a full-screen application it shows the visible screen, for the same reason Copy All
does: the alternate screen has no scrollback. That is still easier to work with than a
terminal selection.

The viewer keeps colour, bold, italic, underline and strikethrough, so output where
colour carries meaning — test results, diffs, log levels — reads the same as it did in
the terminal. It uses the terminal's own background, so light text stays legible instead
of vanishing against a pale window. Copying and saving still produce plain text: colour belongs on screen, not
in your clipboard or a file.

A buffer with many thousands of coloured stretches in it, as a long scrollback of coloured
output has, opens with all its text at once and takes the rest of its colours in the moments
after, a part at a time, so that the window goes on answering you while it does. Search,
**Copy Selection**, **Copy All**, **Save As** and a jump to the end do not wait for the
colours: they see all of the text from the start. **Refresh** starts again with the new
text.

Opening the viewer does not disturb any selection you already had in the terminal.

## Tab titles

Tabs show the host name, what [**Tab name**](#naming-tabs-your-own-way) makes of the host,
or the host's [own tab name](HOSTS-AND-FOLDERS.md#a-hosts-own-tab-name). When the running
program advertises a window title, it is appended:

```
prod-web-01: npm run build
prod-web-01: ✳ Claude Code
```

The host name always stays in front, so tabs remain identifiable — several sessions of the
same tool would otherwise look identical.

**Two hosts of one name** in two folders open tabs named with as much of each folder path as
tells them apart, in front of the name. `1. Projects/infrafoundry/ansible` and
`1. Projects/pyproject-template/ansible` open as `infrafoundry/ansible` and
`pyproject-template/ansible`, and `A/x/ansible` and `B/x/ansible` as they are written. The
folder goes first so that the cut at 30 characters, below, takes the program title before
it takes what tells the tabs apart. A host at the top level has no folder to show, and
keeps its name, which already tells it apart from `infrafoundry/ansible`. A host whose name
no other host has is named as before. The window title, the open-console list, the cluster
window, a notification and the rename and close dialogs all give the tab the same name.

**Open tabs follow the hosts.** Make a second `ansible` host and the first one's tab takes
its folder; rename, move or delete either, and the folder goes again. A tab also follows
its own host to a new name or folder, and a cloned tab follows as the original does. It is
the hosts in the server tree that decide, not the tabs open, so opening and closing tabs
never renames one. A tab you have renamed keeps its name.

**Where a host is filed** shows when you hover its tab. Under the tab's label, the tooltip
gives the host's folders and name, such as `1. Projects/pyproject-template/ansible`. The
open-console list and the cluster window give it too, below. A tab whose name is its host's
whole path shows none: a host at the top level named by its name, the Local console, and a
tab such as `A/ansible` beside `B/ansible`. A tab you have renamed shows the host it is on:
its name alone for a host at the top level, and `local` for the Local console. The tab strip
shows none of it.

**Labels are cut at 30 characters,** ending in `…`, because a tab is as wide as its text and
the tabs that no longer fit go behind the arrows at the ends of the tab strip. The cut is
only what is drawn: hover a tab and the tooltip gives the whole label, the open-console list
(the ▾ button at the right of the tab strip) lists it in full, and renaming or closing a tab
asks about the tab's own name, never the shortened one. A label that already fits is left
exactly as it is.

**Renaming a tab wins.** Once you rename a tab, programs stop changing its label.

Turn the behaviour off entirely by unticking **Show the program title in the tab** on the
General tab of Preferences. That applies straight away, in tabs already open too, and
ticking it again brings their titles back. In `gcm.conf`:

```ini
[options]
tab-title-from-terminal = false
```

Edit that with GCM closed.

The title is display only. It never affects where sessions are logged, what a cloned tab
connects to, or which console a cluster command targets — those all use the tab's identity,
which is the name **Tab name** gives, with its folder where another host's would read the
same, the host's own tab name, or your explicit rename. Sessions are logged by the host's folder and name alone,
whatever its tab is called. This matters because a window title is set by whatever runs in
the terminal, including a remote host over SSH.

Note that not every program sets a title: of the agent CLIs measured above, only Claude Code
does, and it advertises a fixed string rather than per-task status.

### Naming tabs your own way

**Tab name**, on the General tab of Preferences, is what a host's tab is called: a template
of the host's values, `{name}` until you change it. It takes the values a host's commands
and [snippets](#snippets) take: `{name}`, `{address}`, `{port}`, `{user}`, `{group}`,
`{folder}` and `{type}`. `{group}` is the whole folder path, such as
`1. Projects/infrafoundry`, and `{folder}` the folder the host is in alone, `infrafoundry`.
Hover the field for the list.

Anything else in the template is kept as written. `[{type}] {name}` names a tab
`[ssh] web`, `{user}@{address}` names it `eric@10.0.0.5`, and `{folder}/{name}` names it
`infrafoundry/web`. `{folder}` and `{group}` are empty for a host at the top level, so
`{folder}/{name}` names one there `/web`. Spaces around what the template gives are dropped,
and a template that gives nothing, or only spaces, names the tab after its host's name.

Two hosts in two folders whose tabs the template names alike get their folders in front, as
[two hosts of one name](#tab-titles) do: `{type}` alone names them `infrafoundry/ssh` and
`pyproject-template/ssh`. A template that tells them apart, such as `{group}/{name}`, gets
nothing added. Two hosts in one folder that it names alike stay alike, since no folder tells
them apart; hover them for their paths. The Local console keeps `local`, since it is no
host, and its type would read `ssh`. The cut at 30 characters takes what the template gives,
as it takes a name.

A host can have a tab name of its own, on its dialog's Properties tab, which names its tabs
in place of this one and gets no folder in front: see
[A host's own tab name](HOSTS-AND-FOLDERS.md#a-hosts-own-tab-name).

A change applies straight away, to tabs already open too, along with the window titles, the
open-console list and the cluster window. A tab you have renamed keeps its name. In
`gcm.conf`:

```ini
[options]
tab-name = [{type}] {folder}/{name}
```

Edit that with GCM closed. Sessions are still logged by the host's folder and name.

### The whole title in a status bar

A tab's label is cut at 30 characters, and the tab's tooltip gives the rest. A status bar
gives it too, always in view: tick **Show the tab's whole title in a status bar** in
Preferences. It is off by default, as it takes a line of every window.

Each window has a bar of its own, under its consoles, and the main window's and each
console window's bar shows the whole label of the tab that window shows, past the cut. It
follows the tab you switch to, the pane the keyboard is in, the title a program sets and a
rename. The main window's bar follows these whether or not **Dynamic title** is on. A title
wider than the window is cut at the window's edge, and the bar's tooltip gives it whole. A
change applies straight away, to windows already open too. In `gcm.conf`:

```ini
[options]
status-bar = true
```

Edit that with GCM closed.

### The window's title

**Title**, on the General tab of Preferences, is what the title of the main window and of a
[console window](#a-console-in-a-window-of-its-own) starts with: `Gnome Connection Manager`
until you change it, and again where you leave it empty. A console window's title goes on
with the name of the tab it shows, as in `Gnome Connection Manager - web-01`. The main
window's does so only while **Dynamic title**, on the same tab, is ticked. Unticked, as it
is by default, the main window's title is **Title** alone, whichever tab it shows. A window
that shows no tab is titled **Title** alone, whether or not **Dynamic title** is ticked. A
change to either applies straight away, to windows already open too.

## Finding a console among many

Once the tabs stop fitting, the tab strip grows arrows and most of your sessions are off
screen. The **▾ button at the far right of the tab strip** lists all of them. It sits outside
the arrows, so it does not scroll away with the tabs. The same list is in the menu bar under
**Terminal → Open Consoles**.

```
◀ │ web-01 │ db-02: htop │ claude: gcm │ ▶ │ ▾
                                              │
   ┌──────────────────────────────────────────┘
   │ ● [ALT+1] web-01
   │   Production/eu/web-01
   │   [ALT+2] db-02: htop
   │   Production/eu/db-02
   │   [ALT+3] claude: gcm
   │   [ALT+4] deploy-runner        ← struck through: the session has exited
   │   CI/deploy-runner
```

Each row shows what the tab shows, including any title the program set — which is what tells
several sessions of the same tool apart. Under it, smaller and fainter, is where its host is
filed: its folders and name, as the tab's tooltip gives them. A host at the top level, such
as `claude` above, and the Local console have no second line. Choosing a row raises that
console and gives it the keyboard.

The list also carries state you would otherwise have to go looking for:

| Row | Means |
| --- | --- |
| Marked with a dot | The console that currently has the keyboard |
| **Bold** | Rang the bell and you have not looked at it yet |
| ~~Struck through~~ | The session behind it has exited |
| `[ALT+1]` … `[ALT+9]` | The key that jumps straight there, as you have it configured |
| A second line, smaller | The host's folders and name, where they say more than the row |

The keys are read from your `[shortcuts]` config, not hardcoded, so a rebound key shows the
key you actually use. They address a position *within one pane*, which is why the numbering
restarts under each heading once you have split the window — with a split, the list groups
consoles by pane and tells you which pane each one is in.

## A console in a window of its own

A console can leave the main window for a window of its own, to keep it on another monitor
or beside another program. Three ways move it out:

- **Move to New Window** in its tab's menu, or **View → Move to New Window** for the tab in
  use.
- `Ctrl+Shift+M`, the `console_window` shortcut.
- Dragging its tab off the tab strip and letting go outside every GCM window, on the
  desktop. Under X11 the window opens where you let go; under Wayland the desktop places
  it. Let go over another GCM window's console, or its tab strip, and the tab joins that
  window instead. Let go on the bar between two panes of a split, and no window opens for
  it: the bar is next to the places that take a tab. A tab of the main window stays where it
  was. One from a console window joins the main window's pane in use, as Move to Main Window
  puts it.

The console keeps its session, its tab's label and marks, and its log. Nothing reconnects.

A console window holds tabs as a pane does. Drag more tabs into it, or open them there:
**Clone** in it, a new local console from it, and a double-click on its tab strip all open
in it. It has no splits, so Split is not offered there. Its title is its tab's, whether or
not **Dynamic title** is set, since it has nothing else to show.

A shortcut pressed in a console window acts on its tab, never on the main window's.
**Find** (`Ctrl+Shift+L` by default) opens a search box at the top of the window, for its
own tabs, and `F11` makes it fill the screen. A tab there that [needs your
attention](#when-a-tab-needs-your-attention) flags this window in the taskbar, not the main
one.

To bring a console back:

- `Ctrl+Shift+M` again, or **Move to Main Window** in its tab's menu.
- Drag its tab into a tab strip in the main window, or let go over a console there.
- Drag its tab onto the bar between two panes of a split in the main window and let go
  there, which puts it in the pane in use.
- Close the window, which brings back every console in it. Closing it ends none of them:
  to end a session, close its tab.
- **View → Move All to Main Window**, or the toolbar button after Split Horizontal, Split
  Vertical and Unsplit, brings back every console in every console window at once, and ends
  none of them. Those buttons are icons without text: this one's tooltip reads "Move every
  console in a console window back into the main window".

Each one goes into the main window's pane in use, the one the keyboard is in or was last in.
A console window closes itself once its last tab has left, however it left.

With the [status bar](#the-whole-title-in-a-status-bar) on, each console window has one of its own, under its tab.

The [open-console list](#finding-a-console-among-many) shows consoles in console windows
too, under the headings Window 1, Window 2 and so on. The
[cluster window](#typing-into-several-consoles-at-once) lists them, and Preferences applies
to them as it does to the rest. Quitting GCM, by **File → Quit**, by `Ctrl+Q` with the
keyboard outside a console, or by closing the main window, ends every session in every
window. Closing the main window, **File → Quit** and `Ctrl+Q` outside a console all ask first when
**Confirm on exit** is set and a console is open, and count the consoles in every window.

## Typing into several consoles at once

**Servers → Cluster** (`Ctrl+Shift+U`) opens a window listing your open consoles, each by its
tab's name with the window it is in and where its host is filed under it. The window is
**Main window** or **Console window N**, numbered in the order the console windows are open,
and a console moved to another window is listed under it at once. The rest is as the
open-console list has it. Tick the
ones to type into, or use **Select all**, **Clear selection** and **Invert selection**. A
ticked console's tab is yellow while the window is open, its text dark whatever the theme,
and below a [tab colour](HOSTS-AND-FOLDERS.md#tab-colours) where it has one. A tab that
holds something other than a terminal is not listed.

Type into the box at the bottom and press Enter: the text goes to each ticked console,
followed by Enter. `Ctrl+Up` and `Ctrl+Down` bring back what you sent from the window,
until you close it.

For a password, such as the one `sudo` asks each host for, tick **Hide input** first. The
box becomes a single line that masks what you type, and what you send from it is not kept
for `Ctrl+Up` to bring back. The window opens with it unticked every time.

Hiding covers GCM's side only. Send a password at a prompt that hides it, as `sudo`'s
does. Typed at a shell prompt, the far end echoes it like any command.

**Snippets**, at the bottom left, lists your [snippets](#snippets) by folder. The one you
choose goes to each ticked console, with that console's own host's values in `{name}` and
the rest. A `{?Label}` is asked for once, for them all.

## When a tab needs your attention

A tab you are not watching can ask for your attention in three ways, and GCM shows each the
same way. The tab turns orange, its text dark whatever the theme, and below a
[tab colour](HOSTS-AND-FOLDERS.md#tab-colours) where it has one. The
[open-console list](#finding-a-console-among-many) shows its name in bold, and the window is
flagged in the taskbar if GCM is not the active window.

- **The bell.** A program rings it with `\a`. `codex` does when it finishes a turn, and a
  script can do it with `printf '\a'` once a long build or test run is over.
- **Output stopping.** The tab's screen kept changing while you were not watching, and has
  now been still for a few seconds. This is how you find out that an agent CLI in another
  tab has finished: of the four in [What agent CLIs do](#what-agent-clis-do), only `codex`
  rings the bell, but all four stop drawing once a turn is done.
- **The session ending.** The program in the tab exits, or its connection drops.

Not watching means GCM is not the active window, or the tab is not the one showing in its
pane. A tab you are looking at, in a window that has focus, is never marked, since there is
nothing to draw your attention to. Only output made while you are not watching counts
towards the second trigger, so typing a command and switching away does not mark the tab by
itself: the command has to go on printing after you have left. A single burst does not count
either, such as one line of a log: the output has to run for at least a second.

Each trigger has its own control on the General tab of Preferences:

| Preferences | Default | What it does |
|---|---|---|
| **Mark tab when the bell rings** | on | Marks the tab when a program rings the bell |
| **Mark tab when output stops for N seconds (0 disables)** | 5 | Marks the tab once output made while you were not watching has been still for this many seconds. 0 turns it off |
| **Mark tab when its session ends** | on | Marks the tab when its session ends while you are not watching |
| **Notify when a console needs attention** | off | Raises a desktop notification, *The session requires attention*, naming the tab, for all three. Only when GCM is not the active window |
| **Audible bell** | on | Lets the terminal make the sound |

In `gcm.conf`, with their defaults:

```ini
[options]
bell-mark-tab = 1
quiet-mark-seconds = 5
ended-mark-tab = 1
bell-notify = 0
bell-audible = 1
```

Edit those with GCM closed; through Preferences they apply straight away, in sessions
already open too. `bell-notify` keeps its name from when the bell was the only trigger.

Five seconds leaves room for a pause while a program is still working. The agent CLIs
measured redraw continuously while they work, and the longest pause between redraws was
under a second and a half. A program that stays silent for longer while still busy gets its
tab marked during that silence, and looking at the tab clears the mark.

A mark stays until you switch to that tab, so a marked tab can still be found in the
open-console list once it has scrolled off the tab strip. The tab that was showing while GCM
was in the background has nothing to switch to; a click in its terminal clears it.

The desktop notification needs a notification service to be running. Without one nothing
is raised, and GLib writes one warning (`GLib-GIO-WARNING`, `ServiceUnknown`) to the terminal
GCM was started from, at the first notification of the session and not again.
`GCM_TRACE=notifications` (see below) shows whether a service is present. WSLg, for
instance, has no notifications daemon, so
**Notify when a console needs attention** has no effect there and the tab mark is what you
have.

## When a session ends

A tab stays open when its session ends, because the program in it exits or its connection
drops. Its label is greyed and struck through, so that you can read how the session ended.
**Close console**, on the General tab of Preferences, can close the tab instead:

- **Never**, the default, keeps every tab.
- **Always** closes the tab however the session ended.
- **Only on clean exit** closes the tab when the session ended cleanly, and keeps it
  otherwise, to show what went wrong. A clean exit is an exit status of 0. `exit` typed at
  a shell prompt is one, and ssh failing to connect or losing its connection is not: ssh
  then exits with 255.

In `gcm.conf` this is `auto-close-tab`: 0 for Never, 1 for Always and 2 for Only on clean
exit. A change applies straight away, to sessions already open too, since it is read as a
session ends.

A program that cannot be started, as when `ssh` has gone by the time of **Reconnect**, ends
its session at once with status 127, which a shell gives for a command it cannot find, and
its tab shows why. **Only on clean exit** keeps it, as it does any session that failed.

With **Record the raw session** or **Let applications write to the clipboard (OSC 52)** on,
sessions run under a small relay process, and **Close console** reads the program's own exit
status all the same. A program that lets go of its terminal a moment before it exits, as an
SSH host with a stored password does when you log out, is given up to a second to exit. One
that is still running then is hung up, and a hangup is not a clean exit: its status is 129.

A tab that shows a remote desktop ends the same way, and
[VNC hosts](HOSTS-AND-FOLDERS.md#vnc-hosts) says when its end is a clean one.

## When a connection drops

GCM can reconnect a session whose connection was lost, from a network blip, a VPN
reconnecting or a server restarting. **Reconnect a dropped session N times (0 disables)**,
on the General tab of Preferences, sets how many attempts it makes. 0, the default, turns
it off. In `gcm.conf` it is `reconnect-attempts`.

Before each attempt, the tab counts down five seconds, `Reconnecting in 5 s, attempt 1
of 3. Press a key to stop.` A key typed into the tab stops it. Shift, Ctrl, Alt or Super
pressed alone does not, nor does one of GCM's shortcuts, which does what it always does.
**Reconnect** reconnects straight away instead. Each attempt is what **Reconnect** does:
the host's command before connecting runs again, the stored password is typed again, and
the session log carries on. The commands after login are not sent again.

Only a lost connection starts the attempts, never a session that ended:

- **SSH:** ssh exits with 255 for every failure, `~.` included, so GCM reads its last
  line. `Connection to … closed by remote host.` and `Timeout, server … not responding.`
  mean the connection was lost. `exit`, `~.`, and a program killed on the far end do not.
- **RDP:** FreeRDP's status for `Network disconnect!`. Closing its window does not.
- **Telnet** is never reconnected. telnet exits with 0 however its session ends, and a
  server that goes away prints what `exit` prints, so a lost connection cannot be told
  from an ended one.
- **VNC** is not reconnected.

While the attempts run, an attempt that fails to connect, as one does while the server is
still restarting, uses one up. A refused login or host key ends them, since trying again
cannot help. A session that stays up for 30 seconds before it drops again starts the
count over. **Close console** and the tab's mark wait for the last attempt: the tab
closes, or is marked for your attention, only once GCM gives up.

## Dropping files onto a terminal

Drag a file from a file manager onto a terminal and its path is inserted at the cursor,
shell-quoted. Drop several and you get a space-separated list.

```
/home/you/src/app.py '/home/you/my notes.txt'
```

Nothing is executed — no newline is appended, so the text sits at the prompt for you to
review, the same rule paste follows. Handy for `@`-referencing files in an AI CLI.

Non-file URLs are inserted as URLs rather than converted to paths. Dragged plain text goes
in exactly as it came, without quoting, since it is text rather than a path.

## Opening links from output

Ctrl+click a link in a terminal to open it. A link is any of:

- an address with its scheme, such as `https://`, `ftp://` or `sftp://`
- a host name starting `www` or `ftp` with no scheme, such as `www.example.com/page`,
  which opens over `http://`
- an email address, which opens as `mailto:`
- a hyperlink a program printed with OSC 8, which shows text of its own and opens the
  address behind it

GCM hands it to `xdg-open`, which opens it in the browser your desktop names, or its mail
client for an email address. If `xdg-open` is missing or reports a failure, GCM says so.

## Opening file:line from output

Compilers, linters, test runners and AI CLIs all print locations like
`src/app.py:42` or `src/app.py:42:7`. Ctrl+click one to open it in your editor.

Which editor is **Editor command** on the General tab of Preferences: a template in which
`{file}`, `{line}` and `{col}` are filled in. A change applies straight away, in
sessions already open too. In `gcm.conf`:

```ini
[options]
editor-command = code --goto {file}:{line}:{col}
```

Edit that with GCM closed. With no template set, GCM uses `$VISUAL`
or `$EDITOR` with the `+LINE` convention that vi, vim, nano and emacs understand, and
falls back to `xdg-open` — which cannot jump to a line.

GCM starts the editor itself, and no shell runs the template. Each word of it is one
argument of the editor, so `{file}` needs no quotes around it: a path with a space, an
apostrophe or a quote in it arrives whole. Quote a word of your own that has a space, such
as `'/opt/My Editor/ed'`, and write a brace twice, `{{` or `}}`, to pass one on. Where a
quote is not closed, or another name is in braces, GCM opens nothing and says so, with the
template it read. `$VISUAL` and `$EDITOR` are read the same way for a quote that is not
closed.

If you want a shell, to do something first, hand it the file and the line as arguments of
their own, `$1` and `$2`. With `{file}` written inside the script, a path with a space or a
quote in it would break the script's own quoting. This one starts the editor in the file's
folder:

```ini
[options]
editor-command = sh -c 'cd "$(dirname "$1")" && code --goto "$1:$2"' sh {file} {line}
```

Edit this one with GCM closed too.

Two deliberate limits:

- **Local sessions only.** A path printed by a remote host does not exist on your machine,
  so Ctrl+click does nothing in an SSH session rather than opening the wrong file.
- **The name needs an extension.** `src/app.py:42` matches; `Makefile:12` does not. Without
  that requirement, ordinary output like `host:22` would be treated as a file.

Relative paths resolve against the terminal's working directory, taken from OSC 7 if your
shell emits it and otherwise read from the running process — so plain `cd` is tracked with
no shell configuration.

## Font zoom

`Ctrl+scroll` zooms, as do `Ctrl+=` and `Ctrl+-`. `Ctrl+0` returns to normal size.

Zoom applies to **one terminal**, not the whole application, so a wide log in one tab does
not shrink the shell in the next. The scale is limited to 0.25x–4.0x and is not saved
across restarts. To change the font itself, use Preferences: a change applies straight
away, in consoles already open too, and each keeps its zoom.

## Scrollback

Set how many lines the scrollback buffer holds with **Buffer size** on the General tab of
Preferences, from 1 to 1,000,000. A change applies straight away, in sessions already open
too. Shrinking it below what a session holds drops that session's oldest lines at once,
and raising it again does not bring them back. In `gcm.conf`, with its default:

```ini
[options]
buffer-lines = 10000
```

Edit that with GCM closed.

Depth costs very little memory — the buffer is paged out to a compressed temporary file
rather than held in RAM, so raising it further is cheap. It applies to the primary screen
only, for the reason described above.

## Keyboard shortcuts

Every shortcut below is user-configurable under `[shortcuts]` in `gcm.conf`, or
through the shortcut editor on the **Shortcuts** tab of Preferences.

A key typed into a console belongs to its program, except the keys below. With these
defaults GCM takes no Ctrl+letter key from the program in a console: `Ctrl+S` and `Ctrl+F`
reach it, and so do `Ctrl+E`, `Ctrl+R` and `Ctrl+Q`, which are GCM's own commands, acting
when the keyboard is anywhere else (see [Terminal shortcuts versus application
accelerators](#terminal-shortcuts-versus-application-accelerators)).

| Default | Command | Also in a menu |
|---|---|---|
| `Ctrl+Shift+C` | `copy` | yes |
| `Ctrl+Shift+V` | `paste` | yes |
| `Ctrl+Shift+A` | `copy_all` | yes |
| `Ctrl+Shift+S` | `save` | no |
| `Ctrl+Shift+L` | `find` | yes |
| `Ctrl+Shift+G` | `find_next` | yes |
| `Ctrl+Shift+B` | `find_back` | yes |
| `Ctrl+Tab` | `console_next` | yes |
| `Ctrl+Shift+Tab` | `console_previous` | yes |
| `Ctrl+Shift+W` | `console_close` | yes |
| `Ctrl+Shift+R` | `console_reconnect` | yes |
| `Ctrl+Shift+M` | `console_window` | yes |
| `Ctrl+Return` | `connect` | yes |
| `Ctrl+Shift+K` | `reset` | yes |
| `Ctrl+Shift+D` | `clone` | yes |
| `Ctrl+Shift+N` | `new_local` | yes |
| `F11` | `fullscreen` | yes |
| `Ctrl+Shift+F` | `view_buffer` | yes |
| `Ctrl+=` | `zoom_in` | yes |
| `Ctrl+-` | `zoom_out` | yes |
| `Ctrl+0` | `zoom_reset` | yes |
| `Ctrl+Shift+P` | `snippets` | yes |
| `Alt+1`–`Alt+9` | `console_1`–`console_9` | no |

To rebind, give the command its new key. The command goes on the left, the key on the
right:

```ini
[shortcuts]
copy_all = CTRL+SHIFT+Y
```

GCM writes `[shortcuts]` every time it saves, and closing the window is a save. So edit it
with GCM closed, or use Preferences: a key you edit while GCM runs is kept only where GCM has
not changed that command's key itself since it read the file.

If a shortcut appears to do nothing, check whether your desktop or OS claims that
combination first — a global hotkey is consumed before GCM ever sees the key, and
`Ctrl+Shift+<letter>` combinations are a common source of this. Rebinding to a free
combination is the fix.

### Keys that moved, and a command with no key

Six commands had Ctrl+letter keys that a shell reads, and took them from the program in
the console: `Ctrl+S` opened Save as, and never reached it. They are on Ctrl+Shift now,
where a program cannot tell the key from the Ctrl+letter one, so it loses nothing it would
have had:

| Command | Was | Is now |
|---|---|---|
| `save` | `Ctrl+S` | `Ctrl+Shift+S` |
| `find` | `Ctrl+F` | `Ctrl+Shift+L` |
| `find_next` | `Ctrl+G` | `Ctrl+Shift+G` |
| `find_back` | `Ctrl+H` | `Ctrl+Shift+B` |
| `console_close` | `Ctrl+W` | `Ctrl+Shift+W` |
| `console_reconnect` | `Ctrl+N` | `Ctrl+Shift+R` |

Only a `gcm.conf` with no line for a command takes its new key. GCM writes the key of every
command each time it saves, so a configuration it has saved keeps the keys it has, and
nothing is moved for you. To take the new keys, set each on the **Shortcuts** tab of
Preferences, or give `[shortcuts]` these lines, with GCM closed:

```ini
[shortcuts]
save = CTRL+SHIFT+S
find = CTRL+SHIFT+L
find_next = CTRL+SHIFT+G
find_back = CTRL+SHIFT+B
console_close = CTRL+SHIFT+W
console_reconnect = CTRL+SHIFT+R
```

To keep the old keys in a `gcm.conf` that does not name them, as one written by hand may
not, name them the same way:

```ini
[shortcuts]
save = CTRL+S
find = CTRL+F
find_next = CTRL+G
find_back = CTRL+H
console_close = CTRL+W
console_reconnect = CTRL+N
```

A command given one of those takes the key from the program in a console again.

To leave a command without a key, edit its **Shortcut** on the Shortcuts tab of
Preferences: press `Backspace` or `Delete`, then `Enter`, and choose OK. A key that types a
character, such as a letter, needs Ctrl, Alt or Super with it there, as for a [snippet's
key](#snippets), since bound alone it would be taken from every console. `Enter`, `Tab` and
`Escape` keep their usual jobs there. The command is written with nothing after the `=`:

```ini
[shortcuts]
save =
```

A line with nothing after the `=` leaves the command without a key, and stays so across a
restart. A command with no line at all takes its default, so the line is how a command
stays without one. `Ctrl+Shift+S` is also the fixed accelerator of **File → Save Buffer**,
so it opens Save Buffer whether `save` has that key, another, or none.

### Sending a custom sequence for a key

Terminals encode keys the traditional way, which loses modifiers on some of them. `Shift+Enter`
reaches a program as exactly the same byte as `Enter`, so an application cannot offer
"Shift+Enter for a newline, Enter to submit" — the two are indistinguishable.

Bind the combination to the bytes you want instead:

```ini
[keys]
SHIFT+RETURN = \n
ALT+RETURN = \x1b\r
```

Key names are spelled as in `[shortcuts]`, but here the key goes on the left, where
`[shortcuts]` puts the command. Values may use `\n`, `\r`, `\t` and `\xNN` escapes.

GCM reads `[keys]` only when it starts. Its saves keep the section as they find it in the
file, so you can edit it while GCM runs, and the change takes effect at the next start. A
save does rewrite the section's layout: key names come back in lower case, which GCM reads
the same way, and comments are dropped.

Which sequence an application wants varies, so there is no useful default — `\n` is the
common choice for "newline rather than submit", but check what yours expects.

A combination already used by a shortcut, or by one of the four [application accelerators
that act wherever the keyboard
is](#terminal-shortcuts-versus-application-accelerators), is **refused**, with a line in
the log saying so. Those keys never reach the terminal, so a binding on one would appear to
do nothing. A sequence on one of the six keys a console is given first, `Ctrl+Q` and the
rest, is sent in a console, and the key acts as it does everywhere else with the keyboard
outside one. A shortcut also wins if you later rebind one onto a key that had a custom
sequence.

### Terminal shortcuts versus application accelerators

Commands in the table above are *terminal* shortcuts: they are read from your config and,
where the command also appears in a menu, the menu's accelerator is derived from the same
value. Rebinding a command therefore moves its menu accelerator too, and the two can never
disagree.

A few application-level commands carry fixed accelerators that are not part of
`[shortcuts]`, because they are not terminal commands. Four of them act wherever the
keyboard is:

| Accelerator | Command |
|---|---|
| `Ctrl+Shift+H` | Add host |
| `Ctrl+,` | Preferences |
| `Ctrl+Shift+U` | Cluster mode |
| `Ctrl+Shift+S` | Save buffer |

The other six are keys a program reads. With the keyboard in a console they go to its
program, and the command waits for the keyboard to be somewhere else, in the server tree
or in the search box. A menu reaches each from anywhere:

| Accelerator | Command | Menu |
|---|---|---|
| `Ctrl+Q` | Quit | **File → Quit** |
| `Ctrl+R` | Refresh host list | **Servers → Refresh** |
| `Ctrl+E` | Edit host | **Servers → Edit Host** |
| `F1` | About | **Help → About** |
| `F9` | Show or hide the server panel | **View → Show Panel** |
| `Shift+F9` | Show or hide the toolbar | **View → Show Toolbar** |

So `Ctrl+Q` quits GCM with the keyboard in the server tree, not in a console, where it is
the program's: use **File → Quit** there. A console whose program has ended has none to read them,
so there they act as they do outside a console. With the panel hidden and
the keyboard in a console, `F9` no longer shows it again: **View → Show Panel** does.

Avoid rebinding a terminal shortcut onto one of the first four. Window accelerators are
dispatched before the focused terminal sees the key, so the application command would win
and the terminal binding would never fire. Onto one of the six, the terminal shortcut acts
with the keyboard in a console, and the application command with it anywhere else.

### Prefix keys: tmux, screen and agent CLIs

Some programs take a command in two keys: a prefix, then the command's key. tmux's prefix
is `Ctrl+B` and screen's is `Ctrl+A`. The second key can be any key, one of GCM's shortcuts
among them, such as `Ctrl+Shift+S` or `F11`, and GCM would take it before the program saw it.

Name the prefix keys and GCM gives the console the key after one, whatever it is, with its
shortcuts and accelerators skipped. That is the next key only: a modifier pressed alone does
not count, and the key after it is GCM's again. The prefix key itself goes to the program
as any key does. No prefix key is set until you set one, so a configuration from before
this behaves as it did.

In Preferences, the Shortcuts tab has **Prefix keys**: tick tmux's `Ctrl+B`, screen's `Ctrl+A`
or Emacs's `Ctrl+X`, and give any other key in **Other keys** by pressing it there
(Backspace clears the field, and a key that types a character counts, as tmux's
backtick does). They are saved as `prefix-keys` under `[options]`, comma-separated, as
`CTRL+B,CTRL+A`. A host can have prefix keys of its own, in **Prefix keys** on the host
dialog's Terminal tab: they add to Preferences', so a host that runs screen can name
`Ctrl+A` and every other console keeps `Ctrl+B` alone.

The pass is a console's, and a console whose program has ended has none.

## Snippets

A snippet is text GCM types into a console for you: a command you run often, a query, a
long path. The terminal menu and the menubar's Edit menu each have a **Snippets**
submenu, which lists them by name, in their folders, and sends the one chosen to the tab
the menu is for. A snippet with a key is sent by the key too, to the tab you are typing
in. The cluster window sends one to
[several consoles at once](#typing-into-several-consoles-at-once).

**Find Snippet…**, at the top of both submenus and on `Ctrl+Shift+P`, finds one by
typing. Every word typed must be in a snippet's name, folder, description or text. Up
and Down move through what it found, and Enter sends the one chosen, which is the first
found until another is. A double-click sends the one clicked, and Escape closes it. While
it is open, what you type goes to it rather than to a console.

They are made on the **Snippets** tab of Preferences. The list on the left shows them by
folder: **Add** makes one in the folder chosen, or in the chosen snippet's folder, and
**Delete** deletes the snippet chosen. On the right are the chosen snippet's:

- **Name**, how the menus list it. Left empty, it is the text's first line.
- **Folder**, a path such as `ops/storage`, which files it in a submenu two deep.
- **Key**, which sends it: press the key in the field. A key that types a character, such
  as a letter or Enter, needs Ctrl, Alt or Super with it, since bound alone it would be
  taken from every console. Backspace leaves the snippet without a key.
- **Description**, which the search reads as well.
- **Text**, which is typed as written, so a snippet meant to run ends with a new line.

**OK** keeps the changes, and **Cancel** drops them. A snippet without text is not kept.

A snippet can name values of the host of the tab it is sent to, filled in as it is sent:

| Placeholder | Is |
|---|---|
| `{name}` | the host's name |
| `{address}` | its address |
| `{port}` | its port |
| `{user}` | its user |
| `{group}` | the folder it is in, as a path, such as `ops/web` |
| `{folder}` | the folder it is in alone, such as `web`, and nothing at the top level |
| `{type}` | its type, such as `ssh` |

They are typed as they are, not quoted for a shell, since what runs in the tab need not
be one. A local tab's host is named `local`, with no address. `{?Label}` asks for a value
as the snippet is sent, showing `Label`: each label once however often it appears, all
before anything is typed, and **Cancel** sends nothing. Anything else in braces, such as
`awk '{print $1}'`, is typed as written.

In `gcm.conf` each snippet is a record of its own:

```ini
[snippet 5e1ec7ed]
name = Disk usage
text = "df -h {?Mount}\n"
key = F8
folder = ops/storage
description = free space on a mount
```

`text` is a JSON string, so a new line is `\n` and a backslash `\\`. Only `text` is
needed.

### Where custom commands went

Custom commands are snippets now. GCM kept them in `[shortcuts]`, as `shortcutN` and
`commandN` pairs: a command only with a key, listed by its first 30 characters, and made
in a table under **Custom Commands** on the Shortcuts tab of Preferences. GCM takes each
pair up as it starts, with its key and its text, named by its first line, and its next
save writes it as a record like the one above. A save writes each snippet that has a key
back as a pair as well, so that an older GCM still has it.

## What agent CLIs do

Terminal behaviour varies more than it looks, and it decides whether you need `Shift` to
select. Measured directly from the escape sequences each tool emits — the first three
columns at startup, OSC 52 when the tool is asked to copy:

| | Alternate screen | Mouse tracking | Bracketed paste | OSC 52 |
|---|---|---|---|---|
| Claude Code | yes | **yes** | yes | no |
| `copilot` | yes | **yes** | yes | **yes** |
| `agy` | yes | no | yes | no |
| `codex` | no | no | yes | no |

What this means in practice:

- **Claude Code** is the one that takes the mouse. Plain dragging goes to the application;
  hold `Shift` to select. Copy All returns the visible screen only, since it is on the
  alternate screen.
- **`copilot`** takes the mouse the same way, and more of it — any-event tracking, so even
  moving the pointer across the window is reported. `Shift` to select. It is also the only
  one of the four that uses OSC 52, on its `/copy` command, so it is the case the
  [OSC 52 preference](#letting-applications-set-the-clipboard-osc-52) exists for.
- **`agy`** runs full-screen but leaves the mouse alone, so dragging selects normally.
  Copy All is still limited to the visible screen.
- **`codex`** stays on the primary screen and leaves the mouse alone. Selection, scrollback
  and Copy All all behave as they do at a shell prompt.

All four enable bracketed paste, so multi-line pastes arrive framed rather than being
executed line by line.

A status line with emoji, such as Claude Code's, shows boxes where no installed font has
them. On WSL's Ubuntu none does until you install one, as
[Emoji in a console](WSL-SETUP.md#emoji-in-a-console) describes.

When a turn ends, only `codex` rings the bell. All four stop drawing as soon as they are
done, though, and that is what **Mark tab when output stops for N seconds** watches for. An
agent working in a tab you are not looking at marks the tab when it finishes (see
[When a tab needs your attention](#when-a-tab-needs-your-attention)). This was measured
with Claude Code 2.1.283, `codex` 0.149.0, `agy` 1.1.19 and `copilot` 1.0.80, one short
turn each.

### When `copilot /copy` reports a clipboard failure

Under WSLg, `/copy` prints an error that names a Wayland protocol and looks like a
terminal fault:

```
✗ Failed to copy to clipboard: Error: Failed to set text: Failed to write clipboard
  content: A required Wayland protocol (ext-data-control, or wlr-data-control version 1)
  is not supported by the compositor
```

**Turn on [OSC 52](#letting-applications-set-the-clipboard-osc-52) and the copy works
anyway.** Copilot tries several backends in order — OSC 52, `clip.exe` on WSL, `wl-copy`,
`xclip`, then a native module — and the OSC 52 write is the *first* of them, gated only
on stdout being a terminal. It has already happened by the time the message appears.
What failed is the last attempt in the chain, and the message is about that one.

The reason the last attempt cannot succeed is that copilot only reaches for `xclip` when
`DISPLAY` is set and `WAYLAND_DISPLAY` is not. WSLg sets both, so it skips the one backend
that works there and commits to Wayland's data-control protocol — which WSLg's compositor
does not implement. Neither `ext_data_control_manager_v1` nor `zwlr_data_control_manager_v1`
appears among the globals it advertises.

To silence the error as well as work around it, hide the Wayland display from copilot
alone:

```sh
env -u WAYLAND_DISPLAY copilot
```

It then uses X11 through XWayland and the native write succeeds. Do not unset the variable
globally — other applications need it.

## A host's commands after login

The commands on an SSH host's **Commands** tab go once its session has started: once ssh
has logged in, and the server has printed nothing for a moment, as after its prompt. GCM
sees the start in how ssh reads its terminal, which ssh changes as its session begins.
Until then the commands wait for the login, a host key question, a password and a
passphrase included. They used to be typed 3 seconds after ssh started, and a login
still asking something then took them for its answer.

What you type before they go waits for them, and is typed after them, as you typed it.
It does not show until then. These go at once:

- An answer to a question the login shows: the host key question, a password prompt, or
  a server's own, such as a passcode. GCM takes the login to be asking while there is
  text before the cursor on its line, where a question leaves it.
- A key with Ctrl, such as Ctrl+C to stop connecting.
- Shift with Page Up, Page Down, Home or End, and Ctrl+Shift with Up or Down, which scroll
  the tab.
- A paste, a snippet, a key from the `[keys]` section, and what the cluster window sends.

Once the session has started, all you type waits for the commands, Ctrl+C too. They go
no more than 2 seconds after it starts.

A line `##D=<milliseconds>` among the commands waits that long before the lines after
it, and what you type waits for the last of them.

GCM stops waiting 20 seconds after ssh started, or after the login last asked something,
and types the commands then, with what you typed after them. A session without a
terminal of its own, as `-T` among the host's **Extra arguments** makes it, never shows
its start, so its commands go then. One that shows a prompt anyway, as a shell run with
`-i` does, looks like a login still asking: what you type at the prompt goes at once,
and the commands wait for as long as it shows, with what you typed before it.

A Telnet host's commands, and a command host's, are still typed 3 seconds after the
connection starts, or after 0.7 seconds for a host with no address, such as one that
opens a local shell. GCM cannot see their sessions start, and holds nothing you type into
them. Where it cannot find ssh among the tab's processes, it types an SSH host's commands
after 3 seconds too, with what you typed after them.

**Reconnect** does not send them again, and what you typed before it goes with the
session it replaced.

## A host's first connection

The first time you connect to an SSH host, ssh shows the fingerprint of the host's key
and asks whether to trust it. The answer is yours, for a host with a stored password as
for one without. GCM types the password only once you have answered `yes` or pasted the
fingerprint, and `no` ends the connection. Compare the fingerprint with one you got from
the server's administrator before you answer: GCM sends the stored password to whichever
server you trust.

To have new keys trusted without the question, add `-o StrictHostKeyChecking=accept-new`
to the host's **Extra arguments**. ssh then trusts a host it has not seen before, and still
refuses one whose key has changed.

A host's commands after login wait for your answer, and for the session to start: see
[A host's commands after login](#a-hosts-commands-after-login).

An RDP host's first connection asks too. FreeRDP shows the server's certificate and asks
`Do you trust the above certificate? (Y/T/N)`: `Y` trusts it from then on, `T` for this
connection only, and `N` ends the connection. That answer is yours as well, and GCM types
a stored password only after it. FreeRDP asks again, after a warning, when the certificate
names another host or differs from the one you trusted.

## When ssh does not ask for the stored password

For a host with a stored password, GCM types the password when ssh asks for it, and
nothing you type into the tab before then becomes part of it. It types the password once,
and only while ssh is really asking: ssh hides what is typed while it reads a password,
and its question is the last line shown. GCM never types the user name for an SSH host,
as ssh has it from the host's **User**. If the password is wrong, ssh asks again, and that
question is yours.

ssh need not ask: it tries your keys first, from `~/.ssh` or an agent, and logs in with
one the server accepts. The tab is then yours as soon as the server prints its first
line, or about a second after the session starts where it prints none, and the host's
commands after login run.

ssh can also ask something else first, such as the passphrase of a key that no agent
holds. GCM does not answer that, and the question is yours one to two seconds after it
shows. So is the rest of the login: if ssh asks for the password after it, type that too.

A question that shows what you type looks to GCM like ssh still connecting, and GCM goes
on waiting for the password. For a host that asks one, leave the password out, and ssh
asks you for everything itself.

### A host reached through a jump host

With `ProxyJump` in your ssh configuration, or `-J` among the host's **Extra arguments**,
ssh connects to the jump host first, through a second ssh of its own, and where that host
asks for a password, the question is that program's. It is yours: type the password and
press Enter. GCM answers when the ssh it started asks, and types the stored password at
the question for the host itself, after yours. It leaves a question of a program ssh
started, such as a jump host's, to you.

The stored password is the host's own. If you stored the jump host's password instead, as
the host itself takes a key, GCM no longer types it, and the jump host asks you at each
login. A key for the jump host, in `~/.ssh` or in an agent, avoids the question.

### A Telnet host

Telnet's terminal shows a password being read only when the server asks the client to
stop echoing, which a device need not do, so GCM goes by the text: it types the user
name at a `login:` or `Username:` question, and the password at a `Password:` question,
each once, and only where the question is the last line shown. A device that asks for the
password alone gets it. A second question for the user name is yours, as is any question
GCM does not know, such as `Login:` with a capital, once 20 seconds have passed with
nothing it knows.

## Reporting a drag or menu problem

If a tab drag misbehaves, a menu opens in the wrong place, or a key, a link, a saved setting
or a desktop notification does not do what it should, GCM can write what it did to a
file. Start it from a terminal with the area named, reproduce the problem, quit GCM, and
attach `gcm-trace.log` to the report:

```bash
GCM_TRACE=drag gnome-connection-manager 2> gcm-trace.log
GCM_TRACE=menu gnome-connection-manager 2> gcm-trace.log
```

The other areas are `keys`, `actions`, `links`, `config` and `notifications`, or `all`.

The file lists the steps with their times, the tabs by the names of their hosts, and facts
about the display, such as the scale and the font. It holds no password, key you typed, search, menu entry,
setting's value or console text, so read it once before you attach it.

## When GCM will not start

GCM refuses to start on a `gcm.conf` it cannot read in full, and says so:

> **GCM could not read its configuration file, so it has not started.**
>
> Source contains parsing errors: '/home/you/.config/gcm/gcm.conf'
> &nbsp;&nbsp;&nbsp;&nbsp;[line  3]: 'this line has no equals sign'
>
> Nothing has been changed. Correct the file, or move it aside to start with an empty
> configuration.

It refuses on purpose. Starting with an empty tree is the worse outcome: GCM writes its
host list to that file whenever the window closes, so an empty start would write the
empty tree over whatever the file still held. Nothing has been changed when you see this
message, and correcting the offending line — or moving the file aside and starting fresh —
is all that is needed.

GCM reads `gcm.conf` as UTF-8 and saves it so, whatever the locale; a file that is not valid
UTF-8 as a whole is read in the locale's encoding instead, as an older GCM saved it under a
locale that is not UTF-8, and where neither reads it GCM refuses it as above and names the
line of the first byte that is not UTF-8.

With no display the same text goes to standard error instead of a dialog, because a modal
dialog nobody can click is a hang rather than a message.

The other refusal is the configuration directory itself: **GCM could not create its
configuration directory, so it has not started.** That means the path is not writable, or
something that is not a directory is in the way.

### What it does not refuse

| In the file | What happens |
|---|---|
| The same section twice, from two copies merged by hand | Read. Each repeat is kept as an entry of its own, an exact duplicate is dropped, and a line on standard error says how many of each |
| A value that cannot be read, such as `buffer-lines = lots` | That one setting stays at its default and the line is left as written. A notice lists them once the window is up |
| A host that cannot be read, such as one with no `pass` line or a word for `backspace-key` | The host is left out of the server tree and its section stays in the file, with every option as written, after the others and under the next free number. A notice names each once the window is up. It is not in an export, and correcting it in the file with GCM closed brings it back |
| A stored password that cannot be read, as when the key or login name it was stored under is no longer there, or its text is damaged | The host is in the server tree and connects without a stored password. Its `pass` line stays as written, and a notice names the hosts once the window is up. See [below](#a-stored-password-gcm-cannot-read) |
| `[keys]`, or any section GCM does not know | Carried across every save untouched |
| A line in a host's section that GCM does not know, such as one a newer GCM wrote | Kept with the host through a save, an edit in its dialog, **Duplicate Host**, an export and an import. The dialog does not show it |
| A connection type that GCM does not know, such as `type = serial`, or a choice it does not offer, such as `rdp.display = span` | The host opens as a Telnet host does, or as a local shell where it has no address, and a choice opens with its default. The value is kept: the host's dialog shows it as an entry of its own, selected, and **OK** saves it until you choose another |

A save starts from the file as it is on disk rather than from memory, which is what lets
a `[keys]` block you wrote by hand survive, and what another GCM saved
([Two GCMs at once](HOSTS-AND-FOLDERS.md#two-gcms-at-once)). If the file cannot be read at that moment, GCM
renames it `gcm.conf.unreadable-<YYYYMMDD-HHMMSS>` and writes a new one beside it, rather
than writing over something it could not understand.

### The key file

GCM encrypts each stored password with your login name and the key in `.gcm.key`, a hidden
file beside `gcm.conf`. It makes that file when it starts and finds none, whatever `gcm.conf`
holds or lacks, and never writes to one that is there. So moving `gcm.conf` aside and putting
it back leaves the key as it was, and its passwords are read again. A new key is written in
one piece, so a full disk leaves no half of one, and where two GCMs start together the second
takes the first's key. GCM saves both files, `gcm.conf` and the key file, for you alone
(mode 0600).

A password stored while there was no key file is read all the same, and the next save stores
it under the key.

Where the key file is there but gives no key, GCM says so once its window is up. That is a
file it may not read, an empty one, one that is not text, a folder of that name, or a link to
a file that is not there:

> **GCM cannot use its key file, so it cannot store passwords.**
>
> /home/you/.config/gcm/.gcm.key
> Permission denied
>
> Each password in gcm.conf stays as it is, and GCM connects without those it cannot read. A
> password you type works until GCM closes.
>
> Close GCM, then correct the file, such as its permissions. If it is empty or is not a key,
> move it away instead: GCM makes a new key when it starts.

An empty file holds no key, but GCM does not write into a key file that is there, so move it
away. GCM reads the key file only as it starts: put it right with GCM closed, then start GCM
again.

In a folder GCM may not write to, or on a full disk, it can make no key. It says nothing at
the start then: the next save says why it fails, as
[below](#when-gcm-cannot-save-its-configuration) says, and passwords can be stored once the
folder can be written to.

### A stored password GCM cannot read

`gcm.conf` holds each host's password encrypted, and GCM reads it with your login name and
the key in [`.gcm.key`](#the-key-file), a hidden file beside it. A password stored under a key
or login name that is no longer there cannot be read. That is every password in the file when
it is copied or restored without the `.gcm.key` it was saved with, since GCM then makes a new
key, or when GCM starts under another login name. GCM says so once the window is up and names
the hosts, the first ten and how many more. A host that never had a password can be among
them, since GCM encrypts an empty one as well.

Until you do something about it, GCM connects to such a host as to one without a stored
password, and every save writes the stored text back as it was. So if you still have the
`.gcm.key` the file was saved with, such as the one on the computer it was copied from,
close GCM and put it in place of the new one: the next start reads the passwords stored
under it again. It does not read those stored under the new key, so type those again.

If that key is gone, type the password again in the host's dialog, which has a box under
**Password** for such a host alone: **Keep the unreadable password**. While it is ticked,
**OK** keeps the stored text. Typing a password replaces it, spaces alone counting as one,
and unticking the box says that the host has none. For many hosts at once, close GCM and
empty their `pass` lines in `gcm.conf`, which says the same.

Passwords saved by GCM 1.2.0 and 1.2.1 are read, and the next save writes them as GCM
does now. Two kinds are kept and named as above instead: a password with a control
character in it, such as a tab, and a password that reads as UTF-8 taken for Latin-1
text, such as `Ã±` for `ñ`, or as that with its last byte cut off. That is how 1.2.0 read
back a password with letters outside ASCII that another GCM had saved, and what its host
dialog then saved, so GCM cannot tell it from one typed so.

### When GCM cannot save its configuration

GCM saves `gcm.conf` when you add, change, move or delete a host or a folder, when you import
hosts, and at **OK** in Preferences. Where it cannot, as on a full disk or in a folder it may
not write to, it says so, with the file and the reason:

> **GCM could not save its configuration.**
>
> /home/you/.config/gcm/gcm.conf
> [Errno 28] No space left on device
>
> Your changes are lost when GCM closes unless a later save works. GCM saves everything again
> at your next change and when you quit.

The file stays as the last save that worked left it, and what you changed stays in the window.
So free some space, or put the folder's permissions right, then change something else or quit:
that save writes everything, the change that could not be saved included.

**File → Quit**, and `Ctrl+Q` with the keyboard outside a console, save too. Where that save
fails, GCM asks whether to quit anyway before it ends any session, and **Cancel** leaves
everything as it was. Closing the main window does not ask, since at the end of a desktop
session there may be nobody to answer: GCM closes, and the reason goes to standard error.

### Finding out which directory is in use

There are two possible locations — see the top of this page — and `GCM_LOG_LEVEL=DEBUG`
names the one in use on the first line it prints:

```console
$ GCM_LOG_LEVEL=DEBUG gnome-connection-manager
... DEBUG gnome_connection_manager: configuration directory /home/you/.config/gcm (new), pre-XDG location /home/you/.gcm
```

The word in brackets says which rule chose it: `xdg` for `~/.config/gcm` because it was
already there, `legacy` for `~/.gcm` because it was, and `new` for a first run that
created one.

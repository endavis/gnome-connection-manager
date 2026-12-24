# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

This file starts at the migration to
[pyproject-template](https://github.com/endavis/pyproject-template); earlier history is in
the git log.

## [Unreleased]

## [3.0.0] - 2026-12-24

**Before you update, if you reach hosts through a jump host:** GCM no longer answers a jump host's
password question with the host's stored password, so you are asked for it at each login. Mounting
files through a jump host that asks for a password needs a key. A key for the jump host, in
`~/.ssh` or in an agent, settles both (#677, #687).

### Added
- **Open Log Folder** opens the folder a host's session logs are in, in the file manager.
  Right-click the host in the server tree, or select it and use the **Servers** menu. Where the
  host has no logs yet, GCM says where it looked, and how to turn logging on if it is off (#591).
- **Each release now comes with a `.deb` and an `.rpm`,** on the repository's Releases page, so
  neither has to be built any more. They are published only after both have been installed, and
  GCM started from them, on Ubuntu 24.04 and 26.04 and on Fedora 44 and 45. The install line is
  tested the same way (#563).
- **`doit docs_screenshot`** writes the README's screenshot, `docs/images/screenshot.png`, from the
  checkout: GCM on an Xvfb of its own, under a scratch HOME in English, with a seeded tree of
  hosts and four tabs, whose consoles show the checkout's `git log` and `git status -sb`. The
  file is replaced only after a run that exited 0 in time, printed no traceback and wrote a
  1180x700 PNG, and `--out` writes it elsewhere. The steps were a script on
  `docs/PROBING.md` to run by hand (#494, #546).
- **CI now leaves what `doit ci_timings` and the `ci-triage` skill read.** For developers only.
  The `test`, `lint` and `docs` jobs each log `uv cache hit: true`, `false` or `unknown` after
  `setup-uv`, so a slow install can be told from a cold cache. The `test` job writes a JUnit
  report, lists the failed and the slowest tests on the run's page, and uploads the report as
  the `junit-test` artifact, kept 14 days, whether the tests passed or not. So
  `doit ci_timings --run=<new> --compare=<old> --tests` has per-test times for GCM's runs (#608).
- **`doit template_record`** says what GCM's record of the template's files lacks. For developers
  only. `.config/pyproject_template/differences.toml` now names each file of pyproject-template
  that GCM changed on purpose, with what differs and why, and each one it has not taken. A test
  holds it to the tree without the network, and fails on a vendored file changed with no entry and
  on an entry that no longer holds. The task, run once a sync is marked, downloads the template at
  the recorded commit, writes the ids the test compares with, and lists what to correct (#633).
- **`python3 tools/packages.py <the .deb> <the .rpm>` now also checks the files each package
  holds.** For developers only. CI's `package` job checked what the two packages declare and
  never what they contain, so #545, which left `ui/icon.png` out of both, got through it. The
  command now asks for every file git tracks under `data/`, every module of
  `src/gnome_connection_manager/`, a compiled catalog for each locale source in `lang/`, each
  command of `pyproject.toml` in `/usr/bin`, and the desktop entry with its icon, each where GCM
  looks for it, and for every script to be executable by every user. It reports any other file
  that nothing in the tree explains, such as a `__pycache__` in the data folder or a file in
  `/usr/local`, and every line it prints names the package, `deb` or `rpm`. It needs a git
  checkout, and CI's `package` job runs it. Built in Ubuntu 24.04 with fpm 1.18.0, both real
  packages pass it, and taking `cp data/ui/icon.png` out of the Makefile's `install` recipe makes
  it fail both, naming the file (#626).

### Changed
- **`gcm.conf` is now saved for you alone (mode 0600), as the key file is, and a configuration
  folder GCM makes has mode 0700.** A `gcm.conf` that is there takes the mode at its next save,
  a copy GCM sets aside because it cannot read the file has the mode too, and a folder that is
  there keeps the mode it has (#616).
- **Every doit task is renamed `<target>_<action>`**, with no aliases, as pyproject-template's
  ADR-9033 does for its own (#589). For developers only: GCM's command line and its files
  are unchanged. The template's tasks follow its migration table: `check` is `code_check`,
  `test` is `code_test`, `lint` is `code_lint`, `type_check` is `code_type_check`, `issue`
  is `issue_create`, `pr` is `pr_create`, `worktree` is `worktree_create`, `audit` is
  `deps_audit`, and the rest are in
  `docs/decisions/9033-doit-task-names-lead-with-the-target-they-act-on.md`. GCM's own:
  `launch` is `app_launch`, `sandbox` is `app_sandbox`, `screenshot` is `docs_screenshot`,
  `translate` is `lang_compile`, `wslg_windows` is `wslg_list`, and `setup` is
  `install_venv`. `release_tag` and `pr_merge` keep their names.
- **Every job of every workflow now sets `timeout-minutes`.** For developers only. No job
  set one, so a job that hung ran until GitHub stopped it, six hours by GitHub's
  documentation. The limits are in `.github/workflows/`, and the weekly mutation run's `Run
  mutmut` step is now limited to 45 minutes, where it had 120. That step and the daily
  check's `Run doit code_check` have a limit of their own, under their job's, so that the
  steps after them, which report the run, can still run when only they hang. A test reads
  every workflow file and fails a job with no limit, one over 60 minutes, one that is not a
  whole number, and a step whose limit is not under its job's (#640).
- **The security policy now says which release is supported and how to report a vulnerability.**
  It had the template's placeholders: an email address, `security@example.com`, and a table of
  supported versions that listed `0.1.x`. It now says that only the latest release gets security
  fixes, in a new release, and that a vulnerability is reported privately, through "Report a
  vulnerability" on the repository's Security tab, which GitHub shows while private vulnerability
  reporting is on. Where the button is missing, the reader is told to open an issue that asks for
  a private way to talk and says nothing about the problem. A test fails on a placeholder address
  in the page, and on a version in its Supported Versions section that GCM lacks (#627).
- **The security policy, the code of conduct and the page for a new issue are now about GCM.**
  The policy says how to keep your stored passwords safe and what GCM protects, where it had the
  template's advice on production systems, and a report gets a first reply within 7 days. The
  code of conduct names a contact, and the page for a new issue has no dead link (#694).
- **The `.deb` and the `.rpm` now recommend an ssh client, and the install line installs it with
  GCM.** GCM runs `/usr/bin/ssh` for an SSH host, and neither package named a client, so a
  minimal system had none. The `.deb` recommends `openssh-client` and the `.rpm`
  `openssh-clients`. It is recommended and not required: GCM starts without one, and no other
  kind of host runs `ssh`, and apt installs a recommendation unless it is set to leave them out.
  `install.sh` installs it with what GCM needs, skips it where it is installed, and ends the run
  where apt cannot find it, as it does for a package GCM depends on (#626).
- **A test run no longer leaves its scenarios' folders in `/tmp`.** For developers only. They go
  when the scenario's script ends (#631). A scenario that raises in a signal handler now fails
  its test, in every scenario file (#622).

### Fixed
- **An SSH or Telnet host now says that `ssh` or `telnet` is not installed.** The tab stayed
  empty, with no message. GCM now says `ssh was not found. Install an SSH client to open SSH
  hosts.`, or the same for `telnet`, before it opens a tab, as it does for a missing RDP, VNC or web
  program, and the Local button's console still opens. A program that cannot be started all the
  same, as when **Reconnect** finds that `ssh` has gone since, now shows why in its tab and ends
  the session: the tab is greyed as ended, the host's command after disconnecting runs, and
  **Close console** decides as it does for any session that failed. The tab had stayed empty and
  counted as running. With **Record the raw session** or **Let applications write to the
  clipboard (OSC 52)** on, the tab names the program and why it could not run. A host with a
  stored password still goes through `expect`, which runs `/usr/bin/ssh`, so where `ssh` is only
  in another folder it shows `expect`'s own error (#700).
- The `.rpm` never started on Fedora. Its commands ended with `ModuleNotFoundError: No module named
  'gnome_connection_manager'`, as GCM's modules were in a folder that only Debian's and Ubuntu's
  Python reads, and on Fedora 44 it also lacked `gobject-introspection`, which it now requires. The
  modules are in `/usr/share/gnome-connection-manager/python` now, in the `.deb` too (#563).
- **Editing a host no longer replaces a connection type or a choice this GCM does not know.** A
  newer GCM may write either, and OK saved the host as SSH, or the choice as the default. The dialog
  now shows the value as `gcm.conf` has it, and OK keeps it until you choose another (#669).
- **The password prompts of Export, Import and a VNC desktop leave out the line end a pasted
  password brings.** The field shows dots only, so nobody saw it. Spaces are kept, and an export
  made with a line end opens with the password alone (#670).
- **Two snippets in `gcm.conf` whose section names differ only by a space no longer stop every
  save.** Both got one id, and a save failed with no message, so changes were lost when GCM closed.
  GCM now keeps both and gives the second an id of its own (#702).
- **OK in the host dialog keeps the order of a host's port forwards**, which each OK reversed. A
  port typed as `²` now gets "Invalid port", where it raised an error (#708).
- **Programs of hosts opened together, such as a whole folder, now start at the size of
  their tab.** Many of them started in a terminal of 80 columns by 24 rows, whatever the size
  of the tab, and got the tab's size a moment later. A program that read the size as it
  started, or printed before then, laid its first output out for 80 columns. Each program is
  now started once its terminal has its size, in the main window and in a console window
  alike (#688).
- **Two GCMs open at once no longer overwrite each other's hosts.** Each kept its own list and
  wrote all of it, so the last to save removed what the other had added. A save now changes only
  what this GCM changed, for hosts, folders, snippets and settings, and keeps the rest. Where both
  changed the same field, the later save wins, and a host deleted in one and edited in the other
  stays. A GCM shows what the other added after its next start. After this update, close the older
  GCM first: it still writes its whole list. Every save writes one new line, `merged-saves`, in
  `[options]`, and a `gcm.conf` whose hosts have no ids yet is saved once as GCM starts (#612).
- **A save keeps the lines of `gcm.conf` that GCM does not know**, in `[options]`, `[window]`,
  `[shortcuts]`, a folder or a snippet, as it does those of a host since #635. A line a newer GCM
  wrote, or you, was gone after the next save (#668).
- **A mount that stops at a jump host's password question now says so.** Mounting a host through
  a jump host (`ProxyJump`) that asks for a password failed with `Connection closed by UNKNOWN
  port 65535`. GCM now says that the jump host asked for a password, names it where ssh's
  question does, and says what helps. GCM answers only the question of the host itself, and a
  mount has no terminal to ask you on, so set up a key for the jump host, in `~/.ssh` or in an
  agent (#687).
- **GCM's text files are UTF-8 whatever the locale.** Under a locale that is not UTF-8, such as
  `de_DE.ISO-8859-1`, a name saved under UTF-8 was shown with wrong characters, a name typed
  there could make a `gcm.conf` that GCM then refused to start with, and a save, a session log or
  Save Buffer stopped at a character that encoding lacks. GCM now writes `gcm.conf`, exports,
  session logs and saved text as UTF-8, and still reads a `gcm.conf` or an export that an older
  GCM saved under such a locale. An older GCM there shows a name with an umlaut wrongly in a file
  this one saved, as it did with any file saved under UTF-8 before (#662).
- **A host with a stored password no longer has its user name typed into the session after a
  login with a key.** When ssh logged in with a key or through an agent, GCM's login script
  took sshd's `Last login:` line for a question, and typed the user name and Enter into the
  session. It now answers a question only while the program is really asking it. For ssh it
  never types the user name, which ssh has from the host's **User**, and it types the password
  once, where ssh asks for it and hides what is typed; the tab is the user's as soon as the
  session prints its first line. For Telnet, the user name and the password are each typed
  once, at a question that ends what has arrived, and a device that asks for the password
  alone still gets it. For an RDP host, the stored password is typed only where FreeRDP asks
  for it. With a jump host (`ProxyJump`) that asks for a password, ssh asks that question
  first. It is yours to answer, and GCM types the stored password at the host's own question
  after it. If you had stored the jump host's password for such a host, you are now asked for
  it at each login: a key for the jump host avoids that (#677).
- **A stored password, or a Telnet user name, that begins with a dash now logs in.** Expect's
  `send` took a word that begins with `-` for an option of its own, so the script stopped with
  a Tcl error (`bad flag`) and the connection failed, for SSH, Telnet and RDP hosts alike. The
  script now types the password and the user name as they are. Mounting a host's files does not
  go through the script and was never affected (#678).
- **A console of a host with a stored password no longer freezes for good when its window is
  resized while a program prints.** Such a host runs through GCM's Expect script, and
  dragging the window's edge while a build or `find /` printed in the tab could stop the
  console with no word of it: nothing more was printed, no key was taken, and only closing
  the tab got rid of it. Measured in GCM with a program printing 2000 lines a second, a
  console could freeze within seconds of the window's size changing. The same fault could
  act as a connection ended: the tab showed a Tcl error (`expected integer but got ""`) with
  status 1 where ssh's own belonged, or the console never ended and still looked connected.
  The script's own handler for the resize signal, which Expect handles in a way that
  deadlocks, is gone: a small process, `data/scripts/gcm-winsize`, run by `python3`, passes
  the tab's size on, ends with the script, and takes a few megabytes of memory while it
  runs. A host with no stored password never ran the script and is unchanged (#666).
- **A `0` in a snippet's key or name no longer changes how its menu item is drawn.** A
  character was underlined, and the closing bracket of a key such as F10 was neither blue nor
  small: GCM gave Pango `0` as the character that marks an access key (#653).
- **Transparency works from the moment a compositor starts, on X11.** Where GCM started before
  the compositor, its handler raised `TypeError`, and Preferences' Transparency did nothing
  until GCM was restarted. Every open console now follows the compositor as it starts and
  stops, in the main window and in windows of their own, and each window keeps its size and
  place. An RDP desktop open in a tab keeps its session through it, and its keyboard (#660).
- **OK and Cancel of the dialog that asks for a text or a password, and Cancel of Save
  Transcript's progress, read in your language.** They read `OK` and `Cancel` in every
  language. For developers: a test fails on a button's text in `app.py` without `_()` (#661).
- **A search for a very long text finds nothing, instead of failing with an error.** VTE refuses a
  search text that is too long: measured with VTE 0.76 and 0.84, it takes 30,000 characters and
  refuses 40,000. GCM then tried a search of its own, which raised `AttributeError: 'NoneType'
  object has no attribute 'splitlines'` at the first press and `KeyError: 'index'` at each later
  one, and the word an earlier search had found stayed selected. Such a text is now treated as a
  word that is not in the console: nothing is found, nothing stays selected, and a warning on
  standard error says why, without any of the text (#649).
- **GCM's labels and its Add Host dialog no longer break under a locale that is not UTF-8.**
  glibc gave the glade file's translations back in the locale's own encoding, and GTK takes
  only UTF-8. Started under `de_DE.ISO-8859-1`, `ru_RU.KOI8-R` or `ko_KR.EUC-KR`, GCM had GTK
  warn `Invalid UTF-8` 7, 26 and 27 times as it opened Preferences and Add Host, and Add Host
  raised `UnicodeDecodeError` and did not open, measured on Ubuntu 26.04. GCM now binds its
  catalog to UTF-8, and all three locales draw, byte for byte, what the UTF-8 locale of the
  same language draws, with no warning (#618).
- **The buttons of Import Servers, Export Servers, Save buffer to file and a host's Browse
  read Cancel, Open and Save in your language.** Cancel read `Cancel` even under German with
  GTK's German catalog bound, and the other button read `document-open` or `document-save`:
  GTK translates a button's label only where it is a stock id, and these two are icon names,
  which it draws as text. The three now come from GCM's catalog, in the words its other texts
  use and with an access key of their own in each of the eight languages. A language GCM has
  no catalog for gets English, as it does for GCM's other texts. A test holds `app.py` to no
  icon name as a button's text (#619).
- **Three of GCM's start-up messages are translated.** `You must install expect` and its
  advice `Install it with: ...`, in which the command stays as typed, and the line GCM writes
  on standard error where there is no compositor, `System doesn't support transparency`, were
  English under every locale. All eight catalogs have them now. For
  developers: a test fails on a text that reaches a message box or standard error without
  `_()`, from the start-up functions of `app.py` and from `main.py`, `__main__.py` and
  `utils/wslg.py`, and on a write to standard error outside them that nobody has listed
  (#639).
- **A killed test run no longer leaves its Xvfb running.** For developers only. A pytest ended
  by `kill -9`, or by the OOM killer, never reached `pytest_unconfigure`, so the Xvfb the suite
  had started stayed up, with its lock file and its display number. So did the Xvfb of
  `doit app_sandbox --xvfb` when doit was killed, and that of a `doit docs_screenshot` whose
  doit alone got a SIGTERM. Each Xvfb now ends with the process that started it, however that
  process ends: `tests/xdisplay.py` starts it through `setpriv --pdeathsig=TERM`, from
  util-linux, and an `sh` that checks the parent is still there, for one that ended before
  `setpriv` asked. Tests kill a pytest, plain and under `-n 2`, and a doit, and find no server
  and no lock left. Where `setpriv` is not installed the Xvfb starts as it did. A script of
  your own that calls `start()` has its display only while it runs (#628).
- **The guide says what Title does.** Preferences' **Title** was named in neither guide.
  `docs/TERMINAL-USAGE.md` now says that it begins a window's title and that a console window
  always shows it followed by the tab's name (#628).
- **Editor command keeps a path with a space, an apostrophe or a backslash in one argument.**
  With `code --goto {file}:{line}:{col}`, Ctrl+click on `app.py:42` in a folder named `My
  Project` told the editor to open `/home/me/My` and `Project/app.py`; in `it's` it opened
  nothing, and a backslash was lost. A path now stays one argument. A template with a quote not
  closed, or a name other than `{file}`, `{line}` and `{col}`, and `$VISUAL` or `$EDITOR` with a
  quote not closed, used to fail with nothing said. GCM now opens nothing and shows "Cannot open
  the editor", with what it read and what a template can use. A width that pads with spaces, as
  `{line:5}` outside quotes, gives `   42` where it gave `42`. The guide says how to quote and
  how to use a shell (#683).
- **Preferences' Title is the main window's title while Dynamic title is unticked.** Title did
  nothing there unless Dynamic title was ticked too, which it is not by default: the window
  stayed `Gnome Connection Manager`, after a restart too. It is now Title alone, as GCM starts
  and as Preferences is saved, whichever tab is shown and in whichever pane, and unticking
  Dynamic title takes the last tab's name out. With Dynamic title ticked, a window that shows
  no tab is Title alone too: at the start with no startup console, where it showed the name of
  a placeholder page, and at once when Preferences is saved with no console open. With a tab
  shown nothing changes. A Title of only spaces gives `Gnome Connection Manager` as an empty
  one does, where a window naming its tab showed a dash and the tab's name alone. A console
  window's title and the window class the icon is found by are as they were (#665).
- **View buffer opens a long scrollback in a fraction of the time.** With 50,000 lines in the
  scrollback it took 1.8 s to open for text of every kind, and 4.7 s for a log with a colour
  change every few words, and GCM did nothing else meanwhile. VTE's export was read twice, once
  only to see that it held any text, and went into the window one coloured stretch at a time.
  It is now read once, by a reader made for the markup VTE writes, and goes in whole: the same
  two take 0.3 s and 0.6 s, measured with VTE 0.84 and again with 0.76, on one machine. A
  buffer of up to 2,000 coloured stretches is coloured before the window shows. A longer one
  opens with all of its text and takes its colours in the moments after, in steps of about
  10 ms, the last of them 1.9 s later for the log with a colour change every few words, so
  that the window goes on answering keys and the mouse. Search, Copy Selection, Copy All,
  Save As and the jump to the end see all of the text from the start. The text and the colour,
  bold, italic, underline and strikethrough of every character are what they were, and markup
  that is not what VTE writes is read as it always was (#637).
- **Save Transcript no longer takes a time that grows with how many screen switches a burst of
  output holds.** The scan that cuts a recording where a full-screen program switches to or
  from the alternate screen looked for each of the six switch sequences again after every
  switch it found, so a burst cost its size times the number of switches in it, with GCM held
  meanwhile: for 31.5 MB, 0.08 s with none, 0.4 s with 10, 2.0 s with 100 and 6.1 s with 300.
  It now searches once for all six, 0.01 s for each of those, and cuts the same runs, also
  where a switch is split between two writes (#647).
- **A search for text with a non-ASCII character, and Copy Address on such an address, cut the
  text short.** Both told VTE or GTK the text's length in characters, where they count bytes.
  A search for `búsqueda` was a search for `búsqued`, which `búsquedo` contains too, one for
  `ñññ` was for `ññ`, and one for `año?` raised an error and did nothing. Copy Address on a
  host at `höst.example` put `höst.exampl` on the clipboard, and on one at `ñññ` text that is
  not valid UTF-8. Both now pass the length in bytes (#614, #615).
- **A stored password GCM could not read is no longer replaced by an empty one.** A password
  stored under a key or login name that is no longer there was read as no password, and the
  next save wrote an empty one over it: at the window's close, after a host's edit or a drag,
  and at Preferences' OK. Every such password was lost, with a line on standard error for
  each and nothing in the window. GCM now keeps such a text in `gcm.conf` as the file had
  it, until you type a password or say that the host has none, and connects to the host
  without one meanwhile. It says so once at start, naming the first ten hosts and counting the
  rest. The host's dialog has a box under **Password** for such a host, **Keep the unreadable
  password**, ticked. An export writes no password for it, as the text is not encrypted with
  the export's password, and names the hosts once the file is written. An import keeps what it
  cannot read, as where two exports were merged into one file, and names those hosts at once.
  Most passwords saved by GCM 1.2.0 and 1.2.1 are read (#650); those that are not are kept in
  the same way. Reading a password now checks every padding byte, not the last alone: measured with
  the format before `v2$`, a wrong key's reading of a one-block value was taken for a password
  2,566 times in 300,000, about 1 in 117 for a password of under 16 bytes, and 0 times in
  600,000 with the whole padding checked (#598).
- **Passwords saved by GCM 1.2.0 and 1.2.1 are read.** Those versions, and the builds between
  1.2.1 and `058bdd7`, encrypted with an AES that took each block's bytes by rows where the
  standard takes them by columns, so `pyaes` could not read what they wrote, and since #598
  GCM kept each such text and named its host. A password of that kind is read now, in
  `gcm.conf` and in an export, and the next save writes it as GCM does now. The new reader is
  tried only where standard AES refuses a text with no `v2$` prefix, and never for a
  `gcm.conf` of `version = 0`, so a password read before is read as it was. It takes a reading
  for a password only with every padding byte, as UTF-8, and without a control character: of
  8,400,000 texts of each format read with another key, none was taken for one, where the
  whole padding alone lets 1 in 255 through. GCM 1.2.0 read a password with a letter outside
  ASCII back as other characters and saved that at every close, so each start put a layer of
  padding on the one before. The layers are taken off one at a time, each only where it is
  exactly what 1.2.0 wrote, so such a password is read as typed. A password with a control
  character in it, such as a tab, stays unread, kept and named, as does one that reads as
  UTF-8 taken for Latin-1 text, `Ã±` for `ñ`, or as that with its last byte cut off: that is
  what 1.2.0 and the host dialog's OK made of a password that another GCM had saved (#650).
- **GCM says when it cannot save its configuration, and Quit works where it cannot.** On a full
  disk, or in a configuration folder GCM may not write to, a save failed with a traceback on
  standard error and nothing in the window. A host just added was lost when GCM closed, its
  dialog stayed open after **OK**, and **File → Quit** and `Ctrl+Q` did nothing. A message now
  names the file and the reason after each change that could not be saved. The change stays in
  GCM and goes with the next save that works. **File → Quit** and `Ctrl+Q` ask whether to quit
  anyway before any session is ended, and closing the window ends GCM without asking, with the
  reason on standard error. Delete no longer saves when you cancel it or nothing is selected
  (#600).
- **GCM no longer replaces its key file, and makes one wherever there is none.** Stored passwords
  are encrypted with your login name and the key in `.gcm.key`. A start without a `gcm.conf`, or
  with an old one that has no `version` line, put a new key over the one that was there. So after
  moving `gcm.conf` aside and back, none of its passwords could be read. GCM now makes a key file
  only where there is none, and never writes to one that is there. A password stored while there
  was no key file is still read, and the next save stores it under the key. Where the key file
  gives no key, because it is empty, is not text or may not be read, GCM says so once, keeps each
  stored password as it is and stores no new one. The notice about passwords GCM cannot read now
  says what to do if you still have the old key file (#599).
- **The test suite no longer opens its windows on your desktop when Xvfb is missing.** For
  developers only. The suite used to fall back to your own display, and on a Wayland desktop
  its real-GTK tests took the screen over. It now clears `DISPLAY` and `WAYLAND_DISPLAY`,
  pins `GDK_BACKEND=x11`, and says once on stderr why the tests that need a display skip,
  whether Xvfb is not installed or did not start. `GCM_TEST_REAL_DISPLAY=1` still runs them
  on your display. CI installs `xvfb` and fails on a skip, as before (#603).
- **A GCM started from a console of another GCM now runs on its own files.** GCM put
  `GCM_DATA_DIR`, `GCM_GLADE_DIR` and `GCM_SCRIPTS_DIR`, naming its own data folder, into its
  environment as it started, so every console it opened held them, and so did everything else
  it started. A GCM started from one of those consoles kept the values and took the first
  one's glade file, styles and scripts for its own: started with the three that the installed
  GCM 2.3.0 gives its tabs, a checkout's GCM read that version's `data` folder, with the
  checkout's own code. GCM now sets none of the three. It finds its files from where its code
  is, and a `GCM_DATA_DIR` you set yourself before starting GCM still names the folder it
  uses, and still reaches its consoles as any variable you set does. Only that one was ever
  read: nothing read the other two. A GCM up to 2.3.0 goes on giving the three to its tabs, so
  a newer GCM started from one of them, other than through the launcher `install.sh` writes,
  still takes that GCM's files. The launcher drops them, as it has since 2.1.0. For any other,
  put `env -u GCM_DATA_DIR -u GCM_GLADE_DIR -u GCM_SCRIPTS_DIR` in front of the command (#636).
- **With raw recording or OSC 52 on, a session that ends cleanly no longer ends with 129.**
  Both settings run a console under GCM's relay, which closed its end of the program's
  terminal as soon as the program had closed its own, before the program had exited. The
  kernel hangs up a program that still holds that terminal, and the hangup replaced its
  status. `data/scripts/ssh.expect`, which runs a host with a stored password, closes its
  terminal a moment before it exits. Over a stand-in for ssh that exited 0 it ended with 129
  ten times in ten, and a console set to close on **Only on clean exit** that ran a program
  doing the same stayed open. The relay now gives the program up to a second to exit before
  it closes the terminal: `ssh.expect` took at most 0.8 ms, and at most 32 ms with a tenth
  of a CPU to itself. A program that closes its terminal and runs on is hung up after that
  second, as before, and a program that exits at once is not delayed (#667).
- `doit worktree_create` now checks the `.venv` it builds. Where `/usr/bin/python3` is not the
  version `.python-version` pins, as Ubuntu 26.04's 3.14.4 against 3.12.3, and the shell has
  no `UV_PYTHON`, its `uv sync` replaced the `.venv` it had just built with one on uv's own
  Python, with no system site packages and no `gi`, and the task said that all was well. It
  now names `UV_PYTHON=/usr/bin/python3` for both its `uv` commands and checks the result:
  `include-system-site-packages = true` in `pyvenv.cfg`, and an `import gi` that works. Where
  the check fails, it prints what is wrong and the commands to run, and exits 1, the worktree
  kept (#605).
- **`doit install_venv` and the setup guides now build the environment from `/usr/bin/python3`.**
  For developers only. The README, `docs/DEVELOPING.md` and `docs/PROJECT_STRUCTURE.md` gave
  `uv venv --system-site-packages` with no interpreter, and the task ran the same command. Where
  `/usr/bin/python3` is not the version `.python-version` pins, as Ubuntu 26.04's 3.14.4 against
  3.12.3, uv then made the `.venv` on a Python of its own, with no system site packages and no
  `gi`, and `import gi` raised `ModuleNotFoundError`. `.github/CONTRIBUTING.md` gave
  `uv sync --all-extras --dev` alone, which makes a `.venv` without the system's site packages
  on any Python. The task also stopped at its first command wherever a `.venv` existed
  (`A virtual environment already exists`), so it could not build one again. It now builds the
  `.venv` as `doit worktree_create` does: `uv venv --clear` and `uv sync`, both with
  `UV_PYTHON=/usr/bin/python3`, then checks `include-system-site-packages = true` and an
  `import gi` that works; where either fails it prints what is wrong and the commands to run,
  and fails. The guides give one set of steps, in `docs/DEVELOPING.md`, which the README,
  `.github/CONTRIBUTING.md`, `docs/PROJECT_STRUCTURE.md`, `docs/WSL-SETUP.md` and the headless
  guide link to; they use `uv sync --all-extras --dev` where the README had `--extra dev`,
  which left out the security tools. `.python-version` now names `/usr/bin/python3`, so a
  later `uv run`, `uv sync` or `doit install_dev` keeps that `.venv`, bar one in a shell
  whose own `UV_PYTHON` names another Python (#625, #657).
- The `.deb` and the `.rpm` now declare the Python that GCM requires, `python3 >= 3.12`, the
  floor `pyproject.toml`'s `requires-python` sets. Both declared `python3` with no version,
  which Ubuntu 22.04's Python 3.10 satisfies. The install line now refuses a version that
  needs a newer Python than `/usr/bin/python3`, which its launcher runs, as that version's
  `requires-python` states it. It refuses before the version replaces the one in use: before
  apt installs GCM's packages where `python3` is installed already, and after, where apt has
  just installed it (#564).
- Save Transcript no longer freezes GCM for a time that grows with the square of the recording's
  size. Preparing a recording added each write, and each run on the primary screen, to the bytes
  gathered so far, and every addition copied them all, so the window was held for 4.2 s at 10 MB and
  44 s at 30 MB before the replay began, measured on one machine. The pieces are now joined once,
  and that takes 0.1 to 0.3 s at 30 MB. The end of the replay also read all the output for a
  redraw of an erase there had not been, half a second at 30 MB, and no longer does. The window is
  still held for about 0.7 s at the end of a replay of 30 MB, all of it VTE: parsing the output,
  then one call that reads the whole scrollback (#613).
- **The install line no longer ends at an `apt-get update` that fails, and `--uninstall` no longer
  refuses where `flock` is missing.** `install.sh` ran `apt-get update` under `set -e`, so a failure
  there ended the install. It now says that the update failed and goes on with the package lists
  apt has, and `apt-get install` says whether apt can supply what GCM needs: where it cannot, the
  run still ends there. Without `flock`, `--uninstall` took every version for one that a running GCM
  was started from, and refused. It now says that it cannot tell whether GCM, or another run of
  the script, is running, and asks whether to remove GCM, which it does only for `y` or `yes`; with
  no terminal to ask on it removes nothing. It also takes the lock an install takes, so that it is
  refused while an install holds it, and removes the clone and the versions before the lock's file
  (#638).
- **The weekly mutation run's results step now fails when no mutant was checked.** For
  developers only. It passed on a listing of nothing, on one where every mutant was `not
  checked`, and when `mutmut results` itself failed, as its error and its exit status were
  thrown away. mutmut 3.10.0 exits 1 where it has nothing to test or its stats run fails, which
  already failed the job in the step before, but a crash of `mutmut results` after a finished
  run went unseen. The step now fails on each, with an error that says which, and still writes
  its log and its page. A run with any killed, survived or timed-out mutant passes as before.
  The job also installs `sshfs` and `openssh-server`, which the mount tests of
  `tests/test_host_files.py` look for before they skip. They still skip there, as mutmut's
  process has no real `gi`, so this removes a missing package as the reason for a skip and
  changes no result (#624).
- **Importing an export no longer refuses the right password on a GCM just installed.** The
  import took an export for XOR where `conf.VERSION` was 0 and for AES otherwise. That number is
  the version of the `gcm.conf` GCM started from, so it is 0 where GCM started with none, and a
  save leaves it as it is. A GCM just installed said **Invalid password** to every export from a
  GCM in use, and a GCM in use said it to an export in the XOR format, which GCM wrote before
  AES. The import now reads the export itself. Its `[gcm]` text says which format wrote it, the
  newest by its `v2$` prefix, then AES without one, then XOR, each counting only where it reads
  the password backwards, and a host's password in the newest format is read by its prefix
  wherever it is. An export of any of those formats imports into any GCM, whatever that GCM
  started from (#601).
- **An import is saved as soon as it is made.** **Import Hosts** replaced the list in the
  window and saved nothing, so it reached `gcm.conf` with the next change to a host or a
  folder, or when GCM closed. GCM killed or crashed before either, or a computer that lost its
  power, brought back the list as it had been. The import is now saved once it is complete and
  the hosts that repeat a name are renamed, before the messages it may show about those and
  about passwords it could not read, which wait to be answered. Where the save fails, GCM says
  so first, as it does for any other change (#654).
- **An export is written whole or not at all.** **Export Hosts** first read a file named
  `<name>.tmp` beside the one you chose. Where an export cut short had left that file, nothing
  was exported and nothing was said. GCM now reads no such file, and writes the export under a
  name of its own, never one that is taken, which becomes the name you chose once the file is
  whole. An export that fails says why, and leaves an earlier file as it was and no other file
  behind (#616).
- **A password keeps the spaces at its ends.** The host dialog's **OK** took the spaces off
  both ends of a password, so one that begins or ends with a space was saved without it, and
  GCM gave the login a different password from the one you set. One of spaces alone was saved
  as none. **OK** now saves a password as you type it, and leaves out only a line end that a
  paste brings with it. A password of spaces alone is a password, which typed over a stored one
  that GCM cannot read replaces it. A password that began or ended with a space and was saved
  before this has lost it: type it again in the host's dialog (#634).
- **Editing a host no longer drops the settings GCM does not know.** A line in a host's
  section of `gcm.conf` that GCM does not know, such as one a newer GCM wrote, was lost at the
  host dialog's **OK** when its name had a dot, as `ssh.future-setting` has, and at every
  save, copy, export and import when it had none. GCM now keeps both with the host through an
  edit, a save, **Duplicate Host**, an export and an import, whatever connection type you
  choose. A change of type still drops the settings of the type the host had, such as an RDP
  host's **Size** (#635).
- **Donate no longer freezes GCM, and says when it cannot open the page.** It wrote a form that
  posts itself to PayPal into a temporary file, never deleted, and ran `/usr/bin/xdg-open` on it,
  waiting for it on the main loop, so GCM was frozen for as long as `xdg-open` ran; where
  `/usr/bin/xdg-open` was missing it showed nothing. It now opens PayPal's page through the call a
  link in a console goes through, which does not wait and shows a message when `xdg-open` is
  missing or fails. The page is for the same saved button, `hosted_button_id` 10257762, at the
  same address, `https://www.paypal.com/cgi-bin/webscr`, with the same `cmd`; it is now the link
  PayPal's Button Manager guide gives for a saved button, so no temporary file is made (#617).
- The server tree's tooltip is no longer empty for a host with `&` or `<` in its name, type, user,
  address or description. They went into Pango markup as typed, so GTK refused the markup, drew an
  empty tooltip and warned on stderr. Each is escaped now, as the mount line in the tooltip always
  was, and the tooltip shows them as typed. The other places `app.py` builds markup from a host's,
  folder's, snippet's or tab's text already escaped it (#620).

## [2.3.0] - 2026-11-09

### Added
- **`doit wslg_windows`** lists, from inside WSL, the windows of WSLg's own `msrdc.exe`
  through `powershell.exe`, matched by its full path so a Remote Desktop client is left out.
  It is for finding the grey rectangle a failed tab drag leaves (#401, #510).
- **`doit sandbox --xvfb`** runs the sandbox's GCM in the foreground on an Xvfb of its own,
  with `GDK_BACKEND=x11` and no `WAYLAND_DISPLAY`, so a machine with no screen, or a check for
  tracebacks, needs no `xvfb-run`. The Xvfb and GCM stop however the task ends, `timeout`
  included. The test suite's Xvfb start-up moved to `tests/xdisplay.py` to share it (#509).
- **`GCM_TRACE=drag,menu`** (or `all`) writes trace lines for tab drags and pop-up menus to
  stderr, stamped as `WAYLAND_DEBUG` stamps its own, with an environment line, a mark on
  `kill -USR1` and the Python stack on `kill -USR2`. `doit sandbox --trace` and
  `--wayland-debug` pass it on. Off unless set (#507).
- **`GCM_TRACE`** also traces `keys`, `actions`, `links`, `config` and `notifications`: how a
  key reached a console or an accelerator, each action and quit, each link matcher and the
  search regex, a refused host and a save, and the notification services on the bus. No line
  holds a key typed into a console, a search, console text or a setting's value (#513).
- **`doit sandbox`** runs the checkout's GCM against a throwaway configuration under `tmp/`,
  a folder of many hosts and one of a few, so a menu or a tree can be tried without touching
  `~/.config/gcm`. `--fresh`, `--many`, `--few`, `--scale` and `--local` (a folder of local shells) set it;
  it runs detached with its output in a log under `tmp/sandbox_cache/logs`, or in the
  foreground with `--wait`. Its hosts reach no machine (#506).
- **Prefix keys.** Name the keys a program takes a command after, as tmux takes `Ctrl+B`,
  and the key typed after one goes to the program in the console, not to GCM's shortcuts,
  `Ctrl+Shift+S` and `F11` included; the key after that is GCM's again. Preferences' Shortcuts
  tab has tmux's `Ctrl+B`, screen's `Ctrl+A` and Emacs's `Ctrl+X` to tick and a field for
  any other key (`prefix-keys` under `[options]`), and a host's Terminal tab has its own, which
  add to them. None is set by default (#452).
- **A status bar** under each window's consoles gives the whole title of the tab shown,
  past the 30 characters its label is cut to. It follows tabs, panes and the titles
  programs set, and is off until Preferences' "Show the tab's whole title in a status bar"
  is ticked (`status-bar` under `[options]`) (#405).
- **View → Move All to Main Window**, and a toolbar button after Unsplit's, bring every
  console in every console window back into the main window at once and end none of them,
  as closing each console window does. The consoles go into the main window's pane in use,
  and each emptied console window closes (#404).
- The cluster window shows which window each console is in, **Main window** or
  **Console window N**, before the host's folders under its name, and a console moved to
  another window is listed under it at once (#451).
- Under WSLg, where WSLg's log shows that it could not open the shared memory it draws
  windows through, GCM prints a line on the console as it starts. The line says that GCM's
  window may stay blank, its title starting `[WARN:COPY MODE]`, and to run `wsl --shutdown`
  in Windows, then start GCM again. GCM then starts as before (#414).

### Changed
- A long menu scrolls a row for each notch of the mouse wheel, not 15 pixels, at any
  text size (#399).
- A key typed into a console now belongs to its program, bar GCM's own shortcuts, and the
  defaults no longer take a Ctrl+letter key a shell reads. Six commands moved to
  Ctrl+Shift, where a program cannot tell the key from the Ctrl+letter one: `save` from
  `Ctrl+S` to `Ctrl+Shift+S`, `find` from `Ctrl+F` to `Ctrl+Shift+L`, `find_next` from
  `Ctrl+G` to `Ctrl+Shift+G`, `find_back` from `Ctrl+H` to `Ctrl+Shift+B`, `console_close`
  from `Ctrl+W` to `Ctrl+Shift+W` and `console_reconnect` from `Ctrl+N` to `Ctrl+Shift+R`.
  With the new keys, the program in a console gets the old six. A `gcm.conf` that GCM has
  saved keeps the keys it holds, as a save writes the key of every command, and nothing is
  moved for you; one with no line for a command takes the new key. To take the new keys, or
  to keep the old ones, see *Keys that moved, and a command with no key* in the terminal
  guide.
- `Ctrl+Q`, `Ctrl+R`, `Ctrl+E`, `F1`, `F9` and `Shift+F9` go to the program in a console
  and act as before anywhere else, in the server tree or the search box. `Ctrl+Q` no longer
  quits GCM from inside a console, nor does `F9` hide the panel there: **File → Quit**,
  **Servers → Refresh**, **Servers → Edit Host**, **Help → About**, **View → Show Panel**
  and **View → Show Toolbar** reach each from anywhere. `Ctrl+Shift+H`, `Ctrl+,`, `Ctrl+Shift+U` and
  `Ctrl+Shift+S` still act wherever the keyboard is.
- A custom sequence in `[keys]` on `Ctrl+Q`, `Ctrl+R`, `Ctrl+E`, `F1`, `F9` or `Shift+F9`
  is sent in a console. The first four were refused, with a line in the log, and the last
  two were accepted and never sent, as the accelerator took the key first.
- A VNC tab that ends before its desktop is shown says so the same way on gtk-vnc 1.3 and
  1.5: "Disconnected before the desktop was shown", followed by gtk-vnc's reason where it
  gives one. On 1.5 the tab showed gtk-vnc's bare reason, such as "No supported auth
  types". A failed login, where the server asked for credentials, keeps gtk-vnc's wording
  (#433).

### Fixed
- A dialog under X11 now opens where the window manager places it, beside its parent.
  - Before, GCM fitted it to the monitor right after showing it. Under X11 that ran before the
    window manager had placed the dialog, and the fit read a position that was not yet the
    dialog's. Under WSLg's X11 at scale 2, one dialog opened in the corner of a monitor its parent
    was not on.
  - GCM now moves a dialog only to bring its buttons onto the screen, and only once the window
    manager has reported where it put it. Under Wayland nothing changes.
  - Measured under Weston on WSLg's X11 (#550, #552).
- Under Weston's X11 window manager, as WSLg's X11 has, a dialog GCM moves to bring its buttons
  onto the screen now lands where it was moved, not 32 pixels above and to the left of that, 16
  at scale 2. GCM moves it a second time, by what the first move fell short, once the window
  manager has reported the first. A dialog at the very top of the screen now keeps its x and
  ends 32 pixels lower, where before it ended 32 pixels to the left. Measured under Weston only
  (#554).
- A tab from a console window let go on the bar between the panes of a split now joins the main
  window's pane in use, as Move to Main Window puts it, where it went back to its window. A tab
  of the main window still stays where it was. A slow drop and, under Wayland, a quick flick
  that the compositor cancels end alike, and the drop's join waits for the drag to end (#505).
  Measured under X11 with a real drag, and with the move-out called by hand and the pointer put
  by XTest, and checked by hand on WSLg (#541).
- A tab let go over a notebook under Wayland no longer opens a console window. WSLg's
  compositor cancels a release made before any drop target has answered, and GCM then moved
  the tab to a window wherever the pointer was but on a split's bar: 15 of 74 drags in one
  hand check opened one, each let go in the main window. The tab now stays when the pointer is
  over its own notebook, tab strip or console, and joins another console notebook it is over,
  in a pane or a console window, as a drop there does. A window still opens for a tab let go
  outside every notebook. Measured under X11 with the pointer put by XTest and the move-out
  called by hand, and checked by hand on WSLg (#538).
- A tab drag that never gets an answer no longer leaves its tab bar hiding tabs. One came in
  30 drags under WSLg, and the bar then hid tabs, the dragged one among them, until something
  else ended GTK's drag: here a console opened in that pane two minutes later. The tab's label
  now comes back as the button goes up (#537), and at the latest at the next click on a tab
  bar (#533), either of which ends GTK's drag as well as GCM's. Measured under X11 with the
  release or the click made by hand during a real drag. On WSLg the click ended the stuck
  drags of a hand check (#533); every stuck drag of the next had a release reach a tab bar,
  and in a third the release ended all 8 stuck drags, with no click needed (#537).
- A tab let go on the bar between the panes of a split stays where it was, where a console
  window opened for it. The bar takes a tab over its own width only: let go anywhere else
  outside the notebooks (the menus, the toolbar, the bar between the server pane and the
  consoles, the desktop) and a window still opens. Under Wayland a quick flick onto the bar,
  released before any drop target has answered, is cancelled by the compositor before the
  bar can take it, so GCM also keeps the tab then when the pointer is on the bar. That check
  is read from GDK's and WSLg's sources and is not measured on WSLg (#534).
- The log line for an `[options]` entry GCM cannot read, and the start-up dialog's line for a
  host it cannot read, name the error's kind and the option at fault, no longer the error's
  text, which quoted the value it choked on (#522).
- The error GCM logs for a host section it cannot read names the section and the kind of
  error, no longer the error's text, which quoted the value it choked on, a password
  among them (#511).
- The guides said a desktop notification without a notification service was silent. Nothing
  is raised, and GLib warns once on stderr at the first one; the guides now say so (#512).
- Searching a console no longer takes its links away or makes a searched word a link: an empty
  search (Escape, or Find Next with the box empty) used to remove every link until the tab was
  closed, and each searched word could be Ctrl+clicked into `xdg-open`. The search regex also
  has the flag VTE asks for, so VTE no longer warns at each search (#498).
- A tab dropped on another window's console under Wayland no longer crashes GCM: the move
  waits for the drag to end, where it could run in the middle of it (#505).
- A host in gcm.conf that GCM cannot read, such as one with no `pass` line or a word for
  `backspace-key`, stays in the file when GCM saves, as it is, and a notice names it when
  GCM starts. The save used to delete its section, password included (#499).
- **File → Quit** and `Ctrl+Q` outside a console ask first when **Confirm on exit** is set
  and a console is open, as closing the main window does (#497).
- Under Wayland, WSLg among them, a tab drag begins once. Its icon shows the tab's text
  and not a blank one (#406), and a tab dropped where nothing takes it opens its window and
  leaves no "pointer drag icon" window on the desktop (#401).
- A tab dragged onto another GCM window's console joins that window, the one under the
  pointer, instead of opening a window of its own. A drop outside every GCM window still
  opens one (#407).
- **Backspace and Delete choices line up.** The host dialog's Backspace and Delete lists
  padded each name with spaces and a tab, which a proportional font, in German or Korean
  above all, did not align; the hint after each name is now a column of its own (#384).
- **Dialogs open at the size they keep.** Preferences, Edit Host, About and the cluster
  window were shown empty and grown a moment later, so they jumped on opening; each is now
  shown once filled and sized to the screen (#424).
- **The Hosts menu's folder submenus** stay on the screen and scroll where a folder holds more
  hosts than fit, as do the Hosts menu and the cluster window's Snippets button, under WSLg's
  compositor, which leaves GTK's own placement of them unapplied (#397).
- **A resize could be lost for an idle program** in a tab running under the relay (Let
  applications write to the clipboard, or Record the raw session): a size change that came
  just before the relay began to wait left the program at its old size until a byte next
  went through (#478).
- **A menu taller than its room opens beside its button or click**, cut at the edge of the
  screen (or under Wayland, of GCM's window), and scrolls, where it used to start at the top
  of the room and cover what it opened from. Under Wayland it no longer runs past a short
  window or into its shadow (#402).
- **A menu opened near the right edge** of the window opens leftwards, or slides, instead of
  running off the screen under WSLg (#398).
- **A menu opens at its top.** GTK kept a menu's scroll position from one opening to the
  next, so the open-console list, scrolled to its end and opened again with fewer
  consoles, opened empty with its entries above it. All five menus are scrolled back to
  their top as they open (#408).
- Under `LANG=C.UTF-8` (or `C`, `POSIX`) with `LANGUAGE` set, as `LANGUAGE=de`, GCM drew a
  window in two languages. It is English now, as glibc already ignored `LANGUAGE` there. To
  have another language, set `LANG` to a locale of it (#395).
- `Ctrl+Q`, `Ctrl+E`, `Ctrl+R`, `F1`, `F9` and `Shift+F9` did nothing in a console whose
  program had ended, which kept them and had no program to give them to. With no program
  running they act as they do anywhere outside a console (#425).
- In the **Shortcut** column of Preferences, `Backspace` and `Delete` leave a command
  without a key, where `Backspace` bound the key BackSpace. The command is written as
  `save =` and stays without a key across a restart; a command with no line at all takes
  its default, as before. An older GCM reads the line as the key `""`, which no key
  matches, but keeps only one of several commands left so.
- A letter, or another key that types a character, is not bound in the **Shortcut** column
  without Ctrl, Alt or Super, since bound alone it would be taken from every console, and
  `Enter`, `Tab` and `Escape` work in the column as they do elsewhere.
- Under WSLg, the host dialog, the buffer viewer, Preferences and the messages that mounting
  and unmounting show were reported to open at random places on the screen. Under Wayland
  GTK cannot place a window, and the compositor puts one over its parent where it has one.
  The messages GCM shows, its prompts, its file and colour choosers, the buffer viewer and
  the snippet picker now have one of GCM's windows as their parent, where most had none. A
  window opened from a dialog is over that dialog: a message that the host dialog or
  Preferences shows is over it, where it had no parent, and so is the Browse chooser, where
  it had the main window. With a console in a window of its own in use, these and the host
  dialog, Preferences, the cluster window and the About dialog are over that window, where
  the last four were over the main window, perhaps on another monitor. The buffer viewer is
  kept with the window it was opened from. A message that arrives while the main window is
  minimized, such as a mount's result, now has that minimized window for its parent, where
  it appeared on its own; what a desktop does with one has not been checked. A console's
  own window is not given a parent, and nor are the three messages GCM can show at start-up,
  before any window exists. The host dialog and Preferences already had the main window as
  their parent when they were reported, so whether WSLg's compositor places a window over
  its parent has not been checked either, and may not be so.
- Under WSLg, an OSC 52 write that follows a copy made in Windows, or follows another write,
  with no input to GCM between, could leave Windows pasting the older text while GCM pasted
  the program's, and GCM went on pasting it after later copies made in Windows. Weston
  ignored the set and said nothing. GCM now sets such a write again, at most twice more, when
  the keyboard next enters or leaves one of its windows, unless Weston has asked for its text
  by then. A copy made in Windows after the ignored write, and before the keyboard next
  changes window, is replaced by the write at that change. The terminal guide's OSC 52
  section has the other limits.
- GCM starts where `SHELL` is unset, as under `env -i`, where it stopped at import with
  `KeyError: 'SHELL'` before any window opened. A local console then runs the shell of the
  user's passwd entry, or `/bin/sh` where there is none, and GCM sets `SHELL` to that shell
  for the programs it starts (#544, #559).
- GCM installed from the `.deb` or the `.rpm` loaded the About dialog's logo and the main
  window's icon as a 16x16 stand-in, after a GTK warning for each, because the packages
  left out `ui/icon.png`. They now install it (#545).
- Six toolbar buttons, Split Horizontal, Split Vertical, Unsplit, Preferences, Find
  Previous and Find Next, had glade's placeholder names, such as `__glade_unnamed_28`, for
  labels. A screen reader read those out, and the toolbar's overflow menu showed them. They
  have their real names now (#388).

## [2.2.1] - 2026-10-30

### Fixed
- Installed with the install line, GCM opened no console while **Let applications write to
  the clipboard (OSC 52)** or **Record the raw session** was on: each tab printed
  `No module named 'gnome_connection_manager'` and started no shell. The update check
  failed the same way, silently, so a v2.2.0 installed so never told of a newer release.
  GCM now starts both on the files it is running from. Run from a checkout, it worked
  before and is not changed.

## [2.2.0] - 2026-10-30

### Added
- Where a tab's host is filed now shows wherever there is room for it. Hover a tab, and
  under its label the tooltip gives the host's folders and name,
  `1. Projects/pyproject-template/ansible`. The open-console list, behind the ▾ button
  and under **Terminal → Open Consoles**, and the cluster window give it under each
  console, smaller and fainter. A host at the top level and the Local console have no
  folder to show, and show none. A tab renamed by hand shows the host it is on. The tab
  strip is unchanged.
- **Tab name**, on the General tab of Preferences, names every host's tab from a template
  of the host's values, `{name}` by default, which names tabs as before. `[{type}] {name}`
  names a tab `[ssh] web`, and `{folder}/{name}` names it `infrafoundry/web`. Hosts the
  template names alike in two folders still get their folders in front. A change renames
  open tabs at once, except a tab renamed by hand, and the Local console keeps `local`.
  It is saved as `tab-name` in `gcm.conf`. Session logs are named as before.
- `{folder}`, the folder a host is in without the folders above it, fills in wherever the
  other placeholders do: a host's commands on this computer, a command host's line,
  snippets and **Tab name**. `{group}` is still the whole path.
- A host can have a tab name of its own: **Tab name**, on the host dialog's Properties
  tab, below **Name**. It names the host's tabs in place of Preferences' **Tab name**,
  takes the same placeholders, and is used as written, with no folder in front. Saving the
  dialog renames the host's open tabs, except a tab renamed by hand. Left empty, as it
  starts, Preferences' **Tab name** names them as before. It is greyed for a web host,
  which opens no tab. It is saved as `tab-name` in the host's section of `gcm.conf`. An
  older GCM reads the file and leaves the option out when it saves. Session logs are named
  as before.
- A host's tabs can carry a colour, a stripe across the top of each. Tick **Tab color** on
  the host dialog's Properties tab and choose one, or give a folder one with **Tab Color**
  in its menu, which colours the tabs of every host below it without a colour of its own
  or a nearer folder's. **No Color** takes a folder's away. Open tabs follow at once. The
  cluster window's yellow and the orange of a tab that needs attention start just below the
  stripe, so both still show. A tab without a colour looks as before. It is saved as
  `tab-color` in the host's or the folder's section of `gcm.conf`, which an older GCM reads
  and leaves out when it saves.
- The server tree and the Hosts menu show a tab colour too, as a small square in that
  colour before the name. A host's row shows the colour its tabs take, its own or its
  folder's, and a folder's row the colour it gives the hosts in it. On the selected row,
  and on the item the pointer is over in the menu, the square sits on a patch of the
  row's usual background, so it shows when it is the selection's own colour. The tree
  follows each change at once. A tree with no colour set looks as before.
- An RDP host can show its remote desktop in its tab: choose **In its tab** for
  **Display** on the host dialog's RDP tab. The tab shows FreeRDP's questions while it
  connects, then the desktop at the tab's size, which follows the tab as it changes size.
  The desktop takes the keyboard when its tab is chosen or it is clicked, and gives it
  back when you click elsewhere in GCM. The tab can be split, moved between panes and windows, and chosen from
  the open-console list like any other. It needs GCM to run on X11. Elsewhere, and with
  Windows Remote Desktop, the host opens in a window of its own as before, and its tab
  says why. **In a window** stays the default.
- GCM is translated into Spanish, the language of its original text: the menus,
  Preferences, the host dialog, the messages, and what the newer connection types say.
  Spanish locales such as `es_ES`, `es_MX` and `es_CL` read it. The messages GCM was first
  written with keep the original author's wording where it is correct Spanish, with their
  accents, opening question marks and capitals corrected, and with the words GNOME uses for
  buffer, log, mouse and password. Each menu bar label has an access key of its own.

### Changed
- For translators: GCM's messages are English now, so a message's msgid is its English text,
  and English has no catalog of its own. Catalogs keep their translations under the new
  msgids.
- Two hosts of one name in two folders opened two tabs that read the same, and so did the
  window title, the open-console list and the cluster window. A tab now shows as much of
  its host's folder as tells the two apart, in front of the name: `infrafoundry/ansible`
  and `pyproject-template/ansible`. A host whose name no other host has keeps its name
  alone, as before. Open tabs follow the hosts as they are added, renamed, moved and
  deleted, and a tab follows its own host to a new name or folder; one renamed by hand
  keeps its name. Session logs are where they were.

### Fixed
- Under WSLg, a GCM with **Let applications write to the clipboard (OSC 52)** on pasted what
  a program in a tab had last copied, and not what you had copied in Windows since. The
  program wrote each copy as two writes of one text. WSLg's compositor ignores a second set
  of the clipboard that follows no input to GCM, and says nothing, so GCM went on answering
  pastes with its own text. When both writes came together, Windows was also left an empty
  clipboard. GCM now puts the text on the clipboard once when it is written twice within a
  second. The same can still happen with two writes of different texts and no input to GCM
  between them, and with a write after a copy made in Windows while GCM has had no input;
  neither is changed.
- Under WSLg, the server tree's right-click menu on a host or a folder, opened low on the
  screen, ran off its bottom edge, and so could the terminal's menu, a tab's, the Mounted
  tab's and the list of open consoles behind the ▾ button. GCM now measures the menu and
  puts it below the click, or above it where it does not fit below, or slides it up or
  down over the click where it fits on neither side. A list of consoles taller than the
  screen starts at the top of it and scrolls. The terminal's menu also opens at the
  pointer, not a few pixels from it. This is so on every Wayland desktop: where the
  desktop moves menus itself, a menu that fits inside GCM's window now stays inside it, so
  in a window smaller than the screen it may open above the click or slide up where it
  used to hang below the window. X11 already kept menus on the screen, and still does. The
  menu bar's menus are not changed.
- Under the `C` or `C.UTF-8` locale, with no locale set, or in a language GCM has no
  translation for, GCM showed its Spanish source text: Agregar, Editar and Eliminar on the
  toolbar, Separador de Palabras and Tamaño del buffer in Preferences, mixed with English
  wherever a newer message was written in it. Its messages are English now, so it shows
  English there. Every language GCM is translated into reads as it did, except eight
  messages that some languages translated two ways in different places, and that now read
  the same everywhere: Add Host, Connect, Copy, Copy Address, Duplicate Host, Edit Host,
  No open consoles and Paste.
- GCM in German, French, Italian, Korean, Polish, Brazilian Portuguese or Russian left
  about 200 of its messages untranslated: 34 to 38 of them showed in Spanish, GCM's
  original language, and the rest in English. They included most of the menu bar, much of
  Preferences, the snippets, the mounts and what the newer connection types say. Korean
  also showed nine messages in English whose translation was the English text, and
  Polish one. Each of the seven now translates every message. Each menu bar label has an access key of its own, as do the application menu's
  three items. The **Backspace** choices on the host dialog's Terminal tab are translated,
  as the **Delete** choices beside them already were.
- On a dark theme, a tab ticked in the cluster window could not be read: the theme's light
  text on the yellow. A tab that needs attention was hard to read on its orange. Both
  marks now have dark text whatever the theme.
- A folder could end up with two hosts of the same name, and nothing GCM showed told them
  apart: two rows in the tree and two tabs read the same. **Duplicate Host** could give a
  copy a name the folder had once an earlier copy was deleted. A `gcm.conf` edited or
  merged by hand, or a file imported, brought in whatever it held, two folders of one name
  included, which GCM merges into one. Duplicate Host now gives a copy a name the folder
  does not have. As GCM reads a file, the first host of a name in a folder keeps it, each
  later one becomes *name (2)*, *name (3)* and so on, and GCM lists the hosts it renamed.
  A renamed host's session logs go in a folder of its new name from then on, while its
  earlier logs stay where they were, and `{name}` and its SSHFS mount folder follow the
  new name too.
- **Save Transcript** dropped what a session printed after a full-screen application such
  as `less` or `vim`, when the application started before the screen had filled, as it
  can in a new tab or after `clear`. After `clear` or `reset` it also dropped lines from
  the end of the session, all of them when fewer followed than were erased, which could
  leave the transcript empty. It keeps those lines now.
- **Save Transcript** left out what `clear` and `reset` erased. Both empty the scrollback,
  which the transcript was read from only when a full-screen application started, and once
  at the end. It keeps those lines now. A program that clears only to print its screen
  again, as Gemini CLI does when its window is resized, is in the transcript once. So is
  output of 20 words or more printed again straight after `clear`: the copy before `clear`
  is left out.
- **Save Transcript** left out the last page of a full-screen application that blanked the
  screen before leaving it, as one does under `TERM=xterm-r6` or `rxvt`. A blank screen
  between two pages lost the first of them the same way. It keeps both now.
- **Save Transcript** replayed a session at the size the screen had room for, not at the
  tab's, where the tab was the larger: a tab zoomed out, or a screen scaled up. A
  full-screen application's screens then wrapped and overwrote one another, and none of
  their lines came back. It replays at the tab's size now, whatever the screen.
- GCM quit while the update check was asking GitHub, two seconds after it started, exited
  with the request still running inside it. The test that crashed now and then as it
  exited, on CI, ended at that moment. The check now asks in a process of its own, which
  quitting ends.
- `Ctrl+W`, and **Close Console** in a terminal's menu and the **Terminal** menu, closed
  the tab but left the program in it running, out of sight, until GCM quit. They now end
  its session, as the tab's close button does.
- Closing an RDP tab, reconnecting it or quitting GCM left a folder FreeRDP 3 had mounted
  in `/tmp`, one for every session, which reading `/tmp` then failed on with `Transport
  endpoint is not connected` until it was unmounted by hand. GCM now asks FreeRDP to end,
  and gives it a moment to remove the folder, before closing its tab.
- The Preferences window, and the tooltip of the main toolbar's button that opens it, said
  **Settings** in English, where the menu items that open it, GCM's messages and the
  guides say **Preferences**. In French, Italian, Korean, Polish, Brazilian Portuguese and
  Russian they named it otherwise than the menu items too. The window and the button now
  say **Preferences**, in each language as its menu items do.
- In English, the menu bar's **Hosts** and **Help** shared the access key H, so `Alt+H`
  opened one and then the other by turns. **Hosts** is now `H_osts`, with O for its access
  key as in German and Korean, so `Alt+O` opens it and `Alt+H` opens **Help**.

## [2.1.1] - 2026-10-24

### Added
- The terminal guide has a section on session logs: what logs a saved host and a local
  console, where a local console's logs go, and how to start or stop the log of a tab
  already open. It also says that **Record the raw session** records every session in a
  terminal tab whatever the logging settings, so unticking a host's **Enable Logging**
  does not keep its sessions off disk while recording is on.

### Changed
- The `.rpm` that `make rpm` builds required Python, PyGObject and `expect` alone. It now
  requires GTK 3, VTE and `python3-pyaes` too, under Fedora's names, recommends
  `gtk-vnc2`, and suggests GCM's optional programs, as the `.deb` does.
- The `.deb` suggests FreeRDP 2 as well as FreeRDP 3, as `freerdp3-x11 | freerdp2-x11`,
  and the install line no longer offers FreeRDP 3 where FreeRDP 2 is installed.
- The packages, and the menu entry, describe GCM as it is now, with its remote desktops,
  web consoles and command lines, and the packages name this repository's maintainer.

### Fixed
- Installing the `.deb` without `xdg-utils`, which it only suggests, or where
  `/usr/share/desktop-directories` was missing, left GCM half-configured, as its setup
  script failed. Where `/usr/local/share/applications` existed, the script also put a
  second copy of the menu entry there, which removing GCM left behind. Neither package
  runs a script now.
- A host with a stored password took no input when ssh logged in without asking for the
  password, with a key the server accepts: the tab showed the remote prompt, and nothing
  typed reached it, nor the commands after login. The tab is now yours once the session
  has started. A question ssh asks first that GCM does not answer, such as a key's
  passphrase, is yours to answer too, where it used to leave the tab the same way.
- A host with a stored password started connecting 2 s late, and what was typed into the
  tab in those 2 s became part of the password: an Enter pressed first was sent as an
  empty password, and text typed first went in front of it, each a failed login. GCM
  typed the password into the tab for the connection to read, and no longer does: the
  connection starts at once, and what you type before the login finishes is not part of
  the password. This applies to SSH, Telnet and RDP hosts.
- A host's commands after login were typed 3 s after the connection started, whatever
  the login was doing. A login still asking something then took them for its answer, the
  host key question or a password, and what was typed into the tab before they went
  joined the first of them. An SSH host's commands now go once its session has started,
  and what you type before then goes after them, but for what answers the login: a
  question it shows, a password, and keys with Ctrl.
- With **Record the raw session** or **Let applications write to the clipboard (OSC 52)**
  on, a change of a tab's size reached the program in it only once it printed something
  or a key was typed. A full-screen program waiting for input, such as an editor or an
  agent CLI at its prompt, went on drawing for the old size until then. It now has the
  new size at once, as it does with both settings off.

## [2.1.0] - 2026-10-20

### Added
- One line installs GCM, `wget -qO-
  https://raw.githubusercontent.com/endavis/gnome-connection-manager/main/install.sh | bash`,
  on Ubuntu or another system with apt. It installs the newest release in your home, with
  the packages it needs from apt, a command and a menu entry, and run again it updates GCM.
  Each version goes in a folder of its own, so a GCM already running goes on with the one
  it started with. It can follow `main` instead, or install a given release, and
  `--uninstall` removes it, keeping the configuration. It asks once whether to install
  the optional programs that are missing too, FreeRDP, sshfs, Nautilus and the rest,
  naming them, which the `.deb` now suggests.

### Fixed
- The update check asks this repository for its releases, the `vX.Y.Z` tags, and compares
  versions as numbers. It asked the original author's site, which serves that GCM's
  version, 1.2.1, and compared versions as text, so it could not report a release of this
  one. A newer release shows as information rather than as an error, and the About
  dialog's website is this repository too.

## [2.0.0] - 2026-10-19

### Added
- Releases. GCM is released as `vX.Y.Z` tags in git, 2.0.0 the first, and the
  contributing guide says how one is cut. Nothing is published to PyPI, since a wheel
  cannot supply GTK 3, VTE or PyGObject.
- Under WSL, RDP hosts can open in Windows' own Remote Desktop Connection, `mstsc.exe`,
  chosen once for every host by **RDP client** in Preferences, which shows only where WSL
  finds it. GCM gives it the address, **Display** and a size in pixels, and never the user
  or the password: Windows asks for them in its own dialog, and can save them where a
  policy allows it. While it is chosen, an RDP host's dialog greys out what it ignores:
  the user, the password, the extra arguments, **Resize with the window** and **Desktop
  scale**. It is started with options rather than an `.rdp` file, since Windows now shows
  a security dialog before every connection opened from a file.
- An **RDP** tab in an RDP host's dialog, for how FreeRDP shows the remote desktop:
  **Display** in a window, full screen, or full screen on all monitors; **Resize with the
  window**; **Size**; and **Desktop scale**. Each becomes the FreeRDP option for it,
  before the extra arguments. The dialog refuses a size or scale FreeRDP would refuse.
  Resizing is on by default, so an RDP host saved before now resizes the remote desktop
  with FreeRDP's window. A host whose extra arguments ask for smart sizing is the
  exception, since FreeRDP refuses the two together. Type settings gain a third kind, a
  choice, drawn as a combo box.
- A guide to running GCM on Windows, in Ubuntu under WSL: installing it from a clone, a
  Windows shortcut that starts it, one SSH agent for consoles, mounts and Nautilus through
  keychain and D-Bus, Nautilus and sshfs, setting the scale by hand on a high-DPI screen,
  and the faults that are WSLg's
- The README lists the features the guides gained since its list was written: a host's
  files over SFTP and SSHFS with the Mounted tab, commands on this computer, reconnecting
  a dropped session, **Hide input**, snippets and console windows. A table gives the
  optional programs they use, by Ubuntu package. The developing guide says which packages
  the full test suite uses and what is skipped without each, the layout pages show every
  module, and the screenshot shows the server pane's Servers tab.
- A **Mounted** tab beside the server tree, while anything is mounted with SSHFS in
  `~/mnt`: each mount, by its host's name, to open in the file manager as a folder or over
  SFTP, or to unmount, from its menu, and a double-click opens its folder. The tree has a
  tab of its own, **Servers**, which names the pane in place of the tree's column header.
- An SSH host's files, from its menu in the server tree or the **Servers** menu. **Open
  in File Manager** opens its login folder over SFTP in the file manager your desktop
  opens folders with, given the address alone, never the password. **Mount with SSHFS**
  mounts it at `~/mnt/<host name>` with `sshfs`, with the host's user, port, key file and
  stored password, which reaches ssh through a helper and never a command line. The mount
  lasts until **Unmount SSHFS**, closing GCM or not. Unmounting removes the host's folder
  again, while it is empty, as does a mount that fails, and a failed mount says why in
  ssh's words. A host key never seen is not trusted there: connect once in a console
  first. A host mounted has a ✓ before its name in the tree and the **Hosts** menu, its
  tooltip saying where, and **Servers ▸ Mounted** lists every mount in `~/mnt`
  to unmount, one or all. Both follow mounts made or ended outside GCM too, and a host
  renamed while mounted is still found where it was mounted.
- A console can move to a window of its own, to keep it on another monitor or beside
  another program: **Move to New Window** in its tab's menu or under **View**,
  `Ctrl+Shift+M`, or dropping its tab anywhere but a tab strip. It keeps its session, its
  tab's label and marks, and its log. A console window holds several tabs and no splits,
  and a shortcut pressed there acts on its tab: `Ctrl+F` opens a search box of its own,
  and `F11` makes it fill the screen. `Ctrl+Shift+M` again, **Move to Main Window**, or
  dragging the tab into the main window brings a console back, and closing the window
  brings back every console in it, ending none
- Command hosts. A host of type **command** runs a command line of its own in a tab,
  such as `mosh`, `kubectl exec` or `ipmitool … sol activate`, written on the host
  dialog's Command line tab. It names the host's values as the commands on this computer
  do, each quoted for the shell, and `{password}` gives the command the stored password
  in its environment, as `GCM_PASSWORD`, never on a command line. It needs no address
- A **Snippets** tab in Preferences, in place of the custom commands table, to add, edit,
  file and delete snippets, and **Find Snippet…**, on `Ctrl+Shift+P` and at the top of
  the Snippets menus, which finds one by typing and sends it. A key that types a
  character is refused as a snippet's key without Ctrl, Alt or Super, since it would be
  taken from every console. The cluster window's **Snippets** button sends one to each
  console ticked there, with that console's own host's values
- A dropped session can be reconnected by itself. **Reconnect a dropped session N times**
  in Preferences sets how many attempts, and 0, the default, turns it off. Each attempt
  comes after a countdown in the tab, which a key stops. Only a lost connection starts
  them: for SSH GCM reads ssh's last line, since ssh exits 255 for `~.` as for a lost
  connection, and telnet is never reconnected, since it exits 0 however its session ends
- A host can run a command on this computer before connecting and another after
  disconnecting, such as bringing a VPN up and down, set on the host dialog's Commands
  tab. Connecting waits for the first, in the host's tab, and goes ahead only when it
  succeeds. The second runs once the session ends, however it ends, quitting GCM
  included. `{name}`, `{address}`, `{port}`, `{user}`, `{group}` and `{type}` are
  replaced by the host's own values, quoted for the shell
- **Hide input** in the cluster window, for a password sent to several consoles at once.
  The box becomes a single line that masks what you type, and what you send from it is
  not kept for `Ctrl+Up` to bring back. The terminal guide now describes the cluster
  window, which only its shortcut table had named
- VNC hosts. A host of type **vnc** shows its remote desktop in the tab, drawn by gtk-vnc
  and scaled to fit, logging in with the host's password and user or asking for them. A
  line above the desktop says why a connection failed or ended, and the tab ends as a
  terminal's does. While the desktop has the keyboard it gets every key, GCM's shortcuts
  included. Without gtk-vnc's bindings, GCM runs a VNC viewer in a terminal tab instead,
  and without either it says so
- Web hosts. A host of type **web** opens a web page, such as a server's management
  console or a switch's admin page, in your browser through `xdg-open`, and no tab. Its
  address is the URL, or a host name opened over `https://` with its port unless it is
  443. Without `xdg-open`, or when it reports a failure, GCM says so
- RDP hosts. A host of type **rdp** opens its remote desktop through FreeRDP, `xfreerdp3`
  or else `xfreerdp`, in a window of FreeRDP's own. Its tab shows what FreeRDP prints and
  takes its questions, and GCM types a stored password at FreeRDP's prompt rather than
  putting it on the command line. The certificate question on a first connection is left
  to you, as ssh's host key question is. Without FreeRDP, GCM says so and opens nothing
- A tab you are not watching is now marked when its output stops, not only when it rings
  the bell, so an agent CLI working in another tab shows when it has finished a turn. Of
  Claude Code, `codex`, `agy` and Copilot CLI, only `codex` rings the bell, but all four
  stop drawing when they are done. **Mark tab when output stops for N seconds** sets how
  long to wait, 5 by default, and 0 turns it off. A tab whose session ends while you are
  not watching is marked too. **Notify when the bell rings** is now **Notify when a
  console needs attention**, and covers all three
- The README says what GCM does, with a screenshot of the window and a feature list, before
  it explains how to build it. It also links the specification and the architecture
  decisions, which existed and were linked from nowhere
- `docs/HOSTS-AND-FOLDERS.md`: the server tree, written for a user. Making, renaming and
  deleting folders (and what deleting one takes with it), where a drop lands and which
  drops are refused, the order a folder keeps and how Sort by Name gives it back, host
  ids, and what export and import carry
- The terminal guide now covers **Copy screen if there is no selection**, the three bell
  settings and the window flag, **Word separator**, and what GCM does with a `gcm.conf` it
  cannot read -- including why it refuses to start rather than start empty
- Continuous integration, for the first time: tests, linting, type checking, security
  scanning and a dependency audit on every pull request
- `doit` as the task runner, replacing `just`
- Pre-commit hooks, including conventional-commit enforcement
- A private Xvfb for the tests that drive real GTK windows, so they no longer take over
  the developer's desktop
- A stable `id` on every saved host, so a host can be referred to from outside its own
  record and still be found after a rename or a move. Existing configurations get one
  the first time they are read; nothing reads the field yet (ADR-0001)
- Folders in the server tree can be created, renamed and deleted: New Folder and Rename
  Folder in the tree's right-click menu and the Servers menu, and `F2` to rename. Renaming
  a folder no longer means editing every host in it, and a folder stays when its last
  host leaves (ADR-0002)
- Hosts and folders can be dragged between folders in the server tree. A drop that would
  put a folder inside itself, or a host beside another of the same name, is refused
- The server tree can be put in any order: drop a host or folder on the line between two
  rows and it stays there. A folder you never arrange keeps sorting by name, and Sort by
  Name hands one back to that (ADR-0002)

### Changed
- The host dialog shows a host only the tabs its type uses. SSH's own options, the
  private key, keep-alive, X11 and agent forwarding and compression, moved from
  **Properties** to an **SSH** tab, shown for SSH alone, as **Port forwarding** is.
  **Enable Logging** and **TERM** moved to **Colors and Keys**, renamed **Terminal**,
  which a web host is not shown, nor a VNC host whose desktop GCM draws, since neither
  has a terminal. The box of commands after login keeps ten lines however short the
  dialog gets. The keep-alive and compression level fields are greyed until their boxes
  are ticked, a new host's too, and choosing another type unticks keep-alive, which it
  turns off. Hosts are saved as they were
- Custom commands are snippets: named, filed in folders, listed by name in the
  **Snippets** menus, and kept and sent without a key as well as with one. A snippet can
  name the values of the tab's host, `{name}`, `{address}` and the rest, typed as they
  are, and `{?Label}` asks for a value as it is sent. `gcm.conf` keeps each as a
  `[snippet <id>]` record. GCM takes up the old `shortcutN` and `commandN` pairs once,
  and writes each snippet with a key back as a pair for an older GCM
- Connection types moved out of `app.py` into `utils/connections.py`, one class per type,
  and the host dialog lists them from there rather than from the glade file. A new type
  adds a class instead of a branch in each place that compared a host's type by name.
  Every host opens with the same command as before
- A connection type can have settings of its own. The host dialog shows them on a page
  of that type's own while it is chosen, and a host saves them in its section of
  `gcm.conf` as `<type>.<name>`, so copying, exporting and importing a host carry them.
  No type has any yet: VNC and RDP in a tab will be the first. An option with a dot in
  its name in a host's section is now kept when GCM saves, rather than dropped
- A tab can hold something other than a terminal, which VNC, web views and RDP in a tab
  will need. Every tab is opened the same way, and what acts on a tab first asks whether
  it holds a terminal: one that does not can be renamed, closed, split and moved between
  panes, and terminal actions leave it alone. Nothing opens such a tab yet
- `docs/SPEC.md` says at the top that it specifies a Qt 6 port that is not being built, so
  it can no longer be mistaken for a description of the program. It was the only account of
  folders anywhere
- Configuration lives in `~/.config/gcm/` on a new installation, honouring
  `$XDG_CONFIG_HOME` where it is set. One that already has `~/.gcm/` goes on using it, in
  place: nothing is copied or moved, and moving the directory yourself is all it takes to
  switch. `.gcm.key` and the default log root follow `gcm.conf`, and an existing
  installation's logs stay where they are, since its log path is written into `gcm.conf`
  on every save
- A tab's label is cut at 30 characters, so one long name no longer pushes the other tabs
  behind the scroll arrows at the ends of the tab strip. The cut is only what is drawn:
  the tooltip and the open-console list still give the whole label, and renaming or
  closing a tab asks about the tab's own name
- Collapsed folders in the server tree are remembered by folder rather than by row
  position, so a change in the shape of the tree no longer leaves the wrong folders
  collapsed. The positional setting is still written for older versions
- Folders in the server tree are stored as records of their own in `gcm.conf`, with each
  host filed under one by id. `group` is still written, derived from the folder, so older
  versions read the file unchanged. An existing configuration converts the first time it
  is read, and nothing changes on screen (ADR-0002)
- Custom-key parsing and font-scale clamping moved out of `app.py` into
  `utils/shortcuts.py`, tested without the `gi` stub
- Session-log naming moved out of `app.py` into `utils/logpaths.py`, with the log root
  passed in rather than read from `conf`
- `Host` and `HostUtils` moved out of `app.py` into `utils/hosts.py`; their passphrase
  and legacy-format flag are now arguments rather than defaults read from globals
- Password encryption moved out of `app.py` into `utils/crypto.py`, where it is tested
  directly rather than through the `gi` stub that hid a real fault in it
- Python floor raised from 3.8 to 3.12, matching what was actually being used and tested
- Default branch renamed from `master` to `main`
- Buffer size and Show the program title in the tab now reach the consoles already open
  when Preferences is closed with OK, not only the ones opened afterwards. Shrinking the
  buffer drops the oldest lines of a session that holds more
- So do the font, the colours, Transparency, Word separator and Audible bell. A host with
  colours of its own keeps them, and a console keeps its zoom when the font changes

### Fixed
- The developing guide said WSLg sets `GDK_SCALE=2.25`. It sets no scale at all: a
  launcher that scales GCM does, and a shell in one of GCM's tabs inherits it
- A new tab took the keyboard again 200 ms after it opened, from wherever it had gone by
  then. A tab opened in that time lost it for a moment to the one before it, hidden
  behind it, and a click into another pane in that time was undone. It now takes the
  keyboard again only while it is still the tab in use
- The About dialog's **Close** button did nothing, so only Escape or the title bar's
  close button closed it. It closes the dialog again
- A host's own colours were saved a digit short when their red, green or blue was under
  16: Solarized dark's background, `#002b36`, was saved as `#02b36`. GTK cannot read most
  colours saved so, and the host's console and dialog showed them as white. Each colour is
  now saved as six digits and comes back as picked. One saved short before could have
  been more than one colour, so it shows white until it is picked again
- The server tree's second row colour went wrong the same way on a dark theme, and GTK
  warned as it drew each row that it did not know the colour. On a tree too dark for it to
  be darker than the first, with a red, green or blue under 14, it is now lighter
- The server tree's alternating row colours went wrong when a folder was opened or
  closed. Closing one left it the same colour as the folder below it, and opening one that
  GCM had started with closed showed all its hosts in one colour. The rows are painted
  again whenever a folder opens or closes, and when the theme changes
- A host's commands after login that held a backslash and an n, such as `printf 'a\nb'`,
  came back from a restart with a new line in their place. Saved now, they come back as
  written, and an older GCM still reads them as it always has; saved before, they cannot
  say which they held, and are kept as GCM has been sending them
- A custom command that held a backslash and an n came back from a restart with a new
  line in their place. One saved now comes back as it was written; one saved before
  cannot say which it held, and is kept as GCM has been sending it. The menubar also
  left out each `_` in a command
- Ctrl+click on a link did nothing where GIO finds no browser, as under WSLg: GTK raised
  `Operation not supported` and nothing opened. Links now open through `xdg-open`, as web
  hosts do. An email address now opens as `mailto:user@example.com`, not
  `mailto://user@example.com`, which a URI parser reads as a user at a host, with no
  address in it. And a scheme in capitals, such as `MAILTO:`, now reaches its handler:
  `xdg-open` looks one up by the scheme as written, and found none
- With the keyboard in the server tree or the search box, a console shortcut acted in the
  pane of the last terminal GCM had given the keyboard to: a new tab's, say, or the one
  left showing by a split. Clicking into a terminal did not count, so after a click into
  the other pane, Ctrl+W closed a tab in the first. A shortcut now acts in the pane you
  were last in
- An item chosen from a terminal's menu acted on the terminal with the keyboard. After a
  split, with the keyboard in one pane, the menu of a terminal in the other pane pasted
  into, cleared, cloned or closed the terminal you were typing in. It now acts on the
  terminal you opened it on
- A console shortcut could act on a tab other than the one in use. Once a tab's menu had
  been opened and dismissed, the next paste went into that tab, or Ctrl+W closed it,
  though another tab was showing and had the keyboard. Clone, Reset and Reconnect by key
  acted on the last tab whose menu had been opened, and did nothing before any had been.
  A shortcut now acts on the tab showing in the pane you are typing in, and an item in a
  tab's menu on that tab
- The account of how stored passwords are encrypted, in `utils/crypto.py` and `AGENTS.md`,
  named the cipher mode as CTR. It is OFB. The two agree on the first 16 bytes only, so
  code written from that account would read a password shorter than 16 bytes and garble
  any longer one
- A host with a stored password trusted a host key it had not seen before, without
  asking. GCM answered ssh's question itself and went on to type the password, so a first
  connection sent the stored password to whichever server answered. The question is now
  yours, as it is for a host without a stored password, and GCM types the password once
  you have answered `yes` or pasted the fingerprint. To have new keys trusted without the
  question, add `-o StrictHostKeyChecking=accept-new` to the host's **Extra arguments**;
  ssh still refuses a key that has changed
- A host with a stored password whose ssh was killed by a signal ended with the status of
  a clean exit, so **Only on clean exit** closed its tab. It now ends with 128 and the
  signal's number, as a shell reports it, so Ctrl+C at the host key question leaves the
  tab open
- A host with a stored password showed nothing that came before its login: the banner,
  telnet's own lines, and on a first connection ssh's question about the host's key,
  which GCM answers for you. The key's fingerprint, and ssh's warning that it had been
  added to the known hosts, never reached the tab, though the key was trusted all the
  same. A tab now shows all of it as it arrives, as for a host without a stored
  password. That includes the prompts GCM answers, but never the password
- A host with a stored password that could not connect left an empty tab, with nothing to
  say why. The error ssh or telnet gave, such as a name that does not resolve or a port
  that does not answer, never reached the tab. It does now, as it always did for a host
  without a stored password
- **Close console** set to **Only on clean exit** never closed a tab. It asked the terminal
  for the exit status in a way VTE no longer supports, which failed on every session end
  and left the tab open. It now goes by the status the session ended with, and a tab it
  keeps open is marked like any other whose session ends while you are not watching
- With **Close console** set to **Always** or **Only on clean exit**, closing a tab by hand
  raised an error. It showed only on stderr, and the tab closed anyway
- An SSH host whose key check failed ended with the status of a clean exit, so **Only on
  clean exit** would have closed the tab over the message. It now ends with ssh's own
  status
- Two copies of GCM opening the same host at the same moment, one logging the session and
  the other only recording it, can no longer give both sessions the same number
- Two tabs for one host opened together -- by naming it twice on the command line, say --
  no longer record into the same `.raw` when text logging is off. Each takes a number of
  its own
- A session's raw recording and its timing file now take the same number as its text log.
  They were numbered separately, so after a session that was not recorded, the next one
  wrote `002.log` beside `001.raw`. A reconnected tab now adds to its recording instead of
  starting another, the way its text log already carries on in the same file
- `docs/TABLE_OF_CONTENTS.md` had a "For Users" section listing eight documents about
  pyproject-template and none about GCM, because it filters on frontmatter and none of this
  project's nine documents had any. They have it now, under headings of their own -- Using
  GCM and Working on GCM -- with the template's list kept separately and labelled as what it
  is. `mkdocs.yml` was missing the hosts-and-folders guide and the ADRs; tests now hold the
  nav and the docs directory to each other
- The README no longer writes the version out -- twice, in prose and in an `apt install`
  command, outside the test that keeps the other four copies in step. `make deb` names the
  file it wrote, and the install command takes a glob
- The README's development-phase roadmap claimed the test suite was still to be written,
  as did `docs/PROJECT_STRUCTURE.md` in two places. The roadmap is gone from the front page
  and the claims are corrected; the lint and test figures that used to be quoted are left
  to `doit check`, which keeps them
- Unticking the checkbox on a host's Commands page discarded the commands when the
  dialog was closed; the tick is now stored separately, so it only decides whether
  they run
- The README and the developing guide still told a reader to install and use `just`
- Session logs were written to `logs/session/` rather than the host's own directory
- The encryption key protecting saved host passwords was generated with `random.random()`
- Saving a preference containing a double quote raised `SyntaxError` and silently failed
- Every translation catalog carried duplicate message definitions, which `msgfmt` rejects
- The application reported version 1.2.1 while the package said 1.2.0 and the `.deb` 1.2.2
- Passwords in a config predating the `version` key all decrypted to nothing: the legacy
  XOR helpers raised `TypeError` on Python 3 and swallowed it, and test shims hid it
- A `gcm.conf` with a repeated section, which is what merging two copies by hand
  produces, stopped GCM starting: no window, and the reason only on stderr. A repeated
  host or folder is now kept as an entry of its own and a verbatim copy dropped, and an
  import reads such a file too
- A `gcm.conf` that cannot be read in full now stops GCM before its window opens, with a
  message saying what is wrong and where. One it could not open at all used to start it
  empty, and closing the window then wrote that empty list over the file
- Saving dropped the `[keys]` section from `gcm.conf`, so a custom key sequence lasted one
  session. A save now keeps every section GCM does not write itself, read from the file
  as it is on disk, so a `[keys]` edit made while GCM runs survives too
- A `gcm.conf.tmp` left behind by an interrupted save made every later save fail, so each
  session's changes were lost at close, with the error only on stderr
- A save wrote over a `gcm.conf` broken by hand while GCM ran, losing the edit. A file it
  cannot read is now kept aside as `gcm.conf.unreadable-<time>` first
- The terminal guide's example for rebinding a shortcut put the key where the command
  goes, so following it changed nothing and nothing said why
- Save Transcript on a session with no recording said to turn on `raw-session-log` in
  `gcm.conf`, which never takes effect while GCM runs. It now names the checkbox that has
  been in Preferences all along, Record the raw session
- The terminal guide gave only a `gcm.conf` line for settings that have a control in
  Preferences, and an edit to that file while GCM runs is written over. It now names each
  control and says whether a change applies straight away or to sessions opened after it
- The terminal guide's paste example put a `;` comment after each value, which GCM reads
  as part of the value. Copied as written, all three settings were rejected and the
  defaults used
- The terminal's menu could not be opened with default settings: right-click pastes, and
  nothing else opened it, though the terminal guide sent readers there. Ctrl+right-click
  now opens it whether or not right-click pastes; it used to paste like a plain one
- The terminal guide named the View buffer menu item by its Spanish source string,
  Ver buffer
- A value in `gcm.conf` that GCM could not read was replaced by the default at the next
  save, with only a line on stderr to say so. The line is now kept as written until the
  setting is changed, and GCM lists such values in a notice when it starts
- Renaming the tab of a session that had ended made it look live again: the grey,
  struck-through label went back to plain text
- Once more lines had been printed than Buffer size holds, View buffer and Save buffer
  to file left out the newest output, the screen included, and opened with an empty
  line for every line dropped. They now hold the same lines as Copy All
- Split and Unsplit reset the tabs they moved. The title the program had set, a rename,
  the grey strikethrough of an ended session and its Reopen menu item, and the marks
  the bell and the cluster window leave were all lost. A tab now moves with its label
- Closing the Preferences window in the instant it opened left a repeating idle behind,
  and GCM froze the next time a console was opened. A probe found it; no user is known
  to have hit it

---
title: "Session Logs, Recording and Transcripts"
description: "What GCM writes of a session and reads back, and why: the relay a session runs under, the names of a session's files, and the transcript rebuilt from a raw recording"
audience:
  - contributors
tags:
  - gcm
  - gcm-dev
  - design
---

# Session Logs, Recording and Transcripts

Design notes for what GCM writes of a session and reads back: the relay a session runs
under, `src/gnome_connection_manager/relay.py`; the names of a session's files,
`src/gnome_connection_manager/utils/logpaths.py`; and the transcript rebuilt from a raw
recording, `src/gnome_connection_manager/utils/transcript.py`, which the code in
`src/gnome_connection_manager/app.py` drives. They say why each choice was made, what was
measured and with which versions, and what was rejected. They were moved here from
`AGENTS.md` (#430).

## The relay

`src/gnome_connection_manager/relay.py` is a PTY relay run as its own process. When OSC 52
or raw recording is enabled, sessions are spawned *under this* rather than directly, so it
sits in the byte path between the child and VTE. It forwards bytes unmodified, watches for
OSC 52, and can tee the stream to disk. VTE keeps its C read path and a stall here cannot
freeze the interface. `relay_command` starts it with `childpython.module_command`, not as
`python -m` (#415). A change of the tab's size reaches it as SIGWINCH, and
`on_sigwinch` passes the size on itself. Python retries a `select` a signal
interrupted once the handler has run (PEP 475), so a size left for the loop reached an
idle program only when a byte next went through, measured (#319). Python runs a handler
only when its eval loop next checks, so a SIGWINCH landing after the last check and
before `select` entered the kernel left `select` blocked all the same: 4 of 48 first
resizes lost under load (#478). `relay` therefore sets `signal.set_wakeup_fd` to a
non-blocking pipe, watches its read end in `select` and drains it, so that the signal
wakes the loop and the handler runs. The pipe is made only once the handler is set, which
only the main thread can do. `relay` makes the
program's pty itself, with `os.openpty`, and sizes it before it forks. `pty.fork` starts
the program first, and measured under load, a program that read its size at once then
read 0 by 0 (#339). It sends every OSC 52 write it finds, the two of a pair included:
whether they are one copy is for GCM to say, in `RepeatFilter` in
`src/gnome_connection_manager/utils/osc52.py` (#393).

When the program has let go of its terminal, `relay` gives it time to exit before it closes
its own end of that terminal (#667). Closing it hangs up a program that still runs, and the
hangup takes the place of the program's own status. `data/scripts/ssh.expect` closes its
terminal a moment before it exits, so a session of a host with a stored password ended with
129, a hangup, where its ssh had exited with 0 (ten runs of ten, with a fake ssh), and a tab
set to close only on a clean exit stayed open. `exit_status_within` asks with `waitpid` and
`WNOHANG` every `EXIT_POLL`, a millisecond, for up to `EXIT_WAIT`, a second, and looks once
before it first sleeps, so that a program that has already exited costs no time. Only a
program still running when the wait is over is hung up, and its status is then the hangup's,
as it was for every program before.

A second is about thirty times the longest wait measured. That was on Ubuntu 26.04 with
Python 3.14.4 and expect 5.45.4, 100 runs each, by a probe that does what `relay` does up to
its read loop and then asks `waitpid` every 0.2 ms with the master still open.
`data/scripts/ssh.expect` with a fake ssh exited at most 0.77 ms after the read of its
terminal failed, 0.52 ms at the median. With the probe and everything it started on one CPU
that nine busy loops shared, so that each program had about a tenth of it,
`data/scripts/ssh.expect` took at most 31.9 ms, a Python program that closes its descriptors
0 to 2 and then calls `os._exit` at most 33.4 ms, and `sh` at most 12.7 ms. Every status in
those runs was the program's own. On Ubuntu 24.04, which CI runs, with Python 3.12.3 and the
same expect 5.45.4, the same probe measured at most 0.83 ms for `data/scripts/ssh.expect`, and
at most 27.9 ms with the tenth of a CPU. A second is also `END_WAIT` in
`src/gnome_connection_manager/app.py`, and it is all the time that a program which closes
its terminal and runs on can delay the end of its tab, which it is hung up at then, as it
always was. The relay polls and does not wait on a pidfd: pidfd_open needs Linux 5.3 and can
be refused, so the poll would be needed as its fallback as well, to gain at most the
millisecond between two looks.

The call is after the read loop, inside its `try`. All three `break`s of the loop reach it,
and an exception, such as SIGINT's KeyboardInterrupt, skips it: the cleanup that follows
closes the master, which hangs the program up at once. SIGHUP, which the kernel sends the
relay when VTE closes the tab's terminal, and SIGTERM end the relay at once, and the kernel
then closes its master, so what ends the relay ends its program whatever it was waiting for.
Measured with a prototype of the wait, the relay as a process on a pty of its own and its
program asleep for 30 s: closing the pty's master, and sending the relay SIGTERM, each ended
the relay and, within the 10 ms the probe looked at, its program, with the wait unspent. The
recording is written unbuffered, so a relay ended during the wait loses none of it.

## Testing the relay

`tests/test_osc52.py` runs the relay on a pty that is its controlling terminal, since
only then does a resize signal it. `tests/test_relay.py` calls `relay()` in pytest's
own process instead, with a pty or pipes of the test's in place of `sys.stdin` and
`sys.stdout`, so that mutmut sees its mutants reached (#337). The relay holds the test's
thread until its program ends, so what a test does meanwhile, a resize among it, runs
from a timer's SIGALRM, and the resize is a SIGWINCH the test sends itself.
`held_up_after_fork` holds the relay up once it has started its program, as load does,
so that what a test finds the program first sees does not hang on the scheduler.
`test_a_pair_of_clipboard_writes_sets_the_clipboard_once` sends a pair through it, at
once and 3 ms apart, and gives what arrives to the real `Wmain._apply_clipboard_message`
with a clipboard that counts its sets (#393). It prints nothing, as `sys.stdout` stays a
stand-in until teardown, and holds the clock still only once the relay has returned,
since the relay's own limit reads it.
`test_a_resize_that_lands_before_select_still_wakes_the_relay` sends the SIGWINCH from a
helper thread with `signal.pthread_kill`, so that only the C handler runs, as when the
signal lands before `select`, and no timer interrupts `select`: without the wakeup fd
nothing wakes the relay until the program ends. `_IDLE_PROGRAM` in `tests/test_osc52.py`
writes with `os.write` and sleeps in short steps, as a handler's `print` can reenter a
print and a long sleep can lose the signal (#478).

The wait for a program that has closed its terminal (#667) is tested in three places:
`relay()` and `exit_status_within` in pytest's own process, the relay as a process of its
own, and a real tab. `tests/test_relay.py` runs a shell that lets go of its terminal with
`exec <&- >&- 2>&-`, in
`test_a_program_that_closes_its_terminal_before_it_exits_keeps_its_own_status`, and then
exits 7 after 1 ms or 50 ms, exits 0 after 50 ms, or ends itself with SIGTERM after 50 ms.
It uses the real `EXIT_WAIT`, of which the longest of those sleeps is a twentieth, and each
gave 129 before the wait. The tests that need a program the wait does not outlast, or one
that does outlast it, cut `EXIT_WAIT` with `monkeypatch`.
`test_a_program_that_closes_its_terminal_and_runs_on_is_hung_up_after_the_wait` cuts it to
0.3 s, runs a program that sleeps for 30 s, and expects 129 after at least 0.3 s, and
`run_relay` raises `HungError` should the program never be hung up.
`test_the_relay_waits_for_the_program_and_not_only_for_its_output`, whose program ignores
the hangup, cuts it to 0.05 s. A test that cuts the wait leaves a mutant of the constant's
value alive, so `test_the_wait_is_about_a_second_and_the_looks_a_few_milliseconds_apart`
pins `EXIT_WAIT` and `EXIT_POLL` apart from their behaviour, with the measurement above in
its docstring.

`exit_status_within` is tested alone as well:
`test_a_program_that_has_exited_is_not_waited_for` starts a program with `os.posix_spawn`,
waits for it with `os.waitid` and `os.WNOWAIT`, so that it is not reaped and its status is
still there, and replaces `time` in the relay with a namespace whose `sleep` fails: a sleep
before the first look fails it, and so does a clean exit taken for a program still running.
`test_the_looks_are_a_poll_apart_until_the_deadline_and_then_it_gives_up` runs it on a clock
that only `sleep` moves, with `waitpid` faked, and sees the looks at 100, 101, 102 and 103 s
of a wait of 3 s, the last being the deadline, which ends the wait.

`test_what_ends_the_relay_ends_its_program` in `tests/test_osc52.py` starts the relay as
`python -c` with `relay.EXIT_WAIT` set to 60, so that it is still waiting when the test ends
it, and a program that holds the write end of a pipe and sleeps. The tab closing, SIGTERM
and SIGINT each end the relay, with the program's terminal open and closed, and the pipe
must end within 30 s, which it does once the program has been hung up. It passes without the
wait: it guards against a wait that delays a hangup. With the call moved into the cleanup,
the wait held up SIGINT, and the test failed. `_on_a_pty_as_a_tab` there gives the relay its
pty as its controlling terminal, as the resize tests need it.

`tests/test_command_hosts.py` has the scenario `a-clean-end-under-the-relay-closes-its-tab`,
against real GTK: Close console is Only on clean exit, raw recording is on, and a command
host's line lets go of its terminal and then exits 0. The tab must close, which it did not
while the session ended with 129. The program is a stand-in and not
`data/scripts/ssh.expect`, so that the scenario depends on nothing in that script.

## A session's files

`src/gnome_connection_manager/utils/logpaths.py` holds the naming and layout for session logs:
`<log_dir>/<group>/<name>/<user>-<YYYYMMDD>-<NNN>.log`, plus the containment check that
keeps a free-text group from escaping the log root. Two sanitizers on purpose —
`sanitize_log_name` guards a filesystem path, `sanitize_tab_title` guards a widget that
ends at `set_markup`. `truncate_tab_label` is a third thing again: it cuts the whole
composed label at `TAB_LABEL_MAX = 30` so one tab does not push its neighbours behind the
notebook's scroll arrows, which `sanitize_tab_title`'s per-title 40 cannot do -- the host
name and a rename are part of the label too (#190). A cut, not a Pango ellipsis: measured,
an ellipsized label reports the ellipsis as its minimum width and the tab collapses to
34px, and `set_width_chars` as a floor then pads a `Local` tab out from 66px to 223px.

`session_prefix` names where a session begun now would put its files, before their number.
`session_stem_for` and `session_folder` both read it, so that the folder **Open Log Folder**
opens (#591) is the one a session logs in, and is not worked out a second time. It is the
folder of the host as it is now: GCM keeps no record of where earlier sessions went, so the
older logs of a host renamed or moved since are elsewhere. Where there is no folder yet, GCM
says where it looked and makes none, as an empty folder would say less.

## One number for a session's files

Pure of GTK and of configuration: the log root is an argument, and
`app.py` keeps a `session_file_for` wrapper that supplies `conf.LOG_PATH` and keeps the
number it chose on the terminal as `session_stem`. A session's `.log`, `.raw` and
`.timing` are opened at different times -- the recording again on every reconnect --
and when each chose its own number, `002.log` sat beside `001.raw` (#200). A number is
free only while none of `SESSION_SUFFIXES` uses it, and choosing one creates the file
asked for, empty and exclusively: the relay creates a recording about 35 ms after the
spawn, and until then a second tab for the host took the same number (#202). The claim
is then checked against the number's other files and backed out of if one appeared:
the exclusive create settles two GCM instances claiming the same file, not one
claiming the `.log` while another claims the `.raw` (#204). So an empty `.log` is a
session's own reservation, not an earlier log to append to -- `set_terminal_logger`
reads its size, not whether it exists.

## Rebuilding a transcript

`src/gnome_connection_manager/utils/transcript.py` rebuilds a readable transcript from a
raw recording: restores the write boundaries from the `.timing` sidecar, coalesces each
burst of writes back into the frame it drew, tracks which screen the stream is on, and
decides what a new alternate-screen frame actually added. Pure, so the heuristics are
testable without a display; the emulator driving it is `TranscriptReplayer` in `app.py`.

## The alternate screen

VTE 0.76 does not clear the alternate screen for `?47h`, measured, so a sample taken
straight after one shows what an earlier session left there. `AltScreenScanner`
reports a switch with the chunk it ends, and `TranscriptReplayer._plan` feeds a run
that is only a switch together with the frame after it, so that no such sample is
taken (#340).

## Reading the primary screen

`TranscriptReplayer._harvest` reads the primary screen's new rows by the
cursor's row: at a switch up to it, since output goes on from there once the
alternate screen is left, into rows that a screen not yet full has empty, and at the
end to a screen below it (#344). Not by the vertical adjustment: ED 3, which `clear`
sends, and a reset drop the scrollback even when it is unlimited, measured, and the
adjustment then counts from 0 again.

## What a clear or a reset drops

What they drop is read before they go in (#362):
`_plan` cuts a primary run before each of `ERASES` with `split_at_erases`, and
`_harvest_erased` reads up to the cursor for ED 3 and a screen below it for a reset.
It keeps those rows waiting in `_erased`, and `_keep` adds them with the lines after
them, less what `unreprinted` finds those print again. Gemini CLI clears and prints its
screen again on every resize, measured, so keeping all of it put the screen in one
transcript 17 times. A redraw is told by its first `REPRINT_WORDS` words, and a line
goes when each of its words is in a run of `RUN_WORDS` that the redraw prints. Words,
so that a redraw at another width still matches, and anywhere in the redraw, since
Gemini CLI printed its screen twice after some clears, measured: matched in one
stretch, its screen was in the transcript 8 times.

## Blank frames

`ScreenTracker.feed` passes over a
frame with no text, so the next is compared with the page before it, and `flush` gives
that page if the screen ends blank (#363). A blank holds none of the text
`screen_replaced` needs, so a program that blanked its page before leaving the
alternate screen, as xterm-r6's rmcup does, lost it, and a blank between two pages
lost the first, measured. A frame with a line or two of text still replaces a page
without emitting it.

## The replay's size

`TranscriptReplayer.start` puts its terminal in a
`Gtk.OffscreenWindow`, which no screen holds to its size (#365). GTK holds a window to
the screen's size, VTE's grid shrinks with its allocation, and `get_text_format` reads
only as far as that reaches: measured, a tab of 274 by 71 replayed at 239 by 63 on a
1920x1080 screen, and none of a full-screen frame's rows came back. An offscreen
window gives the terminal its least size, a grid of 2 by 1, so once it is shown the
grid is set again and the terminal asks for its natural size, which `check_resize`
applies before the window is hidden.

## The time a long recording takes

`coalesce` and the merge in `TranscriptReplayer._plan` added each write, and each primary
run, to the bytes gathered so far, and every addition copies them all, so Save Transcript
held the window for a time that grew with the square of the recording (#613). Measured with
512-byte writes on Python 3.14.4, 10 MB took 4.2 s and 30 MB took 44 s, in `coalesce` where
the recording was one burst and in the merge where each write was a frame of its own. Both
now gather the pieces in a list and join it once, and `_plan` takes 0.1 to 0.3 s at 30 MB.

What stays on the main loop was measured at 30 MB of plain output against real VTE 0.84 on
an Xvfb of its own. After the plan the replay took 0.71 to 0.75 s in three runs, and the
main loop ran no timer for 0.70 to 0.73 s of it: VTE parsing the feed, about 0.2 s, and then
the last step, 0.53 to 0.55 s. That step took 1.05 s until `unreprinted`, which `_keep` calls
for each read, was made to return first when nothing was erased: it read the words of every
line that followed, to look for a redraw of an erase there had not been. Of what is left of
it, about 0.5 s is `_harvest(final=True)`, one call of `get_text_range_format` over some
362,000 lines. That is left. Reading it in slices would give the main loop a turn between
them, but it would change the transcript too: VTE reads the rows of a line that wraps as one
line, and a read cut between two of them reads it as two (measured on VTE 0.84, a line of
200 characters at 80 columns). And `_harvest`'s callers do not expect a replay that yields in
the middle of it.

`AltScreenScanner.split` looked for each of the six switches again from the same place after
each one it found, and a switch with no more of it in the frame was read to the frame's end
every time, so a frame that held many switches cost its size times their number (#647).
Measured on Python 3.14.4 with one burst of 31.5 MB, made of one line of log output
repeated with 1049h and 1049l by turns spread evenly through it, none took 0.079 s, 10 took
0.37 s, 100 took 2.03 s and 300 took 6.09 s. It now searches the frame once, for all six at
a time, with `finditer` over one pattern made from `_MARKERS`, and the same four bursts took
0.009, 0.011, 0.010 and 0.010 s, cut to the same runs: a digest of their lengths and screens
is the same before and after for each. Each figure is the best of three runs, but the burst
of 300 is run once, and in three runs of the whole set it took 0.010 to 0.016 s. The six
begin with ESC and hold no other, and none begins another, so no two matches overlap and
they come in the order the old search found them. A part of a switch that a write ends with
is still held for the next write. A frame is a burst of writes less than `FRAME_GAP` apart,
so a session had such a frame only where that much output, with that many switches in it,
arrived with no pause.

`tests/test_transcript.py` keeps the old `coalesce`, merge and scanner as `old_coalesce`,
`old_plan` and `OldAltScreenScanner`, and holds the new code to theirs. The plan is held to
the old one over random recordings of fixed seeds and every scenario of the replay tests. The
scanner is held to the old one chunk by chunk, for its runs, its screen and the bytes it
holds back: over the same recordings, as their writes were made and cut again at other
places, since the writes alone rarely end a switch in two; over each of the six cut at every
place on each screen; and over bursts of 300 switches drawn from all six, among text that is
near a switch without being one, whole and cut at places a switch can be cut. It counts what
`+` copies, with a `bytes` subclass, and what `bytes.find` reads, with another, and asserts
no time, which would be flaky. The old scanner is counted too, so that the count is shown
to see what it should: measured with a burst of about 1 MB, it read 26.9 times the burst
for 10 switches and 607 times for 300, where the new one reads none of it. Neither count
can see a join of everything gathered for each write, which is quadratic as well, nor a
search that reads the burst again after each switch by another call than `find`: only a
review can. Not Hypothesis: it is a development dependency that no test of GCM's imports,
`--strict-markers` is on with no `property` marker registered, and there is no settings
profile.

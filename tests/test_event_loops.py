"""What GCM's `while Gtk.events_pending()` loops wait for (#632).

Such a loop runs any handler that is due in the middle of the code that called it, and never
ends while one keeps asking to run again: #175 froze GCM that way. `app.py` has three, in
`GladeComponent.__init__`, `GladeComponent.show_dialog` and `Wmain.addTab`, each kept for what
was measured without it, in the comment beside it. A fourth, in `spawn_command`, went: nothing
measured differed without it.

- The first test reads `app.py` and holds the loops to those three functions, the count
  AGENTS.md gives. A new loop has to be argued as these were, and named here.
- The second runs real GTK. `spawn_command` waits for nothing: an idle queued before it runs
  only once it has returned, so no handler of another tab runs in the middle of `start_session`.
- The third runs real GTK. `addTab`'s loop is what gives a tab's program the size of its tab. A
  program that reads `stty size` as it starts reads a terminal's size before its first layout,
  24 rows by 80 columns, unless the loop has let the layout happen. The program is a script that
  does that, run as a local tab's shell and as the ssh of a remote host with no password, in the
  first tab, a later tab, a split pane and a console window, one tab at a time.
- The fourth runs real GTK, and is the burst the third leaves out: ten hosts opened at once, as
  a folder's Connect opens them. The loop ends when nothing is ready, before GTK's layout pass is
  due, so a terminal can still have no size when its program is spawned, and VTE gives that
  program a pty of 80x24 (#688). `addTab` then has the terminal's own window lay itself out at
  once. The test reads the terminal as `vte_run` is called, which is the pty the program is
  given, and not what the program reads later, which is usually right by then. It runs in the
  main window's pane, there with a command before connecting too, which `run_before_command`
  spawns and `start_session` does not, and in a console window, where the window to lay out is
  not the main one.

Each scenario runs in a process of its own, on the suite's display, which has no window manager.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "src" / "gnome_connection_manager" / "app.py"

# The functions of app.py that run GTK's main loop by hand, each with its reason in a comment
# beside the loop (#632). AGENTS.md counts them.
WAITS = {"GladeComponent.__init__", "GladeComponent.show_dialog", "Wmain.addTab"}

# What such a loop asks of GTK: whether anything is pending, and one turn of the main loop.
MAIN_LOOP = {"events_pending", "main_iteration", "main_iteration_do"}


def running_the_main_loop(source: str) -> set[str]:
    """The functions in `source` that use Gtk.events_pending, Gtk.main_iteration or
    Gtk.main_iteration_do, each as `Class.method`, or by its plain name.

    One defined inside another is named through it, so a loop in a closure is a name of its
    own, and not the function it is in.
    """
    found: set[str] = set()

    def walk(node: ast.AST, scope: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            inner = scope
            if isinstance(child, ast.ClassDef | ast.FunctionDef | ast.AsyncFunctionDef):
                inner = (*scope, child.name)
            elif (
                isinstance(child, ast.Attribute)
                and child.attr in MAIN_LOOP
                and isinstance(child.value, ast.Name)
                and child.value.id == "Gtk"
            ):
                found.add(".".join(scope))
            walk(child, inner)

    walk(ast.parse(source), ())
    return found


def test_only_three_functions_of_app_run_the_main_loop_by_hand() -> None:
    """The scan is held to the sources it must and must not flag, then read over app.py."""
    source = textwrap.dedent(
        """
        class Window:
            def method(self):
                while Gtk.events_pending():
                    Gtk.main_iteration()

            def queues(self):
                def closure():
                    Gtk.main_iteration_do(False)

                GLib.idle_add(closure)

        def plain():
            return Gtk.events_pending

        def quiet():
            GLib.idle_add(print)
        """
    )
    assert running_the_main_loop(source) == {"Window.method", "Window.queues.closure", "plain"}

    found = running_the_main_loop(APP.read_text(encoding="utf-8"))

    assert found == WAITS, (
        f"app.py runs GTK's main loop by hand in {sorted(found)}; the three that #632 argued "
        f"are {sorted(WAITS)}. A loop runs any handler that is due in the middle of its caller, "
        "and never ends while one keeps asking to run again (#175). Measure what a new one waits "
        "for and what breaks without it, say so in a comment beside it, and then name it here "
        "and in AGENTS.md."
    )


# The program a tab runs reads its terminal's size as it starts, a few milliseconds after the
# spawn, and appends it to a file under its tab's name. A local tab runs it as its shell, and a
# remote host with no password runs it directly as its ssh, so nothing reaches the network.
_SCRIPT = r'''
import os, sys, time
scenario, root = sys.argv[1], sys.argv[2]
arguments = sys.argv[3:]
first = arguments[0] if arguments else ""
os.environ["HOME"] = root; sys.argv = ["gcm"]
SIZES = os.path.join(root, "sizes")
PROGRAM = os.path.join(root, "program")
with open(PROGRAM, "w") as out:
    out.write("#!/bin/sh\n")
    out.write('echo "$TEST_TAB $(stty size)" >> ' + SIZES + "\n")
    out.write("exec sleep 30\n")
os.chmod(PROGRAM, 0o755)
# A plain sh reads no startup file, and bash on Ubuntu 26.04 sources vte-2.91.sh. The shell here
# is the program, so there is none.
os.environ["SHELL"] = PROGRAM; os.environ.pop("ENV", None)
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk, GLib
from gnome_connection_manager import app

app.conf.CONFIRM_ON_CLOSE_TAB = 0
app.conf.STARTUP_LOCAL = False  # only the tabs each scenario opens
app.conf.CHECK_UPDATES = False
app.SSH_BIN = PROGRAM
app.wMain = w = app.Wmain(application=None)
w.wMain.resize(1100, 760)

def pump(seconds=0.2):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

def until(done, seconds=10):
    end = time.monotonic() + seconds
    while not done() and time.monotonic() < end:
        pump(0.05)
    assert done(), "timed out"

# Past the two timers Wmain starts, at 400 ms and 900 ms, which set the width of the server
# tree and so the size of every console.
pump(1.5)

def started():
    """What each program read as it started: its tab, then the rows and the columns."""
    if not os.path.exists(SIZES):
        return []
    with open(SIZES) as lines:
        return [line.split() for line in lines]

def remote(number):
    # No password, so that GCM runs ssh itself and not through ssh.expect.
    host = app.Host(
        "grp", "srv-%d" % number, "", "10.9.9.%d" % number, "ops", "", "", "22", "", "ssh", ""
    )
    host.keep_alive = "0"
    return host

def last_terminal(notebook):
    return app.page_terminal(notebook.get_nth_page(notebook.get_n_pages() - 1))

if scenario == "spawn-command-waits-for-nothing":
    os.environ["TEST_TAB"] = "spawned"
    w.addTab(w.nbConsole, remote(1))
    pump(0.7)
    until(lambda: len(started()) == 1)
    ran = []

    def idle():
        ran.append(time.monotonic())
        return False

    GLib.idle_add(idle)
    app.spawn_command(last_terminal(w.nbConsole))
    assert ran == [], "spawn_command ran the main loop, and an idle queued before it with it"
    pump(0.7)
    assert len(ran) == 1, "the idle never ran, so it shows nothing: %r" % ran
    until(lambda: len(started()) == 2)  # and it spawned the command again

elif scenario == "a-tabs-program-starts-at-its-size":
    other = "remote" if first == "local" else "local"
    problems = []
    numbers = iter(range(1, 100))

    def open_tab(notebook, where, kind):
        """Open a tab, then compare what its program read with its terminal's size."""
        tag = where + "-" + kind
        os.environ["TEST_TAB"] = tag
        # GTK lays a new tab out on its next frame, up to 16 ms after the last one. The loop in
        # addTab ends when nothing is ready, so a tab opened that soon after a frame is spawned
        # before its layout, with or without the loop (a full suite on a loaded machine did it
        # to a remote tab in a console window). Wait the frame out, without turning the loop.
        time.sleep(0.15)
        w.addTab(notebook, "local" if kind == "local" else remote(next(numbers)))
        pump(0.7)
        until(lambda: any(line[0] == tag for line in started()))
        terminal = last_terminal(notebook)
        size = "%d %d" % (terminal.get_row_count(), terminal.get_column_count())
        read = next(" ".join(line[1:]) for line in started() if line[0] == tag)
        # A terminal of 24 rows by 80 columns tells nothing: the program would read it anyway.
        assert size != "24 80", "%s: the terminal itself is %s" % (tag, size)
        if read != size or read == "24 80":
            problems.append("%s: the program read %s, and the terminal is %s" % (tag, read, size))

    open_tab(w.nbConsole, "first-tab", first)
    open_tab(w.nbConsole, "later-tab", other)
    open_tab(w.nbConsole, "later-tab", first)
    w.split_notebook(app.HSPLIT)
    pump(0.6)
    panes = w.collect_notebooks(w.console_side())
    assert len(panes) == 2, len(panes)
    open_tab(panes[-1], "split-pane", first)
    window = w.move_to_new_window(w.nbConsole.get_nth_page(0))
    pump(0.8)
    open_tab(window.notebook, "console-window", other)
    assert problems == [], problems

elif scenario == "a-burst-starts-each-program-at-its-size":
    # Ten command hosts opened in one go, as a folder's Connect opens them: the main loop turns
    # only inside addTab. `where` is the main window's pane or a console window, and `variant`
    # says whether each host has a command before connecting. That one keeps running, so the
    # burst is all of its spawns, which `run_before_command` makes and `start_session` does not.
    # One that ended at once had its exit run by the loops of later tabs, which sometimes gave
    # the layout its turn, and the case then missed the fault.
    where, variant = arguments
    notebook = w.nbConsole
    if where == "window":
        # A console window is made by moving a tab out of the main window, as above.
        os.environ["TEST_TAB"] = "moved-tab"
        w.addTab(w.nbConsole, "local")
        until(lambda: any(line[0] == "moved-tab" for line in started()))
        window = w.move_to_new_window(w.nbConsole.get_nth_page(0))
        notebook = window.notebook
        moved = last_terminal(notebook)
        until(lambda: window.get_mapped() and moved.get_allocated_width() > 1)

    spawns = []
    real_vte_run = app.vte_run

    def spy(terminal, command, arg=None, environment=None):
        """What each spawn finds: its tab, the grid of its terminal, and its allocated width."""
        spawns.append(
            (
                terminal.host.name,
                terminal.get_row_count(),
                terminal.get_column_count(),
                terminal.get_allocated_width(),
            )
        )
        return real_vte_run(terminal, command, arg, environment)

    app.vte_run = spy

    def command_host(number):
        host = app.Host("grp", "cmd-%d" % number, "", "", "ops", "")
        host.type, host.port = "command", "22"
        host.type_settings = {"command.line": "exec sleep 30"}
        if variant == "before":
            host.before_command = "exec sleep 30"
        return host

    for number in range(10):
        w.addTab(notebook, command_host(number))

    terminals = {}
    for index in range(notebook.get_n_pages()):
        terminal = app.page_terminal(notebook.get_nth_page(index))
        if terminal.host.name.startswith("cmd-"):
            terminals[terminal.host.name] = terminal
    assert len(terminals) == 10, sorted(terminals)
    until(lambda: len(spawns) == 10)
    until(lambda: all(t.get_allocated_width() > 1 for t in terminals.values()))
    sizes = {name: (t.get_row_count(), t.get_column_count()) for name, t in terminals.items()}
    assert len(set(sizes.values())) == 1, "the ten terminals differ in size: %r" % sizes
    size = next(iter(sizes.values()))
    # A terminal of 24 rows by 80 columns tells nothing: the program would get it anyway.
    assert size != (24, 80), "the terminals themselves are %r" % (size,)
    early = [spawn for spawn in spawns if spawn[3] <= 1 or spawn[1:3] != sizes[spawn[0]]]
    assert early == [], (
        "%d of %d programs were started before their terminal had its size %r, as (tab, rows, "
        "columns, allocated width): %r" % (len(early), len(spawns), size, early)
    )

else:
    raise SystemExit("no scenario " + scenario)
print("OK")
'''


def run_scenario(scenario: str, tmp_path: Path, *arguments: str) -> None:
    """Run a scenario against real GTK in a process of its own, with a home of its own."""
    result = subprocess.run(
        [sys.executable, "-c", _SCRIPT, scenario, str(tmp_path), *arguments],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=120,
    )

    assert result.returncode == 0, result.stderr[-3000:]
    assert "OK" in result.stdout
    # A signal handler's exception is printed, and the scenario carries on.
    assert "Traceback" not in result.stderr, result.stderr[-3000:]


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
@pytest.mark.skipif(
    sys.platform == "win32", reason="the program a tab runs is a #!/bin/sh script, a POSIX shell"
)
def test_spawn_command_waits_for_nothing_against_real_gtk(tmp_path: Path) -> None:
    """A tab's command is spawned again, as Reconnect does, with an idle queued just before it.
    The idle has not run when `spawn_command` returns, and does once the loop turns: the loop
    `spawn_command` had ran it, and every other handler that was due, in the middle of
    `start_session`."""
    pytest.importorskip("gi", reason="PyGObject not available")

    run_scenario("spawn-command-waits-for-nothing", tmp_path)


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
@pytest.mark.skipif(
    sys.platform == "win32", reason="the program a tab runs is a #!/bin/sh script, a POSIX shell"
)
@pytest.mark.parametrize("first", ["local", "remote"])
def test_addtab_gives_a_tabs_program_the_size_of_its_tab_against_real_gtk(
    first: str, tmp_path: Path
) -> None:
    """Whichever kind is the first tab, and the other kind after it: the first tab, a later
    tab, a split pane and a console window each start their program at the size their
    terminal has once laid out, and not at 24 rows by 80 columns. Without `addTab`'s loop,
    every program here read 24 80, local and remote, in every one of the four (GTK 3.24.52
    with VTE 0.84)."""
    pytest.importorskip("gi", reason="PyGObject not available")

    run_scenario("a-tabs-program-starts-at-its-size", tmp_path, first)


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
@pytest.mark.skipif(
    sys.platform == "win32", reason="a command host's line runs through sh, a POSIX shell"
)
@pytest.mark.parametrize(
    ("where", "variant"),
    [
        pytest.param("main", "plain", id="main-pane"),
        pytest.param("main", "before", id="main-pane-with-a-command-before-connecting"),
        pytest.param("window", "plain", id="console-window"),
    ],
)
def test_addtab_starts_each_program_of_a_burst_at_the_size_of_its_tab_against_real_gtk(
    where: str, variant: str, tmp_path: Path
) -> None:
    """Ten command hosts opened in one go, as a folder's Connect opens them: each spawn finds its
    terminal laid out, at the size the terminal keeps. Without the window laying itself out after
    `addTab`'s loop, many spawns found a terminal with no size yet, at 24 rows by 80 columns and
    an allocated width of 1, in all three cases (GTK 3.24.52 with VTE 0.84). In a console window
    the window to lay out is the terminal's own: laying out the main window there left them as
    they were."""
    pytest.importorskip("gi", reason="PyGObject not available")

    run_scenario("a-burst-starts-each-program-at-its-size", tmp_path, where, variant)

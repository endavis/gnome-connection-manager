#!/bin/bash
# Starts GCM as it was installed, and fails unless its main window shows, a shell runs in its
# console, GCM then stays up, and it printed no traceback and no warning of GTK's (#563):
#
#     xvfb-run -a tools/start_installed.sh PROGRAM [SECONDS-FOR-THE-WINDOW [SECONDS-TO-STAY-UP]]
#
# tools/install_test.sh runs it in each container it installs GCM in. The window and the console
# get 60 seconds, and GCM must then stay up for 3. It opens GCM's window on the display it is
# given: run it under xvfb-run, never on a desktop. It needs xvfb, xauth and xwininfo.
#
# What fails it, and each prints the reason and then what GCM printed:
#   - a traceback, at any time: a package without its glade file made GCM print one and exit 0;
#   - a warning or a critical of GTK's or another GLib library's: GTK warned of the icon #545's
#     packages lacked, and GCM went on without it;
#   - GCM ending by itself, whatever its status;
#   - no window within the time. The window is the one titled as the glade file titles wMain, and
#     viewable: GTK also keeps a hidden 10x10 window under the program's name, which is unmapped;
#   - no console within the time: no child of GCM's is the user's login shell on a terminal.
# Two lines are printed on a good start and fail nothing: GCM's "System doesn't support
# transparency", and "WARNING: Glycin running without sandbox." of the image loaders that newer
# releases have, which cannot make their sandbox inside a container.
#
# GCM runs in a scratch folder, as that folder's HOME and working directory, with the
# environment that could point it at a checkout or the desktop taken away, and in the C.UTF-8
# locale with no LANGUAGE, as the title is marked translatable and the wait is for the English
# one. check-updates is off, as the update check asks GitHub. SHELL is unset, as it is in a
# container, so the console runs the shell of the user's passwd entry. Every wait is bounded, and
# on its way out the script stops GCM, with SIGKILL when SIGTERM was not enough in 3 seconds, and
# removes the folder.

set -u

program=${1:-}
window_limit=${2:-60}
stay=${3:-3}
title="Gnome Connection Manager"

if [[ -z $program || ! $window_limit =~ ^[0-9]+$ || ! $stay =~ ^[0-9]+$ ]]; then
    echo "usage: xvfb-run -a $0 program [seconds for the window [seconds to stay up]]" >&2
    exit 2
fi

# Without it every look at the window fails, and the script would wait out the whole limit
# to say only that no window showed.
if ! command -v xwininfo >/dev/null; then
    echo "start_installed.sh: xwininfo is not installed" >&2
    exit 1
fi

shell=$(readlink -f "$(getent passwd "$(id -u)" | cut -d: -f7)")

running() { kill -0 "$pid" 2>/dev/null; }

# Whether the window is up. xwininfo exits 1 where no window has the name; one that is not
# mapped is described all the same, so the state is read, not the status.
window_shown() { [[ $(timeout 10 xwininfo -name "$title" 2>/dev/null) == *"Map State: IsViewable"* ]]; }

# Whether a shell is at work in the console. GCM has other children: the image loaders of newer
# releases, whose input is a pipe, and for an instant the `env` that becomes the shell.
console_runs() {
    local child
    for child in $(cat "/proc/$pid/task"/*/children 2>/dev/null); do
        if [[ $(readlink "/proc/$child/exe") == "$shell" &&
            $(readlink "/proc/$child/fd/0") == /dev/pts/* ]]; then
            return 0
        fi
    done
    return 1
}

stop_gcm() {
    local i
    if [[ -n $pid ]]; then
        kill "$pid" 2>/dev/null
        for ((i = 0; i < 15; i++)); do running || break; sleep 0.2; done
        kill -KILL "$pid" 2>/dev/null
        wait "$pid" 2>/dev/null
        pid=
    fi
}

cleanup() {
    stop_gcm
    rm -rf "$work"
}

printed() {
    if [[ -s $log ]]; then
        echo "--- what GCM printed:"
        cat "$log"
    else
        echo "--- GCM printed nothing."
    fi
}

fail() {
    local i
    # A traceback is written line by line, and GCM may be at it still: give it a second to end.
    if [[ $1 == *traceback* ]]; then
        for ((i = 0; i < 10; i++)); do running || break; sleep 0.1; done
    fi
    stop_gcm
    {
        echo "start_installed.sh: $1"
        printed
    } >&2
    exit 1
}

# $1 says when. GCM ending is told after what it printed, which is the cause where there is one.
# GLib names the library before a hyphen, `Gtk-WARNING **`, or no library, `): WARNING **`, and
# PyGObject prints GLib's own as `<file>:<line>: Warning: <text>`.
check() {
    if grep -q "Traceback (most recent call last)" "$log"; then
        fail "GCM printed a traceback $1."
    fi
    if grep -Eq '(-|\): )(WARNING|CRITICAL|ERROR) \*\*|: Warning: ' "$log"; then
        fail "GTK or GLib complained $1."
    fi
    if ! running; then
        wait "$pid"
        fail "GCM ended by itself $1, with status $?."
    fi
}

# Waits for $1 to say yes, and says after how many seconds it did. $2 names it for a failure, and
# $3 says when, for one that `check` finds.
wait_for() {
    SECONDS=0
    until "$1"; do
        check "$3"
        if ((SECONDS >= window_limit)); then
            fail "$2 in $window_limit s."
        fi
        sleep 0.2
    done
    waited=$SECONDS
}

pid=
work=$(mktemp -d) || exit 1
trap cleanup EXIT
log=$work/gcm.log
mkdir -p "$work/home/.config/gcm"
printf '[options]\ncheck-updates = False\n' >"$work/home/.config/gcm/gcm.conf"
cd "$work" || exit 1

env -u XDG_CONFIG_HOME -u WAYLAND_DISPLAY -u GCM_DATA_DIR -u PYTHONPATH -u LANGUAGE -u SHELL \
    HOME="$work/home" LC_ALL=C.UTF-8 GDK_BACKEND=x11 PYTHONUNBUFFERED=1 \
    "$program" >"$log" 2>&1 &
pid=$!

wait_for window_shown "no window titled \"$title\" showed" "before its window showed"
shown_after=$waited
wait_for console_runs "no $shell ran in a console" "before its console ran a shell"

# Steps of 0.2 s and not SECONDS, which counts whole seconds: one second of it could be 0.05.
check "after its window showed"
for ((i = 0; i < stay * 5; i++)); do
    sleep 0.2
    check "after its window showed"
done
console_runs || fail "the $shell in the console ended by itself."
echo "GCM's window \"$title\" showed after $shown_after s with $shell in its console, and GCM stayed up for $stay s more."
printed

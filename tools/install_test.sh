#!/bin/bash
# Installs GCM in a clean container as its users do, and starts it there (#563):
#
#     install_test.sh deb PACKAGE          apt installs the .deb
#     install_test.sh rpm PACKAGE          dnf installs the .rpm
#     install_test.sh line REPOSITORY TAG  the tag's install.sh, piped to bash, installs the tag
#     install_test.sh refused REPOSITORY TAG
#                                          the same, where /usr/bin/python3 is too old for GCM:
#                                          it must refuse, and write no launcher
#
# .github/workflows/release-packages.yml runs each on the distributions GCM is meant for, before
# it makes a release. By hand, from a checkout with the packages built in it:
#
#     docker run --rm -v "$PWD:/gcm:ro" -w /gcm ubuntu:24.04 \
#         tools/install_test.sh deb ./gnome-connection-manager_*_all.deb
#
# It installs packages and adds a user, so it runs as root in a container that is thrown away,
# and refuses to run anywhere else. The container is the image as it comes. Beside GCM only what
# the start needs goes in, Xvfb and xwininfo, without what those merely recommend. A requirement
# that GCM's package forgot, and one of those brings in, would still go unnoticed.

set -euo pipefail

here=$(dirname "$(readlink -f "$0")")
launcher=$HOME/.local/bin/gnome-connection-manager
# A command that hangs is ended after this many seconds, so that its output is shown. The job's
# own limit would take the container away, and the output with it.
limit=600
# Nobody is there to answer a package's question. Ubuntu 22.04's tzdata asks where the machine
# is, and waited for the answer until the job was cancelled.
export DEBIAN_FRONTEND=noninteractive

say() { printf '=== %s\n' "$*"; }

die() {
    printf 'install_test.sh: %s\n' "$*" >&2
    exit 1
}

[[ $EUID == 0 && (-e /.dockerenv || -e /run/.containerenv) ]] ||
    die "run this as root in a container that is thrown away: it installs packages and adds a user"

work=$(mktemp -d)

# Runs a command whose output matters only where it fails.
quietly() {
    say "$*"
    "$@" >"$work/log" 2>&1 || {
        local code=$?
        cat "$work/log"
        die "it failed with status $code: $*"
    }
}

ubuntu_tools() {
    quietly timeout "$limit" apt-get install -y --no-install-recommends xvfb xauth x11-utils
}

# Starts an installed package's GCM as somebody who is not root, as GCM's users are: a file that
# only root can read would pass otherwise.
start_as_a_user() {
    useradd --create-home --shell /bin/bash person
    runuser -u person -- xvfb-run -a "$here/start_installed.sh" /usr/bin/gnome-connection-manager
}

# Runs the tag's own install.sh as the README's line does, piped to bash. As root, since a clean
# container has no sudo. The repository is copied, as git refuses to read another user's. It is
# called where `set -e` is off, so each command is joined to the one before it.
run_install_line() {
    rm -rf "$work/gcm" &&
        cp -r "$1" "$work/gcm" &&
        chown -R root:root "$work/gcm" &&
        cat "$work/gcm/install.sh" | GCM_REPO_URL=$work/gcm timeout "$limit" bash -s -- "$2"
}

# Runs the line where it must refuse the tag: with status 1, naming the Python GCM needs and the
# one there is, and with no launcher written. Its output is left in `output`.
expect_a_refusal() {
    local code floor python refusal
    say "install.sh $2, which is to refuse"
    output=$(run_install_line "$1" "$2" 2>&1) && code=0 || code=$?
    floor=$(sed -n 's/^requires-python = ">=\(.*\)"$/\1/p' "$1/pyproject.toml")
    python=$(/usr/bin/python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])') || python=none
    refusal="needs Python $floor or newer, and /usr/bin/python3 is Python $python"
    if [[ $code != 1 || $output != *"$refusal"* ]]; then
        printf '%s\n' "$output"
        die "install.sh exited $code, and was to exit 1 saying that GCM $2 $refusal"
    fi
    [[ ! -e $launcher ]] || die "install.sh refused, and wrote $launcher all the same"
    tail -n 1 <<<"$output"
}

case ${1:-}:$# in
    deb:2)
        quietly timeout "$limit" apt-get update
        quietly timeout "$limit" apt-get install -y "$2"
        ubuntu_tools
        start_as_a_user
        ;;
    rpm:2)
        quietly timeout "$limit" dnf install -y "$2"
        quietly timeout "$limit" dnf install -y --setopt=install_weak_deps=False \
            xorg-x11-server-Xvfb xorg-x11-xauth xwininfo
        start_as_a_user
        ;;
    line:3)
        quietly run_install_line "$2" "$3"
        current=$(readlink "$HOME/.local/share/gnome-connection-manager/current") || current=nothing
        [[ $current == "versions/$3" ]] || die "current names $current, not versions/$3"
        ubuntu_tools
        xvfb-run -a "$here/start_installed.sh" "$launcher"
        ;;
    refused:3)
        # Twice, as install.sh asks for the Python's version twice. The image has no python3, so
        # the first run refuses once apt has installed one. The second finds it there, as on
        # anybody's machine, and is to refuse before it asks apt for anything. What install.sh
        # says before it asks apt is looked for in the first run too, so that a new wording
        # fails here and does not pass for a run that asked nothing.
        asked="apt will install"
        expect_a_refusal "$2" "$3"
        [[ $output == *"$asked"* ]] || die "the first run says nowhere \"$asked\""
        expect_a_refusal "$2" "$3"
        [[ $output != *"$asked"* ]] || die "install.sh asked apt before it refused"
        ;;
    *)
        die "usage: install_test.sh deb|rpm PACKAGE, or line|refused REPOSITORY TAG"
        ;;
esac
say "passed: $1 on $(. /etc/os-release && echo "$PRETTY_NAME")"

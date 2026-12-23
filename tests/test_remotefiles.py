"""A host's files outside its console (#267): the `sftp://` address the file manager is
given, the sshfs command that mounts a host under ~/mnt, how the mount table is read, and
the askpass helper that answers ssh with a host's stored password, and refuses the password
question of another host (#687).

All of it without a display, a file manager or FUSE. tests/test_host_files.py runs it in
GCM, with real sshfs mounts.
"""

from __future__ import annotations

import os
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from gnome_connection_manager.utils import placeholders, remotefiles

if TYPE_CHECKING:
    from collections.abc import Sequence

    # The programs a process runs under, outermost first, each as (its file in the folder
    # `programs` makes, its arguments).
    Chain = Sequence[tuple[str, Sequence[str]]]

REPO = Path(__file__).resolve().parents[1]
ASKPASS = REPO / "data" / "scripts" / "gcm-askpass"


@pytest.mark.parametrize(
    ("address", "user", "port", "expected"),
    [
        ("files.example", "eric", "22", "sftp://eric@files.example/"),
        ("files.example", "eric", "2222", "sftp://eric@files.example:2222/"),
        ("files.example", "eric", "", "sftp://eric@files.example/"),
        ("files.example", "eric", " 2222 ", "sftp://eric@files.example:2222/"),
        ("files.example", "", "22", "sftp://files.example/"),
        ("files.example", None, "2222", "sftp://files.example:2222/"),
        # A user's own @ and : stay the user's, so the address names the right host.
        ("files.example", "ops@corp", "22", "sftp://ops%40corp@files.example/"),
        ("files.example", "a:b c", "22", "sftp://a%3Ab%20c@files.example/"),
        # And a /, which would begin the path.
        ("files.example", "corp/eric", "22", "sftp://corp%2Feric@files.example/"),
        ("192.0.2.7", "eric", "2222", "sftp://eric@192.0.2.7:2222/"),
        ("2001:db8::7", "eric", "2222", "sftp://eric@[2001:db8::7]:2222/"),
        ("::1", "eric", "22", "sftp://eric@[::1]/"),
    ],
)
def test_the_sftp_address_of_a_hosts_files(address, user, port, expected):
    assert remotefiles.sftp_address(address, user, port) == expected


def test_the_address_never_holds_a_password():
    """There is nowhere to put one: the file manager asks for it."""
    assert "password" not in remotefiles.sftp_address.__code__.co_varnames


# Read from the desktop files of Ubuntu 24.04's packages, each the one declaring
# inode/directory: Exec as written, and no MimeType of any of them names
# x-scheme-handler/sftp.
MEASURED_EXEC = {
    "nautilus": "nautilus --new-window %U",
    "nemo": "nemo %U",
    "caja": "/usr/bin/caja --no-desktop %U",
    "thunar": "thunar %U",
    "dolphin": "dolphin %u",
    "pcmanfm-qt": "pcmanfm-qt %U",
    "pcmanfm": "pcmanfm %U",
}


def test_each_file_manager_is_given_its_desktop_files_arguments():
    for command in remotefiles.FILE_MANAGERS:
        exec_line = MEASURED_EXEC[command[0]].split()
        assert exec_line[-1] in ("%U", "%u"), exec_line
        assert Path(exec_line[0]).name == command[0]
        assert tuple(exec_line[1:-1]) == command[1:], command
    assert {command[0] for command in remotefiles.FILE_MANAGERS} == set(MEASURED_EXEC)


def test_the_first_file_manager_found_opens_the_address():
    installed = {"thunar": "/usr/bin/thunar", "pcmanfm": "/usr/bin/pcmanfm"}

    assert remotefiles.file_manager_command(installed.get) == ["/usr/bin/thunar"]


def test_a_file_managers_own_arguments_come_first():
    installed = {"caja": "/usr/bin/caja", "nautilus": "/usr/bin/nautilus"}

    assert remotefiles.file_manager_command(installed.get) == [
        "/usr/bin/nautilus",
        "--new-window",
    ]
    assert remotefiles.file_manager_command({"caja": "/usr/bin/caja"}.get) == [
        "/usr/bin/caja",
        "--no-desktop",
    ]


def test_no_file_manager_found_is_none():
    assert remotefiles.file_manager_command({}.get) is None


@pytest.mark.parametrize(
    ("name", "folder"),
    [
        ("web01", "web01"),
        ("probe box", "probe box"),
        # A / cannot reach another folder, nor a leading dot walk up.
        ("prod/web01", "prod_web01"),
        ("../../etc", "etc"),
        ("..", "session"),
    ],
)
def test_a_host_is_mounted_under_mnt_by_its_name(name, folder):
    assert remotefiles.mount_folder("/home/eric", name) == Path("/home/eric/mnt", folder)


@pytest.mark.parametrize(
    ("address", "user", "source"),
    [
        ("files.example", "eric", "eric@files.example:"),
        ("files.example", "", "files.example:"),
        # As the mount table lists it, measured.
        ("2001:db8::7", "tester", "tester@[2001:db8::7]:"),
    ],
)
def test_what_sshfs_mounts_is_the_login_folder(address, user, source):
    assert remotefiles.sshfs_source(address, user) == source


@pytest.mark.parametrize(
    ("address", "user", "option"),
    [
        ("files.example", "-oProxyCommand=touch x", True),
        ("-oProxyCommand=touch x", "", True),
        # Behind a user, an address is a destination, which ssh refuses, measured.
        ("-oProxyCommand=touch x", "eric", False),
        ("files.example", "eric", False),
        ("2001:db8::7", "", False),
    ],
)
def test_a_host_ssh_would_read_as_an_option_is_known(address, user, option):
    """Measured: sshfs hands ssh such a source as it is, after `--` or not."""
    assert remotefiles.read_as_option(address, user) is option


def test_sshfs_mounts_with_the_hosts_port_and_key_and_a_log_for_ssh():
    command = remotefiles.sshfs_command(
        "/usr/bin/sshfs",
        "files.example",
        "eric",
        "2222",
        "/home/eric/.ssh/id_ed25519",
        "/home/eric/mnt/web01",
        "/run/user/1000/gcm/sshfs-web01.log",
    )

    assert command == [
        "/usr/bin/sshfs",
        "-p",
        "2222",
        "-o",
        "reconnect,ServerAliveInterval=15,ServerAliveCountMax=3,ConnectTimeout=15,"
        "ssh_command=ssh -E /run/user/1000/gcm/sshfs-web01.log,"
        "IdentityFile=/home/eric/.ssh/id_ed25519",
        "eric@files.example:",
        "/home/eric/mnt/web01",
    ]


def test_without_a_port_key_or_log_sshfs_is_given_none():
    command = remotefiles.sshfs_command(
        "sshfs", "files.example", "eric", " ", "", "/home/eric/mnt/web01", None
    )

    assert command == [
        "sshfs",
        "-o",
        "reconnect,ServerAliveInterval=15,ServerAliveCountMax=3,ConnectTimeout=15",
        "eric@files.example:",
        "/home/eric/mnt/web01",
    ]


def test_a_comma_in_a_value_is_escaped_and_a_space_in_a_key_quoted():
    """Measured with sshfs 3.7.3 and libfuse 3.14: `\\,` reached ssh as a comma and `\\\\`
    as a backslash. ssh refused a key path holding a space unless it was quoted."""
    command = remotefiles.sshfs_command(
        "sshfs", "h", "u", "22", "/keys/a b,c\\d", "/m", "/logs,x/sshfs-m.log"
    )
    options = command[command.index("-o") + 1]

    assert options.endswith(
        'ssh_command=ssh -E /logs\\,x/sshfs-m.log,IdentityFile="/keys/a b\\,c\\\\d"'
    )


def test_ssh_logs_to_the_first_folder_without_whitespace_or_a_backslash():
    """sshfs splits ssh_command at spaces, and measured, no escaping got one through. Its
    source reads a backslash there as escaping the next character."""
    log = remotefiles.ssh_log(["/run/user/1000/gcm", "/home/eric/.cache/gcm"], "probe box\twide")

    assert log == Path("/run/user/1000/gcm/sshfs-probe_box_wide.log")
    assert remotefiles.ssh_log(
        ["/home/My Name/.cache/gcm", "/home/eric/.cache/gcm"], "web01"
    ) == Path("/home/eric/.cache/gcm/sshfs-web01.log")
    assert remotefiles.ssh_log(["/home/My Name/.cache/gcm"], "web01") is None
    assert remotefiles.ssh_log(["/home/back\\slash/gcm"], "web01") is None


MOUNTINFO = (
    "23 1 8:2 / / rw,relatime shared:1 - ext4 /dev/sda2 rw\n"
    "228 82 0:78 / /home/eric/mnt/web01 rw,nosuid,nodev,relatime - fuse.sshfs "
    "eric@files.example: rw,user_id=1000,group_id=1000\n"
    "229 82 0:79 / /home/eric/mnt/my\\040files rw,nosuid,nodev,relatime - fuse.sshfs "
    "tester@[2001:db8::7]: rw,user_id=1000,group_id=1000\n"
    "230 82 0:80 / /home/eric/mnt/back\\134slash rw shared:9 master:2 - tmpfs a\\040b rw\n"
    "not a mount table line\n"
)


def test_the_mount_table_names_a_mounts_type_and_source():
    assert remotefiles.mount_at(MOUNTINFO, "/home/eric/mnt/web01") == (
        "fuse.sshfs",
        "eric@files.example:",
    )
    assert remotefiles.mount_at(MOUNTINFO, Path("/home/eric/mnt/web01")) == (
        "fuse.sshfs",
        "eric@files.example:",
    )


def test_the_mount_tables_escapes_are_read():
    """Measured, the kernel writes a space in a mount point as \\040."""
    assert remotefiles.mount_at(MOUNTINFO, "/home/eric/mnt/my files") == (
        "fuse.sshfs",
        "tester@[2001:db8::7]:",
    )
    assert remotefiles.mount_at(MOUNTINFO, "/home/eric/mnt/back\\slash") == ("tmpfs", "a b")


def test_every_mounted_folder_is_listed_unescaped_in_its_order():
    assert remotefiles.mounted_folders(MOUNTINFO) == [
        "/",
        "/home/eric/mnt/web01",
        "/home/eric/mnt/my files",
        "/home/eric/mnt/back\\slash",
    ]
    assert remotefiles.mounted_folders("") == []


def test_nothing_mounted_at_a_folder_is_none():
    assert remotefiles.mount_at(MOUNTINFO, "/home/eric/mnt/web02") is None
    assert remotefiles.mount_at(MOUNTINFO, "/home/eric/mnt/my\\040files") is None
    assert remotefiles.mount_at("", "/home/eric/mnt/web01") is None


def test_of_two_mounts_at_a_folder_the_one_on_top_counts():
    table = MOUNTINFO + (
        "231 228 0:81 / /home/eric/mnt/web01 rw - fuse.sshfs ops@other.example: rw\n"
    )

    assert remotefiles.mount_at(table, "/home/eric/mnt/web01") == (
        "fuse.sshfs",
        "ops@other.example:",
    )


def test_hosts_are_mounted_in_mnt():
    assert remotefiles.mount_root("/home/eric") == Path("/home/eric/mnt")


def test_the_sshfs_mounts_directly_inside_mnt_are_listed_in_the_tables_order():
    table = (
        "232 82 0:82 / /home/eric/mnt/zeta rw - fuse.sshfs eric@zeta.example: rw\n"
        + MOUNTINFO
        + "233 82 0:83 / /home/eric/mnt/deeper/web03 rw - fuse.sshfs eric@deep.example: rw\n"
        "234 82 0:84 / /home/eric/elsewhere rw - fuse.sshfs eric@away.example: rw\n"
        "235 82 0:85 / /home/eric/mnt rw - fuse.sshfs eric@whole.example: rw\n"
    )

    listed = remotefiles.sshfs_mounts(table, "/home/eric/mnt")

    assert list(listed.items()) == [
        (Path("/home/eric/mnt/zeta"), "eric@zeta.example:"),
        (Path("/home/eric/mnt/web01"), "eric@files.example:"),
        (Path("/home/eric/mnt/my files"), "tester@[2001:db8::7]:"),
    ]


def test_what_is_on_top_of_a_folder_decides_whether_it_is_an_sshfs_mount():
    table = MOUNTINFO + (
        "231 228 0:81 / /home/eric/mnt/web01 rw - tmpfs scratch rw\n"
        "232 230 0:82 / /home/eric/mnt/back\\134slash rw - fuse.sshfs ops@other.example: rw\n"
    )

    assert remotefiles.sshfs_mounts(table, Path("/home/eric/mnt")) == {
        Path("/home/eric/mnt/my files"): "tester@[2001:db8::7]:",
        Path("/home/eric/mnt/back\\slash"): "ops@other.example:",
    }


ROOT = Path("/home/eric/mnt")


def test_each_host_is_found_where_its_name_puts_it():
    mounts = {ROOT / "prod_web01": "eric@web01:", ROOT / "db": "eric@db:"}
    hosts = [("db", "eric@db:"), ("prod/web01", "eric@web01:"), ("mail", "eric@mail:")]

    assert remotefiles.find_mounts(hosts, mounts, ROOT) == [ROOT / "db", ROOT / "prod_web01", None]


def test_a_host_renamed_while_mounted_is_found_where_its_old_name_put_it():
    mounts = {ROOT / "web01": "eric@files.example:"}

    assert remotefiles.find_mounts([("web-a", "eric@files.example:")], mounts, ROOT) == [
        ROOT / "web01"
    ]


def test_a_mount_that_could_be_either_of_two_hosts_is_neithers():
    """Two hosts at one address with one user, on two ports, as behind one gateway: the
    mount table names no port."""
    mounts = {ROOT / "old": "eric@127.0.0.1:"}
    hosts = [("web-a", "eric@127.0.0.1:"), ("web-b", "eric@127.0.0.1:")]

    assert remotefiles.find_mounts(hosts, mounts, ROOT) == [None, None]


def test_where_one_of_two_such_hosts_name_puts_a_mount_it_is_that_hosts():
    mounts = {ROOT / "web-b": "eric@127.0.0.1:", ROOT / "old": "eric@127.0.0.1:"}
    hosts = [("web-a", "eric@127.0.0.1:"), ("web-b", "eric@127.0.0.1:")]

    assert remotefiles.find_mounts(hosts, mounts, ROOT) == [None, ROOT / "web-b"]


@pytest.mark.parametrize(
    ("line", "found"),
    [
        # The mount point, then the type and the source after the separator: all it needs.
        ("228 82 0:78 / /home/eric/mnt/web01 - fuse.sshfs eric@files.example:", True),
        ("228 82 0:78 /home/eric/mnt/web01 - fuse.sshfs eric@files.example:", False),
        ("228 82 0:78 / /home/eric/mnt/web01 - fuse.sshfs", False),
        ("228 82 - fuse.sshfs eric@files.example:", False),
    ],
)
def test_a_mount_table_line_is_read_only_when_it_holds_what_is_needed(line, found):
    """Each line the kernel writes holds more. One that does not is passed over."""
    expected = ("fuse.sshfs", "eric@files.example:") if found else None

    assert remotefiles.mount_at(line + "\n", "/home/eric/mnt/web01") == expected


def test_a_mount_at_one_hosts_folder_from_another_is_the_others():
    """A host renamed while mounted, its old name given to another host since."""
    mounts = {ROOT / "web": "eric@old.example:"}
    hosts = [("web", "eric@new.example:"), ("web-old", "eric@old.example:")]

    assert remotefiles.find_mounts(hosts, mounts, ROOT) == [None, ROOT / "web"]


def test_of_several_mounts_of_a_host_it_has_one():
    """Where its name puts it, or else the first in the mount table's order. The rest are
    no host's."""
    many = {
        ROOT / "old": "eric@files.example:",
        ROOT / "web01": "eric@files.example:",
        ROOT / "older": "eric@files.example:",
    }
    renamed = {ROOT / "old": "eric@files.example:", ROOT / "older": "eric@files.example:"}

    assert remotefiles.find_mounts([("web01", "eric@files.example:")], many, ROOT) == [
        ROOT / "web01"
    ]
    assert remotefiles.find_mounts([("web-a", "eric@files.example:")], renamed, ROOT) == [
        ROOT / "old"
    ]


@pytest.mark.parametrize(
    ("ssh_log", "sshfs_output", "reason"),
    [
        # Each measured against a real sshd.
        ("Host key verification failed.\n", "read: Connection reset by peer\n", None),
        (
            "Permission denied, please try again.\nPermission denied, please try again.\n"
            "eric@127.0.0.1: Permission denied (publickey,password).\n",
            "read: Connection reset by peer\n",
            "eric@127.0.0.1: Permission denied (publickey,password).",
        ),
        ("", "fuse: bad mount point `/m': No such file or directory\n", None),
        ("\n  \n", "", ""),
    ],
)
def test_a_failure_is_explained_by_ssh_first(ssh_log, sshfs_output, reason):
    if reason is None:
        reason = (ssh_log or sshfs_output).strip()
    assert remotefiles.failure_reason(ssh_log, sshfs_output) == reason


# -- the askpass helper -----------------------------------------------------------------

# The arguments the ssh sshfs starts for a host ends with, measured with sshfs 3.7.3: it asks
# for the sftp subsystem, and the helper knows the host's own question by them (#687).
OWN_SSH = ("-x", "-a", "-2", "eric@files.example", "-s", "sftp")


def ask(question, password: str | None = "s3cret; $HOME 'x' \"y\""):
    """The helper asked `question` as sshfs's ssh asks it, by a process whose command line ends
    with the host's own arguments. A shell given them is that process, and the helper's parent
    since the `; exit $?` after the helper keeps the shell from replacing itself with it."""
    environment = dict(os.environ)
    environment.pop(placeholders.PASSWORD_VARIABLE, None)
    if password is not None:
        environment[placeholders.PASSWORD_VARIABLE] = password
    script = f"{shlex.quote(str(ASKPASS))} {shlex.quote(question)}; exit $?"
    return subprocess.run(
        ["/bin/sh", "-c", script, "ssh", *OWN_SSH],
        capture_output=True,
        text=True,
        env=environment,
        timeout=10,
    )


@pytest.mark.parametrize(
    "question",
    [
        # ssh's own, measured against a real sshd, and the keyboard-interactive forms.
        "endavis@127.0.0.1's password: ",
        "(eric@files.example) Password: ",
        "Password:",
    ],
)
def test_a_password_prompt_gets_the_stored_password_as_it_is(question):
    answered = ask(question)

    assert answered.returncode == 0
    assert answered.stdout == "s3cret; $HOME 'x' \"y\"\n"


@pytest.mark.parametrize("password", [" s3cret ", "   "])
def test_a_password_prompt_gets_a_padded_password_as_it_is(password):
    """A space at either end of the stored password is its own, and spaces alone are one
    (#634): the helper answers with them, and does not refuse for want of a password."""
    answered = ask("eric@files.example's password: ", password)

    assert (answered.returncode, answered.stdout) == (0, password + "\n")


@pytest.mark.parametrize(
    "question",
    [
        # Measured: ssh asks this through askpass under SSH_ASKPASS_REQUIRE=force.
        "The authenticity of host '[127.0.0.1]:44765 ([127.0.0.1]:44765)' can't be "
        "established.\nED25519 key fingerprint is SHA256:r5WU4VkF7sQfb110k2SJzmzWo3hLwCNpw"
        "Sd1YzVtH9Q.\nThis key is not known by any other names.\nAre you sure you want to "
        "continue connecting (yes/no/[fingerprint])? ",
        "Enter passphrase for key '/home/eric/.ssh/id_ed25519': ",
        "Verification code: ",
        "",
    ],
)
def test_any_other_question_is_refused(question):
    answered = ask(question)

    assert answered.returncode != 0
    assert answered.stdout == ""


def test_with_no_stored_password_a_password_prompt_is_refused():
    for password in (None, ""):
        answered = ask("eric@files.example's password: ", password)
        assert answered.returncode != 0
        assert answered.stdout == ""


def test_the_helper_reads_the_variable_gcm_puts_the_password_in():
    assert f'"${placeholders.PASSWORD_VARIABLE}"' in ASKPASS.read_text()


# -- the askpass helper, told whose question it is (#687) -------------------------------
#
# The helper goes by the command line of the program that asks, whatever stands above it, so
# these run it under real processes: a copy of /bin/sh stands for each program, named for it
# and given the arguments it is run with. Each level starts the next as a child and waits for
# it, with `exit $?` after it, since a shell given a command and nothing more can replace
# itself with it. The last level asks, and the levels before it stand above it.

needs_proc = pytest.mark.skipif(
    sys.platform != "linux",
    reason="the helper reads /proc, which is Linux's, and runs under /bin/sh",
)

STORED = "s3cret; $HOME 'x' \"y\""
OWN = "eric@files.example's password: "
JUMP_HOST = "jumper@jump.example's password: "
# A jump host's ssh, as ProxyJump runs it: its last arguments are the jump host's own.
JUMP_SSH = ("-l", "jumper", "-W", "[files.example]:22", "jump.example")
WRAPPER = "wrap/ssh"  # a script called ssh, which runs what it is given


@pytest.fixture
def programs(tmp_path: Path) -> Path:
    """The folder of the programs a chain is made of."""
    folder = tmp_path / "programs"
    (folder / "wrap").mkdir(parents=True)
    shell = Path("/bin/sh").resolve()
    for name in ("ssh", "sshd", "sshd-session", "sshfs", "ssh-agent", "proxy"):
        shutil.copy(shell, folder / name)
    (folder / WRAPPER).write_text('#!/bin/sh\n"$@"\nexit $?\n')
    (folder / WRAPPER).chmod(0o755)
    return folder


@pytest.fixture
def note(tmp_path: Path) -> Path:
    """The note GCM makes for a mount: a file that is there, and empty."""
    folder = tmp_path / "notes"
    folder.mkdir()
    file = folder / "sshfs-files.asked"
    file.write_text("")
    return file


def ask_below(
    programs: Path,
    chain: Chain,
    question: str,
    *,
    note: Path | None = None,
    password: str | None = STORED,
    path: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """The helper asked `question` by the last program of `chain`, which the others stand
    above, the first outermost. GCM_PASSWORD and GCM_ASKED_FILE are set to `password` and
    `note`, or taken out of the environment where they are None."""
    command = [str(ASKPASS), question]
    for program, arguments in reversed(chain):
        file = programs / program
        if program == WRAPPER:
            command = [str(file), *command]
            continue
        script = f"{shlex.join(command)}; exit $?"
        command = [str(file), "-c", script, file.name, *arguments]
    environment = dict(os.environ)
    environment.pop(placeholders.PASSWORD_VARIABLE, None)
    environment.pop(remotefiles.ASKED_VARIABLE, None)
    if password is not None:
        environment[placeholders.PASSWORD_VARIABLE] = password
    if note is not None:
        environment[remotefiles.ASKED_VARIABLE] = str(note)
    if path is not None:
        environment["PATH"] = path
    return subprocess.run(command, capture_output=True, text=True, env=environment, timeout=10)


# What stands above the program that asks tells nothing: a program a ProxyCommand starts
# through a shell outlives the ssh above it, so a question can be asked with nothing above.
# These stand above the asker, outermost first.
ABOVE = {
    "nothing-above": [],
    "sshd-session-above": [("sshd-session", ())],
    "sshd-above": [("sshd", ())],
    "ssh-agent-above": [("ssh-agent", ())],
    "sshfs-above": [("sshfs", ())],
    "all-of-those-above": [("sshd-session", ()), ("sshd", ()), ("ssh-agent", ()), ("sshfs", ())],
    "a-shell-above": [("proxy", ("x",))],
    "a-script-called-ssh-above": [(WRAPPER, ())],
    "an-ssh-above": [("ssh", OWN_SSH)],
    "an-ssh-given--W-above": [("ssh", JUMP_SSH)],
}
# With and without an ssh above, as a jump host's question is asked in a mount and as it is
# asked once the host's ssh has given up on ConnectTimeout.
ABOVE_AN_SSH = {key: ABOVE[key] for key in ("nothing-above", "an-ssh-above")}
# The host's own question is asked by the ssh sshfs started for it, and by a program that is no
# ssh whose command line ends so, as the fake ssh of tests/test_host_files.py is.
OWN_ASKERS = {"ssh": ("ssh", OWN_SSH), "a-program-that-is-no-ssh": ("proxy", OWN_SSH)}
# Another host's is asked by a jump host's ssh, or by a program a ProxyCommand runs, whose
# command lines end otherwise.
OTHER_ASKERS = {
    "ssh-given--W": ("ssh", JUMP_SSH),
    "ssh-without--W": ("ssh", ("-l", "jumper", "jump.example", "nc", "files.example", "22")),
    "a-shell-with-no-arguments": ("proxy", ()),
    "a-shell-with-other-arguments": ("proxy", ("-W", "error", "-m", "pytest")),
    "-s-sftp-that-is-not-last": ("ssh", ("-s", "sftp", "jump.example")),
    "sftp-that-is-no-subsystem": (
        "ssh",
        ("-l", "jumper", "jump.example", "nc", "files.example", "sftp"),
    ),
    "-s-at-the-end-of-a-word": ("ssh", ("-l", "jumper", "jump-s", "sftp")),
}
# A jump host's ssh below the host's own, as ProxyJump runs it.
JUMP_CHAIN = [("ssh", OWN_SSH), ("ssh", JUMP_SSH)]


@needs_proc
@pytest.mark.parametrize("above", ABOVE.values(), ids=list(ABOVE))
@pytest.mark.parametrize("asker", OWN_ASKERS.values(), ids=list(OWN_ASKERS))
def test_the_hosts_own_question_is_answered_whatever_stands_above_its_asker(
    programs: Path, note: Path, asker: tuple[str, Sequence[str]], above: Chain
) -> None:
    answered = ask_below(programs, [*above, asker], OWN, note=note)

    assert (answered.returncode, answered.stdout, answered.stderr) == (0, STORED + "\n", "")
    assert note.read_text() == ""


@needs_proc
@pytest.mark.parametrize("above", ABOVE_AN_SSH.values(), ids=list(ABOVE_AN_SSH))
@pytest.mark.parametrize("asker", OTHER_ASKERS.values(), ids=list(OTHER_ASKERS))
def test_another_hosts_question_is_refused_and_left_in_the_note(
    programs: Path, note: Path, asker: tuple[str, Sequence[str]], above: Chain
) -> None:
    refused = ask_below(programs, [*above, asker], JUMP_HOST, note=note)

    assert refused.returncode != 0
    assert (refused.stdout, refused.stderr) == ("", "")
    assert note.read_text() == JUMP_HOST + "\n"


@needs_proc
@pytest.mark.parametrize("password", [None, ""])
def test_another_hosts_question_is_noted_with_no_stored_password_too(
    programs: Path, note: Path, password: str | None
) -> None:
    refused = ask_below(programs, JUMP_CHAIN, JUMP_HOST, note=note, password=password)

    assert refused.returncode != 0
    assert refused.stdout == ""
    assert note.read_text() == JUMP_HOST + "\n"


@needs_proc
@pytest.mark.parametrize(
    "question",
    [
        "(jumper@jump.example) Password: ",
        "(jumper@jump.example) \nPassword: ",
        "jumper@jump.example's password: ",
    ],
)
def test_a_jump_hosts_password_question_in_any_form_is_refused_and_names_it(
    programs: Path, note: Path, question: str
) -> None:
    refused = ask_below(programs, JUMP_CHAIN, question, note=note)

    assert refused.returncode != 0
    assert refused.stdout == ""
    assert note.read_text() == question + "\n"
    assert remotefiles.asked_by(note.read_text()) == "jumper@jump.example"


@needs_proc
@pytest.mark.parametrize(
    "question",
    [
        "The authenticity of host 'jump.example (192.0.2.9)' can't be established.\n"
        "Are you sure you want to continue connecting (yes/no/[fingerprint])? ",
        "Enter passphrase for key '/home/eric/.ssh/id_ed25519': ",
        "(jumper@jump.example) Verification code: ",
    ],
)
def test_a_question_that_asks_for_no_password_is_refused_with_no_note(
    programs: Path, note: Path, question: str
) -> None:
    refused = ask_below(programs, JUMP_CHAIN, question, note=note)

    assert refused.returncode != 0
    assert refused.stdout == ""
    assert note.read_text() == ""


@needs_proc
def test_the_note_holds_the_question_refused_last_and_a_long_one_is_cut(
    programs: Path, note: Path
) -> None:
    note.write_text("an older question, longer than the one that replaces it\n")

    ask_below(programs, JUMP_CHAIN, JUMP_HOST, note=note)
    assert note.read_text() == JUMP_HOST + "\n"

    ask_below(programs, JUMP_CHAIN, "x" * 400 + "'s password: ", note=note)
    assert note.read_text() == "x" * 300 + "\n"


@needs_proc
def test_no_note_is_made_where_there_is_none(programs: Path, tmp_path: Path) -> None:
    folder = tmp_path / "notes"
    folder.mkdir()

    for named in (None, folder / "sshfs-gone.asked"):
        refused = ask_below(programs, JUMP_CHAIN, JUMP_HOST, note=named)
        assert refused.returncode != 0
        assert (refused.stdout, refused.stderr) == ("", "")

    assert list(folder.iterdir()) == []


@needs_proc
@pytest.mark.parametrize(
    "chain",
    [JUMP_CHAIN, [OTHER_ASKERS["ssh-given--W"]], [OTHER_ASKERS["a-shell-with-no-arguments"]]],
    ids=["a-jump-hosts-ssh-below-an-ssh", "a-jump-hosts-ssh", "a-shell"],
)
def test_where_nothing_shows_whose_question_it_is_it_is_answered(
    programs: Path, note: Path, tmp_path: Path, chain: Chain
) -> None:
    """With no tr, the command line of the program that asks cannot be read, so nothing says
    the question is another host's, and it is answered."""
    bare = tmp_path / "bare"
    bare.mkdir()

    answered = ask_below(programs, chain, JUMP_HOST, note=note, path=str(bare))

    assert (answered.returncode, answered.stdout, answered.stderr) == (0, STORED + "\n", "")
    assert note.read_text() == ""


def test_the_helper_reads_the_variable_gcm_puts_the_notes_path_in() -> None:
    assert remotefiles.ASKED_VARIABLE == "GCM_ASKED_FILE"
    assert f'"${remotefiles.ASKED_VARIABLE}"' in ASKPASS.read_text()


@pytest.mark.parametrize(
    ("question", "name"),
    [
        ("jumper@jump.example's password: ", "jumper@jump.example"),
        ("(jumper@jump.example) Password: ", "jumper@jump.example"),
        # What follows ssh's own part is the server's, and is never read.
        ("(jumper@jump.example) \nPassword: ", "jumper@jump.example"),
        ("(jumper@jump.example) jumper's password: ", "jumper@jump.example"),
        ("(jumper@jump.example) Password (again): ", "jumper@jump.example"),
        ("jumper@jump.example's password: \nPassword: ", "jumper@jump.example"),
        ("jumper@jump.example's password: bob's password: ", "jumper@jump.example"),
        ("(  jumper@jump.example  ) Password: ", "jumper@jump.example"),
        ("jumper at jump's password: ", "jumper at jump"),
        # No name: nothing of ssh's own, or an empty one.
        ("Password:", ""),
        ("Password: ", ""),
        ("(jumper@jump.example Password: ", ""),
        ("( ) Password: ", ""),
        ("()", ""),
        ("\nPassword: ", ""),
        ("", ""),
        # A control character is dropped, as is a mark that reverses the text.
        ("(jumper\x1b[31m@jump\t.example\r\x07\x7f\u202e) Password: ", "jumper[31m@jump.example"),
        # Text is returned as it is: what shows it shows it as text.
        ("(<b>x</b>&amp;%s{}) Password: ", "<b>x</b>&amp;%s{}"),
    ],
)
def test_who_asked_is_read_from_ssh_s_own_part_of_the_question(question: str, name: str) -> None:
    assert remotefiles.asked_by(question) == name


def test_a_name_of_100_characters_is_kept_and_a_longer_one_is_cut_to_100() -> None:
    assert remotefiles.ASKER_LENGTH == 100
    kept = "j" * 100

    assert remotefiles.asked_by(f"({kept}) Password: ") == kept
    assert remotefiles.asked_by(f"({kept}j) Password: ") == "j" * 99 + "…"
    assert remotefiles.asked_by(f"({'j' * 5000}) Password: ") == "j" * 99 + "…"
    assert remotefiles.asked_by(f"{kept}'s password: ") == kept
    assert remotefiles.asked_by(f"{kept}j's password: ") == "j" * 99 + "…"
    # What is dropped does not count towards the length.
    assert remotefiles.asked_by(f"({kept}\x1b\x07) Password: ") == kept


@pytest.mark.parametrize(
    ("log", "note"),
    [
        ("/home/eric/.cache/gcm/sshfs-web01.log", "/home/eric/.cache/gcm/sshfs-web01.asked"),
        (
            "/home/eric/.cache/gcm/sshfs-web.example.com.log",
            "/home/eric/.cache/gcm/sshfs-web.example.com.asked",
        ),
    ],
)
def test_the_note_is_beside_ssh_s_log_with_its_name(log: str, note: str) -> None:
    assert remotefiles.asked_file(log) == Path(note)
    assert remotefiles.asked_file(Path(log)) == Path(note)


def test_the_note_of_a_mount_is_found_from_the_log_it_is_given() -> None:
    log = remotefiles.ssh_log([Path("/home/eric/.cache/gcm")], "web 01.example")

    assert log is not None
    assert remotefiles.asked_file(log) == Path("/home/eric/.cache/gcm/sshfs-web_01.example.asked")


# -- packaging --------------------------------------------------------------------------


def test_every_script_is_installed_and_executable():
    """ssh runs the helper itself, so a copy installed without its mode runs nothing."""
    makefile = (REPO / "Makefile").read_text()
    for script in sorted((REPO / "data" / "scripts").iterdir()):
        assert os.access(script, os.X_OK), script
        assert re.search(rf"^\tcp data/scripts/{re.escape(script.name)} ", makefile, re.M), script
        assert re.search(rf"^\tchmod \+x .*/scripts/{re.escape(script.name)}$", makefile, re.M), (
            script
        )

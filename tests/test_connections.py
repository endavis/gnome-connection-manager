"""Connection types behind a registry (#228).

Each kind of host is a class in `utils/connections.py`, and what used to compare
`host.type` with a name asks the type instead. These pin how a host's type is found,
what the host dialog asks of each type, the command each builds, and how a type's own
settings are read and kept, without a display. Against real GTK, they check that the
dialog lists the registry's types, that `addTab` opens a host as its type says, a type
with a page of its own in a tab, and that a type's settings get a page of the dialog and
reach gcm.conf and back.

When the registry replaced the branches, the command `addTab` built was recorded for a
matrix of hosts before and after and came out the same. That comparison is in the pull
request; the tests below pin its parts.
"""

from __future__ import annotations

import configparser
import functools
import os
import sys
from typing import TYPE_CHECKING

import pytest

from gnome_connection_manager.utils import connections, crypto
from gnome_connection_manager.utils.hosts import Host, HostUtils
from tests.scenario import glib_complaints, run_script

if TYPE_CHECKING:
    from pathlib import Path

PROGRAMS = connections.Programs(
    expect="/gcm/ssh.expect", username="localme", ssh="ssh", telnet="telnet"
)
SSH, TELNET, RDP, LOCAL = connections.SSH, connections.TELNET, connections.RDP, connections.LOCAL
WEB, VNC, COMMAND = connections.WEB, connections.VNC, connections.COMMAND


def host(ctype="ssh", address="example.test", user="me", password="", **fields):
    record = Host("Work", "box", "", address, user, password)
    record.type, record.port = ctype, "2222"
    settings = {
        "keep_alive": "0",
        "tunnel": [""],
        "x11": False,
        "agent": False,
        "compression": False,
        "compressionLevel": "",
        "private_key": "",
        "extra_params": "",
        **fields,
    }
    for name, value in settings.items():
        setattr(record, name, value)
    return record


# -- the registry ------------------------------------------------------------


def test_the_types_in_the_order_the_dialog_offers_them():
    assert [kind.id for kind in connections.CONNECTION_TYPES] == [
        "ssh",
        "telnet",
        "rdp",
        "local",
        "web",
        "vnc",
        "command",
    ]


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("ssh", SSH),
        ("telnet", TELNET),
        ("rdp", RDP),
        ("local", LOCAL),
        ("web", WEB),
        ("vnc", VNC),
        ("command", COMMAND),
        ("spice", TELNET),
        ("", TELNET),
        (None, TELNET),
    ],
)
def test_a_type_is_found_by_name_and_one_gcm_does_not_know_is_telnet(name, expected):
    """addTab ran telnet for any name it did not know, and still does."""
    assert connections.named(name) is expected


@pytest.mark.parametrize("kind", connections.CONNECTION_TYPES, ids=lambda kind: kind.id)
def test_every_type_gcm_has_is_known(kind):
    assert connections.is_known(kind.id)


@pytest.mark.parametrize("name", ["serial", "", "SSH"])
def test_a_type_gcm_does_not_have_is_not_known_though_it_opens_as_telnet(name):
    """What a newer GCM wrote, or a hand edit: `named` gives Telnet for it, which is no reason
    for the host dialog to take it for one (#669). A type's id is matched as it is written."""
    assert connections.named(name) is TELNET
    assert not connections.is_known(name)


@pytest.mark.parametrize(
    ("ctype", "address", "expected"),
    [
        ("ssh", "", LOCAL),  # the Local button's host
        ("rdp", "", LOCAL),
        ("telnet", None, LOCAL),
        ("ssh", "example.test", SSH),
        ("telnet", "example.test", TELNET),
        ("rdp", "example.test", RDP),
        ("web", "example.test", WEB),
        ("web", "", LOCAL),
        ("vnc", "example.test", VNC),
        # A command host runs its command, and needs no address to (#248).
        ("command", "example.test", COMMAND),
        ("command", "", COMMAND),
        ("command", None, COMMAND),
        ("spice", "example.test", TELNET),
        # The dialog never saves a local host with an address; addTab ran telnet for one.
        ("local", "example.test", TELNET),
    ],
)
def test_what_a_host_opens_as(ctype, address, expected):
    assert connections.for_host(host(ctype, address)) is expected


def test_what_the_host_dialog_asks_of_each_type():
    """Port; whether the connection fields apply, and without an address whether the
    host still runs its command; of them the user and password, and the extra arguments;
    whether SSH's controls and Port forwarding do; whether commands follow a login;
    whether the host opens a tab; and whether its files open over SFTP (#267)."""
    asked = {
        kind.id: (
            kind.default_port,
            kind.remote,
            kind.runs_without_address,
            kind.credentials,
            kind.arguments,
            kind.ssh_options,
            kind.sends_commands,
            kind.opens_tab,
            kind.sftp,
        )
        for kind in connections.CONNECTION_TYPES
    }

    assert asked == {
        "ssh": ("22", True, False, True, True, True, True, True, True),
        "telnet": ("23", True, False, True, True, False, True, True, False),
        "rdp": ("3389", True, False, True, True, False, False, True, False),
        # 23, not empty: the dialog refuses to save a host without a valid port.
        "local": ("23", False, False, True, True, False, True, True, False),
        "web": ("443", True, False, False, False, False, False, False, False),
        # The user and password answer gtk-vnc, and the extra arguments go to a viewer.
        "vnc": ("5900", True, False, True, True, False, False, True, False),
        # Its line is the whole command, and names what it wants of the rest (#248).
        "command": ("22", True, True, True, False, False, True, True, False),
    }


SSH_MISSING = "ssh was not found. Install an SSH client to open SSH hosts."
TELNET_MISSING = "telnet was not found. Install a Telnet client to open Telnet hosts."


def test_what_a_type_needs_that_gcm_cannot_find(monkeypatch):
    monkeypatch.setattr(connections.shutil, "which", lambda _name: None)

    missing = {kind.id: kind.missing(PROGRAMS) for kind in connections.CONNECTION_TYPES}

    assert missing == {
        "ssh": SSH_MISSING,
        "telnet": TELNET_MISSING,
        "rdp": "Neither xfreerdp3 nor xfreerdp was found. Install FreeRDP to open RDP hosts.",
        "local": None,
        "web": "xdg-open was not found. Install xdg-utils to open web hosts.",
        "vnc": "Neither gtk-vnc's GObject bindings nor a VNC viewer was found."
        " Install either to open VNC hosts.",
        "command": None,
    }


@pytest.mark.parametrize(
    ("found", "ssh", "telnet"),
    [
        ({"ssh"}, None, TELNET_MISSING),
        ({"telnet"}, SSH_MISSING, None),
        ({"ssh", "telnet"}, None, None),
    ],
    ids=["only ssh", "only telnet", "both"],
)
def test_ssh_and_telnet_each_ask_for_their_own_program_and_no_other(
    monkeypatch: pytest.MonkeyPatch, found: set[str], ssh: str | None, telnet: str | None
) -> None:
    """Found by the program's name, as `Programs` gives it, so a type is not refused for the
    other's (#700)."""
    monkeypatch.setattr(
        connections.shutil, "which", lambda name: f"/usr/bin/{name}" if name in found else None
    )

    assert (SSH.missing(PROGRAMS), TELNET.missing(PROGRAMS)) == (ssh, telnet)


def test_no_other_type_is_refused_for_want_of_ssh_or_telnet(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A local console, RDP, a web host, VNC and a command host run other programs. The
    Local button's host is of type ssh, which `addTab` asks as the local console it opens (#700)."""
    monkeypatch.setattr(
        connections.shutil,
        "which",
        lambda name: None if name in ("ssh", "telnet") else f"/usr/bin/{name}",
    )

    missing = {kind.id: kind.missing(PROGRAMS) for kind in connections.CONNECTION_TYPES}

    assert missing == {
        "ssh": SSH_MISSING,
        "telnet": TELNET_MISSING,
        "rdp": None,
        "local": None,
        "web": None,
        "vnc": None,
        "command": None,
    }


@pytest.mark.skipif(
    sys.platform == "win32", reason="shutil.which finds a file by its executable bit on POSIX"
)
def test_a_program_named_by_a_path_is_looked_for_there(tmp_path: Path) -> None:
    """The tests name the programs by path, as `app.SSH_BIN` and `app.TEL_BIN` allow: `which`
    answers for one, and not by the name its file has in PATH, where ssh may be installed."""
    ssh, telnet = tmp_path / "ssh", tmp_path / "telnet"
    programs = connections.Programs(
        expect="/gcm/ssh.expect", username="localme", ssh=str(ssh), telnet=str(telnet)
    )

    def asked() -> tuple[str | None, str | None]:
        return SSH.missing(programs), TELNET.missing(programs)

    assert asked() == (SSH_MISSING, TELNET_MISSING)
    for program in (ssh, telnet):
        program.write_text("#!/bin/sh\n", encoding="utf-8")
        program.chmod(0o644)
    assert asked() == (SSH_MISSING, TELNET_MISSING)  # there, and not to be run
    ssh.chmod(0o755)
    assert asked() == (None, TELNET_MISSING)
    telnet.chmod(0o755)
    assert asked() == (None, None)


def test_a_web_host_needs_only_xdg_open(monkeypatch):
    monkeypatch.setattr(
        connections.shutil,
        "which",
        lambda name: "/usr/bin/xdg-open" if name == "xdg-open" else None,
    )

    assert WEB.missing(PROGRAMS) is None


def test_a_local_shell_is_opened_by_addtab_not_by_a_command():
    with pytest.raises(NotImplementedError):
        LOCAL.command(host("local", ""), PROGRAMS)


def test_a_web_host_runs_no_command_and_a_tab_has_no_url():
    with pytest.raises(NotImplementedError):
        WEB.command(host("web"), PROGRAMS)
    with pytest.raises(NotImplementedError):
        SSH.url(host())


# -- web ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "port", "url"),
    [
        ("bmc.example", "443", "https://bmc.example"),
        ("bmc.example", "8443", "https://bmc.example:8443"),
        ("bmc.example/console/", "443", "https://bmc.example/console/"),
        ("bmc.example/console", "8443", "https://bmc.example:8443/console"),
        ("10.0.0.5", "443", "https://10.0.0.5"),
        ("fe80::1", "443", "https://[fe80::1]"),
        ("2001:db8::5", "8443", "https://[2001:db8::5]:8443"),
        (" bmc.example ", "", "https://bmc.example"),
        # With a scheme, the address is the URL, and the port is not added to it.
        ("http://switch.example", "443", "http://switch.example"),
        ("https://nas.example:5001/ui?x=1", "8443", "https://nas.example:5001/ui?x=1"),
    ],
)
def test_a_web_hosts_url(address, port, url):
    record = host("web", address)
    record.port = port

    assert WEB.url(record) == url


# -- vnc: the viewer, where gtk-vnc cannot draw the desktop in a tab ---------


@pytest.mark.parametrize(
    ("installed", "viewer"),
    [
        ({"vncviewer", "xtigervncviewer", "xtightvncviewer"}, "vncviewer"),
        ({"xtigervncviewer", "xtightvncviewer"}, "xtigervncviewer"),
        ({"xtightvncviewer"}, "xtightvncviewer"),
    ],
)
def test_a_vnc_host_runs_the_first_viewer_installed(monkeypatch, installed, viewer):
    monkeypatch.setattr(
        connections.shutil, "which", lambda name: f"/usr/bin/{name}" if name in installed else None
    )

    assert VNC.missing(PROGRAMS) is None
    assert VNC.command(host("vnc"), PROGRAMS).program == viewer


@pytest.mark.parametrize(
    ("address", "extra", "argv"),
    [
        ("example.test", "", ["xtigervncviewer", "example.test::2222"]),
        # Options come before the host, as the viewers' usage has them.
        (
            "10.0.0.5",
            "-ViewOnly -Shared",
            ["xtigervncviewer", "-ViewOnly", "-Shared", "10.0.0.5::2222"],
        ),
        ("fe80::1", "", ["xtigervncviewer", "[fe80::1]::2222"]),
    ],
)
def test_a_vnc_viewer_is_given_its_arguments_then_the_host_and_port(
    monkeypatch, address, extra, argv
):
    monkeypatch.setattr(
        connections.shutil,
        "which",
        lambda name: "/usr/bin/xtigervncviewer" if name == "xtigervncviewer" else None,
    )

    command = VNC.command(host("vnc", address, password="pw", extra_params=extra), PROGRAMS)

    # Never the stored password: the viewer asks for it, and GCM types nothing.
    assert (command.argv, command.environment) == (argv, None)


# -- ssh ---------------------------------------------------------------------


def test_ssh_without_a_password_runs_ssh():
    command = SSH.command(host(), PROGRAMS)

    assert command.argv == ["ssh", "-l", "me", "-p", "2222", "example.test"]
    assert command.program == "ssh"
    assert command.environment is None


def test_ssh_with_a_password_runs_the_script_which_types_it():
    """The script is given the password in its environment, and never in its arguments,
    which every user can read (#314)."""
    command = SSH.command(host(password="pw"), PROGRAMS)

    assert command.argv == ["/gcm/ssh.expect", "ssh", "-l", "me", "-p", "2222", "example.test"]
    assert command.program == "/gcm/ssh.expect"
    assert command.environment == {"GCM_PASSWORD": "pw"}


def test_ssh_gets_each_option_the_host_sets_in_order():
    record = host(
        keep_alive="30",
        tunnel=["8080:localhost:80", "", "1080:*:*"],
        x11=True,
        agent=True,
        compression=True,
        compressionLevel="6",
        private_key="/keys/id",
        extra_params="-o Foo=bar 'a b'",
    )

    assert SSH.command(record, PROGRAMS).argv[5:] == [
        "-o",
        "ServerAliveInterval=30",
        "-L",
        "8080:localhost:80",
        "-D",
        "1080",
        "-X",
        "-A",
        "-C",
        "-o",
        "CompressionLevel=6",
        "-i",
        "/keys/id",
        "-o",
        "Foo=bar",
        "a b",
        "example.test",
    ]


@pytest.mark.parametrize("keep_alive", ["0", ""])
def test_ssh_without_a_keep_alive_or_a_compression_level_gets_neither(keep_alive):
    command = SSH.command(host(keep_alive=keep_alive, compression=True), PROGRAMS)

    assert command.argv == ["ssh", "-l", "me", "-p", "2222", "-C", "example.test"]


def test_an_ssh_host_without_a_user_is_given_the_local_one():
    record = host(user="")

    assert SSH.command(record, PROGRAMS).argv[:3] == ["ssh", "-l", "localme"]
    assert record.user == "localme"  # into the host itself, as addTab always did


def test_a_dynamic_forward_keeps_the_address_it_binds_to():
    """ssh's -D takes [bind_address:]port, which the host writes before its `:*:*`."""
    command = SSH.command(host(tunnel=["127.0.0.1:10800:*:*"]), PROGRAMS)

    assert command.argv[5:7] == ["-D", "127.0.0.1:10800"]


@pytest.mark.parametrize(
    ("kind", "argv"),
    [
        ("ssh", ["ssh", "-l", "me", "-p", "2222", "example.test"]),
        ("telnet", ["telnet", "example.test", "2222"]),
    ],
)
def test_a_host_whose_extra_arguments_are_none_is_given_none(kind, argv):
    """As one made in code, rather than read or edited, can have them."""
    record = host(kind, extra_params=None)

    assert connections.named(kind).command(record, PROGRAMS).argv == argv


# -- telnet ------------------------------------------------------------------


@pytest.mark.parametrize(("user", "password"), [("", "pw"), ("me", ""), ("", "")])
def test_telnet_without_a_user_and_a_password_runs_telnet(user, password):
    record = host("telnet", user=user, password=password, extra_params="-e ^]")

    command = TELNET.command(record, PROGRAMS)

    assert command.argv == ["telnet", "-e", "^]", "example.test", "2222"]
    assert command.environment is None


@pytest.mark.parametrize(("user", "password"), [("", "pw"), ("me", ""), ("", "")])
def test_rdp_without_a_user_and_a_password_runs_freerdp_itself(monkeypatch, user, password):
    """Nothing for ssh.expect to type, so FreeRDP asks for what it needs in the tab."""
    monkeypatch.setattr(
        connections.shutil, "which", lambda name: name if name == "xfreerdp3" else None
    )
    record = host("rdp", user=user, password=password)

    command = RDP.command(record, PROGRAMS)

    assert command.argv == ["xfreerdp3", *connections.rdp_arguments(record)]
    assert command.environment is None


def test_telnet_with_a_user_and_a_password_runs_the_script():
    command = TELNET.command(host("telnet", password="pw"), PROGRAMS)

    assert command.argv == ["/gcm/ssh.expect", "telnet", "-l", "me", "example.test", "2222"]
    assert command.environment == {"GCM_PASSWORD": "pw"}


def test_a_type_gcm_does_not_know_gives_the_script_its_own_name():
    """As addTab always did. The script runs any name but telnet and rdp as ssh."""
    record = host("spice", password="pw")

    command = connections.for_host(record).command(record, PROGRAMS)

    assert command.argv[:2] == ["/gcm/ssh.expect", "spice"]
    assert command.environment == {"GCM_PASSWORD": "pw"}


# -- a password GCM could not read (#598) ------------------------------------
#
# gcm.conf keeps what it holds for one, and the host has no password meanwhile. It is
# connected to as a host that stores none is, and that text, which is no password, is
# given to no program.


@functools.cache
def unreadable_text() -> str:
    """A host's `pass` as gcm.conf holds it, saved under one passphrase and read under
    another. Made once for every case below, as PBKDF2 makes each key slowly on purpose."""
    return crypto.encrypt("the passphrase it was saved under", "s3cret")


def loaded(ctype: str, stored: str, **options: str) -> Host:
    """A host as HostUtils reads it from a gcm.conf holding `stored`."""
    values = {
        "group": "Work",
        "name": "box",
        "host": "example.test",
        "user": "me",
        "port": "2222",
        "type": ctype,
        "pass": stored,
        **options,
    }
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    for option, value in values.items():
        config.set("host 1", option, value)
    host: Host = HostUtils.load_host_from_ini(config, "host 1", "the passphrase in use")
    return host


@pytest.mark.parametrize(
    ("ctype", "options"),
    [
        ("ssh", {}),
        ("telnet", {}),
        ("rdp", {}),
        # Its line names {password}, so it is given GCM_PASSWORD: empty, where none is stored.
        ("command", {"command.line": "connect {address} {password}"}),
    ],
)
def test_a_host_whose_password_could_not_be_read_connects_as_one_with_none(
    monkeypatch: pytest.MonkeyPatch, ctype: str, options: dict[str, str]
) -> None:
    """Not through ssh.expect, which would type the text at a prompt as the password, nor
    with it in the command's environment, where the command reads it as one. A VNC viewer
    is given none of a host's passwords, so it has no case."""
    monkeypatch.setattr(
        connections.shutil, "which", lambda name: name if name == "xfreerdp3" else None
    )
    stored = unreadable_text()
    unread, none = loaded(ctype, stored, **options), loaded(ctype, "", **options)

    # The host is one GCM could not read, and the other is one with no password.
    assert (unread.unread_pass, none.unread_pass) == (stored, "")
    commands = [connections.for_host(host).command(host, PROGRAMS) for host in (unread, none)]

    assert commands[0] == commands[1]  # the arguments, and the environment
    for command in commands:
        given = [*command.argv, *(command.environment or {}).values()]
        assert not any(stored in text for text in given)


# -- a password of spaces alone (#634) ---------------------------------------
#
# The host dialog saves one as it was typed, so whether a host has a password is asked of
# its text, never of what is left once the spaces are taken off.


@pytest.mark.parametrize("ctype", ["ssh", "telnet", "rdp", "command"])
def test_a_password_of_spaces_alone_is_a_stored_one(
    monkeypatch: pytest.MonkeyPatch, ctype: str
) -> None:
    monkeypatch.setattr(
        connections.shutil, "which", lambda name: name if name == "xfreerdp3" else None
    )
    record = host(ctype, password="   ")
    if ctype == "command":
        # Its line names {password}, so it is given GCM_PASSWORD.
        record.type_settings = {"command.line": "connect {password}"}

    command = connections.for_host(record).command(record, PROGRAMS)

    assert command.environment == {"GCM_PASSWORD": "   "}


# -- settings of a type's own ------------------------------------------------
#
# These use a type of their own, so that they hold whatever the real types' settings
# become.


class Example(connections.ConnectionType):
    id = "example"
    settings_title = "Example"
    settings = (
        connections.Setting("view-only", "View only", False),
        connections.Setting("quality", "Quality", "high"),
    )


EXAMPLE = Example()


def test_a_type_added_to_the_registry_is_found_by_name(monkeypatch):
    monkeypatch.setattr(connections, "CONNECTION_TYPES", (*connections.CONNECTION_TYPES, EXAMPLE))

    assert connections.named("example") is EXAMPLE


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, False),
        ("True", True),
        ("False", False),
        # What configparser's getboolean reads, as the other flags of a host are read.
        ("yes", True),
        ("on", True),
        ("0", False),
        ("maybe", False),
    ],
)
def test_a_flag_reads_what_a_host_stored_or_its_default(text, expected):
    flag = connections.Setting("view-only", "View only", False)

    assert flag.is_flag
    assert flag.value(text) is expected


@pytest.mark.parametrize(("text", "expected"), [(None, "high"), ("low", "low"), ("", "")])
def test_text_reads_what_a_host_stored_or_its_default(text, expected):
    text_setting = connections.Setting("quality", "Quality", "high")

    assert not text_setting.is_flag
    assert text_setting.value(text) == expected


CODEC = connections.Setting("codec", "Codec", "tight", choices=(("raw", "Raw"), ("tight", "Tight")))


class Chooser(connections.ConnectionType):
    id = "chooser"
    settings = (CODEC,)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        (None, "tight"),
        ("raw", "raw"),
        ("tight", "tight"),
        # One a newer GCM offers, or a hand edit, is the default, as a flag's is.
        ("lossy", "tight"),
        ("", "tight"),
        ("Raw", "tight"),  # a label, not a value
    ],
)
def test_a_choice_reads_what_a_host_stored_or_its_default(text, expected):
    """A choice is a third kind of setting, drawn as a combo box (#278)."""
    assert CODEC.is_choice and not CODEC.is_flag
    assert CODEC.value(text) == expected


def test_a_choice_is_kept_by_its_value_and_only_while_it_is_not_the_default():
    chooser = Chooser()
    record = host("chooser")

    record.type_settings = chooser.stored_settings({"codec": "raw"})

    assert record.type_settings == {"chooser.codec": "raw"}
    assert chooser.settings_of(record) == {"codec": "raw"}
    assert chooser.stored_settings({"codec": "tight"}) == {}


def test_a_choices_default_is_one_of_its_choices():
    with pytest.raises(ValueError, match="one of its choices"):
        connections.Setting("codec", "Codec", "lossy", choices=(("raw", "Raw"),))


@pytest.mark.parametrize("key", ["viewOnly", "view only", "view.only", "view=only", ""])
def test_a_key_configparser_would_not_give_back_is_refused(key):
    """It folds an option's name to lower case as it writes it, so `viewOnly` would be
    written as `example.viewonly` and never found again."""
    with pytest.raises(ValueError, match="lower case"):
        connections.Setting(key, "Label")


def test_a_types_settings_are_found_under_its_prefix_and_others_are_not_its_own():
    record = host("example")
    record.type_settings = {"example.quality": "low", "other.quality": "medium"}

    assert EXAMPLE.option("quality") == "example.quality"
    assert EXAMPLE.settings_of(record) == {"view-only": False, "quality": "low"}


@pytest.mark.parametrize(
    ("values", "stored"),
    [
        ({"view-only": False, "quality": "high"}, {}),
        ({"view-only": True, "quality": "high"}, {"example.view-only": "True"}),
        ({"view-only": False, "quality": ""}, {"example.quality": ""}),
        (
            {"view-only": True, "quality": "low"},
            {"example.view-only": "True", "example.quality": "low"},
        ),
    ],
)
def test_a_host_keeps_only_what_differs_from_a_default_and_reads_it_back(values, stored):
    record = host("example")

    record.type_settings = EXAMPLE.stored_settings(values)

    assert record.type_settings == stored
    assert EXAMPLE.settings_of(record) == values


def test_a_type_without_settings_keeps_none():
    assert SSH.stored_settings({}) == {}
    assert SSH.settings_of(host()) == {}


# -- what an edit keeps of a host's settings (#635) --------------------------
#
# The host dialog shows the settings of one type, and OK keeps the rest as they were.

HIGH = {"view-only": False, "quality": "high"}
LOW = {"view-only": False, "quality": "low"}


@pytest.mark.parametrize(
    ("stored", "was", "kind", "values", "kept"),
    [
        pytest.param(
            {"example.quality": "low", "example.new": "1"},
            EXAMPLE,
            EXAMPLE,
            {"view-only": True, "quality": "low"},
            {"example.new": "1", "example.quality": "low", "example.view-only": "True"},
            id="the same type: its page replaces them, and the setting no type declares stays",
        ),
        pytest.param(
            {"example.quality": "low", "example.new": "1"},
            EXAMPLE,
            EXAMPLE,
            HIGH,
            {"example.new": "1"},
            id="the same type, back to the defaults: none of its own is written",
        ),
        pytest.param(
            {"example.quality": "low", "example.new": "1"},
            EXAMPLE,
            SSH,
            {},
            {"example.new": "1"},
            id="to a type without settings: those of the type it had go",
        ),
        pytest.param(
            {"ssh.new": "1"},
            SSH,
            EXAMPLE,
            LOW,
            {"ssh.new": "1", "example.quality": "low"},
            id="from a type without settings: the chosen page's are added",
        ),
        pytest.param(
            {"example.quality": "low"},
            EXAMPLE,
            Chooser(),
            {"codec": "raw"},
            {"chooser.codec": "raw"},
            id="to another type: the old one's go, the new one's page is written",
        ),
        pytest.param(
            {"example.quality": "low"},
            SSH,
            EXAMPLE,
            HIGH,
            {},
            id="one of the chosen type's, held by a host of another, goes if its page leaves the default",
        ),
        pytest.param(
            {"chooser.codec": "raw", "serial.speed": "9600"},
            SSH,
            EXAMPLE,
            HIGH,
            {"chooser.codec": "raw", "serial.speed": "9600"},
            id="those of a third type, and of one GCM does not know, stay",
        ),
    ],
)
def test_an_edit_replaces_only_the_settings_of_the_two_types(stored, was, kind, values, kept):
    before = dict(stored)

    assert connections.edited_settings(stored, was, kind, values) == kept
    assert stored == before


# -- against real GTK --------------------------------------------------------

# -- which sessions dropped (#239) ---------------------------------------------

# Each line as the client printed it when the session ended so, measured against a
# non-root sshd 9.6p1 and busybox telnetd with OpenSSH 9.6p1 and inetutils telnet 2.5.
SSH_ENDINGS = [
    # (how it ended, status, last lines, dropped, refused)
    ("remote exit", 0, "$ exit\nConnection to 10.0.0.5 closed.\n", False, False),
    ("remote exit 3", 3, "$ exit 3\nConnection to 10.0.0.5 closed.\n", False, False),
    ("ssh's ~. escape", 255, "$ Connection to 10.0.0.5 closed.\n", False, False),
    ("the remote shell killed", 255, "$ Connection to 10.0.0.5 closed.\n", False, False),
    (
        "the server shut down",
        255,
        "$ Connection to 10.0.0.5 closed by remote host.\nConnection to 10.0.0.5 closed.\n",
        True,
        False,
    ),
    ("the server froze", 255, "$ Timeout, server 10.0.0.5 not responding.\n", True, False),
    ("a refused key", 255, "ops@10.0.0.5: Permission denied (publickey).\n", False, True),
    (
        "a refused host key",
        255,
        "No ED25519 host key is known for 10.0.0.5 and you have requested strict checking.\n"
        "Host key verification failed.\n",
        False,
        True,
    ),
    (
        "a name that does not resolve",
        255,
        "ssh: Could not resolve hostname db.invalid: Name or service not known\n",
        False,
        False,
    ),
    # While a server is rebooting: not a drop, not refused, so an attempt that failed.
    (
        "the connection refused",
        255,
        "ssh: connect to host 10.0.0.5 port 22: Connection refused\n",
        False,
        False,
    ),
    # The same words from a program run in the session are not ssh's: its status is not 255.
    ("a program's own output", 1, "Connection to x closed by remote host.\n", False, False),
]


@pytest.mark.parametrize(
    ("ending", "status", "tail", "dropped", "refused"), SSH_ENDINGS, ids=[e[0] for e in SSH_ENDINGS]
)
def test_which_ssh_sessions_dropped(ending, status, tail, dropped, refused):
    assert SSH.dropped(status, tail) is dropped
    assert SSH.refused(status, tail) is refused


@pytest.mark.parametrize(
    ("status", "dropped", "refused"),
    [
        (147, True, False),
        (0, False, False),
        (134, False, True),
        (143, False, True),
        (140, False, False),
    ],
)
def test_which_rdp_sessions_dropped(status, dropped, refused):
    """FreeRDP 3's statuses measured for #225: 147 Network disconnect, 0 its window
    closed, 134 a logon failure, 143 a certificate not trusted, 140 a name not found."""
    assert RDP.dropped(status, "") is dropped
    assert RDP.refused(status, "") is refused


@pytest.mark.parametrize(
    "tail",
    ["$ exit\nConnection closed by foreign host.\n", "telnet> quit\nConnection closed.\n"],
)
def test_telnet_never_drops(tail):
    """It exits 0 however the session ends, and a server that dies says what a remote
    `exit` says, measured: nothing tells a drop apart."""
    for status in (0, 1, 255):
        assert not TELNET.dropped(status, tail)
        assert not TELNET.refused(status, tail)


def test_nor_does_a_local_shell_a_web_host_or_vnc():
    """VNC is out of #239's scope: its viewer, in a tab or a terminal, is not asked."""
    for kind in (LOCAL, WEB, VNC):
        assert not kind.dropped(255, "Connection to x closed by remote host.\n")


_SCRIPT = r"""
import os, shutil, sys, tempfile, threading, time
scenario = sys.argv[1]
os.environ["HOME"] = tempfile.mkdtemp(); sys.argv = ["gcm"]
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gtk
from gnome_connection_manager import app

app.conf.STARTUP_LOCAL = False
app.conf.CHECK_UPDATES = False
app.wMain = w = app.Wmain(application=None)

def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

if scenario == "the-dialog-lists-the-registry":
    dialog = app.Whost()
    dialog.init("")
    listed = [row[0] for row in dialog.cmbType.get_model()]
    assert listed == ["ssh", "telnet", "rdp", "local", "web", "vnc", "command"], listed
    assert dialog.cmbType.get_active_text() == "ssh"
    ports = {}
    for kind in listed:
        assert dialog.cmbType.set_active_id(kind), kind
        ports[kind] = dialog.txtPort.get_text()
    expected = {
        "ssh": "22", "telnet": "23", "rdp": "3389", "local": "23", "web": "443", "vnc": "5900",
        "command": "22",
    }
    assert ports == expected, ports
    dialog.get_widget("wHost").destroy()
elif scenario == "addtab-opens-each-host-as-its-type-says":
    ran, typed = [], []
    app.vte_run = lambda terminal, command, arg=None, environment=None: ran.append(
        (command, arg, environment)
    )
    w.send_data = lambda terminal, data: typed.append(data)
    app.TYPE_PAGES = {}  # as without gtk-vnc, wherever this runs
    found = {
        "ssh": "/usr/bin/ssh",
        "telnet": "/usr/bin/telnet",
        "xfreerdp3": "/usr/bin/xfreerdp3",
        "xdg-open": "/usr/bin/xdg-open",
        "xtigervncviewer": "/usr/bin/xtigervncviewer",
    }
    shutil.which = lambda name, *args, **kwargs: found.get(name)
    browsed = []
    app.open_in_browser = browsed.append

    def open_host(ctype, address, user="me", password="", settings=None):
        record = app.Host("Work", ctype, "", address, user, password)
        record.type, record.port, record.keep_alive = ctype, "2222", "0"
        record.type_settings = settings or {}
        before = len(ran)
        w.addTab(w.nbConsole, record)
        terminal = app.page_terminal(w.nbConsole.get_nth_page(w.nbConsole.get_n_pages() - 1))
        return ran[before:], getattr(terminal, "command", None)

    shown, command = open_host("ssh", "")  # the Local button's host is of type ssh
    assert shown == [(app.SHELL, None, None)] and command is None, (shown, command)

    # The stored password goes to the script in its environment (#314).
    shown, command = open_host("ssh", "example.test", password="pw")
    argv = [app.SSH_COMMAND, "ssh", "-l", "me", "-p", "2222", "example.test"]
    assert shown == [(app.SSH_COMMAND, argv, {"GCM_PASSWORD": "pw"})], shown
    assert command == (app.SSH_COMMAND, argv, {"GCM_PASSWORD": "pw"}), command

    shown, command = open_host("telnet", "example.test")
    argv = ["telnet", "example.test", "2222"]
    assert shown == [("telnet", argv, None)] and command == ("telnet", argv, None), shown

    shown, command = open_host("rdp", "example.test")
    # Resizing with the window is on for a host that never set it (#278).
    argv = ["xfreerdp3", "/v:example.test", "/port:2222", "/u:me", "/dynamic-resolution"]
    assert shown == [("xfreerdp3", argv, None)] and command == ("xfreerdp3", argv, None), shown

    # A web host opens in the browser, and no tab: nothing is spawned or added.
    tabs = w.nbConsole.get_n_pages()
    record = app.Host("Work", "bmc", "", "bmc.example/console", "me", "pw")
    record.type, record.port = "web", "8443"
    w.addTab(w.nbConsole, record)
    assert browsed == ["https://bmc.example:8443/console"], browsed
    assert w.nbConsole.get_n_pages() == tabs and len(ran) == 4, (w.nbConsole.get_n_pages(), ran)

    # Without gtk-vnc, a VNC host runs a viewer in a terminal, which asks for the password.
    shown, command = open_host("vnc", "example.test", password="pw")
    argv = ["xtigervncviewer", "example.test::2222"]
    assert shown == [("xtigervncviewer", argv, None)], shown
    assert command == ("xtigervncviewer", argv, None), command

    # A command host runs its line through sh, with the host's values quoted, and gets
    # its password in its environment, only when the line names it (#248).
    line = "IPMI_PASSWORD={password} ipmitool -H {address} -U {user} -E sol activate"
    shown, command = open_host("command", "bmc.test", password="pw", settings={"command.line": line})
    argv = ["sh", "-c", 'IPMI_PASSWORD="$GCM_PASSWORD" ipmitool -H bmc.test -U me -E sol activate']
    assert shown == [("sh", argv, {"GCM_PASSWORD": "pw"})], shown
    assert command == ("sh", argv, {"GCM_PASSWORD": "pw"}), command
    # And needs no address to run it.
    line = "kubectl exec -it {name} -- sh"
    shown, command = open_host("command", "", password="pw", settings={"command.line": line})
    argv = ["sh", "-c", "kubectl exec -it command -- sh"]
    assert shown == [("sh", argv, None)] and command == ("sh", argv, None), shown

    # Nothing typed into a tab, where GCM typed ssh's password 2 s after its spawn, and
    # a key pressed meanwhile became part of it (#314).
    pump(2.5)
    assert typed == [], typed
elif scenario == "a-host-whose-program-is-missing-opens-no-tab":
    # ssh and telnet are named by paths where nothing is, so what is installed here is no part of it.
    ran, shown = [], []
    app.vte_run = lambda terminal, command, arg=None, environment=None: ran.append((command, arg))
    app.msgbox = shown.append
    app.TYPE_PAGES = {}
    nothing = os.path.join(tempfile.mkdtemp(), "nothing")
    app.SSH_BIN, app.TEL_BIN = os.path.join(nothing, "ssh"), os.path.join(nothing, "telnet")

    def open_host(ctype, address, password=""):
        record = app.Host("Work", ctype, "", address, "me", password)
        record.type, record.port, record.keep_alive = ctype, "2222", "0"
        before = w.nbConsole.get_n_pages()
        w.addTab(w.nbConsole, record)
        return w.nbConsole.get_n_pages() - before

    ssh = "ssh was not found. Install an SSH client to open SSH hosts."
    telnet = "telnet was not found. Install a Telnet client to open Telnet hosts."
    # Said before a tab opens, whether a password is stored or not, and nothing is run.
    assert open_host("ssh", "example.test") == 0 and shown == [ssh], shown
    assert open_host("ssh", "example.test", password="pw") == 0 and shown == [ssh] * 2, shown
    assert open_host("telnet", "example.test") == 0 and shown == [ssh] * 2 + [telnet], shown
    # A type GCM does not know, with an address, opens as Telnet: it is asked as Telnet.
    assert open_host("spice", "example.test") == 0 and shown == [ssh] * 2 + [telnet] * 2, shown
    assert ran == [], ran
    # The Local button's host is of type ssh and has no address: it opens a shell, which needs neither.
    assert open_host("ssh", "") == 1 and ran == [(app.SHELL, None)], ran
    assert open_host("telnet", "") == 1 and len(ran) == 2, ran
    assert len(shown) == 4, shown
elif scenario == "a-types-page-opens-in-a-tab":
    ran = []
    app.vte_run = lambda terminal, command, arg=None, environment=None: ran.append((command, arg))
    shutil.which = lambda name, *args, **kwargs: None  # no viewer: the page needs none
    shown = []
    app.msgbox = shown.append
    opened = []

    class Page(Gtk.Box):
        # A page of a type's own, as TYPE_PAGES holds, which records what GCM asks of it.
        def __init__(self, host, ended):
            Gtk.Box.__init__(self)
            self.host, self.ended = host, ended
            self.keyboard = Gtk.DrawingArea(can_focus=True)
            self.pack_start(self.keyboard, True, True, 0)

        def open(self):
            opened.append((self.host.name, self.get_parent() is not None))

    app.TYPE_PAGES = {"vnc": Page}

    def open_host(name):
        record = app.Host("Work", name, "", "example.test", "me", "pw")
        record.type, record.port = "vnc", "5900"
        w.addTab(w.nbConsole, record)
        pump(0.3)
        page = w.nbConsole.get_nth_page(w.nbConsole.get_n_pages() - 1)
        return page, w.nbConsole.get_tab_label(page)

    page, label = open_host("desk")
    assert isinstance(page, Page) and label.get_text().strip() == "desk", (page, label.get_text())
    # Opened once it is a tab, with the keyboard in it, and without a viewer or a message.
    assert opened == [("desk", True)] and ran == [] and shown == [], (opened, ran, shown)
    assert w.wMain.get_focus() is page.keyboard, w.wMain.get_focus()

    # It ends as a terminal's tab does. Only on clean exit keeps it after a failure.
    app.conf.AUTO_CLOSE_TAB, app.conf.ENDED_MARK_TAB = 2, 1
    other, other_label = open_host("other")  # the first is now out of sight
    page.ended(1)
    pump(0.2)
    assert page.get_parent() is w.nbConsole and not label.is_active, "a failed end closed the tab"
    assert label.needs_attention and not other_label.needs_attention
    other.ended(0)
    pump(0.2)
    assert other.get_parent() is None, "a clean end left the tab open"

    app.conf.ENDED_MARK_TAB = 0
    quiet, quiet_label = open_host("quiet")
    w.nbConsole.set_current_page(w.nbConsole.page_num(page))
    quiet.ended(1)
    assert not quiet_label.needs_attention, "marked with Mark tab when the session ends off"
elif scenario == "open-in-browser":
    # A fake xdg-open on PATH, which records what it was given and exits as told.
    shown = []
    app.msgbox = shown.append
    bin_dir = tempfile.mkdtemp()
    opened = os.path.join(bin_dir, "opened")

    def xdg_open_exits(status):
        path = os.path.join(bin_dir, "xdg-open")
        with open(path, "w") as script:
            script.write(f'#!/bin/sh\nprintf "%s\\n" "$@" >> {opened}\nexit {status}\n')
        os.chmod(path, 0o755)

    os.environ["PATH"] = bin_dir + os.pathsep + os.environ["PATH"]
    xdg_open_exits(0)
    app.open_in_browser("https://bmc.example:8443/a b?x=1")
    pump(1.0)
    assert open(opened).read().splitlines() == ["https://bmc.example:8443/a b?x=1"]
    assert shown == [], shown

    xdg_open_exits(4)
    app.open_in_browser("https://down.example/")
    pump(1.0)
    assert shown == ["Could not open https://down.example/: xdg-open exited with status 4"], shown

    shown.clear()
    os.environ["PATH"] = tempfile.mkdtemp()  # no xdg-open at all
    app.open_in_browser("https://gone.example/")
    assert len(shown) == 1 and shown[0].startswith("Could not open https://gone.example/: "), shown
elif scenario == "xdg-open-reaches-the-browser":
    # The real xdg-open, given a browser of its own through a desktop file, and a second
    # one through BROWSER, each leaving a mark, so that it can never reach a real one. A
    # mail client too, which a Ctrl+click on an address opens (#232).
    root = tempfile.mkdtemp()
    opened = os.path.join(root, "opened")
    for name in ("desktop", "envvar", "mail"):
        with open(os.path.join(root, name), "w") as script:
            script.write(f'#!/bin/sh\nprintf "{name} %s\\n" "$@" >> {opened}\n')
        os.chmod(os.path.join(root, name), 0o755)
    os.makedirs(os.path.join(root, "share", "applications"))
    with open(os.path.join(root, "share", "applications", "fake-browser.desktop"), "w") as entry:
        entry.write(
            "[Desktop Entry]\nType=Application\nName=Fake browser\n"
            f"Exec={root}/desktop %u\nMimeType=x-scheme-handler/https;\nNoDisplay=true\n"
        )
    with open(os.path.join(root, "share", "applications", "fake-mail.desktop"), "w") as entry:
        entry.write(
            "[Desktop Entry]\nType=Application\nName=Fake mail\n"
            f"Exec={root}/mail %u\nMimeType=x-scheme-handler/mailto;\nNoDisplay=true\n"
        )
    os.environ.update(
        XDG_DATA_HOME=os.path.join(root, "share"),
        XDG_DATA_DIRS=os.path.join(root, "share"),
        XDG_CONFIG_HOME=root,
        XDG_CONFIG_DIRS=root,
        BROWSER=os.path.join(root, "envvar"),
    )
    for name in ("XDG_CURRENT_DESKTOP", "DESKTOP_SESSION", "KDE_FULL_SESSION", "GNOME_DESKTOP_SESSION_ID"):
        os.environ.pop(name, None)
    shown = []
    app.msgbox = shown.append
    # xdg-open finds a handler by the scheme as written, and sent these two to BROWSER
    # until open_in_browser lowered it. Only the scheme: a path keeps its case.
    urls = ["https://bmc.example/console", "HTTPS://bmc.example/Console", "MAILTO:ops@example.test"]
    for url in urls:
        app.open_in_browser(url)
    end = time.monotonic() + 10
    while (not os.path.exists(opened) or len(open(opened).readlines()) < len(urls)) and time.monotonic() < end:
        pump(0.1)
    pump(0.5)
    assert sorted(open(opened).read().splitlines()) == [
        "desktop https://bmc.example/Console",
        "desktop https://bmc.example/console",
        "mail mailto:ops@example.test",
    ], open(opened).read()
    assert shown == [], shown
elif scenario == "the-types-with-settings-add-pages":
    dialog = app.Whost()
    dialog.init("")
    notebook = dialog.get_widget("nbHost")
    assert list(dialog.type_pages) == ["rdp", "command"], dialog.type_pages
    assert notebook.get_n_pages() == 7, notebook.get_n_pages()
    dialog.get_widget("wHost").destroy()
elif scenario == "a-types-page-in-the-host-dialog":
    from gnome_connection_manager.utils import connections

    class Example(connections.ConnectionType):
        id = "example"
        settings_title = "Example"
        settings = (
            connections.Setting("view-only", "View only", False),
            connections.Setting("quality", "Quality", "high"),
            connections.Setting("shared", "Shared", True),
            connections.Setting(
                "codec", "Codec", "tight", choices=(("raw", "Raw"), ("tight", "Tight"))
            ),
        )

    connections.CONNECTION_TYPES = (*connections.CONNECTION_TYPES, Example())
    # A type marks its labels with N_, and the dialog translates them as it draws them.
    ours = ("Example", "View only", "Quality", "Shared", "Codec", "Raw", "Tight")
    app._ = lambda text, gettext=app._: text.upper() if text in ours else gettext(text)

    def shown(dialog):
        # The tabs drawn: a hidden page takes its tab with it.
        notebook = dialog.get_widget("nbHost")
        pump(0.2)
        pages = [notebook.get_nth_page(n) for n in range(notebook.get_n_pages())]
        return [notebook.get_tab_label(page) for page in pages if notebook.get_tab_label(page).get_mapped()]

    dialog = app.Whost()
    dialog.init("")
    notebook = dialog.get_widget("nbHost")
    page, controls = dialog.type_pages["example"]
    tunnels, example_tab = dialog.get_widget("tunnelGrid"), notebook.get_tab_label(page)
    assert example_tab.get_text() == "EXAMPLE"
    # After Port forwarding, in the order the types are listed.
    places = [notebook.page_num(dialog.type_pages[kind][0]) for kind in ("rdp", "command", "example")]
    assert places == [notebook.page_num(tunnels) + n for n in (1, 2, 3)], places

    ssh_tabs = shown(dialog)  # a new host is ssh
    assert notebook.get_tab_label(tunnels) in ssh_tabs and example_tab not in ssh_tabs
    dialog.cmbType.set_active_id("telnet")
    telnet_tabs = shown(dialog)
    dialog.cmbType.set_active_id("example")
    example_tabs = shown(dialog)
    assert example_tab in example_tabs and notebook.get_tab_label(tunnels) not in example_tabs
    # What a type with no settings of its own is shown, and its page besides.
    assert [tab for tab in example_tabs if tab != example_tab] == telnet_tabs

    # Drawn as Properties is: a check box for a flag, a combo box for a choice, an entry
    # for text, each labelled.
    notebook.set_current_page(notebook.page_num(page))
    pump(0.2)
    assert isinstance(controls["view-only"], Gtk.CheckButton) and controls["view-only"].get_mapped()
    assert isinstance(controls["quality"], Gtk.Entry) and controls["quality"].get_mapped()
    assert isinstance(controls["codec"], Gtk.ComboBoxText) and controls["codec"].get_mapped()
    # Each choice by its label, translated.
    assert [row[0] for row in controls["codec"].get_model()] == ["RAW", "TIGHT"]
    # At their defaults, which a new host starts with.
    assert controls["quality"].get_text() == "high" and not controls["view-only"].get_active()
    assert controls["shared"].get_active() and controls["codec"].get_active_id() == "tight"
    [grid] = page.get_children()  # and no line of help, which Example has none of
    labels = {child.get_text() for child in grid.get_children() if isinstance(child, Gtk.Label)}
    assert labels == {"VIEW ONLY", "QUALITY", "SHARED", "CODEC"}, labels

    # What was typed survives choosing another type and coming back.
    controls["view-only"].set_active(True)
    controls["quality"].set_text("low")
    controls["codec"].set_active_id("raw")
    dialog.cmbType.set_active_id("ssh")
    dialog.cmbType.set_active_id("example")
    assert controls["view-only"].get_active() and controls["quality"].get_text() == "low"
    assert controls["codec"].get_active_id() == "raw"

    dialog.cmbGroup.get_children()[0].set_text("Work")
    dialog.txtName.set_text("box")
    dialog.txtHost.set_text("example.test")
    dialog.on_okbutton1_clicked(None)
    saved = {"example.view-only": "True", "example.quality": "low", "example.codec": "raw"}
    assert app.groups["Work"][0].type_settings == saved, app.groups["Work"][0].type_settings
    written = [line.strip() for line in open(app.CONFIG_FILE) if line.startswith("example.")]
    expected = ["example.view-only = True", "example.quality = low", "example.codec = raw"]
    assert written == expected, written

    # Read back as GCM starts, and shown again for an edit.
    app.groups.clear()
    w.loadConfig()
    loaded = app.groups["Work"][0]
    assert loaded.type_settings == saved, loaded.type_settings
    edit = app.Whost()
    edit.init("Work", loaded)
    page, controls = edit.type_pages["example"]
    assert edit.get_widget("nbHost").get_tab_label(page) in shown(edit)
    assert controls["view-only"].get_active() and controls["quality"].get_text() == "low"
    assert controls["codec"].get_active_id() == "raw"

    # Back to the defaults, a host keeps nothing; and a host of another type keeps none
    # of what a hidden page holds. Text is read stripped, as the dialog's other fields are.
    controls["view-only"].set_active(False)
    controls["quality"].set_text("  high ")
    controls["codec"].set_active_id("tight")
    edit.on_okbutton1_clicked(None)
    assert app.groups["Work"][0].type_settings == {}, app.groups["Work"][0].type_settings
    written = [line.strip() for line in open(app.CONFIG_FILE) if line.startswith("example.")]
    assert written == [], written  # a save rewrites the host's section, not adds to it
    other = app.Whost()
    other.init("Work", app.groups["Work"][0])
    other.type_pages["example"][1]["quality"].set_text("low")
    other.cmbType.set_active_id("telnet")
    other.on_okbutton1_clicked(None)
    assert app.groups["Work"][0].type == "telnet" and app.groups["Work"][0].type_settings == {}

    # A choice stored that the type does not offer, such as one a newer GCM saved, shows as
    # stored, an entry of its own for this host, so that OK keeps it (#669). Opening the host
    # in a tab still uses the default, which `Setting.value` gives.
    unknown = app.groups["Work"][0]
    unknown.type, unknown.type_settings = "example", {"example.codec": "lossy"}
    edit = app.Whost()
    edit.init("Work", unknown)
    assert edit.type_pages["example"][1]["codec"].get_active_id() == "lossy"
else:
    raise SystemExit("no scenario " + scenario)
# Nothing still running as the process exits. With the update check on, open-in-browser
# exited 16 ms into the check's request on every run, measured, and it is the scenario
# that died of SIGSEGV at exit on CI now and then (#316).
assert threading.enumerate() == [threading.main_thread()], threading.enumerate()
print("OK")
"""


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for a real terminal",
)
@pytest.mark.parametrize(
    "scenario",
    [
        "the-dialog-lists-the-registry",
        "addtab-opens-each-host-as-its-type-says",
        "a-host-whose-program-is-missing-opens-no-tab",
        "a-types-page-opens-in-a-tab",
        "open-in-browser",
        "xdg-open-reaches-the-browser",
        "the-types-with-settings-add-pages",
        "a-types-page-in-the-host-dialog",
    ],
)
def test_the_registry_against_real_gtk(scenario):
    pytest.importorskip("gi", reason="PyGObject not available")
    result = run_script(_SCRIPT, scenario)

    assert glib_complaints(result.stderr) == []

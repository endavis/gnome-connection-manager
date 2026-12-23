"""Tests for Host and HostUtils, exercised directly rather than through app.py.

No `app_module` fixture and no import of `app`, so nothing here runs against the `gi`
stub in conftest.py. That is what the extraction bought (#138).
"""

from __future__ import annotations

import configparser
import dataclasses
import io
from pathlib import Path
from typing import Any

import pytest

from gnome_connection_manager.utils import configfile, connections, crypto, hosts


def reread(cp):
    """Serialize and parse back, the way writeConfig and loadConfig actually do it.

    Not a detour: it tests the path the application takes, through the file's text.
    `save_host_to_ini` sets text, as `RawConfigParser.write` makes of any value (#629). It
    used to hand `cp.set` real bools, which `RawConfigParser` stores as they are, so
    `getboolean` choked on them in memory, and the round trip through text was how a test
    got past that instead of patching `RawConfigParser.set`.
    """
    buf = io.StringIO()
    cp.write(buf)
    out = configparser.RawConfigParser()
    out.read_string(buf.getvalue())
    return out


def make_sample_host():
    return hosts.Host(
        "infra",
        "primary",
        "core router",
        "router.example.com",
        "netops",
        "topsecret",
        "/home/netops/.ssh/id_rsa",
        "2200",
        "L8080:localhost:80,L8443:localhost:443",
        "ssh",
        "echo start\nrun-checks",
        "30",
        "#111111",
        "#222222",
        True,
        True,
        False,
        "5",
        "-oStrictHostKeyChecking=no",
        True,
        7,
        8,
        "xterm-256color",
    )


def test_module_imports_without_gtk():
    """The property the extraction exists to buy."""
    assert not hasattr(hosts, "Vte")
    assert not hasattr(hosts, "Gtk")
    assert not hasattr(hosts, "conf")


def test_erase_binding_auto_matches_the_real_enum():
    """`hosts` holds the value as a plain int so it needs no gi import.

    Nothing would notice if VTE renumbered the enum, so assert it against the real one
    here -- the same discipline that catches a fake offering what the real class does
    not (#30, #41). This test uses real gi, not the conftest stub.
    """
    gi = pytest.importorskip("gi", reason="PyGObject not available")
    gi.require_version("Vte", "2.91")
    from gi.repository import Vte

    assert int(Vte.EraseBinding.AUTO) == hosts.ERASE_BINDING_AUTO


def test_host_clone_returns_independent_copy():
    host = make_sample_host()
    cloned = host.clone()

    assert cloned is not host
    assert cloned.group == host.group
    assert cloned.tunnel == host.tunnel
    cloned.tunnel.append("extra")
    assert host.tunnel != cloned.tunnel
    assert cloned.commands == "echo start\nrun-checks"
    assert host.tunnel_as_string() == "L8080:localhost:80,L8443:localhost:443"
    assert cloned.tunnel_as_string() == "L8080:localhost:80,L8443:localhost:443,extra"


def test_host_defaults_use_the_erase_binding_constant():
    host = hosts.Host()
    assert host.backspace_key == hosts.ERASE_BINDING_AUTO
    assert host.delete_key == hosts.ERASE_BINDING_AUTO


def test_hostutils_save_and_load_round_trip(monkeypatch):
    host = make_sample_host()
    config = configparser.RawConfigParser()
    section = "host:primary"
    config.add_section(section)

    monkeypatch.setattr(crypto, "encrypt", lambda pwd, text: f"{pwd}:{text}" if text else "")
    monkeypatch.setattr(
        crypto,
        "decrypt",
        lambda pwd, value, **_kw: value.split(":", 1)[1] if ":" in value else value,
    )

    hosts.HostUtils.save_host_to_ini(config, section, host, pwd="secret")

    assert config.get(section, "commands") == "echo start\\nrun-checks"
    assert config.get(section, "tunnel") == "L8080:localhost:80,L8443:localhost:443"

    loaded = hosts.HostUtils.load_host_from_ini(reread(config), section, pwd="secret")

    assert loaded.name == host.name
    assert loaded.description == host.description
    assert loaded.password == host.password
    assert loaded.private_key == host.private_key
    assert loaded.commands == host.commands
    assert loaded.tunnel == host.tunnel
    assert loaded.x11 is host.x11
    assert loaded.agent is host.agent
    assert loaded.compression is host.compression
    assert loaded.font_color == host.font_color
    assert loaded.back_color == host.back_color
    assert loaded.keep_alive == host.keep_alive
    assert loaded.backspace_key == host.backspace_key
    assert loaded.delete_key == host.delete_key


def test_round_trip_through_real_crypto():
    """The shim-free path: no patched encrypt, so the stored value is real ciphertext.

    tests/conftest.py once faked base64 and xor for the whole session and hid the legacy
    path failing outright (#141). Nothing is patched here.
    """
    host = make_sample_host()
    config = configparser.RawConfigParser()
    config.add_section("h")

    hosts.HostUtils.save_host_to_ini(config, "h", host, pwd="secret")
    stored = config.get("h", "pass")

    assert stored != host.password
    assert stored.startswith(crypto._KDF_PREFIX)
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "h", pwd="secret")
    assert loaded.password == "topsecret"
    assert loaded.x11 is True and loaded.compression is False


def test_load_honours_the_legacy_flag():
    """`legacy` replaces the `conf.VERSION` read that stayed in app.py."""
    config = configparser.RawConfigParser()
    config.add_section("h")
    for key in ("group", "name", "host", "user"):
        config.set(config.sections()[0], key, "x")
    config.set("h", "pass", "BhYcAhU=")  # XOR ciphertext for "value" under key "pw"

    assert hosts.HostUtils.load_host_from_ini(config, "h", "pw", legacy=True).password == "value"
    without = hosts.HostUtils.load_host_from_ini(config, "h", "pw")
    assert (without.password, without.unread_pass) == ("", "BhYcAhU=")


# -- commands and their enable flag are stored separately (#151) --------------


def test_clone_carries_the_commands_enable_flag():
    host = make_sample_host()
    host.commands_enabled = True

    assert host.clone().commands_enabled is True


def test_disabled_commands_survive_a_round_trip():
    """The bug in #151: unticking the box used to write the commands away as "".

    Storing the flag separately is what lets the text stay put, so assert both halves
    come back rather than just the flag.
    """
    host = make_sample_host()
    host.commands_enabled = False
    config = configparser.RawConfigParser()
    config.add_section("h")

    hosts.HostUtils.save_host_to_ini(config, "h", host, pwd="secret")
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "h", pwd="secret")

    assert loaded.commands == "echo start\nrun-checks"
    assert loaded.commands_enabled is False


def test_enabled_commands_round_trip():
    host = make_sample_host()
    host.commands_enabled = True
    config = configparser.RawConfigParser()
    config.add_section("h")

    hosts.HostUtils.save_host_to_ini(config, "h", host, pwd="secret")
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "h", pwd="secret")

    assert loaded.commands == "echo start\nrun-checks"
    assert loaded.commands_enabled is True


def test_pre_151_entries_keep_running_their_commands():
    """A gcm.conf written before the split has no `commands-enabled` key.

    Back then the text *was* the flag, so stored commands were being sent. Defaulting
    the flag to "there is text" is what keeps that true across the upgrade.
    """
    config = configparser.RawConfigParser()
    config.add_section("h")
    for key in ("group", "name", "host", "user", "pass"):
        config.set("h", key, "")
    config.set("h", "commands", "echo start\\nrun-checks")

    loaded = hosts.HostUtils.load_host_from_ini(config, "h", pwd="secret")

    assert "commands-enabled" not in config["h"]
    assert loaded.commands_enabled is True


def test_pre_151_entries_without_commands_are_not_enabled():
    config = configparser.RawConfigParser()
    config.add_section("h")
    for key in ("group", "name", "host", "user", "pass"):
        config.set("h", key, "")

    loaded = hosts.HostUtils.load_host_from_ini(config, "h", pwd="secret")

    assert loaded.commands == ""
    assert loaded.commands_enabled is False


def test_every_host_is_born_with_an_id():
    """No caller passes one, so the record has to mint it (ADR-0001)."""
    host = make_sample_host()

    assert host.id
    assert len(host.id) == hosts.HOST_ID_BYTES * 2
    assert all(c in "0123456789abcdef" for c in host.id)


def test_ids_are_not_derived_from_the_record():
    """Two hosts with identical fields are still two hosts."""
    first = make_sample_host()
    second = make_sample_host()

    assert first.id != second.id


def test_an_id_survives_the_ini_round_trip():
    host = make_sample_host()
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")

    assert config.get("host 1", "id") == host.id
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")
    assert loaded.id == host.id


def test_a_config_written_before_adr_0001_gets_ids_by_being_read():
    """The whole of the migration: no version bump, no separate pass."""
    host = make_sample_host()
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")
    stored = reread(config)
    stored.remove_option("host 1", "id")

    loaded = hosts.HostUtils.load_host_from_ini(stored, "host 1", pwd="secret")

    assert loaded.id
    assert loaded.id != host.id


def test_an_id_is_minted_even_when_parsing_fails_partway():
    """`Host.__init__` swallows parse errors, so later attributes never get assigned.

    `id` is set before that try for exactly this case -- nothing should have to test
    whether a record has one.
    """
    broken = hosts.Host("infra", "primary", "", "router.example.com", "netops", "", "", "22", None)

    assert broken.id
    assert not hasattr(broken, "type")


def test_clone_takes_a_fresh_id():
    """A clone is a second host, not the same host twice."""
    host = make_sample_host()

    cloned = host.clone()

    assert cloned.id
    assert cloned.id != host.id


def test_ensure_unique_ids_reassigns_the_later_duplicate():
    first, second = make_sample_host(), make_sample_host()
    second.id = first.id

    reassigned = hosts.HostUtils.ensure_unique_ids([first, second])

    assert reassigned == [second]
    assert second.id != first.id


def test_ensure_unique_ids_leaves_distinct_ids_alone():
    first, second = make_sample_host(), make_sample_host()
    before = (first.id, second.id)

    assert hosts.HostUtils.ensure_unique_ids([first, second]) == []
    assert (first.id, second.id) == before


def test_ensure_unique_ids_fills_in_a_cleared_id():
    host = make_sample_host()
    host.id = ""

    assert hosts.HostUtils.ensure_unique_ids([host]) == [host]
    assert host.id


def test_ensure_unique_ids_is_stable_when_run_again():
    """Running it twice must not keep churning ids, or nothing can rely on one."""
    first, second = make_sample_host(), make_sample_host()
    second.id = first.id
    hosts.HostUtils.ensure_unique_ids([first, second])
    settled = (first.id, second.id)

    assert hosts.HostUtils.ensure_unique_ids([first, second]) == []
    assert (first.id, second.id) == settled


def test_ensure_unique_ids_separates_a_three_way_collision():
    one, two, three = make_sample_host(), make_sample_host(), make_sample_host()
    two.id = three.id = one.id

    hosts.HostUtils.ensure_unique_ids([one, two, three])

    assert len({one.id, two.id, three.id}) == 3


def test_copy_name_names_a_copy_after_its_original():
    assert hosts.copy_name("router", {"router"}) == "router (copy)"


def test_copy_name_adds_copy_again_while_the_folder_has_the_name():
    taken = {"router", "router (copy)", "router (copy) (copy)"}

    assert hosts.copy_name("router", taken) == "router (copy) (copy) (copy)"


def test_copy_name_reads_every_name_in_the_folder_whatever_their_order():
    """Deleting the first copy and copying again leaves the folder's names in this order.
    Compared once each, in order, they gave a copy `router (copy) (copy)`, which the
    folder had (#351)."""
    taken = ["router", "router (copy) (copy)", "router (copy)"]

    assert hosts.copy_name("router", taken) == "router (copy) (copy) (copy)"


def host_named(group, name):
    host = make_sample_host()
    host.group, host.name = group, name
    return host


def test_ensure_unique_names_renames_the_later_host_of_a_name_in_a_folder():
    first, second = host_named("infra", "ansible"), host_named("infra", "ansible")

    renamed = hosts.HostUtils.ensure_unique_names([first, second])

    assert (first.name, second.name) == ("ansible", "ansible (2)")
    assert renamed == [(second, "ansible")]


def test_ensure_unique_names_numbers_each_later_repeat():
    """Given a generator, as ensure_unique_ids is: it reads the hosts twice."""
    three = [host_named("infra", "ansible") for _ in range(3)]

    hosts.HostUtils.ensure_unique_names(host for host in three)

    assert [host.name for host in three] == ["ansible", "ansible (2)", "ansible (3)"]


def test_ensure_unique_names_skips_a_number_the_folder_has():
    """`ansible (2)` belongs to a host given after the repeat, so the repeat takes `(3)`."""
    given = [
        host_named("infra", "ansible"),
        host_named("infra", "ansible"),
        host_named("infra", "ansible (2)"),
    ]

    renamed = hosts.HostUtils.ensure_unique_names(given)

    assert [host.name for host in given] == ["ansible", "ansible (3)", "ansible (2)"]
    assert renamed == [(given[1], "ansible")]


def test_ensure_unique_names_leaves_one_name_in_two_folders_alone():
    given = [host_named("infrafoundry", "ansible"), host_named("pyproject-template", "ansible")]

    assert hosts.HostUtils.ensure_unique_names(given) == []
    assert [host.name for host in given] == ["ansible", "ansible"]


def test_ensure_unique_names_keeps_the_name_of_the_first_given():
    first, second = host_named("infra", "ansible"), host_named("infra", "ansible")

    hosts.HostUtils.ensure_unique_names([second, first])

    assert (second.name, first.name) == ("ansible", "ansible (2)")


def test_ensure_unique_names_is_stable_when_run_again():
    given = [host_named("infra", "ansible"), host_named("infra", "ansible")]
    hosts.HostUtils.ensure_unique_names(given)

    assert hosts.HostUtils.ensure_unique_names(given) == []
    assert [host.name for host in given] == ["ansible", "ansible (2)"]


def test_a_folder_survives_the_ini_round_trip():
    host = make_sample_host()
    host.folder = "ab12cd34"
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")

    assert config.get("host 1", "folder") == "ab12cd34"
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")
    assert loaded.folder == "ab12cd34"


def test_a_record_written_before_adr_0002_has_no_folder_yet():
    """Empty, so FolderTree.bind resolves the group string instead."""
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", make_sample_host(), pwd="secret")
    stored = reread(config)
    stored.remove_option("host 1", "folder")

    assert hosts.HostUtils.load_host_from_ini(stored, "host 1", pwd="secret").folder == ""


def test_clone_is_filed_beside_the_original():
    host = make_sample_host()
    host.folder = "ab12cd34"

    cloned = host.clone()

    assert cloned.folder == "ab12cd34"
    assert cloned.id != host.id


def test_a_folder_attribute_exists_even_when_parsing_fails_partway():
    broken = hosts.Host("infra", "primary", "", "router.example.com", "netops", "", "", "22", None)

    assert broken.folder == ""


@pytest.mark.parametrize(("position", "written"), [(2, "2"), (0, "0"), (None, None)])
def test_a_position_survives_the_ini_round_trip_and_is_written_only_when_set(position, written):
    """Only a host in a folder someone arranged has one; the rest sort by name."""
    host = make_sample_host()
    host.position = position
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")

    assert config.get("host 1", "position", fallback=None) == written
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")
    assert loaded.position == position


def test_an_unreadable_position_loads_as_none():
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", make_sample_host(), pwd="secret")
    stored = reread(config)
    stored.set("host 1", "position", "second")

    assert hosts.HostUtils.load_host_from_ini(stored, "host 1", pwd="secret").position is None


def test_clone_does_not_take_the_originals_place():
    host = make_sample_host()
    host.position = 4

    assert host.clone().position is None


def test_a_position_attribute_exists_even_when_parsing_fails_partway():
    broken = hosts.Host("infra", "primary", "", "router.example.com", "netops", "", "", "22", None)

    assert broken.position is None


# -- settings of a connection type's own (#228) ------------------------------


def test_type_settings_survive_the_ini_round_trip_as_options_of_the_host():
    """Each under its type's prefix, beside the host's other options. A type this GCM
    does not know keeps its settings too, so a config a newer GCM wrote survives being
    read and saved again here."""
    host = make_sample_host()
    host.type_settings = {"rdp.domain": "CORP", "rdp.gateway": "", "unknown.view-only": "True"}
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")

    assert config.get("host 1", "rdp.domain") == "CORP"
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")
    assert loaded.type_settings == {
        "rdp.domain": "CORP",
        "rdp.gateway": "",
        "unknown.view-only": "True",
    }


def test_no_other_option_of_a_host_is_read_as_a_type_setting():
    """A type's setting is told from the host's own options by the dot in its name, so a
    host without any must read back without any."""
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", make_sample_host(), pwd="secret")

    assert not [option for option in config.options("host 1") if hosts.is_type_setting(option)]
    assert (
        hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret").type_settings
        == {}
    )


def test_clone_carries_type_settings_in_a_mapping_of_its_own():
    host = make_sample_host()
    host.type_settings = {"rdp.domain": "CORP"}

    cloned = host.clone()
    cloned.type_settings["rdp.domain"] = "OTHER"

    assert host.type_settings == {"rdp.domain": "CORP"}
    assert host.clone().type_settings == {"rdp.domain": "CORP"}


def test_type_settings_exist_even_when_parsing_fails_partway():
    broken = hosts.Host("infra", "primary", "", "router.example.com", "netops", "", "", "22", None)

    assert broken.type_settings == {}


# -- commands run on this computer (#238) ------------------------------------

# A shell command holds what configparser's escaping and the commands field's `\n` scheme
# could each mangle: a percent sign, a backslash, quotes and braces.
BEFORE = "nmcli con up 'office vpn' && printf '%s\\n' {name} >> ~/.log-%Y"
AFTER = "nmcli con down \"office vpn\"; awk '{print $1}' /tmp/x"


def test_the_local_commands_survive_the_ini_round_trip():
    host = make_sample_host()
    host.before_command = BEFORE
    host.after_command = AFTER
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")

    assert loaded.before_command == BEFORE
    assert loaded.after_command == AFTER


def test_a_host_without_local_commands_writes_no_options_for_them():
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", make_sample_host(), pwd="secret")

    assert not config.has_option("host 1", "before-command")
    assert not config.has_option("host 1", "after-command")
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")
    assert (loaded.before_command, loaded.after_command) == ("", "")


def test_clone_carries_the_local_commands():
    host = make_sample_host()
    host.before_command = BEFORE
    host.after_command = AFTER

    copy = host.clone()

    assert (copy.before_command, copy.after_command) == (BEFORE, AFTER)


def test_the_local_commands_are_not_a_types_settings():
    """Every connection type has them, so they are not saved as `<type>.<key>`."""
    host = make_sample_host()
    host.before_command = BEFORE
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")

    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")

    assert loaded.type_settings == {}


# -- a host's own tab name (#349) ---------------------------------------------

# Placeholders, which are kept as written until a tab is named, and a percent sign.
TAB_NAME = "tpl {name} · {folder} 100%"


def test_a_tab_name_survives_the_ini_round_trip_as_tab_name():
    """`tab-name` is what the guide and the measured older GCM name."""
    host = make_sample_host()
    host.tab_name = TAB_NAME
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")
    stored = reread(config)
    loaded = hosts.HostUtils.load_host_from_ini(stored, "host 1", pwd="secret")

    assert stored.get("host 1", "tab-name") == TAB_NAME
    assert loaded.tab_name == TAB_NAME


def test_a_host_without_a_tab_name_writes_no_option_for_it():
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", make_sample_host(), pwd="secret")

    assert not config.has_option("host 1", "tab-name")
    assert hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret").tab_name == ""


def test_clone_carries_the_tab_name():
    """Duplicate Host's copy is named by it too."""
    host = make_sample_host()
    host.tab_name = TAB_NAME

    assert host.clone().tab_name == TAB_NAME


def test_the_tab_name_is_not_a_types_setting():
    """Every type with a tab has it, so it is no `<type>.<key>`."""
    host = make_sample_host()
    host.tab_name = TAB_NAME
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")

    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")

    assert loaded.type_settings == {}


# -- a host's own tab colour (#350) ------------------------------------------

# In upper case, as a hand edit may write it: a colour is kept as written.
TAB_COLOR = "#E01B24"


def test_a_tab_colour_survives_the_ini_round_trip_as_tab_color():
    """`tab-color` is what the guide and the measured older GCM name."""
    host = make_sample_host()
    host.tab_color = TAB_COLOR
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")
    stored = reread(config)
    loaded = hosts.HostUtils.load_host_from_ini(stored, "host 1", pwd="secret")

    assert stored.get("host 1", "tab-color") == TAB_COLOR
    assert loaded.tab_color == TAB_COLOR


def test_a_tab_colour_that_cannot_be_read_is_kept_as_written():
    """It colours no tab, but a save does not lose what a hand edit wrote."""
    host = make_sample_host()
    host.tab_color = "crimson"
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")

    assert hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret").tab_color == (
        "crimson"
    )


def test_a_host_without_a_tab_colour_writes_no_option_for_it():
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", make_sample_host(), pwd="secret")

    assert not config.has_option("host 1", "tab-color")
    assert (
        hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret").tab_color == ""
    )


def test_clone_carries_the_tab_colour():
    """Duplicate Host's copy is marked with it too."""
    host = make_sample_host()
    host.tab_color = TAB_COLOR

    assert host.clone().tab_color == TAB_COLOR


def test_the_tab_colour_is_not_a_types_setting():
    """Every type with a tab has it, so it is no `<type>.<key>`."""
    host = make_sample_host()
    host.tab_color = TAB_COLOR
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")

    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")

    assert loaded.type_settings == {}


# -- a host's commands come back as they were written (#243) ------------------

# A backslash and an n, which `commands` reads back as a new line.
EXACT = "printf 'a\\nb\\n'\nsudo -i"


def saved(commands):
    host = make_sample_host()
    host.commands = commands
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")
    return reread(config)


def load(config):
    return hosts.HostUtils.load_host_from_ini(config, "host 1", pwd="secret")


@pytest.mark.parametrize(
    "commands",
    [
        EXACT,
        # configparser strips a value's ends. The host dialog strips the text too, so
        # this is for text that reached the host another way.
        "\tuptime ",
    ],
)
def test_commands_come_back_from_the_file_as_they_were_written(commands):
    assert load(saved(commands)).commands == commands


@pytest.mark.parametrize(
    ("commands", "stored"),
    [
        (EXACT, "printf 'a\\nb\\n'\\nsudo -i"),
        # A carriage return ends a line when commands are sent, as a new line does, and
        # one before a new line ends the same line. An older GCM sends what a newer one does.
        ("uptime\rwho", "uptime\\nwho"),
        ("uptime\r\nwho", "uptime\\nwho"),
    ],
)
def test_an_older_gcm_still_finds_its_commands_where_it_always_has(commands, stored):
    """`commands` keeps the form an older GCM reads, the only one it knows."""
    assert saved(commands).get("host 1", "commands") == stored


def test_the_exact_form_is_not_taken_for_a_setting_of_the_hosts_type():
    """An option with a dot in its name would be one (#228), and carried as that by an
    older GCM, after it had rewritten `commands`."""
    assert load(saved(EXACT)).type_settings == {}


def test_commands_the_old_form_keeps_are_written_only_there():
    """Most commands, which gain nothing from being written twice."""
    config = saved("echo start\nrun-checks")

    assert not config.has_option("host 1", "commands-json")
    assert load(config).commands == "echo start\nrun-checks"


def test_commands_edited_by_hand_outrank_the_exact_form():
    """Edited in gcm.conf, `commands` no longer says what the exact form does."""
    config = saved(EXACT)
    config.set("host 1", "commands", "uptime\\nwho")

    assert load(config).commands == "uptime\nwho"


@pytest.mark.parametrize("exact", ['"uptime', "42", '["uptime"]'])
def test_an_exact_form_that_is_not_a_json_string_is_passed_over(exact):
    config = saved("uptime")
    config.set("host 1", "commands-json", exact)

    assert load(config).commands == "uptime"


@pytest.mark.parametrize(
    ("stored", "sent"),
    [("printf 'a\\nb'", "printf 'a\nb'"), ("uptime\x00who", "uptime\nwho")],
)
def test_commands_written_before_243_are_read_as_gcm_has_been_sending_them(stored, sent):
    """With only `commands`, nothing says whether a `\\n` in it was a new line, so it is
    read as one, as GCM has always read it. NULs parted the lines before that."""
    config = saved("")
    config.set("host 1", "commands", stored)

    assert load(config).commands == sent


@pytest.mark.parametrize(
    "commands",
    ["uptime\rwho", "uptime\r who", "uptime\rname = evil", "uptime\r\nwho", "\ruptime", "uptime\r"],
)
def test_a_carriage_return_in_commands_leaves_the_file_as_it_was(tmp_path, commands):
    """The file is read with universal newlines, so one written as it is ended its line:
    measured, `uptime\\rwho` left gcm.conf unreadable, and `uptime\\rname = evil` set the
    host's name. In a file, not through `reread`, which reads no line end there."""
    config = saved(commands)
    path = tmp_path / "gcm.conf"
    with path.open("w") as handle:
        config.write(handle)

    loaded = load(configfile.load(path).config)

    assert b"\r" not in path.read_bytes()
    assert (loaded.name, loaded.commands) == (make_sample_host().name, commands)


# -- every attribute, as written, read, defaulted and copied (#337) ------------


def make_host_unlike_the_defaults():
    """A host none of whose attributes holds what a missing one reads as.

    An option written under another name, or never read, then comes back as its default
    and shows, where make_sample_host's ssh type and unticked compression would not.
    """
    host = hosts.Host(
        "infra/core",
        "primary",
        "core router",
        "router.example.com",
        "netops",
        "topsecret",
        "/home/netops/.ssh/id_rsa",
        "2200",
        "L8080:localhost:80,L8443:localhost:443",
        "telnet",
        "echo start\nrun-checks",
        "30",
        "#111111",
        "#222222",
        True,
        True,
        True,
        "5",
        "-oStrictHostKeyChecking=no",
        True,
        7,
        8,
        "xterm-256color",
        True,
        "",
        "ab12cd34",
        3,
    )
    host.type_settings = {"telnet.mode": "line"}
    # An option no GCM knows has no dot in its name, a `%` and braces in its text (#635).
    host.unknown_options = {"future-flag": "100% {on}"}
    host.before_command = BEFORE
    host.after_command = AFTER
    host.tab_name = TAB_NAME
    host.prefix_keys = "CTRL+A,CTRL+SHIFT+B"
    host.tab_color = TAB_COLOR
    return host


def attributes(host):
    """Everything a host holds, bar `i`, the count of arguments it was made with."""
    return {name: value for name, value in vars(host).items() if name != "i"}


def section_with_only_what_every_host_has():
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    for option in ("group", "name", "host", "user", "pass"):
        config.set("host 1", option, "")
    return config


def test_every_attribute_of_a_host_survives_the_ini_round_trip():
    host = make_host_unlike_the_defaults()
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")

    assert attributes(loaded) == attributes(host)


def test_each_option_missing_from_a_host_reads_as_its_default():
    """A record an older GCM or a hand edit left short of options."""
    loaded = hosts.HostUtils.load_host_from_ini(
        section_with_only_what_every_host_has(), "host 1", pwd="secret"
    )

    assert attributes(loaded) == {
        "group": "",
        "name": "",
        "description": "",
        "host": "",
        "user": "",
        "password": "",
        "private_key": "",
        "port": "22",
        "tunnel": [""],
        "type": "ssh",
        "commands": "",
        "keep_alive": "",
        "font_color": "",
        "back_color": "",
        "x11": False,
        "agent": False,
        "compression": False,
        "compressionLevel": "",
        "extra_params": "",
        "log": False,
        "backspace_key": hosts.ERASE_BINDING_AUTO,
        "delete_key": hosts.ERASE_BINDING_AUTO,
        "term": "",
        "commands_enabled": False,
        "id": loaded.id,
        "folder": "",
        "position": None,
        "type_settings": {},
        "unknown_options": {},
        "before_command": "",
        "after_command": "",
        "tab_name": "",
        "prefix_keys": "",
        "tab_color": "",
        "unread_pass": "",
    }


def test_hosts_read_without_an_id_are_each_minted_one_of_their_own():
    config = section_with_only_what_every_host_has()

    first = hosts.HostUtils.load_host_from_ini(config, "host 1", pwd="secret")
    second = hosts.HostUtils.load_host_from_ini(config, "host 1", pwd="secret")

    assert first.id != second.id


def test_a_host_made_from_a_name_alone_takes_each_default():
    """As addTab makes one for a local console, from the name `local`."""
    host = hosts.Host("", "local")

    defaults = {
        "port": 22,
        "tunnel": [""],
        "type": "ssh",
        "keep_alive": 0,
        "font_color": "",
        "back_color": "",
        "x11": False,
        "agent": False,
        "compression": False,
        "compressionLevel": "",
        "extra_params": "",
        "log": False,
        "backspace_key": hosts.ERASE_BINDING_AUTO,
        "delete_key": hosts.ERASE_BINDING_AUTO,
        "term": "",
        "commands_enabled": False,
        "folder": "",
        "position": None,
        "type_settings": {},
        "unknown_options": {},
        "before_command": "",
        "after_command": "",
        "tab_name": "",
        "prefix_keys": "",
        "tab_color": "",
        "unread_pass": "",
    }
    assert {name: attributes(host)[name] for name in defaults} == defaults


def test_hosts_whose_parsing_fails_partway_are_minted_ids_of_their_own():
    first, second = (
        hosts.Host("infra", "primary", "", "router.example.com", "netops", "", "", "22", None)
        for _ in range(2)
    )

    assert first.id != second.id


def test_a_hosts_tunnels_are_one_forwarding_each():
    assert make_sample_host().tunnel == ["L8080:localhost:80", "L8443:localhost:443"]


def test_a_clone_holds_every_attribute_of_the_original_but_its_id_and_place():
    host = make_host_unlike_the_defaults()

    copy = host.clone()

    assert attributes(copy) == attributes(host) | {"id": copy.id, "position": None}


def test_two_clones_of_a_host_are_two_hosts():
    host = make_sample_host()

    assert host.clone().id != host.clone().id


def test_a_hosts_options_stay_in_its_own_section():
    """Not in [DEFAULT], which every section inherits: another host would read them."""
    full = make_host_unlike_the_defaults()
    full.commands = EXACT
    config = configparser.RawConfigParser()
    for section, host in (("host 1", full), ("host 2", make_sample_host())):
        config.add_section(section)
        hosts.HostUtils.save_host_to_ini(config, section, host, pwd="secret")

    stored = reread(config)
    loaded = hosts.HostUtils.load_host_from_ini(stored, "host 2", pwd="secret")

    assert stored.defaults() == {}
    assert (
        loaded.type_settings,
        loaded.unknown_options,
        loaded.before_command,
        loaded.after_command,
    ) == ({}, {}, "", "")


def test_ensure_unique_ids_mints_again_when_the_new_id_is_taken_too(monkeypatch):
    first, second = make_sample_host(), make_sample_host()
    second.id = first.id
    minted = iter([first.id, "0badc0de"])
    monkeypatch.setattr(hosts, "new_host_id", lambda: next(minted))

    hosts.HostUtils.ensure_unique_ids([first, second])

    assert second.id == "0badc0de"


# -- a host's own prefix keys (#452) ------------------------------------------


def test_a_host_has_no_prefix_keys_by_default():
    assert make_sample_host().prefix_keys == ""


def test_prefix_keys_survive_the_ini_round_trip_as_prefix_keys():
    host = make_sample_host()
    host.prefix_keys = "CTRL+A,CTRL+SHIFT+B"
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")
    stored = reread(config)
    loaded = hosts.HostUtils.load_host_from_ini(stored, "host 1", pwd="secret")

    assert stored.get("host 1", "prefix-keys") == "CTRL+A,CTRL+SHIFT+B"
    assert loaded.prefix_keys == "CTRL+A,CTRL+SHIFT+B"


def test_a_host_without_prefix_keys_writes_no_option_for_them():
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", make_sample_host(), pwd="secret")

    assert not config.has_option("host 1", "prefix-keys")
    assert (
        hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret").prefix_keys == ""
    )


def test_clone_carries_the_prefix_keys():
    host = make_sample_host()
    host.prefix_keys = "CTRL+A"

    assert host.clone().prefix_keys == "CTRL+A"


def test_prefix_keys_are_not_a_types_setting():
    host = make_sample_host()
    host.prefix_keys = "CTRL+A"
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")

    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")

    assert loaded.type_settings == {}


# -- a word where a whole number belongs (#522) ---------------------------------------------


def _cp(**options: str) -> configparser.RawConfigParser:
    cp = configparser.RawConfigParser()
    cp.add_section("host 1")
    for key, value in options.items():
        cp.set("host 1", key.replace("_", "-"), value)
    return cp


def test_whole_number_reads_the_number_and_defaults_when_absent() -> None:
    assert hosts.whole_number(_cp(backspace_key="3"), "host 1", "backspace-key", 7) == 3
    assert hosts.whole_number(_cp(), "host 1", "backspace-key", 7) == 7


@pytest.mark.parametrize("option", ["backspace-key", "delete-key"])
def test_a_word_for_an_erase_key_raises_without_the_value(option: str) -> None:
    cp = _cp(**{option.replace("-", "_"): "hunter2"})
    with pytest.raises(hosts.NotAWholeNumber) as caught:
        hosts.whole_number(cp, "host 1", option, 7)

    error = caught.value
    assert isinstance(error, ValueError)
    assert error.option == option
    assert "hunter2" not in str(error)
    assert error.__cause__ is None
    assert error.__suppress_context__


# -- a stored password that could not be read (#598) ----------------------------


def host_with_a_pass_of_another_key() -> tuple[hosts.Host, str]:
    """The host as loaded with the wrong passphrase, and the text gcm.conf has for it."""
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", make_sample_host(), pwd="another")
    host = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")
    return host, config.get("host 1", "pass")


def pass_written(host: hosts.Host, **options: bool) -> str:
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret", **options)
    written: str = reread(config).get("host 1", "pass")
    return written


def test_a_password_that_could_not_be_read_is_written_as_the_file_had_it() -> None:
    host, stored = host_with_a_pass_of_another_key()

    assert (host.password, host.unread_pass) == ("", stored)
    assert pass_written(host) == stored


def test_a_password_typed_replaces_the_one_that_could_not_be_read() -> None:
    host, _stored = host_with_a_pass_of_another_key()
    host.password = "typed"

    assert crypto.decrypt("secret", pass_written(host)) == "typed"


def test_a_host_without_a_password_is_written_with_an_empty_one_encrypted() -> None:
    """As GCM has always written it, so that the file does not show which hosts have none."""
    host = make_sample_host()
    host.password = ""

    written = pass_written(host)

    assert written.startswith(crypto._KDF_PREFIX)
    assert crypto.decrypt("secret", written) == ""


def test_a_clone_keeps_a_password_that_could_not_be_read() -> None:
    """Nothing in the text binds it to one host, so the key put back restores both."""
    host, stored = host_with_a_pass_of_another_key()

    assert host.clone().unread_pass == stored


def test_an_export_gets_no_password_where_one_could_not_be_read() -> None:
    """Not the text, which is not encrypted with the export's password, nor an empty one
    encrypted, which reads as a host that has none. `keep_unread` False is what an export asks of
    `store.server_records`, and no export calls `save_host_to_ini` now: this holds the half of it
    that is `kept_pass`'s, and tests/test_store_export.py the export's own."""
    host, _stored = host_with_a_pass_of_another_key()

    assert pass_written(host, keep_unread=False) == ""
    host.password = "typed"
    assert crypto.decrypt("secret", pass_written(host, keep_unread=False)) == "typed"


# -- a host read out of an export (#601) ---------------------------------------


def exported_host(stored: str, *, legacy: bool) -> hosts.Host:
    """The host an export of the password `export-pw` holds `stored` for, as an import reads it."""
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    for option, value in (
        ("group", "ops"),
        ("name", "web"),
        ("host", "web.example.com"),
        ("user", "root"),
        ("pass", stored),
    ):
        config.set("host 1", option, value)
    return hosts.HostUtils.load_host_from_export(config, "host 1", "export-pw", legacy=legacy)


def test_an_xor_export_has_its_passwords_read_as_xor() -> None:
    host = exported_host(crypto.encrypt_old("export-pw", "s3cret"), legacy=True)

    assert (host.name, host.password, host.unread_pass) == ("web", "s3cret", "")


def test_an_export_that_is_not_xor_has_its_passwords_read_as_aes() -> None:
    host = exported_host(crypto.encrypt("export-pw", "s3cret"), legacy=False)

    assert (host.password, host.unread_pass) == ("s3cret", "")


def test_an_xor_text_in_an_export_that_is_not_xor_is_kept_and_named() -> None:
    stored = crypto.encrypt_old("export-pw", "s3cret")

    host = exported_host(stored, legacy=False)

    assert (host.password, host.unread_pass) == ("", stored)


def test_a_text_of_the_newest_format_in_an_xor_export_is_read_by_its_prefix() -> None:
    """A file joined by hand from two exports with one password. `load_host_from_ini` takes
    its `legacy` as it is, and then refuses the text."""
    stored = crypto.encrypt("export-pw", "s3cret")

    host = exported_host(stored, legacy=True)

    assert (host.password, host.unread_pass) == ("s3cret", "")
    config = configparser.RawConfigParser()
    config.add_section("host 1")
    for option in ("group", "name", "host", "user"):
        config.set("host 1", option, "x")
    config.set("host 1", "pass", stored)
    refused = hosts.HostUtils.load_host_from_ini(config, "host 1", "export-pw", legacy=True)
    assert (refused.password, refused.unread_pass) == ("", stored)


def test_a_text_of_the_newest_format_under_another_password_is_kept_and_named() -> None:
    stored = crypto.encrypt("another", "s3cret")

    host = exported_host(stored, legacy=True)

    assert (host.password, host.unread_pass) == ("", stored)


# -- options of a host's section that this GCM does not know (#635) -------------------


class Asked(configparser.RawConfigParser):
    """A parser that notes each option it is asked for by name."""

    def __init__(self) -> None:
        super().__init__()
        self.names: set[str] = set()

    def get(self, *args: Any, **kwargs: Any) -> Any:
        # (section, option), whichever of the parser's own ways of reading one asked.
        self.names.add(args[1])
        return super().get(*args, **kwargs)


def written_text(config: configparser.RawConfigParser) -> str:
    buf = io.StringIO()
    config.write(buf)
    return buf.getvalue()


def test_host_options_are_what_a_save_writes_and_a_load_reads() -> None:
    """HOST_OPTIONS tells a host's own option from one nothing here knows. A name missing
    from it is kept as an unknown one beside the host's own, and the next save writes the old
    text over what an edit set. A name nothing reads or writes there is dead weight."""
    host = make_host_unlike_the_defaults()
    # The exact form of the commands is written only where they would not come back as they are.
    host.commands = EXACT
    host.unknown_options = {}
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")
    written = {option for option in config.options("host 1") if not hosts.is_type_setting(option)}
    asked = Asked()
    asked.read_string(written_text(config))
    hosts.HostUtils.load_host_from_ini(asked, "host 1", pwd="secret")

    assert written == hosts.HOST_OPTIONS
    assert asked.names == hosts.HOST_OPTIONS


def test_an_option_this_gcm_does_not_know_is_kept_as_the_file_has_it() -> None:
    """One a newer GCM wrote. With a dot in its name it is a type's setting, kept since #228."""
    config = section_with_only_what_every_host_has()
    config.set("host 1", "future-flag", "100% {on}")
    config.set("host 1", "ssh.future-setting", "1")

    loaded = hosts.HostUtils.load_host_from_ini(config, "host 1", pwd="secret")
    written = configparser.RawConfigParser()
    written.add_section("host 1")
    hosts.HostUtils.save_host_to_ini(written, "host 1", loaded, pwd="secret")

    assert loaded.unknown_options == {"future-flag": "100% {on}"}
    assert loaded.type_settings == {"ssh.future-setting": "1"}
    assert reread(written).get("host 1", "future-flag") == "100% {on}"
    assert reread(written).get("host 1", "ssh.future-setting") == "1"


def test_an_inherited_option_is_not_taken_in_and_an_overridden_one_is() -> None:
    """[DEFAULT] gives every section its options. A save would write each into the host's
    own, as if it had set it, and a host's own section can set one to something else."""
    config = section_with_only_what_every_host_has()
    config.set(configparser.DEFAULTSECT, "future-flag", "yes")
    config.set(configparser.DEFAULTSECT, "future-mode", "fast")
    config.set("host 1", "future-mode", "slow")
    config.set("host 1", "future-own", "1")

    loaded = hosts.HostUtils.load_host_from_ini(config, "host 1", pwd="secret")

    assert loaded.unknown_options == {"future-mode": "slow", "future-own": "1"}


def test_clone_carries_unknown_options_in_a_mapping_of_its_own() -> None:
    host = make_sample_host()
    host.unknown_options = {"future-flag": "yes"}

    cloned = host.clone()
    cloned.unknown_options["future-flag"] = "no"

    assert host.unknown_options == {"future-flag": "yes"}
    assert host.clone().unknown_options == {"future-flag": "yes"}


def test_unknown_options_exist_even_when_parsing_fails_partway() -> None:
    broken = hosts.Host("infra", "primary", "", "router.example.com", "netops", "", "", "22", None)

    assert broken.unknown_options == {}


# -- a password keeps the spaces at its ends (#634) -----------------------------------


@pytest.mark.parametrize("password", [" s3cret ", "   ", "\ts3cret", "  a  b  ", " \u00a0 "])
def test_a_password_keeps_its_spaces_through_the_ini_round_trip(password: str) -> None:
    """Neither configparser, which strips a value's ends, nor the cipher's padding takes a
    space off a password: that was the host dialog's alone. Real crypto, as it is saved."""
    host = make_sample_host()
    host.password = password
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="secret")
    loaded = hosts.HostUtils.load_host_from_ini(reread(config), "host 1", pwd="secret")

    assert (loaded.password, loaded.unread_pass) == (password, "")


@pytest.mark.parametrize("password", [" s3cret ", "   "])
def test_a_password_keeps_its_spaces_through_an_export_and_an_import(password: str) -> None:
    """`save_host_to_ini` under the export's own password, which is how an export wrote each
    host before #629, and an import reads each host by `load_host_from_export` (#601). An export
    is made by `store.export_config` now, and tests/test_store_export.py holds the same two
    passwords through it."""
    host = make_sample_host()
    host.password = password
    config = configparser.RawConfigParser()
    config.add_section("host 1")

    hosts.HostUtils.save_host_to_ini(config, "host 1", host, pwd="export-pw", keep_unread=False)
    imported = hosts.HostUtils.load_host_from_export(
        reread(config), "host 1", "export-pw", legacy=False
    )

    assert (imported.password, imported.unread_pass) == (password, "")


# -- a gcm.conf of GCM 1.2.1 (#650) ------------------------------------------------------------

# The key file GCM 1.2.1 wrote beside tests/fixtures/configs/gcm-1.2.1.conf, which holds the five
# hosts of tests/helpers/write_old_export.py under the login name `tester`: both were written by
# tests/helpers/write_old_config.py, the key at random, and made up. A gcm.conf of 1.2.1 has
# `version = 1`, so GCM reads its hosts with `legacy=False`. Held here, and not in
# tests/test_encryption.py, which imports from tests/test_export_import.py, which imports this.
KEY_OF_1_2_1 = "1d8508e6cc7e30bc343178fc3ee"
CONFIG_OF_1_2_1 = Path(__file__).parent / "fixtures" / "configs" / "gcm-1.2.1.conf"
PASSWORDS_OF_1_2_1 = {
    "web": "s3cret",
    "db": "p" * 40,
    "block": "0123456789abcdef",
    "nas": "contraseña",
    "none": "",
}


def test_a_gcm_1_2_1_config_has_its_passwords_and_is_saved_in_the_newest_format() -> None:
    """Its AES took each block's bytes by rows, which `pyaes` read none of: each host came back
    with no password and its text kept in `unread_pass` (#598). Now each has its password, none
    is kept, and a save writes it as GCM does now."""
    config = configfile.load(CONFIG_OF_1_2_1).config
    passphrase = "tester" + KEY_OF_1_2_1

    read = {
        config.get(section, "name"): hosts.HostUtils.load_host_from_ini(
            config, section, passphrase, legacy=False
        )
        for section in config.sections()
        if section.startswith("host ")
    }

    assert {name: (host.password, host.unread_pass) for name, host in read.items()} == {
        name: (password, "") for name, password in PASSWORDS_OF_1_2_1.items()
    }
    written = configparser.RawConfigParser()
    for number, host in enumerate(read.values(), 1):
        written.add_section(f"host {number}")
        hosts.HostUtils.save_host_to_ini(written, f"host {number}", host, pwd=passphrase)
    stored = {written.get(each, "name"): written.get(each, "pass") for each in written.sections()}
    assert {name for name, text in stored.items() if not crypto.is_marked(text)} == set()
    assert {name: crypto.decrypt(passphrase, text) for name, text in stored.items()} == (
        PASSWORDS_OF_1_2_1
    )


# -- the host the dialog's values make (#630) -----------------------------------------------

MESSAGE_FOR_A_BLANK = "Fields group, name and host are required"

# What the dialog gives `host_from_dialog` for a new SSH host, every text typed with spaces at its
# ends and two port forwards. A type's page is added by `typed`.
TYPED = hosts.DialogValues(
    group=" infra/core ",
    name=" primary ",
    description=" core router ",
    host=" router.example.com ",
    type="ssh",
    type_values={},
    user=" netops ",
    password=" topsecret ",
    keep_unread_pass=False,
    private_key=" /home/netops/.ssh/id_rsa ",
    port=" 2200 ",
    tunnels=("L8080:localhost:80", "L8443:localhost:443"),
    commands=" echo start\nrun-checks \n",
    commands_enabled=True,
    keep_alive=" 30 ",
    font_color="#111111",
    back_color="#222222",
    x11=True,
    agent=True,
    compression=True,
    compression_level=" 5 ",
    extra_params=" -oStrictHostKeyChecking=no ",
    log=True,
    backspace_key=7,
    delete_key=8,
    term=" xterm-256color ",
    before_command=f" {BEFORE} ",
    after_command=f" {AFTER} ",
    tab_name=f" {TAB_NAME} ",
    tab_color=TAB_COLOR,
    prefix_keys=" ctrl+a , CTRL+SHIFT+B,ctrl+a",
)
# What the host dialog's OK is given: the programs of an install with FreeRDP, whatever this one has.
PROGRAMS = connections.Programs("ssh.expect", "alice")
RDP_PAGE: dict[str, str | bool] = {
    setting.key: setting.default for setting in connections.RDP.settings
}

# What OK does with a host of each type, by the type's id: whether it asks for an address, keeps
# the port forwards, and keeps what a host with a tab has. A new type is added here.
BY_TYPE = {
    "ssh": (True, True, True),
    "telnet": (True, False, True),
    "rdp": (True, False, True),
    "local": (False, False, True),
    "web": (True, False, False),
    "vnc": (True, False, True),
    "command": (False, False, True),
}


def typed(ctype: str = "ssh", **changes: Any) -> hosts.DialogValues:
    """`TYPED` for a host of `ctype` with its page at the defaults, and `changes` made."""
    page: dict[str, str | bool] = {
        setting.key: setting.default for setting in connections.named(ctype).settings
    }
    if ctype == "command":
        page["line"] = "echo {name}"  # a command host needs one
    return dataclasses.replace(TYPED, **{"type": ctype, "type_values": page, **changes})


def edited(**changes: Any) -> hosts.EditedHost:
    """The host the dialog edits, an SSH host in the folder `TYPED` names, with `changes` made.
    A new one each time: its mappings are the dialog's, and a host made must not change them."""
    return dataclasses.replace(
        hosts.EditedHost(
            id="ab12cd34",
            group="infra/core",
            position=3,
            type="ssh",
            type_settings={"ssh.future": "1", "serial.speed": "9600"},
            unknown_options={"future-flag": "100% {on}"},
            unread_pass="BhYcAhU=",
        ),
        **changes,
    )


def made(
    values: hosts.DialogValues,
    edit: hosts.EditedHost | None = None,
    programs: connections.Programs = PROGRAMS,
) -> hosts.Host:
    """The host `values` make, which they must."""
    host = hosts.host_from_dialog(values, programs, edit)
    assert isinstance(host, hosts.Host), host
    return host


def told(
    values: hosts.DialogValues,
    edit: hosts.EditedHost | None = None,
    programs: connections.Programs = PROGRAMS,
) -> str:
    """What is wrong with `values`, which must be something."""
    message = hosts.host_from_dialog(values, programs, edit)
    assert isinstance(message, str), message
    return message


def test_every_connection_type_is_in_the_table_of_what_ok_does_with_it() -> None:
    assert set(BY_TYPE) == {kind.id for kind in connections.CONNECTION_TYPES}


def test_a_new_host_holds_what_the_dialog_held() -> None:
    """Each text is stripped but the ones OK never stripped, the password and the terminal's
    own, the port forwards are in the order of their rows, and the prefix keys are written as
    gcm.conf holds them."""
    host = made(TYPED)

    assert attributes(host) == {
        "group": "infra/core",
        "name": "primary",
        "description": "core router",
        "host": "router.example.com",
        "user": "netops",
        "password": " topsecret ",
        "private_key": "/home/netops/.ssh/id_rsa",
        "port": "2200",
        "tunnel": ["L8080:localhost:80", "L8443:localhost:443"],
        "type": "ssh",
        "commands": "echo start\nrun-checks",
        "keep_alive": "30",
        "font_color": "#111111",
        "back_color": "#222222",
        "x11": True,
        "agent": True,
        "compression": True,
        "compressionLevel": "5",
        "extra_params": " -oStrictHostKeyChecking=no ",
        "log": True,
        "backspace_key": 7,
        "delete_key": 8,
        "term": " xterm-256color ",
        "commands_enabled": True,
        "id": host.id,
        "folder": "",
        "position": None,
        "type_settings": {},
        "unknown_options": {},
        "before_command": BEFORE,
        "after_command": AFTER,
        "tab_name": TAB_NAME,
        "prefix_keys": "CTRL+A,CTRL+SHIFT+B",
        "tab_color": TAB_COLOR,
        "unread_pass": "",
    }


BOXES = ("x11", "agent", "compression", "log", "commands_enabled")


@pytest.mark.parametrize("ticked", BOXES)
def test_each_box_sets_its_own_attribute(ticked: str) -> None:
    host = made(typed(**{box: box == ticked for box in BOXES}))

    assert {box: getattr(host, box) for box in BOXES} == {box: box == ticked for box in BOXES}


@pytest.mark.parametrize(
    ("text", "password"),
    [
        (" s3cret ", " s3cret "),
        ("   ", "   "),
        ("\ts3cret", "\ts3cret"),
        ("\n s3cret\r\n", " s3cret"),
        ("\r\n", ""),
        ("s3\ncret", "s3\ncret"),
        ("XsecretX\r\n", "XsecretX"),
    ],
)
def test_a_password_loses_only_a_line_end(text: str, password: str) -> None:
    """Spaces at its ends are the password's own (#634), where a pasted line's end is not."""
    assert hosts.typed_password(text) == password
    assert made(typed(password=text)).password == password


@pytest.mark.parametrize("ctype", BY_TYPE)
def test_what_a_host_of_each_type_cannot_do_without(ctype: str) -> None:
    """A group and a name, and an address unless the type has its own way to know where to go:
    a local shell has none to give, and a command host's command says it."""
    for blank in ("group", "name"):
        assert told(typed(ctype, **{blank: "  "})) == MESSAGE_FOR_A_BLANK, (ctype, blank)

    without_an_address = hosts.host_from_dialog(typed(ctype, host="  "), PROGRAMS, None)

    if BY_TYPE[ctype][0]:
        assert without_an_address == MESSAGE_FOR_A_BLANK
    else:
        assert isinstance(without_an_address, hosts.Host)
        assert without_an_address.host == ""


@pytest.mark.parametrize("port", ["", "COM3", "\u00b2", "0", "22"])
def test_a_host_of_a_type_gcm_does_not_know_is_asked_for_a_group_and_a_name_only(port: str) -> None:
    """Its type is a newer GCM's, which opens here as Telnet, and what it needs is not known:
    neither an address nor a port that is a number is asked for, and the host keeps its type,
    its port, its forwards and what it stored, as an edit of its name alone must (#669)."""
    unknown = typed("serial", host=" ", port=port)
    stored = edited(type="serial")

    host = made(unknown, stored)

    assert (host.type, host.host, host.port) == ("serial", "", port)
    assert host.tunnel == ["L8080:localhost:80", "L8443:localhost:443"]
    assert host.type_settings == {"ssh.future": "1", "serial.speed": "9600"}
    for blank in ("group", "name"):
        assert told(dataclasses.replace(unknown, **{blank: "  "}), stored) == MESSAGE_FOR_A_BLANK


def test_only_the_first_problem_is_told() -> None:
    """In the order they are told: a blank name, a type's own setting, then the port."""
    page = RDP_PAGE | {"size": "wide"}
    refused = connections.RDP.invalid(page)
    assert refused  # the page is one RDP refuses
    values = typed("rdp", name="  ", port="0", type_values=page)

    assert told(values) == MESSAGE_FOR_A_BLANK
    values = dataclasses.replace(values, name="router")
    assert told(values) == refused
    values = dataclasses.replace(values, type_values=RDP_PAGE)
    assert told(values) == "Invalid port"
    assert made(dataclasses.replace(values, port="3389")).port == "3389"


@pytest.mark.parametrize(("port", "saved"), [("1", "1"), ("65535", "65535"), (" 22 ", "22")])
def test_a_port_is_a_whole_number_from_1_to_65535(port: str, saved: str) -> None:
    assert made(typed(port=port)).port == saved


@pytest.mark.parametrize("port", ["", "  ", "0", "65536", "+22", "-22", "22a", "2.5", "\u00b2"])
def test_a_port_that_is_not_one_is_refused(port: str) -> None:
    """A superscript two is a digit to `isdigit`, which let `int` raise a ValueError (#708)."""
    assert told(typed(port=port)) == "Invalid port"


def test_a_greyed_setting_is_checked_as_its_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """Windows Remote Desktop leaves the Desktop scale unused. A value FreeRDP would refuse,
    which only a hand edit gives it, does not stop OK then: greyed, it could not be corrected
    (#285). It is saved as it is, for FreeRDP to find again. Neither client leaves out the Size."""
    monkeypatch.setattr(connections, "windows_rdp", lambda: "mstsc.exe")  # never the real one
    windows = dataclasses.replace(PROGRAMS, rdp_client="mstsc")
    bad_scale = typed("rdp", type_values=RDP_PAGE | {"scale": "abc"})
    bad_size = typed("rdp", type_values=RDP_PAGE | {"size": "wide"})
    scale_refused = connections.RDP.invalid(RDP_PAGE | {"scale": "abc"})
    size_refused = connections.RDP.invalid(RDP_PAGE | {"size": "wide"})
    assert scale_refused and size_refused and scale_refused != size_refused

    assert made(bad_scale, programs=windows).type_settings == {"rdp.scale": "abc"}
    assert told(bad_scale) == scale_refused
    assert told(bad_size) == size_refused
    assert told(bad_size, programs=windows) == size_refused


def test_the_type_settings_a_host_keeps() -> None:
    """A new host keeps its page's. An edit keeps what the dialog shows no page of, such as a
    type this GCM does not know, and replaces what the type it had and the type chosen draw."""
    kept = {"ssh.future": "1", "serial.speed": "9600"}
    stored = kept | {"rdp.size": "1920x1080"}
    page = RDP_PAGE | {"size": "1280x720"}
    rdp = typed("rdp", type_values=page)

    assert made(rdp).type_settings == {"rdp.size": "1280x720"}
    assert made(rdp, edited(type="rdp", type_settings=stored)).type_settings == (
        kept | {"rdp.size": "1280x720"}
    )
    assert made(typed("ssh"), edited(type="rdp", type_settings=stored)).type_settings == kept
    assert made(rdp, edited(type="ssh", type_settings=stored)).type_settings == (
        kept | {"rdp.size": "1280x720"}
    )


@pytest.mark.parametrize("ctype", BY_TYPE)
def test_what_a_type_does_not_use_is_left_out(ctype: str) -> None:
    """Port forwarding is SSH's alone, and a host that opens no tab has nothing to say to
    the tab: its command after, its name and its colour. The command before, the terminal
    and the prefix keys are kept whatever the type, as a hidden page keeps what it holds (#277)."""
    _address, forwards, tab = BY_TYPE[ctype]

    host = made(typed(ctype))

    assert host.tunnel == (["L8080:localhost:80", "L8443:localhost:443"] if forwards else [""])
    assert (host.after_command, host.tab_name, host.tab_color) == (
        (AFTER, TAB_NAME, TAB_COLOR) if tab else ("", "", "")
    )
    assert (host.before_command, host.term, host.prefix_keys) == (
        BEFORE,
        " xterm-256color ",
        "CTRL+A,CTRL+SHIFT+B",
    )


def test_the_port_forwards_keep_their_order_through_every_ok() -> None:
    """The dialog shows a host's forwards in the order it holds them and OK writes the rows as
    they are. Each OK once wrote them in reverse, so a host edited again turned its list over
    every time, and a rename alone changed its `tunnel` line (#708)."""
    rows = ("R9000:localhost:9000", "L8443:localhost:443", "L8080:localhost:80")
    host = made(typed(tunnels=rows))

    for _ok in range(3):
        assert host.tunnel == list(rows)
        host = made(typed(tunnels=tuple(host.tunnel)), edited())

    assert host.tunnel == list(rows)


def test_an_edit_carries_over_what_the_dialog_does_not_show() -> None:
    values = typed(keep_unread_pass=True)
    new = made(values)
    stored = edited()

    edit = made(values, stored)

    assert attributes(edit) == attributes(new) | {
        "id": "ab12cd34",
        "position": 3,
        "type_settings": {"ssh.future": "1", "serial.speed": "9600"},
        "unknown_options": {"future-flag": "100% {on}"},
        "unread_pass": "BhYcAhU=",
    }
    # Copies: a change to the host made reaches nothing the dialog holds, and none is shared.
    edit.unknown_options["added"] = "x"
    edit.type_settings["added"] = "x"
    assert stored.unknown_options == {"future-flag": "100% {on}"}
    assert stored.type_settings == {"ssh.future": "1", "serial.speed": "9600"}
    assert made(values, stored).unknown_options == {"future-flag": "100% {on}"}


@pytest.mark.parametrize(
    ("group", "position"),
    [("infra/core", 3), ("  infra/core ", 3), ("infra", None), ("infra/core/edge", None)],
)
def test_a_host_keeps_its_place_only_in_its_folder(group: str, position: int | None) -> None:
    """A position orders a host among its siblings: in another folder it means nothing, and a
    folder typed with spaces around it is the same one."""
    assert made(typed(group=group), edited()).position == position
    assert made(typed(group=group)).position is None


@pytest.mark.parametrize(("ticked", "kept"), [(True, "BhYcAhU="), (False, "")])
def test_an_unreadable_password_is_kept_only_while_its_box_is_ticked(
    ticked: bool, kept: str
) -> None:
    """A password typed unticks it, and unticked with none typed the host has none (#598)."""
    assert made(typed(keep_unread_pass=ticked), edited()).unread_pass == kept
    assert made(typed(keep_unread_pass=ticked)).unread_pass == ""


def test_two_new_hosts_have_ids_of_their_own() -> None:
    first, second = made(typed()), made(typed())

    assert first.id and second.id and first.id != second.id

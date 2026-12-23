"""Tests for the key-file lifecycle and the config-aware crypto wrappers in app.py.

The primitives themselves moved to utils/crypto.py in #137 and are tested in
tests/test_crypto.py, without the `gi` stub. What stays here is what genuinely belongs
to the application: the passphrase file, and the `conf.VERSION` read that decides
whether a stored value is legacy.
"""

from __future__ import annotations

import configparser
import os
import sys
from pathlib import Path

import pytest

from gnome_connection_manager.utils import crypto
from tests.test_export_import import assert_holds, run_a_gcm
from tests.test_hosts import CONFIG_OF_1_2_1, KEY_OF_1_2_1, PASSWORDS_OF_1_2_1
from tests.test_i18n import german_catalog, german_text


def test_get_username_prefers_user_env(app_module, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("USER", "primary")
    monkeypatch.delenv("LOGNAME", raising=False)
    monkeypatch.delenv("USERNAME", raising=False)
    assert app_module.get_username() == "primary"


def test_get_password_combines_username_and_enc_passwd(app_module, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("USER", "acct")
    app_module.enc_passwd = "token"
    assert app_module.get_password() == "accttoken"


def test_load_encryption_key_reads_file_contents(app_module):
    key_path = Path(app_module.KEY_FILE)
    key_path.parent.mkdir(parents=True, exist_ok=True)
    key_path.write_text("stored-secret")
    app_module.enc_passwd = ""

    app_module.load_encryption_key()

    assert app_module.enc_passwd == "stored-secret"


def test_initialise_encryption_key_creates_file_with_permissions(app_module):
    key_path = Path(app_module.KEY_FILE)
    if key_path.exists():
        key_path.unlink()

    app_module.initialise_encyption_key()

    assert key_path.exists()
    contents = key_path.read_text()
    assert contents
    assert (key_path.stat().st_mode & 0o777) == 0o600


# -- the key file's two errors are said in the users' language (#639) ---------


@pytest.fixture
def key_file_that_cannot_be_used(app_module, monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """`KEY_FILE` made a directory, which can be neither read nor written as a file, with the
    German catalog as `app_module._` and a recorder for the message boxes the errors ask for.
    Returns the path and the messages."""
    key_file = tmp_path / "a-directory-for-the-key-file"
    key_file.mkdir()
    messages: list[str] = []
    monkeypatch.setattr(app_module, "KEY_FILE", str(key_file))
    monkeypatch.setattr(app_module, "_", german_catalog().gettext)
    monkeypatch.setattr(app_module, "msgbox", messages.append)
    return key_file, messages


def test_a_key_file_that_cannot_be_opened_is_reported_in_the_users_language(
    app_module, key_file_that_cannot_be_used
):
    """The message box read `Error trying to open key_file: ...` under every locale (#639).

    The reason after it is the system's own, as `open` raised it, and not translated by GCM.
    """
    key_file, messages = key_file_that_cannot_be_used
    with pytest.raises(OSError) as refused:
        key_file.open()

    app_module.load_encryption_key()

    assert messages == [f"{german_text('Error trying to open key_file')}: {refused.value}"]
    assert app_module.enc_passwd == ""


def test_a_key_file_that_cannot_be_written_is_reported_in_the_users_language(
    app_module, key_file_that_cannot_be_used
):
    """The message box read `Error initialising key_file: ...` under every locale (#639)."""
    key_file, messages = key_file_that_cannot_be_used
    with pytest.raises(OSError) as refused:
        os.open(str(key_file), os.O_WRONLY | os.O_CREAT, 0o600)

    app_module.initialise_encyption_key()

    assert messages == [f"{german_text('Error initialising key_file')}: {refused.value}"]


# -- the wrappers that keep conf out of utils/crypto.py (#137) --------------


def test_encrypt_decrypt_round_trip_through_the_wrappers(app_module, monkeypatch):
    monkeypatch.setattr(app_module.conf, "VERSION", 1)
    ciphertext = app_module.encrypt("password", "hello world")
    assert ciphertext
    assert app_module.decrypt("password", ciphertext) == "hello world"


def test_decrypt_takes_the_legacy_path_when_the_config_has_no_version(app_module, monkeypatch):
    """The end-to-end shape of #141: a version-less config holds XOR ciphertext.

    `conf.VERSION` defaults to the int 0 when the key is absent, which is exactly the
    population the legacy path exists to serve.
    """
    monkeypatch.setattr(app_module.conf, "VERSION", 0)
    assert app_module.decrypt("pw", "BhYcAhU=") == "value"


def test_decrypt_takes_the_aes_path_for_a_saved_config(app_module, monkeypatch):
    """A saved config holds the *string* "1", because CONFIG_OPTIONS declares it str.

    `"1" == 0` is False, so these users take the AES path. Pinning this stops the
    wrapper being "simplified" to a truthiness check, which would invert it.
    """
    monkeypatch.setattr(app_module.conf, "VERSION", "1")
    written = crypto.encrypt("pw", "secret")
    assert app_module.decrypt("pw", written) == "secret"
    with pytest.raises(crypto.DecryptionError):
        app_module.decrypt("pw", "BhYcAhU=")


def test_decrypt_wrapper_forwards_the_version_flag(app_module, monkeypatch):
    """The wrapper's whole job, asserted directly rather than inferred from a result."""
    seen: dict[str, object] = {}

    def fake(passw, string, legacy=False):
        seen.update(passw=passw, string=string, legacy=legacy)
        return "sentinel"

    monkeypatch.setattr(app_module.crypto, "decrypt", fake)

    monkeypatch.setattr(app_module.conf, "VERSION", 0)
    assert app_module.decrypt("pw", "ct") == "sentinel"
    assert seen == {"passw": "pw", "string": "ct", "legacy": True}

    monkeypatch.setattr(app_module.conf, "VERSION", "1")
    app_module.decrypt("pw", "ct")
    assert seen["legacy"] is False


def test_the_remaining_crypto_callers_still_resolve_through_app(app_module):
    """The re-export footgun, narrowed to the callers that are still in app.py.

    `HostUtils` moved to utils/hosts.py in #138 and is no longer covered here -- it
    calls `crypto.encrypt` / `crypto.decrypt` module-qualified, so `crypto` is its patch
    point, not `app`. This test caught that move: it failed the moment the class left,
    which is what it is for. What remains are Wmain's import/export paths, which still
    resolve their crypto through app's globals: the export `encrypt`, and the import
    `crypto`, where it reads the export by its own texts and no longer through `decrypt`
    (#601).
    """
    callers = (
        app_module.Wmain.on_importar_servidores1_activate,
        app_module.Wmain.on_exportar_servidores1_activate,
    )
    for caller in callers:
        func = getattr(caller, "__func__", caller)
        assert func.__globals__ is vars(app_module), (
            f"{func.__qualname__} no longer resolves encrypt/decrypt through app.py; "
            "repoint its patch points at the module it now reads them from"
        )


def test_hostutils_reads_crypto_from_its_own_module(app_module):
    """The other half: patching `app` must NOT be assumed to reach HostUtils any more.

    Asserted rather than left implicit, because the failure mode is a test that passes
    while testing nothing -- which is how #141 survived as long as it did.
    """
    from gnome_connection_manager.utils import hosts

    assert hosts.HostUtils.load_host_from_ini.__globals__ is not vars(app_module)
    assert hosts.HostUtils.load_host_from_ini.__globals__ is vars(hosts)


def test_patching_app_encrypt_intercepts_a_real_caller(app_module, monkeypatch):
    """The same property, exercised rather than inspected."""
    monkeypatch.setattr(app_module, "encrypt", lambda _pwd, value: f"stub:{value}")
    assert app_module.encrypt("pw", "x") == "stub:x"


# -- a gcm.conf that GCM 1.2.1 wrote, started by a real GCM (#650) ------------------------------


@pytest.mark.skipif(
    not os.environ.get("DISPLAY"), reason="needs a display for a real GcmApplication"
)
@pytest.mark.skipif(
    sys.platform == "win32", reason="GCM keeps its files in a POSIX home, the key file at mode 0600"
)
def test_a_gcm_1_2_1_config_opens_with_its_passwords_against_real_gtk(tmp_path: Path) -> None:
    """GCM 1.2.1's own gcm.conf and key file, in `~/.gcm` as it kept them, started by a real
    `GcmApplication` in a process of its own: the five hosts have their passwords, GCM says
    nothing and keeps no text unread. Quitting saves every password in the newest format, and a
    second start reads the same.

    The file has `startup-local`, `check-updates` and `confirm-exit` as True, which `loadConfig`
    applies over what the scenario sets: a console, a request for the tags, and a question at
    quit. Each is False in the copy.
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    home = tmp_path / "home"
    folder = home / ".gcm"
    folder.mkdir(parents=True)
    key = folder / ".gcm.key"
    key.write_text(KEY_OF_1_2_1)
    key.chmod(0o600)
    config = CONFIG_OF_1_2_1.read_text(encoding="utf-8")
    for option in ("startup-local", "check-updates", "confirm-exit"):
        assert config.count(f"{option} = True\n") == 1, option
        config = config.replace(f"{option} = True\n", f"{option} = False\n")
    (folder / "gcm.conf").write_text(config, encoding="utf-8")
    unused = tmp_path / "unused.ini"

    first = run_a_gcm("first start", home, unused, None)

    read = {name: (host["password"], host["unread_pass"]) for name, host in first["hosts"].items()}
    assert read == {name: (password, "") for name, password in PASSWORDS_OF_1_2_1.items()}
    assert first["shown"] == []
    saved = configparser.RawConfigParser()
    saved.read(folder / "gcm.conf", encoding="utf-8")
    stored = {
        saved.get(each, "name"): saved.get(each, "pass")
        for each in saved.sections()
        if each.startswith("host ")
    }
    assert sorted(stored) == sorted(PASSWORDS_OF_1_2_1)
    assert {name for name, text in stored.items() if not crypto.is_marked(text)} == set()
    second = run_a_gcm("second start", home, unused, None)
    assert second["shown"] == []
    assert_holds(second["hosts"], first["hosts"], "the second start")

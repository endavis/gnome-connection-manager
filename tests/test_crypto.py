"""Tests for utils/crypto.py, exercised directly rather than through app.py.

No `app_module` fixture and no import of `app` anywhere in this file, so nothing here
runs against the `gi` stub in conftest.py. That is the point of the extraction (#137):
the stub previously hid the legacy XOR path failing outright on Python 3 (#141), and a
pure module cannot be hidden that way.
"""

from __future__ import annotations

import base64
import os

import pyaes
import pytest

from gnome_connection_manager.utils import crypto


def test_module_imports_without_gtk():
    """The property the extraction exists to buy.

    `sys.modules` must not have acquired `gi` from importing this module; if it ever
    does, the module has grown a dependency it was moved out to avoid.
    """
    import sys

    assert "gi" not in sys.modules or sys.modules["gi"].__class__.__name__ != "FakeGi"
    assert not hasattr(crypto, "Gtk")
    assert not hasattr(crypto, "conf")


# -- the primitives ---------------------------------------------------------


def test_password_to_key_returns_sha256_bytes():
    key = crypto._password_to_key("secret")
    assert len(key) == 32
    assert key == crypto._password_to_key("secret")


def test_pkcs7_pad_and_unpad_round_trip():
    data = b"1234567890abcdef"
    padded = crypto._pkcs7_pad(data)
    assert len(padded) == len(data) + 16
    assert crypto._pkcs7_unpad(padded) == data


def test_iter_blocks_splits_into_expected_chunks():
    data = bytes(range(40))
    blocks = list(crypto._iter_blocks(data))
    assert [len(b) for b in blocks] == [16, 16, 8]
    assert b"".join(blocks) == data


def test_generate_keystream_matches_ecb_output():
    key = b"0123456789abcdef"
    iv = b"fedcba9876543210"
    gen = crypto._generate_keystream(key, iv)

    ecb = pyaes.AESModeOfOperationECB(key)
    expected_first = ecb.encrypt(iv)
    expected_second = ecb.encrypt(expected_first)

    assert next(gen) == expected_first
    assert next(gen) == expected_second


def test_encrypt_decrypt_round_trip():
    ciphertext = crypto.encrypt("password", "hello world")
    assert ciphertext
    assert crypto.decrypt("password", ciphertext) == "hello world"


def test_xor_function_is_symmetric():
    source = "secret"
    encoded = crypto.xor("pw", source)
    decoded = crypto.xor("pw", encoded)
    assert isinstance(encoded, bytes)
    assert decoded.decode("utf-8") == source


def test_xor_rejects_an_empty_key():
    """get_password() returns "" when the key file is unreadable.

    The Python 2 loop raised IndexError there. Returning the payload unchanged would
    hand back the plaintext, so this refuses instead.
    """
    with pytest.raises(ValueError, match="empty key"):
        crypto.xor("", "secret")


# -- the legacy XOR path on Python 3 (#141) ---------------------------------
#
# These fixtures were computed independently of the implementation, by transcribing the
# Python 2 original and running it over byte strings. They are the compatibility
# contract: decrypt_old has to read what the Python 2 build wrote into gcm.conf.

LEGACY_FIXTURES = (
    ("pw", "value", "BhYcAhU="),
    ("pw", "señor", "AxKzxh8F"),
    ("k3y", "s3cr3t-p@ss", "GAAaGQANRkM5GEA="),
)


@pytest.mark.parametrize(("passw", "plaintext", "ciphertext"), LEGACY_FIXTURES)
def test_decrypt_old_reads_python2_ciphertext(passw, plaintext, ciphertext):
    assert crypto.decrypt_old(passw, ciphertext) == plaintext


@pytest.mark.parametrize(("passw", "plaintext", "ciphertext"), LEGACY_FIXTURES)
def test_encrypt_old_reproduces_python2_ciphertext(passw, plaintext, ciphertext):
    assert crypto.encrypt_old(passw, plaintext) == ciphertext


def test_legacy_path_is_utf8_not_latin1():
    """The discriminating case, and the reason latin1 is the wrong choice.

    Python 2 GTK handed back UTF-8 encoded str, so a non-ASCII password was XORed as
    its UTF-8 octets. Encoding it latin1 instead gives a shorter payload and different
    ciphertext, so a latin1 implementation would read old configs wrongly while still
    passing an ASCII-only round-trip test.
    """
    assert crypto.encrypt_old("pw", "señor") == "AxKzxh8F"
    assert crypto.encrypt_old("pw", "señor") != "Axjxxg=="


def test_decrypt_old_falls_back_to_latin1_on_undecodable_bytes():
    """Recover the octets rather than discard the password.

    A build under a non-UTF-8 locale could write bytes that are not valid UTF-8.
    """
    raw = bytes([0xFF, 0xFE, 0x41])
    key = b"pw"
    scrambled = bytes(b ^ key[i % len(key)] for i, b in enumerate(raw))
    ciphertext = base64.b64encode(scrambled).decode("ascii")
    assert crypto.decrypt_old("pw", ciphertext) == raw.decode("latin1")


def test_decrypt_takes_the_legacy_path_only_when_asked():
    """The `legacy` flag replaces the `conf.VERSION` read that stayed in app.py."""
    assert crypto.decrypt("pw", "BhYcAhU=", legacy=True) == "value"
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("pw", "BhYcAhU=")


# -- the KDF migration (#117) -----------------------------------------------


def _legacy_ciphertext(passw: str, plaintext: str) -> str:
    """Reproduce exactly what the pre-v2 code wrote: no prefix, key = bare SHA-256."""
    key = crypto._password_to_key(passw)
    iv = os.urandom(16)
    padded = crypto._pkcs7_pad(plaintext.encode("utf-8"))
    keystream = crypto._generate_keystream(key, iv)
    out = bytearray()
    for block in crypto._iter_blocks(padded):
        out.extend(bytes(b ^ s for b, s in zip(block, next(keystream), strict=True)))
    return base64.b64encode(iv + bytes(out)).decode("ascii")


def test_a_password_saved_by_the_old_code_still_decrypts():
    """The reason this needed a format change rather than a swap.

    Every password already in a user's gcm.conf was keyed with a bare SHA-256. Changing
    the derivation without keeping this path would have made all of them unreadable.
    """
    legacy = _legacy_ciphertext("pw", "old-secret")

    assert not legacy.startswith(crypto._KDF_PREFIX)
    assert crypto.decrypt("pw", legacy) == "old-secret"


def test_new_ciphertext_is_marked_and_round_trips():
    written = crypto.encrypt("pw", "new-secret")

    assert written.startswith(crypto._KDF_PREFIX), "new values must be self-describing"
    assert crypto.decrypt("pw", written) == "new-secret"


def test_the_new_form_is_not_keyed_with_the_bare_digest():
    """The point of the change: the same secret must no longer produce the old key."""
    written = crypto.encrypt("pw", "secret")
    raw = base64.b64decode(written[len(crypto._KDF_PREFIX) :])
    salt = raw[: crypto._KDF_SALT_BYTES]

    assert crypto._derive_key(b"pw", salt) != crypto._password_to_key("pw")


def test_every_value_in_one_config_shares_a_salt():
    """A per-value salt would cost a key derivation per host: 51 hosts, five seconds.

    One salt per process keeps that to a single derivation while still defeating a
    precomputed table, which is what the salt is for here.
    """
    salts = {
        base64.b64decode(crypto.encrypt("pw", f"secret-{i}")[len(crypto._KDF_PREFIX) :])[
            : crypto._KDF_SALT_BYTES
        ]
        for i in range(5)
    }
    assert len(salts) == 1


# -- every length a password has, and every value that holds none (#337) ----------


@pytest.mark.parametrize("length", [0, 15, 16, 17, 31, 40])
def test_a_password_of_any_length_round_trips(length):
    """A byte short of a block, a block exactly, and into a second and a third.

    The passwords above all fit in one block, padded by more than a byte.
    """
    password = "p" * length

    assert crypto.decrypt("pw", crypto.encrypt("pw", password)) == password


def test_a_password_that_cannot_be_encoded_is_not_written():
    """Whatever fails, encrypt gives "" rather than raise into a save: here a lone
    surrogate, which no UTF-8 holds."""
    assert crypto.encrypt("pw", "\ud800") == ""


def test_the_first_value_a_process_encrypts_draws_its_salt(monkeypatch):
    """As GCM's first save does. Until then the process has none."""
    monkeypatch.setattr(crypto, "_process_salt", None)

    written = crypto.encrypt("pw", "secret")

    assert crypto.decrypt("pw", written) == "secret"
    assert len(crypto._process_salt) == crypto._KDF_SALT_BYTES


# -- a stored text that cannot be decrypted (#598) ------------------------------


def _cut_short(stored: str) -> str:
    """`stored`, a text of the newest format, without the last four bytes of its ciphertext."""
    raw = base64.b64decode(stored.removeprefix(crypto._KDF_PREFIX))
    return crypto._KDF_PREFIX + base64.b64encode(raw[:-4]).decode("ascii")


UNREADABLE = {
    "another key": lambda: crypto.encrypt("another", "topsecret"),
    "another key, before the prefix": lambda: _legacy_ciphertext("another", "topsecret"),
    "cut short": lambda: _cut_short(crypto.encrypt("pw", "topsecret")),
    "a salt and an IV alone": lambda: crypto._KDF_PREFIX + base64.b64encode(bytes(32)).decode(),
    "an IV alone": lambda: base64.b64encode(bytes(16)).decode(),
    "not base64": lambda: "not base64!",
    "not base64 after the prefix": lambda: crypto._KDF_PREFIX + "not base64!",
    "an XOR text": lambda: "BhYcAhU=",
}


@pytest.mark.parametrize("case", UNREADABLE)
def test_a_text_that_cannot_be_decrypted_raises_and_quotes_nothing(
    case: str, caplog: pytest.LogCaptureFixture
) -> None:
    """As "" it was a password like any other, which the next save wrote over the text."""
    stored = UNREADABLE[case]()

    with (
        caplog.at_level("DEBUG", logger="gnome_connection_manager"),
        pytest.raises(crypto.DecryptionError) as caught,
    ):
        crypto.decrypt("pw", stored)

    error = caught.value
    assert (error.args, error.__cause__, error.__context__) == ((), None, None)
    assert not isinstance(error, ValueError)
    assert caplog.records == []


@pytest.mark.parametrize("legacy", [True, False])
@pytest.mark.parametrize("passw", ["", "pw"])
def test_an_empty_text_is_no_password(passw: str, legacy: bool) -> None:
    assert crypto.decrypt(passw, "", legacy=legacy) == ""


def _reading_as(block: bytes, passw: str, prefix: str) -> str:
    """A stored text that `passw` turns into `block`, as another key now and then does."""
    salt, iv = b"s" * crypto._KDF_SALT_BYTES, b"i" * 16
    key = crypto._derive_key(passw.encode(), salt) if prefix else crypto._password_to_key(passw)
    stream = next(crypto._generate_keystream(key, iv))
    text = bytes(b ^ s for b, s in zip(block, stream, strict=True))
    return prefix + base64.b64encode((salt if prefix else b"") + iv + text).decode("ascii")


@pytest.mark.parametrize("prefix", [crypto._KDF_PREFIX, ""])
@pytest.mark.parametrize(
    "block",
    [
        b"abcdefghijklmno\x10",
        b"kabcdefghijklm\x0e\x0f",
        b"abcdefghijklmno\x00",
        b"abcdefghijklmno\x11",
    ],
    ids=["none", "one letter", "zero", "seventeen"],
)
def test_a_reading_that_is_not_padded_is_no_password(block: bytes, prefix: str) -> None:
    """By its last byte alone the first read as no password, the second as `k`, and the
    others as all sixteen characters."""
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("pw", _reading_as(block, "pw", prefix))


def test_a_reading_that_is_padded_is_the_password() -> None:
    """So the texts above fail for their padding, and not for how they are made."""
    padded = crypto._pkcs7_pad(b"secret")

    assert crypto.decrypt("pw", _reading_as(padded, "pw", "")) == "secret"
    assert crypto.decrypt("pw", _reading_as(padded, "pw", crypto._KDF_PREFIX)) == "secret"


def test_no_padding_is_longer_than_a_block() -> None:
    with pytest.raises(crypto.DecryptionError):
        crypto._pkcs7_unpad(bytes([17]) * 32)


def test_xor_without_a_key_writes_no_password_and_reads_none() -> None:
    """get_password() gives "" with no login name and no key, which xor refuses."""
    assert crypto.encrypt_old("", "secret") == ""
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("", "BhYcAhU=", legacy=True)


def test_xor_does_not_read_a_text_of_the_newest_format() -> None:
    """A gcm.conf that lost its `version` line holds them. b64decode drops the `$`, and,
    measured, a password of 16 to 31 characters came out as garbage, which the next save
    wrote over the text."""
    stored = crypto.encrypt("pw", "p" * 20)

    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt("pw", stored, legacy=True)


# -- the format of an export, from its own texts (#601) -------------------------------------


def test_a_text_is_marked_by_the_prefix_of_the_newest_format() -> None:
    """The one mark the other formats cannot hold: base64 has no `$`."""
    assert crypto.is_marked(crypto.encrypt("pw", "secret"))
    assert not crypto.is_marked(_legacy_ciphertext("pw", "secret"))
    assert not crypto.is_marked(crypto.encrypt_old("pw", "secret"))
    assert not crypto.is_marked("")
    assert not crypto.is_marked("x" + crypto._KDF_PREFIX)


# What an export holds for its password, by the format that wrote it, and whether that is XOR.
EXPORTS = {
    "v2$": (lambda password: crypto.encrypt(password, password[::-1]), False),
    "AES without a prefix": (lambda password: _legacy_ciphertext(password, password[::-1]), False),
    "XOR": (lambda password: crypto.encrypt_old(password, password[::-1]), True),
}


@pytest.mark.parametrize("export", EXPORTS)
def test_an_export_is_read_by_the_format_its_own_text_shows(export: str) -> None:
    write, legacy = EXPORTS[export]

    assert crypto.export_is_legacy("export-pw", write("export-pw")) is legacy


@pytest.mark.parametrize("length", [16, 32, 48])
def test_an_xor_export_is_xor_at_each_length_an_aes_text_has(length: int) -> None:
    """XOR's text is as long as the password, and AES's is its IV and whole blocks, 32, 48
    and on. So a password of 32 or 48 bytes makes a text AES may read, and one of 16 the
    longest `decrypt` refuses without reading."""
    password = ("0123456789abcdefghijklmnopqrstuvwxyz" * 2)[:length]
    check = crypto.encrypt_old(password, password[::-1])

    assert len(base64.b64decode(check)) == length
    assert crypto.export_is_legacy(password, check) is True


@pytest.mark.parametrize("given", ["another", ""], ids=["another password", "no password"])
@pytest.mark.parametrize("export", EXPORTS)
def test_a_password_that_is_not_the_exports_is_refused_in_every_format(
    export: str, given: str
) -> None:
    """A format counts only where its reading is the password backwards, so a text that
    reads as something else under one format is not taken for the other's."""
    write, _legacy = EXPORTS[export]

    with pytest.raises(crypto.DecryptionError):
        crypto.export_is_legacy(given, write("export-pw"))


def test_an_export_made_with_no_password_opens_with_none() -> None:
    """XOR wrote no text for an empty key, so its check is empty, and nothing else's is."""
    assert crypto.encrypt_old("", "") == ""

    assert crypto.export_is_legacy("", crypto.encrypt("", "")) is False
    assert crypto.export_is_legacy("", _legacy_ciphertext("", "")) is False
    assert crypto.export_is_legacy("", "") is False


def test_an_empty_check_is_no_check_of_a_password() -> None:
    with pytest.raises(crypto.DecryptionError):
        crypto.export_is_legacy("pw", "")


@pytest.mark.parametrize("check", ["not base64!", crypto._KDF_PREFIX + "not base64!"])
def test_a_check_that_is_not_base64_is_refused(check: str) -> None:
    with pytest.raises(crypto.DecryptionError):
        crypto.export_is_legacy("pw", check)


@pytest.mark.parametrize("export", EXPORTS)
def test_a_refused_export_quotes_nothing(export: str, caplog: pytest.LogCaptureFixture) -> None:
    """As `decrypt`'s: the password and the text are what a message or a log could quote."""
    write, _legacy = EXPORTS[export]

    with (
        caplog.at_level("DEBUG", logger="gnome_connection_manager"),
        pytest.raises(crypto.DecryptionError) as caught,
    ):
        crypto.export_is_legacy("another", write("export-pw"))

    error = caught.value
    assert (error.args, error.__cause__, error.__context__) == ((), None, None)
    assert not isinstance(error, ValueError)
    assert caplog.records == []

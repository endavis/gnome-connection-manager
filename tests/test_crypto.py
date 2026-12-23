"""Tests for utils/crypto.py, exercised directly rather than through app.py.

No `app_module` fixture and no import of `app` anywhere in this file, so nothing here
runs against the `gi` stub in conftest.py. That is the point of the extraction (#137):
the stub previously hid the legacy XOR path failing outright on Python 3 (#141), and a
pure module cannot be hidden that way.
"""

from __future__ import annotations

import base64
import itertools
import os
import random
from typing import TYPE_CHECKING, NamedTuple

import pyaes
import pytest

from gnome_connection_manager.utils import crypto

if TYPE_CHECKING:
    from collections.abc import Callable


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
    "AES by rows, another key": lambda: _by_rows_text("another", _written_by_1_2_1("topsecret")),
    "AES by rows, cut short": lambda: _by_rows_cut_short("pw", "topsecret"),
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
    "AES by rows": (
        lambda password: _by_rows_text(password, _written_by_1_2_1(password[::-1])),
        False,
    ),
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
    assert crypto.export_is_legacy("", _by_rows_text("", _written_by_1_2_1(""))) is False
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


# -- AES by rows: GCM 1.2.0, 1.2.1 and the builds before pyaes (#650) ------------------------------
#
# Their pyAES laid a block's bytes in its state by rows where the standard lays them by columns, so
# `pyaes` read none of what they wrote. `crypto._rows_cipher` is `pyaes` with each block and each
# round key turned over, and `crypto._typed_text` is the rule that takes what it reads for the
# password someone typed. What holds them to the original code is the texts it wrote, kept below as
# written, and a model of it (the helpers) that the same texts hold to account. No `app_module`.

OLD_PASSPHRASE = "tester3b17e1e49bb43a1dd2d3ce3974"

# GCM 1.2.0: `encrypt` of 6f77fb1:pyAES.py, with its own IV, for OLD_PASSPHRASE.
WRITTEN_BY_1_2_0 = (
    ("", "qOojbuIdqxbKP3rQz3Ws2L/v2XS9+9oWD8tI9hn7zq8="),  # an empty one
    ("x", "1hCzdBb/iWVTy94I9gWGVNfF5bz9gp5xN8LnkYxEoLU="),  # one character
    ("s3cret", "tmeayERESr8L5lKA3+bsZdSeHwrqgYlAGnS6oa8R9BY="),  # six
    (
        "fifteen-chars!!",
        "nZNs9sfCHwb8q4yVjHaInjjk1vf2m4hhvq3xAXMliuo=",
    ),  # fifteen, the longest of one block
    (
        "0123456789abcdef",
        "QLukWXAzsTYPbnNHCUkqxa37zBHG1TiMqjVo12h9Pd0nVi5OK+nZm2GpOoq8xgOQ",
    ),  # sixteen, a block exactly
    (
        "pppppppppppppppppppppppppppppppppppppppp",
        "WLrWKJ/YR3gZNWD7MISLLP0cYpX7clrV3kigLqQw+9lsWAh7p0D/XETHHQ11bHC+bo51i06k+8w1B9av34Hh6A==",
    ),  # forty
    (
        "0123456789-abcdef-0123456789-abcdef-0123456789xyz",
        "DsIAqtAFsOgSYXuobpBXLikpxilTyVcPlW3c8rClpZDxheMf9110oo0wA6E/+U3w+bPWKFTOif4Y0+GIGJp8bHpSy6hSCkus0L82lIKygaA=",
    ),  # forty-nine
    ("tab\tinside", "ne1zTQL+Za/NU9StGEFnMgOc6kee/Z+1PmbktYf+7eI="),  # a tab inside
    ("two words here", "KVl1qXjsyMloieEen01Ly7NOXlyG61N266QgHcP71tE="),  # a space inside
    (
        "no\xa0break",
        "ESymU7/aogdOflXJVYPyRDBICH2I3nAJBtDQ77OPvocMLJZRpVPaqxifqx+NAU7f",
    ),  # a no-break space inside; it read it back as 'noÂ\xa0break\x08\x08\x08\x08\x08\x08\x08\x08'
    (
        "contraseña",
        "NPxATlOZZdUnckjvO+He68SbTph3SnvOwdoPHT9Po/todJrSsymW7DeiREBfL5Rb",
    ),  # a byte more than characters; it read it back as 'contraseÃ±a\x06\x06\x06\x06\x06\x06'
    (
        "пароль",
        "zC3HsLHGlPi2A9iZEGNK6dXJukc9LqUjdN8EWYoUPmX37eguufrsHuBTnY0Bwkit",
    ),  # Cyrillic; it read it back as 'Ð¿Ð°Ñ\x80Ð¾Ð»Ñ\x8c\n\n\n\n\n\n\n\n\n\n'
    (
        "€uro-€uro",
        "N8vuq2ymgsWoyTskxNUi3/Lr/dIyT5i3672GFyl7bjEMeX2JQN5l3gqc/fRldICm",
    ),  # three bytes a character; it read it back as 'â\x82¬uro-â\x82¬uro\x07\x07\x07\x07\x07\x07\x07'
    (
        "pass😀word",
        "luJS4UMD87zk674Lz4lWdQhskl+B0jbA4JN2YA8eD+x2tsLZ8Kf7LicW/0R6hsjj",
    ),  # four bytes a character; it read it back as 'passð\x9f\x98\x80word\x07\x07\x07\x07\x07\x07\x07'
    (
        "ññññññññññññññññ",
        "y/I2oCSo9w7vCYhE4a98/e0uSTwYxIyOR5vcmCUPH4Cise0hzhZYmdrTyKMFNWz9sQ1pWqkB5b4BV2Uk1zqgsw==",
    ),  # bytes a multiple of 16 over its characters; it read it back as 'Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±'
    (
        "contraseña-muy-larga-señor-ñandú-€",
        "yIqJD5etl83Xy3SoPM6VH3qMUa6VNw+EriTUh+mgOv/AV1uzqK2OzlOnM8EVJMdM2W5G4r2OKL5nz4lmDkOzR3cxLq95OJ+73zxDvotUI9w=",
    ),  # long and not ASCII; it read it back as 'contraseÃ±a-muy-larga-seÃ±or-Ã±andÃº-â\x82¬\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e'
)

# GCM 1.2.1: `encrypt` of 1a46e26:pyAES.py, with its own IV, for OLD_PASSPHRASE.
WRITTEN_BY_1_2_1 = (
    ("", "Zv/1yEQGmJkVd6LaNLXQd0gt/MZ6uB7QB+FGsHlsuro="),  # an empty one
    ("x", "vaW3qvho1+Cr7NTrM/sZKQ1dg/6eAfrvBf+TrM8vRj0="),  # one character
    ("s3cret", "gKJvApGMK+/UuNTqKMqBjg/Cfu9h8goreEWcP5fiYAI="),  # six
    (
        "fifteen-chars!!",
        "+tGeFxwVk/XfbZyTGPnHnb+PDEjVgs7GsIJK7tNh0qY=",
    ),  # fifteen, the longest of one block
    (
        "0123456789abcdef",
        "y8HMGzEtSf5Wn8wk+4kdH89YZJZWvoqfvAYuEXgNZYvTPIdJo5EPUq/l6tNRnsb+",
    ),  # sixteen, a block exactly
    (
        "pppppppppppppppppppppppppppppppppppppppp",
        "hlGvUNq2cV+b+xw9k8XeeYu7WFfb0yH4K1slUh937lIabrjPVFQqCio/a1RwNA9sMpRqv5vvTdQhEBbaPRkBzQ==",
    ),  # forty
    (
        "0123456789-abcdef-0123456789-abcdef-0123456789xyz",
        "M/S/JyX6ENpW8NBvW2w4TX0uXXWxt2YwyM/i3e7rRHIxNbgGwTr05Uq3b2C60DI+9eQD9qAT8oaYJC6s9PAHAA8ohhDB05DgHM/fXIhRkEM=",
    ),  # forty-nine
    ("tab\tinside", "JnNEKyaob+jPHrrC6k7degQc4xxOOu5R+EI7syCKnZw="),  # a tab inside
    ("two words here", "nNCbRbwXqVOXpNM0lQcyTxk8NfoSQK3MJOsWX86Xbsc="),  # a space inside
    ("no\xa0break", "pA6YQYvUGLwNtB63XAtBIpy57qib+ADVqITHe8HYLsQ="),  # a no-break space inside
    ("contraseña", "c9QTHQm681zD9lSU1jmB/QFLFNkMA5G5UmkzJHCadNY="),  # a byte more than characters
    ("пароль", "oUNGhz4t75SlG21ZJ4SXSKFR/pK2BZ9B/2Yc1J2O7TI="),  # Cyrillic
    ("€uro-€uro", "bB5LDZOJnrPltav+n790CRzWEGZImAjunrrfN34e4RY="),  # three bytes a character
    ("pass😀word", "rpXXM37E5MX4QogrAPkt+MW62RTbNjRU5/yhVFAa2Zk="),  # four bytes a character
    (
        "ññññññññññññññññ",
        "6n1vdyh7BHWgvmKc832xUqJ1For6mvBTOaxXdnms/DNhuV3XNO9Hr3b1PiMAWFXiOaQ8TYbTF2ifRKfjFJyw1w==",
    ),  # bytes a multiple of 16 over its characters
    (
        "contraseña-muy-larga-señor-ñandú-€",
        "6BcMiA63tuQN/PdnZrsIPHEW2lu53yNbgScEk56aE2+st11pCG8xr9G2g2e2Qtd8J1LbUyTSTTfG8rkRw6zpaA==",
    ),  # long and not ASCII
)

# the last build with its own pyAES: `encrypt` of 7c3a1a7:src/gnome_connection_manager/utils/pyAES.py, with its own IV, for OLD_PASSPHRASE.
WRITTEN_BY_THE_LAST_BUILD_BEFORE_PYAES = (
    ("", "NBCTLT5NSd+CohWAefe/TKQrWcCTAtrCOJjt7Bq1nX8="),  # an empty one
    ("x", "s03IstNHc879/Us24cgTDjecsTo5mNNLjOwU12My8+A="),  # one character
    ("s3cret", "dZyCqQzcFM+9XsFKuAva9kolsMeqKr7evELue/Vl/94="),  # six
    (
        "fifteen-chars!!",
        "S667VnJL9SfLprO1Twnv4i0tBPf1uSfF5Bkyu25JtAE=",
    ),  # fifteen, the longest of one block
    (
        "0123456789abcdef",
        "DoM5Ha2OLbzZ0+oAiPtDZYl0MNRKzdESMO/TdJHN83WhQ82q7sw2f5dA68f+M0ph",
    ),  # sixteen, a block exactly
    (
        "pppppppppppppppppppppppppppppppppppppppp",
        "CGYTLoMDJdCsWxfnGUJazdkyyU8QJZeL+o5NEYqU5foa0FaNIB27lnfm9bUzJ8km0JyRpfDVXOaRYFiRoIxZKg==",
    ),  # forty
    (
        "0123456789-abcdef-0123456789-abcdef-0123456789xyz",
        "xMLcnvd2bRf+Kv9n6jydGTiC7ZZfAfWaHwpwUU06nroAO+ZYYAK9+EnokMc646+3m25PWFS1iiC9bdqpDSdq7UrMBelKfPSxsKxi+M5uGPk=",
    ),  # forty-nine
    ("tab\tinside", "0vQRptTRKLb6YZ+BPuwGEvZRpY2JNpU0aVLbizuG1X8="),  # a tab inside
    ("two words here", "SB0Gq/0ot+jxEcBjZSzR0Ikoyy3zMq7dQ/5XEmP8ySY="),  # a space inside
    ("no\xa0break", "bMQ33Nhp+qsOlNaTKW3OsmiX/ywUu10V2HXOKFAzZOk="),  # a no-break space inside
    ("contraseña", "Vx7EGje51UmEDZbvsP1V09KWx7E0G7L+LgZDjvKMV8I="),  # a byte more than characters
    ("пароль", "+lHy4bN98rx6Y1lktmCmptVAUoSV3/ggdBW18p1I0K0="),  # Cyrillic
    ("€uro-€uro", "e0XHoEcWGHbn04HYwS//eGonmu75dCcAJ8iBWtm/QKc="),  # three bytes a character
    ("pass😀word", "T58fZMiEpmVOi+EUrQLe76Myb0fT/kkYbDUksmNfZs0="),  # four bytes a character
    (
        "ññññññññññññññññ",
        "0HmGVL329lqQqD+3RBT6GvBS0ooVu6cDShFUSxiJXYA9ilGL5CanF25tfc1JJJ4cSiwVxcPbD0Dk4AlDjjiJ7A==",
    ),  # bytes a multiple of 16 over its characters
    (
        "contraseña-muy-larga-señor-ñandú-€",
        "9+EtkIRF/z+IEfg4otCmtda1cK7T/6h3xWH4EVEyngjkRgYq4/L6xjiY0j8GSslMl0z0k1YvPEYDQ5VLlKajEw==",
    ),  # long and not ASCII
)

# GCM 1.2.0, 6f77fb1:pyAES.py: what its next save wrote for a password it had read back from its own text.
SAVED_AGAIN_BY_1_2_0 = (
    (
        "no\xa0break",
        "qt3oHi2Hprv2bJar1n5FeDHNkKojRhkhYq3AGip/JY85zPfxAH9RhuBQu2j7nFWj5ggsUxNZNEa2WPE5RtMLmg==",
    ),  # a no-break space inside; held as 'noÂ\xa0break\x08\x08\x08\x08\x08\x08\x08\x08' after a restart
    (
        "contraseña",
        "Qm0Rut5tAB9FydPz9vCSoDpd7sFat+zKkMYgNWY2WLxqJVVNnNxqu0VPZlR4EqFnFZl5lLy20JSXZrcG9nCpbw==",
    ),  # a byte more than characters; held as 'contraseÃ±a\x06\x06\x06\x06\x06\x06' after a restart
    (
        "пароль",
        "wK8zKgu1076tneR2khuZI8RJFMNMGdSDbuu60MC6MA8HD/a5crYvQQ+n3cMpTuMLj+wGPAfqIyAzfifElHRq9g==",
    ),  # Cyrillic; held as 'Ð¿Ð°Ñ\x80Ð¾Ð»Ñ\x8c\n\n\n\n\n\n\n\n\n\n' after a restart
    (
        "€uro-€uro",
        "4lMBxOa9Uq4Btawh8vihQpEd7ypJjPrY/nI6B3qzfYmwh/SDbizr8uS/6vIiCtrNU++7wSLesXOUR2NXZ+JnPA==",
    ),  # three bytes a character; held as 'â\x82¬uro-â\x82¬uro\x07\x07\x07\x07\x07\x07\x07' after a restart
    (
        "pass😀word",
        "e/FEeiuZpwekGxSNdr4PICqmZsdk6IfP/JvY/xc1Ht+xzs7H4jW/LREozm6fgpUxEv7AM+Itm7LpSs3I+ZQJ7w==",
    ),  # four bytes a character; held as 'passð\x9f\x98\x80word\x07\x07\x07\x07\x07\x07\x07' after a restart
    (
        "ññññññññññññññññ",
        "ysuOKr/dX4OG2giXO4MMIz3Vg8WdUQMq7w/vI0rS/JQNsXyiFlR1vbDowCyS38obipUy0skOa2kD+RZ24L/ETvQugZLGQBIHFSZUcNGcQd2wg+8hDe2Qzy9S9Al/dJ3e",
    ),  # bytes a multiple of 16 over its characters; held as 'Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±Ã±' after a restart
    (
        "contraseña-muy-larga-señor-ñandú-€",
        "GlGw1mFXf0Pe9Js0B6iooK1q5/w5M9e5aj5LWg/c8hdvRzM1bTLhObNwHsXoZi4Dul4tDETY64yLvivDYkO8VW7OA9dno8NoqUmoX7kLcKJY6AC7CXnjyMXiNQ1crtM+",
    ),  # long and not ASCII; held as 'contraseÃ±a-muy-larga-seÃ±or-Ã±andÃº-â\x82¬\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e' after a restart
)

# GCM 1.2.0, 6f77fb1:pyAES.py: its third text for a password, written after two read-backs of its own texts.
SAVED_TWICE_BY_1_2_0 = (
    (
        "no\xa0break",
        "YZKYDSWRhaWw0K2YYwxnfRQ/yeF/mSD7Or+O+UGgcN3AUOIntrnRjIeIEbfcoD5kD4SIDpdAYqxFYf/5i0cSfmMNcgHlDFxxzf0QhLorV+A=",
    ),  # a no-break space inside; held as 'noÃ\x82Â\xa0break\x08\x08\x08\x08\x08\x08\x08\x08\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f' after two restarts
    (
        "contraseña",
        "whUIMHkUGYzMOEbCD1GccHywMB8/MttM4deAIsqgLY1y9fo+HvSW89wn7nmwJm3retAeBgYyVpmo9UFmJUIdW4J2jMF5GniV2690BLbRyIo=",
    ),  # a byte more than characters; held as 'contraseÃ\x83Â±a\x06\x06\x06\x06\x06\x06\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f\x0f' after two restarts
    (
        "пароль",
        "oq/+Re2/7vdF6LXiUyn5D7uEe8ChZoyP11LuWdCSd5d+FEpCQAOGLNt4YaPTIRkOwgcd7hicXqwLubKREU3P6jyEOnPNW5EGcY6WG5DIRKB/mpkGOJnYJyxUpEZzolgb",
    ),  # Cyrillic; held as 'Ã\x90Â¿Ã\x90Â°Ã\x91Â\x80Ã\x90Â¾Ã\x90Â»Ã\x91Â\x8c\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n\n' after two restarts
    (
        "€uro-€uro",
        "LBBbEcIza6oPCCMFly46xTbN9y4hmSmyxrkUUKT01eOSpzAs/32BRD7fwtWFhKh2L3j/uNgyVcVOQpSgdRksL/DG7nG9zp/VVtjWFfPZSSk=",
    ),  # three bytes a character; held as 'Ã¢Â\x82Â¬uro-Ã¢Â\x82Â¬uro\x07\x07\x07\x07\x07\x07\x07\x0c\x0c\x0c\x0c\x0c\x0c\x0c\x0c\x0c\x0c\x0c\x0c' after two restarts
    (
        "pass😀word",
        "olJ0v96UNcl/JxFoH8jBqEbPXNGPp9deQPN+2WU4rA5+FgewCRoRsrDxdpVrxJGC6yZKe6oNX1mjgWBT2a0sgdYDcoTZ3awrB8w54BPYRc0=",
    ),  # four bytes a character; held as 'passÃ°Â\x9fÂ\x98Â\x80word\x07\x07\x07\x07\x07\x07\x07\r\r\r\r\r\r\r\r\r\r\r\r\r' after two restarts
    (
        "ññññññññññññññññ",
        "uORMADcMIDav5X5Guu9mzjSlwwMy1Y9bssnt8+UqAatjw+nZZezKnsp+U4GJtZouAtwMr7qdFyarK6An2HBXevUf7OVJ6rLj2+/RMe2Tl/Km00ObL3j/YDt1NpHSy44Qk3glnpDG2/+QjEBZQM76wZv9buOEbbEENr0/xDiM4xAqLSlB+BZ6FAMCB7OS8EtGLiCisicwk7sX4ri7rF10Xg==",
    ),  # bytes a multiple of 16 over its characters; held as 'Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±Ã\x83Â±' after two restarts
    (
        "contraseña-muy-larga-señor-ñandú-€",
        "Rs9HWPGcSdc01OVY4hTseOfajuM7PT2pGB/Dze1idUp2Mz2uzDjU44KMG8dB/C6HdDGot5mSLOL0N3bUh/OdFn0f4t9C1d4h+EWIie8UUoz1NWY9FLhhgPHDhdDI/a/0+uXCY1fB/BF+Usx+Q4k5wzwKqIBqM57GzvuPDG+N26E=",
    ),  # long and not ASCII; held as 'contraseÃ\x83Â±a-muy-larga-seÃ\x83Â±or-Ã\x83Â±andÃ\x83Âº-Ã¢Â\x82Â¬\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\n\n\n\n\n\n\n\n\n\n' after two restarts
)

# GCM 1.2.1, 1a46e26:pyAES.py: what its first save wrote for a password it had read back from a text of 1.2.0.
SAVED_BY_1_2_1_AFTER_1_2_0 = (
    (
        "no\xa0break",
        "ZZfgk/t1ra77Jtwg+QwBckPtzd4RJleEWR2cYr+HXBdsAjXteKVzZhO4pJdfcWEs",
    ),  # a no-break space inside; 1.2.1 held it as 'no\xa0break\x08\x08\x08\x08\x08\x08\x08\x08'
    (
        "contraseña",
        "8UsxyGueVCOzZ+Rt98jW3mbrZ5nHje3rzm3dFc/dn4tGI04aORRw2GcCzvJT3+PG",
    ),  # a byte more than characters; 1.2.1 held it as 'contraseña\x06\x06\x06\x06\x06\x06'
    (
        "пароль",
        "HhOy/y7y7dwXvvAIdmID906X6u8g+LfgWSq0biqs6znPg6yoSp/0Z62UR+LWZD7m",
    ),  # Cyrillic; 1.2.1 held it as 'пароль\n\n\n\n\n\n\n\n\n\n'
    (
        "€uro-€uro",
        "Vm/G2Twr3lRyaBaXkbd394UdJP/waNVQ6MiuqNclsMUp+7Ohsjobimpoi4PGWKES",
    ),  # three bytes a character; 1.2.1 held it as '€uro-€uro\x07\x07\x07\x07\x07\x07\x07'
    (
        "pass😀word",
        "tz1ftCo+Q65A/ewmRgkJeYOsTK9GIa37jAkeE4rcfLWUUxZxpDp/zx5HGsEZbZIo",
    ),  # four bytes a character; 1.2.1 held it as 'pass😀word\x07\x07\x07\x07\x07\x07\x07'
    (
        "ññññññññññññññññ",
        "Bq89lEPhf3Q3NK6kGffUY6doCKy5deC3mQOVRDqlOP3AA7OYJqIUN53QKWGnK96fEHiNEoUTBaJiKstvHfATHA==",
    ),  # bytes a multiple of 16 over its characters; 1.2.1 held it as 'ññññññññññññññññ'
    (
        "contraseña-muy-larga-señor-ñandú-€",
        "XChEVzoyXCBy7j+dRov1n5kLFDtVuzitc+YBq+WBmNGudqAbCS+CYxCXVFlES2YpgztIm8hZghd58oCmKY7BSV/n3kYK8SavD/k1eHDKWDw=",
    ),  # long and not ASCII; 1.2.1 held it as 'contraseña-muy-larga-señor-ñandú-€\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e\x0e'
)

# The host dialog's OK saves the password it shows after `strip`: `Whost.on_okbutton1_clicked`
# of 6f77fb1, 1a46e26 and 7c3a1a7 all read `password = self.txtPass.get_text().strip()`. Shown
# after a start of 1.2.0, a password with a letter outside ASCII is UTF-8 taken for Latin-1 text,
# and `strip` takes a last U+00A0 or U+0085 off it. Every one of these is unread.
# GCM 1.2.0 (6f77fb1:pyAES.py) and 1.2.1 (1a46e26:pyAES.py) through the host dialog's OK: the last text saved.
SAVED_THROUGH_THE_DIALOG = (
    (
        "città",
        "NmAQkFIHNxZ4UKT0M83Tgevbn8qlfgk+SDhJmSL985PsvmvkhC+/joXEBJ94zMIJ",
    ),  # ends in a letter whose UTF-8 ends in U+00A0; 1.2.0 type, 1.2.0 start, 1.2.0 ok; it held 'cittÃ'
    (
        "là",
        "zTratDfTymkDtcZDeYFrY0SnU93rAfF46iMUHRGoZD6r7ZqT1ZZ8JuDhLtGeFO6/",
    ),  # typed in 1.2.1, ends in U+00A0 read as Latin-1; 1.2.1 type, 1.2.0 start, 1.2.0 ok; it held 'lÃ'
    (
        "drogą",
        "v1DGJr28jt/E2ZSx6Ns6ArLAFe3JleIqX2D9QYjKP77rEJ9JaDo5V5jMiZf2RUkB",
    ),  # ends in a letter whose UTF-8 ends in U+0085; 1.2.0 type, 1.2.0 start, 1.2.0 ok; it held 'drogÄ'
    (
        "señor",
        "HM0WG/wYY+HvBIYw0LXSaH7Uq4yMbTvgH2vn4IiF1mo=",
    ),  # typed in 1.2.1, read back by 1.2.0; 1.2.1 type, 1.2.0 start, 1.2.1 start, 1.2.1 ok; it held 'seÃ±or'
    (
        "perché",
        "4+4OVQ5V/p1Y7XwYjRLqBYUrKkynPay1lo+1bc3YUYs=",
    ),  # 1.2.0's mojibake, saved clean; 1.2.0 type, 1.2.0 start, 1.2.0 ok, 1.2.1 start, 1.2.1 ok; it held 'perchÃ©'
)

# A text that standard AES reads as `secret` and AES by rows as another password, by chance: found
# by a search of IVs, about 1 in 43 million is such. `decrypt` reads standard AES first.
DOUBTFUL = "il5UswkWO0oRWB4L55Yq8H3VOxrfVvHCmZZDbDb+MEg="
DOUBTFUL_BY_ROWS = "`]5~*9зI1mѺOD"

IV = bytes(range(16))
TAB = "tab\tinside"
SIXTEEN_N = "ñ" * 16

# The block vectors of the original cipher, `aesEncrypt(list(block), list(sha256(secret)))` of
# 1a46e26:pyAES.py: the secret, a block and what the original returned, in hex.
CIPHER_VECTORS = (
    (
        "tester3b17e1e49bb43a1dd2d3ce3974",
        "000102030405060708090a0b0c0d0e0f",
        "c1d11a67bdffa45251a4414b98c1b6b4",
    ),
    ("pw", "00000000000000000000000000000000", "f8af055c1432e8be0c7bee18aae91c74"),
    ("señor", "fffefdfcfbfaf9f8f7f6f5f4f3f2f1f0", "7ce410cd84b2d11e0cb10325a0e91c35"),
)


# -- a model of what the old GCMs wrote, held to the texts above ---------------------------------


def _by_rows_text(passw: str, plaintext: bytes, iv: bytes = IV) -> str:
    """`plaintext` as AES by rows writes it, in OFB: `iv`, then `plaintext` XOR the keystream.

    `plaintext` need not be whole blocks, so a test can make a text with a short last block.
    """
    encrypt_block = crypto._rows_cipher(crypto._password_to_key(passw))
    stream = iv
    out = bytearray(iv)
    for block in crypto._iter_blocks(plaintext):
        stream = encrypt_block(stream)
        # The last block may be short.
        out.extend(b ^ s for b, s in zip(block, stream, strict=False))
    return base64.b64encode(bytes(out)).decode("ascii")


def _by_rows_plaintext(passw: str, text: str) -> bytes:
    """What `text` holds under `passw`, padding and all: OFB reads what it writes."""
    data = base64.b64decode(text)
    encrypt_block = crypto._rows_cipher(crypto._password_to_key(passw))
    stream = data[:16]
    out = bytearray()
    for block in crypto._iter_blocks(data[16:]):
        stream = encrypt_block(stream)
        out.extend(b ^ s for b, s in zip(block, stream, strict=False))
    return bytes(out)


def _by_rows_cut_short(passw: str, password: str) -> str:
    """A text of AES by rows for `password`, without the last four bytes of its ciphertext."""
    raw = base64.b64decode(_by_rows_text(passw, _written_by_1_2_1(password)))
    return base64.b64encode(raw[:-4]).decode("ascii")


def _standard_text(passw: str, plaintext: bytes, iv: bytes = IV) -> str:
    """`plaintext` as standard AES with no prefix writes it, with an IV of the test's own."""
    keystream = crypto._generate_keystream(crypto._password_to_key(passw), iv)
    body = b"".join(
        bytes(b ^ s for b, s in zip(block, next(keystream), strict=True))
        for block in crypto._iter_blocks(plaintext)
    )
    return base64.b64encode(iv + body).decode("ascii")


def _v2_text(passw: str, plaintext: bytes, iv: bytes = IV) -> str:
    """`plaintext` as the newest format writes it, with a salt and an IV of the test's own."""
    salt = b"s" * crypto._KDF_SALT_BYTES
    keystream = crypto._generate_keystream(crypto._derive_key(passw.encode(), salt), iv)
    body = b"".join(
        bytes(b ^ s for b, s in zip(block, next(keystream), strict=True))
        for block in crypto._iter_blocks(plaintext)
    )
    return crypto._KDF_PREFIX + base64.b64encode(salt + iv + body).decode("ascii")


def _written_by_1_2_1(text: str) -> bytes:
    """The plaintext GCM 1.2.1 and the builds of 2025-11 encrypted: the UTF-8, whole padding."""
    return crypto._pkcs7_pad(text.encode())


def _written_by_1_2_0(text: str) -> bytes:
    """The plaintext GCM 1.2.0 encrypted: `k` characters of the value `k` after the text, `k` being
    16 less its characters mod 16, the UTF-8 of all of it, and the last block padded again by
    what it lacked, where it lacked any."""
    pad = 16 - len(text) % 16
    body = (text + chr(pad) * pad).encode()
    lacking = -len(body) % 16
    return body + bytes([lacking]) * lacking


def _read_back_by_1_2_0(plaintext: bytes) -> str:
    """What GCM 1.2.0 returned for `plaintext`: it dropped as many bytes as the last one says, and
    took each of the rest for a Latin-1 character."""
    return plaintext[: -plaintext[-1]].decode("latin-1")


def _read_back_by_1_2_1(plaintext: bytes) -> str:
    """What GCM 1.2.1 returned for `plaintext`: the same bytes, taken for UTF-8."""
    return plaintext[: -plaintext[-1]].decode()


def _ok_in_the_hosts_dialog(held: str) -> str:
    """What the host dialog saved for the password it showed: `Whost.on_okbutton1_clicked` of
    6f77fb1, 1a46e26 and 7c3a1a7 all read `password = self.txtPass.get_text().strip()`."""
    return held.strip()


_WRITERS = {"0": _written_by_1_2_0, "1": _written_by_1_2_1}
_READERS = {"0": _read_back_by_1_2_0, "1": _read_back_by_1_2_1}


def _saved(password: str, first: str, steps: str = "") -> tuple[bytes, str]:
    """What an old GCM last encrypted for `password`, and the password it held then.

    `first` is the version that saved it first, "0" for GCM 1.2.0 and "1" for 1.2.1 and the builds
    before pyaes. Each of `steps` is what happened after: "0" or "1", a start of that version,
    which reads the password back from its own text and saves what it read at its close, or "E",
    OK in the host dialog of the version that runs, which saves what the dialog showed.
    """
    version = first
    held = password
    plaintext = _WRITERS[version](held)
    for step in steps:
        if step == "E":
            held = _ok_in_the_hosts_dialog(held)
        else:
            version = step
            held = _READERS[version](plaintext)
        plaintext = _WRITERS[version](held)
    return plaintext, held


def _reading(passw: str, text: str, legacy: bool = False) -> str | None:
    """What `decrypt` reads of `text`, or None where it refuses."""
    try:
        return crypto.decrypt(passw, text, legacy=legacy)
    except crypto.DecryptionError:
        return None


def _taken_for(plaintext: bytes) -> str | None:
    """What `_read_by_rows` takes `plaintext`, once decrypted, for: the password, or None where it
    refuses, as `decrypt` does by what it raises."""
    try:
        return crypto._typed_text(crypto._pkcs7_unpad(plaintext))
    except (crypto.DecryptionError, UnicodeError):
        return None


class Golden(NamedTuple):
    """A table of golden texts and how they were made: see `_saved`."""

    texts: tuple[tuple[str, str], ...]
    first: str
    steps: str
    unread: frozenset[str]


# Each table with the passwords of it that the rule leaves unread: a password with a control
# character in it, a tab, and the sixteen `ñ` that 1.2.0 read back as `Ã±` sixteen times, which
# nothing tells from a password typed so.
GOLDEN = {
    "1.2.0": Golden(WRITTEN_BY_1_2_0, "0", "", frozenset({TAB})),
    "1.2.1": Golden(WRITTEN_BY_1_2_1, "1", "", frozenset({TAB})),
    "the last build before pyaes": Golden(
        WRITTEN_BY_THE_LAST_BUILD_BEFORE_PYAES, "1", "", frozenset({TAB})
    ),
    "1.2.0 saved again": Golden(SAVED_AGAIN_BY_1_2_0, "0", "0", frozenset({SIXTEEN_N})),
    "1.2.0 saved twice": Golden(SAVED_TWICE_BY_1_2_0, "0", "00", frozenset({SIXTEEN_N})),
    "1.2.1 after 1.2.0": Golden(SAVED_BY_1_2_1_AFTER_1_2_0, "0", "1", frozenset()),
}

# How each password of SAVED_THROUGH_THE_DIALOG came to its text, as its comments say: `_saved`'s
# `first` and `steps`.
DIALOG_STEPS = {
    "città": ("0", "0E"),
    "là": ("1", "0E"),
    "drogą": ("0", "0E"),
    "señor": ("1", "01E"),
    "perché": ("0", "0E1E"),
}

EVERY_GOLDEN_TEXT = {
    **{name: table.texts for name, table in GOLDEN.items()},
    "through the host dialog": SAVED_THROUGH_THE_DIALOG,
}


@pytest.mark.parametrize("table", GOLDEN)
def test_the_model_writes_what_the_original_code_wrote(table: str) -> None:
    """So that a test built on the model is about the original code's texts, not the model's."""
    golden = GOLDEN[table]

    for password, text in golden.texts:
        plaintext, _held = _saved(password, golden.first, golden.steps)
        assert _by_rows_plaintext(OLD_PASSPHRASE, text) == plaintext, password


def test_the_model_of_the_hosts_dialog_writes_what_the_original_code_wrote() -> None:
    for password, text in SAVED_THROUGH_THE_DIALOG:
        first, steps = DIALOG_STEPS[password]
        plaintext, _held = _saved(password, first, steps)
        assert _by_rows_plaintext(OLD_PASSPHRASE, text) == plaintext, password


@pytest.mark.parametrize("table", GOLDEN)
def test_a_password_saved_by_gcm_1_2_0_or_1_2_1_is_read_as_typed(table: str) -> None:
    """Each is the password typed, bar the two kinds the rule keeps unread and names."""
    golden = GOLDEN[table]

    read = {password: _reading(OLD_PASSPHRASE, text) for password, text in golden.texts}

    assert read == {
        password: None if password in golden.unread else password
        for password, _text in golden.texts
    }


def test_a_password_saved_through_the_hosts_dialog_is_kept_and_named() -> None:
    """The dialog's OK saves the password it shows, `get_text().strip()` in 6f77fb1, 1a46e26 and
    7c3a1a7 alike. Shown after a start of 1.2.0, a password with a letter outside ASCII is UTF-8
    taken for Latin-1 text, and `strip` takes a last U+00A0 or U+0085 off it: `città` was saved as
    `cittÃ`, which nothing tells from a password typed so."""
    read = {password: _reading(OLD_PASSPHRASE, text) for password, text in SAVED_THROUGH_THE_DIALOG}

    assert read == dict.fromkeys(DIALOG_STEPS)


def _refuse(_passw: str, _string: str) -> str:
    raise crypto.DecryptionError


@pytest.mark.parametrize("table", EVERY_GOLDEN_TEXT)
def test_each_golden_text_was_unread_before_aes_by_rows_was_read(
    table: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Standard AES refuses every one of them: `decrypt` raised for each before this change."""
    monkeypatch.setattr(crypto, "_read_by_rows", _refuse)

    read = {password: _reading(OLD_PASSPHRASE, text) for password, text in EVERY_GOLDEN_TEXT[table]}

    assert read == dict.fromkeys(password for password, _text in EVERY_GOLDEN_TEXT[table])


# -- the sweep: a password of any length and shape, at every start --------------------------------

SHAPES = ("p", "ñ", "€", "😀", "ñ€", "à", "ą")


def _sweep() -> list[str]:
    """Passwords of 1 to 49 characters: `p` alone, and each of SHAPES at the start, the middle and
    the end of a run of `p`. A shape of two characters is cut to one in a password of one.

    `à` and `ą` are the letters whose UTF-8 ends in a byte that `strip` takes off, once read as
    Latin-1.
    """
    passwords: dict[str, None] = {}
    for length in range(1, 50):
        for shape in SHAPES:
            letters = shape[:length]
            rest = length - len(letters)
            for at in (0, rest // 2, rest):
                passwords["p" * at + letters + "p" * (rest - at)] = None
    return list(passwords)


def test_a_password_of_any_length_and_shape_is_read_as_typed_at_every_start() -> None:
    """GCM 1.2.0 put a layer of padding on a password with a letter outside ASCII at every start
    (`_held_text`), so a start past the fifth proves that the layers come off at any depth. Read
    as typed: its first text and the five it saved after a start each, and GCM 1.2.1's own. Cut
    lengths, not starts, to make this quicker."""
    chains = [("0", "0" * starts) for starts in range(6)] + [("1", "")]
    not_typed = []
    for password in _sweep():
        for first, steps in chains:
            text = _by_rows_text(OLD_PASSPHRASE, _saved(password, first, steps)[0])
            if _reading(OLD_PASSPHRASE, text) != password:
                not_typed.append((password, first, steps))

    assert not_typed == []


def test_no_chain_of_starts_and_dialog_oks_is_read_as_another_password() -> None:
    """Starts of either version, and OK in the host dialog of the one that runs, in any order, up
    to three of them, after the first save of either: what is read is the password typed, or
    nothing at all. Through the rule alone (`_taken_for`), as the cipher has tests of its own."""
    other = []
    for password in _sweep():
        for first in "01":
            for count in range(4):
                for steps in itertools.product("01E", repeat=count):
                    plaintext, _held = _saved(password, first, "".join(steps))
                    taken = _taken_for(plaintext)
                    if taken not in (None, password):
                        other.append((password, first, "".join(steps), taken))

    assert other == []


# -- the small functions of the reader of AES by rows --------------------------------------------


@pytest.mark.parametrize("char", ["\x00", "\x1f", "\x7f", "\x80", "\x9f"])
def test_the_c0_controls_delete_and_the_c1_controls_are_control_characters(char: str) -> None:
    assert crypto._has_control(char)


@pytest.mark.parametrize("char", [" ", "~", "\xa0", "ñ"])
def test_the_characters_beside_those_ranges_are_not(char: str) -> None:
    assert not crypto._has_control(char)


@pytest.mark.parametrize("text", ["Ã±", "Ã©", "ß§", "cittÃ", "lÃ", "drogÄ", "Ã"])
def test_utf8_read_as_latin_1_is_mojibake_as_it_is_or_with_its_last_byte_cut_off(
    text: str,
) -> None:
    assert crypto._is_mojibake(text)


@pytest.mark.parametrize("text", ["señor", "contraseña", "€", "città", "abc"])
def test_a_text_that_is_not_utf8_read_as_latin_1_is_not_mojibake(text: str) -> None:
    assert not crypto._is_mojibake(text)


def test_only_a_text_that_reads_as_utf8_whole_is_utf8_read_as_latin_1() -> None:
    assert crypto._is_utf8_read_as_latin_1("Ã±")
    for text in ("cittÃ", "€", "señor"):
        assert not crypto._is_utf8_read_as_latin_1(text), text


def test_a_layer_of_padding_comes_off_what_1_2_0_wrote() -> None:
    assert crypto._layer_text("contraseña".encode() + bytes([6]) * 6) == "contraseña"


LAYERS_THAT_ARE_NOT_1_2_0S = {
    "a tail that is not all `k`": "contraseña".encode() + bytes([5, 6, 6, 6, 6, 6]),
    "a last byte of 0": b"abc\x00",
    "a last byte of 17": b"a" * 16 + bytes([17]) * 17,
    "one character too many": "contraseñaa".encode() + bytes([6]) * 6,
    "one character too few": b"contrasea" + bytes([6]) * 6,
    "whole blocks": b"abc" + b"\r" * 13,
}


@pytest.mark.parametrize(
    "body", LAYERS_THAT_ARE_NOT_1_2_0S.values(), ids=list(LAYERS_THAT_ARE_NOT_1_2_0S)
)
def test_a_body_that_is_not_what_1_2_0_wrote_has_no_layer_of_padding(body: bytes) -> None:
    with pytest.raises(crypto.DecryptionError):
        crypto._layer_text(body)


def test_a_layer_that_is_not_utf8_is_refused_as_a_unicode_error() -> None:
    """Which `decrypt` refuses as well: it takes any error of the reader for no password."""
    with pytest.raises(UnicodeDecodeError):
        crypto._layer_text(b"\xff" + bytes([14]) * 14)


@pytest.mark.parametrize("text", ["ñ" * 16, "ñ" * 16 + "a" * 3])
def test_a_text_that_has_lost_its_padding_is_the_text_where_it_could_have_in_1_2_0(
    text: str,
) -> None:
    """It has a letter outside ASCII, and bytes beyond its characters that are a multiple of 16:
    the padding of the block it ended in is all that 1.2.0 would have left off it."""
    assert crypto._held_text(text.encode()) == text


@pytest.mark.parametrize("body", [b"tab\tinside", "ñ".encode() * 3, "ñ".encode() * 8])
def test_a_text_that_could_not_have_lost_its_padding_that_way_is_refused(body: bytes) -> None:
    """A text of ASCII alone would be taken for itself again, for ever; and bytes beyond its
    characters that are 3 or 8 are not whole blocks of padding."""
    with pytest.raises(crypto.DecryptionError):
        crypto._held_text(body)


@pytest.mark.parametrize(
    ("body", "password"),
    [
        ("città".encode(), "città"),
        ("señor".encode(), "señor"),
        ("€uro".encode(), "€uro"),
        (b"p" * 20, "p" * 20),
        ("contraseña".encode() + bytes([6]) * 6, "contraseña"),
    ],
    ids=["città", "señor", "€uro", "ASCII", "contraseña under one layer"],
)
def test_a_text_that_is_not_utf8_read_as_latin_1_is_the_password(
    body: bytes, password: str
) -> None:
    assert crypto._typed_text(body) == password


MOJIBAKE_THAT_IS_REFUSED = {
    "`Ã±` before a letter outside ASCII, 1.2.1": "Spaß§12".encode(),
    "`Ã±` four times": ("Ã±" * 4).encode(),
    "`Ã±` sixteen times": ("Ã±" * 16).encode(),
    "`Ã©` eight times, and two letters": ("Ã©" * 8 + "ab").encode(),
    "`città` with its last byte cut off": "cittÃ".encode(),
    "`là` with its last byte cut off": "lÃ".encode(),
    "`drogą` with its last byte cut off": "drogÄ".encode(),
    "a layer of padding that is not 1.2.0's": ("contraseÃ±a" + "\x06" * 6).encode(),
}


@pytest.mark.parametrize(
    "body", MOJIBAKE_THAT_IS_REFUSED.values(), ids=list(MOJIBAKE_THAT_IS_REFUSED)
)
def test_a_text_that_is_utf8_read_as_latin_1_is_not_the_password(body: bytes) -> None:
    with pytest.raises(crypto.DecryptionError):
        crypto._typed_text(body)


@pytest.mark.parametrize("password", ["Spaß§12", "contraseÃ±a"])
def test_what_1_2_0_wrote_for_a_text_of_mojibake_is_refused_once_its_layer_is_off(
    password: str,
) -> None:
    """The layer is exactly what 1.2.0 wrote, and the text under it is `Spaß§12` or `contraseÃ±a`
    as 1.2.0 read it back from another GCM's: not the password someone typed."""
    with pytest.raises(crypto.DecryptionError):
        crypto._typed_text(crypto._pkcs7_unpad(_written_by_1_2_0(password)))


def test_a_layer_that_is_not_latin_1_or_not_utf8_is_refused_as_a_unicode_error() -> None:
    """A password with a tab and `€` has a layer of padding, and a control character that sends
    it back for another, as Latin-1 bytes, which `€` is not. One with a tab and `ñ` has the
    layer too, and then bytes that are not UTF-8."""
    with pytest.raises(UnicodeEncodeError):
        crypto._typed_text(crypto._pkcs7_unpad(_written_by_1_2_0("tab\t€")))
    with pytest.raises(UnicodeDecodeError):
        crypto._typed_text(crypto._pkcs7_unpad(_written_by_1_2_0("tab\tñ")))


# -- the cipher ----------------------------------------------------------------------------------


@pytest.mark.parametrize(("secret", "block", "encrypted"), CIPHER_VECTORS)
def test_the_cipher_of_aes_by_rows_gives_what_the_original_gave(
    secret: str, block: str, encrypted: str
) -> None:
    key = crypto._password_to_key(secret)
    # `pyaes` keeps its round keys as signed words, so the mask in `_rows_cipher` is tested here.
    assert any(word < 0 for words in pyaes.AES(key)._Ke for word in words)

    assert crypto._rows_cipher(key)(bytes.fromhex(block)).hex() == encrypted


def test_a_block_turned_over_twice_is_the_block() -> None:
    block = bytes(range(16))

    assert crypto._transposed(block) == bytes(
        [0, 4, 8, 12, 1, 5, 9, 13, 2, 6, 10, 14, 3, 7, 11, 15]
    )
    assert crypto._transposed(crypto._transposed(block)) == block


def test_pyaes_keeps_its_round_keys_as_the_cipher_of_aes_by_rows_takes_them() -> None:
    """15 rounds of four words for a key of 32 bytes, as `_rows_cipher` turns them: a `pyaes`
    that changes how it keeps them breaks the cipher, and this test says so first."""
    rounds = pyaes.AES(bytes(32))._Ke

    assert len(rounds) == 15
    assert all(len(words) == 4 and all(isinstance(word, int) for word in words) for words in rounds)


# -- the order in which `decrypt` reads a text -----------------------------------------------------


def _flipped(text: str) -> str:
    """`text` of the newest format with the last bit of its last byte flipped, after its salt."""
    raw = bytearray(base64.b64decode(text.removeprefix(crypto._KDF_PREFIX)))
    raw[-1] ^= 1
    return crypto._KDF_PREFIX + base64.b64encode(bytes(raw)).decode("ascii")


@pytest.fixture
def rows_reader_calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, str]]:
    """`_read_by_rows` replaced by a refusal that records each text it is asked to read: an
    assertion raised inside it would be swallowed by `decrypt`'s `suppress`."""
    calls: list[tuple[str, str]] = []

    def refuse_and_record(passw: str, string: str) -> str:
        calls.append((passw, string))
        raise crypto.DecryptionError

    monkeypatch.setattr(crypto, "_read_by_rows", refuse_and_record)
    return calls


@pytest.mark.parametrize(
    ("passw", "make_text", "legacy", "reads"),
    [
        pytest.param(
            "pw", lambda: _legacy_ciphertext("pw", "secret"), False, "secret", id="standard AES"
        ),
        pytest.param("pw", lambda: crypto.encrypt("pw", "secret"), False, "secret", id="v2$"),
        pytest.param(
            "another", lambda: crypto.encrypt("pw", "secret"), False, None, id="v2$, another key"
        ),
        pytest.param(
            "pw", lambda: _flipped(crypto.encrypt("pw", "secret")), False, None, id="v2$, damaged"
        ),
        pytest.param("pw", lambda: crypto.encrypt_old("pw", "value"), True, "value", id="XOR"),
        pytest.param(
            "",
            lambda: _by_rows_text("", _written_by_1_2_1("secret")),
            True,
            None,
            id="XOR, refused for its key",
        ),
    ],
)
def test_the_reader_of_aes_by_rows_never_sees_a_text_of_another_format(
    passw: str,
    make_text: Callable[[], str],
    legacy: bool,
    reads: str | None,
    rows_reader_calls: list[tuple[str, str]],
) -> None:
    """Neither `v2$`, read or refused, nor XOR under `legacy`: the last with a key that XOR
    refuses, since with another it reads whatever it is given and never reaches the fallback."""
    assert _reading(passw, make_text(), legacy) == reads
    assert rows_reader_calls == []


@pytest.mark.parametrize(
    "error",
    [
        crypto.DecryptionError(),
        UnicodeDecodeError("utf-8", b"secret", 0, 1, "invalid start byte"),
        ValueError("secret"),
    ],
    ids=["a refusal", "a Unicode error that holds bytes", "any other error"],
)
def test_a_text_that_standard_aes_refuses_goes_once_to_the_reader_of_aes_by_rows(
    error: Exception, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[tuple[str, str]] = []

    def raise_the_error(passw: str, string: str) -> str:
        calls.append((passw, string))
        raise error

    monkeypatch.setattr(crypto, "_read_by_rows", raise_the_error)
    text = _by_rows_text("pw", _written_by_1_2_1("secret"))

    with pytest.raises(crypto.DecryptionError) as caught:
        crypto.decrypt("pw", text)

    assert calls == [("pw", text)]
    refusal = caught.value
    assert (refusal.args, refusal.__cause__, refusal.__context__) == ((), None, None)


def test_a_text_that_both_readers_read_is_read_by_standard_aes() -> None:
    """The one the other reads, by chance, as another password: a reading that stands is not for
    the new reader to change, and nothing tells the two readings apart."""
    assert crypto.decrypt(OLD_PASSPHRASE, DOUBTFUL) == "secret"
    assert crypto._read_by_rows(OLD_PASSPHRASE, DOUBTFUL) == DOUBTFUL_BY_ROWS


@pytest.mark.parametrize(
    "plaintext",
    [b"0123456789abcdef\x01", b"0123456789abc\x03\x04\x03"],
    ids=["a last block of one byte", "a wrong byte in the padding"],
)
def test_a_text_of_aes_by_rows_is_read_only_in_whole_blocks_and_with_every_padding_byte(
    plaintext: bytes,
) -> None:
    with pytest.raises(crypto.DecryptionError):
        crypto.decrypt(OLD_PASSPHRASE, _by_rows_text(OLD_PASSPHRASE, plaintext))


def test_the_same_texts_with_whole_padding_are_read() -> None:
    """So the texts above fail for their padding, and not for how they are made."""
    padded = [b"0123456789abc\x03\x03\x03", b"0123456789abcdef" + bytes([16]) * 16]

    read = [_reading(OLD_PASSPHRASE, _by_rows_text(OLD_PASSPHRASE, each)) for each in padded]

    assert read == ["0123456789abc", "0123456789abcdef"]


# -- what `decrypt` read before, it reads as it did ----------------------------------------------


def _before_650(passw: str, string: str, legacy: bool) -> str:
    """`decrypt` as it was before AES by rows was read, from the module's own primitives: XOR where
    `legacy`, else the newest format by its prefix and standard AES by none. Raises
    `DecryptionError` for what it cannot read."""
    if not string:
        return ""
    try:
        if legacy:
            return crypto.decrypt_old(passw, string)
        if crypto.is_marked(string):
            data = base64.b64decode(string[len(crypto._KDF_PREFIX) :])
            if len(data) <= 32:
                raise crypto.DecryptionError
            salt, iv, ciphertext = data[:16], data[16:32], data[32:]
            key = crypto._derive_key(passw.encode(), salt)
        else:
            data = base64.b64decode(string)
            if len(data) <= 16:
                raise crypto.DecryptionError
            iv, ciphertext = data[:16], data[16:]
            key = crypto._password_to_key(passw)
        keystream = crypto._generate_keystream(key, iv)
        plaintext = b"".join(
            bytes(b ^ s for b, s in zip(block, next(keystream), strict=True))
            for block in crypto._iter_blocks(ciphertext)
        )
        return crypto._pkcs7_unpad(plaintext).decode()
    except Exception:
        raise crypto.DecryptionError from None


def _reading_before_650(passw: str, string: str, legacy: bool) -> str | None:
    try:
        return _before_650(passw, string, legacy)
    except crypto.DecryptionError:
        return None


def _damaged(text: str, rng: random.Random) -> list[str]:
    """`text` with a bit flipped, and `text` cut short: after the salt of the newest format, so
    that no key is derived a second time."""
    prefix = crypto._KDF_PREFIX if crypto.is_marked(text) else ""
    try:
        raw = base64.b64decode(text.removeprefix(prefix), validate=True)
    except ValueError:
        return []
    keep = crypto._KDF_SALT_BYTES if prefix else 0
    if len(raw) <= keep:
        return []
    flipped = bytearray(raw)
    flipped[rng.randrange(keep, len(raw))] ^= 1 << rng.randrange(8)
    cut = raw[: rng.randrange(keep, len(raw))]
    return [prefix + base64.b64encode(each).decode("ascii") for each in (bytes(flipped), cut)]


def _corpus() -> list[str]:
    """Texts of the newest format, of standard AES with no prefix, of XOR, and junk, whole, with a
    bit flipped and cut short. Seeded, so that it is the same every run."""
    rng = random.Random(650)
    texts = ["", "not base64!", crypto._KDF_PREFIX, crypto._KDF_PREFIX + "not base64!"]
    for password in ("", "x", "secret", "señor", "p" * 15, "p" * 16, "p" * 40):
        plaintext = crypto._pkcs7_pad(password.encode())
        texts += [
            _v2_text("pw", plaintext, rng.randbytes(16)),
            _standard_text("pw", plaintext, rng.randbytes(16)),
            crypto.encrypt_old("pw", password),
            base64.b64encode(rng.randbytes(len(plaintext) + 16)).decode("ascii"),
        ]
    return texts + [each for text in texts for each in _damaged(text, rng)]


def test_decrypt_reads_what_it_read_before_and_refuses_what_it_refused() -> None:
    """In the right key, another and none, with `legacy` and without: a reading is the same, and
    so is a refusal. A text of the other cipher is read now, which no text here is."""
    different = [
        (passw, legacy, text)
        for text in _corpus()
        for passw in ("pw", "another", "")
        for legacy in (False, True)
        if _reading(passw, text, legacy) != _reading_before_650(passw, text, legacy)
    ]

    assert different == []


@pytest.mark.parametrize("writer", ["standard AES", "AES by rows"])
def test_a_text_read_with_another_key_is_never_taken_for_a_password(writer: str) -> None:
    """The reading of another key is random bytes, and the whole padding passes now and then, 1 in
    255, and UTF-8 on top of it 1 in 1.5 million for a block: counted. 2,000 seeded texts of one
    block and of two, each read with a key of its own."""
    rng = random.Random(650)
    write = _standard_text if writer == "standard AES" else _by_rows_text
    taken = []
    for _case in range(2000):
        plaintext = crypto._pkcs7_pad(rng.randbytes(rng.randrange(0, 32)))
        text = write("pw", plaintext, rng.randbytes(16))
        wrong = f"not-pw-{rng.getrandbits(32)}"
        if _reading(wrong, text) is not None:
            taken.append((wrong, text))

    assert taken == []

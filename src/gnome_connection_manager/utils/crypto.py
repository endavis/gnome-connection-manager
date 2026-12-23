"""Password encryption for stored host entries.

AES in OFB mode over a PBKDF2-stretched key, with the pre-v2 formats kept readable: a
bare-SHA-256 key (no `_KDF_PREFIX`) and, before that, a repeating-key XOR. Neither
legacy format is written any more, only read, and both have to keep working -- the
passwords already in a user's gcm.conf were written with them.

A text `decrypt` cannot read raises `DecryptionError` rather than come back as "", which
is what no password reads as (#598). The exception is XOR under another key: nothing in
that format tells its reading from a password.

Pure by design. Nothing here reads configuration, touches a widget or does I/O, so it
is tested directly rather than through the `gi` stub in tests/conftest.py. That
matters more here than elsewhere: the stub once hid the legacy XOR path failing
outright on Python 3 (#141).

`app.py` owns what is left out: the key file, the passphrase it holds, and the
`conf.VERSION` check that decides whether a value of gcm.conf is legacy. That number is of
the gcm.conf GCM started from, so it says nothing of an export, whose own texts do:
`export_is_legacy` reads its `[gcm]` text, and `is_marked` tells a host's text of the newest
format from the others (#601).
"""

from __future__ import annotations

import base64
import contextlib
import functools
import hashlib
import logging
import operator
import os

import pyaes

logger = logging.getLogger("gnome_connection_manager")


class DecryptionError(Exception):
    """A stored text that cannot be decrypted: damaged, or encrypted with another key (#598).

    No message, cause or context, as each could quote the text or what it decrypted to: a
    UnicodeDecodeError holds all of it. And not a ValueError, so that no handler meant for a
    malformed option swallows it.
    """


def xor(pw: str | bytes, data: str | bytes) -> bytes:
    """XOR `data` against a repeating `pw`, one byte at a time.

    Bytes rather than characters, because that is what the Python 2 original did and
    what the ciphertext in old configs was produced with: there `str` was `bytes`, so
    `ord`/`chr` walked octets. Running the same loop over Python 3 `str` indices XORs
    code points instead, which reads those files wrongly -- and raised outright once
    `base64.b64decode` started handing back `bytes` (#141).
    """
    key = pw.encode("utf-8") if isinstance(pw, str) else pw
    payload = data.encode("utf-8") if isinstance(data, str) else data
    if not key:
        # The Python 2 loop raised IndexError here. Reachable when the key file is
        # unreadable, since get_password() then returns "". Refuse rather than hand
        # back the payload unchanged.
        raise ValueError("empty key")
    return bytes(operator.xor(byte, key[i % len(key)]) for i, byte in enumerate(payload))


def encrypt_old(passw: str, string: str) -> str:
    """Encrypt a string using XOR (legacy method)."""
    try:
        return base64.b64encode(xor(passw, string)).decode("ascii")
    except (ValueError, TypeError, UnicodeError):
        logger.exception("Legacy encryption error")  # pragma: no mutate -- log text alone
        return ""


def decrypt_old(passw: str, string: str) -> str:
    """Decrypt a string using XOR (legacy method).

    Raises for what it can see: `ValueError` for an empty key and for a text that is not
    base64, and `DecryptionError` for one of the newest format's, whose `$` b64decode drops
    and whose rest would read as garbage: measured, a password of 16 to 31 characters did.
    `decrypt` raises `DecryptionError` for all three.
    """
    if is_marked(string):
        raise DecryptionError
    plaintext = xor(passw, base64.b64decode(string))
    try:
        return plaintext.decode("utf-8")
    except UnicodeDecodeError:
        # Written under a non-UTF-8 locale. latin1 cannot fail and gives back the
        # original octets, which beats discarding the password entirely.
        return plaintext.decode("latin1")


# Ciphertext written by this version carries this prefix. Anything without it predates
# the change and is keyed the old way -- see _password_to_key.
_KDF_PREFIX = "v2$"
_KDF_ITERATIONS = 600_000
_KDF_SALT_BYTES = 16


def is_marked(string: str) -> bool:
    """Whether a stored text is of the newest format, by its prefix.

    The prefix has a `$`, which no base64 text has, so no text of another format begins with it.
    """
    return string.startswith(_KDF_PREFIX)


# One salt per process rather than per value. The secret is identical for every host, so a
# per-value salt buys nothing against the threat here -- someone who has taken both
# gcm.conf and the key file and is brute-forcing offline -- while costing a key derivation
# per host. With 51 hosts that is five seconds of startup; with one shared salt and the
# cache below it is one derivation.
_process_salt: bytes | None = None


def _session_salt() -> bytes:
    global _process_salt
    if _process_salt is None:
        _process_salt = os.urandom(_KDF_SALT_BYTES)
    return _process_salt


@functools.lru_cache(maxsize=8)
def _derive_key(secret: bytes, salt: bytes) -> bytes:
    """Stretch the secret into an AES key.

    PBKDF2 rather than a bare digest: the secret is the key file's contents joined to the
    username, and a single SHA-256 is fast enough to brute-force at hardware speed once
    someone has the files. Cached because every host in a config shares a salt, so a load
    derives once rather than once per host.
    """
    return hashlib.pbkdf2_hmac("sha256", secret, salt, _KDF_ITERATIONS, dklen=32)


def _password_to_key(secret: str | bytes) -> bytes:
    """The pre-v2 derivation. Kept to read what earlier versions wrote.

    Deliberately unchanged: values already in gcm.conf were keyed with it, and they have to
    stay readable until they are rewritten.
    """
    if isinstance(secret, str):
        secret = secret.encode("utf-8")
    return hashlib.sha256(secret).digest()


def _pkcs7_pad(data: bytes) -> bytes:
    pad_len = 16 - (len(data) % 16)
    if pad_len == 0:
        # Never reached: 16 - n % 16 is 1 to 16 (#337).
        pad_len = 16  # pragma: no mutate
    return data + bytes([pad_len] * pad_len)


def _pkcs7_unpad(data: bytes) -> bytes:
    """`data` without its padding. Raises `DecryptionError` where it does not end in any.

    Every padding byte is checked, as nothing else tells another key's reading from a
    password, and a save wrote what it read over the stored text (#598). Measured on the
    format before `v2$`, with 100,000 wrong keys for each length: a one-block value was
    taken for a password 2,566 times in 300,000 by its last byte alone (1 in 117, 1,185 of
    them for none), at 0, 6 and 15 characters. By the whole padding, 0 times in 600,000,
    at 0, 6, 15, 16, 31 and 40.
    """
    pad_len = data[-1]
    if not 1 <= pad_len <= 16 or data[-pad_len:] != bytes([pad_len]) * pad_len:
        raise DecryptionError
    return data[:-pad_len]


def _iter_blocks(data: bytes, size: int = 16):
    for i in range(0, len(data), size):
        yield data[i : i + size]


def _generate_keystream(key: bytes, iv: bytes):
    """The keystream both AES formats use: OFB, each block the encryption of the last.

    E(IV), E(E(IV)) and so on -- not CTR, which encrypts IV, IV+1, IV+2. The two agree on
    the first block only, so a reimplementation in CTR reads a password shorter than 16
    bytes and garbles any longer one (#206). Any OFB reads it, pyaes's own
    AESModeOfOperationOFB among them, given the same key and IV. The plaintext is
    PKCS#7-padded to whole blocks first, though OFB needs no padding, so a reader has
    that to strip as well.
    """
    ecb = pyaes.AESModeOfOperationECB(key)
    stream = iv
    while True:
        stream = ecb.encrypt(stream)
        yield stream


def encrypt(passw: str, string: str) -> str:
    """Encrypt a string using AES."""
    try:
        salt = _session_salt()
        key = _derive_key(passw.encode("utf-8"), salt)
        iv = os.urandom(16)
        plaintext = _pkcs7_pad(string.encode("utf-8"))
        keystream = _generate_keystream(key, iv)
        ciphertext = bytearray()
        for block in _iter_blocks(plaintext):
            stream_block = next(keystream)
            ciphertext.extend(bytes(b ^ s for b, s in zip(block, stream_block, strict=True)))
        return _KDF_PREFIX + base64.b64encode(salt + iv + ciphertext).decode("ascii")
    except Exception:
        logger.exception("AES encryption error")  # pragma: no mutate -- log text alone
        return ""


def decrypt(passw: str, string: str, legacy: bool = False) -> str:
    """Decrypt a string using AES, or legacy XOR when `legacy` is set.

    The caller decides which: the flag stands in for `conf.VERSION == 0`, which is
    configuration and stays in app.py so that nothing here has to read it.

    An empty text is no password. One that cannot be decrypted raises DecryptionError: read
    as "", it was a password like any other, and the next save wrote it over the text (#598).
    """
    if not string:
        return ""
    # Raised past the `with`, or it would carry the error suppressed there as its context.
    with contextlib.suppress(Exception):
        if legacy:
            return decrypt_old(passw, string)
        if is_marked(string):
            data = base64.b64decode(string[len(_KDF_PREFIX) :])
            # A value with no whole block after its salt and IV has no padding either, so
            # the bound only spares a key derivation (#337).
            if len(data) <= _KDF_SALT_BYTES + 16:  # pragma: no mutate
                raise DecryptionError
            salt = data[:_KDF_SALT_BYTES]
            iv = data[_KDF_SALT_BYTES : _KDF_SALT_BYTES + 16]
            ciphertext = data[_KDF_SALT_BYTES + 16 :]
            key = _derive_key(passw.encode("utf-8"), salt)
        else:
            # Written before the prefix existed, so keyed with the bare digest. Reading it
            # is the whole point of the prefix; it is rewritten in the new form the next
            # time the config is saved.
            data = base64.b64decode(string)
            # As above: one with no whole block after its IV has no padding.
            if len(data) <= 16:  # pragma: no mutate
                raise DecryptionError
            iv, ciphertext = data[:16], data[16:]
            key = _password_to_key(passw)
        keystream = _generate_keystream(key, iv)
        plaintext = bytearray()
        for block in _iter_blocks(ciphertext):
            stream_block = next(keystream)
            plaintext.extend(bytes(b ^ s for b, s in zip(block, stream_block, strict=True)))
        return _pkcs7_unpad(bytes(plaintext)).decode("utf-8")
    raise DecryptionError


def export_is_legacy(passw: str, check: str) -> bool:
    """Whether an export is XOR's, by `check`, the text its `[gcm]` section holds.

    The export's password backwards was encrypted with the password, in the format that wrote
    the export, so each format is tried and counts only where it reads `check` as that. False
    is both of AES, which `decrypt` tells apart by the prefix, tried first; True is XOR. Not
    `conf.VERSION`, which is of the gcm.conf GCM started from and says nothing of the export
    (#601). Raises `DecryptionError` where no format does: the password is not the export's.
    """
    for legacy in (False, True):
        with contextlib.suppress(DecryptionError):
            if decrypt(passw, check, legacy=legacy) == passw[::-1]:
                return legacy
    raise DecryptionError

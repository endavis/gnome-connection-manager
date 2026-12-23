"""Password encryption for stored host entries.

AES in OFB mode over a PBKDF2-stretched key is what is written, behind the prefix `v2$`.
Three older formats are only read, and all have to keep working -- the passwords already in
a user's gcm.conf were written with them:

- standard AES with a bare-SHA-256 key and no prefix, which GCM wrote from 058bdd7, where it
  moved to `pyaes`, until the prefix;
- AES by rows with a bare-SHA-256 key and no prefix, which GCM 1.2.0, 1.2.1 and the builds of
  2025-11 before 058bdd7 wrote (#650). Their pyAES took each block's bytes by rows where the
  standard takes them by columns, so `pyaes` reads it only with each block and each round key
  turned over (`_rows_cipher`);
- a repeating-key XOR, from before AES.

`decrypt` reads a text in this order, and stops at the first reading it takes:

1. `legacy`, which stands for `conf.VERSION == 0`, is XOR alone. No AES reads that text.
2. A text with the prefix is the newest format alone. Neither older AES is tried on it, so a
   wrong key's reading of it, or a damaged text, is never taken for a password of another.
3. Any other text is read as standard AES. Where that gives a password it is the password,
   exactly as before AES by rows was read, and the by-rows reader is never tried on that text.
   (A by-rows text that standard AES takes for a password by chance is read wrongly, as it
   was: a reading that is read today is not for the new reader to change.)
4. Only where standard AES refuses a text is it read as AES by rows, and what that reads is
   taken only as the password someone typed (`_typed_text`): every padding byte there, UTF-8,
   and no control character. What is left unread is kept as stored and named, as any text
   `decrypt` cannot read is: a password with a control character in it, such as a tab, and a
   text that reads as UTF-8 read as Latin-1, `Ã±` for `ñ` (`_is_mojibake`).

GCM 1.2.0 counted a password's padding in characters, `k` of them of the value `k`, and padded
the last block again by bytes only where that was not whole blocks. It read a password with a
character of more than one byte back as Latin-1, with that padding in it, and saved that again,
so each start of it put another layer of padding on the text it held. Such a text is read as the
password typed by taking the layers off one at a time (`_held_text`), each only where it is
exactly what 1.2.0 wrote. A password that another GCM had saved, though, it read back as Latin-1
text with no padding to tell it by, and the host dialog's OK, which strips the password it
shows, saved that too, sometimes with its last byte gone: nothing tells such a text from a
password typed so, and a wrong password costs more than an unread one.

A text `decrypt` cannot read raises `DecryptionError` rather than come back as "", which
is what no password reads as (#598). The exception is XOR under another key: nothing in
that format tells its reading from a password.

Pure by design. Nothing here reads configuration, touches a widget or does I/O, so it
is tested directly rather than through the `gi` stub in tests/conftest.py. That
matters more here than elsewhere: the stub once hid the legacy XOR path failing
outright on Python 3 (#141).

`app.py` owns what is left out: the passphrase it holds, read from the key file by
`utils/keyfile.py`, and the `conf.VERSION` check that decides whether a value of gcm.conf is
legacy. That number is of the gcm.conf GCM started from, so it says nothing of an export, whose
own texts do: `export_is_legacy` reads its `[gcm]` text, and `is_marked` tells a host's text of
the newest format from the others (#601).
"""

from __future__ import annotations

import base64
import codecs
import contextlib
import functools
import hashlib
import logging
import operator
import os
from typing import TYPE_CHECKING

import pyaes

if TYPE_CHECKING:
    from collections.abc import Callable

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
    """The keystream both standard AES formats use: OFB, each block the encryption of the last.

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


def _transposed(block: bytes) -> bytes:
    """A block's 4x4 state turned over its diagonal: by rows as the old cipher held it, or by
    columns as the standard does. Its own inverse."""
    return block[0::4] + block[1::4] + block[2::4] + block[3::4]


@functools.lru_cache(maxsize=8)
def _rows_cipher(key: bytes) -> Callable[[bytes], bytes]:
    """The block cipher of AES by rows under `key`, as `pyaes` with each round key turned (#650).

    The bundled pyAES of GCM 1.2.0, 1.2.1 and the builds before 058bdd7 laid a block's 16 bytes
    in its state by rows, and took each 16 bytes of the key schedule the same way, where the
    standard lays them by columns. Its result is the standard's for a block and round keys
    turned over, turned back. `_Ke` is `pyaes`'s own, a list of rounds of four words; that it
    still is, is a test of tests/test_crypto.py. Cached, as every host of a config shares the key.
    """
    aes = pyaes.AES(key)
    for number, words in enumerate(aes._Ke):
        turned = _transposed(b"".join((word & 0xFFFFFFFF).to_bytes(4, "big") for word in words))
        aes._Ke[number] = [int.from_bytes(turned[i : i + 4], "big") for i in range(0, 16, 4)]

    def encrypt_block(block: bytes) -> bytes:
        return _transposed(bytes(aes.encrypt(_transposed(block))))

    return encrypt_block


def _has_control(text: str) -> bool:
    """Whether `text` has a control character: U+0000 to U+001F, or U+007F to U+009F."""
    return any(char < " " or "\x7f" <= char <= "\x9f" for char in text)


def _latin_1_bytes(text: str) -> bytes:
    """`text` as the bytes of its Latin-1 characters; `UnicodeEncodeError` for one that is not."""
    return codecs.latin_1_encode(text)[0]


def _is_utf8_read_as_latin_1(text: str) -> bool:
    """Whether every character of `text` is Latin-1 and the bytes they stand for are UTF-8 for
    another text."""
    try:
        return _latin_1_bytes(text).decode() != text
    except ValueError:
        return False


def _is_mojibake(text: str) -> bool:
    """Whether `text` is UTF-8 read as Latin-1, or was until its last byte was cut off.

    GCM 1.2.0 read a password with a letter outside ASCII back so, `ñ` as `Ã±`, and the host
    dialog's OK saved it as shown after `str.strip`, which takes off a last character that is
    U+0085 or U+00A0: `à`, read back as `Ã` and U+00A0, was saved as `Ã`. Either completes the
    same sequences, as any continuation byte does, so the text with U+00A0 put back is tried.
    """
    return _is_utf8_read_as_latin_1(text) or _is_utf8_read_as_latin_1(text + "\xa0")


def _layer_text(body: bytes) -> str:
    """The text GCM 1.2.0 meant by `body`, once the padding it counted in characters is off (#650).

    It put `k` characters of the value `k` after a text, `k` being 16 less its characters mod 16,
    wrote the UTF-8 of all of it, and padded the last block again only where that was not whole
    blocks. So a `body` that still has those `k` bytes is not a whole number of blocks. Raises
    `DecryptionError` unless `body` is exactly what it wrote, and `UnicodeDecodeError` where what
    is before the padding is not UTF-8.
    """
    count = body[-1]
    if not len(body) % 16 or body[-count:] != bytes([count]) * count:
        raise DecryptionError
    text = body[:-count].decode()
    if 16 - len(text) % 16 != count:
        raise DecryptionError
    return text


def _held_text(body: bytes) -> str:
    """The text GCM 1.2.0 held for `body`, one layer of its padding off (#650).

    Where the padding is on, `_layer_text` takes it off. Where it is not, it went with the
    block's padding, which needs the text to have letters outside ASCII and bytes beyond its
    characters a multiple of 16: then `body` is the text. A text of ASCII alone has no layer
    that the padding could have left, and would only be taken for itself again.
    """
    try:
        return _layer_text(body)
    except DecryptionError:
        text = body.decode()
        if text.isascii() or (len(body) - len(text)) % 16:
            raise
        return text


def _typed_text(body: bytes) -> str:
    """The password typed, from `body`: what a by-rows text holds, its padding off (#650).

    GCM 1.2.1 and the builds wrote the password's UTF-8 and nothing else, so with no control
    character `body` is the password. GCM 1.2.0 wrote padding of its own after it, and what it had
    read back from its own text at every start: with a control character `body` is read only as it
    wrote it, each layer of padding taken off by `_held_text` down to a text with no control
    character. Either way a text that `_is_mojibake` is refused, as nothing tells it from the
    reading 1.2.0 gave of a password that another GCM had saved. Raises `DecryptionError` where
    `body` is none of these, and a `UnicodeError` where it is not UTF-8 or a layer is not Latin-1.
    """
    text = body.decode()
    if _has_control(text):
        text = _held_text(body)
        # Each pass makes the text shorter, by its padding or by UTF-8 taken from Latin-1 bytes.
        while _has_control(text):
            text = _held_text(_latin_1_bytes(text))
    if _is_mojibake(text):
        raise DecryptionError
    return text


def _read_by_rows(passw: str, string: str) -> str:
    """`string`, a text of AES by rows, as the password someone typed (#650).

    An IV and whole blocks, as every writer made them. Every padding byte is checked, and what
    stands for a password has no control character and is not mojibake: where a text is read
    with another key or is damaged, by this cipher or the standard, its bytes are random and
    pass those by chance far less often than the padding alone does. Raises `DecryptionError`
    where it will not take the reading for a password. Only `decrypt` calls it, inside
    `contextlib.suppress`: what else it raises, a `UnicodeDecodeError` among it, holds the bytes
    it was reading.
    """
    data = base64.b64decode(string)
    # As for standard AES: no whole block after the IV is no padding either, and a last block
    # that is short fails the `zip` below.
    if len(data) <= 16:  # pragma: no mutate
        raise DecryptionError
    encrypt_block = _rows_cipher(_password_to_key(passw))
    stream = data[:16]
    plaintext = bytearray()
    for block in _iter_blocks(data[16:]):
        stream = encrypt_block(stream)
        plaintext.extend(bytes(b ^ s for b, s in zip(block, stream, strict=True)))
    return _typed_text(_pkcs7_unpad(bytes(plaintext)))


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
    The module's docstring says in what order the formats are tried, and which texts the reader
    of AES by rows never sees (#650).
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
    # Standard AES refused it. Only a text with no prefix, and not XOR's by `legacy`, goes on to be
    # read as AES by rows; the module's docstring says why in this order (#650).
    if not legacy and not is_marked(string):
        with contextlib.suppress(Exception):
            return _read_by_rows(passw, string)
    raise DecryptionError


def export_is_legacy(passw: str, check: str) -> bool:
    """Whether an export is XOR's, by `check`, the text its `[gcm]` section holds.

    The export's password backwards was encrypted with the password, in the format that wrote
    the export, so each format is tried and counts only where it reads `check` as that. False
    is any of the three AES, which `decrypt` tells apart by the prefix and by which reads it,
    tried first; True is XOR. Not `conf.VERSION`, which is of the gcm.conf GCM started from and
    says nothing of the export (#601). Raises `DecryptionError` where no format does: the
    password is not the export's.
    """
    for legacy in (False, True):
        with contextlib.suppress(DecryptionError):
            if decrypt(passw, check, legacy=legacy) == passw[::-1]:
                return legacy
    raise DecryptionError

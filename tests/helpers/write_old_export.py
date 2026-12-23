"""Write an export as an older GCM wrote it, for tests/fixtures/exports/ (#601).

    python tests/helpers/write_old_export.py <folder> <module> <xor|aes> <out>

It imports <module> from <folder>, the unpacked tree of one commit, and calls that
commit's own `on_exportar_servidores1_activate` with its dialogs answered, so that <out>
is what that GCM wrote for the password `export-pw` and the five hosts in HOSTS. The suite
never runs it: CI's checkout of the tests has no history to take the old code from.

The seven files in tests/fixtures/exports/ were made with it. `T` is an absolute scratch
folder, and `OFF` a command that gives the code no way to a real display, as GTK is
imported though nothing is drawn:

    mkdir -p "$T/home"
    for c in 6f77fb1 1a46e26 7c3a1a7 058bdd7 4a163fe 3cc0826; do mkdir "$T/$c" && git archive "$c" | tar -x -C "$T/$c"; done
    old() { $OFF uv run env -u XDG_CONFIG_HOME HOME="$T/home" SHELL=/bin/bash LC_ALL=C.UTF-8 \\
        python tests/helpers/write_old_export.py "$@"; }
    old "$T/6f77fb1" gnome_connection_manager xor tests/fixtures/exports/xor.ini
    old "$T/6f77fb1" gnome_connection_manager aes tests/fixtures/exports/aes-6f77fb1.ini
    old "$T/1a46e26" gnome_connection_manager aes tests/fixtures/exports/aes-1a46e26.ini
    old "$T/7c3a1a7/src" gnome_connection_manager.app aes tests/fixtures/exports/aes-7c3a1a7.ini
    old "$T/058bdd7/src" gnome_connection_manager.app aes tests/fixtures/exports/aes-058bdd7.ini
    old "$T/4a163fe/src" gnome_connection_manager.app aes tests/fixtures/exports/aes-4a163fe.ini
    old "$T/3cc0826/src" gnome_connection_manager.app aes tests/fixtures/exports/v2.ini

6f77fb1 is GCM 1.2.0. Its handler exports with AES, and its `encrypt_old` is the XOR its
`decrypt` reads while `conf.VERSION` is 0, so xor.ini is that handler with `encrypt` set to
`encrypt_old`. That code was written for Python 2: `xor` is given the two names it used,
`xrange` and a `base64` that takes text, and every text goes in as the bytes Python 2 held,
one character to a byte. The XOR file has no random part, so a second run gives the same
bytes.

aes-6f77fb1.ini, aes-1a46e26.ini and aes-7c3a1a7.ini are the AES of 1.2.0, of 1.2.1 (1a46e26)
and of a build of 2025-11 before 058bdd7 (7c3a1a7): each had a pyAES of its own, which took a
block's bytes by rows, and GCM reads what they wrote now (#650). Each has IVs of its own, so a
second run gives other bytes: keep the files, which tests/test_export_import.py reads, as they
are. write_old_config.py, beside this file, writes the gcm.conf of 1.2.1 in the same way.
"""

from __future__ import annotations

import base64
import importlib
import sys
import types
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable

PASSWORD = "export-pw"

# Group, name and password of each host, in the order the export lists them.
HOSTS = (
    ("ops/prod", "web", "s3cret"),
    ("ops/prod", "db", "p" * 40),
    ("ops/prod", "block", "0123456789abcdef"),
    ("home", "nas", "contraseña"),
    ("home", "none", ""),
)


def as_python2(text: str) -> str:
    """`text` as Python 2 held it: its UTF-8 bytes, one to each character."""
    return text.encode("utf-8").decode("latin-1")


def python2_names(gcm: types.ModuleType) -> None:
    """What the XOR code of 1.2.0 used and Python 3 no longer has."""
    python2 = types.SimpleNamespace(
        b64encode=lambda text: base64.b64encode(text.encode("latin-1")).decode("ascii")
    )
    vars(gcm).update(xrange=range, base64=python2, encrypt=gcm.encrypt_old)


def make_host(
    gcm: types.ModuleType, text: Callable[[str], str], group: str, name: str, password: str
) -> object:
    """A host of the old module's own `Host`, given the 22 arguments every version takes."""
    return gcm.Host(
        text(group),
        text(name),
        text(f"the {name} host"),
        text(f"{name}.example.com"),
        text(f"user-{name}"),
        text(password),
        "",  # private key
        "22",
        "",  # tunnel
        "ssh",
        "",  # commands
        "",  # keep-alive
        "",  # font colour
        "",  # background colour
        False,  # x11
        False,  # agent
        False,  # compression
        "",  # compression level
        "",  # extra parameters
        False,  # log
        0,  # backspace key
        0,  # delete key
    )


def main(argv: list[str]) -> None:
    if len(argv) != 4 or argv[2] not in ("xor", "aes"):
        raise SystemExit(__doc__)
    folder, module, kind, out = argv
    sys.path.insert(0, folder)
    gcm = importlib.import_module(module)
    # The tree under `folder`, and not this repository's own, which is installed as well.
    assert gcm.__file__ is not None
    assert Path(gcm.__file__).resolve().is_relative_to(Path(folder).resolve()), gcm.__file__

    text = as_python2 if kind == "xor" else str
    if kind == "xor":
        python2_names(gcm)
    groups: dict[str, list[object]] = {}
    for group, name, password in HOSTS:
        groups.setdefault(text(group), []).append(make_host(gcm, text, group, name, password))
    said: list[object] = []
    vars(gcm).update(
        groups=groups,
        show_open_dialog=lambda **_kwargs: out,
        inputbox=lambda *_args, **_kwargs: text(PASSWORD),
        msgbox=lambda *args, **kwargs: said.append((args, kwargs)),
    )

    gcm.Wmain.on_exportar_servidores1_activate(types.SimpleNamespace(wMain=None, window=None), None)

    assert not said, said
    assert Path(out).is_file(), out
    print(f"wrote {out}")


if __name__ == "__main__":
    main(sys.argv[1:])

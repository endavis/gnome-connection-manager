"""Write a gcm.conf and a key file as an older GCM wrote them, for tests/fixtures/configs/ (#650).

    python tests/helpers/write_old_config.py <folder> <module> <home>

It imports <module> from <folder>, the unpacked tree of one commit, and calls that commit's own
`initialise_encyption_key` and `Wmain.writeConfig`, with the window and the tree stood in for. So
<home>/.gcm holds what that GCM wrote for the five hosts in HOSTS of write_old_export.py, under
the login name `tester`, and a key it made. Those old GCMs keep both in $HOME/.gcm. The suite
never runs it: CI's checkout of the tests has no history to take the old code from.

tests/fixtures/configs/gcm-1.2.1.conf is its gcm.conf, made with it, and `KEY_OF_1_2_1` in
tests/test_hosts.py is its key file. `T` is an absolute scratch folder, and `OFF` a command
that gives the code no way to a real display, as GTK is imported though nothing is drawn:

    mkdir -p "$T/home" "$T/1a46e26" && git archive 1a46e26 | tar -x -C "$T/1a46e26"
    $OFF uv run env -u XDG_CONFIG_HOME SHELL=/bin/bash LC_ALL=C.UTF-8 \\
        python tests/helpers/write_old_config.py "$T/1a46e26" gnome_connection_manager "$T/home"

1a46e26 is GCM 1.2.1. The key is random: the one the run that made the fixture wrote, made up
and used for nothing else.
"""

from __future__ import annotations

import importlib
import os
import sys
import types
from pathlib import Path

LOGIN = "tester"


def main(argv: list[str]) -> None:
    if len(argv) != 3:
        raise SystemExit(__doc__)
    folder, module, home = argv
    # The old code reads both when it is imported: its files are at $HOME/.gcm.
    os.environ.update(HOME=home, USER=LOGIN)
    sys.path.insert(0, str(Path(__file__).parent))
    import write_old_export

    sys.path.insert(0, folder)
    gcm = importlib.import_module(module)
    # The tree under `folder`, and not this repository's own, which is installed as well.
    assert gcm.__file__ is not None
    assert Path(gcm.__file__).resolve().is_relative_to(Path(folder).resolve()), gcm.__file__

    Path(home, ".gcm").mkdir(parents=True, exist_ok=True)
    gcm.initialise_encyption_key()
    groups: dict[str, list[object]] = {}
    for group, name, password in write_old_export.HOSTS:
        groups.setdefault(group, []).append(
            write_old_export.make_host(gcm, str, group, name, password)
        )
    gcm.groups = groups
    # The log folder it would have written is the made-up login's home, not the scratch one.
    gcm.conf.LOG_PATH = f"/home/{LOGIN}"
    window = types.SimpleNamespace(
        get_collapsed_nodes=lambda: [],
        hpMain=types.SimpleNamespace(get_position=lambda: 150),
        wMain=types.SimpleNamespace(is_maximized=lambda: True),
    )
    gcm.Wmain.writeConfig(window)
    print(f"wrote {gcm.CONFIG_FILE} and {gcm.KEY_FILE}")


if __name__ == "__main__":
    main(sys.argv[1:])

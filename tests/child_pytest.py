"""The plugin options of a pytest that a test starts in a folder of its own (#252, #671).

GCM's `addopts` in `pyproject.toml` stop pytest from loading the plugins of /usr/bin/python3's
own packages, which the virtualenv sees for PyGObject, and name each plugin the virtualenv
brings. A pytest that a test starts in a folder of its own reads no `pyproject.toml`, so it
would load all of them, and stop at the first that this pytest refuses: libtmux's, where
apt's `python3-libtmux` is installed. This is the one place where those options are read, so
that such a pytest gets the ones the run that started it has, and a plugin added to `addopts`
reaches each of them. A test that starts a pytest in the checkout, or with a copy of
`pyproject.toml`, has the options already and passes nothing.

It imports only the standard library: `tomllib` reads the file.
"""

from __future__ import annotations

import tomllib
from pathlib import Path

PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"

# The option that stops pytest from loading plugins by itself, and the one that names one.
DISABLE_AUTOLOAD = "--disable-plugin-autoload"
NAME_A_PLUGIN = "-p"


def addopts() -> list[str]:
    """GCM's `[tool.pytest.ini_options] addopts`, which every run in the checkout is given."""
    with PYPROJECT.open("rb") as stream:
        options: list[str] = tomllib.load(stream)["tool"]["pytest"]["ini_options"]["addopts"]
    return options


def plugin_options(options: list[str] | None = None) -> list[str]:
    """The options of *options* that decide which plugins load, in their order.

    *options* is `addopts()` unless given. What comes back is `--disable-plugin-autoload` and
    each `-p` with the name after it. The rest of `addopts` sets up the checkout's own run,
    its coverage and the tests it leaves out, and stays there.
    """
    arguments = addopts() if options is None else options
    chosen: list[str] = []
    for index, option in enumerate(arguments):
        if option == DISABLE_AUTOLOAD:
            chosen.append(option)
        elif option == NAME_A_PLUGIN:
            chosen += arguments[index : index + 2]
    return chosen

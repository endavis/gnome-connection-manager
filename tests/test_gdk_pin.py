"""A script a test runs with the real GTK pins Gdk 3.0 before it imports Gdk (#604).

The rule: in each such script, `gi.require_version("Gdk", "3.0")` comes before the script's
first import of Gdk from `gi.repository`. A script is a file under `tests/helpers/`, run as a
subprocess, or a string constant anywhere under `tests/`. The check reads text, so it needs no
GTK and never skips.

Only the pin counts, because `gi.require_version("Gtk", "3.0")` pins Gtk and nothing else.
Measured with the typelibs of both Gdk 3.0 and Gdk 4.0 installed (Ubuntu 26.04), each line in
a fresh interpreter:

- With Gtk and Vte pinned, `from gi.repository import Gdk, Gtk` fails with `ImportError:
  Requiring namespace 'Gdk' version '3.0', but '4.0' is already loaded`: Gdk came first,
  unpinned, and was 4.0.
- With Gtk and Vte pinned, `from gi.repository import Gtk, Gdk` and `Vte, Gdk` give Gdk 3.0,
  because Gtk 3.0 loads Gdk 3.0 as its dependency.
- With only Gtk pinned, `from gi.repository import Gdk` gives Gdk 4.0, and with no pin at
  all it gives 4.0 too.
- Importing `gnome_connection_manager.app` first, then Gdk, gives 3.0: app.py pins it on its
  first lines.
- `gi.require_version("Gdk", "3.0")` gives Gdk 3.0.

So a script that imports Gtk or `app` first passes only until the order changes, and a
formatter can change it: ruff's isort rule (0.16.5, with this repository's configuration)
rewrites `from gi.repository import Gtk, Gdk, GLib` as
`from gi.repository import Gdk, GLib, Gtk`, the order that fails. Neither counts, then, and
the pin has to be there.

Brought to the pin with this test (#604): `tests/helpers/search_links_check.py` and `_SCRIPT`
in `tests/test_backspace_hint_column.py`, which failed where GTK 4's typelib is installed; and
`_FIT_SCRIPT`, `_ONSCREEN_SCRIPT` and `_REPLACE_SCRIPT` in `tests/test_window_fit.py`,
`_VIEWER_SCRIPT` in `tests/test_wmain.py` and `tests/helpers/colour_viewer_check.py`, which
passed only for what they imported first.

Out of its scope are the test functions that import the real Gdk in the pytest process, as
`test_pointer_fakes_match_real_gdk` in `tests/test_wmain.py` does. Each pins Gdk first as well,
but a function is not a script.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path
from typing import NamedTuple

import pytest

# This file holds the rule's own bad examples as strings, so the scan leaves it out.
THIS_FILE = Path(__file__).resolve()
TESTS = THIS_FILE.parent

# `from gi.repository import Gdk`, with other names before it, aliased or in parentheses, and
# `import gi.repository.Gdk`. `Gdk\b` leaves out GdkX11 and GdkPixbuf, namespaces of their own.
GDK_IMPORT = re.compile(
    r"from\s+gi\.repository\s+import\s+\(?\s*(?:\w+(?:\s+as\s+\w+)?\s*,\s*)*Gdk\b"
    r"|import\s+gi\.repository\.Gdk\b"
)
# `gi.require_version("Gdk", "3.0")` in either quote. A pin of another version is no pin.
GDK_PIN = re.compile(r"""gi\.require_version\(\s*["']Gdk["']\s*,\s*["']3\.0["']\s*\)""")

# A script that pins Gtk and not Gdk, and one that pins Gdk.
UNPINNED = 'import gi\ngi.require_version("Gtk", "3.0")\nfrom gi.repository import Gdk, Gtk\n'
PINNED = 'import gi\ngi.require_version("Gdk", "3.0")\nfrom gi.repository import Gdk, Gtk\n'


def unpinned_gdk_import(script: str) -> int | None:
    """The 1-based line of the script's first import of Gdk, unless a pin of 3.0 comes before it.

    A pin after the import, or of another version, counts as none. None too where the script
    imports no Gdk.
    """
    imported = GDK_IMPORT.search(script)
    if imported is None:
        return None
    pinned = GDK_PIN.search(script)
    if pinned is not None and pinned.start() < imported.start():
        return None
    return script.count("\n", 0, imported.start()) + 1


class Scan(NamedTuple):
    """What a scan read: the scripts that import Gdk, and those of them that do not pin it first.

    Each is `<path relative to the root scanned>:<line in that file of its first import of Gdk>`.
    """

    seen: list[str]
    unpinned: list[str]


def scan_scripts(tests: Path) -> Scan:
    """Read the scripts under *tests*: each file under helpers/ whole, and every string constant.

    A test's own code is not read, only the strings it holds: an import in it is the test
    process's, not a script's.
    """
    seen: list[str] = []
    unpinned: list[str] = []
    for path in sorted(tests.rglob("*.py")):
        if path.resolve() == THIS_FILE:
            continue
        text = path.read_text(encoding="utf-8")
        if "gi.repository" not in text:
            continue
        name = path.relative_to(tests).as_posix()
        scripts: list[tuple[int, str]] = []  # the line each starts on, and its text
        if name.startswith("helpers/"):
            scripts.append((1, text))
        scripts.extend(
            sorted(
                (node.lineno, node.value)
                for node in ast.walk(ast.parse(text))
                if isinstance(node, ast.Constant) and isinstance(node.value, str)
            )
        )
        for first, script in scripts:
            imported = GDK_IMPORT.search(script)
            if imported is None:
                continue
            line = first + script.count("\n", 0, imported.start())
            seen.append(f"{name}:{line}")
            if unpinned_gdk_import(script) is not None:
                unpinned.append(f"{name}:{line}")
    return Scan(seen, unpinned)


def test_no_script_imports_gdk_before_pinning_it() -> None:
    """The rule, over every script the tree has (#604)."""
    found = scan_scripts(TESTS)

    # A scan that read nothing would pass, so it must have read both kinds of script: a file
    # under helpers/, and a string constant of a test file.
    for name in ("helpers/remote_key_logger.py", "test_cluster.py"):
        assert any(label.startswith(f"{name}:") for label in found.seen), (
            f"the scan saw no script that imports Gdk in {name}: {found.seen}"
        )
    assert not found.unpinned, (
        "these scripts import Gdk without pinning it first:\n"
        + "".join(f"  {TESTS.name}/{label}\n" for label in found.unpinned)
        + 'Put gi.require_version("Gdk", "3.0") beside the script\'s other require_version '
        "calls, before its first import of Gdk. Imported first and unpinned, Gdk loads as 4.0 "
        "where GTK 4's typelib is installed, and Gtk 3.0 then cannot load (#604). A Gtk or "
        "app import before it does not count: it holds only until an import sorter or an "
        "edit changes the order."
    )


@pytest.mark.parametrize(
    ("script", "line"),
    [
        pytest.param(
            'import gi\ngi.require_version("Gtk", "3.0")\ngi.require_version("Vte", "2.91")\n'
            "from gi.repository import Gdk, Gtk, Vte\n",
            4,
            id="the-issues-scripts",
        ),
        pytest.param(PINNED, None, id="pinned-above"),
        pytest.param(
            'import gi\ngi.require_version("Gtk", "3.0"); gi.require_version("Gdk", "3.0"); '
            'gi.require_version("Vte", "2.91")\nfrom gi.repository import Gtk, Gdk\n',
            None,
            id="pinned-with-semicolons-on-the-line-before",
        ),
        pytest.param(
            "import gi\ngi.require_version('Gdk', '3.0')\nfrom gi.repository import Gdk\n",
            None,
            id="pinned-in-single-quotes",
        ),
        pytest.param(
            'import gi\ngi.require_version( "Gdk" , "3.0" )\nfrom gi.repository import Gdk\n',
            None,
            id="pinned-with-spaces",
        ),
        pytest.param(
            'gi.require_version("Gdk", "3.0"); from gi.repository import Gdk\n',
            None,
            id="pin-and-import-on-one-line",
        ),
        pytest.param(
            'import gi\ngi.require_version("Gtk", "3.0")\nfrom gi.repository import Gtk, Gdk, GLib\n',
            3,
            id="gtk-first-and-no-pin",
        ),
        pytest.param(
            "from gnome_connection_manager import app\nfrom gi.repository import Gdk\n",
            2,
            id="app-first-and-no-pin",
        ),
        pytest.param(
            'import gi\nfrom gi.repository import Gdk\ngi.require_version("Gdk", "3.0")\n',
            2,
            id="pin-after-the-import",
        ),
        pytest.param(
            'import gi\ngi.require_version("Gdk", "4.0")\nfrom gi.repository import Gdk\n',
            3,
            id="pin-of-another-version",
        ),
        pytest.param(
            "import gi\nimport gi.repository.Gdk as Gdk\n",
            2,
            id="import-as",
        ),
        pytest.param(
            "import gi\nfrom gi.repository import (\n    GLib,\n    Gdk,\n)\n",
            2,
            id="parenthesised-over-several-lines",
        ),
        pytest.param(
            "import gi\nfrom gi.repository import Gdk as G\n",
            2,
            id="aliased",
        ),
        pytest.param(
            "import gi\nfrom gi.repository import Gtk\nfrom gi.repository import Gdk\n",
            3,
            id="in-a-second-statement",
        ),
        pytest.param(
            "import gi\nfrom gi.repository import GdkX11\n",
            None,
            id="gdkx11-is-another-namespace",
        ),
        pytest.param(
            "import gi\nfrom gi.repository import GdkPixbuf, Gtk\n",
            None,
            id="gdkpixbuf-is-another-namespace",
        ),
        pytest.param(
            "import gi\nfrom gi.repository import GdkX11, Gdk\n",
            2,
            id="gdkx11-then-gdk",
        ),
        pytest.param(
            'import gi\ngi.require_version("Gdk", "3.0")\n',
            None,
            id="a-pin-and-no-import",
        ),
        pytest.param(
            "from gi.repository import Gtk  # not Gdk\n",
            None,
            id="gdk-in-a-comment",
        ),
    ],
)
def test_a_gdk_import_is_flagged_when_no_pin_of_3_0_comes_before_it(
    script: str, line: int | None
) -> None:
    """A script's first import of Gdk is flagged, by its line, where no pin of 3.0 comes before
    it, and None is returned where one does or there is no import. Each row is a shape that a
    script has, or has after an edit or a formatter."""
    assert unpinned_gdk_import(script) == line


def embedded(script: str) -> str:
    """A test module that holds *script* as a string constant, opened on line 3, whose text
    starts with a newline."""
    return f'import os\n\nSCRIPT = """\n{script}"""\n'


def test_the_scan_reads_a_helper_file_and_the_strings_of_a_test_file(tmp_path: Path) -> None:
    helpers = tmp_path / "helpers"
    helpers.mkdir()
    (helpers / "unpinned.py").write_text(UNPINNED, encoding="utf-8")
    (helpers / "pinned.py").write_text(PINNED, encoding="utf-8")
    (tmp_path / "test_unpinned.py").write_text(embedded(UNPINNED), encoding="utf-8")
    (tmp_path / "test_pinned.py").write_text(embedded(PINNED), encoding="utf-8")
    # Not scripts, or none that imports Gdk: a test's own code, which is the test process's,
    # a string that imports Gtk only, and a file that mentions nothing.
    (tmp_path / "test_in_process.py").write_text(
        "def test_it():\n    from gi.repository import Gdk\n", encoding="utf-8"
    )
    (tmp_path / "test_gtk_only.py").write_text(
        embedded("from gi.repository import Gtk\n"), encoding="utf-8"
    )
    (tmp_path / "test_nothing.py").write_text("VALUE = 1\n", encoding="utf-8")

    found = scan_scripts(tmp_path)

    # A script's import is on its line 3. The string opens on line 3 of its file, and its text
    # starts with a newline, so the import is on line 6 there.
    assert found.unpinned == ["helpers/unpinned.py:3", "test_unpinned.py:6"]
    assert found.seen == [
        "helpers/pinned.py:3",
        "helpers/unpinned.py:3",
        "test_pinned.py:6",
        "test_unpinned.py:6",
    ]

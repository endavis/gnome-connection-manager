"""The autouse fixture in conftest isolates the click context per test (#1387).

mutmut 3.10 runs the selected tests inside its own click command, so an ambient
context is present from the first test on. The fixture gives each test an empty
stack and restores the original afterwards.

The scenarios run in a child pytest session that loads a copy of the real
``tests/conftest.py``. A session-scoped fixture pushes an ambient context before
any per-test fixture runs, which is the state mutmut creates. The child's own
tests then check what they see, and the session fixture's teardown checks that the
original stack came back. The scenarios in the child are written so that none of
them depends on the order the others run in.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import click.globals

from tests.child_pytest import plugin_options

CONFTEST = Path(__file__).parent / "conftest.py"

_AMBIENT_PLUGIN = '''
import click
import click.globals
import pytest

AMBIENT = click.Context(click.Command("ambient"))


@pytest.fixture(scope="session", autouse=True)
def _ambient_context():
    """Stand in for mutmut's own ``run`` command context."""
    with AMBIENT:
        stack = click.globals._local.stack
        before = list(stack)
        yield
        assert click.globals._local.stack is stack
        assert list(stack) == before
        assert click.get_current_context(silent=True) is AMBIENT
        AMBIENT.meta["ambient"] = "untouched"
'''

_CHILD_TESTS = """
import click
import click.globals
from conftest import AMBIENT


def test_starts_without_a_context():
    assert click.get_current_context(silent=True) is None
    assert "leak" not in AMBIENT.meta


def test_push_and_meta_write_are_dropped_a():
    with click.Context(click.Command("a")) as ctx:
        ctx.meta["leak"] = 1
        assert click.get_current_context() is ctx
    click.globals.push_context(click.Context(click.Command("b")))
    assert click.get_current_context(silent=True) is not None


def test_push_and_meta_write_are_dropped_b():
    assert click.get_current_context(silent=True) is None
    click.globals.push_context(click.Context(click.Command("c")))
    assert click.get_current_context(silent=True) is not None


def test_a_failing_test_still_restores_the_stack():
    click.globals.push_context(click.Context(click.Command("d")))
    raise RuntimeError("fail on purpose")
"""


def _run_child(tmp_path: Path) -> subprocess.CompletedProcess[str]:
    (tmp_path / "conftest.py").write_text(
        CONFTEST.read_text(encoding="utf-8") + textwrap.dedent(_AMBIENT_PLUGIN),
        encoding="utf-8",
    )
    # GCM's conftest.py imports `tests.xdisplay`, so the copy needs a `tests` package.
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "__init__.py").touch()
    shutil.copy(CONFTEST.parent / "xdisplay.py", tmp_path / "tests" / "xdisplay.py")
    (tmp_path / "test_child.py").write_text(textwrap.dedent(_CHILD_TESTS), encoding="utf-8")
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-p",
            "no:cacheprovider",
            "-p",
            "no:randomly",
            # The child reads no pyproject.toml, so it is given the plugin options of GCM's
            # addopts (#252, #671).
            *plugin_options(),
            "-q",
            str(tmp_path / "test_child.py"),
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
    )


def test_click_keeps_its_context_stack_where_the_fixture_expects_it() -> None:
    """A click release that moves ``_local`` must turn this red, not no-op the fixture."""
    assert hasattr(click.globals, "_local")
    click.globals.push_context(click.Context(click.Command("probe")))
    try:
        assert isinstance(click.globals._local.stack, list)
    finally:
        click.globals.pop_context()


def test_each_test_sees_no_ambient_context_and_leaks_nothing(tmp_path: Path) -> None:
    result = _run_child(tmp_path)
    output = result.stdout + result.stderr
    # Only the deliberate failure fails; the session teardown check is an error if it trips.
    assert "1 failed, 3 passed" in output, output
    assert " error" not in output.strip().splitlines()[-1], output
    assert "fail on purpose" in output
    assert "AssertionError" not in output, output

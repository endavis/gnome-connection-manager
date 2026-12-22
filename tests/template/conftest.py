"""The fixtures the template's doit tests use, word for word from its `tests/conftest.py` (#602).

They are here, not in GCM's `tests/conftest.py`, so that GCM's own tests run without them. The
template has no file at this path, so a sync reports a change to one of them only as a change to
`tests/conftest.py`, and it has to be carried over here by hand.
"""

import os
import subprocess
import sys
from collections.abc import Callable, Iterator
from typing import Any
from unittest.mock import MagicMock, patch

import pytest

Spec = dict[str, Any] | BaseException | Callable[[list[str]], MagicMock | BaseException]


@pytest.fixture
def mock_subprocess() -> Iterator[MagicMock]:
    """Patch ``tools.doit.github.subprocess.run`` with a prefix-dispatch mock.

    Register command-prefix -> spec mappings via ``.register({...})``. Spec is one
    of: a dict of MagicMock kwargs (``stdout``/``stderr``/``returncode``,
    default ``returncode=0``), a ``BaseException`` instance to raise, or a
    callable ``(cmd) -> MagicMock | BaseException`` for prefix collisions where
    behavior depends on a later argument. Unknown prefixes raise ``AssertionError``.
    """
    with patch("tools.doit.github.subprocess.run") as mock_run:
        dispatch: dict[tuple[str, ...], Spec] = {}

        def side_effect(cmd: list[str], *_a: object, **_kw: object) -> MagicMock:
            for prefix, spec in dispatch.items():
                if tuple(cmd[: len(prefix)]) == prefix:
                    if isinstance(spec, BaseException):
                        raise spec
                    if callable(spec):
                        result = spec(cmd)
                        if isinstance(result, BaseException):
                            raise result
                        return result
                    return MagicMock(
                        returncode=spec.get("returncode", 0),
                        stdout=spec.get("stdout", ""),
                        stderr=spec.get("stderr", ""),
                    )
            raise AssertionError(f"unexpected cmd: {cmd}")

        mock_run.side_effect = side_effect
        mock_run.register = dispatch.update
        yield mock_run


_GH_STUB_PY = """import sys

args = sys.argv[1:]
head = " ".join(args[:2])

if head == "auth status":
    # No token markers, so `_check_token_permissions` takes its else branch.
    # Both branches are pinned explicitly in test_setup_repo.py.
    print("Logged in to github.com as test-user", file=sys.stderr)
    sys.exit(0)

if head == "api user":
    # Unauthenticated: the statusline must render no user segment.
    print("gh: authentication required", file=sys.stderr)
    sys.exit(1)

if args[:1] == ["--version"]:
    print("gh version 0.0.0-stub (hermetic test stub)")
    sys.exit(0)

print(
    "HERMETIC-STUB: unmocked 'gh " + " ".join(args) + "' reached the real PATH (#710)",
    file=sys.stderr,
)
sys.exit(127)
"""


_UNMOCKED_COMMANDS = frozenset({"gh"})


@pytest.fixture(autouse=True)
def _no_unmocked_subprocess(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail loudly if a test shells out to `gh` without mocking it."""
    real_run = subprocess.run

    def guarded(cmd: object, *args: object, **kwargs: object) -> object:
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]) in _UNMOCKED_COMMANDS:
            raise AssertionError(
                f"unmocked subprocess call to {list(cmd)!r}. Patch subprocess.run in "
                "the module under test — a real call makes the result depend on the "
                "developer's machine (#710)."
            )
        # Deliberately signature-agnostic: this forwards arbitrary calls, so it
        # cannot match subprocess.run's overload set.
        return real_run(cmd, *args, **kwargs)  # type: ignore[call-overload]

    monkeypatch.setattr(subprocess, "run", guarded)


@pytest.fixture(autouse=True)
def _hermetic_path(
    tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Put a stub `gh` ahead of the real one for every test.

    The dispatch lives in Python so there is one implementation; only the
    launcher differs per platform. Windows resolves executables through
    ``PATHEXT``, so an extensionless shell script named ``gh`` is not executable
    there — the first version of this fixture silently no-opped on Windows and
    the suite kept calling the real binary.

    Both launchers are written on Windows: ``gh.CMD`` for ``PATHEXT`` resolution,
    and an extensionless ``gh`` for the Git Bash used to run the shell scripts
    under test, which does not consult ``PATHEXT``.
    """
    bin_dir = tmp_path_factory.mktemp("hermetic-bin")
    (bin_dir / "_gh_stub.py").write_text(_GH_STUB_PY, encoding="utf-8")

    shim = bin_dir / "gh"
    shim.write_text(
        f'#!/bin/sh\nexec "{sys.executable}" "$(dirname "$0")/_gh_stub.py" "$@"\n',
        encoding="utf-8",
    )
    shim.chmod(0o755)

    if os.name == "nt":
        (bin_dir / "gh.CMD").write_text(
            f'@echo off\r\n"{sys.executable}" "%~dp0_gh_stub.py" %*\r\n',
            encoding="utf-8",
        )

    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")

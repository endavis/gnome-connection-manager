"""What `doit install_venv` builds, and what the setup guides tell a reader to run (#625).

The task and the guides ran `uv venv --system-site-packages` with no interpreter. uv then
follows `.python-version`, which pins 3.12.3, and where /usr/bin/python3 is another version,
as Ubuntu 26.04's 3.14.4, it made the .venv on a Python of its own: no system site packages,
so no `gi`. The task also stopped at its first command wherever a .venv existed, `A virtual
environment already exists`, so it could not build one again. And a .venv built as CI builds
it was replaced by the next `uv run` or `uv sync` in a shell without UV_PYTHON. That is #605's
lesson again, which `doit worktree_create` already took: name UV_PYTHON for both commands,
and check what was built.

The task builds with the function `worktree_create` builds with, so the uv commands, their
environment and the check are those of tests/test_worktree.py, and `FakeUv` from there fakes
uv: it builds real virtual environments with the standard library, and the check runs each
one's own interpreter. No test runs a real uv or touches a real .venv. The guides are read as
they stand: every `uv venv` and `uv sync` in a fenced block must build on /usr/bin/python3, and
the one set of steps, in docs/DEVELOPING.md, is the task's commands.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from tests.test_instruction_pointers import FENCE
from tests.test_worktree import (
    BENIGN_GI,
    BROKEN_GI,
    FLAG,
    NO_GI,
    SYSTEM_PYTHON,
    FakeUv,
    make_venv,
    needs_a_posix_venv,
)
from tools.doit import gcm

REPO = Path(__file__).resolve().parents[1]


class RefusesToReplace(FakeUv):
    """`FakeUv`, whose `uv venv` stops at a .venv that is there unless it has --clear.

    Measured with uv 0.13.10 (#625): without --clear it exited 2 with `A virtual environment
    already exists at: .venv`, and with it, it replaced the .venv.
    """

    def __call__(self, cmd: list[str], *, env: dict[str, str], cwd: Path, **kwargs: object) -> None:
        if cmd[:2] == ["uv", "venv"] and "--clear" not in cmd and (cwd / ".venv").exists():
            raise subprocess.CalledProcessError(2, cmd)
        super().__call__(cmd, env=env, cwd=cwd, **kwargs)


@pytest.fixture
def checkout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> tuple[Path, MagicMock]:
    """A folder for the checkout, and a uv that builds real environments in it.

    The shell has no UV_PYTHON, which is the case #605 and #625 are about: a developer's
    shell that sets it hid the fault, and a test must not pass because of that.
    """
    monkeypatch.delenv("UV_PYTHON", raising=False)
    monkeypatch.setattr(gcm, "REPO", tmp_path)
    uv = MagicMock(side_effect=FakeUv())
    monkeypatch.setattr("tools.doit.gcm.run_streamed", uv)
    return tmp_path, uv


def run_task() -> bool:
    """Run the task's actions in order, as doit does, stopping at one that returns False."""
    return all(action() is not False for action in gcm.task_install_venv()["actions"])


# -- the task ---------------------------------------------------------------------------


@needs_a_posix_venv
@pytest.mark.parametrize(
    "shell", [None, "3.12", "/usr/bin/python3"], ids=["unset", "another version", "the system's"]
)
def test_both_commands_name_the_system_python_whatever_the_shell_had(
    checkout: tuple[Path, MagicMock], monkeypatch: pytest.MonkeyPatch, shell: str | None
) -> None:
    where, uv = checkout
    monkeypatch.setenv("VIRTUAL_ENV", "/main/.venv")
    if shell is not None:
        monkeypatch.setenv("UV_PYTHON", shell)

    run_task()

    commands = [" ".join(made.args[0]) for made in uv.call_args_list]
    assert commands == [
        "uv venv --system-site-packages --python /usr/bin/python3 --clear",
        "uv sync --all-extras --dev",
    ]
    for made in uv.call_args_list:
        assert made.kwargs["cwd"] == where
        assert made.kwargs["env"]["UV_PYTHON"] == "/usr/bin/python3"
        assert "VIRTUAL_ENV" not in made.kwargs["env"]


@needs_a_posix_venv
def test_a_shell_without_uv_python_still_ends_with_the_system_venv(
    checkout: tuple[Path, MagicMock], capsys: pytest.CaptureFixture[str]
) -> None:
    """#605 and #625: the sync replaced the .venv the venv command had made."""
    where, _ = checkout

    assert run_task() is True

    out = capsys.readouterr().out
    assert "Development environment ready" in out
    assert "is not the one CI builds" not in out
    assert FLAG in (where / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8")
    assert gcm.ci_venv_problems(where / ".venv") == []


@needs_a_posix_venv
def test_a_venv_that_is_there_is_built_again(checkout: tuple[Path, MagicMock]) -> None:
    """The task stopped at its first command wherever a .venv existed, as one does after
    the README's old steps, which made it on uv's own Python with no system site packages.
    """
    where, uv = checkout
    uv.side_effect = RefusesToReplace()
    make_venv(where / ".venv", system=False, gi=None)
    assert gcm.ci_venv_problems(where / ".venv"), "the .venv to replace must be a bad one"

    assert run_task() is True

    assert gcm.ci_venv_problems(where / ".venv") == []


@needs_a_posix_venv
@pytest.mark.parametrize(
    ("replaces_on_sync", "system_gi", "fragments"),
    [
        pytest.param(
            True, BENIGN_GI, [FLAG, NO_GI], id="a .venv uv replaced with one on its own Python"
        ),
        pytest.param(
            False, BROKEN_GI, [NO_GI], id="the system's site packages, with no PyGObject in them"
        ),
    ],
)
def test_a_check_that_fails_fails_the_task_and_says_what_to_run(
    checkout: tuple[Path, MagicMock],
    capsys: pytest.CaptureFixture[str],
    replaces_on_sync: bool,
    system_gi: str,
    fragments: list[str],
) -> None:
    where, uv = checkout
    uv.side_effect = FakeUv(replaces_on_sync=replaces_on_sync, system_gi=system_gi)

    assert run_task() is False

    out = capsys.readouterr().out
    problems = gcm.ci_venv_problems(where / ".venv")
    assert len(problems) == len(fragments), problems
    for problem, fragment in zip(problems, fragments, strict=True):
        assert fragment in problem
        assert f"  - {problem}\n" in out, "the output must name each problem"
    assert "The .venv is not the one CI builds GCM's:\n" in out
    by_hand = "  UV_PYTHON=/usr/bin/python3 "
    assert by_hand + "uv venv --system-site-packages --python /usr/bin/python3 --clear\n" in out
    assert by_hand + "uv sync --all-extras --dev\n" in out
    assert "unless UV_PYTHON names it" in out
    assert "sudo apt install python3-gi" in out
    assert "Development environment ready" not in out, "a .venv that fails the check is not ready"


@needs_a_posix_venv
@pytest.mark.parametrize("failing", ["venv", "sync"])
def test_a_failed_uv_command_fails_the_task_and_says_what_to_run(
    checkout: tuple[Path, MagicMock], capsys: pytest.CaptureFixture[str], failing: str
) -> None:
    _, uv = checkout
    ordinary = uv.side_effect

    def fail(cmd: list[str], **kwargs: object) -> None:
        if cmd[:2] == ["uv", failing]:
            raise subprocess.CalledProcessError(2, cmd)
        ordinary(cmd, **kwargs)

    uv.side_effect = fail

    assert run_task() is False

    out = capsys.readouterr().out
    assert "Building the .venv as CI builds GCM's failed. To build it again, run:\n" in out
    by_hand = "  UV_PYTHON=/usr/bin/python3 "
    assert by_hand + "uv venv --system-site-packages --python /usr/bin/python3 --clear\n" in out
    assert by_hand + "uv sync --all-extras --dev\n" in out
    assert "Development environment ready" not in out
    if failing == "venv":
        assert len(uv.call_args_list) == 1, "the sync must not run after a venv that failed"


@needs_a_posix_venv
def test_the_task_ends_by_saying_what_the_shell_must_set(
    checkout: tuple[Path, MagicMock], capsys: pytest.CaptureFixture[str]
) -> None:
    """uv follows the pin in `.python-version` over the .venv that is there, so a later `uv run`,
    `uv sync` or `doit install_dev` in a shell without UV_PYTHON replaces it where
    /usr/bin/python3 is another version, which #625 measured: the task says to set the variable.
    """
    assert run_task() is True

    out = capsys.readouterr().out
    assert "  export UV_PYTHON=/usr/bin/python3\n" in out
    assert "docs/DEVELOPING.md" in out


# -- the guides -------------------------------------------------------------------------

SETUP = "DEVELOPING.md#setup-development-environment"
# Each guide's number of `uv venv` and `uv sync` lines in fenced blocks. A guide that gains
# one says so here, and a reader that found no blocks at all could not pass.
UV_LINES = {
    "README.md": (0, 0),
    ".github/CONTRIBUTING.md": (0, 0),
    "docs/DEVELOPING.md": (1, 1),
    "docs/PROJECT_STRUCTURE.md": (0, 0),
    "docs/HEADLESS-DEVELOPMENT.md": (1, 1),
    "docs/WSL-SETUP.md": (2, 3),
}
# How each guide that does not give the steps links to the one that does.
LINKS = {
    "README.md": f"docs/{SETUP}",
    ".github/CONTRIBUTING.md": f"../docs/{SETUP}",
    "docs/PROJECT_STRUCTURE.md": SETUP,
    "docs/HEADLESS-DEVELOPMENT.md": SETUP,
    "docs/WSL-SETUP.md": SETUP,
}
# A command, after any `NAME=value` the line sets for it, and the `export` that sets UV_PYTHON.
UV_COMMAND = re.compile(r"((?:\w+=\S+\s+)*)uv\s+(venv|sync)\b")
EXPORT = re.compile(r"export UV_PYTHON=(\S+)")


def fenced_blocks(text: str) -> list[list[str]]:
    """The lines of each fenced code block of *text*, in order, the fences left out.

    A block ends at a fence of the same character, at least as long, with nothing after it,
    as `_headings` in tests/test_instruction_pointers.py reads one. A fence may be indented
    up to three spaces, as the Prerequisites blocks of docs/DEVELOPING.md are.
    """
    blocks: list[list[str]] = []
    fence = ""  # the fence that opened the block being read, if inside one
    for line in text.splitlines():
        match = FENCE.match(line)
        if not fence:
            if match:
                fence = match.group(1)
                blocks.append([])
        elif (
            match
            and match.group(1)[0] == fence[0]
            and len(match.group(1)) >= len(fence)
            and not line[match.end() :].strip()
        ):
            fence = ""
        else:
            blocks[-1].append(line)
    return blocks


def commands(block: list[str]) -> list[str]:
    """A block's commands: its lines that are not blank and do not start with `#`, less any
    comment after the command.
    """
    stripped = (re.sub(r"\s+#.*", "", line.strip()) for line in block)
    return [line for line in stripped if line and not line.startswith("#")]


def uv_commands(guide: str) -> list[tuple[str, str, bool]]:
    """The `uv venv` and `uv sync` commands in *guide*'s fenced blocks, in order.

    Each is its subcommand, its line, and whether it builds on /usr/bin/python3: with
    UV_PYTHON naming it in force, as a prefix on the line, or as an `export` earlier in the
    block or in an earlier block of the guide, or, for `uv venv`, with --python naming it.
    """
    found: list[tuple[str, str, bool]] = []
    exported: str | None = None  # what an `export UV_PYTHON=` earlier in the guide set it to
    for block in fenced_blocks((REPO / guide).read_text(encoding="utf-8")):
        for command in commands(block):
            if match := EXPORT.fullmatch(command):
                exported = match.group(1)
            elif match := UV_COMMAND.match(command):
                prefixed = dict(pair.split("=", 1) for pair in match.group(1).split())
                in_force = prefixed.get("UV_PYTHON", exported)
                named = match.group(2) == "venv" and f"--python {SYSTEM_PYTHON}" in command
                found.append((match.group(2), command, in_force == SYSTEM_PYTHON or named))
    return found


@pytest.mark.parametrize("guide", UV_LINES)
def test_every_uv_command_a_guide_gives_builds_on_the_system_python(guide: str) -> None:
    """Without it uv follows `.python-version`, and where /usr/bin/python3 is another version
    it builds on a Python of its own, which has no `gi` (#625).
    """
    off = [
        command
        for _, command, on_the_system_python in uv_commands(guide)
        if not on_the_system_python
    ]

    assert not off, f"{guide} gives these without UV_PYTHON={SYSTEM_PYTHON} or --python: {off}"


@pytest.mark.parametrize(("guide", "counts"), UV_LINES.items(), ids=list(UV_LINES))
def test_each_guide_gives_the_uv_commands_it_is_meant_to(
    guide: str, counts: tuple[int, int]
) -> None:
    found = [subcommand for subcommand, _, _ in uv_commands(guide)]

    assert (found.count("venv"), found.count("sync")) == counts, found


def test_the_guides_steps_are_the_tasks_commands() -> None:
    """As `test_the_commands_are_the_ones_ci_runs` ties the task to ci.yml."""
    text = (REPO / "docs" / "DEVELOPING.md").read_text(encoding="utf-8")
    heading = "### Setup Development Environment\n"
    assert heading in text
    blocks = fenced_blocks(text.split(heading, 1)[1].split("\n## ", 1)[0])
    assert blocks, f"no fenced block under {heading.strip()}"

    assert commands(blocks[0])[:3] == [
        f"export UV_PYTHON={SYSTEM_PYTHON}",
        " ".join([*gcm.VENV_COMMAND, "--clear"]),
        " ".join(gcm.SYNC_COMMAND),
    ]


@pytest.mark.parametrize(("guide", "link"), LINKS.items(), ids=list(LINKS))
def test_each_other_guide_links_to_the_one_set_of_steps(guide: str, link: str) -> None:
    """That the anchor exists is `test_markdown_anchors_resolve`'s."""
    text = (REPO / guide).read_text(encoding="utf-8")

    assert f"]({link})" in text


@pytest.mark.parametrize(
    ("guide", "line"),
    [
        ("README.md", "uv run doit app_launch"),
        (".github/CONTRIBUTING.md", "doit pre_commit_install"),
        ("docs/PROJECT_STRUCTURE.md", "doit app_launch"),
    ],
    ids=["README.md", ".github/CONTRIBUTING.md", "docs/PROJECT_STRUCTURE.md"],
)
def test_a_guide_without_the_steps_still_gives_what_comes_after_them(guide: str, line: str) -> None:
    """Their count of `uv venv` and `uv sync` is 0: this shows that their blocks were read."""
    text = (REPO / guide).read_text(encoding="utf-8")

    assert line in [command for block in fenced_blocks(text) for command in commands(block)]

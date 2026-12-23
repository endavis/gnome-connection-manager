"""What `doit install_venv` builds, and what the setup guides tell a reader to run (#625, #657).

The task and the guides ran `uv venv --system-site-packages` with no interpreter. uv then
followed `.python-version`, which pinned 3.12.3, and where /usr/bin/python3 was another
version, as Ubuntu 26.04's 3.14.4, it made the .venv on a Python of its own: no system site
packages, so no `gi`. The task also stopped at its first command wherever a .venv existed,
`A virtual environment already exists`, so it could not build one again. And a .venv built as
CI builds it was replaced by the next `uv run` or `uv sync` in a shell without UV_PYTHON. That
is #605's lesson again, which `doit worktree_create` already took: name UV_PYTHON for both
commands, and check what was built.

`.python-version` now names /usr/bin/python3 (#657), which is what keeps a .venv built so
through a later `uv run` or `uv sync`: the guides have nothing for a reader to set. uv takes
a shell's own UV_PYTHON before the file, so the task still names it for both commands, and
warns of a shell that sets it to another Python.

The task builds with the function `worktree_create` builds with, so the uv commands, their
environment and the check are those of tests/test_worktree.py, and `FakeUv` from there fakes
uv: it builds real virtual environments with the standard library, and the check runs each
one's own interpreter. No test runs a real uv or touches a real .venv. The guides are read as
they stand: every `uv venv` in a fenced block reaches the system's site packages, none sets
UV_PYTHON, and the one set of steps, in docs/DEVELOPING.md, is the task's commands.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import yaml

from tests.test_instruction_pointers import FENCE
from tests.test_worktree import (
    BENIGN_GI,
    BROKEN_GI,
    FLAG,
    NO_GI,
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

    The shell has no UV_PYTHON, and a test that wants one sets it. A developer's own shell may
    set it, which would hide the fault a test is about (#605, #625), and a test must not pass
    because of that.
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
@pytest.mark.parametrize("shell", [None, "3.12"], ids=["unset", "another version"])
def test_a_shell_that_names_no_python_or_another_still_ends_with_the_system_venv(
    checkout: tuple[Path, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    shell: str | None,
) -> None:
    """#605 and #625: the sync replaced the .venv the venv command had made. The file names
    the system's Python now (#657), which is what keeps the .venv in a shell with no
    UV_PYTHON; a shell that names another Python still has uv take that before the file, so
    the task names UV_PYTHON itself.
    """
    where, _ = checkout
    if shell is not None:
        monkeypatch.setenv("UV_PYTHON", shell)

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
    assert "not on the Python UV_PYTHON names, or else `.python-version`" in out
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
@pytest.mark.parametrize(
    ("shell", "warned"),
    [(None, False), ("3.12", True), ("/usr/bin/python3", False)],
    ids=["unset", "another version", "the system's"],
)
def test_the_task_warns_only_of_a_shell_that_names_another_python(
    checkout: tuple[Path, MagicMock],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    shell: str | None,
    warned: bool,
) -> None:
    """uv takes a shell's UV_PYTHON before `.python-version`, which names the system's Python
    (#657), so a later `uv run` or `uv sync` replaces the .venv in a shell that names another,
    and in no other. Measured with uv 0.13.10, where /usr/bin/python3 is 3.14.4: a shell with
    UV_PYTHON=3.12.3 and a plain `uv run` made a .venv on uv's own 3.12.3, with no `gi`.
    """
    if shell is not None:
        monkeypatch.setenv("UV_PYTHON", shell)

    assert run_task() is True

    out = capsys.readouterr().out
    assert "Development environment ready" in out
    if warned:
        assert (
            f"This shell sets UV_PYTHON={shell}, which uv follows instead of `.python-version`."
            in out
        )
        assert "replaces this .venv with one that has no `gi`: unset it." in out
    else:
        assert "UV_PYTHON" not in out, "the task has nothing to warn of, and says nothing"


# -- the pin ----------------------------------------------------------------------------


def test_the_pin_names_the_python_the_environment_is_built_from() -> None:
    """In a shell with no UV_PYTHON, `uv run` and `uv sync` take their Python from
    `.python-version`, and replace a .venv that is on another with one on uv's own Python, which
    has no `gi` (#605, #625, #657). So the file names the Python that CI's `uv venv --python`
    builds on, by its path. A version does not: it is the system's Python only on the release
    that has that one, as 3.12.3 is Ubuntu 24.04's, and elsewhere uv replaces the .venv.

    The python-version-bump skill's step for this file, which moves it with the floor, does
    not apply: GCM's floor is `requires-python`'s.
    """
    pin = (REPO / ".python-version").read_text(encoding="utf-8").strip()

    assert pin == gcm.SYSTEM_PYTHON, (
        f".python-version holds {pin!r}, and must hold {gcm.SYSTEM_PYTHON}. A version is the "
        "system's Python only on the release that has that one, and where the system has "
        "another, uv replaces the .venv with one on a Python of its own, which has no `gi` "
        "(#657). The python-version-bump skill's step for this file does not apply: the "
        "floor is requires-python's, and the file stays as it is."
    )
    workflow = yaml.safe_load(
        (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    )
    runs = [step.get("run", "") for job in workflow["jobs"].values() for step in job["steps"]]
    named = {path for run in runs for path in re.findall(r"uv venv\b[^\n]*--python (\S+)", run)}
    assert named == {pin}, (
        f"ci.yml's `uv venv --python` names {sorted(named)}, and its `uv sync` follows "
        f".python-version, {pin}: a sync on another Python replaces the .venv that `uv venv` made"
    )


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
# A `uv venv` or `uv sync` command, after any `NAME=value` the line sets for it.
UV_COMMAND = re.compile(r"(?:\w+=\S+\s+)*uv\s+(venv|sync)\b")
# A command that sets UV_PYTHON, as `export UV_PYTHON=...`, or as a prefix on another command.
SETS_UV_PYTHON = re.compile(r"\bUV_PYTHON=")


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


def uv_commands(guide: str) -> list[tuple[str, str]]:
    """The `uv venv` and `uv sync` commands in *guide*'s fenced blocks, in order, each as its
    subcommand and its line.
    """
    found: list[tuple[str, str]] = []
    for block in fenced_blocks((REPO / guide).read_text(encoding="utf-8")):
        for command in commands(block):
            if match := UV_COMMAND.match(command):
                found.append((match.group(1), command))
    return found


@pytest.mark.parametrize("guide", UV_LINES)
def test_every_uv_venv_a_guide_gives_reaches_the_systems_packages(guide: str) -> None:
    """PyGObject is in the system's site packages, so a .venv made without them has no `gi`
    (#625). The Python is not the guide's to name: `.python-version` names it (#657).
    """
    without = [
        command
        for subcommand, command in uv_commands(guide)
        if subcommand == "venv" and "--system-site-packages" not in command
    ]

    assert not without, f"{guide} gives these without --system-site-packages: {without}"


@pytest.mark.parametrize("guide", UV_LINES)
def test_no_guide_tells_a_reader_to_set_uv_python(guide: str) -> None:
    """`.python-version` names the system's Python, so a reader has nothing to set (#657). A
    reader whose shell sets it to another Python is told to unset it, in the text and not in a
    command that sets it, which a reader would run.
    """
    text = (REPO / guide).read_text(encoding="utf-8")

    setting = [
        command
        for block in fenced_blocks(text)
        for command in commands(block)
        if SETS_UV_PYTHON.search(command)
    ]

    assert not setting, f"{guide} has the reader set UV_PYTHON, which nothing needs now: {setting}"


@pytest.mark.parametrize(("guide", "counts"), UV_LINES.items(), ids=list(UV_LINES))
def test_each_guide_gives_the_uv_commands_it_is_meant_to(
    guide: str, counts: tuple[int, int]
) -> None:
    found = [subcommand for subcommand, _ in uv_commands(guide)]

    assert (found.count("venv"), found.count("sync")) == counts, found


def test_the_guides_steps_are_the_tasks_commands() -> None:
    """As `test_the_commands_are_the_ones_ci_runs` ties the task to ci.yml."""
    text = (REPO / "docs" / "DEVELOPING.md").read_text(encoding="utf-8")
    heading = "### Setup Development Environment\n"
    assert heading in text
    blocks = fenced_blocks(text.split(heading, 1)[1].split("\n## ", 1)[0])
    assert blocks, f"no fenced block under {heading.strip()}"

    assert commands(blocks[0])[:2] == [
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

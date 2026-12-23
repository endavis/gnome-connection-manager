"""What `doit worktree_create` builds, and what `doit pr_merge` leaves of it (#327, #332, #605).

The vendored task builds the worktree's .venv with `uv sync` alone, which leaves out the
system's site packages, the only place PyGObject comes from. In a worktree `gi` did not
import, and the suite failed and skipped there. GCM's override in tools/doit/gcm.py runs
the vendored task and then builds that .venv again, from /usr/bin/python3 with
--system-site-packages (#327). `.python-version` used to pin a version, and where
/usr/bin/python3 was another one, a `uv sync` in a shell without UV_PYTHON replaced that .venv
with one on uv's own Python and the task said that all was well (#605). The file now names
/usr/bin/python3 (#657), so a sync keeps the .venv, bar one in a shell whose UV_PYTHON names
another Python, which uv takes before the file. The task names UV_PYTHON for both commands all
the same, and checks what it built, and a check that fails fails the task.

`doit pr_merge` removes a merged worktree only while every file git ignores there can be
rebuilt. Under a bare `tmp/` in .gitignore, git listed a tmp/ holding anything as the one
entry `!! tmp/`, a cache included, and GCM's audit left its export there, so every
worktree was kept (#332).

Git and uv are faked here, as the template's own tests of the task fake them, so nothing
runs a real worktree or a real uv. The fake uv, `FakeUv`, builds real virtual environments
with the standard library, as uv would, and the check under test runs each one's own
interpreter, so that it finds what it would find in a real .venv. The .gitignore is tried
with a real git, in a repository of the test's own.
"""

from __future__ import annotations

import os
import runpy
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch
from venv import EnvBuilder

import pytest
import yaml

from tools.doit import gcm, git

REPO = Path(__file__).resolve().parents[1]
BRANCH = "fix/1-example"
EXPORTED = "pyaes==1.6.1\n"
# The literal, not gcm.SYSTEM_PYTHON: a change to that must fail a test here. One test ties it
# to the venv command's --python, and another ties that command to ci.yml.
SYSTEM_PYTHON = "/usr/bin/python3"
# What `.python-version` holds, which a `uv sync` follows where the shell has no UV_PYTHON.
# tests/test_install_venv.py holds it to SYSTEM_PYTHON.
PINNED = (REPO / ".python-version").read_text(encoding="utf-8").strip()
# The system's site packages stand, in a test, for a gi.py in the venv's own site-packages:
# an empty one, which imports, where the system's Python has PyGObject, and one that raises as
# an import of a PyGObject that is not there does, where it has not.
BENIGN_GI = ""
BROKEN_GI = "raise ModuleNotFoundError(\"No module named 'gi'\")\n"
# Named in the messages the check reports.
FLAG = "include-system-site-packages = true"
NO_GI = "ModuleNotFoundError: No module named 'gi'"

needs_a_posix_venv = pytest.mark.skipif(
    sys.platform == "win32",
    reason="a venv's interpreter is bin/python here, GCM runs on POSIX only",
)


def make_venv(folder: Path, *, system: bool, gi: str | None) -> None:
    """A real virtual environment at *folder*, made with the standard library as uv makes one.

    `system` is whether it reaches the system's site packages, as its pyvenv.cfg says, and
    `gi` the text of a gi.py in its own site-packages, or `None` for none. A venv with the
    system's site packages and no gi.py imports the machine's own `gi`, if it has one, which
    is the machine's to say: no test relies on that.
    """
    EnvBuilder(system_site_packages=system, clear=True, symlinks=True, with_pip=False).create(
        folder
    )
    if gi is not None:
        site_packages = next(folder.glob("lib/python*/site-packages"))
        (site_packages / "gi.py").write_text(gi, encoding="utf-8")


class FakeUv:
    """uv's two commands on a .venv, which make real virtual environments.

    Measured with uv 0.13.10 on Ubuntu 26.04, where /usr/bin/python3 is 3.14.4 (#605, #657):
    a `uv sync` is asked for the Python in UV_PYTHON, else the one `.python-version` holds,
    and it keeps a .venv that is on that Python and replaces any other with one on uv's own
    Python, which reaches no system site packages and has no `gi`. So here a sync keeps the
    .venv where that request, `PINNED` if the shell has no UV_PYTHON, is the system's Python,
    and replaces it otherwise: with a file that holds a version, as it did before #657, or
    with a shell whose UV_PYTHON names another Python. Taken from that, not measured: `uv venv`
    makes the .venv on the Python --python names, and a sync with no .venv makes a plain one,
    as the vendored task's did in a worktree, where `gi` did not import (#327): `uv sync` has
    no option for the system's site packages.

    `system_gi` is the gi.py that the system's site packages stand for, `BROKEN_GI` for a
    system Python with no PyGObject. `replaces_on_sync` makes every sync replace the .venv,
    whatever it is asked for.
    """

    def __init__(self, *, replaces_on_sync: bool = False, system_gi: str = BENIGN_GI) -> None:
        self.replaces_on_sync = replaces_on_sync
        self.system_gi = system_gi

    def __call__(
        self, cmd: list[str], *, env: dict[str, str], cwd: Path, **_kwargs: object
    ) -> None:
        venv = cwd / ".venv"
        if cmd[:2] == ["uv", "venv"]:
            system = "--system-site-packages" in cmd
            make_venv(venv, system=system, gi=self.system_gi if system else None)
        elif cmd[:2] == ["uv", "sync"]:
            kept = env.get("UV_PYTHON", PINNED) == SYSTEM_PYTHON and not self.replaces_on_sync
            if not (venv.exists() and kept):
                make_venv(venv, system=False, gi=None)


@pytest.fixture
def faked(tmp_path, monkeypatch):
    """Git, which lists the new worktree once made, and a uv that builds real environments.

    The shell has no UV_PYTHON, and a test that wants one sets it. A developer's own shell may
    set it, which would hide the fault a test is about (#605), and a test must not pass
    because of that.
    """
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("UV_PYTHON", raising=False)
    worktree = tmp_path / "worktrees" / BRANCH
    real_run = subprocess.run

    def git(cmd, **kwargs):
        if cmd[0] != "git":
            # `tools.doit.git.subprocess` is the subprocess module, so patching its `run`
            # patches it for the check of the .venv too, which must run the .venv's own
            # interpreter for real, or it would pass whatever the .venv holds.
            return real_run(cmd, **kwargs)
        listing = ""
        if cmd[1:3] == ["worktree", "list"]:
            listing = (
                f"worktree {tmp_path}\nHEAD 1\nbranch refs/heads/main\n\n"
                f"worktree {worktree}\nHEAD 1\nbranch refs/heads/{BRANCH}\n"
            )
        return subprocess.CompletedProcess(cmd, 0, stdout=listing, stderr="")

    uv = MagicMock(side_effect=FakeUv())
    with (
        patch("tools.doit.git.subprocess.run", side_effect=git) as git_run,
        patch("tools.doit.git.run_streamed", uv),
        patch("tools.doit.gcm.run_streamed", uv),
    ):
        yield worktree, git_run, uv


def create_worktree():
    """Run the task's actions in order, as doit does."""
    for action in gcm.task_worktree_create()["actions"]:
        action(branch=BRANCH)


@needs_a_posix_venv
def test_the_venv_is_built_again_from_the_system_python_with_its_packages(faked, monkeypatch):
    worktree, _, uv = faked
    monkeypatch.setenv("VIRTUAL_ENV", "/main/.venv")
    monkeypatch.setenv("UV_CACHE_DIR", "tmp/.uv_cache")

    create_worktree()

    commands = [" ".join(made.args[0]) for made in uv.call_args_list]
    assert commands[-2:] == [
        "uv venv --system-site-packages --python /usr/bin/python3 --clear --quiet",
        "uv sync --all-extras --dev --quiet",
    ], "the venv must be built last, after everything the vendored task runs"
    assert commands[:-2], "the vendored task must run first"
    vendored, venv, sync = uv.call_args_list[-3], uv.call_args_list[-2], uv.call_args_list[-1]
    for ours in (venv, sync):
        assert ours.kwargs["cwd"] == worktree
        # The environment the vendored sync gets: no VIRTUAL_ENV naming the main
        # checkout's .venv, and this checkout's cache rather than one inside the worktree.
        # And the system's Python named, which the vendored sync does not have (#605).
        assert ours.kwargs["env"] == {**vendored.kwargs["env"], "UV_PYTHON": "/usr/bin/python3"}
        assert "VIRTUAL_ENV" not in ours.kwargs["env"]
        assert ours.kwargs["env"]["UV_CACHE_DIR"] == str(Path("tmp/.uv_cache").resolve())


@needs_a_posix_venv
@pytest.mark.parametrize(
    "shell", [None, "3.12", "/usr/bin/python3"], ids=["unset", "another version", "the system's"]
)
def test_uv_python_names_the_system_python_for_both_commands_whatever_the_shell_had(
    faked, monkeypatch, shell
):
    _, _, uv = faked
    if shell is not None:
        monkeypatch.setenv("UV_PYTHON", shell)

    create_worktree()

    venv, sync = uv.call_args_list[-2:]
    assert [venv.args[0][:2], sync.args[0][:2]] == [["uv", "venv"], ["uv", "sync"]]
    for command in (venv, sync):
        assert command.kwargs["env"]["UV_PYTHON"] == "/usr/bin/python3"


def test_the_system_python_is_the_one_the_venv_command_names():
    command = gcm.VENV_COMMAND

    assert command[command.index("--python") + 1] == gcm.SYSTEM_PYTHON == SYSTEM_PYTHON


@needs_a_posix_venv
@pytest.mark.parametrize("shell", [None, "3.12"], ids=["unset", "another version"])
def test_a_shell_that_names_no_python_or_another_still_ends_with_the_system_venv(
    faked, monkeypatch, capsys, shell
):
    """#605: the sync replaced the .venv the venv command had made, and the task said that
    all was well. The file names the system's Python now (#657), which is what keeps the .venv
    in a shell with no UV_PYTHON; a shell that names another Python still has uv take that
    before the file, so the task names UV_PYTHON itself.
    """
    worktree, _, _ = faked
    if shell is not None:
        monkeypatch.setenv("UV_PYTHON", shell)

    create_worktree()

    out = capsys.readouterr().out
    assert "Its .venv is built again from /usr/bin/python3" in out
    assert "Its .venv is not the one CI builds" not in out
    assert FLAG in (worktree / ".venv" / "pyvenv.cfg").read_text(encoding="utf-8")
    assert gcm.ci_venv_problems(worktree / ".venv") == []


def test_the_commands_are_the_ones_ci_runs():
    workflow = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text())
    runs = [step.get("run", "") for job in workflow["jobs"].values() for step in job["steps"]]

    venv, sync = " ".join(gcm.VENV_COMMAND), " ".join(gcm.SYNC_COMMAND)
    assert any(venv in run and sync in run for run in runs), (venv, sync)


def test_a_failed_build_keeps_the_worktree_and_says_what_to_run(faked, capsys):
    _, git_run, uv = faked

    def fail_to_build(cmd, **_kwargs):
        if cmd[:2] == ["uv", "venv"]:
            raise subprocess.CalledProcessError(2, cmd)

    uv.side_effect = fail_to_build

    with pytest.raises(SystemExit) as exited:
        create_worktree()

    assert exited.value.code == 1
    out = capsys.readouterr().out
    # By hand they need the UV_PYTHON the task gives them, as the reader's shell may name
    # another Python, and the sync would then replace the .venv.
    by_hand = "  UV_PYTHON=/usr/bin/python3 "
    assert by_hand + "uv venv --system-site-packages --python /usr/bin/python3 --clear\n" in out
    assert by_hand + "uv sync --all-extras --dev\n" in out
    git_commands = [made.args[0][1:3] for made in git_run.call_args_list]
    assert ["worktree", "remove"] not in git_commands


@needs_a_posix_venv
@pytest.mark.parametrize(
    ("fake", "fragments"),
    [
        pytest.param(
            {"replaces_on_sync": True},
            [FLAG, NO_GI],
            id="a .venv uv replaced with one on its own Python",
        ),
        pytest.param(
            {"system_gi": BROKEN_GI},
            [NO_GI],
            id="the system's site packages, with no PyGObject in them",
        ),
    ],
)
def test_a_check_that_fails_fails_the_task_and_says_what_to_run(faked, capsys, fake, fragments):
    worktree, git_run, uv = faked
    uv.side_effect = FakeUv(**fake)

    with pytest.raises(SystemExit) as exited:
        create_worktree()

    assert exited.value.code == 1
    out = capsys.readouterr().out
    problems = gcm.ci_venv_problems(worktree / ".venv")
    assert len(problems) == len(fragments), problems
    for problem, fragment in zip(problems, fragments, strict=True):
        assert fragment in problem
        assert f"  - {problem}\n" in out, "the output must name each problem"
    assert "Its .venv is not the one CI builds GCM's:\n" in out
    by_hand = "  UV_PYTHON=/usr/bin/python3 "
    assert by_hand + "uv venv --system-site-packages --python /usr/bin/python3 --clear\n" in out
    assert by_hand + "uv sync --all-extras --dev\n" in out
    assert "not on the Python UV_PYTHON names, or else `.python-version`" in out
    assert "sudo apt install python3-gi" in out
    assert "Its .venv is built again" not in out, "a .venv that fails the check is not built"
    git_commands = [made.args[0][1:3] for made in git_run.call_args_list]
    assert ["worktree", "remove"] not in git_commands, "the worktree must be kept"


@needs_a_posix_venv
def test_a_venv_with_the_system_site_packages_and_a_gi_has_no_problem(tmp_path):
    venv = tmp_path / "venv"
    make_venv(venv, system=True, gi=BENIGN_GI)

    assert gcm.ci_venv_problems(venv) == []


@needs_a_posix_venv
def test_a_venv_with_neither_has_both_problems_in_the_order_they_are_asked(tmp_path):
    venv = tmp_path / "venv"
    make_venv(venv, system=False, gi=None)

    problems = gcm.ci_venv_problems(venv)

    assert len(problems) == 2, problems
    flag, gi = problems
    assert str(venv / "pyvenv.cfg") in flag and FLAG in flag
    assert "`import gi` fails" in gi and str(venv / "bin" / "python") in gi
    assert gi.endswith(NO_GI), "the problem is the last line of what the import said"


@needs_a_posix_venv
def test_a_gi_that_does_not_import_is_the_only_problem_of_a_venv_with_the_system_packages(tmp_path):
    venv = tmp_path / "venv"
    make_venv(venv, system=True, gi=BROKEN_GI)

    problems = gcm.ci_venv_problems(venv)

    assert len(problems) == 1, problems
    assert "`import gi` fails" in problems[0]
    assert problems[0].endswith(NO_GI), "the problem is the last line of what the import said"


@needs_a_posix_venv
def test_a_gi_that_imports_does_not_excuse_a_venv_without_the_system_packages(tmp_path):
    venv = tmp_path / "venv"
    make_venv(venv, system=False, gi=BENIGN_GI)

    problems = gcm.ci_venv_problems(venv)

    assert len(problems) == 1, problems
    assert str(venv / "pyvenv.cfg") in problems[0] and FLAG in problems[0]


@needs_a_posix_venv
def test_a_gi_that_fails_without_a_word_is_reported_by_its_exit_status(tmp_path):
    venv = tmp_path / "venv"
    make_venv(venv, system=True, gi="import sys\nsys.exit(3)\n")

    problems = gcm.ci_venv_problems(venv)

    assert len(problems) == 1, problems
    assert problems[0].startswith("`import gi` fails in " + str(venv / "bin" / "python"))
    assert problems[0].endswith(": exit status 3")


@needs_a_posix_venv
def test_a_venv_whose_python_cannot_run_says_so_and_raises_nothing(tmp_path):
    venv = tmp_path / "venv"
    make_venv(venv, system=True, gi=BENIGN_GI)
    (venv / "bin" / "python").unlink()

    problems = gcm.ci_venv_problems(venv)

    assert len(problems) == 1, problems
    assert problems[0].startswith(str(venv / "bin" / "python") + " cannot run: ")


@needs_a_posix_venv
@pytest.mark.parametrize("where", ["its pyvenv.cfg", "what `import gi` says"])
def test_bytes_that_are_not_utf8_are_read_and_raise_nothing(tmp_path, where):
    """The check says what is wrong with a .venv, so a .venv's own bytes cannot make it raise."""
    venv = tmp_path / "venv"
    if where == "its pyvenv.cfg":
        make_venv(venv, system=True, gi=BENIGN_GI)
        config = venv / "pyvenv.cfg"
        config.write_bytes(config.read_bytes() + b"\xff\xfe not text\n")
    else:
        make_venv(
            venv,
            system=True,
            gi="import sys\nsys.stderr.buffer.write(b'\\xff\\xfe not text\\n')\nsys.exit(1)\n",
        )

    problems = gcm.ci_venv_problems(venv)

    assert len(problems) == 1, "the .venv's own python says what is wrong with it"
    assert problems[0].startswith("`import gi` fails in " + str(venv / "bin" / "python"))


@needs_a_posix_venv
def test_the_reason_is_plain_text_whatever_the_shell_colours(tmp_path, monkeypatch):
    """Python 3.13 and later colour a traceback under FORCE_COLOR even into a pipe, measured on
    3.13.18 and 3.14.4, and the reason is its last line. 3.12.3 does not, so there this cannot fail.
    """
    monkeypatch.setenv("FORCE_COLOR", "1")
    monkeypatch.delenv("PYTHON_COLORS", raising=False)
    venv = tmp_path / "venv"
    make_venv(venv, system=True, gi=BROKEN_GI)

    problems = gcm.ci_venv_problems(venv)

    assert len(problems) == 1, problems
    assert problems[0].endswith(NO_GI), "an escape code would end it otherwise"
    assert "\x1b" not in problems[0]


@pytest.mark.parametrize("made", [False, True], ids=["no folder", "an empty folder"])
def test_a_folder_that_is_not_a_venv_is_one_problem_and_raises_nothing(tmp_path, made):
    folder = tmp_path / "not-a-venv"
    if made:
        folder.mkdir()

    problems = gcm.ci_venv_problems(folder)

    assert len(problems) == 1, "it cannot be read, and nothing more can be asked of it"
    assert str(folder / "pyvenv.cfg") in problems[0]
    assert f"{folder} is not a virtual environment" in problems[0]


@needs_a_posix_venv
@pytest.mark.parametrize(
    ("lines", "holds"),
    [
        (["include-system-site-packages = true"], True),
        (["include-system-site-packages=true"], True),
        (["  Include-System-Site-Packages =  TRUE  "], True),
        (["include-system-site-packages = false"], False),
        (["include-system-site-packages = yes"], False),
        (["# include-system-site-packages = true"], False),
        ([], False),
        (["include-system-site-packages = false", "include-system-site-packages = true"], True),
        (["include-system-site-packages = true", "include-system-site-packages = false"], False),
    ],
    ids=[
        "as written",
        "no spaces",
        "case and spaces",
        "false",
        "yes",
        "a comment",
        "no line",
        "the last line counts: true",
        "the last line counts: false",
    ],
)
def test_the_flag_is_read_as_site_py_reads_it_and_only_true_holds(tmp_path, lines, holds):
    """A flag that is not there is not true, though site.py takes it as true: the pyvenv.cfg of
    the venv module (3.14.4) and of uv (0.13.10) has the line, measured, true or false.
    """
    venv = tmp_path / "venv"
    make_venv(venv, system=True, gi=BENIGN_GI)
    config = venv / "pyvenv.cfg"
    kept = [
        row
        for row in config.read_text(encoding="utf-8").splitlines()
        if not row.startswith("include-system-site-packages")
    ]
    config.write_text("\n".join([*kept, *lines]) + "\n", encoding="utf-8")

    problems = gcm.ci_venv_problems(venv)

    assert len(problems) == (0 if holds else 1), problems
    assert all(FLAG in problem for problem in problems)


def test_dodo_installs_the_override_whichever_task_discovery_finds(monkeypatch):
    """Both git.py and gcm.py define task_worktree_create, and discovery's order is rglob's."""
    monkeypatch.setattr(
        "tools.doit.discover_tasks", lambda: {"task_worktree_create": git.task_worktree_create}
    )

    tasks = runpy.run_path(str(REPO / "dodo.py"))

    assert tasks["task_worktree_create"] is gcm.task_worktree_create


def git_in(folder, *args):
    """Run a real git in *folder*, failing the test with what git said."""
    done = subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    """A repository holding this one's .gitignore and an empty tmp/.gitkeep, committed."""
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", os.devnull)
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    repo = tmp_path / "repo"
    (repo / "tmp").mkdir(parents=True)
    shutil.copy(REPO / ".gitignore", repo / ".gitignore")
    (repo / "tmp" / ".gitkeep").touch()
    git_in(repo, "init", "-q")
    # Not `add -f`: that tracks the file under a bare `tmp/` too, and git then lists the
    # folder file by file all the same, which would hide the rule this tries.
    git_in(repo, "add", ".gitignore", "tmp/.gitkeep")
    git_in(repo, "-c", "user.name=GCM", "-c", "user.email=gcm@example.com", "commit", "-qm", ".")
    return repo


def test_a_worktree_with_only_caches_under_tmp_can_be_removed(scratch):
    for cache in (".uv_cache", ".mypy_cache", ".ruff_cache"):
        (scratch / "tmp" / cache).mkdir()
        (scratch / "tmp" / cache / "CACHEDIR.TAG").touch()

    assert git._worktree_leftovers(scratch) == []


def test_anything_else_under_tmp_still_keeps_the_worktree(scratch):
    (scratch / "tmp" / ".uv_cache").mkdir()
    (scratch / "tmp" / ".uv_cache" / "CACHEDIR.TAG").touch()
    (scratch / "tmp" / "notes.md").write_text("someone's notes\n")

    assert git._worktree_leftovers(scratch) == ["!! tmp/notes.md"]


def test_tmp_gitkeep_is_tracked():
    """Git lists tmp/ file by file only while it tracks a file there."""
    git_in(REPO, "ls-files", "--error-unmatch", "tmp/.gitkeep")


@pytest.fixture
def exporting_uv(tmp_path, monkeypatch):
    """uv, which writes the export where it is told and records each command."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))

    def run(cmd, **_kwargs):
        if cmd[:2] == ["uv", "export"]:
            Path(cmd[cmd.index("-o") + 1]).write_text(EXPORTED)
        elif "pip-audit" in cmd:
            assert Path(cmd[-1]).read_text() == EXPORTED, "pip-audit must read the export"

    uv = MagicMock(side_effect=run)
    monkeypatch.setattr("tools.doit.gcm.run_streamed", uv)
    return uv


def run_audit():
    """Run the task's actions in order, as doit does, stopping at a failed one."""
    return all(action() is not False for action in gcm.task_deps_audit()["actions"])


def test_the_audit_reads_an_export_made_outside_the_tree_and_removes_it(exporting_uv):
    assert run_audit()

    export, pip_audit = (made.args[0] for made in exporting_uv.call_args_list)
    requirements = Path(pip_audit[-1])
    assert " ".join(export) == (
        f"uv export --frozen --no-emit-project --all-extras --format requirements-txt "
        f"-o {requirements}"
    )
    assert pip_audit == ["uv", "run", "pip-audit", "-r", str(requirements)]
    assert all(made.kwargs["cwd"] == REPO for made in exporting_uv.call_args_list)
    assert REPO not in requirements.parents, "an export in the tree keeps a merged worktree"
    assert not requirements.parent.exists(), "the export's folder must go once it is read"


@pytest.mark.parametrize("failing", ["export", "pip-audit"])
def test_a_failed_export_or_audit_fails_the_task_and_leaves_nothing(exporting_uv, failing):
    ordinary = exporting_uv.side_effect

    def fail(cmd, **kwargs):
        ordinary(cmd, **kwargs)
        if failing in cmd:
            raise subprocess.CalledProcessError(1, cmd)

    exporting_uv.side_effect = fail

    assert run_audit() is False

    commands = [made.args[0] for made in exporting_uv.call_args_list]
    assert not Path(commands[0][-1]).parent.exists(), "the export's folder must go anyway"
    if failing == "export":
        assert len(commands) == 1, "pip-audit must not run without an export"


def test_a_sandbox_under_tmp_does_not_keep_the_worktree(scratch):
    """`doit app_sandbox` (#506) keeps its HOME in tmp/sandbox_cache, which `*_cache` covers."""
    home = scratch / "tmp" / "sandbox_cache"
    (home / ".config" / "gcm").mkdir(parents=True)
    (home / ".config" / "gcm" / "gcm.conf").write_text("[options]\n")

    assert git._worktree_leftovers(scratch) == []

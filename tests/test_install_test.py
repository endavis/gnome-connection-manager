"""`tools/install_test.sh`, which installs GCM in a clean container and starts it (#563), run on fakes.

The script installs packages and adds a user, so it refuses to run outside a container that is
thrown away, and a test must never let it reach the machine it runs on. Every run gets a HOME,
a TMPDIR and a PATH of its own, and the PATH holds nothing but links to the few harmless programs
the script uses and fakes of the rest: `apt-get`, `dnf`, `useradd`, `runuser`, `chown` and
`xvfb-run`, which note their call and do nothing, bar the last two, which run the command they are
given, as the user they were asked for. The real ones are not on that PATH, so a call the script
gains that has no fake ends in "command not found" and never in the machine's own program.
`install.sh` of the made-up repository is a fake too, and so is the `start_installed.sh` beside
the script's copy, which the real script tests in tests/test_start_installed.py.

The script has a guard against running anywhere else, and no way round it, so a test that is
not about the guard runs a copy of the script's text in which the guard's test is replaced, as
the other two places are that a test needs another value in: the limit of a command that hangs
(`limit=600`, which a test of a hang lowers to 1), and the Python the refusal asks for its
version. `replaced` asserts that each text is there as often as it expects, so a script that
changes one of them fails here, and does not pass for a copy that changed nothing.

A fake that waits does so until the script ends it, by the script's own limit, which a test
lowers; no test waits for a time of its own. Nothing here imports `gnome_connection_manager`:
tests/test_mutmut_config.py fails on a test file that does and is not selected for the mutation
run.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any, NamedTuple

import pytest

if TYPE_CHECKING:
    from collections.abc import Iterator

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tools" / "install_test.sh"
INSTALL_SH = ROOT / "install.sh"
PYPROJECT = ROOT / "pyproject.toml"

# Where the programs the script uses are looked for, whatever the PATH of the run says.
SYSTEM_PATH = "/usr/bin:/bin"
# The only programs of the machine on the PATH of a run: the script's own, and what a fake
# install.sh does to a made-up HOME.
HARMLESS = (
    "bash",
    "cat",
    "cp",
    "dirname",
    "ln",
    "mkdir",
    "mktemp",
    "readlink",
    "rm",
    "sed",
    "tail",
    "timeout",
)
# Every program that changes a system is a fake, and so is the install.sh a made-up repository has.
FAKES = ("apt-get", "dnf", "useradd", "runuser", "chown", "xvfb-run", "install.sh")

# The parts of the script's text a copy of it changes, and how often each is there.
GUARD_TEST = "[[ $EUID == 0 && (-e /.dockerenv || -e /run/.containerenv) ]]"
LIMIT = "limit=600"
PYTHON_ASKED = "$(/usr/bin/python3 -c"

PACKAGE = "./gnome-connection-manager_9.9.9_all.deb"
TAG = "v9.9.9"
LAUNCHER_PATH = ".local/bin/gnome-connection-manager"
GUARD_MESSAGE = "run this as root in a container that is thrown away"
USAGE_MESSAGE = "usage: install_test.sh"
# What the tools go in with, as the script puts them: Xvfb and xwininfo, and nothing they only
# recommend, as a requirement GCM's package forgot would then be brought in by them.
UBUNTU_TOOLS = ["install", "-y", "--no-install-recommends", "xvfb", "xauth", "x11-utils"]
FEDORA_TOOLS = [
    "install",
    "-y",
    "--setopt=install_weak_deps=False",
    "xorg-x11-server-Xvfb",
    "xorg-x11-xauth",
    "xwininfo",
]

pytestmark = pytest.mark.skipif(
    sys.platform == "win32",
    reason="runs a bash script with fake executables, and signals a process",
)

# A program that is a fake: it notes its call, and then does what the first rule that matches
# the call says. A rule is {"tool": name, "on": text of the arguments, "say": text, "status": N,
# "hang": bool}: the text it prints, the status it exits with, or that it waits to be ended, as an
# install does that hangs. Where no rule matches it succeeds, bar `runuser` and `xvfb-run`, which
# run the command they are given, `runuser` as the user it is asked for, which it passes on as
# FAKE_RUN_AS.
FAKE_TOOL = r"""
import json
import os
import sys
import time

name: str = os.path.basename(sys.argv[1])
arguments: list[str] = sys.argv[2:]
noted: tuple[str, ...] = ("DEBIAN_FRONTEND", "FAKE_RUN_AS", "GCM_REPO_URL", "HOME")
with open(os.environ["FAKE_LOG"], "a") as log:
    call = {
        "tool": name,
        "args": arguments,
        "pid": os.getpid(),
        "env": {key: os.environ.get(key) for key in noted},
    }
    log.write(json.dumps(call) + "\n")

for rule in json.loads(os.environ.get("FAKE_RULES", "[]")):
    if rule["tool"] == name and rule["on"] in " ".join(arguments):
        if rule.get("hang"):
            print(rule.get("say", ""), flush=True)
            time.sleep(600)
        print(rule.get("say", ""), file=sys.stderr, flush=True)
        sys.exit(rule.get("status", 1))

if name == "runuser":
    if arguments[0] != "-u" or arguments[2] != "--":
        sys.exit("runuser: this fake knows `runuser -u USER -- COMMAND`")
    os.environ["FAKE_RUN_AS"] = arguments[1]
    os.execvp(arguments[3], arguments[3:])
if name == "xvfb-run":
    if arguments[0] != "-a":
        sys.exit("xvfb-run: this fake knows `xvfb-run -a COMMAND`")
    os.execvp(arguments[1], arguments[1:])
"""


class Call(NamedTuple):
    tool: str
    args: list[str]
    pid: int
    env: dict[str, str | None]

    @property
    def line(self) -> str:
        return " ".join([self.tool, *self.args])


class Run(NamedTuple):
    code: int
    stdout: str
    stderr: str
    calls: list[Call]

    @property
    def output(self) -> str:
        """What the script printed, both streams."""
        return self.stdout + self.stderr

    @property
    def lines(self) -> list[str]:
        """Each call the fakes noted, as a line, in the order they were made."""
        return [call.line for call in self.calls]

    def tool(self, name: str) -> list[Call]:
        return [call for call in self.calls if call.tool == name]


class Rig(NamedTuple):
    home: Path  # HOME of the run, and where install.sh puts the launcher
    scratch: Path  # TMPDIR
    control: Path  # where the fakes note their calls, and a fake install.sh counts its runs
    bin: Path  # the PATH
    tools: Path  # a copy of the script, and the start_installed.sh beside it
    repo: Path  # the made-up repository
    python: Path  # a fake /usr/bin/python3, which says it is Python 3.10

    @property
    def launcher(self) -> Path:
        return self.home / LAUNCHER_PATH

    @property
    def log(self) -> Path:
        return self.control / "calls.jsonl"


def _fake(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    path.chmod(0o755)
    return path


def _python_fake(path: Path, source: str) -> Path:
    """A fake written in Python, run by the interpreter of this test, as isolated as it goes.

    Its file is bash that execs the interpreter with the name it was run as, so that a path
    with a space in it, which a shebang cannot hold, does no harm, and a link to it is a fake of
    another program.
    """
    program = path.with_name(path.name + ".py")
    program.write_text(source, encoding="utf-8")
    command = f"exec {shlex.quote(sys.executable)} -IS {shlex.quote(str(program))}"
    return _fake(path, f'#!/bin/bash\n{command} "$0" "$@"\n')


def system_program(name: str) -> str:
    found = shutil.which(name, path=SYSTEM_PATH)
    assert found, f"this machine has no {name} in {SYSTEM_PATH}"
    return found


def replaced(text: str, old: str, new: str, *, times: int = 1) -> str:
    """The text with `old` replaced, which must be there exactly `times` times."""
    found = text.count(old)
    assert found == times, f"install_test.sh has {old!r} {found} times, and a test expects {times}"
    return text.replace(old, new)


def script_text(
    *, guard_open: bool = True, limit: int | None = None, python: Path | None = None
) -> str:
    """The script's text, with the guard's test replaced by `true` unless it is to stay."""
    text = SCRIPT.read_text(encoding="utf-8")
    if guard_open:
        text = replaced(text, GUARD_TEST, "true")
    if limit is not None:
        text = replaced(text, LIMIT, f"limit={limit}")
    if python is not None:
        text = replaced(text, PYTHON_ASKED, f"$({shlex.quote(str(python))} -c")
    return text


def floor() -> str:
    """The Python GCM needs, as the refusal says it: X.Y of `requires-python = ">=X.Y"`."""
    requires = tomllib.loads(PYPROJECT.read_text(encoding="utf-8"))["project"]["requires-python"]
    assert requires.startswith(">="), f"pyproject.toml asks for Python {requires}"
    return str(requires).removeprefix(">=")


@pytest.fixture
def rig(tmp_path: Path) -> Rig:
    home, scratch, control, bin_dir, tools, repo = (
        tmp_path / name for name in ("home", "scratch", "control", "bin", "tools", "repo")
    )
    for folder in (home, scratch, control, bin_dir, tools, repo):
        folder.mkdir()
    fake_tool = _python_fake(tmp_path / "fake-tool", FAKE_TOOL)
    for name in HARMLESS:
        (bin_dir / name).symlink_to(system_program(name))
    for name in FAKES:
        (bin_dir / name).symlink_to(fake_tool)
    (tools / "start_installed.sh").symlink_to(fake_tool)
    python = _fake(tmp_path / "python3", "#!/bin/bash\necho 3.10\n")
    (repo / "pyproject.toml").write_text(PYPROJECT.read_text(encoding="utf-8"), encoding="utf-8")
    return Rig(home, scratch, control, bin_dir, tools, repo, python)


def write_install_sh(rig: Rig, body: str) -> None:
    """The install.sh of the made-up repository: it notes its call, and then does `body`."""
    (rig.repo / "install.sh").write_text(f'install.sh "$@"\n{body}\n', encoding="utf-8")


def read_calls(rig: Rig) -> list[Call]:
    if not rig.log.exists():
        return []
    return [
        Call(**json.loads(line))
        for line in rig.log.read_text(encoding="utf-8").splitlines()
        if line
    ]


def run_script(
    rig: Rig,
    script: Path,
    *arguments: str,
    rules: list[dict[str, Any]] | None = None,
    timeout: int = 60,
) -> Run:
    """Run the script, in a session of its own, with the PATH, HOME and TMPDIR of the rig."""
    environment = {
        "PATH": str(rig.bin),
        "HOME": str(rig.home),
        "TMPDIR": str(rig.scratch),
        "FAKE_DIR": str(rig.control),
        "FAKE_LOG": str(rig.log),
        "FAKE_RULES": json.dumps(rules or []),
    }
    process = subprocess.Popen(
        [str(script), *arguments],
        env=environment,
        cwd=rig.control,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        start_new_session=True,
    )
    try:
        stdout, stderr = process.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid, signal.SIGKILL)
        process.communicate()
        pytest.fail(f"the script was still running after {timeout} s")
    return Run(process.returncode, stdout, stderr, read_calls(rig))


def run_copy(
    rig: Rig,
    *arguments: str,
    limit: int | None = None,
    python: Path | None = None,
    rules: list[dict[str, Any]] | None = None,
) -> Run:
    """Run the copy of the script that has no guard, beside the fake start_installed.sh."""
    copy = _fake(rig.tools / "install_test.sh", script_text(limit=limit, python=python))
    return run_script(rig, copy, *arguments, rules=rules)


@pytest.fixture(autouse=True)
def _no_fake_is_left(tmp_path: Path) -> Iterator[None]:
    """Ends a fake that a failing test, or a mutant, left waiting: one of an install.sh that is
    run through `bash -s` is not the child `timeout` ends."""
    yield
    log = tmp_path / "control" / "calls.jsonl"
    if not log.exists():
        return
    control = tmp_path / "control"
    for line in log.read_text(encoding="utf-8").splitlines():
        pid = json.loads(line)["pid"]
        # A pid written down may be another process's by now: only the run's own is ended.
        try:
            environment = Path(f"/proc/{pid}/environ").read_bytes().split(b"\0")
        except OSError:
            continue
        if f"FAKE_DIR={control}".encode() in environment:
            os.kill(pid, signal.SIGKILL)


def fails_with(tool: str, on: str, *, hangs: bool = False) -> list[dict[str, Any]]:
    """The rules that make a call fail with apt's own status, or hang after saying one line."""
    if hangs:
        return [{"tool": tool, "on": on, "say": "Reading package lists...", "hang": True}]
    return [{"tool": tool, "on": on, "say": "E: Unable to locate a package", "status": 100}]


def position(run: Run, line: str) -> int:
    """Where in the calls the one that is exactly `line` was made, and a failure if it was not."""
    assert line in run.lines, f"the script never ran `{line}`; it ran {run.lines}"
    return run.lines.index(line)


def test_git_tracks_the_script_as_executable() -> None:
    """CI runs it by its path, so a mode of 100644 in git fails there and nowhere before."""
    listing = subprocess.run(
        ["git", "ls-files", "-s", "--", "tools/install_test.sh"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    assert listing.startswith("100755 "), f"git has the script as {listing!r}: git add it, 0755"


# -- nothing of the machine is reachable ------------------------------------------------------


def test_every_program_that_changes_a_system_is_a_fake_and_the_path_holds_no_other(
    rig: Rig,
) -> None:
    """The real ones are not found at all, so no call the script gains can reach them."""
    for name in ("apt-get", "dnf", "useradd", "runuser", "chown", "xvfb-run"):
        found = shutil.which(name, path=str(rig.bin))
        assert found is not None, f"{name} is not on the PATH of a run"
        assert Path(found).resolve().name == "fake-tool", f"{name} is not a fake"
    assert shutil.which("sudo", path=str(rig.bin)) is None, "sudo is on the PATH of a run"
    assert {path.name for path in rig.bin.iterdir()} == {*HARMLESS, *FAKES}


# -- the guard --------------------------------------------------------------------------------


def test_it_refuses_outside_a_container_and_starts_no_program(rig: Rig) -> None:
    """Run as it is, with every program it could start a fake that notes its call. The guard
    is the script's first test: a script whose guard moved below a command, or that has none,
    shows that command among the calls.

    Where this test itself is run as root in a Docker or Podman container, the guard is right
    to let the script through, and then the fakes are what it runs, and the test says so."""
    run = run_script(rig, SCRIPT, "deb", PACKAGE)

    if os.geteuid() == 0 and (Path("/.dockerenv").exists() or Path("/run/.containerenv").exists()):
        assert GUARD_MESSAGE not in run.stderr, "the guard refused root in a container"
        assert run.calls, "it let root in a container through, and did nothing"
        return
    assert run.code == 1
    assert GUARD_MESSAGE in run.stderr
    assert run.calls == [], f"it ran {run.lines} before it refused"
    assert not rig.launcher.exists()


@pytest.mark.parametrize("euid", [0, 1000])
@pytest.mark.parametrize("docker", [False, True], ids=["no-dockerenv", "dockerenv"])
@pytest.mark.parametrize("podman", [False, True], ids=["no-containerenv", "containerenv"])
def test_the_guard_wants_root_in_a_docker_or_podman_container(
    rig: Rig, tmp_path: Path, euid: int, docker: bool, podman: bool
) -> None:
    """The script's own test, with the numbers and the files it names given values of the test's:
    only root in a container passes, and where it does the next thing it says is its usage."""
    text = script_text(guard_open=False)
    text = replaced(text, "$EUID", str(euid))
    text = replaced(text, "/.dockerenv", str(tmp_path / "dockerenv"))
    text = replaced(text, "/run/.containerenv", str(tmp_path / "containerenv"))
    if docker:
        (tmp_path / "dockerenv").touch()
    if podman:
        (tmp_path / "containerenv").touch()
    copy = _fake(rig.tools / "install_test.sh", text)

    run = run_script(rig, copy)

    assert run.code == 1
    passes = euid == 0 and (docker or podman)
    assert (USAGE_MESSAGE in run.stderr) is passes, run.stderr
    assert (GUARD_MESSAGE in run.stderr) is not passes, run.stderr
    assert run.calls == []


@pytest.mark.parametrize(
    "arguments",
    [
        pytest.param([], id="none"),
        pytest.param(["deb"], id="deb-without-a-package"),
        pytest.param(["rpm", PACKAGE, "more"], id="rpm-with-two"),
        pytest.param(["line", "repo"], id="line-without-a-tag"),
        pytest.param(["refused", "repo", TAG, "more"], id="refused-with-three"),
        pytest.param(["snap", PACKAGE], id="an-unknown-way"),
    ],
)
def test_arguments_it_does_not_know_end_it_with_its_usage_and_start_nothing(
    rig: Rig, arguments: list[str]
) -> None:
    run = run_copy(rig, *arguments)

    assert run.code == 1
    assert USAGE_MESSAGE in run.stderr
    assert run.calls == []


# -- deb and rpm ------------------------------------------------------------------------------


def started_as_a_person(run: Run, rig: Rig) -> None:
    """The start was a `useradd` and then `runuser`, and what it ran was the script's neighbour,
    under xvfb-run, with the package's command: the fake start noted who it was run as."""
    useradd = position(run, run.tool("useradd")[0].line)
    runuser = run.tool("runuser")
    assert len(runuser) == 1
    assert runuser[0].args[:3] == ["-u", "person", "--"]
    assert runuser[0].args[3:] == [
        "xvfb-run",
        "-a",
        str(rig.tools / "start_installed.sh"),
        "/usr/bin/gnome-connection-manager",
    ]
    assert useradd < run.calls.index(runuser[0])
    assert run.tool("useradd")[0].args[-1] == "person"
    start = run.tool("start_installed.sh")
    assert [call.args for call in start] == [["/usr/bin/gnome-connection-manager"]]
    assert start[0].env["FAKE_RUN_AS"] == "person", "GCM was not started as the user it made"


def test_deb_installs_the_package_and_the_tools_before_it_starts_it(rig: Rig) -> None:
    run = run_copy(rig, "deb", PACKAGE)

    assert run.code == 0, run.output
    assert run.lines[0] == "apt-get update", "the lists of an image are empty until it is run"
    package = position(run, f"apt-get install -y {PACKAGE}")
    tools = position(run, f"apt-get {' '.join(UBUNTU_TOOLS)}")
    assert max(package, tools) < position(run, run.tool("useradd")[0].line)
    started_as_a_person(run, rig)
    assert run.tool("dnf") == []
    assert "=== passed: deb on " in run.stdout


def test_rpm_installs_the_package_and_the_tools_before_it_starts_it(rig: Rig) -> None:
    run = run_copy(rig, "rpm", PACKAGE)

    assert run.code == 0, run.output
    package = position(run, f"dnf install -y {PACKAGE}")
    tools = position(run, f"dnf {' '.join(FEDORA_TOOLS)}")
    assert max(package, tools) < position(run, run.tool("useradd")[0].line)
    started_as_a_person(run, rig)
    assert run.tool("apt-get") == []
    assert "=== passed: rpm on " in run.stdout


def test_no_apt_is_asked_a_question(rig: Rig) -> None:
    """Ubuntu 22.04's tzdata asked where the machine is, and both jobs waited for an answer
    until they were cancelled."""
    run = run_copy(rig, "deb", PACKAGE)

    assert run.code == 0, run.output
    assert run.tool("apt-get")
    for call in run.tool("apt-get"):
        assert call.env["DEBIAN_FRONTEND"] == "noninteractive", call.line


# What each of the installs of the two ways is, to make fail in turn: the way, the program, and
# the part of its arguments that names that call alone.
INSTALLS = [
    pytest.param(["deb", PACKAGE], "apt-get", "update", id="deb-the-update"),
    pytest.param(["deb", PACKAGE], "apt-get", f"install -y {PACKAGE}", id="deb-the-package"),
    pytest.param(["deb", PACKAGE], "apt-get", "--no-install-recommends", id="deb-the-tools"),
    pytest.param(["rpm", PACKAGE], "dnf", f"install -y {PACKAGE}", id="rpm-the-package"),
    pytest.param(["rpm", PACKAGE], "dnf", "install_weak_deps=False", id="rpm-the-tools"),
]


@pytest.mark.parametrize(("arguments", "tool", "on"), INSTALLS)
def test_an_install_that_fails_ends_it_with_1_and_its_output_and_starts_nothing(
    rig: Rig, arguments: list[str], tool: str, on: str
) -> None:
    run = run_copy(rig, *arguments, rules=fails_with(tool, on))

    assert run.code == 1
    assert "E: Unable to locate a package" in run.output, "what the command printed is not shown"
    assert "it failed with status 100: " in run.stderr
    assert on in run.calls[-1].line, "it went on after the install that failed"
    assert run.tool("useradd") == []
    assert run.tool("start_installed.sh") == []
    assert "=== passed" not in run.stdout


@pytest.mark.parametrize(("arguments", "tool", "on"), INSTALLS)
def test_an_install_that_hangs_is_ended_and_its_output_is_shown(
    rig: Rig, arguments: list[str], tool: str, on: str
) -> None:
    """With a limit of 1 second: a fake prints a line and waits, and `timeout` ends it, with the
    status it ends a command with."""
    run = run_copy(rig, *arguments, limit=1, rules=fails_with(tool, on, hangs=True))

    assert run.code == 1
    assert "Reading package lists..." in run.stdout, "what the command printed is not shown"
    assert "it failed with status 124: " in run.stderr
    assert on in run.calls[-1].line, "it went on after the install that hung"
    assert run.tool("useradd") == []
    assert run.tool("start_installed.sh") == []


def test_a_start_that_fails_ends_it_without_the_line_that_says_it_passed(rig: Rig) -> None:
    rule = [
        {
            "tool": "start_installed.sh",
            "on": "",
            "say": "start_installed.sh: no window",
            "status": 1,
        }
    ]
    run = run_copy(rig, "deb", PACKAGE, rules=rule)

    assert run.code == 1
    assert "start_installed.sh: no window" in run.stderr
    assert "=== passed" not in run.stdout


# -- line ------------------------------------------------------------------------------------


def installing(current: str | None) -> str:
    """The body of a fake install.sh that installs, and leaves `current` naming `current`: a
    version, or nothing where it is None."""
    link = "" if current is None else f'ln -s "versions/{current}" "$data/current"'
    return f"""
data=$HOME/.local/share/gnome-connection-manager
mkdir -p "$data/versions/$1" "$HOME/.local/bin"
{link}
: > "$HOME/{LAUNCHER_PATH}"
echo "GCM $1 is installed."
"""


def test_line_installs_the_tags_own_install_sh_as_root_and_starts_the_launcher(rig: Rig) -> None:
    write_install_sh(rig, installing(TAG))

    run = run_copy(rig, "line", str(rig.repo), TAG)

    assert run.code == 0, run.output
    [piped] = run.tool("install.sh")
    assert piped.args == [TAG]
    assert piped.env["DEBIAN_FRONTEND"] == "noninteractive"
    # It is the copy that is piped, never the repository itself: git refuses to read the
    # repository of another user, and chown must change nothing of the caller's.
    copy = Path(piped.env["GCM_REPO_URL"] or "")
    assert copy.name == "gcm"
    assert copy.parent.parent == rig.scratch
    assert copy != rig.repo
    assert [call.args for call in run.tool("chown")] == [["-R", "root:root", str(copy)]]
    assert position(run, "chown -R root:root " + str(copy)) < position(run, piped.line)
    # The tools go in after it, and the launcher is what starts, as the user the run is.
    assert position(run, f"apt-get {' '.join(UBUNTU_TOOLS)}") > position(run, piped.line)
    assert [call.args for call in run.tool("xvfb-run")] == [
        ["-a", str(rig.tools / "start_installed.sh"), str(rig.launcher)]
    ]
    [start] = run.tool("start_installed.sh")
    assert start.args == [str(rig.launcher)]
    assert start.env["FAKE_RUN_AS"] is None
    assert run.tool("runuser") == []
    assert run.tool("useradd") == []
    assert "=== passed: line on " in run.stdout


@pytest.mark.parametrize(
    ("current", "named"),
    [
        pytest.param("v0.0.1", "versions/v0.0.1", id="another-version"),
        pytest.param(None, "nothing", id="no-link"),
    ],
)
def test_line_fails_where_current_does_not_name_the_tag(
    rig: Rig, current: str | None, named: str
) -> None:
    write_install_sh(rig, installing(current))

    run = run_copy(rig, "line", str(rig.repo), TAG)

    assert run.code == 1
    assert f"current names {named}, not versions/{TAG}" in run.stderr
    assert run.tool("start_installed.sh") == []
    assert run.tool("apt-get") == [], "it went on to the tools"


def test_line_fails_where_install_sh_fails_and_shows_what_it_said(rig: Rig) -> None:
    write_install_sh(rig, 'echo "install.sh: git is needed" >&2\nexit 7')

    run = run_copy(rig, "line", str(rig.repo), TAG)

    assert run.code == 1
    assert "install.sh: git is needed" in run.output
    assert "it failed with status 7: " in run.stderr
    assert run.tool("start_installed.sh") == []


def test_line_ends_an_install_sh_that_hangs_and_shows_what_it_said(rig: Rig) -> None:
    write_install_sh(rig, "")
    rules = fails_with("install.sh", "", hangs=True)

    run = run_copy(rig, "line", str(rig.repo), TAG, limit=1, rules=rules)

    assert run.code == 1
    assert "Reading package lists..." in run.output
    assert "it failed with status 124: " in run.stderr
    assert run.tool("start_installed.sh") == []


# -- refused ---------------------------------------------------------------------------------

APT_SAYS = 'echo "apt will install what GCM needs: python3 python3-gi"'
LAUNCHER_WRITTEN = f'mkdir -p "$HOME/.local/bin"\n: > "$HOME/{LAUNCHER_PATH}"'


def refusal(status: int = 1) -> str:
    """What install.sh says where /usr/bin/python3, the fake's, is too old for the tag."""
    return (
        f'echo "install.sh: GCM $1 needs Python {floor()} or newer, and /usr/bin/python3 is '
        f'Python 3.10, so GCM was not installed." >&2\nexit {status}'
    )


def refusing(first: str, second: str) -> str:
    """The body of a fake install.sh that does `first` in its first run and `second` in each
    after: the made-up repository is copied afresh by each, so the count is kept outside it."""
    return f"""
n=0
[[ -e $FAKE_DIR/runs ]] && read -r n < "$FAKE_DIR/runs"
echo $((n + 1)) > "$FAKE_DIR/runs"
if ((n == 0)); then
{first}
else
{second}
fi
"""


def test_refused_passes_where_both_runs_refuse_and_only_the_first_asks_apt(rig: Rig) -> None:
    write_install_sh(rig, refusing(f"{APT_SAYS}\n{refusal()}", refusal()))

    run = run_copy(rig, "refused", str(rig.repo), TAG, python=rig.python)

    assert run.code == 0, run.output
    assert len(run.tool("install.sh")) == 2
    assert [call.args for call in run.tool("install.sh")] == [[TAG], [TAG]]
    assert not rig.launcher.exists()
    # Each run's last line is shown, which is what install.sh said.
    assert run.stdout.count(f"needs Python {floor()} or newer") == 2
    assert "=== passed: refused on " in run.stdout


# What a refused run is not to pass for: what a run says and does, the message the script ends
# with, how many runs it had made when it did, and what it shows of what install.sh said: all of
# it where the status or the text was wrong, which is all there is to see of why.
OTHER_TEXT = 'echo "install.sh: something else went wrong" >&2\nexit 1'
REFUSED_FAILURES = [
    pytest.param(
        f"{APT_SAYS}\n{refusal(0)}",
        refusal(),
        "install.sh exited 0,",
        1,
        "needs Python",
        id="first-run-exits-0",
    ),
    pytest.param(
        f"{APT_SAYS}\n{OTHER_TEXT}",
        refusal(),
        "install.sh exited 1,",
        1,
        "something else went wrong",
        id="first-other-text",
    ),
    pytest.param(
        f"{APT_SAYS}\n{LAUNCHER_WRITTEN}\n{refusal()}",
        refusal(),
        "wrote ",
        1,
        "",
        id="first-writes-the-launcher",
    ),
    pytest.param(
        refusal(),
        refusal(),
        'the first run says nowhere "apt will install"',
        1,
        "",
        id="first-no-apt",
    ),
    pytest.param(
        f"{APT_SAYS}\n{refusal()}",
        refusal(0),
        "install.sh exited 0,",
        2,
        "needs Python",
        id="second-run-exits-0",
    ),
    pytest.param(
        f"{APT_SAYS}\n{refusal()}",
        OTHER_TEXT,
        "install.sh exited 1,",
        2,
        "something else went wrong",
        id="second-other-text",
    ),
    pytest.param(
        f"{APT_SAYS}\n{refusal()}",
        f"{LAUNCHER_WRITTEN}\n{refusal()}",
        "wrote ",
        2,
        "",
        id="second-writes-the-launcher",
    ),
    pytest.param(
        f"{APT_SAYS}\n{refusal()}",
        f"{APT_SAYS}\n{refusal()}",
        "install.sh asked apt before it refused",
        2,
        "",
        id="second-asks-apt",
    ),
]


@pytest.mark.parametrize(("first", "second", "message", "runs", "shown"), REFUSED_FAILURES)
def test_refused_fails_where_a_run_does_not_refuse_as_it_should(
    rig: Rig, first: str, second: str, message: str, runs: int, shown: str
) -> None:
    write_install_sh(rig, refusing(first, second))

    run = run_copy(rig, "refused", str(rig.repo), TAG, python=rig.python)

    assert run.code == 1
    assert message in run.stderr
    assert len(run.tool("install.sh")) == runs
    assert shown in run.stdout, "what install.sh said was not shown"
    assert "=== passed" not in run.stdout


def test_refused_with_no_python_at_all_still_ends_by_showing_what_install_sh_said(
    rig: Rig, tmp_path: Path
) -> None:
    """The Python it asks is not there, and a failing assignment must not end the script before
    it has shown the output: that is all there is to see of why install.sh refused."""
    write_install_sh(rig, refusing(f"{APT_SAYS}\n{refusal()}", refusal()))

    run = run_copy(rig, "refused", str(rig.repo), TAG, python=tmp_path / "no-python3")

    assert run.code == 1
    assert f"needs Python {floor()} or newer, and /usr/bin/python3 is Python 3.10" in run.stdout
    assert "and /usr/bin/python3 is Python none" in run.stderr
    assert len(run.tool("install.sh")) == 1


def test_refused_ends_an_install_sh_that_hangs_and_shows_what_it_said(rig: Rig) -> None:
    write_install_sh(rig, "")
    rules = fails_with("install.sh", "", hangs=True)

    run = run_copy(rig, "refused", str(rig.repo), TAG, limit=1, python=rig.python, rules=rules)

    assert run.code == 1
    assert "Reading package lists..." in run.output
    assert "install.sh exited 124, " in run.stderr


# -- what it waits for, which is install.sh's --------------------------------------------------


def test_the_words_it_looks_for_are_those_of_the_real_install_sh() -> None:
    """The fake install.sh of these tests says what the script looks for, so nothing here would
    fail if the real one changed its words: this does."""
    script = SCRIPT.read_text(encoding="utf-8")
    install = INSTALL_SH.read_text(encoding="utf-8")

    asked = re.search(r'^\s*asked="([^"]+)"$', script, re.MULTILINE)
    assert asked, "install_test.sh no longer names what it looks for in the first run"
    assert f'say "{asked.group(1)} what GCM needs: ' in install

    python = re.search(r"^PYTHON=(/usr/bin/python3)$", install, re.MULTILINE)
    assert python, "install.sh no longer runs /usr/bin/python3"
    refusal_asked = re.search(r'^\s*refusal="(needs Python .+)"$', script, re.MULTILINE)
    assert refusal_asked, "install_test.sh no longer says what the refusal is"
    # In install.sh's names: its $PYTHON is /usr/bin/python3, and its $have the version found.
    in_install = (
        refusal_asked.group(1).replace(python.group(1), "$PYTHON").replace("$python", "$have")
    )
    assert f'die "GCM $VERSION_NAME {in_install}$after"' in install
    # And that Python is the one the script asks, which a test replaces the call of.
    assert PYTHON_ASKED in script

"""pytest has to start beside whatever the system's Python has installed (#252, #671).

GCM's virtualenv is built with --system-site-packages, to reach PyGObject, so every
distribution installed for /usr/bin/python3 is on sys.path too, after the venv's own.
pytest loads each pytest11 plugin any of them registers, and imports it from wherever the
import system finds it first. Two of the system's have stopped it before it collected a test:

- platformdirs', from 4.12. On CI the venv had platformdirs 4.11.5, which has no such module,
  and the runner's Python registered the plugin: pytest stopped with ModuleNotFoundError
  (#252).
- libtmux's, where apt's python3-libtmux is installed, as Ubuntu's python3-tmuxp brings it in:
  pytest 9.1.1 refuses the mark it puts on a fixture (#671). CI has no such package, so only a
  test that brings a plugin of its own can fail there.

So pyproject.toml's addopts turn plugin autoload off and name each plugin the virtualenv
brings, by its entry point's name, and `tests/child_pytest.py` gives those options to a pytest
that a test starts in a folder of its own. These tests hold each end of that: a plugin from
outside the virtualenv is not loaded, and each plugin the virtualenv brings is named, since one
left out is not loaded either, and pytest says nothing of it until a test asks for its option.
"""

from __future__ import annotations

import importlib.metadata
import itertools
import os
import subprocess
import sys
import sysconfig
from pathlib import Path
from typing import NamedTuple

import pytest

from tests.child_pytest import plugin_options

REPO = Path(__file__).resolve().parents[1]

# What the plugin of `outsider` writes as it is imported, so that a run shows if it was loaded.
MARK = "gcm_outsider was imported"


def run_pytest(site: Path, cwd: Path, *arguments: str) -> subprocess.CompletedProcess[str]:
    """Run a pytest of its own in *cwd*, with the distributions in *site* on sys.path.

    Every `PYTEST_` variable is dropped, `PYTEST_ADDOPTS` and `PYTEST_PLUGINS` among them: what
    the run loads is then what its command line and a `pyproject.toml` in reach say, and no
    option of the shell this one runs in. No conftest, cache or coverage either: plugins load
    before any of them would matter, and the run must leave nothing behind in the checkout.
    """
    paths = [str(site), os.environ.get("PYTHONPATH", "")]
    environment = {key: value for key, value in os.environ.items() if not key.startswith("PYTEST_")}
    environment["PYTHONPATH"] = os.pathsep.join(path for path in paths if path)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "--noconftest",
            "--collect-only",
            "-q",
            "-p",
            "no:cacheprovider",
            *arguments,
        ],
        capture_output=True,
        text=True,
        timeout=60,
        cwd=cwd,
        env=environment,
        check=False,
    )


@pytest.fixture
def outsider(tmp_path: Path) -> Path:
    """A folder with a plugin of a distribution that the virtualenv does not hold.

    The plugin prints `MARK` to stderr as it is imported, and `gcm_outsider-1.0.dist-info`
    registers it as a pytest11 plugin, as the system's packages register theirs. What comes
    back is the folder, to put on a child's PYTHONPATH.
    """
    site = tmp_path / "site"
    dist_info = site / "gcm_outsider-1.0.dist-info"
    dist_info.mkdir(parents=True)
    (site / "gcm_outsider.py").write_text(
        f"import sys\n\nsys.stderr.write({MARK!r} + '\\n')\n", encoding="utf-8"
    )
    (dist_info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: gcm_outsider\nVersion: 1.0\n", encoding="utf-8"
    )
    (dist_info / "entry_points.txt").write_text(
        "[pytest11]\ngcm_outsider = gcm_outsider\n", encoding="utf-8"
    )
    return site


class Place(NamedTuple):
    """Where a pytest of its own runs, what it collects, and the options of its two runs."""

    cwd: Path
    target: Path
    without_options: list[str]
    with_options: list[str]


def place(where: str, tmp_path: Path) -> Place:
    """The checkout, whose `pyproject.toml` the run reads, or a folder that has none.

    In the checkout, `-o addopts=` is what takes the plugin options away, and `--no-cov`
    keeps the run from writing a coverage file there. In the folder they are given on the
    command line, as `tests/child_pytest.py` gives them to a test's own pytest.
    """
    if where == "checkout":
        return Place(REPO, Path(__file__).resolve(), ["-o", "addopts="], ["--no-cov"])
    folder = tmp_path / "work"
    folder.mkdir()
    probe = folder / "test_probe.py"
    probe.write_text("def test_probe() -> None:\n    pass\n", encoding="utf-8")
    return Place(folder, probe, [], plugin_options())


@pytest.mark.parametrize("where", ["checkout", "folder"])
def test_a_plugin_from_outside_the_virtualenv_is_not_loaded(
    outsider: Path, tmp_path: Path, where: str
) -> None:
    """The system's plugins are not the virtualenv's, so none of them may be loaded (#671).

    `outsider` stands in for one: a plugin that a distribution outside the virtualenv
    registers, which prints a mark as it is imported. The control comes first: with no options
    the run imports it, so that its absence below is the options' doing, and not a run that
    cannot see it. The control's exit code is not asserted, as the system's libtmux fails that
    run here. With the options the run exits 0 and never imports the outsider, in the
    checkout, where `pyproject.toml` gives them, and in a folder, where `plugin_options` does.
    """
    here = place(where, tmp_path)

    control = run_pytest(outsider, here.cwd, *here.without_options, str(here.target))
    assert MARK in control.stderr, control.stdout[-2000:] + control.stderr[-2000:]

    configured = run_pytest(outsider, here.cwd, *here.with_options, str(here.target))
    assert MARK not in configured.stderr, configured.stderr[-2000:]
    assert configured.returncode == 0, configured.stdout[-2000:] + configured.stderr[-2000:]
    assert here.target.name in configured.stdout, configured.stdout[-2000:]


def test_a_system_platformdirs_plugin_does_not_stop_pytest(tmp_path: Path) -> None:
    """A dist-info on its own is what CI had in effect: pytest reads the registration from
    it, and the import finds the venv's platformdirs. It names a module no platformdirs
    has, so the run without the options fails whatever version the venv holds, which also
    shows the registration is seen at all.
    """
    dist_info = tmp_path / "platformdirs-99.0.dist-info"
    dist_info.mkdir()
    (dist_info / "METADATA").write_text(
        "Metadata-Version: 2.1\nName: platformdirs\nVersion: 99.0\n"
    )
    (dist_info / "entry_points.txt").write_text(
        "[pytest11]\nplatformdirs = platformdirs.not_a_module\n"
    )

    unblocked = run_pytest(tmp_path, REPO, "-o", "addopts=", __file__)
    assert unblocked.returncode != 0
    assert "No module named 'platformdirs.not_a_module'" in unblocked.stderr

    configured = run_pytest(tmp_path, REPO, "--no-cov", __file__)
    assert configured.returncode == 0, configured.stdout[-2000:] + configured.stderr[-2000:]
    assert "test_a_system_platformdirs_plugin_does_not_stop_pytest" in configured.stdout


def plugins_in(folders: list[str]) -> dict[str, str]:
    """The pytest11 plugins that the distributions in *folders* register, by entry point name.

    What comes back maps each name to the distribution that registers it. pytest autoloads
    them as this does, from each distribution's `entry_points.txt`, and registers each by its
    entry point's name, which is what `-p` takes. It is not always a module's:
    `hypothesispytest` is `_hypothesis_pytestplugin`.
    """
    return {
        entry.name: distribution.metadata["Name"]
        for distribution in importlib.metadata.distributions(path=folders)
        for entry in distribution.entry_points
        if entry.group == "pytest11"
    }


def the_virtualenvs_own_folders() -> list[str]:
    """Where this environment installs its packages. apt's, which it only sees, are elsewhere."""
    return sorted({sysconfig.get_path("purelib"), sysconfig.get_path("platlib")})


def test_every_plugin_the_virtualenv_brings_is_named_and_no_other() -> None:
    """Autoload is off, so a plugin that addopts do not name is never loaded, and nothing says so.

    The names in `pyproject.toml` and the plugins the virtualenv brings must be the same set.
    One left out stays unseen until a test uses its option, and without Hypothesis's a plain
    run says nothing at all. One named that the virtualenv does not bring is the system's, or
    has gone. The second assertion is also why a scan of the wrong folder cannot pass: it
    finds nothing, so the first misses nothing, but none of the names is found either.
    """
    brought = plugins_in(the_virtualenvs_own_folders())
    options = plugin_options()
    named = {name for flag, name in itertools.pairwise(options) if flag == "-p"}

    unnamed = {name: brought[name] for name in sorted(set(brought) - named)}
    assert not unnamed, (
        "the virtualenv brings plugins that addopts in pyproject.toml do not name, so pytest "
        "never loads them (#671). Add to addopts: "
        + ", ".join(f'"-p", "{name}" ({dist})' for name, dist in unnamed.items())
    )
    foreign = sorted(named - set(brought))
    assert not foreign, (
        f"addopts in pyproject.toml name {foreign}, but no distribution in "
        f"{the_virtualenvs_own_folders()} registers a pytest11 plugin of that name. A plugin "
        "of the system's stays unloaded on purpose (#252, #671), and a name is the entry "
        "point's, which is not always the module's: see the distribution's entry_points.txt."
    )


def test_a_plugin_that_a_new_dependency_brings_is_seen(outsider: Path) -> None:
    """The scan that holds addopts to the virtualenv reads a plugin as pytest would find it.

    The same scan, over the folder that `outsider` writes a distribution to. A scan that
    looked for another group, or at the wrong files, would see none, and the test above would
    then miss every plugin that a new dependency brings.
    """
    assert plugins_in([str(outsider)]) == {"gcm_outsider": "gcm_outsider"}


def test_plugin_options_are_those_of_addopts_and_no_others() -> None:
    """What a pytest of a test's own is given: the plugin options, and none of the rest.

    A mixed list goes in. Coverage, deselected tests and every other option stay behind, as
    a folder that holds no GCM test, and no package to measure, has no use for them.
    """
    addopts = [
        "-ra",
        "--cov=gnome_connection_manager",
        "--disable-plugin-autoload",
        "-p",
        "pytest_cov",
        "--deselect=tests/test_x.py::test_y",
        "-p",
        "xdist.looponfail",
        "--strict-markers",
    ]

    assert plugin_options(addopts) == [
        "--disable-plugin-autoload",
        "-p",
        "pytest_cov",
        "-p",
        "xdist.looponfail",
    ]
    assert plugin_options([]) == []
    # With no list given, the list is GCM's addopts, which turn autoload off.
    assert "--disable-plugin-autoload" in plugin_options()

"""What GCM's packages declare, held to one list: the Makefile's recipes (#273).

`tools/packages.py` reads them. These hold the README's tables, `tests/test_install.py`'s
lists and the desktop entry to them. In CI, a job builds both packages and holds what fpm
wrote into them to the same reading, which needs fpm and rpmbuild, so it is not a test.

One test holds the `install` recipe, which both package recipes run first, to the image
files the glade file names (#545).

One holds both recipes' Python to `pyproject.toml`'s `requires-python` (#564). The tests of
`built_deb` give it `dpkg-deb -f`'s output written out, so they need no dpkg-deb, and nor
do they depend on the real recipe: the next raise of the floor does not break them.

The rest hold what a package must contain (#626). `wanted_files` and `content_problems` are
given made-up lists of what git tracks and what a package holds, so they need no git,
dpkg-deb or rpm, and `held_by_deb` and `held_by_rpm` are given what those print, written out.
Only the tests that name the real tree run git, in this checkout. Each case of the check is
one a test fails without: the stray files, the modes and the links that it must report.

The modules are in a folder of GCM's own, `MODULES`, and each command in `/usr/bin` is a copy of
`tools/packaged_command.py`, which puts that folder on the path (#563). Three files must agree on
the folder, and three on the commands: the tests of that hold each to the others, and run the
file with a made-up folder, as nothing else starts a package's command before a release's tag.
"""

from __future__ import annotations

import ast
import io
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tarfile
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import yaml

from tests import test_install
from tools.packages import (
    ALSO_HELD,
    DATA,
    LEFT_OUT,
    MODULES,
    Wanted,
    built_deb,
    content_problems,
    declared,
    differences,
    explained,
    held_by_deb,
    held_by_rpm,
    names,
    recipe,
    tracked_by_git,
    tracked_files,
    tree_wants,
    unversioned,
    variable,
    wanted_files,
)
from tools.packages import (
    main as packages_main,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

REPO = Path(__file__).resolve().parents[1]
MAKEFILE = (REPO / "Makefile").read_text(encoding="utf-8")
README = (REPO / "README.md").read_text(encoding="utf-8")

# A word of a recipe as install.sh can read it: a package, alternatives, `a|b`, or a package
# and the version it needs, `python3 >= 3.12`. install.sh keeps the first word of it.
NAME = r"[a-z0-9][a-z0-9.+-]*"
WORD = rf"{NAME}(?:\|{NAME})*|{NAME} >= [0-9]+(?:\.[0-9]+)*"

# The README's one row that names programs neither package declares, as decided in #302
# and again in #273: GCM runs a VNC viewer only where gtk-vnc, which both install, is
# missing.
UNDECLARED = {"`tigervnc-viewer` or `xtightvncviewer`"}


def table(heading: str) -> list[list[str]]:
    """The cells of each row of the first table under `heading` in the README."""
    section = README.split(f"\n### {heading}\n", 1)[1].splitlines()
    start = next(i for i, line in enumerate(section) if line.startswith("|"))
    rows = []
    for line in section[start:]:
        if not line.startswith("|"):
            break
        rows.append(line)
    return [[cell.strip() for cell in row.strip("|").split("|")] for row in rows[2:]]


def packages(cell: str) -> list[str]:
    """The packages a README cell names, `a` or `b` as the recipe writes it, `a|b`."""
    named = []
    for part in re.split(r", or another .*$| and ", cell):
        names = re.findall(r"`([^`]+)`", part)
        if names:
            named.append("|".join(names))
    return named


def test_every_package_is_one_word_install_sh_can_read() -> None:
    """install.sh reads the .deb's recipe a word at a time, so `'a | b'` would reach apt as
    `'a`. Alternatives are `'a|b'`, and the rpm's tags are what fpm takes as they are. A
    required version is one word too, `'python3 >= 3.12'`, which install.sh reads as its first
    word, the package. So a version goes on a package alone: inside an alternative it would
    drop the alternatives after it, as install.sh keeps only the first word (#564)."""
    for target in ("deb", "rpm"):
        for relation, named in declared(MAKEFILE, target).items():
            assert named, f"the {target} recipe {relation} nothing"
            for package in named:
                assert re.fullmatch(WORD, package), f"{target} {relation}: {package!r}"


@pytest.mark.parametrize(
    ("word", "readable"),
    [
        ("python3", True),
        ("freerdp3-x11|freerdp2-x11", True),
        ("python3 >= 3.12", True),
        ("a >= 1|b", False),
        ("python3>=3.12", False),
        ("python3 > 3.12", False),
        ("python3 (>= 3.12)", False),
        ("a | b", False),
        ("'python3", False),
    ],
)
def test_a_version_is_allowed_on_a_package_alone(word: str, readable: bool) -> None:
    """The rule above on words written out: `>=` and a number after a package, and no version
    in an alternative or in dpkg's form, which a recipe does not use (#564)."""
    assert bool(re.fullmatch(WORD, word)) is readable


def test_the_readme_names_what_the_deb_depends_on() -> None:
    rows = table("Runtime dependencies")

    assert sorted(packages(row[0])[0] for row in rows) == sorted(
        unversioned(package) for package in declared(MAKEFILE, "deb")["depends"]
    )


def test_the_readme_names_what_the_rpm_requires() -> None:
    """A cell may name more than one package: the GTK row names `gtk3` and
    `gobject-introspection`, which holds the cairo typelib GTK's needs (#563). Each name of the
    column counts, once, as `python3-gobject` is in two rows: a name left out of the README, or
    one the recipe lacks, is a difference."""
    rows = table("Runtime dependencies")

    assert sorted({name for row in rows for name in packages(row[1])}) == sorted(
        unversioned(package) for package in declared(MAKEFILE, "rpm")["depends"]
    )


def test_the_readme_names_the_optional_programs_the_deb_declares() -> None:
    deb = declared(MAKEFILE, "deb")
    rows = [row for row in table("Optional programs") if row[0] not in UNDECLARED]

    assert sorted(name for row in rows for name in packages(row[0])) == sorted(
        deb["recommends"] + deb["suggests"]
    )


def test_the_readme_names_the_optional_programs_the_rpm_declares() -> None:
    rpm = declared(MAKEFILE, "rpm")
    rows = [row for row in table("Optional programs") if row[0] not in UNDECLARED]

    assert sorted(name for row in rows for name in packages(row[1])) == sorted(
        rpm["recommends"] + rpm["suggests"]
    )


def test_the_readme_says_which_optional_programs_are_installed_without_asking() -> None:
    """Only what the .deb recommends, which apt installs as it does what GCM needs: the
    VNC library, and the ssh client (#626). The README is read with its whitespace
    collapsed, so that rewrapping a paragraph cannot break the comparison."""
    readme = " ".join(README.split())

    assert declared(MAKEFILE, "deb")["recommends"] == ["gir1.2-gtk-vnc-2.0", "openssh-client"]
    assert (
        "Only `gir1.2-gtk-vnc-2.0` and `openssh-client` are installed with GCM without asking"
        in readme
    )
    assert declared(MAKEFILE, "rpm")["recommends"] == ["gtk-vnc2", "openssh-clients"]
    assert "The `.rpm` recommends `gtk-vnc2` and `openssh-clients` and suggests the rest" in readme


def test_the_readme_says_what_gcm_does_without_an_ssh_client() -> None:
    """GCM says what is missing when it is needed, and the README says that of every optional
    program, the ssh client included (#700). It excepted the client until then (#626): the tab
    of an SSH host stayed empty, as `note_child_pid` dropped the spawn's error. A host with a
    stored password still runs `/usr/bin/ssh` through `ssh.expect`, and nothing else, so where
    ssh is only in another folder it shows Expect's own error. The README leaves that to
    docs/design/packaging.md, and this holds the path it names."""
    readme = " ".join(README.split())
    script = (REPO / "data" / "scripts" / "ssh.expect").read_text(encoding="utf-8")

    assert 'set cmd "/usr/bin/ssh"' in script
    assert "GCM says what is missing when it is needed. Only" in readme
    for exception in ("except for the ssh client", "stays empty", "couldn't execute"):
        assert exception not in readme


def test_the_install_tests_expect_what_the_deb_declares() -> None:
    """tests/test_install.py checks install.sh against lists of its own, which must be the
    recipe's: what it depends on and recommends, and git, and each suggestion's first
    alternative, which is what install.sh installs. A version is no part of it: of
    `'python3 >= 3.12'`, install.sh reads only the package, its first word (#564)."""
    deb = {
        relation: [unversioned(package) for package in named]
        for relation, named in declared(MAKEFILE, "deb").items()
    }
    suggests = [package.split("|") for package in deb["suggests"]]

    assert [*deb["depends"], *deb["recommends"], "git"] == test_install.PACKAGES
    assert [package[0] for package in suggests] == test_install.OPTIONAL
    assert [name for package in suggests for name in package[1:]] == test_install.ALTERNATIVES


def test_the_packages_require_the_python_pyproject_requires() -> None:
    """`requires-python` is GCM's floor, and both recipes declare it in one form, as one
    quoted word: `-d 'python3 >= 3.12'` while the floor is 3.12. Both declared `python3` with
    no version before, which Ubuntu 22.04's Python 3.10 satisfies (#564). A raise of the floor
    that misses the Makefile fails here, and the message names what to write."""
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))
    required = pyproject["project"]["requires-python"]
    floor = re.fullmatch(r">=\s*(\d+\.\d+)", required)
    assert floor, f"requires-python is {required!r}, not a floor this test can read"
    wanted = f"python3 >= {floor.group(1)}"

    for target in ("deb", "rpm"):
        depends = declared(MAKEFILE, target)["depends"]
        assert wanted in depends, (
            f"pyproject.toml requires Python {floor.group(1)}+, and the {target} recipe "
            f"depends on {depends}: write -d '{wanted}' in both recipes"
        )


# A recipe and the control fields of the .deb it builds, as `dpkg-deb -f` prints them, written
# out in full. dpkg prints a relation in one form whatever spacing the control file had, so a
# version is `python3 (>= 3.12)` and an alternative `a | b` (measured with dpkg 1.22.6).
DEB_RECIPE = """\
PKG_DESCRIPTION="A description"
PKG_MAINTAINER="A Maintainer <maintainer@example.org>"

deb: install
\tfpm -t deb \\
\t\t-d 'python3 >= 3.12' \\
\t\t-d python3-gi \\
\t\t--deb-recommends c \\
\t\t--deb-suggests 'a|b' \\
\t\tusr
"""
DPKG_DEB_FIELDS = {
    "Depends": "python3 (>= 3.12), python3-gi",
    "Recommends": "c",
    "Suggests": "a | b",
    "Description": "A description",
    "Maintainer": "A Maintainer <maintainer@example.org>",
}


def read_deb(monkeypatch: pytest.MonkeyPatch, depends: str) -> dict[str, object]:
    """`built_deb` of a .deb whose Depends field `dpkg-deb -f` prints as `depends`, and whose
    other fields are DPKG_DEB_FIELDS's. Nothing runs dpkg-deb."""
    printed = {**DPKG_DEB_FIELDS, "Depends": depends}

    def dpkg_deb(command: list[str]) -> str:
        assert command[:2] == ["dpkg-deb", "-f"], command
        return printed[command[3]] + "\n"

    monkeypatch.setattr("tools.packages._run", dpkg_deb)
    return built_deb("gnome-connection-manager.deb")


def test_a_deb_that_declares_what_the_recipe_says_differs_in_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The version dpkg-deb prints as `python3 (>= 3.12)` is the recipe's `python3 >= 3.12`,
    and the alternative it prints as `a | b` is the recipe's `a|b`."""
    found = read_deb(monkeypatch, DPKG_DEB_FIELDS["Depends"])

    assert found["depends"] == ["python3 >= 3.12", "python3-gi"]
    assert found["suggests"] == ["a|b"]
    assert differences(DEB_RECIPE, "deb", found) == []


@pytest.mark.parametrize(
    "depends",
    [
        pytest.param("python3, python3-gi", id="no version"),
        pytest.param("python3 (>> 3.12), python3-gi", id="another operator"),
    ],
)
def test_a_deb_that_does_not_declare_the_recipes_python_is_reported(
    monkeypatch: pytest.MonkeyPatch, depends: str
) -> None:
    """The check CI makes of a built .deb must fail where fpm wrote no floor, and where it
    wrote another relation: converting any operator to `>=` would hide the second."""
    problems = differences(DEB_RECIPE, "deb", read_deb(monkeypatch, depends))

    assert len(problems) == 1
    assert problems[0].startswith("deb depends: ")


@pytest.mark.parametrize(
    ("word", "package"),
    [("python3 >= 3.12", "python3"), ("python3", "python3"), ("a|b", "a|b")],
)
def test_unversioned_gives_the_first_word_of_a_recipes_word(word: str, package: str) -> None:
    assert unversioned(word) == package


def test_names_gives_apt_the_package_and_not_its_version() -> None:
    """CI asks apt for each name `--names deb` lists, so a name holding a space, as
    `python3 >= 3.12` does, would be asked for as more than one (#564)."""
    named = names(MAKEFILE, "deb")

    assert "python3" in named
    assert [name for name in named if " " in name] == []


def test_the_description_fits_a_synopsis() -> None:
    """The .deb's Description and the .rpm's Summary, which Debian keeps under 80
    characters, without a full stop at the end. The Python package's, which the .deb
    installs with GCM, is the same."""
    description = variable(MAKEFILE, "PKG_DESCRIPTION")
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))

    assert len(description) < 80
    assert not description.endswith(".")
    assert pyproject["project"]["description"] == description


def test_the_desktop_entry_has_no_deprecated_keys() -> None:
    """desktop-file-validate warned that `Encoding` is deprecated. CI's package job runs it
    on the entry, and fails on anything it reports."""
    entry = (REPO / "gnome-connection-manager.desktop").read_text(encoding="utf-8")

    assert not re.search(r"^Encoding=", entry, re.MULTILINE)
    if shutil.which("desktop-file-validate"):
        checked = subprocess.run(
            ["desktop-file-validate", str(REPO / "gnome-connection-manager.desktop")],
            capture_output=True,
            text=True,
            check=False,
        )
        assert (checked.returncode, checked.stdout + checked.stderr) == (0, "")


def test_no_package_runs_a_script() -> None:
    """The postinst ran xdg-desktop-menu, which the packages only suggest, and left the
    .deb half-configured without it, and without /usr/share/desktop-directories. dpkg's
    and rpm's desktop-file-utils triggers update the desktop database (#273)."""
    for target in ("deb", "rpm"):
        words = recipe(MAKEFILE, target)
        scripts = [word for word in words if word.startswith(("--after-", "--before-"))]
        assert scripts == [], f"the {target} recipe runs {scripts}"
    assert not (REPO / "postinst").exists()


def test_every_image_the_glade_names_is_installed_beside_it() -> None:
    """GtkBuilder looks for an image in the glade file's own folder, `ui/`. Both package
    recipes run `install` first, and it left out `icon.png`, so the About dialog's logo and
    the main window's icon were a 16x16 stand-in (#545)."""
    ui = REPO / "data" / "ui"
    glade = (ui / "gnome-connection-manager.glade").read_text(encoding="utf-8")
    image = r'<property name="[^"]+"[^>]*>([^<>]+\.(?:png|gif|svg|jpe?g|xpm|ico))</property>'
    names: set[str] = set(re.findall(image, glade))
    install = re.search(r"^install:.*?(?=^[\w.-]+:|\Z)", MAKEFILE, re.MULTILINE | re.DOTALL)

    assert {"icon.png", "donate.gif"} <= names
    assert install, "the Makefile has no install target"
    for name in sorted(names):
        copy = rf"^\tcp data/ui/{re.escape(name)} \$\(DATADIR\)/ui/$"
        assert (ui / name).is_file(), f"the glade file names {name}, and data/ui lacks it"
        assert re.search(copy, install.group(), re.MULTILINE), f"install does not copy {name}"


def test_ci_checks_the_two_packages_it_builds() -> None:
    """The `package` job builds both packages and then hands both to `tools/packages.py`, which
    checks what they declare and hold (#626): one left out of the line would go unchecked."""
    workflow = (REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8")
    steps = yaml.safe_load(workflow)["jobs"]["package"]["steps"]
    runs = [str(step.get("run", "")).strip() for step in steps]

    build = runs.index("make deb rpm")
    check = runs.index(
        "python3 tools/packages.py gnome-connection-manager_*_all.deb "
        "gnome-connection-manager-*.noarch.rpm"
    )
    assert build < check


def expand_make(text: str) -> str:
    """`text` with each `$(NAME)` in it replaced by the Makefile's `NAME`, as `make` does."""
    for _ in range(10):
        found = re.search(r"\$\((\w+)\)", text)
        if found is None:
            return text
        text = text.replace(found[0], variable(MAKEFILE, found[1]))
    raise AssertionError(f"{text} does not settle")


def install_recipe() -> str:
    """The text of the Makefile's `install` target, which both package recipes run first."""
    found = re.search(r"^install:.*?(?=^[\w.-]+:|\Z)", MAKEFILE, re.MULTILINE | re.DOTALL)
    assert found, "the Makefile has no install target"
    return found.group()


def paths_added_to_sys_path(source: str) -> list[str]:
    """Each string `source` gives to `sys.path.insert` or `sys.path.append`, in the order of the
    calls, read from its syntax tree."""
    added: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr in ("insert", "append")
            and ast.unparse(node.func.value) == "sys.path"
        ):
            added.extend(
                argument.value
                for argument in node.args
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str)
            )
    return added


PACKAGED_COMMAND = REPO / "tools" / "packaged_command.py"


def test_the_modules_are_where_the_recipe_puts_them_and_the_commands_look() -> None:
    """Three files name the folder of GCM's modules, and each must say the same one:
    `MODULES`, which CI's check of a built package wants the modules under; the `install`
    recipe, where pip puts them; and `tools/packaged_command.py`, the file each command in
    `/usr/bin` is a copy of, which puts that folder on the path. Where the recipe and
    `MODULES` agree and the command looks elsewhere, CI's `package` job passes, as it reads
    what the packages hold and starts nothing, and GCM ends with a `ModuleNotFoundError` the
    first time it is started: by a release's install tests, or by a user. The recipe's
    folder is read with the Makefile's own variables filled in, so that a renamed variable
    is a difference too."""
    staging = expand_make("$(TMPINSTALLDIR)")
    target = re.search(r"^\tpip3 install .*--target=(\S+)", install_recipe(), re.MULTILINE)
    assert target, "the install recipe has no `pip3 install --target=`"
    in_package = expand_make(target[1]).removeprefix(staging)

    assert expand_make("$(DATADIR)") == f"{staging}{DATA}"
    assert MODULES.startswith(f"{DATA}/")
    assert in_package == MODULES
    assert paths_added_to_sys_path(PACKAGED_COMMAND.read_text(encoding="utf-8")) == [MODULES]


def test_each_command_of_pyproject_is_a_copy_of_the_one_file_that_runs_main() -> None:
    """Every command in `/usr/bin` is a copy of `tools/packaged_command.py`, so the recipe's
    list must be the commands of `pyproject.toml`, scripts and gui-scripts, and no other: a
    command added there and not here is not installed, and one named here and not there has no
    entry point. Each must name `gnome_connection_manager.__main__:main`, the function that
    file runs: a command naming another would be installed, and run `main` all the same."""
    pyproject = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    declared_commands = {**pyproject["scripts"], **pyproject["gui-scripts"]}
    loop = re.search(r"for command in ([^;]+);\s*do\b(.*?)\bdone", install_recipe(), re.DOTALL)
    assert loop, "the install recipe has no `for command in ...; do ... done`"
    copied = re.search(
        r"\binstall -m 755 tools/packaged_command\.py \$\(TMPINSTALLDIR\)/usr/bin/\$\$command\b",
        loop[2],
    )
    imported = [
        f"{node.module}:{alias.name}"
        for node in ast.walk(ast.parse(PACKAGED_COMMAND.read_text(encoding="utf-8")))
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if node.module and node.module.startswith("gnome_connection_manager")
    ]

    assert sorted(loop[1].split()) == sorted(declared_commands)
    assert copied, "the loop does not install tools/packaged_command.py as each command"
    assert imported == ["gnome_connection_manager.__main__:main"]
    assert set(declared_commands.values()) == set(imported)


def test_a_packaged_command_runs_main_from_its_own_folder_before_any_other(
    tmp_path: Path,
) -> None:
    """The file is run by a real Python, a copy whose folder is a made-up one: its `main` returns
    7, and the command must exit with that. The same package, whose `main` returns 9, is on
    `PYTHONPATH`, as another copy of GCM would be on the path of whoever has one installed:
    appended instead of put in front, the folder would lose to it, and a package would start
    some other GCM, or none. Nothing else starts a package's command before a release's tag."""
    folders: dict[str, Path] = {}
    for name, status in (("modules", 7), ("other", 9)):
        package = tmp_path / name / "gnome_connection_manager"
        package.mkdir(parents=True)
        (package / "__init__.py").write_text("", encoding="utf-8")
        (package / "__main__.py").write_text(
            f"def main() -> int:\n    return {status}\n", encoding="utf-8"
        )
        folders[name] = tmp_path / name
    source = PACKAGED_COMMAND.read_text(encoding="utf-8")
    assert source.count(json.dumps(MODULES)) == 1
    command = tmp_path / "bin" / "gcm"
    command.parent.mkdir()
    command.write_text(
        source.replace(json.dumps(MODULES), json.dumps(str(folders["modules"]))),
        encoding="utf-8",
    )

    ran = subprocess.run(
        [sys.executable, str(command)],
        env={**os.environ, "PYTHONPATH": str(folders["other"])},
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert (ran.returncode, ran.stderr) == (7, "")


# What a package must hold (#626). A small tree, as `git ls-files -s -z` has it: one file of
# each kind, a module git has executable, and files under `docs/`, `tools/` and `tests/` that
# no package holds. Its pyproject and desktop entry follow, and what each gives.
TRACKED = {
    "data/style.css": False,
    "data/ui/icon.png": False,
    "data/scripts/ssh.expect": True,
    "src/gnome_connection_manager/__init__.py": False,
    "src/gnome_connection_manager/app.py": True,
    "src/gnome_connection_manager/utils/hosts.py": False,
    "lang/de_DE.po": False,
    "lang/de/LC_MESSAGES/gcm-lang.mo": False,
    "docs/guide.md": False,
    "tools/packages.py": True,
    "tests/test_packages.py": False,
    "Makefile": False,
}
PYPROJECT = """\
[project]
name = "gnome-connection-manager"

[project.scripts]
gcm = "gnome_connection_manager.__main__:main"

[project.gui-scripts]
gcm-gui = "gnome_connection_manager.__main__:main"
"""
ENTRY = "[Desktop Entry]\nName=GCM\nExec=gcm\nIcon=gcm-icon\n"
ENTRY_FILE = "gnome-connection-manager.desktop"
MODULE_DIR = f"{MODULES}/gnome_connection_manager"
WANTED = {
    f"{DATA}/style.css": Wanted("data/style.css", False),
    f"{DATA}/ui/icon.png": Wanted("data/ui/icon.png", False),
    f"{DATA}/scripts/ssh.expect": Wanted("data/scripts/ssh.expect", True),
    f"{MODULE_DIR}/__init__.py": Wanted("src/gnome_connection_manager/__init__.py", False),
    f"{MODULE_DIR}/app.py": Wanted("src/gnome_connection_manager/app.py", False),
    f"{MODULE_DIR}/utils/hosts.py": Wanted("src/gnome_connection_manager/utils/hosts.py", False),
    f"{DATA}/lang/de/LC_MESSAGES/gcm-lang.mo": Wanted("lang/de_DE.po", False),
    "/usr/bin/gcm": Wanted("pyproject.toml [project.scripts]", True),
    "/usr/bin/gcm-gui": Wanted("pyproject.toml [project.gui-scripts]", True),
    f"/usr/share/applications/{ENTRY_FILE}": Wanted(ENTRY_FILE, False),
    "/usr/share/pixmaps/gcm-icon.png": Wanted(f"{ENTRY_FILE} Icon=", False),
}
DIRECTORY = stat.S_IFDIR | 0o755


def held_as_built(target: str) -> dict[str, int]:
    """What a `target` package holds that has what the tree says and what the tools add: each
    file asked for, with the mode a build gives it, the folders above them, the .pyc pip
    compiles, the `.po` sources, pip's record, and in the .deb the changelog fpm writes."""
    held = {
        path: stat.S_IFREG | (0o775 if want.executable else 0o664) for path, want in WANTED.items()
    }
    held.update(dict.fromkeys(["/", "/usr", "/usr/bin", DATA, f"{DATA}/ui", MODULE_DIR], DIRECTORY))
    for pycache in (f"{MODULE_DIR}/__pycache__/app", f"{MODULE_DIR}/utils/__pycache__/hosts"):
        held[f"{pycache}.cpython-312.pyc"] = stat.S_IFREG | 0o664
    held[f"{DATA}/lang/de_DE.po"] = stat.S_IFREG | 0o664
    for record in ("METADATA", "RECORD", "licenses/LICENSE"):
        held[f"{MODULES}/gnome_connection_manager-2.3.0.dist-info/{record}"] = stat.S_IFREG | 0o664
    if target == "deb":
        held["/usr/share/doc/gnome-connection-manager/changelog.gz"] = stat.S_IFREG | 0o644
    return held


def test_gits_listing_gives_each_path_and_whether_it_is_executable() -> None:
    """An entry is `<mode> <object> <stage>`, a tab and the path, ended by a NUL, and the path
    may hold a space, so splitting on whitespace would cut it. The last entry ends in a NUL
    too, so nothing is left after it."""
    listing = (
        "100644 1111111111111111111111111111111111111111 0\tdata/a file.txt\0"
        "100755 2222222222222222222222222222222222222222 0\tdata/scripts/run\0"
        "120000 3333333333333333333333333333333333333333 0\tdata/link\0"
        "100644 4444444444444444444444444444444444444444 0\tdata/two\nlines\0"
    )

    assert tracked_files(listing) == {
        "data/a file.txt": False,
        "data/scripts/run": True,
        "data/link": False,
        "data/two\nlines": False,
    }
    assert tracked_files("") == {}


def test_each_tracked_file_is_wanted_where_gcm_looks_for_it() -> None:
    """Every file of `data/` is under the data folder, and executable where git has it so. A
    module is under the modules' folder with no execute bit asked, though git has `app.py`
    executable. A locale's source gives its catalog, named by the part before the `_`. Each
    command of `pyproject.toml`, scripts and gui-scripts, is in `/usr/bin` and executable, and
    the desktop entry and the icon it names are in place. `docs/`, `tools/` and `tests/`, and
    the tracked catalog and the Makefile, give nothing of their own."""
    assert wanted_files(TRACKED, PYPROJECT, ENTRY) == WANTED


def test_a_file_left_out_on_purpose_is_not_wanted(monkeypatch: pytest.MonkeyPatch) -> None:
    """A path in `LEFT_OUT` is not wanted, and a package that holds it anyway is reported,
    as nothing else explains it. Its neighbour is still wanted."""
    monkeypatch.setitem(LEFT_OUT, "data/ui/icon.png", "left out for this test")

    wanted = wanted_files(TRACKED, PYPROJECT, ENTRY)

    assert f"{DATA}/ui/icon.png" not in wanted
    assert f"{DATA}/style.css" in wanted
    held = held_as_built("deb")
    assert content_problems("deb", held, wanted) == [
        f"deb {DATA}/ui/icon.png: held, and nothing in the tree explains it"
    ]


def test_every_file_left_out_is_tracked() -> None:
    """An entry names a file git tracks, with a reason, so a file renamed or removed does not
    leave a stale excuse behind. Empty today: every file under `data/` and the package is in
    both packages."""
    tracked = tracked_by_git(REPO)

    assert [path for path in LEFT_OUT if path not in tracked] == []
    assert [path for path, reason in LEFT_OUT.items() if not reason.strip()] == []


def test_the_real_tree_wants_what_gcm_looks_for() -> None:
    """Against this checkout and its git: GCM reads its image from `ui/icon.png` (#545), its
    scripts must run, and both commands are in `/usr/bin`. `app.py` names the data folder
    this module writes, `BASE_PATH` and `LANG_DIR`, so a wrong `DATA` fails here, and
    every file under `data/` and every module on disk is wanted, so a folder that moved
    cannot leave nothing wanted."""
    wanted = tree_wants(REPO)
    app = (REPO / "src" / "gnome_connection_manager" / "app.py").read_text(encoding="utf-8")
    on_disk_data = [
        path.relative_to(REPO / "data").as_posix()
        for path in (REPO / "data").rglob("*")
        if path.is_file() and "__pycache__" not in path.parts
    ]
    on_disk_modules = [
        path.relative_to(REPO / "src").as_posix()
        for path in (REPO / "src" / "gnome_connection_manager").rglob("*.py")
    ]

    assert f'BASE_PATH = "{DATA}"' in app
    assert f'LANG_DIR = "{DATA}/lang"' in app
    assert wanted[f"{DATA}/ui/icon.png"] == Wanted("data/ui/icon.png", False)
    for script in ("ssh.expect", "gcm-askpass", "gcm-winsize"):
        assert wanted[f"{DATA}/scripts/{script}"].executable, script
    for command in ("gcm", "gnome-connection-manager"):
        assert wanted[f"/usr/bin/{command}"].executable, command
    catalogs = {path for path, want in wanted.items() if path.endswith("/LC_MESSAGES/gcm-lang.mo")}
    assert len(catalogs) == len(list((REPO / "lang").glob("*.po"))) > 0
    assert on_disk_data
    assert on_disk_modules
    assert [path for path in on_disk_data if f"{DATA}/{path}" not in wanted] == []
    assert [path for path in on_disk_modules if f"{MODULES}/{path}" not in wanted] == []
    assert f"/usr/share/applications/{ENTRY_FILE}" in wanted
    assert "/usr/share/pixmaps/gnome-connection-manager.png" in wanted


@pytest.mark.parametrize("target", ["deb", "rpm"])
def test_a_package_that_holds_what_the_tree_says_has_no_problem(target: str) -> None:
    """Folders, the .pyc of the modules asked for, the `.po` sources, pip's record and, in
    the .deb, fpm's changelog are all explained, and a folder is never judged."""
    assert content_problems(target, held_as_built(target), WANTED) == []


@pytest.mark.parametrize("path", sorted(WANTED), ids=str)
@pytest.mark.parametrize("target", ["deb", "rpm"])
def test_a_missing_file_is_named(target: str, path: str) -> None:
    """One case for each kind of file asked for, in each package: exactly one problem, which
    names the target, the path and the tree's file that asks for it."""
    held = held_as_built(target)
    del held[path]

    problems = content_problems(target, held, WANTED)

    assert problems == [f"{target} {path}: missing, and {WANTED[path].source} asks for it"]


@pytest.mark.parametrize("target", ["deb", "rpm"])
@pytest.mark.parametrize(
    ("path", "mode", "reported"),
    [
        pytest.param(f"{DATA}/scripts/ssh.expect", 0o100644, True, id="a script at 0644"),
        pytest.param(f"{DATA}/scripts/ssh.expect", 0o100744, True, id="a script at 0744"),
        pytest.param(
            f"{DATA}/scripts/ssh.expect", 0o100655, True, id="a script the owner cannot run"
        ),
        pytest.param(f"{DATA}/scripts/ssh.expect", 0o100755, False, id="a script at 0755"),
        pytest.param("/usr/bin/gcm", 0o100644, True, id="a command at 0644"),
        pytest.param("/usr/bin/gcm-gui", 0o100775, False, id="a command at 0775"),
        pytest.param(f"{MODULE_DIR}/app.py", 0o100644, False, id="a module at 0644"),
        pytest.param(f"{DATA}/style.css", 0o100755, False, id="an executable that need not be"),
    ],
)
def test_a_script_that_is_not_executable_is_named(
    target: str, path: str, mode: int, reported: bool
) -> None:
    """Every user must be able to run a script, so all three execute bits are asked: a test of
    the owner's alone passes 0744. Only what git has executable is asked, so a module at 0644
    passes, though git has `app.py` executable."""
    held = held_as_built(target)
    held[path] = mode

    problems = content_problems(target, held, WANTED)

    if reported:
        assert problems == [
            f"{target} {path}: mode {mode & 0o7777:04o} is not executable by all, "
            f"and {WANTED[path].source} is executable"
        ]
    else:
        assert problems == []


@pytest.mark.parametrize(
    ("target", "path"),
    [
        pytest.param("deb", "/usr/local/bin/gcm", id="a file in /usr/local"),
        pytest.param("rpm", "/usr/local/bin/gcm", id="a file in /usr/local of the .rpm"),
        pytest.param(
            "deb", f"{DATA}/scripts/__pycache__/x.cpython-312.pyc", id="a pycache in data"
        ),
        pytest.param("rpm", f"{DATA}/scripts/__pycache__/x.cpython-312.pyc", id="in the .rpm too"),
        pytest.param(
            "deb", f"{MODULE_DIR}/__pycache__/gone.cpython-312.pyc", id="a .pyc, no module"
        ),
        pytest.param("deb", f"{MODULE_DIR}/__pycache__/app.pyc", id="a .pyc of no Python's name"),
        pytest.param("deb", f"{MODULES}/other/__init__.py", id="another package's module"),
        pytest.param(
            "deb", f"{MODULES}/other-1.0.dist-info/METADATA", id="another package's record"
        ),
        pytest.param("deb", f"{DATA}/lang/de_DE.po~", id="the backup of a source"),
        pytest.param("deb", f"{DATA}/lang/xx/LC_MESSAGES/gcm-lang.mo", id="a catalog, no source"),
        pytest.param(
            "rpm", "/usr/share/doc/gnome-connection-manager/changelog.gz", id="the .deb's changelog"
        ),
        pytest.param(
            "deb", "/usr/share/doc/gnome-connection-manager/changelog.gz.bak", id="its backup"
        ),
    ],
)
def test_a_file_the_tree_does_not_explain_is_reported(target: str, path: str) -> None:
    """Nothing but what the tree asks for, what `ALSO_HELD` names and the .pyc of a module the
    tree asks for is held. Each pattern must match the whole path: a `.po~` and a `.gz.bak`
    begin with one that matches, and a prefix match would let them through. The .rpm has no
    changelog of fpm's, so its own would be a stray."""
    held = held_as_built(target)
    held[path] = stat.S_IFREG | 0o644

    problems = content_problems(target, held, WANTED)

    assert problems == [f"{target} {path}: held, and nothing in the tree explains it"]


@pytest.mark.parametrize("target", ["deb", "rpm"])
def test_a_link_in_a_files_place_is_reported(target: str) -> None:
    """A link, or a folder, where a file is asked for is no file: GCM would read a dangling
    link as nothing. A link where nothing is asked for is a stray file, as any other."""
    held = held_as_built(target)
    held[f"{DATA}/style.css"] = stat.S_IFLNK | 0o777
    held["/usr/bin/gcm"] = stat.S_IFLNK | 0o777
    held[f"{DATA}/ui/icon.png"] = DIRECTORY
    held["/usr/bin/other"] = stat.S_IFLNK | 0o777

    assert content_problems(target, held, WANTED) == [
        f"{target} /usr/bin/gcm: mode 120777 is not a regular file, "
        "and pyproject.toml [project.scripts] asks for one",
        f"{target} {DATA}/style.css: mode 120777 is not a regular file, "
        "and data/style.css asks for one",
        f"{target} {DATA}/ui/icon.png: mode 040755 is not a regular file, "
        "and data/ui/icon.png asks for one",
        f"{target} /usr/bin/other: held, and nothing in the tree explains it",
    ]


def test_each_file_also_held_has_a_pattern_and_a_reason() -> None:
    """Every entry of `ALSO_HELD` names a pattern that is a regular expression and a reason, and
    the .deb has one more than the .rpm: fpm's changelog."""
    for target, held in ALSO_HELD.items():
        for pattern, reason in held.items():
            re.compile(pattern)
            assert reason.strip(), f"{target}: {pattern}"

    assert sorted(ALSO_HELD) == ["deb", "rpm"]
    assert len(ALSO_HELD["deb"]) == len(ALSO_HELD["rpm"]) + 1
    assert explained("deb", "/usr/share/doc/gnome-connection-manager/changelog.gz", WANTED)
    assert not explained("rpm", "/usr/share/doc/gnome-connection-manager/changelog.gz", WANTED)


def test_the_debs_files_are_read_with_their_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    """`dpkg-deb --fsys-tarfile` names each member `./usr/bin/gcm`, the root `.`, and its
    modes have no type bits, so a regular file is 0755 and not 0100755 until `held_by_deb`
    adds them: without, a link or a folder in a file's place could not be told from it."""
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for name, kind, mode in [
            (".", tarfile.DIRTYPE, 0o755),
            ("./usr", tarfile.DIRTYPE, 0o755),
            ("./usr/bin", tarfile.DIRTYPE, 0o755),
            ("./usr/bin/gcm", tarfile.REGTYPE, 0o755),
            ("./usr/bin/gcm-link", tarfile.SYMTYPE, 0o777),
            ("./usr/bin/gcm-hard", tarfile.LNKTYPE, 0o755),
            ("./usr/share/a file", tarfile.REGTYPE, 0o644),
        ]:
            member = tarfile.TarInfo(name)
            member.type = kind
            member.mode = mode
            if kind in (tarfile.SYMTYPE, tarfile.LNKTYPE):
                member.linkname = "gcm"
            if kind == tarfile.REGTYPE:
                member.size = 1
                tar.addfile(member, io.BytesIO(b"x"))
            else:
                tar.addfile(member)
    asked: list[list[str]] = []

    def dpkg_deb(command: list[str]) -> bytes:
        asked.append(command)
        return archive.getvalue()

    monkeypatch.setattr("tools.packages._run_bytes", dpkg_deb)

    assert held_by_deb("gnome-connection-manager.deb") == {
        "/": stat.S_IFDIR | 0o755,
        "/usr": stat.S_IFDIR | 0o755,
        "/usr/bin": stat.S_IFDIR | 0o755,
        "/usr/bin/gcm": stat.S_IFREG | 0o755,
        "/usr/bin/gcm-link": stat.S_IFLNK | 0o777,
        "/usr/bin/gcm-hard": stat.S_IFREG | 0o755,
        "/usr/share/a file": stat.S_IFREG | 0o644,
    }
    assert asked == [["dpkg-deb", "--fsys-tarfile", "gnome-connection-manager.deb"]]


def test_the_rpms_files_are_read_with_their_modes(monkeypatch: pytest.MonkeyPatch) -> None:
    """Measured with rpm 4.18.2, `[%{FILEMODES} %{FILENAMES}\\n]` prints `33277 /usr/bin/gcm`:
    an integer with the type bits, 0100775, a space and the path, which may hold a space of its
    own, so only the first one splits."""
    asked: list[list[str]] = []

    def rpm(command: list[str]) -> str:
        asked.append(command)
        return "33277 /usr/bin/gcm\n33204 /usr/share/gnome-connection-manager/a file.png\n"

    monkeypatch.setattr("tools.packages._run", rpm)

    assert held_by_rpm("gnome-connection-manager.rpm") == {
        "/usr/bin/gcm": 0o100775,
        "/usr/share/gnome-connection-manager/a file.png": 0o100664,
    }
    assert asked == [
        [
            "rpm",
            "-qp",
            "--qf",
            "[%{FILEMODES} %{FILENAMES}\\n]",
            "gnome-connection-manager.rpm",
        ]
    ]


@pytest.mark.skipif(sys.platform == "win32", reason="git's execute bit is a POSIX file mode")
def test_git_is_asked_in_the_checkout_whatever_the_working_directory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The check runs from CI's checkout, and by hand from anywhere: `git -C` names the
    folder the Makefile is in, and what is tracked is read from its index."""
    checkout = tmp_path / "checkout"
    (checkout / "data").mkdir(parents=True)
    (checkout / "data" / "a file.txt").write_text("text", encoding="utf-8")
    script = checkout / "data" / "run"
    script.write_text("#!/bin/sh\n", encoding="utf-8")
    script.chmod(0o755)
    subprocess.run(["git", "-C", str(checkout), "init", "-q"], check=True)
    subprocess.run(["git", "-C", str(checkout), "add", "."], check=True)
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    monkeypatch.chdir(elsewhere)

    assert tracked_by_git(checkout) == {"data/a file.txt": False, "data/run": True}


def fake_packages(
    monkeypatch: pytest.MonkeyPatch, deb_holds: Mapping[str, int], rpm_holds: Mapping[str, int]
) -> None:
    """What `main` reads, with no package to open: both declare what the real Makefile says, the
    tree asks for WANTED, and each holds what it is given."""
    for target, read in (("deb", "built_deb"), ("rpm", "built_rpm")):
        found = {
            **declared(MAKEFILE, target),
            "description": variable(MAKEFILE, "PKG_DESCRIPTION"),
            "maintainer": variable(MAKEFILE, "PKG_MAINTAINER"),
        }
        monkeypatch.setattr(f"tools.packages.{read}", lambda path, found=found: found)
    monkeypatch.setattr("tools.packages.tree_wants", lambda root: WANTED)
    monkeypatch.setattr("tools.packages.held_by_deb", lambda path: deb_holds)
    monkeypatch.setattr("tools.packages.held_by_rpm", lambda path: rpm_holds)


@pytest.mark.parametrize(
    ("deb_lacks", "rpm_lacks"),
    [
        pytest.param(None, None, id="neither"),
        pytest.param(f"{DATA}/ui/icon.png", None, id="only the .deb"),
        pytest.param(None, f"{DATA}/ui/icon.png", id="only the .rpm"),
        pytest.param("/usr/bin/gcm", f"{DATA}/style.css", id="both"),
    ],
)
def test_main_fails_where_either_package_lacks_a_file(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    deb_lacks: str | None,
    rpm_lacks: str | None,
) -> None:
    """The one command that checks what the packages declare checks what they hold too, in
    each package, and names the target on each line it prints."""
    deb = held_as_built("deb")
    rpm = held_as_built("rpm")
    if deb_lacks:
        del deb[deb_lacks]
    if rpm_lacks:
        del rpm[rpm_lacks]
    fake_packages(monkeypatch, deb, rpm)

    code = packages_main(["gnome-connection-manager.deb", "gnome-connection-manager.rpm"])

    shown = capsys.readouterr()
    lacking = [
        f"{target} {path}: missing, and {WANTED[path].source} asks for it"
        for target, path in (("deb", deb_lacks), ("rpm", rpm_lacks))
        if path
    ]
    assert shown.err.splitlines() == lacking
    assert code == (1 if lacking else 0)
    if lacking:
        assert shown.out == ""
    else:
        assert shown.out == (
            "Both packages declare what the Makefile says, and hold what the tree says.\n"
        )

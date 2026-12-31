"""The project's own commands and imports shown in a doc's code blocks must exist (#1534).

`test_doc_doit_commands.py` checks `doit` task names. Nothing checked the project's own
CLI or the Python a page tells a reader to write, so a usage page could keep showing
`<cli> greet` or `from <package> import greet` after the project lost both. Two checks
run on every page:

- **Commands.** In a shell block, a line that runs a `[project.scripts]` entry (also after
  `$ `, `uv run`, a path such as `.venv/bin/`, an environment assignment, or `&&`, `;`, `|`)
  must name a real command as its first argument that is not an option. The shipped CLI
  is a click group (ADR-9014), so its commands are read from the loaded entry point.
  An entry point that is not a click group is skipped, with a reason, in
  `test_script_is_checkable`: guessing would make the check fail on valid CLIs.
- **Imports.** In a Python block (or the `>>>` lines of a doctest-style block),
  `from <package>... import a, b` and `import <package>...` must resolve, module and
  every name. The block is read with `ast`; one that does not parse (a snippet with `...`)
  is read line by line, parenthesised multi-line imports included. Only the project's own
  packages are checked, never third-party ones.

Placeholders. In the template, `pyproject.toml` still carries placeholder script and package
names and the pages carry their own marker spellings; `configure` replaces both with real
names. Names come from `pyproject.toml`, and a placeholder counts as the real name only while
the project still carries it, so the same test passes before and after configuration. The
placeholder spellings below are built from parts because `configure` rewrites test files
(`update_test_files`), and a literal would be turned into the project's own name.

Hypothetical code. A block that shows a command or import the reader is meant to create
(`docs/examples/add-a-feature.md`, the `shout` command in `docs/usage/cli.md`) carries
`<!-- doc-check: hypothetical -->` on the line before it (blank lines may sit between). It is
an HTML comment, so the built site does not show it. A project marks its own pages the same
way and never edits this test. A marker that no longer covers a failing command or import
fails as unneeded, so markers do not outlive the code they excuse.

Pages: `README.md` and every `docs/**/*.md`, except `docs/template/`, which describes the
template itself and is shed or rewritten by a project, and `docs/decisions/`, whose pages
record what was decided at the time and keep code as it was then. `CHANGELOG.md` is not
under either path. Pages listed in `sync-exclude.toml` are skipped, as in the other doc tests.

A synced project whose pages are stale fails until it fixes, marks or deletes them.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import re
import shlex
import subprocess
import sys
import textwrap
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

import pytest
from doc_scan import (
    SYNC_EXCLUDE_FILE,
    committed_markdown_files,
    is_excluded,
    load_sync_excludes,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

MARKER = "<!-- doc-check: hypothetical -->"

# Built from parts: `configure` rewrites these spellings in tests/ (see the docstring).
_PLACEHOLDER_PYPI = ("package" + "-name", "__PYPI" + "_NAME__")
_PLACEHOLDER_PACKAGE = ("package" + "_name", "__PACKAGE" + "_NAME__")

_SHELL_LANGS = {"", "bash", "sh", "shell", "console", "zsh"}
_PYTHON_LANGS = {"python", "py", "python3", "pycon"}
_EXCLUDED_PREFIXES = ("docs/template/", "docs/decisions/")
_FENCE_RE = re.compile(r"^(\s*)```([\w+-]*)")
_SEGMENT_SPLIT_RE = re.compile(r"&&|\|\||[;|]")
_ENV_ASSIGN_RE = re.compile(r"^[A-Za-z_]\w*=")
_COMMAND_NAME_RE = re.compile(r"^[a-z][a-z0-9_-]*$")
_FROM_RE = re.compile(r"^\s*from\s+([\w.]+)\s+import\s+(.*)$")
_IMPORT_RE = re.compile(r"^\s*import\s+(.+)$")
_PROMPT_RE = re.compile(r"^\s*(?:>>>|\.\.\.)\s?")


@dataclass
class Block:
    """A fenced code block: its language, first body line number and lines."""

    lang: str
    start: int
    lines: list[str]
    marked: bool = False


@dataclass
class Script:
    """A `[project.scripts]` entry: its name, module path, and click commands if any."""

    name: str
    module: str
    attr: str
    commands: set[str] | None = None  # None: not a click group
    value_options: set[str] = field(default_factory=set)
    reason: str = ""


@dataclass
class Project:
    """What the pages are checked against."""

    scripts: list[Script]
    packages: set[str]
    script_aliases: dict[str, str]
    package_aliases: dict[str, str]


def _blocks(text: str) -> list[Block]:
    """Return the fenced code blocks of *text*, with 1-based body line numbers."""
    lines = text.splitlines()
    blocks: list[Block] = []
    i = 0
    while i < len(lines):
        match = _FENCE_RE.match(lines[i])
        if not match:
            i += 1
            continue
        indent, lang = match.group(1), match.group(2).lower()
        marked = False
        for before in range(i - 1, -1, -1):
            if lines[before].strip():
                marked = lines[before].strip() == MARKER
                break
        body: list[str] = []
        j = i + 1
        while j < len(lines) and lines[j].strip() != "```":
            body.append(lines[j][len(indent) :] if lines[j].startswith(indent) else lines[j])
            j += 1
        blocks.append(Block(lang, i + 2, body, marked))
        i = j + 1
    return blocks


# --- project facts -----------------------------------------------------------------


def _load_script(name: str, target: str) -> Script:
    module, _, attr = target.partition(":")
    script = Script(name, module, attr)
    try:
        obj = getattr(importlib.import_module(module), attr)
    except (ImportError, AttributeError) as exc:
        script.reason = f"cannot load {target}: {exc}"
        return script
    if not hasattr(obj, "list_commands") or not hasattr(obj, "params"):
        script.reason = f"{target} is not a click group, so its commands are not known"
        return script
    import click  # reached only when a click object exists

    script.commands = set(obj.list_commands(click.Context(obj)))
    for param in obj.params:
        if getattr(param, "is_flag", False) or getattr(param, "count", False):
            continue
        script.value_options.update(param.opts)
    return script


def _project(root: Path) -> Project:
    data = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    entries: dict[str, str] = data.get("project", {}).get("scripts", {})
    src = root / "src"
    if src.is_dir():
        # Check this tree's package, not another checkout's editable install.
        sys.path.insert(0, str(src))
    scripts = [_load_script(name, target) for name, target in entries.items()]
    packages = {s.module.split(".")[0] for s in scripts}
    if src.is_dir():
        packages |= {p.name for p in src.iterdir() if (p / "__init__.py").is_file()}
    # A placeholder stands for the real name only while the project still carries it.
    script_aliases = {
        alias: scripts[0].name
        for alias in _PLACEHOLDER_PYPI
        if scripts and (alias == scripts[0].name or alias.startswith("__"))
    }
    first_pkg = scripts[0].module.split(".")[0] if scripts else ""
    package_aliases = {
        alias: first_pkg
        for alias in _PLACEHOLDER_PACKAGE
        if first_pkg and (alias == first_pkg or alias.startswith("__"))
    }
    return Project(scripts, packages, script_aliases, package_aliases)


# --- commands ----------------------------------------------------------------------


def _command_candidates(line: str) -> list[list[str]]:
    """Split a shell line into command segments, each as a token list."""
    line = line.strip()
    if line.startswith("$ "):
        line = line[2:]
    segments: list[list[str]] = []
    for part in _SEGMENT_SPLIT_RE.split(line):
        try:
            tokens = shlex.split(part, comments=True)
        except ValueError:
            tokens = part.split()
        if tokens:
            segments.append(tokens)
    return segments


def _strip_wrappers(tokens: list[str]) -> list[str]:
    """Drop env assignments, `$`, `uv run` and its options before the program."""
    i = 0
    while i < len(tokens) and (_ENV_ASSIGN_RE.match(tokens[i]) or tokens[i] == "$"):
        i += 1
    if tokens[i : i + 2] == ["uv", "run"]:
        i += 2
        while i < len(tokens) and tokens[i].startswith("-"):
            i += 1
    return tokens[i:]


def _first_command(args: list[str], value_options: set[str]) -> str | None:
    """Return the first argument that is not an option or an option's value."""
    skip = False
    for arg in args:
        if skip:
            skip = False
        elif arg in value_options:
            skip = True
        elif not arg.startswith("-"):
            return arg
    return None


def check_commands(block: Block, project: Project) -> list[tuple[int, str]]:
    """Return (line, message) for each unknown command of the project's CLIs in *block*."""
    problems: list[tuple[int, str]] = []
    if block.lang not in _SHELL_LANGS:
        return problems
    by_name = {s.name: s for s in project.scripts if s.commands is not None}
    for alias, real in project.script_aliases.items():
        if real in by_name:
            by_name[alias] = by_name[real]
    for offset, line in enumerate(block.lines):
        for tokens in _command_candidates(line):
            tokens = _strip_wrappers(tokens)
            if not tokens:
                continue
            script = by_name.get(Path(tokens[0]).name)
            if script is None or script.commands is None:
                continue
            command = _first_command(tokens[1:], script.value_options)
            if command and _COMMAND_NAME_RE.match(command) and command not in script.commands:
                problems.append(
                    (
                        block.start + offset,
                        f"`{tokens[0]} {command}`: {script.name} has no command {command!r}"
                        f" (it has {sorted(script.commands)})",
                    )
                )
    return problems


# --- imports -----------------------------------------------------------------------


def _python_source(block: Block) -> str:
    """Return the Python text of *block*; for a doctest-style block, only its prompt lines."""
    if any(_PROMPT_RE.match(line) for line in block.lines):
        return "\n".join(
            _PROMPT_RE.sub("", line) if _PROMPT_RE.match(line) else "" for line in block.lines
        )
    return "\n".join(block.lines)


def _imports_from_ast(source: str) -> list[tuple[int, str, list[str]]] | None:
    """Return (line, module, names) per import, or None when *source* does not parse."""
    try:
        tree = ast.parse(textwrap.dedent(source))
    except SyntaxError:
        return None
    found: list[tuple[int, str, list[str]]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            found.append((node.lineno, node.module, [a.name for a in node.names]))
        elif isinstance(node, ast.Import):
            found += [(node.lineno, a.name, []) for a in node.names]
    return found


def _imports_from_lines(source: str) -> list[tuple[int, str, list[str]]]:
    """Line-based fallback for a block that does not parse, with `( ... )` continuations."""
    found: list[tuple[int, str, list[str]]] = []
    lines = source.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i].split("#", 1)[0]
        from_match = _FROM_RE.match(line)
        if from_match:
            module, rest = from_match.group(1), from_match.group(2)
            start = i + 1
            while "(" in rest and ")" not in rest and i + 1 < len(lines):
                i += 1
                rest += " " + lines[i].split("#", 1)[0]
            names = [n.split(" as ")[0].strip() for n in rest.strip("() \t").split(",")]
            found.append((start, module, [n for n in names if n]))
        else:
            import_match = _IMPORT_RE.match(line)
            if import_match:
                for part in import_match.group(1).split(","):
                    name = part.split(" as ")[0].strip()
                    if re.fullmatch(r"[\w.]+", name):
                        found.append((i + 1, name, []))
        i += 1
    return found


def _import_problem(module: str, names: list[str], project: Project) -> str | None:
    """Return why the import is wrong, or None; third-party and stdlib imports are not checked."""
    top, _, rest = module.partition(".")
    top = project.package_aliases.get(top, top)
    if top not in project.packages:
        return None
    real = f"{top}.{rest}" if rest else top
    try:
        imported = importlib.import_module(real)
    except ImportError as exc:
        return f"`{module}` cannot be imported: {exc}"
    for name in names:
        if name == "*" or hasattr(imported, name):
            continue
        # Only a package can have submodules; find_spec raises on a plain module's child.
        is_package = hasattr(imported, "__path__")
        if not is_package or importlib.util.find_spec(f"{real}.{name}") is None:
            return f"`from {module} import {name}`: {real} has no {name!r}"
    return None


def check_imports(block: Block, project: Project) -> list[tuple[int, str]]:
    """Return (line, message) for each import of the project's own packages that fails."""
    is_doctest = any(_PROMPT_RE.match(line) for line in block.lines)
    if block.lang not in _PYTHON_LANGS and not (block.lang in _SHELL_LANGS and is_doctest):
        return []
    source = _python_source(block)
    found = _imports_from_ast(source)
    if found is None:
        found = _imports_from_lines(source)
    problems = []
    for lineno, module, names in found:
        message = _import_problem(module, names, project)
        if message:
            problems.append((block.start + lineno - 1, message))
    return problems


# --- pages -------------------------------------------------------------------------


def check_page(text: str, project: Project) -> list[tuple[int, str]]:
    """Return (line, message) for every bad command or import in *text*, sorted by line."""
    problems: list[tuple[int, str]] = []
    for block in _blocks(text):
        found = check_commands(block, project) + check_imports(block, project)
        if block.marked and not found:
            problems.append(
                (block.start - 1, f"{MARKER} marks a block that has nothing wrong; remove it")
            )
        elif not block.marked:
            problems += found
    return sorted(problems)


def _pages(root: Path) -> list[Path]:
    excludes = load_sync_excludes(root)
    pages = []
    for path in committed_markdown_files(root):
        rel = path.relative_to(root).as_posix()
        in_scope = rel == "README.md" or (
            rel.startswith("docs/") and not rel.startswith(_EXCLUDED_PREFIXES)
        )
        if in_scope and not is_excluded(rel, excludes):
            pages.append(path)
    return pages


def _project_or_none() -> Project | None:
    return _project(REPO_ROOT) if (REPO_ROOT / "pyproject.toml").is_file() else None


@pytest.fixture(scope="module")
def project() -> Project:
    found = _project_or_none()
    assert found is not None, "pyproject.toml not found"
    return found


@pytest.mark.parametrize(
    "path", _pages(REPO_ROOT), ids=lambda p: p.relative_to(REPO_ROOT).as_posix()
)
def test_doc_commands_and_imports_exist(path: Path, project: Project) -> None:
    rel = path.relative_to(REPO_ROOT).as_posix()
    problems = check_page(path.read_text(encoding="utf-8"), project)
    assert not problems, "\n".join(f"{rel}:{line}: {message}" for line, message in problems)


@pytest.mark.parametrize(
    "name", [s.name for s in (_project_or_none() or Project([], set(), {}, {})).scripts]
)
def test_script_is_checkable(name: str, project: Project) -> None:
    script = next(s for s in project.scripts if s.name == name)
    if script.commands is None:
        pytest.skip(script.reason)
    assert script.commands, f"{name} is a click group with no commands"


# --- the checker itself --------------------------------------------------------------


def _fake_project(commands: set[str] | None = None) -> Project:
    pypi, pkg = "mycli", "mypkg"
    script = Script(pypi, f"{pkg}.cli", "main", {"greet"} if commands is None else commands)
    script.value_options = {"--config"}
    return Project([script], {pkg}, {}, {})


@pytest.fixture
def fake_package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    pkg = tmp_path / "mypkg"
    (pkg / "sub").mkdir(parents=True)
    (pkg / "__init__.py").write_text("greet = 1\nwave = 2\n", encoding="utf-8")
    (pkg / "sub" / "__init__.py").write_text("", encoding="utf-8")
    (pkg / "sub" / "leaf.py").write_text("", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    for name in [m for m in sys.modules if m.split(".")[0] == "mypkg"]:
        monkeypatch.delitem(sys.modules, name)
    importlib.invalidate_caches()


def _fenced(lang: str, body: str, marked: bool = False) -> str:
    return ("\n".join(["", MARKER, ""]) if marked else "") + f"\n```{lang}\n{body}\n```\n"


def test_bad_command_names_line_and_command() -> None:
    page = "intro\n\n```bash\nmycli greet\n$ mycli shout now\n```\n"
    [(line, message)] = check_page(page, _fake_project())
    assert line == 5
    assert "shout" in message


def test_good_command_forms_pass() -> None:
    body = "\n".join(
        [
            "mycli greet --name x",
            "$ mycli --version",
            "uv run mycli greet",
            "uv run --active mycli greet",
            "FOO=1 .venv/bin/mycli greet",
            "cd x && mycli greet | cat",
            "mycli --config file.toml greet",
            "mycli <command>",
            "mycli --help",
            "mycli",
            "mycli greet  # then mycli shout",
        ]
    )
    assert check_page(_fenced("bash", body), _fake_project()) == []


def test_option_value_is_not_taken_for_a_command() -> None:
    assert check_page(_fenced("bash", "mycli --config shout greet"), _fake_project()) == []
    assert check_page(_fenced("bash", "mycli --config x shout"), _fake_project()) != []


def test_non_shell_block_is_not_read() -> None:
    assert check_page(_fenced("text", "mycli shout"), _fake_project()) == []
    assert check_page(_fenced("python", "mycli shout"), _fake_project()) == []


def test_prose_that_only_mentions_the_name_is_not_read() -> None:
    page = "Run mycli shout to shout, or `mycli shout`.\n\nmycli shout is not here.\n"
    assert check_page(page, _fake_project()) == []


def test_marked_block_is_skipped_and_unneeded_marker_fails() -> None:
    assert check_page(_fenced("bash", "mycli shout", marked=True), _fake_project()) == []
    [(_, message)] = check_page(_fenced("bash", "mycli greet", marked=True), _fake_project())
    assert "nothing wrong" in message


@pytest.mark.usefixtures("fake_package")
def test_bad_import_is_flagged_and_good_ones_pass() -> None:
    project = _fake_project()
    body = "from mypkg import greet, nope\nimport mypkg.sub.leaf\nfrom mypkg.sub import leaf"
    [(line, message)] = check_page(_fenced("python", body), project)
    assert line == 3
    assert "nope" in message
    [(_, message)] = check_page(_fenced("python", "import mypkg.missing"), project)
    assert "mypkg.missing" in message


@pytest.mark.usefixtures("fake_package")
def test_submodule_not_yet_an_attribute_passes() -> None:
    assert check_page(_fenced("python", "from mypkg.sub import leaf"), _fake_project()) == []


@pytest.mark.usefixtures("fake_package")
def test_third_party_and_stdlib_imports_are_not_checked() -> None:
    body = "import os\nfrom click import nothing_here\nfrom other import greet"
    assert check_page(_fenced("python", body), _fake_project()) == []


@pytest.mark.usefixtures("fake_package")
def test_parenthesised_import_is_read_in_both_modes() -> None:
    parses = "from mypkg import (\n    greet,\n    missing,\n)"
    [(line, message)] = check_page(_fenced("python", parses), _fake_project())
    assert line == 3
    assert "missing" in message
    # `...` after a statement makes the block not parse as a whole; the fallback must still work.
    broken = "from mypkg import (\n    greet,\n    missing,\n)\nclass X(:\n"
    problems = check_page(_fenced("python", broken), _fake_project())
    assert len(problems) == 1
    assert "missing" in problems[0][1]


@pytest.mark.usefixtures("fake_package")
def test_doctest_lines_and_marked_import() -> None:
    assert check_page(_fenced("pycon", ">>> from mypkg import wave\n1"), _fake_project()) == []
    assert check_page(_fenced("pycon", ">>> from mypkg import nope\n"), _fake_project()) != []
    assert (
        check_page(_fenced("python", "from mypkg import nope", marked=True), _fake_project()) == []
    )


@pytest.mark.usefixtures("fake_package")
def test_placeholder_package_maps_to_the_real_package() -> None:
    project = _fake_project()
    placeholder = _PLACEHOLDER_PACKAGE[1]
    project.package_aliases = {placeholder: "mypkg"}
    assert check_page(_fenced("python", f"from {placeholder} import greet"), project) == []
    assert check_page(_fenced("python", f"from {placeholder} import nope"), project) != []


def test_name_missing_from_a_plain_module_is_reported() -> None:
    project = Project([], {"json"}, {}, {})
    page = _fenced("python", "from json.decoder import nope")
    assert check_page(page, project) == [
        (3, "`from json.decoder import nope`: json.decoder has no 'nope'")
    ]


def test_plain_module_problem_does_not_hide_the_pages_others() -> None:
    project = Project([], {"json"}, {}, {})
    body = "from json.decoder import nope\nfrom json import nope"
    assert [line for line, _ in check_page(_fenced("python", body), project)] == [3, 4]


def test_marked_plain_module_import_is_accepted() -> None:
    project = Project([], {"json"}, {}, {})
    page = _fenced("python", "from json.decoder import nope", marked=True)
    assert check_page(page, project) == []


def test_placeholder_script_name_maps_to_the_real_script() -> None:
    project = _fake_project()
    placeholder = _PLACEHOLDER_PYPI[1]
    project.script_aliases = {placeholder: "mycli"}
    assert check_page(_fenced("bash", f"{placeholder} greet"), project) == []
    assert check_page(_fenced("bash", f"{placeholder} shout"), project) != []


def test_indented_block_is_found() -> None:
    page = "!!! note\n\n    ```bash\n    mycli shout\n    ```\n"
    assert [line for line, _ in check_page(page, _fake_project())] == [4]


def test_non_click_entry_point_is_skipped_with_a_reason(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "plainmod.py").write_text("def main():\n    pass\n", encoding="utf-8")
    monkeypatch.syspath_prepend(str(tmp_path))
    script = _load_script("plain", "plainmod:main")
    assert script.commands is None
    assert "not a click group" in script.reason


def _page_tree(root: Path) -> None:
    """Make *root* a git tree with pages in and out of scope (`_pages` asks git)."""
    subprocess.run(["git", "init", "--quiet"], cwd=root, capture_output=True, check=True)
    for rel in ("README.md", "docs/usage.md", "docs/template/a.md", "docs/decisions/b.md"):
        page = root / rel
        page.parent.mkdir(parents=True, exist_ok=True)
        page.write_text("# Page\n", encoding="utf-8")


def _page_names(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in _pages(root)}


def test_pages_exclude_template_and_decisions(tmp_path: Path) -> None:
    _page_tree(tmp_path)
    assert _page_names(tmp_path) == {"README.md", "docs/usage.md"}


def test_pages_skip_sync_excluded_readme(tmp_path: Path) -> None:
    _page_tree(tmp_path)
    config = tmp_path / SYNC_EXCLUDE_FILE
    config.parent.mkdir(parents=True)
    config.write_text('exclude = ["README.md"]\n', encoding="utf-8")
    assert _page_names(tmp_path) == {"docs/usage.md"}

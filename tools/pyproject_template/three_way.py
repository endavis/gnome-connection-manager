"""three_way.py - Three-way comparison of a project with two template versions.

``check`` can compare the template at the commit the project was last synced to
(*old*), the template at the commit being checked (*new*) and the project. Each
file lands in one group, so an admin sees what the template changed, what the
project changed, and what both did. The comparison only reports: nothing in the
project is changed and nothing downloaded is run (ADR-9035).

Both template trees are first configured with the project's own values (from
``configured.toml``, else inferred from the project's files) and given the same
cleanup edits the project went through, so a placeholder the project replaced is not
a difference. The raw reviewed extract is never changed, and nothing downloaded is run.
"""

from __future__ import annotations

import contextlib
import difflib
import fnmatch
import hashlib
import io
import re
import shutil
import sys
from collections.abc import Collection
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

# Support running as script or as module
_script_dir = Path(__file__).parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from cleanup import (  # noqa: E402  # sys.path is set up above
    CleanupMode,
    detect_cleanup_mode,
    edit_files_for_cleanup,
    paths_shed,
)
from configure import configure_files  # noqa: E402  # sys.path is set up above
from settings import (  # noqa: E402  # sys.path is set up above
    CONFIGURED_KEYS,
    read_configured_values,
)
from utils import (  # noqa: E402  # sys.path is set up above
    SUITE_ONLY_EXCLUDES,
    SYNC_EXCLUDE_FILE,
    TEMPLATE_OWNED_TEST_FILES,
    Colors,
    get_first_author,
    get_first_maintainer,
    get_git_config,
    load_toml_file,
    parse_github_url,
    validate_email,
)

try:
    import tomllib  # py311+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

_TEMPLATE_OWNED_TEST_SET: frozenset[str] = frozenset(TEMPLATE_OWNED_TEST_FILES)

# Files/directories to skip (build artifacts, never user-configurable).
_SKIP_PATTERNS: frozenset[str] = frozenset(
    {
        ".git",
        ".venv",
        "venv",
        "__pycache__",
        "tmp",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        "*.pyc",
        "*.pyo",
        "uv.lock",
        ".envrc.local",
        "site",  # mkdocs build output
    }
)


def _is_skipped(rel_path: Path) -> bool:
    """Whether *rel_path* matches a hardcoded build-artifact skip pattern."""
    if any(part in _SKIP_PATTERNS for part in rel_path.parts):
        return True
    return any(rel_path.match(pattern) for pattern in _SKIP_PATTERNS)


def _map_to_project(rel_path: Path, package: str | None) -> Path:
    """Map ``src/package_name/*`` to ``src/<package>/*``; other paths are unchanged."""
    if package and len(rel_path.parts) >= 2 and rel_path.parts[:2] == ("src", "package_name"):
        return Path("src", package, *rel_path.parts[2:])
    return rel_path


def _map_to_upstream(rel_path: Path, package: str | None) -> Path:
    """Map ``src/<package>/*`` back to ``src/package_name/*``; other paths are unchanged.

    The inverse of :func:`_map_to_project`, for trees :func:`prepare_trees` configured.
    """
    if package and len(rel_path.parts) >= 2 and rel_path.parts[:2] == ("src", package):
        return Path("src", "package_name", *rel_path.parts[2:])
    return rel_path


@dataclass(frozen=True)
class _Candidate:
    """A removed (or renamed) template path, before it is matched to the project."""

    old_path: str
    new_path: str | None
    old_blob: str | None  # git blob sha of the template's old version, if known


def _git_blob_sha(path: Path) -> str:
    """Return the git blob sha of the file at *path* (what ``git hash-object`` prints)."""
    data = path.read_bytes()
    # A git object id, not a security use: `usedforsecurity=False` says so.
    digest = hashlib.sha1(b"blob %d\0" % len(data) + data, usedforsecurity=False)
    return digest.hexdigest()


def _template_files(root: Path) -> set[str]:
    return {p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()}


def removed_from_archives(old_dir: Path, new_dir: Path) -> list[_Candidate]:
    """List files in *old_dir* but not *new_dir*; identical content at a new path is a rename.

    A rename is matched only between a path absent from the new tree and one absent
    from the old tree, for non-empty files with exactly one match on both sides.
    """
    old_files = _template_files(old_dir)
    new_files = _template_files(new_dir)
    gone = sorted(old_files - new_files)
    added = sorted(new_files - old_files)

    def _blob(root: Path, rel: str) -> str:
        return _git_blob_sha(root / rel)

    gone_by_blob: dict[str, list[str]] = {}
    for rel in gone:
        if (old_dir / rel).stat().st_size:
            gone_by_blob.setdefault(_blob(old_dir, rel), []).append(rel)
    added_by_blob: dict[str, list[str]] = {}
    for rel in added:
        if (new_dir / rel).stat().st_size:
            added_by_blob.setdefault(_blob(new_dir, rel), []).append(rel)

    candidates: list[_Candidate] = []
    for rel in gone:
        blob = _blob(old_dir, rel)
        sources = gone_by_blob.get(blob, [])
        targets = added_by_blob.get(blob, [])
        new_path = targets[0] if len(sources) == 1 and len(targets) == 1 else None
        candidates.append(_Candidate(rel, new_path, blob))
    return candidates


class Group(Enum):
    """The groups a file can land in. The values are the labels the report prints."""

    TEMPLATE_ONLY = "Changed in the template only"
    BOTH = "Changed in both"
    ADDED = "Added in the template"
    REMOVED = "Removed or renamed in the template"
    PROJECT_ONLY = "Changed in your project only"


@dataclass(frozen=True)
class GroupedFile:
    """One reported file.

    ``path`` is the project-relative path, ``upstream_path`` the template's own path
    (``src/package_name/...``), ``tree_path`` the path in the trees given to
    :func:`classify` (``src/<package>/...`` once :func:`prepare_trees` configured them),
    ``old_path`` the template path a rename came from.
    """

    path: Path
    upstream_path: Path
    group: Group
    detail: str = ""
    old_path: Path | None = None
    tree_path: Path | None = None


@dataclass
class ThreeWayResult:
    """Every reported file by group, and the files skipped per project policy."""

    groups: dict[Group, list[GroupedFile]] = field(
        default_factory=lambda: {group: [] for group in Group}
    )
    excluded: list[Path] = field(default_factory=list)

    def files(self, group: Group) -> list[GroupedFile]:
        return self.groups[group]

    def to_take(self) -> list[GroupedFile]:
        """Files the template changed or added: the ones a sync may act on."""
        return [
            *self.groups[Group.TEMPLATE_ONLY],
            *self.groups[Group.BOTH],
            *self.groups[Group.ADDED],
        ]

    def is_empty(self) -> bool:
        return not any(self.groups.values())


def _normalize(data: bytes) -> bytes:
    """Line endings are not a difference in text; a file with a NUL byte is binary."""
    if b"\0" in data:
        return data
    return data.replace(b"\r\n", b"\n")


def _is_binary(*paths: Path | None) -> bool:
    for path in paths:
        if path is not None and path.is_file() and b"\0" in path.read_bytes():
            return True
    return False


def _content_same(a: Path, b: Path) -> bool:
    return _normalize(a.read_bytes()) == _normalize(b.read_bytes())


# Generated or per-project, never a template change to take: the table of contents is
# rebuilt by ``doit docs_toc``, and the settings directory holds the project's own records.
_TOC_PATH = "docs/TABLE_OF_CONTENTS.md"
_SETTINGS_PREFIX = ".config/pyproject_template/"


def _never_reported(rel: str) -> bool:
    return rel == _TOC_PATH or rel.startswith(_SETTINGS_PREFIX)


_TRAILING_ZEROS_RE = re.compile(r"(?<=\d)(?:\.0)+(?![\d.])")


def _canonical(data: Any) -> Any:
    """Reduce parsed ``pyproject.toml`` data to its meaning.

    String lists are sorted and a version's trailing ``.0`` parts dropped, the two
    changes ``pyproject-fmt`` makes after the new-project wizard configures a project.
    """
    if isinstance(data, dict):
        return {key: _canonical(value) for key, value in data.items()}
    if isinstance(data, list):
        items = [_canonical(item) for item in data]
        if all(isinstance(item, str) for item in items):
            return sorted(items)
        return items
    if isinstance(data, str):
        return _TRAILING_ZEROS_RE.sub("", data)
    return data


def _pyproject_same(a: Path, b: Path) -> bool:
    """Whether two ``pyproject.toml`` files are equal, or equal in meaning."""
    if _content_same(a, b):
        return True
    try:
        left = tomllib.loads(a.read_text(encoding="utf-8"))
        right = tomllib.loads(b.read_text(encoding="utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError, OSError):
        return False
    return bool(_canonical(left) == _canonical(right))


def _same(rel: str, a: Path, b: Path) -> bool:
    """Whether the template file *a* and the project file *b* are the same."""
    if rel == "pyproject.toml":
        return _pyproject_same(a, b)
    return _content_same(a, b)


def _executable(path: Path) -> bool:
    return bool(path.stat().st_mode & 0o111)


def _template_same(a: Path | None, b: Path | None) -> bool:
    """Whether two template files are the same, executable bit included (POSIX only)."""
    if a is None or b is None:
        return a is None and b is None
    if not _content_same(a, b):
        return False
    return sys.platform == "win32" or _executable(a) == _executable(b)


def _mode_to_take(old: Path | None, new: Path, project: Path) -> bool:
    """Whether the template changed the executable bit and the project lacks the change."""
    if old is None or sys.platform == "win32":
        return False
    return _executable(old) != _executable(new) != _executable(project)


def _tree(root: Path) -> dict[str, Path]:
    """Map upstream-relative posix paths to the files of a template tree."""
    files: dict[str, Path] = {}
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        if _is_skipped(rel):
            continue
        files[rel.as_posix()] = path
    return files


def _project_state(path: Path) -> str:
    """``file``, ``none``, or ``special`` (a symlink or directory, never written through)."""
    if path.is_symlink() or path.is_dir():
        return "special"
    return "file" if path.is_file() else "none"


def _fuzzy_renames(
    gone: dict[str, Path], added: dict[str, Path], taken: set[str]
) -> dict[str, str]:
    """Pair removed with added text files that are mostly equal, each the other's best."""
    limit = 200_000
    lines: dict[str, list[str]] = {}
    for rel, path in {**gone, **added}.items():
        if rel in taken or path.stat().st_size > limit:
            continue
        data = path.read_bytes()
        if b"\0" in data:
            continue
        lines[rel] = _normalize(data).decode("utf-8", errors="replace").splitlines()

    def best(rel: str, others: dict[str, Path]) -> tuple[str | None, float]:
        top: str | None = None
        top_ratio = 0.0
        tie = False
        for other in others:
            if other not in lines:
                continue
            matcher = difflib.SequenceMatcher(None, lines[rel], lines[other], autojunk=False)
            if matcher.real_quick_ratio() < 0.5 or matcher.quick_ratio() < 0.5:
                continue
            ratio = matcher.ratio()
            if ratio > top_ratio:
                top, top_ratio, tie = other, ratio, False
            elif ratio == top_ratio:
                tie = True
        return (None if tie else top), top_ratio

    pairs: dict[str, str] = {}
    for rel in gone:
        if rel not in lines:
            continue
        target, ratio = best(rel, added)
        if target is None or ratio < 0.5:
            continue
        back, _ = best(target, gone)
        if back == rel:
            pairs[rel] = target
    return pairs


def classify(
    project_root: Path,
    old_root: Path,
    new_root: Path,
    *,
    package: str | None,
    excludes: list[str],
    shed: Collection[str] = (),
) -> ThreeWayResult:
    """Group every file that differs between the old template, the new one and the project.

    Nothing is written. Excludes are matched against the upstream path, as in the
    two-way report. A path in *shed* (upstream paths the project's cleanup deletes) is
    silent when the project lacks it, and compared normally when the project has it.
    """
    shed_paths = frozenset(shed)
    old_files = _tree(old_root)
    new_files = _tree(new_root)

    def project_path(rel: str) -> Path:
        return _map_to_project(Path(rel), package)

    gone = {rel: path for rel, path in old_files.items() if rel not in new_files}
    added = {rel: path for rel, path in new_files.items() if rel not in old_files}

    # Renames: exact (same blob) first, then mostly-equal text files.
    renamed: dict[str, str] = {
        cand.old_path: cand.new_path
        for cand in removed_from_archives(old_root, new_root)
        if cand.new_path is not None
    }
    renamed.update(_fuzzy_renames(gone, added, set(renamed) | set(renamed.values())))
    renamed_to = {new: old for old, new in renamed.items()}

    result = ThreeWayResult()

    def add(
        rel: str, group: Group, detail: str, *, old_path: str | None = None, binary: bool = False
    ) -> None:
        if binary:
            detail = f"{detail} (binary)" if detail else "(binary)"
        upstream = _map_to_upstream(Path(rel), package)
        item = GroupedFile(
            path=project_path(rel),
            upstream_path=upstream,
            group=group,
            detail=detail,
            old_path=_map_to_upstream(Path(old_path), package) if old_path else None,
            tree_path=Path(rel),
        )
        project_file = project_root / item.path
        active = excludes
        if project_file.exists():
            active = [pat for pat in excludes if pat not in SUITE_ONLY_EXCLUDES]
        # A pattern may name the template's path or the project's (the old workaround).
        names = (upstream.as_posix(), rel)
        if any(fnmatch.fnmatch(name, pat) for pat in active for name in names):
            result.excluded.append(upstream)
        else:
            result.groups[group].append(item)

    for rel in sorted(set(old_files) | set(new_files)):
        old = old_files.get(rel)
        new = new_files.get(rel)
        if _never_reported(rel):
            continue
        project_file = project_root / project_path(rel)
        state = _project_state(project_file)
        if state == "none" and rel in shed_paths:
            continue
        pfile = project_file if state == "file" else None
        binary = _is_binary(old, new, pfile)

        if new is None:
            # Removed upstream (`old` is set: the path is in the union). A file the
            # project never had, or already shed, is silent.
            if state == "none":
                continue
            same = old is not None and pfile is not None and _same(rel, old, pfile)
            detail = "same as the old version" if same else "differs from the old version"
            target = renamed.get(rel)
            if target is not None:
                detail = f"renamed to {target}; {detail}"
            add(rel, Group.REMOVED, detail, binary=binary)
            continue

        if rel in _TEMPLATE_OWNED_TEST_SET:
            continue

        if pfile is not None and _same(rel, new, pfile):
            if _mode_to_take(old, new, pfile):
                detail = "now executable" if _executable(new) else "no longer executable"
                add(rel, Group.TEMPLATE_ONLY, detail, binary=binary)
            continue

        if old is not None and _template_same(old, new):
            add(rel, Group.PROJECT_ONLY, "", binary=binary)
        elif old is not None:
            if pfile is not None and _same(rel, old, pfile):
                add(rel, Group.TEMPLATE_ONLY, "", binary=binary)
            else:
                detail = "deleted in the project" if state == "none" else ""
                if state == "special":
                    detail = "a link or directory in the project"
                add(rel, Group.BOTH, detail, binary=binary)
        elif state == "none":
            source = renamed_to.get(rel)
            if source is not None and (project_root / project_path(source)).exists():
                continue  # listed once, as the rename of the file the project has
            add(rel, Group.ADDED, f"renamed from {source}" if source else "", binary=binary)
        else:
            add(rel, Group.BOTH, "added in both", binary=binary)

    for group in Group:
        result.groups[group].sort(key=lambda item: item.path.as_posix())
    result.excluded.sort()
    return result


_PLACEHOLDERS: dict[str, str] = {
    "project_name": "Package Name",
    "package_name": "package_name",
    "pypi_name": "package-name",
    "description": "A short description of your package",
    "author_name": "Your Name",
    "author_email": "your.email@example.com",
    "maintainer_email": "security@example.com",
    "github_user": "username",
    "github_repo": "package_name",
}


def _infer_from_line(template_file: Path, placeholder: str, project_file: Path) -> str | None:
    """Read the value the project put where the template has *placeholder*.

    The first template line holding the placeholder becomes a pattern, and the value
    is what the project's file has at that spot on a line of the same shape.
    """
    try:
        template_lines = template_file.read_text(encoding="utf-8").splitlines()
        project_lines = project_file.read_text(encoding="utf-8").splitlines()
    except (OSError, UnicodeDecodeError):
        return None
    line = next((text for text in template_lines if placeholder in text), None)
    if line is None:
        return None
    before, after = line.split(placeholder, 1)
    pattern = re.compile(f"^{re.escape(before)}(?P<value>.+?){re.escape(after)}$")
    for text in project_lines:
        match = pattern.match(text)
        if match and match.group("value").strip():
            return match.group("value").strip()
    return None


def _table(data: Any, key: str) -> dict[str, Any]:
    value = data.get(key) if isinstance(data, dict) else None
    return value if isinstance(value, dict) else {}


def resolve_project_values(
    project_root: Path, old_raw: Path, *, package: str | None = None
) -> tuple[dict[str, str], list[str]]:
    """Work out the values the project's files were configured with.

    Each value comes from the recorded ``configured.toml``, else is inferred from
    the project's own files. Returns the values found and the names still missing.
    """
    configured = read_configured_values(project_root)
    data = load_toml_file(project_root / "pyproject.toml")
    project = _table(data, "project")
    values: dict[str, str] = {}

    def put(key: str, value: object) -> None:
        if key not in values and isinstance(value, str) and value:
            values[key] = value

    for key in CONFIGURED_KEYS:
        put(key, configured.get(key))

    recorded_package = configured.get("package_name")
    # It becomes a path below, so anything but a plain package name is ignored.
    if not (
        recorded_package
        and recorded_package.isidentifier()
        and (project_root / "src" / recorded_package).is_dir()
    ):
        values.pop("package_name", None)
        put("package_name", package)

    put("pypi_name", project.get("name"))
    put("description", project.get("description"))
    author_name, author_email = get_first_author(data)
    put("author_name", author_name)
    put("author_email", author_email)
    put(
        "project_name",
        _infer_from_line(old_raw / "mkdocs.yml", "Package Name", project_root / "mkdocs.yml"),
    )
    put("project_name", values.get("pypi_name"))
    security = _infer_from_line(
        old_raw / ".github" / "SECURITY.md",
        "security@example.com",
        project_root / ".github" / "SECURITY.md",
    )
    if security and validate_email(security):
        put("maintainer_email", security)
    put("maintainer_email", get_first_maintainer(data)[1])
    put("maintainer_email", values.get("author_email"))
    user, repo = parse_github_url(str(_table(project, "urls").get("Repository", "")))
    if not user:
        user, repo = parse_github_url(get_git_config("remote.origin.url"))
    put("github_user", user)
    put("github_repo", repo)
    put("github_repo", values.get("pypi_name"))

    missing = [key for key in CONFIGURED_KEYS if key not in values]
    return values, missing


@dataclass(frozen=True)
class PreparedTrees:
    """Two template trees configured for the project, ready for :func:`classify`."""

    old_root: Path
    new_root: Path
    shed: frozenset[str]
    mode: CleanupMode | None
    values: dict[str, str]
    missing: list[str]


def _drop_links(root: Path) -> None:
    """Remove symlinks from a copied tree, so no edit is ever written through one."""
    for path in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
        if path.is_symlink():
            path.unlink()


def _make_copy(source: Path, destination: Path) -> Path:
    """Copy *source* to *destination* (or keep it, when it already is there)."""
    if source.resolve() != destination.resolve():
        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(source, destination, symlinks=True)
    _drop_links(destination)
    return destination


def prepare_trees(
    project_root: Path,
    old_raw: Path,
    new_raw: Path,
    compare_dir: Path,
    *,
    package: str | None,
    excludes: list[str],
) -> PreparedTrees:
    """Configure copies of both template trees with the project's values.

    The copies go to ``compare_dir/old`` and ``compare_dir/new`` and are given the
    cleanup edits the project went through. The raw trees are not changed. When both
    are the same commit, one copy serves both sides. Nothing in the copies is run, and
    the table of contents is never regenerated (that would run a downloaded script).
    """
    values, missing = resolve_project_values(project_root, old_raw, package=package)
    filled = {key: values.get(key, _PLACEHOLDERS[key]) for key in CONFIGURED_KEYS}
    mode = detect_cleanup_mode(project_root, excludes)

    same_tree = old_raw.resolve() == new_raw.resolve()
    new_root = _make_copy(new_raw, compare_dir / "new")
    old_root = new_root if same_tree else _make_copy(old_raw, compare_dir / "old")

    shed: set[str] = set()
    for root in dict.fromkeys([old_root, new_root]):
        configure_files(root, filled, reset_template_changelog=True, report=lambda _text: None)
        if mode is not None:
            shed |= paths_shed(mode, root)
            with contextlib.redirect_stdout(io.StringIO()):
                edit_files_for_cleanup(mode, root)
    return PreparedTrees(old_root, new_root, frozenset(shed), mode, values, missing)


def _display(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def print_three_way(
    result: ThreeWayResult,
    *,
    project_root: Path,
    old_root: Path,
    new_root: Path,
    old_commit: str | None,
    new_commit: str | None,
    show_project_changes: bool = False,
    show_excluded: bool = False,
) -> None:
    """Print the grouped report. Report only: nothing is changed."""
    old_label = old_commit[:7] if old_commit else "recorded"
    new_label = new_commit[:7] if new_commit else "checked"
    print(
        f"Comparing three versions: template {old_label} -> template {new_label}, and your project"
    )

    def listing(group: Group, header: str, color: str) -> None:
        items = result.files(group)
        if not items:
            return
        print(f"\n{color}{header}{Colors.NC}")
        print("━" * 60)
        for item in items:
            line = f"  {item.path.as_posix()}"
            if item.detail:
                line += f" {Colors.CYAN}({item.detail}){Colors.NC}"
            print(line)

    count = len(result.files(Group.TEMPLATE_ONLY))
    listing(
        Group.TEMPLATE_ONLY,
        f"{Group.TEMPLATE_ONLY.value} ({count} files): safe to take",
        Colors.GREEN,
    )
    count = len(result.files(Group.BOTH))
    listing(Group.BOTH, f"{Group.BOTH.value} ({count} files): needs a merge", Colors.YELLOW)
    count = len(result.files(Group.ADDED))
    listing(Group.ADDED, f"{Group.ADDED.value} ({count} files)", Colors.YELLOW)
    count = len(result.files(Group.REMOVED))
    listing(Group.REMOVED, f"{Group.REMOVED.value} ({count} files)", Colors.YELLOW)

    both = result.files(Group.BOTH)
    if both:
        sample = both[0]
        tree_path = sample.tree_path or sample.upstream_path
        old_file = _display(old_root / tree_path, project_root)
        new_file = _display(new_root / tree_path, project_root)
        project_file = sample.path.as_posix()
        print("\nTo see one file that changed on both sides:")
        print(f"  diff {old_file} {new_file}")
        print(f"  diff {old_file} {project_file}")
        print("To preview the merge (writes to stdout, changes nothing):")
        print(f"  git merge-file -p {project_file} {old_file} {new_file}")

    project_only = result.files(Group.PROJECT_ONLY)
    if project_only:
        print(
            f"\n{Colors.CYAN}{Group.PROJECT_ONLY.value}: {len(project_only)} files, "
            f"nothing to do{Colors.NC}"
        )
        if show_project_changes:
            for item in project_only:
                print(f"  {item.path.as_posix()}")
        if not (result.to_take() or result.files(Group.REMOVED)):
            print("\nNo template changes to take.")
    elif result.is_empty():
        print(f"\n{Colors.GREEN}Your project matches the template perfectly!{Colors.NC}")

    if result.excluded:
        print(
            f"\n{Colors.CYAN}Skipped per project policy: {len(result.excluded)} files "
            f"(see {SYNC_EXCLUDE_FILE}){Colors.NC}"
        )
        if show_excluded:
            for path in result.excluded:
                print(f"  {path.as_posix()}")

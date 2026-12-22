#!/usr/bin/env python3
"""
cleanup.py - Template file cleanup utilities.

This module provides functions to remove template-specific files from projects
created from pyproject-template. Users can choose to:
1. Remove setup files only (keep update checking capability)
2. Remove all template files (no future update checking)

Usage:
    from cleanup import cleanup_template_files, CleanupMode

    # Remove setup files only
    cleanup_template_files(CleanupMode.SETUP_ONLY)

    # Remove all template files
    cleanup_template_files(CleanupMode.ALL)

    # Preview what would be deleted
    cleanup_template_files(CleanupMode.SETUP_ONLY, dry_run=True)
"""

from __future__ import annotations

import re
import shutil
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import NamedTuple

# Support running as script or as module
_script_dir = Path(__file__).parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

from utils import (  # noqa: E402  # sys.path is set up above
    SETUP_REMOVED_PATHS,
    SYNC_EXCLUDE_FILE,
    TEMPLATE_OWNED_TEST_FILES,
    Logger,
)

try:
    import tomllib  # py311+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]


class CleanupMode(Enum):
    """Cleanup mode selection."""

    SETUP_ONLY = "setup"  # Remove setup files, keep update checking
    ALL = "all"  # Remove all template files


class CleanupResult(NamedTuple):
    """Result of cleanup operation."""

    deleted_files: list[Path]
    deleted_dirs: list[Path]
    failed: list[tuple[Path, str]]
    mkdocs_updated: bool


# Files to delete when removing setup files only
# These are only needed for initial project creation.
# TEMPLATE_OWNED_TEST_FILES are included so that SETUP_ONLY sheds tooling
# tests from downstream projects (they only run in the template's own CI).
SETUP_FILES = [
    *SETUP_REMOVED_PATHS,
    *TEMPLATE_OWNED_TEST_FILES,
]

# Additional files to delete when removing all template files
# After this, no template update checking is possible
ALL_TEMPLATE_FILES = [
    "tools/pyproject_template/manage.py",
    "tools/pyproject_template/check_template_updates.py",
    "tools/pyproject_template/three_way.py",
    "tools/pyproject_template/configure.py",
    "tools/pyproject_template/settings.py",
    "tools/pyproject_template/repo_settings.py",
    "tools/pyproject_template/cleanup.py",
    "tools/pyproject_template/utils.py",
    "tools/pyproject_template/__init__.py",
    # doit task that wraps cleanup.py — useless in a spawned project because
    # the module it imports is deleted above. Leaving it in ``doit list``
    # would be misleading.
    "tools/doit/template_clean.py",
    "docs/template/index.md",
    "docs/template/manage.md",
    "docs/template/updates.md",
    "docs/template/tools-reference.md",
]

# Directories to delete when removing all template files
#
# ``.config/pyproject_template`` is deliberately absent: it holds the project's
# own ``settings.toml`` (the template sync record), ``agents.local.toml`` and
# ``sync-exclude.toml``, which must survive a cleanup (#1406).
ALL_TEMPLATE_DIRS = [
    "tools/pyproject_template",
    "docs/template",
]

# Upstream paths ``cleanup --all`` deletes, recorded in ``sync-exclude.toml`` so the
# drift check and the shipped doc tests agree the project does not carry them (#1406).
CLEANUP_SYNC_EXCLUDES = [
    "docs/template/*",
    "tools/pyproject_template/*",
    "tools/doit/template_clean.py",
    "bootstrap.py",
    "README.template.md",
]

# Upstream paths ``cleanup --setup`` deletes (the non-test files; the template-owned
# tests are never adoptable drift). Exact entries, never globs: the project keeps the
# rest of ``docs/template/`` and ``tools/pyproject_template/`` (#1415).
SETUP_SYNC_EXCLUDES = list(SETUP_REMOVED_PATHS)

_SYNC_EXCLUDE_HEADER = (
    "# Upstream paths this project does not adopt (recorded by cleanup --setup and --all).\n"
)

# A ``mkdocs.yml`` nav list line whose target is a page ``cleanup --setup`` deletes:
# ``- Label: template/new-project.md``, a quoted or bare target, any indent.
_SETUP_NAV_LINE_RE = re.compile(
    rb"^[ \t]*-[ \t]+(?:[^\r\n]*?:[ \t]+)?[\"']?"
    rb"template/(?:new-project|migration)\.md[\"']?[ \t]*\r?$"
)

# The opening ``[`` of the top-level ``exclude`` array, at the start of a line.
_EXCLUDE_ARRAY_OPEN_RE = re.compile(r"^[ \t]*exclude[ \t]*=[ \t]*\[", re.MULTILINE)


def _entries_literal(entries: list[str]) -> str:
    """Return *entries* as TOML basic strings joined by ``", "``."""
    return ", ".join(
        '"' + entry.replace("\\", "\\\\").replace('"', '\\"') + '"' for entry in entries
    )


def _plan_sync_excludes(path: Path, entries: list[str]) -> tuple[str | None, list[str], str | None]:
    """Work out the new text of the sync-exclude file without writing it.

    Returns:
        ``(new_text, missing, problem)``. ``missing`` is every entry the file lacks.
        ``new_text`` is the text to write, or ``None`` when nothing is to be written
        (nothing missing, or *problem* says why the file is left alone).
    """
    if not path.exists():
        body = "".join(f'    "{entry}",\n' for entry in entries)
        return f"{_SYNC_EXCLUDE_HEADER}exclude = [\n{body}]\n", list(entries), None

    text = path.read_bytes().decode("utf-8")
    try:
        old = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return None, list(entries), f"is not valid TOML ({exc})"

    existing = old.get("exclude")
    if existing is not None and not isinstance(existing, list):
        return None, list(entries), "has an 'exclude' that is not a list"
    current: list[object] = list(existing) if existing is not None else []
    missing = [entry for entry in entries if entry not in current]
    if not missing:
        return None, [], None

    newline = "\r\n" if "\r\n" in text else "\n"
    if existing is None:
        literal = _entries_literal(missing)
        new_text = f"exclude = [{literal}]{newline}{text}"
    else:
        match = _EXCLUDE_ARRAY_OPEN_RE.search(text)
        if match is None:
            return None, missing, "writes 'exclude' in a form this edit cannot extend"
        tail = text[match.end() :]
        separator = "" if re.match(r"\s*\]", tail) else ", "
        new_text = f"{text[: match.end()]}{_entries_literal(missing)}{separator}{tail}"

    # Never write a file that does not parse to exactly the old data plus the new entries.
    expected = dict(old)
    expected["exclude"] = [*missing, *current]
    try:
        if tomllib.loads(new_text) != expected:
            return None, missing, "could not be extended safely"
    except tomllib.TOMLDecodeError:
        return None, missing, "could not be extended safely"
    return new_text, missing, None


def record_sync_excludes(
    root: Path | None = None,
    dry_run: bool = False,
    entries: list[str] | None = None,
) -> list[str]:
    """Record the paths a cleanup deletes in ``sync-exclude.toml``.

    Creates the file when absent. When present, inserts only the missing entries at
    the start of its ``exclude`` array, so comments and line endings survive. The
    result is re-parsed and must equal the old data plus the new entries; on
    malformed TOML, a non-list ``exclude`` or a mismatch the file is left untouched
    and the entries to add by hand are printed. Running it again changes nothing.

    Args:
        root: Project root directory (defaults to cwd).
        dry_run: If True, report what would be added but write nothing.
        entries: The entries to record (defaults to :data:`CLEANUP_SYNC_EXCLUDES`).
            ``cleanup --setup`` passes :data:`SETUP_SYNC_EXCLUDES`.

    Returns:
        The entries added (or that would be added). Empty when nothing was needed or
        the file was left untouched.

    Raises:
        OSError: The file could not be read or written.
    """
    if root is None:
        root = Path.cwd()
    path = root / SYNC_EXCLUDE_FILE

    new_text, missing, problem = _plan_sync_excludes(
        path, CLEANUP_SYNC_EXCLUDES if entries is None else entries
    )
    if problem is not None:
        Logger.warning(
            f"{SYNC_EXCLUDE_FILE.as_posix()} {problem}; left untouched. "
            f"Add these to its exclude list by hand: {_entries_literal(missing)}"
        )
        return []
    if new_text is None:
        return []
    if dry_run:
        Logger.info(f"Would add {len(missing)} entries to {SYNC_EXCLUDE_FILE.as_posix()}")
        return missing

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(new_text.encode("utf-8"))
    Logger.success(f"Recorded {len(missing)} removed paths in {SYNC_EXCLUDE_FILE.as_posix()}")
    return missing


def get_files_to_delete(mode: CleanupMode, root: Path | None = None) -> list[Path]:
    """Get list of files that would be deleted for the given mode.

    Args:
        mode: Cleanup mode (SETUP_ONLY or ALL)
        root: Project root directory (defaults to cwd)

    Returns:
        List of file paths that exist and would be deleted
    """
    if root is None:
        root = Path.cwd()

    files = SETUP_FILES.copy()
    if mode == CleanupMode.ALL:
        files.extend(ALL_TEMPLATE_FILES)

    existing_files = []
    for file_path in files:
        full_path = root / file_path
        if full_path.is_file():
            existing_files.append(full_path)

    return existing_files


def get_dirs_to_delete(mode: CleanupMode, root: Path | None = None) -> list[Path]:
    """Get list of directories that would be deleted for the given mode.

    Args:
        mode: Cleanup mode (only ALL mode deletes directories)
        root: Project root directory (defaults to cwd)

    Returns:
        List of directory paths that exist and would be deleted
    """
    if root is None:
        root = Path.cwd()

    if mode != CleanupMode.ALL:
        return []

    existing_dirs = []
    for dir_path in ALL_TEMPLATE_DIRS:
        full_path = root / dir_path
        if full_path.is_dir():
            existing_dirs.append(full_path)

    return existing_dirs


def remove_setup_nav_lines(root: Path | None = None, dry_run: bool = False) -> bool:
    """Remove only the nav lines for the pages ``cleanup --setup`` deletes.

    The rest of the Template section stays: the project keeps those pages. The file
    is read and written as bytes so line endings survive.

    Args:
        root: Project root directory (defaults to cwd)
        dry_run: If True, only report what would be changed

    Returns:
        True if mkdocs.yml was updated (or would be), False otherwise
    """
    if root is None:
        root = Path.cwd()

    mkdocs_file = root / "mkdocs.yml"
    if not mkdocs_file.is_file():
        return False

    lines = mkdocs_file.read_bytes().splitlines(keepends=True)
    kept = [line for line in lines if not _SETUP_NAV_LINE_RE.match(line.rstrip(b"\n"))]
    if len(kept) == len(lines):
        return False

    if dry_run:
        Logger.info("Would remove the New Project Setup and Migration nav lines from mkdocs.yml")
        return True

    mkdocs_file.write_bytes(b"".join(kept))
    Logger.success("Removed the New Project Setup and Migration nav lines from mkdocs.yml")
    return True


def update_mkdocs_nav(root: Path | None = None, dry_run: bool = False) -> bool:
    """Remove Template section from mkdocs.yml navigation.

    Args:
        root: Project root directory (defaults to cwd)
        dry_run: If True, only report what would be changed

    Returns:
        True if mkdocs.yml was updated (or would be), False otherwise
    """
    if root is None:
        root = Path.cwd()

    mkdocs_file = root / "mkdocs.yml"
    if not mkdocs_file.exists():
        return False

    content = mkdocs_file.read_text(encoding="utf-8")

    # Pattern to match the Template section in nav
    # Matches from "  - Template:" to the next "  - " at the same indent level or end of nav
    pattern = r"(  - Template:\n(?:      - [^\n]+\n)*)"

    if not re.search(pattern, content):
        return False

    if dry_run:
        Logger.info("Would remove Template section from mkdocs.yml")
        return True

    new_content = re.sub(pattern, "", content)
    mkdocs_file.write_text(new_content, encoding="utf-8", newline="\n")
    Logger.success("Removed Template section from mkdocs.yml")
    return True


@dataclass(frozen=True)
class ScrubRewrite:
    """One regex rewrite that ``scrub_template_references`` applies to a shipped file.

    Attributes:
        name: Identifier shared by the patterns that scrub one fragment.
        target: POSIX path of the file to rewrite, relative to the project root.
        pattern: Regex to substitute.
        replacement: Substitution text (empty string deletes the match).
        legacy: True for a pattern that matches only an older wording or format of
            the fragment. A legacy match never proves the scrubber still reaches
            the file as shipped: each ``name`` needs a non-legacy pattern that
            matches the real shipped file (tests/template/test_cleanup.py).
    """

    name: str
    target: str
    pattern: re.Pattern[str]
    replacement: str = ""
    legacy: bool = False


_PYPROJECT = "pyproject.toml"
_DOIT_REF = "docs/development/doit-tasks-reference.md"
_GITHUB_SETTINGS = "docs/development/github-repository-settings.md"
_RELEASE_AUTO = "docs/development/release-and-automation.md"

# Rewrites applied by ``scrub_template_references``. Patterns are applied blindly
# (``re.sub`` is a no-op when nothing matches); the function detects a scrub by
# comparing the final content to the original. Order within one target is the
# order of this table.
SCRUB_REWRITES: tuple[ScrubRewrite, ...] = (
    # --- pyproject.toml: ruff per-file-ignores for the suite -----------------
    # Shipped table form: the quoted key line through the closing ``]``. Body
    # lines are indented and may carry trailing comments.
    ScrubRewrite(
        name="pyproject-ruff-per-file-ignores",
        target=_PYPROJECT,
        pattern=re.compile(
            r'^"tools/pyproject_template/\*\.py" = \[\n'
            r"(?:[ \t][^\n]*\n)*"
            r"\]\n",
            re.MULTILINE,
        ),
    ),
    # Dotted form that ``pyproject-fmt`` produces from the table form.
    ScrubRewrite(
        name="pyproject-ruff-per-file-ignores",
        target=_PYPROJECT,
        pattern=re.compile(
            r'lint\.per-file-ignores\."tools/pyproject_template/\*\.py" = \[\n'
            r"(?:[ \t][^\n]*\n)*?"
            r"\]\n",
        ),
    ),
    # --- pyproject.toml: mypy override for the suite -------------------------
    # Current: the override that suppresses import errors for the suite's bare
    # module names (#700). Tolerant of indentation and further items, so it
    # matches both the shipped file and its ``pyproject-fmt`` form. The
    # ``doit.*`` override has a string ``module`` and is never matched.
    ScrubRewrite(
        name="pyproject-mypy-override",
        target=_PYPROJECT,
        pattern=re.compile(
            r"\[\[tool\.mypy\.overrides\]\]\n"
            r"(?:#[^\n]*\n)*"  # optional explanatory comments
            r'module = \[\s*"check_template_updates"[^\]]*\]\n'
            r"ignore_missing_imports = true\n"
            r"\n?",  # trailing blank line (optional so end-of-file is tolerated)
        ),
    ),
    # Legacy stanza form (``module = "tools.pyproject_template.*"``).
    ScrubRewrite(
        name="pyproject-mypy-override",
        target=_PYPROJECT,
        pattern=re.compile(
            r"\[\[tool\.mypy\.overrides\]\]\n"
            r"(?:# [^\n]*\n)*"
            r'module = "tools\.pyproject_template\.\*"\n'
            r'follow_imports = "skip"\n'
            r"\n?",
        ),
        legacy=True,
    ),
    # Legacy inline-array form that ``pyproject-fmt`` produced from the stanza.
    ScrubRewrite(
        name="pyproject-mypy-override",
        target=_PYPROJECT,
        pattern=re.compile(
            r"  # Standalone scripts using sys\.path manipulation; excluded from discovery\n"
            r"  # but still followed via imports from bootstrap\.py\n"
            r'  \{ module = "tools\.pyproject_template\.\*", follow_imports = "skip" \},\n',
        ),
        legacy=True,
    ),
    # --- doit-tasks-reference.md ---------------------------------------------
    # ``### template_clean`` section, up to (not including) ``### package_build``.
    ScrubRewrite(
        name="doit-tasks-reference-section",
        target=_DOIT_REF,
        pattern=re.compile(r"### `template_clean`\n.*?(?=### `package_build`)", re.DOTALL),
    ),
    # Table rows for the ``template`` target (targets table and Task Categories
    # table); ``template_clean`` is its only task.
    ScrubRewrite(
        name="doit-tasks-reference-rows",
        target=_DOIT_REF,
        pattern=re.compile(r"^\| `template` \|[^\n]*\n", re.MULTILINE),
    ),
    # --- github-repository-settings.md ---------------------------------------
    # Intro sentence linking the deleted ``repo_settings.py``. The trailing space
    # is part of the match so the next sentence joins cleanly.
    ScrubRewrite(
        name="github-settings-intro",
        target=_GITHUB_SETTINGS,
        pattern=re.compile(
            r"New repositories created from the template are configured automatically by\n"
            r"\[`repo_settings\.py`\]\(\.\./\.\./tools/pyproject_template/repo_settings\.py\) via\n"
            r"`update_all_repo_settings\(\)`\. ",
        ),
    ),
    # --- release-and-automation.md -------------------------------------------
    # "New projects (bootstrap flow)" paragraph. REWRITES the first two lines
    # (the ``configure.py`` link goes); the rest of the paragraph and the
    # ``git push origin v0.0.0`` block are untouched.
    ScrubRewrite(
        name="release-bootstrap-paragraph",
        target=_RELEASE_AUTO,
        pattern=re.compile(
            r"\*\*New projects \(bootstrap flow\)\.\*\* `tools/pyproject_template/configure\.py`\n"
            r"auto-seeds a `v0\.0\.0` tag on the root commit, so nothing else is required\. The\n",
        ),
        replacement=(
            "**New projects (bootstrap flow).** A `v0.0.0` tag is auto-seeded on the "
            "root commit during initial setup, so nothing else is required. The\n"
        ),
    ),
    # Older wording of the same paragraph.
    ScrubRewrite(
        name="release-bootstrap-paragraph",
        target=_RELEASE_AUTO,
        pattern=re.compile(
            r"\*\*New projects \(bootstrap flow\)\.\*\* `tools/pyproject_template/configure\.py`\n"
            r"auto-seeds a `v0\.0\.0` tag on the root commit, so nothing else is required —\n"
            r"only push it when you're ready:\n",
        ),
        replacement=(
            "**New projects (bootstrap flow).** A `v0.0.0` tag is auto-seeded on the\n"
            "root commit during initial setup, so nothing else is required — only push\n"
            "it when you're ready:\n"
        ),
        legacy=True,
    ),
)

# Markers used by ``check_stale_template_references`` to surface any future
# regression of the #469 family bug class. Conservative list with zero
# false-positive risk in a spawned project: every reference to
# ``tools/pyproject_template/`` is broken once the directory is deleted; the
# ``template/tools-reference.md`` link is defensive coverage in case the TOC
# regenerator misses it; ``tools/doit/template_clean`` is namespaced enough
# that no legitimate file should match. ``bootstrap.py`` is excluded because
# legitimate ``curl ... bootstrap.py`` reinstall references survive in some
# docs.
_STALE_TEMPLATE_MARKERS = (
    "tools/pyproject_template/",
    "template/tools-reference.md",
    "tools/doit/template_clean",
)


def scrub_template_references(root: Path | None = None, dry_run: bool = False) -> list[Path]:
    """Remove user-visible stale references to template-only machinery.

    Applies every rewrite in :data:`SCRUB_REWRITES` to the files that keep
    documentation or configuration for template-only tooling after the cleanup
    phase has deleted what those references point at. The targets are:

    * ``pyproject.toml`` — the ruff ``per-file-ignores`` entry for
      ``tools/pyproject_template/*.py`` and the mypy override naming the suite's
      bare module names, in the shipped form and the ``pyproject-fmt`` form.
    * ``docs/development/doit-tasks-reference.md`` — the ``### template_clean``
      section and the two table rows for the ``template`` target.
    * ``docs/development/github-repository-settings.md`` — the broken-link
      sentence in the intro and the ``Security Settings`` introductory paragraph
      that name the deleted ``repo_settings.py``.
    * ``docs/development/release-and-automation.md`` — rewrites the first lines
      of the "New projects (bootstrap flow)" paragraph so the broken link to
      ``configure.py`` is gone; the rest of the paragraph and the
      ``git push origin v0.0.0`` code block survive untouched.

    ``README.md`` is deliberately absent: since #697 the consumer README ships
    separately as ``README.template.md``, which never contained those sections.

    Files that do not exist are skipped. Patterns are applied blindly; ``re.sub``
    is a no-op when nothing matches, and a file counts as changed only when its
    final content differs from the original, so repeat calls record no change.

    Companion helpers in this module handle the cases where a regex per file
    is the wrong tool: :func:`regenerate_doc_toc` rebuilds
    ``docs/TABLE_OF_CONTENTS.md`` from the surviving ``docs/`` tree, and
    :func:`check_stale_template_references` performs a warn-only post-cleanup
    sweep that surfaces any future regression of this bug class.

    Args:
        root: Project root directory (defaults to cwd).
        dry_run: If True, report what would be changed but do not write files.

    Returns:
        Sorted list of paths whose contents changed (or would change, under
        ``dry_run``). Empty list when no scrub was needed.
    """
    if root is None:
        root = Path.cwd()

    targets: dict[str, list[ScrubRewrite]] = {}
    for rewrite in SCRUB_REWRITES:
        targets.setdefault(rewrite.target, []).append(rewrite)

    changed: list[Path] = []
    for target, rewrites in targets.items():
        path = root / target
        if not path.is_file():
            continue
        original = path.read_text(encoding="utf-8")
        new_content = original
        for rewrite in rewrites:
            new_content = rewrite.pattern.sub(rewrite.replacement, new_content)
        if new_content == original:
            continue
        if dry_run:
            Logger.info(f"Would scrub template-only references in {target}")
        else:
            path.write_text(new_content, encoding="utf-8", newline="\n")
            Logger.success(f"Removed template-only references from {target}")
        changed.append(path)

    return sorted(changed)


def edit_files_for_cleanup(
    mode: CleanupMode, root: Path | None = None, dry_run: bool = False
) -> bool:
    """Make the edits ``mode`` applies to the files that stay, deleting nothing.

    ``SETUP_ONLY`` removes the nav lines of the pages it deletes. ``ALL`` removes the
    Template nav section and scrubs the references to template-only machinery. The
    check applies the same edits to a copy of the template (#1488).

    Returns:
        True if ``mkdocs.yml`` was updated (or would be), False otherwise.
    """
    if root is None:
        root = Path.cwd()
    if mode == CleanupMode.SETUP_ONLY:
        return remove_setup_nav_lines(root, dry_run=dry_run)
    mkdocs_updated = update_mkdocs_nav(root, dry_run=dry_run)
    # Scrub user-visible references (pyproject.toml, README.md,
    # doit-tasks-reference.md, github-repository-settings.md,
    # release-and-automation.md) that still point at now-deleted files.
    scrub_template_references(root, dry_run=dry_run)
    return mkdocs_updated


def detect_cleanup_mode(root: Path, excludes: list[str]) -> CleanupMode | None:
    """Return the cleanup mode a project went through, or ``None`` when it did none.

    ``ALL`` when every :data:`CLEANUP_SYNC_EXCLUDES` entry is recorded, or when the
    project has neither ``docs/template/`` nor ``tools/doit/template_clean.py`` (a
    project cleaned before #1406 recorded nothing). ``SETUP_ONLY`` when every
    :data:`SETUP_SYNC_EXCLUDES` entry is recorded or all four paths are absent.
    """
    if all(entry in excludes for entry in CLEANUP_SYNC_EXCLUDES):
        return CleanupMode.ALL
    if (
        not (root / "docs" / "template").exists()
        and not (root / "tools" / "doit" / "template_clean.py").exists()
    ):
        return CleanupMode.ALL
    if all(entry in excludes for entry in SETUP_SYNC_EXCLUDES):
        return CleanupMode.SETUP_ONLY
    if not any((root / entry).exists() for entry in SETUP_SYNC_EXCLUDES):
        return CleanupMode.SETUP_ONLY
    return None


def paths_shed(mode: CleanupMode, root: Path) -> set[str]:
    """Return the posix paths under *root* that *mode* deletes (files and directory contents)."""
    shed: set[str] = set()
    for file_path in get_files_to_delete(mode, root):
        shed.add(file_path.relative_to(root).as_posix())
    for dir_path in get_dirs_to_delete(mode, root):
        for file_path in dir_path.rglob("*"):
            if file_path.is_file():
                shed.add(file_path.relative_to(root).as_posix())
    return shed


def regenerate_doc_toc(root: Path | None = None, dry_run: bool = False) -> bool:
    """Re-run ``tools/generate_doc_toc.py`` to rebuild ``docs/TABLE_OF_CONTENTS.md``.

    The TOC is driven from the surviving ``docs/`` tree, so once
    ``docs/template/`` is deleted in :class:`CleanupMode.ALL`, simply
    re-running the generator naturally drops every stale ``template/*.md``
    reference in one pass — much safer than a per-line regex strip, which
    would leave behind any future broken ``template/*.md`` link the regex
    didn't anticipate.

    The generator script returns exit ``0`` (no change) or ``1`` (changes
    written); both are treated as success. Anything else is logged as a
    warning and treated as a failure.

    Args:
        root: Project root directory (defaults to cwd).
        dry_run: If True, report what would be regenerated but do not invoke
            the subprocess.

    Returns:
        True if the TOC was (or would be) regenerated; False if the
        generator/TOC files are missing, the subprocess failed, or no
        changes were needed.
    """
    if root is None:
        root = Path.cwd()
    script = root / "tools" / "generate_doc_toc.py"
    toc = root / "docs" / "TABLE_OF_CONTENTS.md"
    if not script.is_file() or not toc.is_file():
        return False
    if dry_run:
        Logger.info("Would regenerate docs/TABLE_OF_CONTENTS.md")
        return True

    import subprocess  # nosec B404  # local import for invoking generate_doc_toc.py

    result = subprocess.run(
        [sys.executable, str(script)],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    # generate_doc_toc.py returns 0 (no change) or 1 (changes written); both
    # are success. Anything else is a real failure.
    if result.returncode not in (0, 1):
        Logger.warning(
            f"TOC regeneration failed (exit {result.returncode}): {result.stderr.strip()}"
        )
        return False
    if result.returncode == 1:
        Logger.success("Regenerated docs/TABLE_OF_CONTENTS.md")
        return True
    return False


def check_stale_template_references(
    root: Path | None = None,
) -> list[tuple[Path, int, str]]:
    """Scan post-cleanup docs and README for known template-only markers.

    A warn-only post-cleanup sweep. Surfaces any future regression of the
    #469 / #474 bug class (stale references to template-only files that
    survive the scrubber) in the wizard transcript instead of waiting for a
    manual grep. Catches arbitrary docs files, not just the targets handled
    explicitly by :func:`scrub_template_references`.

    The marker list (:data:`_STALE_TEMPLATE_MARKERS`) is conservative — every
    marker references a path that is guaranteed to be broken once the cleanup
    deletes its target.

    Args:
        root: Project root directory (defaults to cwd).

    Returns:
        List of ``(path, line_no, line_content)`` tuples for any survivors.
        Empty list when no stale references are found. The caller decides
        what to do with the result; this function never raises and never
        modifies any files.
    """
    if root is None:
        root = Path.cwd()

    survivors: list[tuple[Path, int, str]] = []
    candidates: list[Path] = []
    docs_dir = root / "docs"
    if docs_dir.is_dir():
        candidates.extend(sorted(docs_dir.rglob("*.md")))
    readme = root / "README.md"
    if readme.is_file():
        candidates.append(readme)

    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for line_no, line in enumerate(text.splitlines(), start=1):
            if any(marker in line for marker in _STALE_TEMPLATE_MARKERS):
                survivors.append((path, line_no, line))
    return survivors


def cleanup_template_files(
    mode: CleanupMode,
    root: Path | None = None,
    dry_run: bool = False,
) -> CleanupResult:
    """Remove template-specific files from the project.

    Args:
        mode: Cleanup mode (SETUP_ONLY or ALL)
        root: Project root directory (defaults to cwd)
        dry_run: If True, only report what would be deleted

    Returns:
        CleanupResult with details of what was deleted
    """
    if root is None:
        root = Path.cwd()

    deleted_files: list[Path] = []
    deleted_dirs: list[Path] = []
    failed: list[tuple[Path, str]] = []

    # Get files and directories to delete
    files_to_delete = get_files_to_delete(mode, root)
    dirs_to_delete = get_dirs_to_delete(mode, root)

    if not files_to_delete and not dirs_to_delete:
        Logger.info("No template files found to clean up")
        return CleanupResult([], [], [], False)

    # Report what will be deleted
    if files_to_delete:
        Logger.step(f"{'Would delete' if dry_run else 'Deleting'} files:")
        for file_path in files_to_delete:
            rel_path = file_path.relative_to(root)
            print(f"  - {rel_path}")

    if dirs_to_delete:
        Logger.step(f"{'Would delete' if dry_run else 'Deleting'} directories:")
        for dir_path in dirs_to_delete:
            rel_path = dir_path.relative_to(root)
            print(f"  - {rel_path}/")

    if dry_run:
        # Check mkdocs update
        mkdocs_would_update = False
        if mode == CleanupMode.SETUP_ONLY:
            mkdocs_would_update = remove_setup_nav_lines(root, dry_run=True)
            regenerate_doc_toc(root, dry_run=True)
            try:
                record_sync_excludes(root, dry_run=True, entries=SETUP_SYNC_EXCLUDES)
            except OSError as e:
                Logger.warning(f"Could not read {SYNC_EXCLUDE_FILE.as_posix()}: {e}")
        if mode == CleanupMode.ALL:
            mkdocs_would_update = update_mkdocs_nav(root, dry_run=True)
            # Also report any scrub targets; the return value is discarded
            # here because CleanupResult has no field for it.
            scrub_template_references(root, dry_run=True)
            # Mirror the live path's TOC regenerate step (read-only under
            # dry_run). check_stale_template_references is read-only too,
            # but it's only called in the live path because dry_run already
            # promises no writes — running it here would just be noise.
            regenerate_doc_toc(root, dry_run=True)
            try:
                record_sync_excludes(root, dry_run=True)
            except OSError as e:
                Logger.warning(f"Could not read {SYNC_EXCLUDE_FILE.as_posix()}: {e}")
        return CleanupResult(files_to_delete, dirs_to_delete, [], mkdocs_would_update)

    # Delete files
    for file_path in files_to_delete:
        try:
            file_path.unlink()
            deleted_files.append(file_path)
        except OSError as e:
            failed.append((file_path, str(e)))

    # Delete directories (only for ALL mode, and only after files are deleted)
    # Sort by depth (deepest first) to avoid deleting parent before child
    for dir_path in sorted(dirs_to_delete, key=lambda p: len(p.parts), reverse=True):
        try:
            if dir_path.exists():
                shutil.rmtree(dir_path)
                deleted_dirs.append(dir_path)
        except OSError as e:
            failed.append((dir_path, str(e)))

    # Update mkdocs.yml if removing all template files
    mkdocs_updated = edit_files_for_cleanup(mode, root, dry_run=False)
    if mode == CleanupMode.SETUP_ONLY:
        # The deleted pages leave the nav and the TOC, and the four removed paths are
        # recorded, so the shipped doc tests and the drift check agree (#1415).
        regenerate_doc_toc(root, dry_run=False)
        try:
            record_sync_excludes(root, dry_run=False, entries=SETUP_SYNC_EXCLUDES)
        except OSError as e:
            failed.append((root / SYNC_EXCLUDE_FILE, str(e)))
    if mode == CleanupMode.ALL:
        # Regenerate the TOC from the surviving docs/ tree so any broken
        # template/*.md links naturally drop out (no per-line regex needed).
        regenerate_doc_toc(root, dry_run=False)
        # Record the deleted paths so the drift check and the shipped doc tests
        # agree the project does not carry them (#1406).
        try:
            record_sync_excludes(root, dry_run=False)
        except OSError as e:
            failed.append((root / SYNC_EXCLUDE_FILE, str(e)))
        # Warn-only regression sweep: surface any stale template references
        # that survived the targeted scrubs above. Catches future drift in
        # arbitrary docs files, not just the ones explicitly handled.
        stale = check_stale_template_references(root)
        if stale:
            Logger.warning(f"Stale template references survived cleanup ({len(stale)} hits):")
            for path, line_no, content in stale:
                rel = path.relative_to(root) if path.is_relative_to(root) else path
                print(f"  - {rel}:{line_no}: {content.strip()}")

    # Report results
    if deleted_files:
        Logger.success(f"Deleted {len(deleted_files)} files")
    if deleted_dirs:
        Logger.success(f"Deleted {len(deleted_dirs)} directories")
    if failed:
        Logger.warning(f"Failed to delete {len(failed)} items:")
        for path, error in failed:
            rel_path = path.relative_to(root) if path.is_relative_to(root) else path
            print(f"  - {rel_path}: {error}")

    return CleanupResult(deleted_files, deleted_dirs, failed, mkdocs_updated)


def prompt_cleanup(root: Path | None = None) -> CleanupMode | None:
    """Interactively prompt user for cleanup mode.

    Args:
        root: Project root directory (defaults to cwd)

    Returns:
        Selected CleanupMode, or None if user chose to keep all files
    """
    if root is None:
        root = Path.cwd()

    print()
    Logger.header("Template File Cleanup")
    print()
    print("Would you like to remove template-specific files?")
    print()
    print("  [1] Remove setup files only (keep update checking)")
    print("      Removes: bootstrap.py, setup_repo.py, the new-project and migration pages")
    print("      Keeps: manage.py, check_template_updates.py (for future updates); the removed")
    print("      paths are recorded in .config/pyproject_template/sync-exclude.toml")
    print()
    print("  [2] Remove all template files (no future update checking)")
    print("      Removes: All template tools and documentation")
    print("      Keeps: .config/pyproject_template/ (your settings); the removed paths")
    print("      are recorded in its sync-exclude.toml")
    print("      Warning: You won't be able to check for template updates")
    print()
    print("  [3] Keep all files")
    print()

    while True:
        try:
            choice = input("Select option [1-3]: ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            return None

        if choice == "1":
            return CleanupMode.SETUP_ONLY
        elif choice == "2":
            return CleanupMode.ALL
        elif choice == "3":
            return None
        else:
            print("Invalid option. Please enter 1, 2, or 3.")


def main() -> int:
    """Main entry point for standalone usage."""
    import argparse

    parser = argparse.ArgumentParser(description="Remove template-specific files from the project.")
    parser.add_argument(
        "--setup",
        action="store_true",
        help="Remove setup files only (keep update checking)",
    )
    parser.add_argument(
        "--all",
        action="store_true",
        help="Remove all template files (no future update checking)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be deleted without actually deleting",
    )

    args = parser.parse_args()

    # Determine mode. Annotated up front because ``prompt_cleanup()`` in the
    # else-branch returns ``CleanupMode | None``; without this, mypy infers
    # ``CleanupMode`` from the first branch and then reports the ``is None``
    # guard below as unreachable.
    mode: CleanupMode | None
    if args.setup and args.all:
        Logger.error("Cannot specify both --setup and --all")
        return 1
    elif args.setup:
        mode = CleanupMode.SETUP_ONLY
    elif args.all:
        mode = CleanupMode.ALL
    else:
        # Interactive mode
        mode = prompt_cleanup()
        if mode is None:
            Logger.info("Keeping all template files")
            return 0

    # Perform cleanup
    result = cleanup_template_files(mode, dry_run=args.dry_run)

    if args.dry_run:
        Logger.info("Dry run complete. No files were deleted.")

    return 0 if not result.failed else 1


if __name__ == "__main__":
    sys.exit(main())

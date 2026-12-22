#!/usr/bin/env python3
"""
check-template-updates.py - Compare project against latest template

This script fetches the latest pyproject-template release and shows which files
differ from the template. User can then manually review and merge changes.

Usage:
    python tools/pyproject_template/check_template_updates.py
    python tools/pyproject_template/manage.py check --template-version v2.2.0
    python tools/pyproject_template/check_template_updates.py --skip-changelog

Requirements:
    - Git installed
    - Python 3.12+
    - Internet connection (to fetch template)

Author: Generated from pyproject-template
License: MIT
"""

from __future__ import annotations

import argparse
import filecmp
import fnmatch
import json
import os
import re
import shutil
import subprocess  # nosec B404  # subprocess is required to run git and gh
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

try:
    import tomllib  # py311+
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore[no-redef]

# Support running as script or as module
_script_dir = Path(__file__).parent
if str(_script_dir) not in sys.path:
    sys.path.insert(0, str(_script_dir))

# Import shared utilities
from three_way import (  # noqa: E402,F401  # re-exported: callers use ctu.<name>
    _SKIP_PATTERNS,
    _Candidate,
    _git_blob_sha,
    _is_skipped,
    _map_to_project,
    _template_files,
    classify,
    prepare_trees,
    print_three_way,
    removed_from_archives,
)
from utils import (  # noqa: E402  # sys.path is set up above
    SHA_RE,
    SUITE_ONLY_EXCLUDES,
    SYNC_EXCLUDE_FILE,
    TEMPLATE_OWNED_TEST_FILES,
    TEMPLATE_REPO,
    TEMPLATE_URL,
    Colors,
    Logger,
    download_and_extract_archive,
    extracted_template_commit,
    github_api_request,
)

# Frozen set for O(1) membership tests in the hot path of compare_files.
_TEMPLATE_OWNED_TEST_SET: frozenset[str] = frozenset(TEMPLATE_OWNED_TEST_FILES)

# Default archive URL derived from template constants
# The template is a rolling `main`; a tag or SHA can be named explicitly.
DEFAULT_TEMPLATE_REF = "main"

# Downstream copies of the template-sync skill (#806, shared-skill layout #972).
# These are downstream-owned: a sync adopts them through the normal drift triage,
# never by this check overwriting them.
TEMPLATE_SYNC_SKILL_REL_PATHS = (
    ".agents/skills/template-sync/SKILL.md",
    ".claude/skills/template-sync/SKILL.md",
)

# Upstream location of the skill source at a ref, named in the warning below so
# an agent or admin can go re-read the current instructions before triaging a sync.
TEMPLATE_SYNC_SKILL_URL = (
    "https://raw.githubusercontent.com/{repo}/{ref}/.agents/skills/template-sync/SKILL.md"
)


def load_sync_excludes(project_root: Path) -> list[str]:
    """Load project-managed sync exclude patterns.

    Reads ``.config/pyproject_template/sync-exclude.toml`` from ``project_root``
    and returns the top-level ``exclude`` array as a list of glob patterns. The
    file is hand-managed by the downstream project; ``SettingsManager.save()``
    does not touch it.

    Args:
        project_root: Project root directory.

    Returns:
        List of glob patterns. Returns an empty list when the file is absent,
        unreadable, malformed TOML, or missing/non-list ``exclude`` key.
    """
    exclude_file = project_root / SYNC_EXCLUDE_FILE
    if not exclude_file.is_file():
        return []

    try:
        with exclude_file.open("rb") as f:
            data = tomllib.load(f)
    except (tomllib.TOMLDecodeError, OSError) as exc:
        Logger.warning(f"Could not read {SYNC_EXCLUDE_FILE}: {exc}")
        return []

    excludes = data.get("exclude", [])
    if not isinstance(excludes, list):
        Logger.warning(f"{SYNC_EXCLUDE_FILE}: 'exclude' must be a list of strings; ignoring.")
        return []

    return [str(item) for item in excludes if isinstance(item, str)]


class TemplateRefError(RuntimeError):
    """The template ref could not be pinned to a commit."""


def resolve_template_ref(ref: str) -> str:
    """Resolve *ref* -- a tag, branch or commit SHA -- to a commit SHA.

    One identity for a template version, matching what `bootstrap.py` pins
    (ADR-9020). A tag, a branch and a SHA all resolve here, so a comparison can
    be reproduced later and both halves of a sync can name the same commit.

    Raises:
        TemplateRefError: offline, rate-limited, an unknown ref or a non-SHA
            response. Unlike `bootstrap.resolve_ref`, the drift check does not
            continue against the moving ref: an extract of a moving ref cannot
            be recorded as a sync point, and continuing used to replace the
            reviewed extract `sync` needs (#1026).
    """
    if SHA_RE.match(ref):
        return ref

    api_url = f"https://api.github.com/repos/{TEMPLATE_REPO}/commits/{ref}"
    request = github_api_request(api_url, accept="application/vnd.github.sha")
    authenticated = request.has_header("Authorization")
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # nosec B310  # fixed GitHub https URL, no user-supplied scheme
            sha: str = response.read().decode("utf-8").strip()
    except urllib.error.HTTPError as e:
        cause = "rate limited" if e.code in (403, 429) else str(e)
        raise TemplateRefError(_ref_error_message(ref, cause, authenticated)) from e
    except Exception as e:
        raise TemplateRefError(_ref_error_message(ref, str(e), authenticated)) from e

    if not SHA_RE.match(sha):
        raise TemplateRefError(
            _ref_error_message(ref, "unexpected response from the API", authenticated)
        )
    return sha


def _ref_error_message(ref: str, cause: str, authenticated: bool) -> str:
    """Name the cause of a failed ref lookup and the remedy for it."""
    if authenticated:
        remedy = (
            "check network access and that the ref exists, or wait for the API rate "
            "limit to reset, then re-run the check"
        )
    else:
        remedy = (
            "set GITHUB_TOKEN (e.g. GITHUB_TOKEN=$(gh auth token)) or log in with "
            "`gh auth login`, then re-run the check"
        )
    return f"Could not resolve '{ref}' to a commit ({cause}): {remedy}."


def download_template(target_dir: Path, ref: str | None = None) -> Path:
    """Download and extract the template at *ref* (a tag, branch or SHA).

    `ref` is resolved to a commit first, so one URL shape serves all three and
    the archive is a fixed commit rather than a moving branch.

    Raises:
        TemplateRefError: *ref* could not be pinned; nothing was downloaded.
    """
    commit = resolve_template_ref(ref or DEFAULT_TEMPLATE_REF)
    archive_url = f"{TEMPLATE_URL}/archive/{commit}.zip"

    template_root = Path(download_and_extract_archive(archive_url, target_dir))
    Logger.success(f"Template extracted to {template_root}")
    return template_root


def open_changelog(template_dir: Path) -> None:
    """Open CHANGELOG.md in user's editor."""
    changelog = template_dir / "CHANGELOG.md"
    if not changelog.exists():
        Logger.warning("CHANGELOG.md not found in template")
        return

    editor = os.environ.get("EDITOR", "less")

    print(f"\n{Colors.CYAN}Opening CHANGELOG.md for review...{Colors.NC}")
    print("(Close the editor when you're done)\n")

    try:
        subprocess.run([editor, str(changelog)], check=True)
    except subprocess.CalledProcessError:
        Logger.warning(f"Failed to open editor '{editor}'")
    except FileNotFoundError:
        Logger.warning(f"Editor '{editor}' not found, skipping changelog view")


def _read_toml(path: Path) -> dict[str, object]:
    """Return the parsed TOML at *path*, or an empty dict if it is missing or unreadable."""
    try:
        with path.open("rb") as handle:
            return tomllib.load(handle)
    except (OSError, tomllib.TOMLDecodeError):
        return {}


def _as_table(value: object) -> dict[str, object]:
    """Return *value* if it is a TOML table, else an empty dict."""
    return value if isinstance(value, dict) else {}


def _package_from_settings(project_root: Path) -> str | None:
    """Return the package recorded in ``.config/pyproject_template/settings.toml``."""
    data = _read_toml(project_root / ".config" / "pyproject_template" / "settings.toml")
    name = _as_table(data.get("project")).get("package_name")
    return name if isinstance(name, str) and name else None


def _package_from_pyproject(project_root: Path) -> str | None:
    """Return the package ``pyproject.toml`` names, if it exists under ``src/``.

    The wheel target's ``packages = ["src/<name>"]`` wins; otherwise the project name,
    normalised to an import name. A name with no matching directory is not trusted.
    """
    data = _read_toml(project_root / "pyproject.toml")
    candidates: list[str] = []
    tool = _as_table(data.get("tool"))
    wheel = _as_table(
        _as_table(_as_table(_as_table(tool.get("hatch")).get("build")).get("targets")).get("wheel")
    )
    packages = wheel.get("packages")
    if isinstance(packages, list):
        for entry in packages:
            if isinstance(entry, str) and entry.replace("\\", "/").startswith("src/"):
                candidates.append(entry.replace("\\", "/").split("/")[1])
    name = _as_table(data.get("project")).get("name")
    if isinstance(name, str) and name:
        candidates.append(re.sub(r"[-.\s]+", "_", name).lower())
    for candidate in candidates:
        if (
            candidate
            and candidate != "package_name"
            and (project_root / "src" / candidate).is_dir()
        ):
            return candidate
    return None


def _package_from_directory(project_root: Path) -> str | None:
    """Return the first directory under ``src/`` that is not ``package_name`` (fallback)."""
    src_dir = project_root / "src"
    if src_dir.exists():
        for item in sorted(src_dir.iterdir()):
            if item.is_dir() and item.name != "package_name" and not item.name.startswith("."):
                return item.name
    return None


def _detect_project_package(project_root: Path) -> str | None:
    """Return the project's package under ``src/`` (the one that is not ``package_name``).

    Recorded settings win, then ``pyproject.toml``; the first directory under ``src/``
    is only a fallback, because a second directory there can be picked wrongly.
    """
    recorded = _package_from_settings(project_root)
    if recorded and recorded != "package_name":
        return recorded
    return _package_from_pyproject(project_root) or _package_from_directory(project_root)


def compare_files(
    project_root: Path,
    template_root: Path,
    excludes: list[str] | None = None,
) -> tuple[list[Path], list[Path]]:
    """Compare project files against template.

    Args:
        project_root: Project root directory.
        template_root: Extracted upstream template directory.
        excludes: Optional list of glob patterns (matched via :func:`fnmatch.fnmatch`
            against upstream-relative posix paths). When ``None``, the patterns are
            loaded from the project's ``sync-exclude.toml`` via
            :func:`load_sync_excludes`.

    Returns:
        ``(different_files, excluded_files)``. Both lists contain upstream-relative
        paths whose contents differ from the project. Files matching ``excludes``
        appear only in ``excluded_files``; everything else lands in
        ``different_files``. Files matching the hardcoded ``skip_patterns`` set
        are not in either list.
    """
    if excludes is None:
        excludes = load_sync_excludes(project_root)

    actual_package_name = _detect_project_package(project_root)

    different_files: list[Path] = []
    excluded_files: list[Path] = []

    # Walk through template files
    for template_file in template_root.rglob("*"):
        if not template_file.is_file():
            continue

        # Skip hardcoded build-artifact patterns.
        rel_path = template_file.relative_to(template_root)
        if _is_skipped(rel_path):
            continue

        # Map src/package_name/* to src/{actual_package_name}/*
        mapped_path = _map_to_project(rel_path, actual_package_name)

        # Compare with project file
        project_file = project_root / mapped_path
        if project_file.exists() and filecmp.cmp(template_file, project_file, shallow=False):
            continue  # Files match; nothing to report.

        # File differs (or is missing). Bucket it.
        rel_str = rel_path.as_posix()

        # Template-owned tooling tests are never adoptable drift: they live and
        # run in the template's own CI only. Skip them silently so they never
        # appear in different_files (and therefore never show up as "please
        # adopt this test" suggestions to downstream projects).
        if rel_str in _TEMPLATE_OWNED_TEST_SET:
            continue

        # The suite glob `cleanup --all` records, and the exact `setup_repo.py` entry
        # `cleanup --setup` records, must not hide a suite file that is back on disk (a
        # stale install from `bootstrap.py --sync`): ignore exactly those entries for
        # files the project has. Every other entry keeps meaning "skip this file", and
        # an absent file stays excluded.
        active = excludes
        if project_file.exists():
            active = [pat for pat in excludes if pat not in SUITE_ONLY_EXCLUDES]

        if active and any(fnmatch.fnmatch(rel_str, pat) for pat in active):
            excluded_files.append(rel_path)
        else:
            different_files.append(rel_path)

    return sorted(different_files), sorted(excluded_files)


@dataclass(frozen=True)
class RemovedFile:
    """A file the template removed or renamed that the project still has.

    ``state`` compares the project's file with the template's old version:
    ``unmodified`` (identical blob), ``modified`` (differs) or ``unknown`` (the
    old content was not available, as for an edited rename seen through the API).
    """

    old_path: str
    new_path: str | None
    project_path: str
    state: str


class RemovedFilesUnavailableError(Exception):
    """The compare API could not give a trustworthy list of removed files."""

    def __init__(self, reason: str, *, older: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.older = older  # the checked ref is behind the recorded commit


# The compare API lists at most this many files and never says it cut the list short.
COMPARE_API_FILE_LIMIT = 300


def removed_from_compare_api(old: str, new: str) -> list[_Candidate]:
    """List files removed or renamed between commits *old* and *new* via the compare API.

    Raises:
        RemovedFilesUnavailableError: the request or parse failed, *new* is not ahead of
            *old*, or the list may be truncated (300 files or more).
    """
    url = f"https://api.github.com/repos/{TEMPLATE_REPO}/compare/{old}...{new}?per_page=100"
    request = github_api_request(url)
    try:
        with urllib.request.urlopen(request, timeout=15) as response:  # nosec B310  # fixed GitHub https URL
            data = json.loads(response.read().decode("utf-8"))
        status = data["status"]
        files = data["files"]
    except Exception as e:
        raise RemovedFilesUnavailableError(f"compare API unavailable ({e})") from e

    if status not in ("ahead", "identical"):
        raise RemovedFilesUnavailableError(
            f"the checked ref is '{status}' relative to the recorded commit",
            older=status == "behind",
        )
    if not isinstance(files, list) or len(files) >= COMPARE_API_FILE_LIMIT:
        raise RemovedFilesUnavailableError("compare API file list is missing or may be truncated")

    candidates: list[_Candidate] = []
    try:
        for entry in files:
            if entry["status"] == "removed":
                candidates.append(_Candidate(entry["filename"], None, entry["sha"]))
            elif entry["status"] == "renamed":
                # Without edits the blob is unchanged, so the new sha is also the old one.
                old_blob = entry["sha"] if entry.get("changes") == 0 else None
                candidates.append(
                    _Candidate(entry["previous_filename"], entry["filename"], old_blob)
                )
    except (KeyError, TypeError) as e:
        raise RemovedFilesUnavailableError(f"unexpected compare API entry ({e})") from e
    return candidates


def find_removed_files(
    project_root: Path,
    since_commit: str | None,
    new_commit: str | None,
    template_dir: Path,
    tmp_dir: Path,
    excludes: list[str] | None = None,
) -> tuple[list[RemovedFile], str | None]:
    """Find files the template removed or renamed since *since_commit* that the project has.

    The compare API is asked first; when it cannot be trusted the old commit's
    archive is downloaded to ``tmp_dir/removed-check-<sha7>/`` and compared with
    *template_dir* (the extract of *new_commit*). Nothing is ever deleted.

    Returns:
        ``(removed, note)``. ``note`` explains why the check could not run, or None.
    """
    if not isinstance(since_commit, str) or not SHA_RE.match(since_commit):
        return [], "No recorded sync commit: files the template removed could not be checked."
    if not isinstance(new_commit, str) or not SHA_RE.match(new_commit):
        return [], (
            "The checked ref is not a pinned commit: files the template removed "
            "could not be checked."
        )
    if since_commit.lower() == new_commit.lower():
        return [], None

    if excludes is None:
        excludes = load_sync_excludes(project_root)

    note: str | None = None
    try:
        candidates = removed_from_compare_api(since_commit, new_commit)
    except RemovedFilesUnavailableError as exc:
        if exc.older:
            return [], (
                f"{exc.reason}: files the template removed could not be checked "
                "against an older ref."
            )
        candidates_or_none, note = _removed_from_old_archive(
            since_commit, template_dir, tmp_dir, exc.reason
        )
        if candidates_or_none is None:
            return [], note
        candidates = candidates_or_none

    package = _detect_project_package(project_root)
    removed: list[RemovedFile] = []
    for cand in sorted(candidates, key=lambda c: c.old_path):
        rel = Path(cand.old_path)
        if _is_skipped(rel):
            continue
        project_rel = _map_to_project(rel, package)
        project_file = project_root / project_rel
        if not project_file.is_file():
            continue  # The project does not have it (never had it, or it was shed).
        # The project has the file, so the suite-only entries must not hide it.
        active = [pat for pat in excludes if pat not in SUITE_ONLY_EXCLUDES]
        if any(fnmatch.fnmatch(cand.old_path, pat) for pat in active):
            continue
        if cand.old_blob is None:
            state = "unknown"
        elif _git_blob_sha(project_file) == cand.old_blob:
            state = "unmodified"
        else:
            state = "modified"
        removed.append(RemovedFile(cand.old_path, cand.new_path, project_rel.as_posix(), state))
    return removed, note


def _removed_from_old_archive(
    since_commit: str, template_dir: Path, tmp_dir: Path, reason: str
) -> tuple[list[_Candidate] | None, str | None]:
    """Fallback: diff the recorded commit's archive against *template_dir*."""
    work_dir = tmp_dir / f"removed-check-{since_commit[:7]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        old_dir = download_template(work_dir, since_commit)
        return removed_from_archives(old_dir, template_dir), None
    except (SystemExit, TemplateRefError, OSError) as e:
        return None, (
            f"Files the template removed could not be checked ({reason}; the recorded "
            f"commit could not be downloaded: {e}). The drift check itself completed."
        )
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def print_removed_files(removed: list[RemovedFile]) -> None:
    """Print the removed-or-renamed section. Report only: nothing is deleted."""
    print(
        f"\n{Colors.YELLOW}Removed or renamed in the template since your last sync "
        f"({len(removed)} files):{Colors.NC}"
    )
    print("━" * 60)
    wording = {
        "unmodified": "same as the template's old version",
        "modified": "differs from the template's old version",
        "unknown": "renamed upstream with edits; compare by hand",
    }
    for item in removed:
        what = f"renamed to {item.new_path}" if item.new_path else "removed"
        print(f"  {item.project_path} {Colors.CYAN}({what}; {wording[item.state]}){Colors.NC}")
    print(
        "\nThe check only reports these. They are listed until your next sync; "
        "the repo admin decides whether to remove them."
    )


def _imports_pyproject_tooling(content: str) -> bool:
    """Return True if ``content`` has a real import of the pyproject_template tooling.

    Anchored to actual ``import`` / ``from`` statements so that docstring or comment
    mentions of ``tools.pyproject_template`` (for example the note left behind in the
    split-out ``tests/template/test_properties.py``) do not count. This also keeps the
    coupling guard from matching ``tools.doit`` imports, which ``bootstrap --sync`` does
    not refresh.
    """
    return bool(
        re.search(
            r"^\s*(?:from|import)\s+tools\.pyproject_template\b",
            content,
            re.MULTILINE,
        )
    )


def _emit_coupling_warnings(different_files: list[Path], project_root: Path) -> None:
    """Warn when a drifted non-template-owned test imports tooling that has also drifted.

    This is a backstop for future straddlers: if a ``tests/template/test_*.py``
    file is NOT in ``TEMPLATE_OWNED_TEST_FILES`` (so it shows up as normal drift)
    but its local copy imports from ``tools.pyproject_template``, AND the tooling
    itself has also drifted, the downstream needs to run ``bootstrap --sync``
    first so the tooling matches what the test expects.

    Args:
        different_files: Paths (upstream-relative) returned by ``compare_files``.
        project_root: Downstream project root.
    """
    # Only engage the guard when the tooling itself has also drifted.
    tooling_drifted = any(
        file_path.as_posix().startswith("tools/pyproject_template/")
        for file_path in different_files
    )
    if not tooling_drifted:
        return

    for file_path in different_files:
        rel_str = file_path.as_posix()
        if not (rel_str.startswith("tests/template/test_") and rel_str.endswith(".py")):
            continue
        local_file = project_root / file_path
        if not local_file.is_file():
            continue
        try:
            content = local_file.read_text(encoding="utf-8")
        except OSError:
            continue
        if _imports_pyproject_tooling(content):
            Logger.warning(
                f"{rel_str}: imports tools/pyproject_template/ which has also drifted — "
                "run 'bootstrap --sync' to refresh tooling before adopting this test."
            )


def stale_template_sync_skill_copies(project_root: Path, template_root: Path) -> list[Path]:
    """Return project-relative paths of ``template-sync`` ``SKILL.md`` copies that are stale.

    Checks each path in ``TEMPLATE_SYNC_SKILL_REL_PATHS`` -- the ``.agents/`` and
    ``.claude/`` copies of the skill -- against ``template_root``. A path the
    template lacks is skipped: it names an older ref that predates the
    shared-skill layout (#806), so its absence is not drift, just a ref that
    predates the feature.

    A path is stale when the project's copy is missing, or when its contents
    differ from the template's.

    Args:
        project_root: Downstream project root.
        template_root: Extracted upstream template directory.

    Returns:
        Sorted project-relative paths that are missing or differ. Empty when
        both copies match, or the template has neither path.
    """
    stale: list[Path] = []
    for rel in TEMPLATE_SYNC_SKILL_REL_PATHS:
        template_file = template_root / rel
        if not template_file.is_file():
            continue  # Older ref predates #806 -- not stale, just absent upstream.

        project_file = project_root / rel
        if not project_file.is_file() or not filecmp.cmp(
            template_file, project_file, shallow=False
        ):
            stale.append(Path(rel))

    return sorted(stale)


def _warn_stale_template_sync_skill(
    stale: list[Path], project_root: Path, ref: str = DEFAULT_TEMPLATE_REF
) -> None:
    """Warn, before the drift report, that the local ``template-sync`` skill is stale.

    Prints nothing when ``stale`` is empty. This only warns and never writes --
    the skill is downstream-owned (#806), and adopting a stale copy goes through
    the normal drift triage (Step 5 of the skill itself), not an overwrite here.
    A skill that is already running also cannot usefully reload itself mid-sync.

    Args:
        stale: Project-relative paths returned by ``stale_template_sync_skill_copies``.
        project_root: Downstream project root the paths are relative to.
        ref: Template ref the copies were compared against, named in the URL.
    """
    if not stale:
        return

    Logger.warning(
        "Your local template-sync skill is older than the template's. Re-read "
        f"{TEMPLATE_SYNC_SKILL_URL.format(repo=TEMPLATE_REPO, ref=ref)} before triaging this sync."
    )
    for rel_path in stale:
        status = "(differs)" if (project_root / rel_path).is_file() else "(missing)"
        print(f"  {rel_path} {status}")


def _fetch_old_template(
    project_root: Path,
    tmp_dir: Path,
    since_commit: str | None,
    new_commit: str | None,
    template_dir: Path,
) -> tuple[Path | None, str | None]:
    """Return the template tree at the recorded commit, or ``(None, reason)``.

    The tree is kept at ``compare/old`` next to the reviewed extract, so the next
    check, which replaces the whole extract directory, removes it too. The reviewed
    extract is never touched. The archive is downloaded to a work directory of its own
    because ``download_template`` replaces ``<target>/extracted``.
    """
    if not isinstance(since_commit, str) or not SHA_RE.match(since_commit):
        return None, "No recorded sync commit, so the old template version is unknown."
    if not isinstance(new_commit, str) or not SHA_RE.match(new_commit):
        return None, "The checked ref is not a pinned commit, so the versions cannot be compared."
    if since_commit.lower() == new_commit.lower():
        return template_dir, None

    work_dir = tmp_dir / f"template-old-{since_commit[:7]}"
    work_dir.mkdir(parents=True, exist_ok=True)
    try:
        old_dir = download_template(work_dir, since_commit)
        destination = template_dir.parent / "compare" / "old"
        if destination.exists():
            shutil.rmtree(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(old_dir), str(destination))
        return destination, None
    except (SystemExit, TemplateRefError, OSError) as e:
        return None, f"The recorded commit could not be downloaded: {e}."
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)


def _report_three_way(
    project_root: Path,
    template_dir: Path,
    old_dir: Path,
    since_commit: str | None,
    *,
    show_project_changes: bool,
    show_excluded: bool,
) -> None:
    """Group the differences by who changed them and print the report."""
    Logger.header("Comparing the recorded template version, the new one and your project")
    package = _detect_project_package(project_root)
    excludes = load_sync_excludes(project_root)
    old_root, new_root = old_dir, template_dir
    shed: frozenset[str] = frozenset()
    try:
        prepared = prepare_trees(
            project_root,
            old_dir,
            template_dir,
            template_dir.parent / "compare",
            package=package,
            excludes=excludes,
        )
    except OSError as e:
        Logger.warning(
            f"Could not configure the template copies ({e}); comparing them as they are."
        )
    else:
        old_root, new_root, shed = prepared.old_root, prepared.new_root, prepared.shed
        if prepared.missing:
            Logger.warning(
                "Could not tell how your project was configured for: "
                f"{', '.join(prepared.missing)}. The template's placeholder is kept for "
                "them, so files that use them show as changed in your project."
            )
    result = classify(
        project_root,
        old_root,
        new_root,
        package=package,
        excludes=excludes,
        shed=shed,
    )
    print_three_way(
        result,
        project_root=project_root,
        old_root=old_root,
        new_root=new_root,
        old_commit=since_commit,
        new_commit=extracted_template_commit(template_dir),
        show_project_changes=show_project_changes,
        show_excluded=show_excluded,
    )
    _emit_coupling_warnings([item.upstream_path for item in result.to_take()], project_root)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compare your project against the latest pyproject-template."
    )
    parser.add_argument(
        "--template-version",
        type=str,
        default=None,
        help=(
            "Compare against a specific template ref -- a tag, a branch, or a commit "
            "SHA. Defaults to 'main'."
        ),
    )
    parser.add_argument(
        "--skip-changelog",
        action="store_true",
        help="Skip opening CHANGELOG.md in editor",
    )
    parser.add_argument(
        "--keep-template",
        action="store_true",
        help="Keep downloaded template after comparison (don't clean up)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Show what would be checked without downloading (currently same as normal)",
    )
    parser.add_argument(
        "--show-excluded",
        action="store_true",
        help="List paths skipped via .config/pyproject_template/sync-exclude.toml",
    )
    return parser.parse_args(argv)


def _report_two_way(
    project_root: Path,
    template_dir: Path,
    tmp_dir: Path,
    since_commit: str | None,
    show_excluded: bool,
) -> None:
    """Print the report of files that differ from the template's current version."""
    Logger.header("Comparing your project to template")
    different_files, excluded_files = compare_files(project_root, template_dir)

    # Detect user's actual package name for display mapping
    actual_package_name = _detect_project_package(project_root)

    # Files the template deleted or renamed since the recorded sync commit. Computed
    # before the drift branch so "matches perfectly" is only said when nothing was
    # removed either (#1453).
    removed_files, removed_note = find_removed_files(
        project_root,
        since_commit,
        extracted_template_commit(template_dir),
        template_dir,
        tmp_dir,
    )

    if not different_files and not removed_files:
        Logger.success("Your project matches the template perfectly!")
        print("\nNo differences found.")
    elif not different_files:
        print("\nNo files differ from the template's current version.")
    else:
        count = len(different_files)
        print(f"\n{Colors.YELLOW}Files different from template ({count} files):{Colors.NC}")
        print("━" * 60)

        for file_path in different_files:
            # Map src/package_name/* to src/{actual_package_name}/* for checking
            mapped_path = _map_to_project(file_path, actual_package_name)

            project_file = project_root / mapped_path
            if project_file.exists():
                print(f"  {file_path}")
            else:
                print(f"  {file_path} {Colors.CYAN}(new in template){Colors.NC}")

        # Coupling guard: warn when a non-template-owned drifted test imports
        # tooling that has also drifted — the user needs to bootstrap --sync first.
        _emit_coupling_warnings(different_files, project_root)

        # Show how to compare
        Logger.header("How to Review Changes")
        template_rel = template_dir.relative_to(project_root)
        print(f"Template files downloaded to: {Colors.CYAN}{template_rel}{Colors.NC}\n")

        print("To compare specific files:")
        # Show a few example diff commands
        for file_path in different_files[:3]:
            project_file = project_root / file_path
            template_file = template_dir / file_path
            if project_file.exists():
                print(f"  diff {file_path} {template_file.relative_to(project_root)}")

        if len(different_files) > 3:
            print(f"  ... ({len(different_files) - 3} more files)")

        print(f"\nOr browse all template files: {template_dir.relative_to(project_root)}/")

    if removed_files:
        print_removed_files(removed_files)
    if removed_note:
        Logger.warning(removed_note)

    if excluded_files:
        print(
            f"\n{Colors.CYAN}Skipped per project policy: {len(excluded_files)} files "
            f"(see {SYNC_EXCLUDE_FILE}){Colors.NC}"
        )
        if show_excluded:
            for file_path in excluded_files:
                print(f"  {file_path}")


def run_check_updates(
    template_version: str | None = None,
    skip_changelog: bool = False,
    keep_template: bool = False,
    dry_run: bool = False,
    show_excluded: bool = False,
    since_commit: str | None = None,
    three_way: bool = False,
    show_project_changes: bool = False,
) -> int:
    """Check for template updates.

    Args:
        template_version: Template ref to compare against -- a tag, branch or SHA.
        skip_changelog: Skip opening CHANGELOG.md in editor.
        keep_template: Keep downloaded template after comparison.
        dry_run: Show what would be done without making changes.
        show_excluded: List paths skipped via the project's sync-exclude.toml.
        since_commit: Commit recorded at the last sync; files the template removed
            or renamed since then are reported (#1453). None skips that check.
        three_way: Compare the template at *since_commit*, the template at the checked
            ref and the project, and report by group (#1488). Without a usable
            recorded commit the two-way report is shown, with the reason.
        show_project_changes: With *three_way*, list the files changed only in the project.

    Returns:
        Exit code (0 for success, non-zero for error).
    """
    project_root = Path.cwd()
    tmp_dir = project_root / "tmp"
    tmp_dir.mkdir(exist_ok=True)

    # Which template snapshot to compare against. `main` by default -- this
    # template publishes no releases, and the previous code only reached `main`
    # by failing a releases/latest lookup first (#781).
    ref = template_version or DEFAULT_TEMPLATE_REF
    Logger.info(f"Comparing against template ref: {ref}")

    if dry_run:
        Logger.info("Dry run mode - would download and compare template files")
        return 0

    # Download template. A ref that cannot be pinned stops the check before
    # anything on disk changes, so a reviewed extract survives it (#1026).
    try:
        template_dir = download_template(tmp_dir, ref)
    except TemplateRefError as e:
        Logger.error(str(e))
        return 1

    # Warn -- before anything else -- if the local template-sync skill copies
    # are older than the template just downloaded. An agent following a stale
    # skill triages the rest of this sync on out-of-date instructions.
    stale_skill_copies = stale_template_sync_skill_copies(project_root, template_dir)
    _warn_stale_template_sync_skill(stale_skill_copies, project_root, ref)

    # Open CHANGELOG.md for review
    if not skip_changelog:
        open_changelog(template_dir)

    done = False
    if three_way:
        old_dir, reason = _fetch_old_template(
            project_root,
            tmp_dir,
            since_commit,
            extracted_template_commit(template_dir),
            template_dir,
        )
        if old_dir is None:
            Logger.warning(f"{reason} Showing the two-way report instead.")
        else:
            _report_three_way(
                project_root,
                template_dir,
                old_dir,
                since_commit,
                show_project_changes=show_project_changes,
                show_excluded=show_excluded,
            )
            done = True
    if not done:
        _report_two_way(project_root, template_dir, tmp_dir, since_commit, show_excluded)

    # Cleanup
    if not keep_template:
        print()
        Logger.info("Cleaning up downloaded template...")
        shutil.rmtree(template_dir.parent)
        Logger.success("Cleanup complete")
    else:
        print()
        Logger.info(f"Template kept at: {template_dir.relative_to(project_root)}")

    print()
    return 0


def main(argv: list[str] | None = None) -> int:
    """Main entry point for CLI usage."""
    args = parse_args(argv)
    return run_check_updates(
        template_version=args.template_version,
        skip_changelog=args.skip_changelog,
        keep_template=args.keep_template,
        dry_run=args.dry_run,
        show_excluded=args.show_excluded,
    )


if __name__ == "__main__":
    import sys

    print("This script should not be run directly.")
    print("Please use: python manage.py")
    sys.exit(1)

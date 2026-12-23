"""The `security-triage` skill, and the rules it states about suppressions (#834).

A suppression is the shortest way past a bandit or pip-audit finding, so most of this file scans
the repository for wrong ones: no test ID, no reason, a stale comment, or a comment where bandit
never looks. The skill itself is checked for the two decisions that belong to the user and that
nothing else enforces. `test_skill_structure.py` checks its steps, commands and pointers (#1486).
"""

from __future__ import annotations

import fnmatch
import importlib.util
import io
import json
import re
import subprocess
import sys
import tokenize
import tomllib
from pathlib import Path

import pytest
from skill_doc import section, shell_lines, skill_text

REPO_ROOT = Path(__file__).resolve().parents[1]

NAME = "security-triage"


@pytest.mark.parametrize(
    ("step", "setting"), [("### Step 2:", "`skips`"), ("### Step 3:", "ignor")]
)
def test_the_user_decides_on_a_wider_suppression(step: str, setting: str) -> None:
    """No hook stops an agent that edits `skips` or adds `--ignore-vuln`, so the skill must."""
    items = re.split(r"\n(?=\d\. )", section(skill_text(NAME), step))
    assert any(re.search(r"\bask\b", item) and setting in item for item in items)


def test_no_command_ignores_an_advisory() -> None:
    """The hook does not block `--ignore-vuln`; it blocks `uv add`."""
    assert [c for c in shell_lines(skill_text(NAME)) if "--ignore-vuln" in c] == []


# Bandit reads everything between `nosec` and the next `#` as a list of test IDs, so a reason
# written inside that list prints a `Test in comment` warning per word (#1079).
_NOSEC_COMMENT = re.compile(r"#\s*nosec\b([^#\n]*)")
_NOSEC_ID_LIST = re.compile(r"(?:\s+B\d+)*\s*")


def _noisy_nosec(line: str) -> bool:
    """True when a `# nosec` comment carries anything but test IDs before its closing `#`."""
    match = _NOSEC_COMMENT.search(line)
    return match is not None and _NOSEC_ID_LIST.fullmatch(match.group(1)) is None


def test_the_noisy_nosec_scanner_detects_a_violation() -> None:
    noisy = "import os  # nosec B404 - " + "reason words"
    quiet = "import os  # nosec B404  # " + "reason words"
    assert _noisy_nosec(noisy)
    assert not _noisy_nosec(quiet)
    assert not _noisy_nosec("import os  # nosec B404 B603")
    assert not _noisy_nosec("x = 1  # no suppression here")


def test_no_nosec_comment_puts_its_reason_inside_the_id_list() -> None:
    """Write `# nosec <ID>  # <reason>`; a reason before the second `#` is read as test IDs."""
    this_file = Path(__file__).resolve()
    offenders: list[str] = []
    roots = [REPO_ROOT / name for name in ("src", "tools", "tests", "examples")]
    paths = [REPO_ROOT / "bootstrap.py"]
    for root in roots:
        if root.is_dir():
            paths.extend(root.rglob("*.py"))
    for path in paths:
        if not path.is_file() or path.resolve() == this_file:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if _noisy_nosec(line):
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{number}")
    assert not offenders, (
        "put the reason after a second `#`, not inside the nosec ID list: " + ", ".join(offenders)
    )


# A suppression with no stated reason cannot be reviewed later (#1241), and `# noqa: X - reason`
# is the wrong shape: ruff reads it, but the repo writes `# noqa: X  # reason`.
_SUPPRESSION = re.compile(r"#\s*(?:nosec|noqa)\b")
_NOSEC_WITH_REASON = re.compile(r"#\s*nosec\b[^#\n]*#\s*\S")
_BARE_NOSEC = re.compile(r"#\s*nosec\b(?!\s+B\d)")
_NOQA_WITH_REASON = re.compile(r"#\s*noqa\b[^#\n]*#\s*\S")
_NOQA_DASH_REASON = re.compile(r"#\s*noqa:\s*[A-Z0-9, ]+\s-\s")


def _suppression_problem(line: str) -> str | None:
    """Return why a suppression comment on `line` is malformed, or None when it is fine."""
    if _SUPPRESSION.search(line) is None:
        return None
    if _NOQA_DASH_REASON.search(line):
        return "write `# noqa: X  # reason`, not `# noqa: X - reason`"
    if _BARE_NOSEC.search(line):
        return "nosec names no test ID, so it hides every finding on the line"
    if re.search(r"#\s*nosec\b", line) and not _NOSEC_WITH_REASON.search(line):
        return "nosec has no `# <reason>` after its ID list"
    if re.search(r"#\s*noqa\b", line) and not _NOQA_WITH_REASON.search(line):
        return "noqa has no `# <reason>` after its code list"
    return None


def test_the_suppression_scanner_detects_a_violation() -> None:
    assert _suppression_problem("import os  # nosec B404") is not None
    assert _suppression_problem("import os  # nosec B404  # needed") is None
    assert _suppression_problem("import os  # nosec  # needed") is not None
    assert _suppression_problem("x = 1  # noqa: E402") is not None
    assert _suppression_problem("x = 1  # noqa: E402  # path set up") is None
    assert _suppression_problem("x = 1  # noqa: N818 - a reason") is not None
    assert _suppression_problem("x = 1") is None


def test_every_suppression_states_a_reason_in_the_shipped_files() -> None:
    """Every `# nosec` names its test IDs, and every `# nosec` and `# noqa` has a reason."""
    this_file = Path(__file__).resolve()
    paths = [REPO_ROOT / "bootstrap.py"]
    for name in ("src", "tools", "tests", "examples"):
        root = REPO_ROOT / name
        if root.is_dir():
            paths.extend(root.rglob("*.py"))
    offenders: list[str] = []
    for path in paths:
        if not path.is_file() or path.resolve() == this_file:
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            problem = _suppression_problem(line)
            if problem:
                offenders.append(f"{path.relative_to(REPO_ROOT)}:{number}: {problem}")
    assert not offenders, "\n".join(offenders)


# A `# nosec` on a line where bandit finds nothing prints `nosec encountered ... but no failed
# test` on every run and hides which suppressions still matter (#1084). Bandit has no setting that
# makes it fatal, so scan its output.
_STALE_NOSEC = "nosec encountered"
requires_bandit = pytest.mark.skipif(
    importlib.util.find_spec("bandit") is None,
    reason="bandit is in the `security` extra and is not installed",
)


def _bandit_stale_nosec(*targets: Path, config: bool = True) -> list[str]:
    """Run bandit over `targets` and return the stale-`nosec` warnings it printed.

    `config=False` skips `pyproject.toml`, whose `exclude_dirs` lists `tmp/*`: that drops a
    repo-relative `tmp/...` path, and a pytest temp directory is not one, but the detector test
    skips the config rather than depend on where the temp directory lives.
    """
    args = ["-c", "pyproject.toml"] if config else []
    result = subprocess.run(
        [sys.executable, "-m", "bandit", *args, "-r", *map(str, targets)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return [line for line in (result.stdout + result.stderr).splitlines() if _STALE_NOSEC in line]


@requires_bandit
def test_the_stale_nosec_guard_detects_a_violation(tmp_path: Path) -> None:
    # Bandit only tests code inside a function, so both fixtures wrap the handler in one.
    stale = tmp_path / "stale.py"
    stale.write_text(
        "def f() -> int:\n    try:\n        return 1\n"
        "    except Exception:  # nosec B110\n        return 0\n",
        encoding="utf-8",
    )
    assert _bandit_stale_nosec(stale, config=False), "bandit printed no warning for a stale nosec"
    live = tmp_path / "live.py"
    live.write_text(
        "def f() -> None:\n    try:\n        return None\n"
        "    except Exception:  # nosec B110\n        pass\n",
        encoding="utf-8",
    )
    assert not _bandit_stale_nosec(live, config=False)


@requires_bandit
def test_no_nosec_comment_is_stale() -> None:
    """Remove a `# nosec` that suppresses nothing, or move it to the line bandit reports."""
    targets = [
        REPO_ROOT / name for name in ("src", "tools", "bootstrap.py") if (REPO_ROOT / name).exists()
    ]
    stale = _bandit_stale_nosec(*targets)
    assert not stale, "stale nosec comments:\n" + "\n".join(stale)


# A `# nosec` that names an ID in `[tool.bandit] skips`, or sits in a file bandit's `exclude_dirs`
# drops, suppresses nothing: the test never runs. Both are read from `pyproject.toml` (#1241).
_NOSEC_TOKEN = re.compile(r"^#\s*nosec\b([^#\n]*)")
_BANDIT_ID = re.compile(r"\bB\d+\b")


def _bandit_config() -> dict[str, list[str]]:
    """Return the `[tool.bandit]` table of `pyproject.toml`."""
    data = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    return data["tool"]["bandit"]  # type: ignore[no-any-return]


def _tracked_python_files() -> list[str]:
    """Return every git-tracked `.py` path, relative to the repository root."""
    result = subprocess.run(
        ["git", "ls-files", "-z", "--", "*.py"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    # `git ls-files` lists a tracked file until its deletion is committed (#1406).
    return [name for name in result.stdout.split("\0") if name and (REPO_ROOT / name).is_file()]


def _nosec_comments(source: str) -> list[tuple[int, str]]:
    """Return (line, ID-list text) for each `# nosec` comment; string literals are ignored.

    Only a comment that opens with `nosec` counts, so prose that mentions one does not.
    """
    found: list[tuple[int, str]] = []
    try:
        for token in tokenize.generate_tokens(io.StringIO(source).readline):
            if token.type != tokenize.COMMENT:
                continue
            match = _NOSEC_TOKEN.search(token.string)
            if match:
                found.append((token.start[0], match.group(1)))
    except (tokenize.TokenError, IndentationError, SyntaxError):
        return found
    return found


def _skipped_ids(id_list: str, skips: list[str]) -> list[str]:
    """Return the IDs in *id_list* that bandit's `skips` already disables."""
    return [found for found in _BANDIT_ID.findall(id_list) if found in skips]


def _bandit_never_reads(path: str, exclude_dirs: list[str]) -> bool:
    """Mirror bandit's `_is_file_included`: an fnmatch glob or a substring of the path excludes."""
    return any(fnmatch.fnmatch(path, ex) or ex in path for ex in exclude_dirs)


def test_the_skipped_id_scanner_detects_a_violation() -> None:
    skips = ["B101", "B603", "B607"]
    assert _skipped_ids(" B603", skips) == ["B603"]
    assert _skipped_ids(" B404 B603", skips) == ["B603"]
    assert _skipped_ids(" B404", skips) == []
    assert _skipped_ids("", skips) == []
    source = "import os  # nosec B404  # reason\ntext = '# nosec B603'\n"
    assert _nosec_comments(source) == [(1, " B404  ")]


def test_no_nosec_comment_names_a_skipped_id() -> None:
    """Delete the whole `# nosec`: a skipped ID is never run, so naming it is dead text."""
    skips = _bandit_config()["skips"]
    offenders: list[str] = []
    for name in _tracked_python_files():
        source = (REPO_ROOT / name).read_text(encoding="utf-8")
        offenders.extend(
            f"{name}:{line}: {', '.join(ids)}"
            for line, text in _nosec_comments(source)
            if (ids := _skipped_ids(text, skips))
        )
    assert not offenders, "nosec names an ID in [tool.bandit] skips:\n" + "\n".join(offenders)


def test_the_excluded_path_scanner_detects_a_violation() -> None:
    """Bare entries substring-match, so `docs` drops `tools/doit/docs.py` (#1249)."""
    exclude_dirs = ["tests", "tmp", "docs", "examples", "site"]
    assert _bandit_never_reads("tests/conftest.py", exclude_dirs)
    assert _bandit_never_reads("examples/api/main.py", exclude_dirs)
    assert _bandit_never_reads("tools/doit/docs.py", exclude_dirs)
    assert not _bandit_never_reads("tools/doit/base.py", exclude_dirs)
    assert not _bandit_never_reads("tools/doit/testing.py", exclude_dirs)


def test_the_anchored_excluded_path_scanner_detects_a_violation() -> None:
    """Anchored `<name>/*` entries drop the top-level directory and nothing nested."""
    exclude_dirs = ["tests/*", "tmp/*", "docs/*", "examples/*", "site/*"]
    assert _bandit_never_reads("tests/conftest.py", exclude_dirs)
    assert _bandit_never_reads("examples/api/main.py", exclude_dirs)
    assert not _bandit_never_reads("tools/doit/docs.py", exclude_dirs)
    assert not _bandit_never_reads("tools/docs/x.py", exclude_dirs)
    assert not _bandit_never_reads("src/pkg/tests/x.py", exclude_dirs)
    assert not _bandit_never_reads("tools/doit/base.py", exclude_dirs)
    assert not _bandit_never_reads("tools/doit/testing.py", exclude_dirs)


def test_exclude_dirs_cannot_match_inside_scanned_trees() -> None:
    """No tracked file under `src/` or `tools/` may be dropped by `exclude_dirs` (#1249)."""
    exclude_dirs = _bandit_config()["exclude_dirs"]
    dropped = [
        name
        for name in _tracked_python_files()
        if name.startswith(("src/", "tools/")) and _bandit_never_reads(name, exclude_dirs)
    ]
    assert not dropped, "exclude_dirs drops files `doit code_security` must scan:\n" + "\n".join(
        dropped
    )


@requires_bandit
def test_doit_security_scans_every_tracked_file_under_src_and_tools() -> None:
    """Run bandit as `doit code_security` does and check each tracked file was scanned (#1249)."""
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "bandit",
            "-c",
            "pyproject.toml",
            "-r",
            "src/",
            "tools/",
            "-f",
            "json",
            "-q",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    # Bandit reports native paths (backslashes on Windows, sometimes a leading
    # "./"); git reports POSIX ones, so normalise before comparing.
    scanned = {Path(key).as_posix() for key in json.loads(result.stdout)["metrics"]}
    missing = [
        name
        for name in _tracked_python_files()
        if name.startswith(("src/", "tools/")) and name not in scanned
    ]
    assert not missing, "bandit skipped tracked files:\n" + "\n".join(missing)


def test_no_nosec_comment_sits_where_bandit_never_reads() -> None:
    """Delete a `# nosec` in a file `[tool.bandit] exclude_dirs` drops: bandit never reads it."""
    exclude_dirs = _bandit_config()["exclude_dirs"]
    offenders: list[str] = []
    for name in _tracked_python_files():
        if not _bandit_never_reads(name, exclude_dirs):
            continue
        source = (REPO_ROOT / name).read_text(encoding="utf-8")
        offenders.extend(f"{name}:{line}" for line, _ in _nosec_comments(source))
    assert not offenders, "nosec in a file bandit never reads:\n" + "\n".join(offenders)

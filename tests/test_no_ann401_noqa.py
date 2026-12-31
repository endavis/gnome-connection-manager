"""Keep the ANN401 suppression comment out of the files that ship (#1508).

A project made from the template may list ANN401 in ruff's global ``ignore``. Ruff then
reports every such suppression comment as an unused ``noqa`` (RUF100), so a sync that adopts
the file breaks ``doit code_check``. The shipped files annotate with ``object``, a precise
type or a named alias instead, which passes ruff whether ANN401 is selected or ignored.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SHIPPED_DIRS = ("tools/doit", "tools/hooks", "tests")
# Built in two parts so this file does not match its own pattern.
SUPPRESSION = re.compile(r"noqa\s*:[^#\n]*\bANN" + "401")


def test_shipped_files_do_not_suppress_ann401() -> None:
    """No file under ``tools/doit``, ``tools/hooks`` or ``tests`` carries the suppression."""
    offenders = [
        f"{path.relative_to(REPO_ROOT).as_posix()}:{number}"
        for directory in SHIPPED_DIRS
        for path in sorted((REPO_ROOT / directory).rglob("*.py"))
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1)
        if SUPPRESSION.search(line)
    ]
    assert offenders == []

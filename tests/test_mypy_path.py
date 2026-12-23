"""mypy sees GCM's types whichever file it is given (#701).

`doit code_type_check` names `src/`, so mypy reads GCM from there. A check of one test alone
does not: it imports GCM as the installed package, which has no `py.typed`, and mypy took every
name of it for `Any`, with nothing said, as `ignore_missing_imports` is on. It then reported
errors that are not there, and left that result in the cache, where the next full check, the
commit hook's too, repeated some of them. `mypy_path` in `pyproject.toml` sends it to `src/`.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
ASKS_WHAT_IT_SEES = """\
from gnome_connection_manager.utils import store
reveal_type(store.WindowState)
"""


def test_a_check_that_does_not_name_src_still_sees_gcms_types(tmp_path: Path) -> None:
    """`reveal_type` prints what mypy takes a name for: `Any` without the setting. MYPYPATH is
    dropped, as it would do the setting's work, and the cache is this test's own."""
    done = subprocess.run(
        [
            sys.executable,
            "-m",
            "mypy",
            f"--cache-dir={tmp_path / 'cache'}",
            "-c",
            ASKS_WHAT_IT_SEES,
        ],
        cwd=REPO,
        env={name: value for name, value in os.environ.items() if name != "MYPYPATH"},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )

    assert done.returncode == 0, done.stdout + done.stderr
    [revealed] = [line for line in done.stdout.splitlines() if "Revealed type is" in line]
    assert "panel_width: int" in revealed, revealed

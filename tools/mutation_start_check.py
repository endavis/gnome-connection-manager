#!/usr/bin/env python3
"""Check that a mutmut run can start, without running the whole mutation suite (#1547).

mutmut runs every selected test on its rewritten copy of the package before it checks any
mutant, and stops the whole run when one of them fails there (``failed to collect stats``). A
test that passes in ``ci.yml`` can fail on the rewritten code: mutmut wraps each function in a
trampoline, so a test that asserts a call stack or the caller's frame, the file a warning is
attributed to, or the public names of a module fails while the package is correct. Nothing in a
pull request showed this; it surfaced in the weekly run, after the merge. See "Tests That Fail
Under mutmut" in ``docs/development/ci-cd-testing.md``.

This script uses only the mutmut command line, so it does not depend on the package's name:

1. ``mutmut run <sentinel>``, a name that matches no mutant. mutmut generates the mutants,
   runs every selected test on the rewritten code, saves the stats, then stops at the filter
   having checked no mutant. Its message names the filter, so seeing the sentinel in the output
   proves every selected test passed. Any other outcome is a failure, or the project has
   nothing to mutate.
2. The project has nothing to mutate when ``mutmut results --all true`` lists no mutant and
   the first run said that no test covers any mutant. That is a skip and exits 0. An empty
   listing with another message, a crashing ``results`` or a project whose mutants no selected
   test covers fails.
3. Otherwise the first listed mutant that a selected test covers (``mutmut tests-for-mutant``)
   is run with ``mutmut run <mutant>``. The check fails when that run exits non-zero or leaves
   the mutant with a status other than ``killed``, ``survived``, ``timeout`` or
   ``caught by type check``. A surviving mutant is a test gap for the weekly run, not a
   failure here.

An existing ``mutants/`` makes mutmut reuse the old stats, so the script stops and never deletes
it: run it in a clean checkout, or remove the directory yourself.

Usage:
    uv run python tools/mutation_start_check.py [--root DIR]

Exit status: 0 when the run can start or the project has nothing to mutate, 1 otherwise, with
mutmut's output printed.
"""

from __future__ import annotations

import argparse
import os
import subprocess  # nosec B404  # subprocess is required to run mutmut
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

# Matches no mutant: mutmut names the filter in the error it stops with.
SENTINEL = "mutation_start_check_matches_no_mutant"
# What mutmut prints when no selected test covers any mutant (mutmut/__main__.py).
NOTHING_TO_TEST = "could not find any test case for any mutant"
# A mutant with one of these statuses was tested; the others are no verdict.
PASSING_STATUSES = ("killed", "survived", "timeout", "caught by type check")
# How many listed mutants to ask for covering tests before giving up.
MAX_CANDIDATES = 200
MUTANTS_DIR = "mutants"

# Takes mutmut's arguments; returns its exit status and its output.
Runner = Callable[[Sequence[str]], tuple[int, str]]


def make_runner(root: Path) -> Runner:
    """Return a runner that calls ``python -m mutmut`` in *root*."""

    def run(args: Sequence[str]) -> tuple[int, str]:
        done = subprocess.run(
            [sys.executable, "-m", "mutmut", *args],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            errors="replace",
            check=False,
        )
        return done.returncode, done.stdout

    return run


def clean_output(text: str) -> str:
    """Return *text* without mutmut's spinner redraws (carriage returns) and blank lines."""
    lines = text.replace("\r", "\n").splitlines()
    return "\n".join(line for line in lines if line.strip())


def parse_listing(text: str) -> list[tuple[str, str]]:
    """Parse ``mutmut results`` lines, ``name: status``, split on the last ``": "``."""
    listed: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or ": " not in line:
            continue
        name, _, status = line.rpartition(": ")
        listed.append((name, status))
    return listed


def _fail(message: str, output: str = "") -> int:
    """Print *message* (and *output*) and return the failing exit status."""
    if output:
        print(clean_output(output))
    prefix = "::error::" if os.environ.get("GITHUB_ACTIONS") == "true" else ""
    print(f"{prefix}{message}")
    return 1


def check(root: Path, runner: Runner) -> int:
    """Run the check in *root* with *runner*; return the exit status."""
    if (root / MUTANTS_DIR).exists():
        return _fail(
            f"{root / MUTANTS_DIR} exists, so mutmut would reuse its old stats and test none of "
            "the current code. Remove it and run again; this script never deletes it."
        )

    code, first_output = runner(["run", SENTINEL])
    if code != 0 and SENTINEL not in first_output:
        return _after_stopped_run(runner, code, first_output)
    print("Every selected test passes on mutmut's rewritten code.")

    mutant = _first_covered_mutant(runner)
    if mutant is None:
        return _fail(
            "mutmut generated mutants but no selected test covers any of them, so a mutation run "
            "would check none.",
            first_output,
        )
    code, output = runner(["run", mutant])
    if code != 0:
        return _fail(f"`mutmut run {mutant}` exited {code}.", output)
    code, listing = runner(["results", "--all", "true"])
    if code != 0:
        return _fail(
            f"`mutmut results` exited {code}, so the status of {mutant} is unknown.", listing
        )
    status = dict(parse_listing(listing)).get(mutant)
    if status not in PASSING_STATUSES:
        return _fail(
            f"{mutant} has status {status!r}, not one of {', '.join(PASSING_STATUSES)}.", output
        )
    print(f"mutmut started and checked {mutant}: {status}.")
    return 0


def _after_stopped_run(runner: Runner, code: int, first_output: str) -> int:
    """Decide between a skip and a failure when the first run stopped before the filter."""
    results_code, listing = runner(["results", "--all", "true"])
    if results_code != 0:
        return _fail(
            f"`mutmut run` exited {code}, and `mutmut results` exited {results_code}.",
            first_output + "\n" + listing,
        )
    if parse_listing(listing) or NOTHING_TO_TEST not in first_output:
        return _fail(f"`mutmut run` exited {code} before it could check a mutant.", first_output)
    print("The project has no mutants to test: skipped.")
    return 0


def _first_covered_mutant(runner: Runner) -> str | None:
    """Return the first listed mutant a selected test covers, or None."""
    code, listing = runner(["results", "--all", "true"])
    if code != 0:
        return None
    names = [name for name, _ in parse_listing(listing)]
    for name in names[:MAX_CANDIDATES]:
        code, tests = runner(["tests-for-mutant", name])
        if code == 0 and tests.strip():
            return name
    return None


def main(argv: Sequence[str] | None = None, runner: Runner | None = None) -> int:
    """Parse *argv*, run the check, and return the exit status."""
    parser = argparse.ArgumentParser(
        description=__doc__.split("\n\n", maxsplit=1)[0] if __doc__ else None
    )
    parser.add_argument(
        "--root", type=Path, default=Path.cwd(), help="the project directory (default: here)"
    )
    args = parser.parse_args(argv)
    root: Path = args.root.resolve()
    return check(root, runner if runner is not None else make_runner(root))


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""Keep one GitHub issue listing the mutants that survive the weekly mutation run (#1352).

``.github/workflows/mutation.yml`` runs this after a successful mutmut run, with the
``mutmut results --all true`` listing. A survivor used to show only in the run's log, which
nobody reads. This opens one tracking issue, updates it on later runs, and closes it when no
mutant survives.

Usage:
    python tools/mutation_issue.py <results.txt> --run-url URL --owner OWNER

Needs ``gh`` on ``PATH`` with ``GH_TOKEN`` and ``GH_REPO`` set. An empty or missing results file
changes nothing and exits 0. A ``gh`` failure propagates, so the job fails.
"""

from __future__ import annotations

import argparse
import datetime
import json
import subprocess  # nosec B404  # subprocess is required to run gh
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path

TITLE = "🧬 Surviving mutants from the weekly mutation run"
# Both are test gaps for the mutation-triage skill. "timeout" counts as killed.
TARGET_STATUSES = ("survived", "no tests")
MAX_BODY_CHARS = 65536
# Room kept for the closing "and K more" line and the footer.
_RESERVED_CHARS = 400

# Takes the arguments after ``gh`` and the text for stdin; returns stdout.
Gh = Callable[[list[str], str | None], str]


def _run_gh(args: list[str], stdin: str | None = None) -> str:
    """Run ``gh`` with *args*, feeding it *stdin*, and return its output."""
    done = subprocess.run(["gh", *args], input=stdin, capture_output=True, text=True, check=True)
    return done.stdout


def parse_results(text: str) -> list[tuple[str, str]]:
    """Parse ``name: status`` lines, splitting on the last ``": "`` (statuses hold spaces)."""
    results: list[tuple[str, str]] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or ": " not in line:
            continue
        name, _, status = line.rpartition(": ")
        results.append((name, status))
    return results


def score(results: list[tuple[str, str]]) -> str:
    """Return the mutation score as ci-cd-testing.md defines it: killed over all mutants."""
    total = len(results)
    if total == 0:
        return "none, as mutmut listed no mutants"
    killed = sum(1 for _, status in results if status == "killed")
    return f"{100 * killed / total:.1f}% ({killed} of {total} mutants killed)"


def survivors(results: list[tuple[str, str]]) -> list[str]:
    """Return the names of the mutants whose status is a test gap."""
    return [name for name, status in results if status in TARGET_STATUSES]


def render_body(
    results: list[tuple[str, str]], run_url: str, today: str, max_chars: int = MAX_BODY_CHARS
) -> str:
    """Render the issue body, listing as many survivors as fit in *max_chars*."""
    names = survivors(results)
    counts = Counter(status for _, status in results)
    head = [
        f"The weekly mutation run left {len(names)} mutant(s) alive.",
        "",
        f"- Mutation score: {score(results)}",
        f"- Run: {run_url}",
        f"- Seen: {today} (UTC)",
        "",
        "| Status | Mutants |",
        "| :--- | ---: |",
        *(f"| {status} | {count} |" for status, count in counts.most_common()),
        "",
        "**Surviving mutants** (`survived` and `no tests`):",
        "",
    ]
    footer = [
        "",
        "Triage them with the `mutation-triage` skill. Inspect one with "
        "`uv run mutmut show <name>`. The run's `mutation-results` artifact lists every mutant.",
        "This issue is updated by each weekly run and closed when no mutant survives.",
    ]
    budget = max_chars - _RESERVED_CHARS - len("\n".join(head))
    listed: list[str] = []
    used = 0
    for name in names:
        line = f"- `{name}`"
        if used + len(line) + 1 > budget:
            break
        listed.append(line)
        used += len(line) + 1
    hidden = len(names) - len(listed)
    if hidden:
        listed.append(f"- … and {hidden} more, listed in the run's mutation-results artifact.")
    return "\n".join([*head, *listed, *footer]) + "\n"


def decide(results: list[tuple[str, str]], issue: int | None) -> str:
    """Return ``skip``, ``create``, ``update``, ``close`` or ``none``."""
    if not results:
        return "skip"
    if survivors(results):
        return "update" if issue is not None else "create"
    return "close" if issue is not None else "none"


def find_open_issue(gh: Gh) -> int | None:
    """Return the number of the open ``automated`` issue titled exactly ``TITLE``."""
    out = gh(
        [
            "issue", "list", "--state", "open", "--label", "automated",
            "--limit", "100", "--json", "number,title",
        ],
        None,
    )  # fmt: skip
    for item in json.loads(out or "[]"):
        if item["title"] == TITLE:
            return int(item["number"])
    return None


def apply(results: list[tuple[str, str]], gh: Gh, run_url: str, owner: str, today: str) -> str:
    """Carry out ``decide``'s action through *gh* and return the action."""
    issue = find_open_issue(gh)
    action = decide(results, issue)
    if action == "create":
        gh(
            [
                "issue", "create", "--title", TITLE, "--label", "automated",
                "--label", "needs-triage", "--assignee", owner, "--body-file", "-",
            ],
            render_body(results, run_url, today),
        )  # fmt: skip
    elif action == "update" and issue is not None:
        gh(["issue", "edit", str(issue), "--body-file", "-"], render_body(results, run_url, today))
        gh(
            ["issue", "comment", str(issue), "--body",
             f"Updated {today} (UTC). Run: {run_url}"],
            None,
        )  # fmt: skip
    elif action == "close" and issue is not None:
        gh(
            ["issue", "comment", str(issue), "--body",
             f"No mutant survived the run of {today} (UTC). Run: {run_url}"],
            None,
        )  # fmt: skip
        gh(["issue", "close", str(issue)], None)
    return action


def main(argv: list[str] | None = None, gh: Gh | None = None, today: str | None = None) -> int:
    """Entry point; *gh* and *today* are injectable for tests."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="mutmut results --all true listing")
    parser.add_argument("--run-url", required=True, help="URL of the workflow run")
    parser.add_argument("--owner", required=True, help="login to assign a new issue to")
    args = parser.parse_args(argv)
    try:
        text = args.results.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"No results: could not read {args.results} ({type(exc).__name__}).")
        return 0
    stamp = today or datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")
    action = apply(parse_results(text), gh or _run_gh, args.run_url, args.owner, stamp)
    print(f"Mutation issue action: {action}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

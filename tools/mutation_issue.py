#!/usr/bin/env python3
"""Keep one GitHub issue listing the mutants that survive the weekly mutation run (#1352).

``.github/workflows/mutation.yml`` runs this after a successful mutmut run, with the
``mutmut results --all true`` listing. A survivor used to show only in the run's log, which
nobody reads. This opens one tracking issue, updates it on later runs, and closes it when no
mutant survives.

A survivor triaged as equivalent is recorded in ``.config/mutation-accepted.toml`` (#1398): one
``[[accepted]]`` entry holds the module, the function (the mutant's name without ``__mutmut_N``),
the ``-``/``+`` lines of its ``mutmut show`` diff and a reason. A survivor whose diff matches an
entry is accepted: it no longer keeps the issue open, and the issue counts it separately. An entry
that matches no survivor is stale and is reported. The diff, not the mutant's number, identifies a
mutant, because mutmut renumbers the mutants of a function whenever the code in it changes.

Usage:
    python tools/mutation_issue.py <results.txt> --run-url URL --owner OWNER
        [--diffs mutmut-diffs.txt] [--accepted .config/mutation-accepted.toml]

Needs ``gh`` on ``PATH`` with ``GH_TOKEN`` and ``GH_REPO`` set. An empty or missing results file
changes nothing and exits 0. A ``gh`` failure propagates, so the job fails. An invalid accepted
file exits 1 before any ``gh`` call.
"""

from __future__ import annotations

import argparse
import datetime
import json
import re
import subprocess  # nosec B404  # subprocess is required to run gh
import sys
import tomllib
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

TITLE = "🧬 Surviving mutants from the weekly mutation run"
# Both are test gaps for the mutation-triage skill. "timeout" counts as killed.
TARGET_STATUSES = ("survived", "no tests")
# The statuses that say a test ran against the mutant and gave a verdict.
JUDGED_STATUSES = ("killed", "survived", "timeout")
MAX_BODY_CHARS = 65536
# Room kept for the closing "and K more" line and the footer.
_RESERVED_CHARS = 400
# Most of the body the list of stale accepted entries may use.
_STALE_CHARS = 6000
DEFAULT_ACCEPTED = ".config/mutation-accepted.toml"
_MUTANT_SUFFIX = re.compile(r"__mutmut_\d+$")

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


@dataclass(frozen=True)
class Accepted:
    """One triaged equivalent mutant: where it is, what it changes and why it is harmless."""

    module: str
    function: str
    diff: tuple[str, ...]
    reason: str


class AcceptedFileError(ValueError):
    """The accepted-mutants file is unreadable or has an invalid entry."""


def changed_lines(lines: Iterable[str]) -> tuple[str, ...]:
    """Return the ``-``/``+`` lines of a diff, each as its prefix plus the stripped rest.

    The ``--- ``/``+++ `` file headers are skipped. A mutant sits inside a function body, so a
    removed or added code line is indented and never starts with those headers.
    """
    kept: list[str] = []
    for raw in lines:
        if raw.startswith(("--- ", "+++ ")) or not raw.startswith(("-", "+")):
            continue
        kept.append(raw[0] + raw[1:].strip())
    return tuple(kept)


def mutant_key(name: str) -> tuple[str, str]:
    """Return ``(module, function)`` of a mutant name, without the ``__mutmut_N`` number."""
    module, _, function = _MUTANT_SUFFIX.sub("", name).rpartition(".")
    return module, function


def parse_diffs(text: str) -> dict[str, tuple[str, ...]]:
    """Parse concatenated ``mutmut show`` output into the changed lines of each mutant.

    A record starts at a line beginning ``# `` and reads ``# name: status``; lines before the
    first record are ignored.
    """
    diffs: dict[str, tuple[str, ...]] = {}
    name: str | None = None
    body: list[str] = []
    for line in text.splitlines():
        if line.startswith("# "):
            if name is not None:
                diffs[name] = changed_lines(body)
            name, _, _ = line[2:].strip().rpartition(": ")
            body = []
        elif name is not None:
            body.append(line)
    if name is not None:
        diffs[name] = changed_lines(body)
    return diffs


def load_accepted(path: Path) -> list[Accepted]:
    """Load and validate the ``[[accepted]]`` entries of *path*; a missing file has none."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return []
    except OSError as exc:
        raise AcceptedFileError(f"{path}: could not be read ({type(exc).__name__})") from exc
    try:
        data = tomllib.loads(raw.decode("utf-8"))
    except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
        raise AcceptedFileError(f"{path}: not valid TOML ({exc})") from exc
    entries = data.get("accepted", [])
    if not isinstance(entries, list):
        raise AcceptedFileError(f"{path}: `accepted` must be an array of tables")
    loaded: list[Accepted] = []
    for index, entry in enumerate(entries, start=1):
        loaded.append(_validate_entry(path, index, entry))
    return loaded


def _validate_entry(path: Path, index: int, entry: object) -> Accepted:
    """Return the entry as ``Accepted``, or raise ``AcceptedFileError`` naming what is wrong."""
    if not isinstance(entry, dict):
        raise AcceptedFileError(f"{path}: entry {index} is not a table")
    where = f"{path}: entry {index}"
    module, function = entry.get("module"), entry.get("function")
    if isinstance(module, str) and isinstance(function, str) and module and function:
        where += f" ({module}.{function})"
    values: dict[str, str] = {}
    for field in ("module", "function", "diff", "reason"):
        value = entry.get(field)
        if not isinstance(value, str) or not value.strip():
            raise AcceptedFileError(f"{where}: `{field}` must be a non-empty string")
        values[field] = value
    diff = changed_lines(values["diff"].splitlines())
    if not diff:
        raise AcceptedFileError(f"{where}: `diff` has no changed (`-`/`+`) line")
    return Accepted(values["module"], values["function"], diff, values["reason"].strip())


def classify(
    results: list[tuple[str, str]],
    diffs: Mapping[str, tuple[str, ...]],
    accepted: Sequence[Accepted],
) -> tuple[list[str], list[str], list[Accepted], list[str]]:
    """Split the survivors; return ``(open, accepted, stale entries, undiffed)`` names.

    A survivor with no diff is never accepted: it stays open and is also listed as undiffed.
    """
    open_names: list[str] = []
    accepted_names: list[str] = []
    undiffed: list[str] = []
    used: set[int] = set()
    for name in survivors(results):
        diff = diffs.get(name)
        if diff is None:
            open_names.append(name)
            undiffed.append(name)
            continue
        module, function = mutant_key(name)
        hit = next(
            (
                i
                for i, entry in enumerate(accepted)
                if (entry.module, entry.function, entry.diff) == (module, function, diff)
            ),
            None,
        )
        if hit is None:
            open_names.append(name)
        else:
            used.add(hit)
            accepted_names.append(name)
    stale = [entry for i, entry in enumerate(accepted) if i not in used]
    return open_names, accepted_names, stale, undiffed


def score(results: list[tuple[str, str]], accepted: int = 0) -> str:
    """Return the mutation score as ci-cd-testing.md defines it: killed over all mutants.

    *accepted* survivors still count as not killed; they are named after the score.
    """
    total = len(results)
    if total == 0:
        return "none, as mutmut listed no mutants"
    killed = sum(1 for _, status in results if status == "killed")
    text = f"{100 * killed / total:.1f}% ({killed} of {total} mutants killed)"
    if accepted:
        text += f"; {accepted} more survived but are accepted as equivalent"
    return text


def survivors(results: list[tuple[str, str]]) -> list[str]:
    """Return the names of the mutants whose status is a test gap."""
    return [name for name, status in results if status in TARGET_STATUSES]


def _fit(lines: list[str], budget: int, overflow_text: str) -> list[str]:
    """Return the lines that fit in *budget* chars; a line of *overflow_text* counts the rest.

    *overflow_text* holds ``{hidden}``, which is replaced with the count of omitted lines.
    """
    listed: list[str] = []
    used = 0
    for line in lines:
        if used + len(line) + 1 > budget:
            break
        listed.append(line)
        used += len(line) + 1
    hidden = len(lines) - len(listed)
    if hidden:
        listed.append(overflow_text.format(hidden=hidden))
    return listed


def render_body(
    results: list[tuple[str, str]],
    run_url: str,
    today: str,
    max_chars: int = MAX_BODY_CHARS,
    *,
    accepted_names: Sequence[str] = (),
    stale: Sequence[Accepted] = (),
    undiffed_names: Sequence[str] = (),
    accepted_path: str = DEFAULT_ACCEPTED,
) -> str:
    """Render the issue body, listing as many survivors as fit in *max_chars*.

    The headline and the list hold the unaccepted survivors only; accepted ones are counted.
    """
    accepted_set = set(accepted_names)
    names = [name for name in survivors(results) if name not in accepted_set]
    counts = Counter(status for _, status in results)
    head = [
        f"The weekly mutation run left {len(names)} mutant(s) alive.",
        "",
        f"- Mutation score: {score(results, len(accepted_set))}",
        f"- Run: {run_url}",
        f"- Seen: {today} (UTC)",
    ]
    if accepted_set:
        head.append(f"- Accepted as equivalent: {len(accepted_set)} (see `{accepted_path}`)")
    if undiffed_names:
        head.append(
            f"- Not checked against `{accepted_path}`: {len(undiffed_names)} survivor(s) "
            "have no diff in the run's artifact, so none of them can be accepted."
        )
    head += [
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
        "This issue is updated by each weekly run and closed when no unaccepted mutant survives.",
    ]
    stale_lines: list[str] = []
    if stale:
        stale_lines = [
            "",
            f"**Stale entries in `{accepted_path}`** (no survivor matches them any more; "
            "remove or fix them):",
            "",
            *_fit(
                [f"- `{e.module}` `{e.function}`: {e.reason}" for e in stale],
                _STALE_CHARS,
                "- … and {hidden} more.",
            ),
        ]
    budget = max_chars - _RESERVED_CHARS - len("\n".join([*head, *stale_lines]))
    listed = _fit(
        [f"- `{name}`" for name in names],
        budget,
        "- … and {hidden} more, listed in the run's mutation-results artifact.",
    )
    return "\n".join([*head, *listed, *stale_lines, *footer]) + "\n"


def decide(
    results: list[tuple[str, str]],
    issue: int | None,
    accepted: frozenset[str] = frozenset(),
) -> str:
    """Return ``skip``, ``create``, ``update``, ``close`` or ``none``.

    Survivors named in *accepted* do not keep the issue open. A run in which no mutant
    was judged (all ``not checked``, say) proves nothing, so it never closes the issue
    (#1518).
    """
    if not results:
        return "skip"
    if any(name not in accepted for name in survivors(results)):
        return "update" if issue is not None else "create"
    if not any(status in JUDGED_STATUSES for _, status in results):
        return "skip"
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


def apply(
    results: list[tuple[str, str]],
    gh: Gh,
    run_url: str,
    owner: str,
    today: str,
    *,
    diffs: Mapping[str, tuple[str, ...]] | None = None,
    accepted: Sequence[Accepted] = (),
    accepted_path: str = DEFAULT_ACCEPTED,
) -> str:
    """Carry out ``decide``'s action through *gh* and return the action."""
    _, accepted_names, stale, undiffed = classify(results, diffs or {}, accepted)
    issue = find_open_issue(gh)
    action = decide(results, issue, frozenset(accepted_names))

    def body() -> str:
        return render_body(
            results,
            run_url,
            today,
            accepted_names=accepted_names,
            stale=stale,
            undiffed_names=undiffed,
            accepted_path=accepted_path,
        )

    if action == "create":
        gh(
            [
                "issue", "create", "--title", TITLE, "--label", "automated",
                "--label", "needs-triage", "--assignee", owner, "--body-file", "-",
            ],
            body(),
        )  # fmt: skip
    elif action == "update" and issue is not None:
        gh(["issue", "edit", str(issue), "--body-file", "-"], body())
        gh(
            ["issue", "comment", str(issue), "--body",
             f"Updated {today} (UTC). Run: {run_url}"],
            None,
        )  # fmt: skip
    elif action == "close" and issue is not None:
        message = f"No unaccepted mutant survived the run of {today} (UTC). Run: {run_url}"
        if accepted_names:
            message += f"\n\n{len(accepted_names)} survivor(s) are accepted as equivalent."
        if stale:
            message += f"\n\nStale entries in `{accepted_path}`, to remove or fix:\n" + "\n".join(
                f"- `{e.module}` `{e.function}`: {e.reason}" for e in stale
            )
        gh(["issue", "comment", str(issue), "--body", message], None)
        gh(["issue", "close", str(issue)], None)
    return action


def main(argv: list[str] | None = None, gh: Gh | None = None, today: str | None = None) -> int:
    """Entry point; *gh* and *today* are injectable for tests."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("results", type=Path, help="mutmut results --all true listing")
    parser.add_argument("--run-url", required=True, help="URL of the workflow run")
    parser.add_argument("--owner", required=True, help="login to assign a new issue to")
    parser.add_argument("--diffs", type=Path, help="concatenated `mutmut show` output")
    parser.add_argument(
        "--accepted",
        type=Path,
        default=Path(DEFAULT_ACCEPTED),
        help="TOML file of accepted equivalent mutants (default: %(default)s)",
    )
    args = parser.parse_args(argv)
    try:
        accepted = load_accepted(args.accepted)
    except AcceptedFileError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    try:
        text = args.results.read_text(encoding="utf-8")
    except OSError as exc:
        print(f"No results: could not read {args.results} ({type(exc).__name__}).")
        return 0
    diffs: dict[str, tuple[str, ...]] = {}
    if args.diffs is not None:
        try:
            diffs = parse_diffs(args.diffs.read_text(encoding="utf-8"))
        except OSError as exc:
            print(f"No diffs: could not read {args.diffs} ({type(exc).__name__}).")
    results = parse_results(text)
    if results:
        for entry in classify(results, diffs, accepted)[2]:
            print(
                f"::warning::Stale entry in {args.accepted}: {entry.module} {entry.function} "
                "matches no surviving mutant."
            )
    stamp = today or datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")
    action = apply(
        results,
        gh or _run_gh,
        args.run_url,
        args.owner,
        stamp,
        diffs=diffs,
        accepted=accepted,
        accepted_path=str(args.accepted),
    )
    print(f"Mutation issue action: {action}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

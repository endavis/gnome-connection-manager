---
title: "ADR-9032: doit code_test divides xdist workers among the user's live test runs"
description: doit code_test starts usable CPUs divided by (the user's live xdist runs + 1) workers, at least 1, unless PYTEST_XDIST_AUTO_NUM_WORKERS is set
date: 2026-11-30
audience:
  - contributors
tags:
  - adr
---

# ADR-9032: doit code_test divides xdist workers among the user's live test runs

## Status

Accepted

## Decision

1. **`doit code_test` divides the usable CPUs among the user's live xdist runs.** With no override, `-n` is `max(1, usable CPUs // (live runs + 1))`. "Live runs" are other pytest-xdist main processes owned by the same user, counted from live processes only: `/proc` on Linux, `ps -U <uid>` on macOS. Nothing is recorded, so nothing goes stale.
2. **What counts as a run.** A process whose argv is a Python interpreter running `pytest` (or `-m pytest`), or the `pytest` script, with an xdist flag (`-n N`, `-nN`, `-n=N`, `--numprocesses`) whose value is not `0`. `uv run` parents stay alive above the real pytest process, the shell doit spawns contains the same words, and execnet workers (`python -c "import sys;exec(eval(sys.stdin.readline()))"`) have no `pytest` token, so none of those match. This process is excluded by pid.
3. **`PYTEST_XDIST_AUTO_NUM_WORKERS` still wins.** A non-empty value switches the task to `-n auto`, as in #1343. On a machine with many sessions, a project sets it in the shell profile or `.envrc.local`.
4. **Windows, other platforms and any failure count 0.** That is the #1343 behavior: the usable CPU count, undivided. Listing errors, `ps` timeouts and a non-zero `ps` exit never fail the task.
5. **Known limits.** Two runs that start in the same second can both see zero others and both take all CPUs. `ps` joins argv with spaces, so on macOS a path holding spaces can be misread, giving at worst one wrong count.

## Rationale

Several agent sessions run `doit code_test` at once on one machine. #1343 sized each run from the usable CPUs, but each run still took all of them, so overlapping runs oversubscribed the machine. Dividing by the live runs gives each a fair share without any coordination.

Rejected alternatives:

- **A per-user lock.** It serializes runs, so a second session waits for the first; agent tool timeouts make that fail, and portable locking differs per OS.
- **A registry that splits a CPU budget.** Entries go stale when a run is killed, so each needs a liveness check, and `os.kill(pid, 0)` terminates the process on Windows.

## Consequences

- A lone run is unchanged; N overlapping runs each start about `CPUs / N` workers.
- The count is a snapshot at start, so a share is not rebalanced when other runs finish.
- The count runs whenever doit loads its tasks, not only for `doit code_test`: a `/proc` scan on Linux, one `ps` call on macOS.
- Tests that assert the full undivided count stub the counter to 0, the idle-runner case.

## Related Issues

- #1343
- #1344

## Related Documentation

- [doit tasks reference: test](../development/doit-tasks-reference.md#code_test)
- [ADR-9011](9011-use-pytest-for-testing.md)

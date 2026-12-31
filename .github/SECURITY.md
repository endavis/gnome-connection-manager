# Security Policy

## Supported Versions

Only the latest release of GCM gets security fixes. A fix comes in a new release, and older
releases get none, so update to the newest one. A release is a `vX.Y.Z` tag: see the
[tags page](https://github.com/endavis/gnome-connection-manager/tags) for the latest.

## Reporting a Vulnerability

**Please do not report security vulnerabilities through public GitHub issues.**

Instead, please report them privately.

### Private Security Advisory

1. Go to the [Security tab](https://github.com/endavis/gnome-connection-manager/security)
2. Click "Report a vulnerability"
3. Fill out the form with details

Include as much information as possible:
- Type of vulnerability
- Affected versions
- Steps to reproduce
- Potential impact
- Suggested fix (if any)

### If the button is missing

GitHub shows "Report a vulnerability" only while private vulnerability reporting is on for the
repository, and it needs a GitHub account, which is free. If you cannot use it,
[open an issue](https://github.com/endavis/gnome-connection-manager/issues/new/choose) that asks
for a private way to talk, and say nothing about the problem in it: no details, no affected
version, no steps.

### What to Expect

- **First reply:** We aim to answer within 7 days
- **Updates:** We tell you when there is news, such as how serious the problem is, or a fix
- **Resolution:** We aim to release a fix within 90 days for high-severity issues
- **Credit:** We will credit you in the security advisory (unless you prefer to remain anonymous)

## Security Update Process

A finding takes one of two tracks, depending on the code it is in.

### The package

This track covers what a release installs, `src/` and `data/`, and `install.sh`, which
installs it. The install line takes `install.sh` from `main`, so a fix to it needs no release.

1. **Assessment:** Verify and assess the reported vulnerability, keeping the command and its output
2. **Advisory:** File the finding as a private draft security advisory, and prepare the fix locally. Open the issue and push the branch only when the fix is ready.
3. **Fix in the open, worded neutrally:** The fix takes the normal Issue → Branch → PR → Merge flow, so CI, code scanning and the branch rules apply to it. The issue, PR and commit messages describe the change and never the bypass, reproduction commands or the advisory.
4. **Release:** Release a patched version soon after the merge
5. **Disclosure:** Publish the advisory once the release is out and users have had time to update

The fix diff is public between the push and the release. Accepting that is the price of running the same checks as any other change to `src/`.

**Private fork exception.** The repo admin may choose the advisory's temporary private fork instead, for example for a critical finding under embargo. GitHub runs no CI on pull requests in a temporary private fork, and does not enforce the target branch's protection rules when the advisory is merged, so such a fix skips the status checks, CodeQL results, signed commits and merge rules. Run the full `doit code_check` locally first. AI agents must ask the repo admin before creating a private fork.

### Development tooling

This track covers `tools/`, the AI agent hooks and the `doit` tasks. That code runs only on a developer's machine. The AI command hook is a guardrail, not a security boundary ([ADR-9019](../docs/decisions/9019-the-dangerous-command-hook-is-a-guardrail-not-a-security-boundary.md)).

1. **Report:** Reproduce the finding, keeping the command and its output, and file it as a private draft security advisory.
2. **Fix in the open, worded neutrally:** The fix takes the normal Issue → Branch → PR → Merge flow, so CI runs on it. The issue, PR and commit messages describe the change, such as "compare the example to HEAD by content". They never describe the bypass, include reproduction commands or name the advisory.
3. **Close:** After the merge, close the advisory without publishing it:
   `gh api -X PATCH repos/endavis/gnome-connection-manager/security-advisories/<ghsa_id> -f state=closed`.
   No CVE is requested.

The fix diff is public between push and merge. That is accepted for development tooling, whose exposure is an agent working in the repository, not users of a release. Temporary private forks would keep it private, but CI does not run in them and a fork PR can be merged only from the advisory page.

Much of this code comes from
[pyproject-template](https://github.com/endavis/pyproject-template). A finding in a file of the
template's goes there too, by
[its own security policy](https://github.com/endavis/pyproject-template/security/policy), and
the fix comes back with a sync.

## Vulnerability Disclosure Policy

- We follow coordinated disclosure
- Security advisories for the package are published after a fix is released
- Security advisories for development tooling are closed after the fix is merged, not published
- We request a 90-day embargo period for critical vulnerabilities
- Reporters are credited in published security advisories

## Using GCM Safely

1. **Keep GCM up to date.** Only the latest release gets security fixes. With **Check updates**
   on in Preferences, the default, GCM says when there is a newer one.
2. **Keep `.gcm.key` to yourself.** GCM encrypts a stored password with your login name and the
   key in that file, which is beside `gcm.conf`. Whoever has both files can read your passwords,
   so keep the key out of any repository, shared folder or backup that others can read.
3. **Use an SSH key where you can**, and store no password for the host: then there is none to lose.
4. **Import hosts only from people you trust.** A host can hold commands that run on your
   computer, as [the guide](../docs/HOSTS-AND-FOLDERS.md#commands-on-this-computer) says.
5. **Check a server's key the first time you connect.** GCM leaves ssh's question to you, and
   sends the stored password to whichever server you trust. See
   [A host's first connection](../docs/TERMINAL-USAGE.md#a-hosts-first-connection).
6. **Know what is written down.** A session log and a raw recording hold what a console showed.
   Both are off until you turn them on.

## Known Security Considerations

### Stored Passwords

The encryption protects a `gcm.conf` that gets out on its own, as in a backup without the key. It
does not protect the passwords from somebody who can read your files, or from a program that runs
as you: GCM needs the key to connect, so the key is there to read. More on it is in
[The key file](../docs/TERMINAL-USAGE.md#the-key-file).

### The Clipboard

**Let applications write to the clipboard (OSC 52)** is off by default. With it on, a program in a
console can put text on your clipboard, and so can one on the server you are connected to. No
program can read the clipboard this way, as GCM never answers that request.

### Dependencies

GCM runs with GTK, VTE, `expect`, `ssh` and the other
[packages it needs](../README.md#runtime-dependencies), which come from your distribution, and so
do the security updates for them.

The Python packages GCM is developed with are locked in `uv.lock`. CI looks for known
vulnerabilities in them on every pull request and once a day, with `uv run doit deps_audit`, and
GitHub's Dependabot alerts report new ones.

### Untrusted Branches

Review a branch you don't trust — a fork PR, a dependabot branch, any contributor branch you
haven't read — before running anything on it, `doit` included. Tools that read config from the
working tree (`pre-commit`, `doit`, `uv`) read whatever is checked out, so checking out the branch
is already enough to run its code if the tool fires automatically; see
endavis/pyproject-template#1033 for the case that prompted this.

The same goes for starting an AI agent in a checkout of the branch, because the agent loads that
checkout's instruction files, skills and hooks, and for approving a fork PR's CI run, which runs the
PR's code on GitHub's runners. Which PRs wait for that approval is a repository setting: see
[Fork pull request approval](../docs/development/github-repository-settings.md#fork-pull-request-approval).

Read the diff on GitHub or with `gh pr diff <number>`, which checks nothing out. Look first at
changes to:

- **Agent configuration:** `AGENTS.md`, `.claude/`, `.agents/`, `.codex/`, `.copilot/`, `.github/`
- **Code that runs:** `tools/`, `tests/`, `pyproject.toml`, `uv.lock`, `.pre-commit-config.yaml`

## Bug Bounty Program

We currently do not have a bug bounty program.

## Questions?

If you have questions about this security policy, please
[open an issue](https://github.com/endavis/gnome-connection-manager/issues/new/choose).

---

Last updated: 2026-12-31

"""GitHub rules: blocked workflow commands, releases, workflow runs and governance labels."""

import re

from .commands import _args_until_operator, _command_args, _git_subcommand_index
from .env_files import ALLOW_AI_READY_TO_MERGE_VAR, _env_truthy

# Blocked workflow commands - use doit wrappers or require user approval
BLOCKED_WORKFLOW_COMMANDS = {
    ("gh", "issue", "create"): "Use 'doit issue_create --type=<type>' instead of 'gh issue create'",
    ("gh", "pr", "create"): "Use 'doit pr_create' instead of 'gh pr create'",
    ("gh", "pr", "merge"): "Use 'doit pr_merge' instead of 'gh pr merge'",
    ("uv", "add"): (
        "Adding dependencies requires user approval. "
        "Suggest the package and let the user run 'uv add <package>' manually."
    ),
    ("doit", "release_create"): (
        "Releases must be run manually by the user, not by AI agents. "
        "AI can help prepare (check commit messages, verify CI) but not execute releases."
    ),
    ("doit", "release_tag"): "Releases must be run manually by the user, not by AI agents.",
}

# Governance labels that require human approval - AI should never add these
GOVERNANCE_LABELS = {
    "ready-to-merge": (
        "The 'ready-to-merge' label is a governance control requiring human approval. "
        "Add this label manually via 'gh pr edit --add-label ready-to-merge' or the GitHub web UI, "
        "or set ALLOW_AI_READY_TO_MERGE=1 in the shell before launching the AI CLI."
    ),
}


# Releasing is for a person. The commands below publish a package or start a release workflow.
_RELEASE_ADVICE = (
    "Releasing is for a person, not an AI agent. Ask the user to run 'doit release_create'."
)

# Release and TestPyPI workflows, by file name and by workflow name (the `name:` key).
_RELEASE_WORKFLOWS = frozenset(
    {
        "release.yml",
        "testpypi.yml",
        "release",
        "publish to testpypi",
        # GCM's own (#714): release-packages.yml, named Release packages, creates a GitHub Release.
        "release-packages.yml",
        "release packages",
    }
)

# `gh workflow run` options that take a separate value.
_GH_WORKFLOW_RUN_VALUE_OPTS = frozenset(
    {"-r", "--ref", "-f", "--raw-field", "-F", "--field", "-R", "--repo", "--json"}
)

# `uv publish` and `cz bump` forms that publish or change nothing.
_RELEASE_READ_ONLY_FLAGS = frozenset({"--dry-run", "--help", "-h", "--get-next"})

_VERSION_TAG = re.compile(r"v\d")


def _pushes_version_tag(args: list[str]) -> bool:
    """Return True when the arguments of a ``git push`` publish a version tag or all tags."""
    for arg in args:
        if arg in ("--tags", "--mirror", "--follow-tags") or arg.startswith("--follow-tags="):
            return True
    for arg in args:
        if arg.startswith("-"):
            continue
        destination = arg.removeprefix("+").split(":")[-1].removeprefix("refs/tags/")
        if _VERSION_TAG.match(destination):
            return True
    return False


def check_release_commands(tokens: list[str]) -> tuple[bool, str]:
    """
    Check if command publishes a package or starts a release.

    Covers a push of a version tag or of all tags, ``gh release create``,
    ``gh workflow run`` of the release and TestPyPI workflows, ``cz bump``,
    ``uv publish``, ``twine upload``, ``doit package_publish`` and
    ``doit release_bump``. The forms that only report or preview stay allowed.
    Scans all positions to catch commands chained with && or ;.
    """
    lower = [t.lower() for t in tokens]
    for i, word in enumerate(lower):
        rest = lower[i + 1 :]
        args = _args_until_operator(lower, i + 1)
        blocked = False
        if word == "git":
            sub = _git_subcommand_index(tokens, i)
            if sub is not None and lower[sub] == "push":
                blocked = _pushes_version_tag(_args_until_operator(tokens, sub + 1))
        elif word == "gh" and rest[:2] in (["release", "create"], ["release", "new"]):
            blocked = True
        elif word == "gh" and rest[:2] == ["workflow", "run"]:
            positional = None
            skip = False
            for arg in args[2:]:
                if skip:
                    skip = False
                elif arg in _GH_WORKFLOW_RUN_VALUE_OPTS:
                    skip = True
                elif not arg.startswith("-"):
                    positional = arg
                    break
            if positional is not None:
                blocked = positional.rsplit("/", 1)[-1] in _RELEASE_WORKFLOWS
        elif (word in ("cz", "commitizen") and rest[:1] == ["bump"]) or (
            word == "uv" and rest[:1] == ["publish"]
        ):
            blocked = not _RELEASE_READ_ONLY_FLAGS.intersection(args)
        elif (word == "twine" and rest[:1] == ["upload"]) or (
            word == "doit" and rest[:1] in (["package_publish"], ["release_bump"])
        ):
            blocked = True
        if blocked:
            return True, _RELEASE_ADVICE
    return False, ""


def check_blocked_workflow_commands(tokens: list[str]) -> tuple[bool, str]:
    """
    Check if command uses blocked workflow commands.

    These commands should use doit wrappers instead of direct gh commands.
    Scans all positions to catch commands chained with && or ;.
    """
    tokens_lower = [t.lower() for t in tokens]

    for cmd_tuple, reason in BLOCKED_WORKFLOW_COMMANDS.items():
        cmd_len = len(cmd_tuple)
        for i in range(len(tokens_lower) - cmd_len + 1):
            if tuple(tokens_lower[i : i + cmd_len]) == cmd_tuple:
                return True, reason
    return False, ""


# `gh api` flags that take a value, as the long name or the short letter.
_GH_API_LONG_VALUE_FLAGS = frozenset(
    {
        "--method",
        "--field",
        "--raw-field",
        "--header",
        "--input",
        "--jq",
        "--template",
        "--hostname",
        "--cache",
        "--preview",
    }
)
_GH_API_SHORT_VALUE_FLAGS = frozenset("XfFHqtp")

# `gh api` flags that add a request body field.
_GH_API_LONG_FIELD_FLAGS = frozenset({"--field", "--raw-field"})
_GH_API_SHORT_FIELD_FLAGS = frozenset("fF")

# The REST endpoint that adds labels to an issue or pull request.
_LABELS_ENDPOINT = re.compile(r"(?:^|/)issues/[^/?]+/labels/?(?:\?.*)?$")


def _split_label_value(value: str) -> set[str]:
    """Split a comma-separated label value the way ``gh`` reads it."""
    labels = (item.strip().strip("[]\"' ").lower() for item in value.split(","))
    return {label for label in labels if label}


def _flag_values(
    args: list[str], long_names: frozenset[str], short_names: frozenset[str]
) -> list[str]:
    """Return every value given to the named flags in *args*.

    Reads ``--name V``, ``--name=V``, ``-x V``, ``-xV`` and ``-x=V``, and
    accumulates a repeated flag.
    """
    values: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        if arg.startswith("--"):
            name, equals, value = arg.partition("=")
            if name in long_names:
                if equals:
                    values.append(value)
                elif index < len(args):
                    values.append(args[index])
                    index += 1
        elif len(arg) > 1 and arg[0] == "-" and arg[1] in short_names:
            if len(arg) > 2:
                values.append(arg[2:].removeprefix("="))
            elif index < len(args):
                values.append(args[index])
                index += 1
    return values


def _gh_api_labels(args: list[str]) -> set[str]:
    """Return the labels a ``gh api`` call writes to an issue's labels endpoint.

    Only a POST or PUT counts. With no method, ``gh api`` sends a POST when a
    field is given and a GET otherwise.
    """
    method = ""
    fields: list[str] = []
    endpoints: list[str] = []
    index = 0
    while index < len(args):
        arg = args[index]
        index += 1
        value: str | None = None
        is_method = is_field = False
        if arg.startswith("--"):
            name, equals, inline = arg.partition("=")
            if name not in _GH_API_LONG_VALUE_FLAGS:
                continue
            is_method = name == "--method"
            is_field = name in _GH_API_LONG_FIELD_FLAGS
            if equals:
                value = inline
        elif len(arg) > 1 and arg[0] == "-":
            if arg[1] not in _GH_API_SHORT_VALUE_FLAGS:
                continue
            is_method = arg[1] == "X"
            is_field = arg[1] in _GH_API_SHORT_FIELD_FLAGS
            if len(arg) > 2:
                value = arg[2:].removeprefix("=")
        else:
            endpoints.append(arg)
            continue
        if value is None:
            if index >= len(args):
                break
            value = args[index]
            index += 1
        if is_method:
            method = value.upper()
        elif is_field:
            fields.append(value)

    if not any(_LABELS_ENDPOINT.search(endpoint) for endpoint in endpoints):
        return set()
    if method not in {"POST", "PUT"} and not (method == "" and fields):
        return set()
    labels: set[str] = set()
    for field in fields:
        key, _, value = field.partition("=")
        if key.strip().lower().startswith("labels"):
            labels |= _split_label_value(value)
    return labels


def _labels_added(tokens: list[str]) -> set[str]:
    """Return the labels (lowercase) that the ``gh`` commands in *tokens* add.

    The one reader of label arguments. It covers ``gh pr edit`` and
    ``gh issue edit`` (``--add-label``), ``gh pr create`` and
    ``gh issue create`` (``--label``, ``-l``) and ``gh api`` writes to an
    issue's ``labels`` endpoint. A label filter such as ``gh pr list --label``
    and ``--remove-label`` add nothing.
    """
    labels: set[str] = set()
    for index, token in enumerate(tokens):
        if token.lower() != "gh":
            continue
        args = _command_args(tokens, index + 1)
        # Options such as `-R owner/repo` can stand before the command group.
        position = next(
            (i for i, arg in enumerate(args) if arg.lower() in {"api", "pr", "issue"}), None
        )
        if position is None:
            continue
        rest = args[position + 1 :]
        if args[position].lower() == "api":
            labels |= _gh_api_labels(rest)
        else:
            verbs = {arg.lower() for arg in rest}
            if "edit" in verbs:
                values = _flag_values(rest, frozenset({"--add-label"}), frozenset())
            elif "create" in verbs:
                values = _flag_values(rest, frozenset({"--label"}), frozenset("l"))
            else:
                continue
            for value in values:
                labels |= _split_label_value(value)
    return labels


def check_governance_labels(tokens: list[str]) -> tuple[bool, str]:
    """
    Check if command attempts to add a governance label.

    Governance labels (like 'ready-to-merge') require human approval and
    should never be added by AI agents unless ALLOW_AI_READY_TO_MERGE is set.
    """
    added = _labels_added(tokens)

    for label, reason in GOVERNANCE_LABELS.items():
        if label.lower() in added:
            # Allow bypass when the human has explicitly set the env var
            if label == "ready-to-merge" and _env_truthy(ALLOW_AI_READY_TO_MERGE_VAR):
                return False, ""
            return True, reason

    return False, ""

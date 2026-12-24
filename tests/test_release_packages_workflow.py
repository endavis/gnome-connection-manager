"""What `.github/workflows/release-packages.yml` must keep doing, whatever it is edited to (#563).

The workflow builds a release's two packages, installs GCM in clean containers, and only then
makes the tag's GitHub Release. Most of what can go wrong in it goes wrong silently: a Release is
made that should not be, a distribution is no longer tried, or a step reports a success it did
not have. A test that only repeated the file's text would pass for each of those, so each of
these holds a rule, and its docstring says what the rule is for.

They read the parsed YAML and run nothing. PyYAML reads the key `on` as `True`, as
`tests/test_ci_workflow.py` says. What the workflow's scripts do is that of
`tests/test_release_check.py`, and of `tests/test_install_test.py` and
`tests/test_start_installed.py` for the two shell scripts. The trigger on a pushed tag,
`--verify-tag` and the checkout of `refs/tags/` were not run on GitHub before the merge (the
plan of #563 says so), so nothing here shows that they work: these show only that the file still
asks for them.
"""

from __future__ import annotations

import re
import shlex
from pathlib import Path
from typing import Any

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
WORKFLOW = REPO / ".github" / "workflows" / "release-packages.yml"
CI = REPO / ".github" / "workflows" / "ci.yml"

# The seven install tests the owner decided on, 2026-11-09, as the issue lists them (#563):
# the .deb on the two Ubuntu LTS releases whose Python GCM can use, the .rpm on the newest two
# Fedoras, the install line on both Ubuntus, and on the older Ubuntu, whose Python 3.10 is
# below GCM's floor, the line's refusal. `docs/design/packaging.md` says when each moves, and
# the README has them too.
OWNERS_LIST = [
    ("ubuntu:24.04", "deb"),
    ("ubuntu:26.04", "deb"),
    ("fedora:44", "rpm"),
    ("fedora:45", "rpm"),
    ("ubuntu:24.04", "line"),
    ("ubuntu:26.04", "line"),
    ("ubuntu:22.04", "refused"),
]

# The steps of the `build` job that are those of `ci.yml`'s `package` job, by name.
BUILD_STEPS = [
    "Install fpm and the tools it builds with",
    "Build the .deb and the .rpm",
    "Check what the packages declare and hold",
]

# The actions the workflow may use. None of them makes a tag or a release.
ACTIONS = {"actions/checkout", "actions/upload-artifact", "actions/download-artifact"}


def load(path: Path) -> dict[Any, Any]:
    """A workflow, parsed as `tests/test_ci_workflow.py` loads `ci.yml`. The encoding is named,
    as the default is not UTF-8 everywhere."""
    data: dict[Any, Any] = yaml.safe_load(path.read_text(encoding="utf-8"))
    return data


def triggers() -> dict[str, Any]:
    """The workflow's `on`, which PyYAML reads as the key `True`."""
    workflow = load(WORKFLOW)
    found: dict[str, Any] = workflow.get("on") or workflow[True]
    return found


def jobs() -> dict[str, dict[str, Any]]:
    found: dict[str, dict[str, Any]] = load(WORKFLOW)["jobs"]
    return found


def steps(job: str) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = jobs()[job]["steps"]
    return found


def scripts() -> list[tuple[str, str]]:
    """Each script of the workflow, as the job it is in and its text."""
    return [
        (job, step["run"])
        for job, body in jobs().items()
        for step in body["steps"]
        if "run" in step
    ]


def needs(job: str) -> set[str]:
    wanted = jobs()[job].get("needs", [])
    return {wanted} if isinstance(wanted, str) else set(wanted)


def run_of(workflow: dict[Any, Any], job: str, name: str) -> str:
    """The script of the step `name` in `job` of `workflow`, without its trailing newline."""
    named = [step for step in workflow["jobs"][job]["steps"] if step.get("name") == name]
    assert len(named) == 1, f"{job} has {len(named)} steps named {name!r}"
    return str(named[0]["run"]).strip()


def tag_filter(pattern: str) -> re.Pattern[str]:
    """A tag filter of GitHub Actions as a regular expression, read as GitHub's documentation
    gives the syntax: `[0-9]` is one character of a range, a `+` after it repeats it, `*` is any
    run of characters but `/`, `**` any run at all, and every other character is itself. The
    whole name must match. `?`, `!` and a `+` after anything but a range are not read, and fail
    here: extend this where the pattern needs one."""
    assert not re.search(r"[?!\\]|(?<!\])\+", pattern), f"{pattern!r}: read it in tag_filter"
    regex = ""
    for part in re.findall(r"\[[^\]]+\]\+?|\*\*|\*|[^\[\]]", pattern):
        regex += {"**": ".*", "*": "[^/]*"}.get(part, part if part[0] == "[" else re.escape(part))
    return re.compile(regex)


# -- when it runs ---------------------------------------------------------------------------


def test_it_runs_for_a_release_tag_or_by_hand_and_for_nothing_else() -> None:
    """Only a pushed tag and a person start it, and the person names the tag. A
    `pull_request` would build both packages and start seven containers for every PR, which the
    owner decided against: install tests are for a release's tag, and CI's `package` job stays
    as it is (#563). A push to a branch, or a `schedule`, would run it with the branch's name
    for the tag, and fail at the first checkout: a failed run for every push."""
    on = triggers()

    assert set(on) == {"push", "workflow_dispatch"}
    assert set(on["push"]) == {"tags"}
    tag = on["workflow_dispatch"]["inputs"]["tag"]
    assert tag["required"] is True
    assert tag["type"] == "string"


@pytest.mark.parametrize("tag", ["v2.3.0", "v10.20.30", "v0.0.1"])
def test_a_release_tag_starts_it(tag: str) -> None:
    """A filter that is too strict, or has a typo in it, starts nothing: the tag is pushed, no
    run begins, no job fails, and the release is a tag with no packages and no Release, which
    is how every release before #563 was."""
    patterns = [tag_filter(pattern) for pattern in triggers()["push"]["tags"]]

    assert any(pattern.fullmatch(tag) for pattern in patterns)


@pytest.mark.parametrize(
    "tag",
    [
        "v2.3",
        "2.3.0",
        "V2.3.0",
        "v2.3.0-rc1",
        "v2.3.0+local",
        "v2.3.0.1",
        "v2.3.x",
        "vX.Y.Z",
        "vtest",
        "v2",
        "release/v2.3.0",
        "latest",
    ],
)
def test_no_other_tag_starts_it(tag: str) -> None:
    """A pattern as wide as `v*` would start the workflow for a tag that is no release,
    `v2.3.0-rc1` or a mistyped `vtest`, as soon as somebody pushed it. The first job refuses
    such a tag too (`tests/test_release_check.py`), but only after it has taken a runner,
    and every odd tag pushed leaves a failed run to read."""
    patterns = [tag_filter(pattern) for pattern in triggers()["push"]["tags"]]

    assert not any(pattern.fullmatch(tag) for pattern in patterns)


# -- what it installs on -----------------------------------------------------------------------


def test_it_installs_in_the_owners_seven_containers_and_in_no_other() -> None:
    """The matrix is the issue's list, written out above. A row dropped by an edit that nobody
    decided stops trying a distribution GCM is meant for, and nothing then says so: the Release
    is made, and the first to find that the `.rpm` does not start on a Fedora is a user. Where
    the list moves, with a new Fedora or a new Ubuntu LTS, it is changed here as well, which
    is the second place `docs/design/packaging.md` names. The matrix has no key but `include`,
    as another would multiply the rows."""
    matrix = jobs()["install"]["strategy"]["matrix"]

    assert set(matrix) == {"include"}
    assert sorted((row["image"], row["kind"]) for row in matrix["include"]) == sorted(OWNERS_LIST)


def test_no_container_is_a_moving_tag() -> None:
    """Each image is a distribution and the release's own number, as the owner decided: with
    `latest` a release's test could not be run again, and a new distribution would come into it
    unasked, on the day its image is published, and fail a tag that changed nothing."""
    images = {row["image"] for row in jobs()["install"]["strategy"]["matrix"]["include"]}

    assert images
    for image in images:
        assert re.fullmatch(r"(?:ubuntu|fedora):\d+\.?\d*", image), image


# -- what a Release needs ----------------------------------------------------------------------


def test_a_release_needs_the_packages_built_and_every_install_to_have_passed() -> None:
    """`needs` lists both jobs before it, and nothing makes it run when one of them did not
    pass: no `if` that calls `always()`, `failure()` or `cancelled()`, and no
    `continue-on-error` on a job it needs, which lets a run pass when that job fails.
    Otherwise a Release is made with the `.rpm` that does not start on Fedora, or for a tag
    that disagreed with its files: the criteria of #563 are that none is made then. `install`
    needs `build` for the packages it downloads."""
    release = jobs()["release"]

    assert needs("release") == {"build", "install"}
    assert needs("install") == {"build"}
    assert not re.search(r"\b(?:always|failure|cancelled)\(\)", str(release.get("if", "")))
    for name in ("build", "install", "release"):
        assert jobs()[name].get("continue-on-error", False) is False, name


# -- who may write -----------------------------------------------------------------------------


def written(permissions: object) -> list[str]:
    """The scopes a `permissions` block lets write: `write-all`, or each scope set to write."""
    if permissions == "write-all":
        return ["all"]
    if isinstance(permissions, dict):
        return sorted(scope for scope, level in permissions.items() if level == "write")
    return []


def test_only_the_release_job_may_write_to_the_repository() -> None:
    """The workflow can read, and `release` alone can write, and only `contents`, which a
    Release needs. The other jobs run what the tag holds, its `Makefile`, its `pip install .`
    and its `install.sh`, and a tag is whatever a person pushed: with a token that writes, that
    code could push, move tags and change Releases. `release` has no checkout either, so
    nothing of the tag's runs beside the one write permission: it takes the packages built
    by the jobs that cannot write."""
    assert load(WORKFLOW)["permissions"] == {"contents": "read"}
    for name, job in jobs().items():
        if name != "release":
            assert written(job.get("permissions")) == [], name
    assert jobs()["release"]["permissions"] == {"contents": "write"}
    assert not [
        s for s in steps("release") if str(s.get("uses", "")).startswith("actions/checkout")
    ]


# -- no failure is passed over -------------------------------------------------------------------


def test_no_step_goes_on_after_an_error() -> None:
    """A failed step stops its job. Each way to go on is a failure that shows as a pass: a
    step with `continue-on-error`, a script that ends in `|| true` or `exit 0` or turns `-e`
    off with `set +e`, and a `shell:` that is a template, as `bash {0}`, which GitHub runs with
    the flags it names and no more, so with no `-e`. A test of the install that cannot fail is
    worse than none: the Release it lets through says it was tried."""
    for name, body in jobs().items():
        for step in body["steps"]:
            label = f"{name}: {step.get('name', step.get('uses'))}"
            assert step.get("continue-on-error", False) is False, label
            assert step.get("shell", "bash") == "bash", label
    for name, script in scripts():
        for swallow in (
            r"\|\|\s*(?:true|:|exit\s+0)(?![\w-])",
            r"\bset\s+\+\w*e",
            r"(?m)^\s*exit\s+0\b",
        ):
            assert not re.search(swallow, script), f"{name}: {swallow} in\n{script}"


def test_the_step_that_runs_a_container_ends_with_the_containers_exit_status() -> None:
    """The result of an install test is the exit status of its `docker run`, which is the
    script's inside the container. It stays the step's own while that command is the last, is
    not detached, and has nothing piped to it or after it: `-d` returns at once, with the
    container still to run, and `docker run ... | tee log` ends with `tee`'s status where
    `pipefail` is off."""
    (script,) = [text for name, text in scripts() if name == "install" and "docker run" in text]
    last = re.sub(r"\\\n\s*", " ", script).strip().splitlines()[-1]

    assert last.startswith("docker run ")
    assert not re.search(r"\s(?:-d|--detach)(?:\s|=|$)", last)
    assert not re.search(r"[|;&]", last)


# -- no expression in a script -------------------------------------------------------------------


def test_no_expression_stands_inside_a_script() -> None:
    """GitHub replaces a `${{ }}` with its value before the shell reads the script, so a value
    that holds a quote, a `$(...)` or a backtick runs as code. The `tag` input of a run by hand
    is free text, and git accepts `v1$(id)` as a tag's name (measured with `git
    check-ref-format`): in `release`'s script it would run with the token that writes. The
    values reach the scripts through `env`, as the shell's own variables, which are never
    code. Held for every `run`, and for the `script` an action is given."""
    for name, script in scripts():
        assert "${{" not in script, f"{name}:\n{script}"
    for name, body in jobs().items():
        for step in body["steps"]:
            assert "${{" not in str(step.get("with", {}).get("script", "")), name


# -- nothing makes a tag -------------------------------------------------------------------------


def test_nothing_in_it_makes_a_tag() -> None:
    """A tag is made by a person with `doit release_tag`, which checks `main` and the release's
    pull request, and the workflow only follows it. Without `--verify-tag`, `gh` makes a tag
    that is not there, as the workflow's own comment says: a tag deleted to be made again
    while the workflow ran would come back, with a Release on it, and no `release_tag` behind
    it. So the only `git` or `gh` command is the one that makes the Release, with the flag,
    and the only actions are those that fetch and store files."""
    commands = []
    for _, script in scripts():
        commands += re.findall(r"(?<![\w./-])(git|gh)\s+(\w+)(?:\s+(\w+))?", script)
    used = {
        str(step["uses"]).split("@")[0]
        for body in jobs().values()
        for step in body["steps"]
        if "uses" in step
    }
    create = [text for name, text in scripts() if name == "release" and "gh release create" in text]

    assert commands == [("gh", "release", "create")]
    assert used <= ACTIONS
    assert len(create) == 1
    assert "--verify-tag" in shlex.split(create[0])


# -- what it builds and installs ------------------------------------------------------------------


def test_the_packages_are_built_from_the_tag_and_the_scripts_from_the_workflows_commit() -> None:
    """A Release is of the tag, whatever branch a run by hand started from: the tag's tree is
    checked out by `refs/tags/<tag>`, which no branch of the same name can take the place of,
    and where it were the commit the run started from, the Release would have a branch's
    packages under a tag's name. The scripts that run are the workflow's own, in `workflow/`,
    as an older tag may lack them: v2.3.0's tree has none of `tools/release_check.py`,
    `tools/install_test.sh` and `tools/start_installed.sh` (measured with `git ls-tree`)."""
    for name in ("build", "install"):
        checked_out = {
            step["with"]["path"]: step["with"].get("ref")
            for step in steps(name)
            if str(step.get("uses", "")).startswith("actions/checkout")
        }
        assert checked_out == {"workflow": None, "source": "refs/tags/${{ env.TAG }}"}, name
    for name, script in scripts():
        assert "source/tools/" not in script, name
    assert "workflow/tools/release_check.py" in run_of(
        load(WORKFLOW), "build", "Check the tag against the version files, and take its notes"
    )
    assert "workflow/tools/install_test.sh" in run_of(
        load(WORKFLOW), "install", "Install GCM in a clean container, and start it"
    )


def test_the_build_is_the_one_ci_checks_on_every_pull_request() -> None:
    """The three steps that build and read the packages are those of `ci.yml`'s `package` job,
    word for word, fpm's version included. A release built any other way, with another fpm or
    a check of one package, would publish packages that no pull request has seen, and CI's
    green `package` job would say nothing of them."""
    for name in BUILD_STEPS:
        assert run_of(load(WORKFLOW), "build", name) == run_of(load(CI), "package", name)


def test_the_release_has_the_notes_and_both_packages_attached() -> None:
    """The Release's page is the version's section of the changelog, and holds the `.deb` and
    the `.rpm`: a command that left one of the two out, or the notes, would still succeed, and
    a user who looks for the package, or what changed, finds a page without it. The notes are
    the file the check wrote."""
    (create,) = [
        text for name, text in scripts() if name == "release" and "gh release create" in text
    ]
    words = shlex.split(re.sub(r"\\\n", " ", create))
    arguments = words[words.index("create") + 1 :]
    check = run_of(
        load(WORKFLOW), "build", "Check the tag against the version files, and take its notes"
    )
    notes = shlex.split(check)[-1]

    assert arguments[arguments.index("--notes-file") + 1] == notes
    assert [a for a in arguments if a.endswith(".deb")] == ["release/*.deb"]
    assert [a for a in arguments if a.endswith(".rpm")] == ["release/*.rpm"]

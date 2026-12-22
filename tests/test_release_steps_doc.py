"""The docs list the checks `doit release_create` makes before it pulls, in order (#921).

Three docs carry the list. #918 moved the `--increment` check and updated one of them. The other two
left `--increment` out and put the clean-tree check first, although the task checks the tree only
after it has validated both flag values.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from skill_doc import section

ROOT = Path(__file__).resolve().parents[1]

# The section of each doc that holds its `doit release_create` step list.
_SECTIONS = {
    ".github/CONTRIBUTING.md": "## Release Process",
    "docs/development/doit-tasks-reference.md": "### `release_create`",
    "docs/development/release-and-automation.md": "### Step 1: Create the release PR",
}

# What create_release_pr checks before it pulls, in its order (tools/doit/release.py).
_BEFORE_THE_PULL = (
    r"`main`",
    r"`--prerelease`",
    r"`--increment`",
    r"uncommitted|working tree",
    r"(?i)\bpulls?\b",
)

_LIST = re.compile(r"(?:^\d+\. .*\n)+", re.MULTILINE)


def _steps(doc: str) -> str:
    """The numbered list in the doc's section that names `--prerelease`."""
    text = section((ROOT / doc).read_text(encoding="utf-8"), _SECTIONS[doc]) + "\n"
    lists = [steps for steps in _LIST.findall(text) if "`--prerelease`" in steps]
    assert lists, f"no doit release_create step list in {doc}"
    return str(lists[0])


@pytest.mark.parametrize("doc", sorted(_SECTIONS))
def test_the_list_names_the_checks_before_the_pull_in_code_order(doc: str) -> None:
    steps = _steps(doc)
    positions = {}
    for check in _BEFORE_THE_PULL:
        match = re.search(check, steps)
        if match:
            positions[check] = match.start()

    missing = [check for check in _BEFORE_THE_PULL if check not in positions]
    assert not missing, f"The doit release_create steps in {doc} do not mention {missing}:\n{steps}"

    order = sorted(_BEFORE_THE_PULL, key=positions.__getitem__)
    assert order == list(_BEFORE_THE_PULL), (
        f"The doit release_create steps in {doc} name these checks in the order {order}, "
        f"but the task makes them in the order {list(_BEFORE_THE_PULL)}:\n{steps}"
    )

"""An oracle for the merge: two GCMs that change different things leave both sets of changes (#612).

`tests/test_merge.py` names each case by hand. This one draws many of them, from a seed, and
holds the file to what a model of the two sets of changes says, a model so simple that it has
no rule of the merge in it:

- the first GCM edits a host's description and password, the second its user: no field is
  changed by both, so nothing can conflict and every edit must be in the file;
- a host that one GCM deletes is gone, unless the other edited it since (an edit wins);
- every host either adds is there.

Whichever GCM saves first, the file then holds exactly that; a GCM that starts from it reads
the same hosts; and both saving once more with nothing changed leaves it as it is. The
scenarios are the real harness of `tests/test_merge.py`: the load's own readers and the very
`merge.prepare` the application calls, over a file held as bytes.

The second oracle is a GCM that merges beside an older one, which writes its whole list (#612).
The model is as simple: where the new GCM saves last, everything it holds is in the file as it
holds it, bar a field only the older GCM changed, which has the older GCM's value; everything the
older GCM added is there; a host the new GCM deleted is gone unless the older GCM edited it; a host
the older GCM deleted is back, as it is where the new GCM writes its whole list.
"""

from __future__ import annotations

import random

import pytest

# `quick_keys` is a fixture, which pytest finds by name: the harness's keys at one round of PBKDF2.
from tests.test_merge import (  # noqa: F401  # quick_keys is a fixture used by name
    Disk,
    Gcm,
    OldGcm,
    host_names,
    pair,
    quick_keys,
    seeded,
    settle,
    snapshot,
)

SEEDED = ("alpha", "beta", "gamma", "delta")
FOLDERS = ("F-web", "F-db")  # an add goes in either of the seeded folders
WORDS = ("one", "two", "three", "four", "five")

# keep, edit or delete: what one GCM does to a seeded host.
Action = tuple[str, str]


def draw(rng: random.Random) -> tuple[dict[str, Action], list[str]]:
    """What one GCM does to each seeded host, and the folders of the hosts it adds."""
    actions: dict[str, Action] = {}
    for name in SEEDED:
        kind = rng.choice(("keep", "edit", "edit", "delete"))
        actions[name] = (kind, rng.choice(WORDS))
    return actions, [rng.choice(FOLDERS) for _ in range(rng.randint(0, 3))]


def apply(gcm: Gcm, owner: str, actions: dict[str, Action], adds: list[str]) -> None:
    for name, (kind, word) in actions.items():
        if kind == "edit" and owner == "a":
            host = gcm.host(name)
            host.description = word
            host.password = f"pw-{word}"
        elif kind == "edit":
            gcm.host(name).user = word
        elif kind == "delete":
            gcm.delete_host(name)
    for number, folder in enumerate(adds):
        gcm.add_host(f"{owner}-new-{number}", folder=folder, password=f"pw-{owner}-{number}")


def expected(
    seed: dict[str, dict[str, str]],
    a: dict[str, Action],
    b: dict[str, Action],
    adds: tuple[list[str], list[str]],
) -> dict[str, dict[str, str]]:
    """The hosts the file must hold, by name, from the seeded file and the two sets of changes."""
    hosts: dict[str, dict[str, str]] = {}
    for name in SEEDED:
        (kind_a, word_a), (kind_b, word_b) = a[name], b[name]
        # Deleted by one, and edited by the other since: the edit wins.
        if "delete" in (kind_a, kind_b) and "edit" not in (kind_a, kind_b):
            continue
        host = dict(seed[name])
        if kind_a == "edit":
            host.update(description=word_a, **{"pass": f"pw-{word_a}"})
        if kind_b == "edit":
            host.update(user=word_b)
        hosts[name] = host
    for owner, folders in zip("ab", adds, strict=True):
        for number, folder in enumerate(folders):
            name = f"{owner}-new-{number}"
            hosts[name] = {
                "name": name,
                "description": "",
                "user": "root",
                "pass": f"pw-{owner}-{number}",
                "folder": folder,
            }
    return hosts


def held(
    raw: bytes | None, fields: tuple[str, ...] = ("name", "description", "user", "pass", "folder")
) -> dict[str, dict[str, str]]:
    """The hosts a file holds, by name, with the fields the model knows."""
    return {
        host["name"]: {field: host.get(field, "") for field in fields}
        for host in snapshot(raw)["hosts"].values()
    }


@pytest.mark.parametrize("seed", range(40))
def test_two_gcms_that_change_different_things_leave_both_sets_of_changes(seed: int) -> None:
    rng = random.Random(seed)
    disk, a, b = pair()
    before = held(disk.raw)
    changes_a, adds_a = draw(rng)
    changes_b, adds_b = draw(rng)
    apply(a, "a", changes_a, adds_a)
    apply(b, "b", changes_b, adds_b)
    first = rng.choice("ab")

    for gcm in (a, b) if first == "a" else (b, a):
        gcm.save()

    want = expected(before, changes_a, changes_b, (adds_a, adds_b))
    assert held(disk.raw) == want
    # A GCM that starts from the file now reads the same hosts, by the load's own readers.
    assert host_names(snapshot(disk.raw)) == sorted(want)
    assert sorted(h.name for filed in Gcm(disk, "later").groups.values() for h in filed) == sorted(
        want
    )
    # Both save again with nothing changed: the file stays as it is, and so do the hosts.
    settle(disk, a, b)
    assert held(disk.raw) == want


# -- a GCM that merges beside an older one that writes its whole list ----------------------------

PREFERENCES = ("TERM", "FONT")  # settings: the new GCM changes the first, the older one the second
COLORED = ("alpha", "gamma")  # hosts that have a tab colour in the file, which an older GCM drops
COLOR = "tab-color"  # an option that v2.1.1 does not know
FIELDS = ("name", "description", "user", "pass", "folder", COLOR)


def expected_beside_an_older_gcm(
    seed: dict[str, dict[str, str]],
    new: dict[str, Action],
    old: dict[str, Action],
    adds: tuple[list[str], list[str]],
) -> dict[str, dict[str, str]]:
    """The hosts the file must hold where the new GCM saves last, by name."""
    hosts: dict[str, dict[str, str]] = {}
    for name in SEEDED:
        (kind_new, word_new), (kind_old, word_old) = new[name], old[name]
        if kind_new == "delete" and kind_old != "edit":
            continue  # deleted here, and the older GCM wrote it as it was or deleted it too: gone
        # A host the older GCM deleted and this GCM holds is back, as where this GCM writes its
        # whole list; one deleted here and edited there stays, as the older GCM edited it.
        host = dict(seed[name])
        if kind_new == "delete":
            host[COLOR] = ""  # only the older GCM's copy is left, and it has no colour to keep
        if kind_new == "edit":
            host.update(description=word_new, **{"pass": f"pw-{word_new}", COLOR: "#0000ff"})
        if kind_old == "edit":
            host.update(user=word_old)  # a field only the older GCM changed
        hosts[name] = host
    for owner, folders in zip(("n", "o"), adds, strict=True):
        for number, folder in enumerate(folders):
            name = f"{owner}-new-{number}"
            hosts[name] = {
                "name": name,
                "description": "",
                "user": "root",
                "pass": f"pw-{owner}-{number}",
                "folder": folder,
                COLOR: "",
            }
    return hosts


def apply_beside(gcm: Gcm, owner: str, actions: dict[str, Action], adds: list[str]) -> None:
    """What `apply` does, with `owner` "n" for the new GCM and "o" for the older one: the new GCM
    changes a host's description and password and the setting TERM, the older one its user and FONT."""
    apply(gcm, "a" if owner == "n" else "b", actions, [])
    if owner == "n":
        for name, (kind, _word) in actions.items():
            if kind == "edit":
                gcm.host(name).tab_color = "#0000ff"
    for number, folder in enumerate(adds):
        gcm.add_host(f"{owner}-new-{number}", folder=folder, password=f"pw-{owner}-{number}")
    gcm.values[PREFERENCES[0] if owner == "n" else PREFERENCES[1]] = f"{owner}-setting"


@pytest.mark.parametrize("seed", range(40))
def test_a_gcm_that_merges_saving_after_an_older_one_keeps_what_it_holds_and_what_the_older_one_added(
    seed: int,
) -> None:
    rng = random.Random(1000 + seed)
    disk = seeded()
    colored = Gcm(disk, "colored")
    for name in COLORED:
        colored.host(name).tab_color = "#ff0000"
    colored.save()
    new, old = Gcm(disk, "n"), OldGcm(disk, "o", unknown_options=frozenset({COLOR}))
    before = held(disk.raw, FIELDS)
    changes_new, adds_new = draw(rng)
    changes_old, adds_old = draw(rng)
    apply_beside(new, "n", changes_new, adds_new)
    apply_beside(old, "o", changes_old, adds_old)

    # The new GCM may save before the older one closes, and it saves last, as it closes.
    if rng.random() < 0.5:
        new.save()
    old.save()
    new.save()

    want = expected_beside_an_older_gcm(before, changes_new, changes_old, (adds_new, adds_old))
    assert held(disk.raw, FIELDS) == want
    options = snapshot(disk.raw)["options"]
    assert options["term"] == "n-setting"  # changed here
    assert options["font"] == "o-setting"  # a setting only the older GCM changed
    # A GCM that starts from the file reads the same hosts, and it saves it as it is.
    assert sorted(h.name for filed in Gcm(disk, "later").groups.values() for h in filed) == sorted(
        want
    )
    settle(disk, new)
    assert held(disk.raw, FIELDS) == want

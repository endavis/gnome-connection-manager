"""Folders as records: the tree the host list is filed under.

A folder used to exist only as a segment of some host's ``group`` path -- no name of its
own, no identity, gone the moment its last host left. ADR-0002 makes folders records
instead: ``[folder <id>]`` sections in gcm.conf carrying a ``name`` and a ``parent``, with
each host naming its folder by id.

``host.group`` survives, deliberately, as a cache derived from the tree. Five things read
that path string -- the session log layout, command line targets, connect-whole-subtree,
export, and the host dialog's group combo -- and keeping it written and true means none of
them change, and an older GCM can still read the file. The cache is only faithful while
``path_for`` gives every folder a different path: two folders sharing one would be merged
by anything keyed on the string. Hence the two naming rules the repair pass enforces --
no ``/`` inside a name, and no two siblings with the same one.

Order is kept sparsely. A ``position`` on a folder or a host places it among its siblings,
subfolders and hosts together, and a folder whose children carry none is drawn in name
order -- as every folder was before ordering existed. ``number`` decides when positions
are kept.

A save writes the folders as data first: `FolderTree.records` gives each as the options its
section holds, `save` puts them into a configuration, and `path_in` derives a folder's path
from that data as `path_for` does from the tree, so that what is written can be compared
before it is (#629).

Pure: no GTK and no configuration globals, so it is tested directly rather than through
the ``gi`` stub in tests/conftest.py.
"""

from __future__ import annotations

import secrets
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import configparser
    from collections.abc import Callable, Collection, Iterable, Mapping

    from gnome_connection_manager.utils.hosts import Host

ROOT = ""
SEPARATOR = "/"
SECTION_PREFIX = "folder "
FOLDER_ID_BYTES = 4
# Every option of a folder's section that this GCM reads and `records` writes. One of any other
# name is an option it does not know, such as one a newer GCM wrote, and a save keeps it (#668).
# A new option of a folder's goes in here, and in `records`, and `Folder` carries it.
FOLDER_OPTIONS = frozenset({"name", "parent", "position", "tab-color"})


def new_folder_id(taken: Collection[str] = ()) -> str:
    """Mint a folder id: random hex, for the reason host ids are random (ADR-0001)."""
    while True:
        folder_id = secrets.token_hex(FOLDER_ID_BYTES)
        if folder_id not in taken:
            return folder_id


class FolderError(ValueError):
    """An edit that would break the tree. `reason` is one of the constants below."""

    def __init__(self, reason: str) -> None:
        # The message alone: what refused an edit is read from `reason` (#337).
        super().__init__(reason)  # pragma: no mutate
        self.reason = reason


EMPTY_NAME = "empty"
NAME_HAS_SEPARATOR = "separator"
NAME_TAKEN = "taken"
INTO_ITSELF = "cycle"
NO_SUCH_FOLDER = "unknown"


def parse_position(text: str | None) -> int | None:
    """A stored position, or None when it is absent or not a whole number.

    A position only orders siblings, so an unreadable one costs nothing but its place:
    the record sorts with the ones that have none.
    """
    if text is None:
        return None
    try:
        return int(text)
    except ValueError:
        return None


class Folder:
    def __init__(
        self,
        folder_id: str,
        name: str,
        parent: str = ROOT,
        position: int | None = None,
        tab_color: str = "",
    ) -> None:
        self.id = folder_id
        self.name = name
        self.parent = parent
        # Where it sits among its parent's children, or None for name order; see number().
        self.position = position
        # The colour of the tabs of every host below it without a nearer one (#350), as
        # written, and empty for none; see utils/tabcolors.py.
        self.tab_color = tab_color

    def __repr__(self) -> str:
        return f"Folder({self.id!r}, {self.name!r}, parent={self.parent!r})"


def by_name(children: Iterable[Folder | Host]) -> list[Folder | Host]:
    """The order of a folder nobody has arranged: subfolders, then hosts, each by name.

    It is the order the tree was always drawn in, so a config with no positions in it
    looks exactly as it did before ordering existed.
    """
    return sorted(children, key=lambda child: (not isinstance(child, Folder), child.name))


def ordered(children: Iterable[Folder | Host]) -> list[Folder | Host]:
    """`children` in the order the tree draws them: by position, then the rest by name."""
    children = list(children)
    placed = sorted(
        (child for child in children if child.position is not None),
        key=lambda child: (child.position or 0, not isinstance(child, Folder), child.name),
    )
    return placed + by_name(child for child in children if child.position is None)


def arranged(
    order: list[Folder | Host],
    item: Folder | Host,
    beside: Folder | Host | None = None,
    *,
    after: bool = False,
) -> list[Folder | Host]:
    """`order` with `item` moved next to `beside`, or to the end. Changes nothing.

    `order` is one folder's children as drawn; `item` may be among them (a reorder) or
    not (a move in from elsewhere).
    """
    rest = [child for child in order if child is not item]
    index = len(rest) if beside is None else rest.index(beside) + (1 if after else 0)
    rest.insert(index, item)
    return rest


def number(order: list[Folder | Host]) -> None:
    """Store `order` as positions -- or as none at all, when it is name order anyway.

    That keeps a position meaning "the user put this here". A folder in name order stays
    in name order as hosts are added to it, and one arranged back into name order goes
    back to sorting itself.
    """
    keep = order != by_name(order)
    for position, child in enumerate(order):
        child.position = position if keep else None


def place(
    order: list[Folder | Host],
    item: Folder | Host,
    beside: Folder | Host | None = None,
    *,
    after: bool = False,
) -> None:
    """File `item` among `order`, one folder's children as the tree draws them.

    Next to `beside` when given. Otherwise at the end of a folder the user has arranged,
    and at its place by name in one they have not: dropping a host on a folder should
    not be what turns that folder's order into a manual one.
    """
    if beside is None and all(child.position is None for child in order if child is not item):
        item.position = None
        return
    number(arranged(order, item, beside, after=after))


def joined_path(folder_id: str, find: Callable[[str], tuple[str, str] | None]) -> str:
    """The `/`-joined names from the top down, found from `folder_id` up through each parent.

    `find` gives a folder's name and its parent's id, or None for an id that names no folder,
    where the walk ends. `FolderTree.path_for` and `path_in` both walk through here, so that
    the path a host is filed under and the one derived from a save's data cannot part.
    """
    names: list[str] = []
    seen: set[str] = set()
    # `seen` only matters for a tree that skipped repair(); a cycle must not hang.
    while folder_id not in seen and (found := find(folder_id)) is not None:
        seen.add(folder_id)
        name, folder_id = found
        names.append(name)
    return SEPARATOR.join(reversed(names))


def path_in(records: Mapping[str, Mapping[str, str]], folder_id: str) -> str:
    """What `FolderTree.path_for` gives, from `FolderTree.records`' data instead of the tree.

    So that a save's records alone say which path each host is written under, with no tree
    beside them (#629): `records` is keyed by folder id, each with its `name` and `parent`.
    """

    def find(each: str) -> tuple[str, str] | None:
        record = records.get(each)
        return None if record is None else (record["name"], record["parent"])

    return joined_path(folder_id, find)


class FolderTree:
    """Every folder, keyed by id. A parent of `ROOT` means top level."""

    def __init__(self) -> None:
        self.folders: dict[str, Folder] = {}

    def child_named(self, parent: str, name: str) -> Folder | None:
        for folder in self.folders.values():
            if folder.parent == parent and folder.name == name:
                return folder
        return None

    def contents(self, hosts: Iterable[Host]) -> dict[str, list[Folder | Host]]:
        """Each folder's children -- subfolders and hosts together -- as the tree draws
        them, keyed by folder id, with `ROOT` for the top level. Changes nothing.

        Hosts are filed by `host.folder`, so bind them first. A folder with no children
        has no entry.
        """
        contents: dict[str, list[Folder | Host]] = {}
        for folder in self.folders.values():
            contents.setdefault(folder.parent, []).append(folder)
        for host in hosts:
            contents.setdefault(host.folder, []).append(host)
        return {parent: ordered(children) for parent, children in contents.items()}

    def is_ancestor(self, ancestor: str, folder_id: str) -> bool:
        """Whether `ancestor` is `folder_id` itself or any folder above it."""
        seen = set()
        while folder_id in self.folders and folder_id not in seen:
            if folder_id == ancestor:
                return True
            seen.add(folder_id)
            folder_id = self.folders[folder_id].parent
        return False

    def subtree(self, folder_id: str) -> set[str]:
        """`folder_id` and every folder below it."""
        return {other for other in self.folders if self.is_ancestor(folder_id, other)}

    def path_for(self, folder_id: str) -> str:
        """The `/`-joined names from the top down: what `host.group` holds."""
        return joined_path(folder_id, self._name_and_parent)

    def _name_and_parent(self, folder_id: str) -> tuple[str, str] | None:
        folder = self.folders.get(folder_id)
        return None if folder is None else (folder.name, folder.parent)

    def ensure_path(self, path: str) -> str:
        """The folder at `path`, creating any part of it that is missing.

        Each segment is stripped: configparser strips every value it reads back, so a
        name kept with its spaces would change on the first reload. Log paths already
        strip segments (`sanitize_log_segments`), so no log directory moves. Empty
        segments are kept as empty names, which is how the tree has always drawn
        ``a//b``.
        """
        parent = ROOT
        for segment in path.split(SEPARATOR):
            name = segment.strip()
            folder = self.child_named(parent, name)
            if folder is None:
                folder = Folder(new_folder_id(self.folders), name, parent)
                self.folders[folder.id] = folder
            parent = folder.id
        return parent

    def bind(self, hosts: Iterable[Host]) -> None:
        """File every host under a folder, and derive its `group` from that folder.

        A host's folder id wins when it names a folder. When it names nothing -- a record
        from before ADR-0002, a host the dialog has just built, or a folder merged away by
        repair() -- the host's `group` string is resolved instead, creating folders as
        needed. That fallback is the whole of the migration. A folder left with no hosts
        stays: folders are records now, not a side effect of a path.
        """
        for host in hosts:
            if host.folder not in self.folders:
                host.folder = self.ensure_path(host.group or "")
            host.group = self.path_for(host.folder)

    def repair(self) -> list[str]:
        """Make the tree well formed, returning one entry per problem fixed.

        gcm.conf is a text file people edit and merge by hand. In order: a parent that
        names nothing becomes the top level; a cycle is cut where it closes; a `/` in a
        name becomes `_`; and siblings sharing a name are merged into the first of them.
        The last two keep every path distinct, which `host.group` depends on. Repeated
        ids cannot occur -- the id is the section name, and configparser refuses a
        repeated section.
        """
        fixes = []
        for folder in self.folders.values():
            if folder.parent != ROOT and folder.parent not in self.folders:
                folder.parent = ROOT
                fixes.append("unknown parent")
        for start in self.folders.values():
            visited = {start.id}
            node = start
            while node.parent != ROOT:
                parent = self.folders[node.parent]
                if parent.id in visited:
                    node.parent = ROOT
                    fixes.append("cycle")
                    break
                visited.add(parent.id)
                node = parent
        for folder in self.folders.values():
            if SEPARATOR in folder.name:
                folder.name = folder.name.replace(SEPARATOR, "_")
                fixes.append("separator in name")
        while (pair := self._first_duplicate_sibling()) is not None:
            keep, gone = pair
            for folder in self.folders.values():
                if folder.parent == gone.id:
                    folder.parent = keep.id
            # Its hosts' tabs keep the colour it gave them, where the folder they now share
            # gives none (#350).
            keep.tab_color = keep.tab_color or gone.tab_color
            del self.folders[gone.id]
            fixes.append("duplicate sibling")
        return fixes

    def _first_duplicate_sibling(self) -> tuple[Folder, Folder] | None:
        seen: dict[tuple[str, str], Folder] = {}
        for folder in self.folders.values():
            key = (folder.parent, folder.name)
            if key in seen:
                return seen[key], folder
            seen[key] = folder
        return None

    def check_name(self, parent: str, name: str, *, renaming: str | None = None) -> str:
        """The name as it would be stored under `parent`, or FolderError saying why not.

        The same rules repair() enforces on a hand-edited file, applied before the edit
        instead of after it. `renaming` is the folder being renamed, which may keep its
        own name.
        """
        name = name.strip()
        if not name:
            raise FolderError(EMPTY_NAME)
        if SEPARATOR in name:
            raise FolderError(NAME_HAS_SEPARATOR)
        self._check_free(parent, name, renaming)
        return name

    def _check_free(self, parent: str, name: str, moving: str | None) -> None:
        existing = self.child_named(parent, name)
        if existing is not None and existing.id != moving:
            raise FolderError(NAME_TAKEN)

    def _check_parent(self, parent: str) -> None:
        if parent != ROOT and parent not in self.folders:
            raise FolderError(NO_SUCH_FOLDER)

    def add(self, parent: str, name: str) -> Folder:
        self._check_parent(parent)
        folder = Folder(new_folder_id(self.folders), self.check_name(parent, name), parent)
        self.folders[folder.id] = folder
        return folder

    def rename(self, folder_id: str, name: str) -> None:
        folder = self._get(folder_id)
        folder.name = self.check_name(folder.parent, name, renaming=folder_id)

    def move(self, folder_id: str, parent: str) -> None:
        """Refile a folder, with everything below it, under `parent`.

        Only the collision rule is checked for the name: a folder read from an old
        file may carry an empty name, and moving it should not demand a rename.
        """
        self.check_move(folder_id, parent)
        folder = self.folders[folder_id]
        if folder.parent != parent:
            # A position orders a folder among its siblings, and these are new ones.
            folder.parent, folder.position = parent, None

    def check_move(self, folder_id: str, parent: str) -> None:
        """What move() would refuse, without moving: a drag asks on every motion."""
        folder = self._get(folder_id)
        self._check_parent(parent)
        if self.is_ancestor(folder_id, parent):
            raise FolderError(INTO_ITSELF)
        self._check_free(parent, folder.name, folder_id)

    def remove(self, folder_id: str) -> set[str]:
        """Delete a folder and every folder below it. Returns the ids removed."""
        self._get(folder_id)
        doomed = self.subtree(folder_id)
        for other in doomed:
            del self.folders[other]
        return doomed

    def _get(self, folder_id: str) -> Folder:
        try:
            return self.folders[folder_id]
        except KeyError:
            raise FolderError(NO_SUCH_FOLDER) from None

    @classmethod
    def load(cls, cp: configparser.RawConfigParser) -> tuple[FolderTree, list[str]]:
        """Read every ``[folder <id>]`` section, then repair. Returns the tree and fixes.

        A config with no folder sections gives an empty tree, and `bind` then builds it
        from the hosts' `group` strings.
        """
        tree = cls.read(cp)
        return tree, tree.repair()

    @classmethod
    def read(cls, cp: configparser.RawConfigParser) -> FolderTree:
        """Every ``[folder <id>]`` section as a record, as the file has it: nothing is
        repaired, so what two GCMs wrote can be compared as they wrote it (#612). `load` is
        this and then `repair`."""
        tree = cls()
        for section in cp.sections():
            if not section.startswith(SECTION_PREFIX):
                continue
            folder_id = section[len(SECTION_PREFIX) :].strip()
            if not folder_id:
                continue
            tree.folders[folder_id] = Folder(
                folder_id,
                cp.get(section, "name", fallback=""),
                cp.get(section, "parent", fallback=ROOT),
                parse_position(cp.get(section, "position", fallback=None)),
                cp.get(section, "tab-color", fallback=""),
            )
        return tree

    def records(self) -> dict[str, dict[str, str]]:
        """Each folder as the options its section holds, keyed by id, in the order a save
        writes them: `name` and `parent`, then `position` and `tab-color` where set.

        Plain data, which `save` puts into a configuration; `path_in` finds a folder's path
        in it (#629).
        """
        records: dict[str, dict[str, str]] = {}
        for folder in self.folders.values():
            options = {"name": folder.name, "parent": folder.parent}
            if folder.position is not None:
                options["position"] = str(folder.position)
            # Only when set, as a host's is: measured with v2.1.1, an older GCM reads the
            # record and leaves it out of what it saves (#350).
            if folder.tab_color:
                options["tab-color"] = folder.tab_color
            records[folder.id] = options
        return records

    def save(self, cp: configparser.RawConfigParser) -> None:
        for folder_id, options in self.records().items():
            section = SECTION_PREFIX + folder_id
            cp.add_section(section)
            for option, text in options.items():
                cp.set(section, option, text)

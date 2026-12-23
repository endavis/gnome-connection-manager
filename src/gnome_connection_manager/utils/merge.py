"""What a save does where another GCM has changed gcm.conf since this one read it (#612).

Two GCMs open at once used to overwrite each other: a save wrote this GCM's whole list over
the file, so what the other had saved was gone, and so was every option this GCM did not know
(#668). A save now merges both sets of changes. For each option of each record:

- `base`: the file's value when this GCM last read or wrote that option
- `ours0`: what this GCM would have written at its load, or at its last save that worked
- `ours`: what it would write now
- `theirs`: the file as it is now

1. `ours != ours0`: changed here, so `ours` is written.
2. else `theirs == base`: nobody else touched it, so `ours` is written.
3. else: changed elsewhere, so `theirs` stays.
4. An option nothing here knows: `theirs` stays (#668).

`base` moves only for an option this save wrote from `ours`. One kept from `theirs` keeps its
old base, or the next save would undo it: `ours == ours0` and `theirs == base`, so rule 2
would write the old value back. A record is known by its id. Added here is written, and added
there stays; deleted on one side it goes, unless the other changed it since (an edit wins, and
`position` is no change). A folder that a written host or folder is filed under stays.

What is written is in the file's order, so that two GCMs saving in turn do not reorder it
between them: each record kind, and the commands of `[shortcuts]`, has first the records the file
has, in its order, and then those only this GCM has, in its own. The options of a record keep this
GCM's order, and then those only the file has.

One GCM alone saves as it always did: `prepare` takes the plain path, and `merge` does not
run, while the file is what this GCM last read or wrote and it has kept nothing of another's.

An older GCM, from before this, does not merge: it writes its whole list, and in `[options]` only
the names it knows. So a plain save writes `MARK`, a line it leaves out, and a file that lacks it,
or holds another than the one this GCM read or wrote, was last written by an older GCM, which has
dropped whatever a GCM that merges saved since it started. The merge then starts from this GCM's
load, not from its last save, so that everything changed here since the load counts as changed
here, and what the file lacks is not deleted: an option this GCM knows, or a whole record, that
this GCM holds and the file lacks is written from this GCM. What the older GCM added or changed
stays, as it does beside any other GCM, and so does a record deleted here that the file holds as it
was at the load. (A newer GCM that merges and saves after an older one thus puts back what it
holds; where the older one saves last, what the newer one changed is gone, as before.)

Pure of GTK and of configuration globals, as `store` is: the file, the keys and the encryption
are arguments, so it is tested directly, with a file as `bytes` and two `Seen`s for two GCMs.
"""

from __future__ import annotations

import configparser
import secrets
from typing import TYPE_CHECKING, NamedTuple

from gnome_connection_manager.utils import configfile, store
from gnome_connection_manager.utils import snippets as snippetlib
from gnome_connection_manager.utils.folders import FOLDER_OPTIONS
from gnome_connection_manager.utils.folders import SECTION_PREFIX as FOLDER_PREFIX
from gnome_connection_manager.utils.snippets import SNIPPET_OPTIONS
from gnome_connection_manager.utils.store import Records, State

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Container, Mapping

Record = dict[str, str]  # one record's options, each as the text it is written as
Kind = dict[str, Record]  # the records of one kind, by the key that names each

# What names a snippet in `[shortcuts]`, for the pair a save writes for it (`store.shortcut_options`).
MARKER = snippetlib.SECTION_PREFIX
# The option `[options]`'s `version` and `[window]`'s rows are this GCM's alone, as `merge` says.
VERSION = "version"
ROWS = "collapsed-folders"
# The line of `[options]` that says the file was last written by a GCM that merges (#612), and so
# whether another GCM has written since this one did. An older GCM's save leaves it out.
MARK = "merged-saves"


def new_mark() -> str:
    """The value of a new `MARK`: random, so that a GCM that wrote one can tell it from the next
    that is written once an older GCM has dropped it, which a plain `True` could not."""
    return secrets.token_hex(8)


def mark_of(config: configparser.RawConfigParser) -> str | None:
    """The `MARK` a file holds, None where it has none or an empty one."""
    if not config.has_section("options"):
        return None
    return store.own_options(config, "options").get(MARK, "").strip() or None


class Anchor(NamedTuple):
    """A file as this GCM read or wrote it, and what it would have written of it: where a merge
    starts from, with `base` None until `raw` is parsed on need (#612)."""

    raw: bytes | None
    ours0: State
    base: State | None = None


class Seen(NamedTuple):
    """What this GCM knows of gcm.conf from its last read or write (#612)."""

    raw: bytes | None  # gcm.conf as this GCM last read or wrote it, None where there was none
    ours0: State  # what it would have written then
    base: State | None = (
        None  # the file's values for each option, None: those of `raw`, parsed on need
    )
    merging: bool = False  # it has kept something of another GCM's: a plain save would undo it
    made_up: bool = False  # a load made up ids the file has not been given yet
    mark: str | None = None  # the `MARK` of `raw`
    # The file as this GCM loaded it, which a merge starts from where an older GCM has written
    # since: None where this is the load (`raw`, `ours0` and `base`), which is also the save that
    # gave a file the ids a load made up, as it is the load of what the file holds from then on.
    load: Anchor | None = None

    def start(self) -> Anchor:
        """The load: where a merge starts from where an older GCM has written (#612)."""
        return self.load if self.load is not None else Anchor(self.raw, self.ours0, self.base)


def loaded(raw: bytes | None, ours0: State, reading: configfile.Reading) -> Seen:
    """The `Seen` of a load: `raw` is the file as read, `reading` its parse, and `ours0` what
    the load would write. `made_up` says whether a load gave the file ids it does not hold
    (`store.made_up`): a merge would write each such host twice, so the next save is a plain one.
    """
    return Seen(raw, ours0, None, False, store.made_up(ours0, reading), mark_of(reading.config))


class Merged(NamedTuple):
    state: State  # what to write
    base: State  # the base to keep once the write has worked
    merging: (
        bool  # `state != ours`: anything of theirs kept, or anything dropped that this GCM holds
    )


def pass_unit(records: Records, key: str) -> str:
    """A host's password as what a save would write, tagged: the text where one is written as
    it is, else the password. So a text equal to a password is not equal to it, and two texts
    this GCM cannot read are not equal because both read as no password."""
    if key in records.kept:
        return "text:" + records.kept[key]
    return "plain:" + records.hosts[key]["pass"]


class Side(NamedTuple):
    """One of the four states as the merge reads it, each kind by the key of its records."""

    options: dict[str, Record]  # {"options": ..., "window": ...}
    folders: Kind
    hosts: Kind  # with `pass` as `pass_unit`
    snippets: Kind
    commands: Record  # [shortcuts] but for the markers of the snippets that have a key


def side(state: State) -> Side:
    records = state.records
    return Side(
        state.options,
        records.folders,
        {key: {**record, "pass": pass_unit(records, key)} for key, record in records.hosts.items()},
        records.snippets,
        {name: key for name, key in records.shortcuts.items() if not name.startswith(MARKER)},
    )


def known_in(section: str) -> frozenset[str]:
    """The options of `[options]` or `[window]` this GCM has in its table."""
    return frozenset(
        option for _attr, where, option, _kind in store.CONFIG_OPTIONS if where == section
    )


def pick(
    ours: str | None,
    ours0: str | None,
    base: str | None,
    theirs: str | None,
    *,
    known: bool,
    older: bool = False,
) -> tuple[str | None, bool]:
    """The value of one option by the four rules, and whether it is theirs. None is no option.

    `older` is the file of an older GCM, which writes only the names it knows: an option this
    GCM knows that the file lacks is not one deleted there, and is written from `ours`.
    """
    if ours != ours0:
        return ours, False
    if not known:
        return theirs, True
    if older and theirs is None:
        return ours, False
    if theirs == base:
        return ours, False
    return theirs, True


def merge_record(
    base: Mapping[str, str],
    ours0: Mapping[str, str],
    ours: Mapping[str, str],
    theirs: Mapping[str, str],
    *,
    known: Container[str] | None,
    own: Container[str] = (),
    older: bool = False,
) -> tuple[Record, Record, set[str]]:
    """One record, each option by the four rules: the result, the base to keep, and the names
    of the options that are theirs.

    `known` is the names this GCM knows, and None where it knows every one, as a host carries
    its own unknown options. `own` are options that are always ours, with no rule. The result
    is in the order of `ours`, then of `theirs`. The new base moves only for an option written
    from ours, which takes the value written, or is gone with it where none is: an option taken
    from theirs keeps its old base, or the next save would undo it.
    """
    result: Record = {}
    new_base = dict(base)
    taken: set[str] = set()
    for name in dict.fromkeys([*ours, *theirs, *ours0]):
        mine = ours.get(name)
        if name in own:
            value, theirs_wins = mine, False
        else:
            value, theirs_wins = pick(
                mine,
                ours0.get(name),
                base.get(name),
                theirs.get(name),
                known=known is None or name in known,
                older=older,
            )
        if value is not None:
            result[name] = value
        if theirs_wins:
            taken.add(name)
        elif value is None:
            new_base.pop(name, None)
        else:
            new_base[name] = value
    return result, new_base, taken


def edited(
    now: Mapping[str, str], before: Mapping[str, str], *, missing_counts: bool = True
) -> bool:
    """Whether a record was edited, which `position` is not: moving one record renumbers its
    neighbours, and that must not bring back a record somebody deleted.

    An option `now` lacks and `before` has is an edit, unless `missing_counts` is false, as it is
    where `now` is the list of an older GCM, which leaves out an option it does not know, and
    that is no edit of the record: the host that the newer GCM deleted must stay deleted.
    """
    kept = {k: v for k, v in now.items() if k != "position"}
    was = {k: v for k, v in before.items() if k != "position"}
    if not missing_counts:
        was = {k: v for k, v in was.items() if k in kept}
    return kept != was


def merge_kind(
    base: Kind,
    ours0: Kind,
    ours: Kind,
    theirs: Kind,
    *,
    known: Container[str] | None,
    older: bool = False,
) -> tuple[Kind, Kind, dict[str, set[str]]]:
    """The records of one kind, by id: those `theirs` has, in the file's order, then those only
    `ours` has, in its own. Returns what to write, the base to keep, and for each record in
    both the names of its options that are theirs.

    In both: each option by the rules. In one only: added there or here, it stays; deleted
    on the other side, it goes, unless this side edited it since (a record `base` lacks counts
    as edited there), and an edit wins over a deletion. What the file had when this GCM last
    read or wrote it, and this GCM no longer holds, was deleted here, whether the user did it or
    the load did, as it repairs two folders of one name into one. The base takes a record
    written from ours, whole; a record kept from theirs, or dropped, leaves it as it is.

    `older` is the file of an older GCM, which has no record that a newer one saved since it
    started: one only `ours` has is then written, whoever deleted it, as it is whole. One only
    `theirs` has, that was deleted here, is edited there only by an option it has, not by one it
    leaves out.
    """
    merged: Kind = {}
    new_base: Kind = dict(base)
    taken: dict[str, set[str]] = {}
    for key in dict.fromkeys([*theirs, *ours]):
        if key in ours and key in theirs:
            merged[key], new_base[key], taken[key] = merge_record(
                base.get(key, {}),
                ours0.get(key, {}),
                ours[key],
                theirs[key],
                known=known,
                older=older,
            )
        elif key in ours:
            if older or key not in ours0 or edited(ours[key], ours0[key]):
                merged[key], new_base[key] = dict(ours[key]), dict(ours[key])
        elif key not in base or edited(theirs[key], base[key], missing_counts=not older):
            merged[key] = dict(theirs[key])
    return merged, new_base, taken


def in_the_files_order(merged: Kind, theirs: Kind, ours: Kind) -> Kind:
    """`merged` ordered as the records are: those `theirs` has, in the file's order, then those
    only `ours` has, in its own, and last any the other two lack, as one put back from the base."""
    return {key: merged[key] for key in dict.fromkeys([*theirs, *ours, *merged]) if key in merged}


def restore_folders(folders: Kind, hosts: Kind, new_base: Kind, ours: Kind, *others: Kind) -> None:
    """Put back each folder that a host or a folder written is filed under, whoever deleted it:
    from `ours`, else from `others` in turn, which are theirs, ours0 and the base. Again, as a
    folder put back has a parent of its own, until nothing is missing that a source has.
    """
    while True:
        wanted = {host["folder"] for host in hosts.values() if host.get("folder")}
        wanted |= {folder["parent"] for folder in folders.values() if folder.get("parent")}
        found = {
            folder_id: source
            for folder_id in sorted(wanted - folders.keys())
            for source in (next((s for s in (ours, *others) if folder_id in s), None),)
            if source is not None
        }
        if not found:
            return
        for folder_id, source in found.items():
            folders[folder_id] = dict(source[folder_id])
            if source is ours:
                new_base[folder_id] = dict(source[folder_id])


def merge(
    base: State,
    ours0: State,
    ours: State,
    theirs: State,
    *,
    commands: Collection[str],
    keyless: bool = False,
    older: bool = False,
) -> Merged:
    """Merge `ours` with `theirs` by the four rules of the module, each option of each record.

    `commands` are the names of the commands whose keys `[shortcuts]` holds, so that one with
    no line here is not an option nothing here knows. `keyless` is `key_problem`: no key to
    encrypt with, so every `pass` is a text written as it is, and `version` is merged by the
    rules like any option, and `theirs`' texts stay where it changed them. Otherwise `version`
    is ours: it says how the passwords are written, and each is encrypted anew.

    A password is compared as what would be written: the kept text where there is one, else the
    password, tagged, so that a text equal to a password is not equal to it, and two texts this
    GCM cannot read are not equal because both read as "". `collapsed-folders`, the rows of the
    drawn tree, is always ours. The `snippet <id>` markers of `[shortcuts]` are made again from
    the merged snippets that have a key. `base` is not changed.

    `older` says `theirs` is the whole list of an older GCM, which `base` and `ours0` then are the
    load's for (`Seen.start`): what the file lacks is not deleted, but written from `ours`.
    """
    b, o0, o, t = side(base), side(ours0), side(ours), side(theirs)

    options: dict[str, Record] = {}
    base_options: dict[str, Record] = {}
    # What no rule decides: the rows of the tree, and while there is a key the `version`.
    always_ours = {"options": set() if keyless else {VERSION}, "window": {ROWS}}
    for section, always in always_ours.items():
        options[section], base_options[section], _taken = merge_record(
            b.options.get(section, {}),
            o0.options.get(section, {}),
            o.options.get(section, {}),
            t.options.get(section, {}),
            known=known_in(section),
            own=always,
            older=older,
        )

    folders, base_folders, _taken_folders = merge_kind(
        b.folders, o0.folders, o.folders, t.folders, known=FOLDER_OPTIONS, older=older
    )
    hosts, base_hosts, taken_hosts = merge_kind(
        b.hosts, o0.hosts, o.hosts, t.hosts, known=None, older=older
    )
    # A host's `group` is the file's only where its folder is: a host with none keeps the group
    # it was written under, and a group beside a folder this GCM chose would be one the file
    # did not hold.
    for key, names in taken_hosts.items():
        if "folder" not in names:
            hosts[key].pop("group", None)
    snippets, base_snippets, _taken_snippets = merge_kind(
        b.snippets, o0.snippets, o.snippets, t.snippets, known=SNIPPET_OPTIONS, older=older
    )
    restore_folders(folders, hosts, base_folders, o.folders, t.folders, o0.folders, b.folders)
    folders = in_the_files_order(folders, t.folders, o.folders)

    command_texts, base_commands, _taken = merge_record(
        b.commands, o0.commands, o.commands, t.commands, known=set(commands), older=older
    )

    records = Records(
        folders,
        *hosts_from(hosts, ours.records, theirs.records),
        shortcuts_of(command_texts, snippets, theirs.records.shortcuts, ours.records.shortcuts),
        snippets,
    )
    new_base = State(
        base_options,
        Records(
            base_folders,
            *hosts_from(base_hosts, ours.records, base.records),
            base_commands,
            base_snippets,
        ),
    )
    state = State(options, records)
    # The mark is the file's, and written because `theirs` has it, which `ours` never does: it is
    # no sign that anything of theirs was kept, or the next save would never be a plain one.
    unmarked = {
        section: {name: text for name, text in held.items() if section != "options" or name != MARK}
        for section, held in options.items()
    }
    return Merged(state, new_base, State(unmarked, records) != ours)


def hosts_from(views: Kind, *sources: Records) -> tuple[dict[str, dict[str, str]], dict[str, str]]:
    """The hosts as `Records` holds them, from the merged ones with `pass` as a unit: each
    password and kept text is read from the first of `sources` whose host has that very unit.
    A host none has is left out: it is a record the base holds only in part."""
    hosts: dict[str, dict[str, str]] = {}
    kept: dict[str, str] = {}
    for key, view in views.items():
        source = next(
            (s for s in sources if key in s.hosts and pass_unit(s, key) == view.get("pass")),
            None,
        )
        if source is None:
            continue
        hosts[key] = {**view, "pass": source.hosts[key]["pass"]}
        if key in source.kept:
            kept[key] = source.kept[key]
    return hosts, kept


def shortcuts_of(
    commands: Record, snippets: Kind, theirs: Mapping[str, str], ours: Mapping[str, str]
) -> dict[str, str]:
    """`[shortcuts]` as `Records` holds it, ordered as the records are: the commands kept and the
    marker of each merged snippet that has a key, which stands where the file writes its pair,
    those `theirs` has first, in the file's order, then those only `ours` has, in its own."""
    texts = commands | {
        MARKER + snippet_id: record["key"]
        for snippet_id, record in snippets.items()
        if record.get("key")
    }
    return {name: texts[name] for name in dict.fromkeys([*theirs, *ours, *texts]) if name in texts}


class Prepared(NamedTuple):
    config: configparser.RawConfigParser  # what to write
    seen: Seen  # what to adopt once it is written, with `raw` the old: the caller sets the bytes written
    unread_hosts: list[configfile.UnreadHost]  # what the caller keeps as its own once it is written
    merged: bool  # the merge ran


def empty_state() -> State:
    return State({"options": {}, "window": {}}, Records({}, {}, {}, {}, {}))


def read_file(
    config: configparser.RawConfigParser,
    passphrases: Callable[[bool], tuple[str, str | None]],
    keyless: bool,
) -> tuple[State, list[configfile.UnreadHost]]:
    """A file as `store.read_state` reads it, by its own `version`: where it has none its
    passwords are XOR's, whatever the version this GCM read its own file by (`conf.VERSION`
    stays 0 all session after a start on one)."""
    versioned = config.has_option("options", VERSION)
    passphrase, also = passphrases(versioned)
    return store.read_state(
        config, passphrase=passphrase, also=also, legacy=not versioned, keyless=keyless
    )


def has_no_ids(config: configparser.RawConfigParser) -> bool:
    """Whether the file has hosts and none has an `id`, as one of a GCM before 2.0.0: ids that
    a load makes up cannot match anything in it."""
    hosts = [name for name in config.sections() if name.startswith(configfile.HOST_PREFIX)]
    return bool(hosts) and not any(config.get(name, "id", fallback="") for name in hosts)


def plain_path(seen: Seen | None, current: configfile.Reading | None, raw: bytes | None) -> bool:
    """Whether a save writes `ours` as it always did, with nothing of the file's to merge in."""
    if current is None or seen is None or seen.made_up:
        return True
    if raw is None or not raw.strip():
        return True
    if raw == seen.raw and not seen.merging:
        return True
    return has_no_ids(current.config)


def follows(seen: Seen, config: configparser.RawConfigParser, raw: bytes | None) -> bool:
    """Whether the file is one that this GCM's last read or write leads to by saves that merge:
    it is that very file, or it holds the `MARK` this GCM read or wrote. Otherwise an older GCM
    has written since, or the file was made some other way, and nothing in it says what a GCM
    that merges saved since this one read or wrote it (#612)."""
    if raw == seen.raw:
        return True
    mark = mark_of(config)
    return mark is not None and mark == seen.mark


def host_view(records: Records, key: str) -> Record:
    return {**records.hosts[key], "pass": pass_unit(records, key)}


def prepare(
    seen: Seen | None,
    ours: State,
    current: configfile.Reading | None,
    raw: bytes | None,
    *,
    passphrases: Callable[[bool], tuple[str, str | None]],
    encrypt: Callable[[str], str],
    unread_hosts: list[configfile.UnreadHost],
    commands: Collection[str],
    keyless: bool = False,
    make_mark: Callable[[], str] = new_mark,
) -> Prepared:
    """What a save writes, and what this GCM keeps of it once it is written (#612).

    `current` is the file now, parsed by `configfile.parse` from `raw`; None where there is no
    file, it is empty, or it could not be read and the caller has set it aside: everything is
    written. `passphrases(versioned)` is `keyfile.reading_keys` for the caller's key, the login
    name, and `key_problem`; each file is read by its own `version`, so `versioned` is whether
    that file has a `version` option, and `legacy` its opposite, for `base` and for `theirs`.

    The plain path writes `ours` into `current` less the sections a save writes
    (`configfile.unwritten`), with the caller's `unread_hosts`, and carries over the options
    this GCM does not know (`carry`). It is taken where `current` is None; `seen` is None;
    `raw` is `seen.raw` and `seen.merging` is false; `seen.made_up`; or `current` has host
    sections and none has an `id`, as one of a GCM before 2.0.0, whose hosts ids cannot match.
    Otherwise the merge: `theirs` is `current` read as it is (`store.read_state`) with the
    hosts it could not read, `base` is `seen.base` or `seen.raw` read the same way, and
    `merge` gives what to write, with `theirs`' refused sections and never the caller's too,
    or a host would be written twice. A refused section whose `id` is a host of `ours` is not
    written where the host changed here, and is where not, as the merge then drops the host.

    `Prepared.unread_hosts` is what the caller keeps once the write has worked: the refused
    sections written, which are `theirs`' on the merge path. `seen` has `ours` for `ours0` and
    the new base, and `raw` is still the old one.

    Where the file is not one that `follows` from the last read or write, an older GCM has written
    it, and the merge starts from the load (`Seen.start`) and not from the last save, and does not
    delete what the file lacks (`older`, see the module). Every plain save writes `MARK`: the one
    the file holds, else `make_mark()`. A merge writes it only if the file had it, as an option
    this GCM does not know stays as the file has it: where an older GCM has written, the first
    GCM that saves cannot know what of another's the older one dropped, and the other puts that
    back itself, which it does only while the file lacks the mark.
    """
    if not plain_path(seen, current, raw):
        assert seen is not None
        assert current is not None
        older = not follows(seen, current.config, raw)
        where = seen.start() if older else Anchor(seen.raw, seen.ours0, seen.base)
        try:
            theirs, refused = read_file(current.config, passphrases, keyless)
            if where.base is not None:
                base = where.base
            elif where.raw is None:
                base = empty_state()
            else:
                base, _refused = read_file(configfile.parse(where.raw).config, passphrases, keyless)
        except configfile.UnreadableError:
            # A file this GCM wrote and cannot read back is nobody's change, so it is saved as
            # it was. Two snippets of one id once ended up here, too, and no longer can: `load`
            # gives the second an id of its own (#702).
            pass
        else:
            return merged_save(
                seen,
                where._replace(base=base),
                ours,
                theirs,
                refused,
                current,
                raw,
                encrypt,
                commands,
                keyless,
                older=older,
            )
    carried: dict[str, dict[str, str]] = {}
    mark = None
    if current is None:
        config = configparser.RawConfigParser()
    else:
        # Both read before `configfile.unwritten` strips the sections a save writes.
        carried = carried_options(current.config, commands)
        mark = mark_of(current.config)
        config = configfile.unwritten(current.config)
    store.write_state(config, ours, unread_hosts, encrypt)
    carry(config, carried)
    mark = mark or make_mark()
    config.set("options", MARK, mark)
    # The load of what the file holds from now on, where this save gave it the ids a load made up.
    load = None if seen is None or seen.made_up else seen.start()
    return Prepared(config, Seen(raw, ours, None, False, False, mark, load), unread_hosts, False)


def merged_save(
    seen: Seen,
    where: Anchor,
    ours: State,
    theirs: State,
    refused: list[configfile.UnreadHost],
    current: configfile.Reading,
    raw: bytes | None,
    encrypt: Callable[[str], str],
    commands: Collection[str],
    keyless: bool,
    *,
    older: bool,
) -> Prepared:
    """The merge path of `prepare`: see there for what it does with the refused sections.

    `where` is what the merge starts from, with its `base` read: the last save's, or the load's
    where `older`, and then it is what the new `Seen` keeps as its load, the base read.
    """
    assert where.base is not None
    written: list[configfile.UnreadHost] = []
    for section in refused:
        host_id = section.options.get("id")
        held = [
            key for key, record in ours.records.hosts.items() if host_id and record["id"] == host_id
        ]
        # Where an older GCM wrote, a host held here is written from here whole, and its section
        # with it would be the host twice.
        changed_here = (
            bool(held)
            if older
            else any(
                key not in where.ours0.records.hosts
                or edited(host_view(ours.records, key), host_view(where.ours0.records, key))
                for key in held
            )
        )
        if changed_here:
            continue  # the host stays as it changed here, and the section is not written
        # A host held here and not changed here is not in `theirs`, whose section could not be
        # read, so the merge drops it as one deleted there, and `merged.merging` is true: this
        # GCM still holds it, and a plain save next would write it beside the section.
        written.append(section)
    merged = merge(
        where.base, where.ours0, ours, theirs, commands=commands, keyless=keyless, older=older
    )
    config = configfile.unwritten(current.config)
    store.write_state(config, merged.state, written, encrypt)
    # The load stays the load, with its base read once: `where` is it where the merge started
    # from it, or where this `Seen` is it.
    load = where if older or seen.load is None else seen.load
    kept = Seen(raw, ours, merged.base, merged.merging, False, mark_of(config), load)
    return Prepared(config, kept, written, True)


def known_options(section: str, commands: Collection[str]) -> frozenset[str] | None:
    """The options of a section that this GCM knows or has given up, and `MARK`, which a save
    writes by itself, None for a section that is not one of the kinds this module carries."""
    if section in ("options", "window"):
        own = frozenset({MARK}) if section == "options" else frozenset()
        return known_in(section) | store.RETIRED.get(section, frozenset()) | own
    if section == "shortcuts":
        return frozenset(commands) | store.RETIRED.get(section, frozenset())
    if section.startswith(FOLDER_PREFIX):
        return FOLDER_OPTIONS | store.RETIRED.get("folder", frozenset())
    if section.startswith(snippetlib.SECTION_PREFIX):
        return SNIPPET_OPTIONS | store.RETIRED.get("snippet", frozenset())
    return None


def carried_options(
    old: configparser.RawConfigParser, commands: Collection[str]
) -> dict[str, dict[str, str]]:
    """The options of `old` this GCM does not know, by section, for `carry` to put into a save (#668).

    Of `[options]`, `[window]`, `[shortcuts]`, each `[folder <id>]` and each `[snippet <id>]`,
    the options the section sets itself (`store.own_options`) that are not in the table
    (`CONFIG_OPTIONS`), `FOLDER_OPTIONS` or `SNIPPET_OPTIONS`, are not one of `commands`, whose
    key a snippet may have taken so that no line is written for it, are not `store.RETIRED`, and
    are not a `shortcutN` or `commandN` of a custom command, which a save writes by choice.
    Read it before `configfile.unwritten` strips the sections of `old`.
    """
    carried: dict[str, dict[str, str]] = {}
    for section in old.sections():
        known = known_options(section, commands)
        if known is None:
            continue
        unknown = {
            option: text
            for option, text in store.own_options(old, section).items()
            if option not in known
            and not (section == "shortcuts" and store.PAIR_OPTION.fullmatch(option))
        }
        if unknown:
            carried[section] = unknown
    return carried


def carry(new: configparser.RawConfigParser, carried: dict[str, dict[str, str]]) -> None:
    """Put each option of `carried` into the section of `new` that exists and lacks it (#668).

    A section a save did not write, as a folder or a snippet that was deleted, is not there to
    take them, and they go with it.
    """
    for section, options in carried.items():
        if not new.has_section(section):
            continue
        held = store.own_options(new, section)
        for option, text in options.items():
            if option not in held:
                new.set(section, option, text)

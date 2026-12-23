---
title: "ADR-0004: A save merges what each GCM changed"
description: "Why a save applies this GCM's changes to the gcm.conf it finds instead of writing its whole list, the rule, and what it still does not do"
audience:
  - contributors
tags:
  - gcm
  - gcm-dev
  - adr
  - config
---

# ADR-0004: A save merges what each GCM changed

## Status

Accepted

## Decision

When a save finds that `gcm.conf` is not what this GCM last read or wrote, it merges: it
applies what this GCM changed to the file as it is, and keeps what another GCM changed.
GCM can run more than once on purpose (#7). Each kept its own list of hosts and wrote all
of it, so the last to save replaced what the other had saved (#612).

The rule, for each option of each record, where `base` is the file's value when this GCM
last read or wrote that option, `ours0` what this GCM would have written then, `ours` what
it would write now, and `theirs` the file now:

1. `ours != ours0`: this GCM changed it, so `ours` is written.
2. Else `theirs == base`: nobody else touched it, so `ours` is written.
3. Else another GCM changed it, and `theirs` stays.
4. An option or a section this GCM does not know stays as it is (#668).

A record is a host, a folder or a snippet, known by its id; `[options]` and `[window]` are
one each. A record added here is written, and one added there stays. A record deleted on one
side goes, unless the other side changed it since: an edit wins over a deletion, so nothing
somebody typed is lost. A folder that a written host or folder is filed under stays, whoever
deleted it. The order is the file's, then what was added here, so that two GCMs saving in
turn do not keep reordering the hosts.

What follows from the rest is written anew from the result and never merged: a host's `group`,
the `shortcutN` and `commandN` pairs, `collapsed-folders`, `commands` and `version`. A
password is merged as a password and not as its text, as each encryption of it differs, and
every one is encrypted anew, as before.

**One GCM alone writes what it wrote before**, bar the options it does not know, which now
stay (#668). The merge code does not run while the file is byte for byte what this GCM last
read or wrote and this GCM has kept nothing of another's.

**An older GCM does not merge, and a mark says so.** An older GCM writes its whole list, and
in `[options]` only the names it knows. Every plain save therefore writes one more line there,
`merged-saves`, with a random value, which an older GCM's save leaves out: measured with v2.3.0's
own code, which starts from a file that has the line and drops it as it saves. A file that lacks
the mark, or holds another than this GCM read or wrote, was last written by an older GCM, which
has dropped whatever a GCM that merges saved since this one started. The merge then starts from
this GCM's load and not from its last save, so that everything changed here since the load counts
as changed here, and it does not delete what the file lacks: an option this GCM knows, or a whole
record, that it holds and the file lacks, is written from this GCM. What the older GCM added or
changed stays, and so does a record it edited that this GCM deleted; one deleted here that the
file holds as it was at the load stays deleted, and an option the older GCM leaves out because it
does not know it is no edit. So a newer GCM that saves after an older one keeps all it holds,
as it did where it wrote its whole list, and keeps more besides. A merging save writes the mark
only if the file had it. The first GCM to save after an older one cannot know what the older
one dropped of a third GCM's, and the third puts that back itself, which it does only while the
mark is missing or another: a mark written again at once would hide the older GCM's save from
it.

**A save reads, merges and writes under one lock**: `flock` on the configuration folder, so
that no file is made beside `gcm.conf`. It is asked for up to 2 s, and then the save goes on
without it, as it does where the file system has no `flock`: a stopped GCM must not freeze
another. `gcm.conf`'s format does not change.

**What a load makes up is saved at once.** An id for a host without one, a new id for one
that repeats, folders for a file from before there were any, and snippets from the custom
commands of `[shortcuts]` are random. Two GCMs started from one such file would make up
different ones, and a merge would write every host twice. So a load that made up any saves
that at the start. If the file changed since the load, the load is made again and nothing
is merged, as no change is yet anybody's. After three tries GCM goes on without the save.

## Rationale

Two other ways to share the file were open, and both undo #7. A single GCM at a time is the
end of running it twice. A lock held for the whole session, so that the second GCM could
read and not write, makes the second a window whose changes are lost, and a GCM left
stopped keeps every other from saving. A merge costs nothing where one GCM runs, and where
two do, it costs a read and a comparison at the moment of a save, under a lock held for
milliseconds.

The merge is by record id and by option, not by text. Hosts are written as `[host N]`, `N`
counting from 1 at every save, so two GCMs that each add a host name the same section for
different hosts, and a merge of the text would take every host after it for a change. The ids
(ADR-0001, ADR-0002) are what make the same host the same in both.

The mark's value is random because a fixed one cannot tell an older GCM's save from none. With
`True`, a GCM that starts after the older one closed and saves writes the mark again, and the
GCM that saved before the older one closed finds it, and takes what the older one dropped, its
own last save included, for deleted by that GCM. A random value written whenever a plain save
finds none is another from the one it read or wrote, and it merges from its load.

`base` moves only for an option this save wrote. One kept from `theirs` keeps its old base:
else the next save would find `ours == ours0` and `theirs == base`, and write the old value
back over what this one kept. `base` and `ours0` move only once the write has worked, so a
save that fails changes neither the file nor what this GCM takes the file to be.

`theirs` and `base` are read with the load's own readers, and none of the load's repairs, so a
value of the file is compared as a value of the file. Two sets of changes can make what no
single GCM writes: two folders of one path, two hosts of one name in a folder, a folder put
under one that is under it. The load repairs each as it does a file merged by hand, and the
tests read the merge's results back through it.

### Rejected

**A lock for the whole session, or one GCM at a time.** Above.

**A three-way merge of the text.** Above: every host after the one added moves.

**Merging with no `base`, from the two lists alone.** It cannot tell a host deleted here from
one added there.

## What it does not do

- **A GCM's window does not show what another added** until it is started again. The merge
  keeps the host in the file, and the other GCM's list is not changed under its tree.
- **A GCM does not read the key file again** under the lock. Another GCM may have made a new
  key since this one started; its passwords are still written with the key this one holds.
- **An older GCM writes its whole list.** It does not merge, so where it saves last, a host a
  newer GCM added since it started is gone from the file, until that GCM saves again and puts it
  back. Where the newer GCM saves after it, what the newer one holds is in the file, and what
  the older one added or changed stays, but a host the older one deleted comes back, as it did
  where the newer one wrote its whole list. A GCM from before 2.0.0 has no host ids, so a newer
  GCM that finds such a file writes its list over it, as it did. An older GCM also leaves out an
  option it does not know, `tab-color` for v2.1.1, which a newer GCM that saves after puts back.
- **A deletion goes between two GCMs once less** where one of them started from a file with no
  mark, and finds one that another wrote: it merges from its load, as after an older GCM, so a
  host the other deleted comes back where this one holds it. From then on both have the mark.
- **Two starts at once from a file that needs ids** can each make up ids and save them. The
  second finds the file changed and loads it again, up to three times, and then goes on
  without saving what it made up.
- **An edit and a deletion are not both kept.** The edit wins: a host deleted in one GCM and
  edited in the other stays, as the other wrote it. `position` and `group` do not count as an
  edit, as moving one host renumbers its neighbours.
- **The same field changed in both** keeps the value of the later save.

## Related Issues

- Issue #612: two GCMs running at once overwrite each other's saved hosts
- Issue #668: a save drops options GCM does not know
- Issue #7: GCM can run more than once

## Related Documentation

- [ADR-0001: A stable id on every host record](0001-a-stable-id-on-every-host-record.md)
- [ADR-0002: Folders are records, not a path string](0002-folders-are-records-not-a-path-string.md)
- [Hosts and folders: two GCMs at once](../HOSTS-AND-FOLDERS.md)

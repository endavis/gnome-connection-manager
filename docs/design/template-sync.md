---
title: "Template Files and Syncs"
description: "Where each file of pyproject-template stands in GCM, the record and the ids that hold it to the tree, the order of a sync, and what was measured and rejected"
audience:
  - contributors
tags:
  - gcm
  - gcm-dev
  - design
---

# Template Files and Syncs

Design notes for the record of what GCM does with the files of pyproject-template:
`.config/pyproject_template/differences.toml`, the ids in `.config/pyproject_template/template-blobs.toml`
that hold it to the tree, `tests/test_template_record.py`, and `doit template_record`, which is
`tools/template_record.py`. They say why each choice was made, what was measured and what was
rejected (#633).

## Where each file stands

Each file the template has at the commit `.config/pyproject_template/settings.toml` records,
configured with GCM's values as `manage.py check` configures it, is in exactly one place:

- **Unchanged here.** GCM's file is the template's, line endings aside.
- **Excluded** in `.config/pyproject_template/sync-exclude.toml`: GCM does not want the file, and
  `manage.py check` leaves it out of its report.
- **`[[own]]`** in `.config/pyproject_template/differences.toml`: GCM has its own version. `files`
  lists exact paths, no globs, `differs` says what differs and `why` the reason. A reason nobody has
  found is written as `No reason found:` and what is known, never made up.
- **`[[absent]]`** in the same file: GCM does not have the file, and a later sync may take it. The
  first sync (#324) left such files out of its scope without excluding them, so that a later one
  can take them, and an exclusion would hide whatever the template changes in them afterwards.

A file in two places, an entry for a file the template does not have at that commit, one for a
file that is excluded, one under `[[own]]` for a file that is gone or the template's again, one
under `[[absent]]` for a file that is here, and a file changed here and in no place are each a
failure of the test, told as a kind of its own.

## The order of a sync

Step 8 of the vendored `template-sync` skill, `.claude/skills/template-sync/SKILL.md`, runs
`doit code_check` before its Step 9 marks the sync, and `.config/pyproject_template/settings.toml`
gets the new commit only then. Until then the ids are the old commit's, so every file taken from the
new template differs from them and is in no entry: the test fails in the middle of every sync, and
that order is the reason. The skill is vendored, so a fix of its order would go upstream, by
`report-template-bug`. What works until then:

1. Read the record and `.config/pyproject_template/sync-exclude.toml`, then follow Steps 1 to 7. An
   entry or an exclusion may be hiding a change that is now wanted, as Step 4 says of the
   exclusions.
2. Do Step 8's re-run of the drift check while the old commit is still the recorded one. Once the
   sync is marked, a check of that commit compares the template with itself, and lists none of what
   it changed.
3. Mark the sync, Step 9: `uv run python tools/pyproject_template/manage.py --yes sync`.
4. Run `uv run doit template_record`, which needs the network. It writes the ids of the new commit
   and lists what the record lacks and what no longer holds in it: a file taken whole needs nothing,
   one that still differs needs an entry, and an entry for a file that no longer differs goes.
   Correct the record until the task passes.
5. Only then run Step 8's `uv run doit code_check`, and go on to Step 10.

The record is data, not a test, so correcting it is not what Step 8 forbids, editing a test to make
it pass. `.config/pyproject_template/settings.toml` is part of the branch, so a sync abandoned after
its mark is abandoned with it.

## Changing a vendored file between syncs

A fault in a vendored tool or skill goes upstream, by `report-template-bug`, and the file stays as
it is until the fix comes with a sync. A vendored file that is GCM's to change, a workflow, a
document or `AGENTS.md`, gets an `[[own]]` entry in the same change, saying what differs and why,
or `test_the_record_holds_to_the_tree` fails; and a file of the template that GCM decides not to
take goes under `[[absent]]` or in `.config/pyproject_template/sync-exclude.toml`. A sync reads an
entry to merge the difference or to drop it, so it is written for a reader who has only the diff.

The first mutant accepted in `.config/mutation-accepted.toml` needs an entry as well. That file is
the template's today, a skeleton with its own example, and adding to it makes it differ.

## How the test knows

The ids are the git blob id of each file of the template at the recorded commit, configured with
GCM's values. `doit template_record` downloads the archive into a folder of its own outside the
tree, configures a copy as `manage.py check` does, through `three_way.prepare_trees`, and lists the
files through `three_way.classify`, given a project folder that does not exist: every file the check
compares is then listed, and no list of what it skips is copied here. Line endings are folded as the
check folds them, and binary data is not. The ids hold every such file, the excluded ones too, so
that a deleted exclusion is noticed. The file has no time in it, so two runs write the same bytes.
`tests/test_template_record.py` then compares the tree with the ids and the record, with no
network.

GCM's side is never pinned. A file under `[[own]]` only has to differ from the template's, so a
later edit to `AGENTS.md`, `pyproject.toml` or `tests/conftest.py`, which other branches make, breaks
nothing. What the test cannot see is whether an entry still describes how a file differs: that is
read when the file changes.

What else it settles:

- **Four exclusions never matched.** Each is written against the template's own path, where the
  package is `package_name`, and `three_way.classify` matches it against the configured path, in
  `src/gnome_connection_manager/`, so the check still lists those files
  (endavis/pyproject-template#1517). `is_excluded` tries both paths.
- **The values come from GCM's files, bar one.** The name, description, first author and repository
  URL in `pyproject.toml`, and the project name that `mkdocs.yml` holds, replace the template's
  placeholders in the copy. Change one of them, and run the task. The security address is
  `maintainer_email` in `.config/pyproject_template/configured.toml`, because the check reads it
  off `.github/SECURITY.md` otherwise, and that page has no address (#627). Measured on a scratch
  copy of the tree with the address gone from the page: without the file the value falls to the
  first maintainer's address in `pyproject.toml`, a noreply address, the configured copies of
  `.github/SECURITY.md` and `.github/CODE_OF_CONDUCT.md` carry it, and `doit template_record`
  rewrites the ids of those two files and no others. With the file it is the template's own
  placeholder, `security@example.com`, as GCM has no address to put there, and no id changes. A
  file holding that one value is enough, as every other is still read from GCM's files.
  `tests/test_template_record.py` holds the pin.
- **The executable bit is not compared.** `tools/pyproject_template/manage.py` has it in the
  template and not here, and an id says nothing of it.
- **A folder or a link where the template has a file counts as no file.** It is not followed, so an
  id is never that of something outside the tree.
- **The download is not in `tmp/`.** `tmp/extracted` is what a sync in progress uses, and a file left
  in a worktree's `tmp/` keeps the worktree (#332), so the folder is a `tempfile` one, removed on
  every way out.
- **The vendored suite is imported inside `run`.** `tools/pyproject_template/` puts its folder at
  the front of `sys.path` and imports its own modules by bare name, so `three_way` and `utils` stay
  in `sys.modules` beside the `tools.pyproject_template` ones, two copies of each. The test file
  puts `sys.path` and those modules back after each test, as no other test of an xdist worker
  should see them, and takes `classify` and `Group` from the same copy.

## What was measured

On a scratch copy of the tree with files of its own added to `.config/pyproject_template/`, the
template's tools were run, and the sha256 of each file taken before and after:

- `manage.py --yes check` changed nothing, and listed none of the extra files.
- `manage.py --yes sync` rewrote `.config/pyproject_template/settings.toml` whole, with the
  `[template]` table alone, and changed nothing else.
- `cleanup` in both modes changed `.config/pyproject_template/sync-exclude.toml` alone, adding to
  its `exclude` array the paths it deleted.

The extra files survived all of it. `ALL_TEMPLATE_DIRS` in `tools/pyproject_template/cleanup.py`
leaves the folder out on purpose (endavis/pyproject-template#1406), and `three_way` never reports a
file in it. `tests/test_template_record.py` runs `write_template_state`, which `sync` records the
commit through, and `cleanup_template_files` in both modes, and lists a template that has a file
there with `three_way.classify`, so a change of theirs that touches the record or the ids fails a
test. `check` is not run there, as it needs the network. A key of the record inside
`.config/pyproject_template/settings.toml` would not have survived a sync, so the record and the ids
are files of their own.

## What was rejected

- **Pinning GCM's side** of each differing file, with its id in the record. Every branch that edits
  `AGENTS.md`, `pyproject.toml` or `tests/conftest.py` would then break the test, and each entry
  would need rewriting by whoever did.
- **Globs in `files`.** An entry could then not be stale for one file of it.
- **A key in `.config/pyproject_template/settings.toml`**, for the reason above.
- **The network in the test.** The template is on GitHub, so the test would need it, and a test
  that fails offline is not one a sync can run to find what it broke.
- **Excluding the files GCM has not taken.** An exclusion hides later changes to them, and it says
  GCM does not want a file that it has only not taken yet.

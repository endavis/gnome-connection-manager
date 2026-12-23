---
title: "Translations and the Spanish Catalog"
description: "Why the msgids are English, what glibc, Python's gettext and GtkBuilder were measured to do, how tests/test_i18n.py reads the catalogs, and the Spanish catalog's style rules"
audience:
  - contributors
tags:
  - gcm
  - gcm-dev
  - design
---

# Translations and the Spanish Catalog

Design notes for GCM's translations: the catalogs under `lang/`, which translate the messages
of `src/gnome_connection_manager/app.py` and `data/ui/gnome-connection-manager.glade`; the
checks in `tests/test_i18n.py`; the Spanish catalog, `lang/es_ES.po`; and three decisions
that came together: a locale that is not UTF-8 (#618), the file dialogs' buttons (#619) and
what GCM says before its window opens (#639). They say why each choice was made, what was
measured and with which versions, and what was rejected. The decision that the msgids are
English is
[ADR-0003](../decisions/0003-the-msgids-are-english-and-spanish-is-a-catalog.md). The rules
every change follows stay in `AGENTS.md`, and these notes were moved here from it (#430).

## English msgids

The msgids are English (ADR-0003, #390): a msgid is the text an English reader sees, and
English has no catalog. A locale GCM has no catalog for -- `C`, `C.UTF-8`, a language it
lacks -- shows the msgids, from Python's `gettext` and from glibc, which translates the
glade file's texts, alike, with no fallback code. Measured with glibc 2.39: glibc ignores
`LANGUAGE` while `LC_MESSAGES` is `C` or `C.UTF-8`, and Python's `gettext` stops at `C`,
so under `C.UTF-8` neither half reads a catalog, and the Spanish msgids showed. Python's
half read `LANGUAGE=de` there, so `LANG=C.UTF-8 LANGUAGE=de` mixed the two (#395). Now
`bindtextdomain` installs `NullTranslations` under a `C` or `POSIX` messages locale, and
every window is English; the cost is that `LANGUAGE` picks no language under `C.UTF-8`. Rewording
an English message re-keys it: change the msgid in the code or the glade file and in
every catalog, or its translations are lost, and the entry left behind fails
`test_no_catalog_keeps_an_entry_nothing_uses`. GCM was written in Spanish, and
`lang/es_ES.po` is that Spanish, corrected, with the messages written since (#391).

- `test_no_message_is_spanish` keeps every msgid in use English. It is a heuristic --
  accents, function words and the words the Spanish msgids used -- so a Spanish word it
  does not know passes, and review is the rest of it.
- `test_gcm_shows_english_where_it_reads_no_catalog` starts GCM as it starts itself with
  no locale set, and under `C.UTF-8` and `en_US.UTF-8`, each with and without
  `LANGUAGE=nl`, and reads every text the main window, Preferences and the dialog Add
  Host opens draw, and the two buttons of each of the three file dialogs (#619) and of the
  dialog that asks for a text (#661).

## The Spanish catalog

The Spanish catalog is `lang/es_ES.po` (#391). Its language is `es`, which `es_ES`,
`es_MX` and `es_CL` all read: measured with GTK drawing the windows under each, an `es_*`
locale with no catalog of its own finds `es`. 159 of its messages are the original
author's Spanish, from the msgids #390 rewrote, and 180 were written in #391; the
catalog's header says so.

### Its words

The older text stands where it is correct Spanish. It changed for orthography
(`Archivo no válido`, `solo` without a tilde), an opening `¿`, sentence case, a GNOME
term where it borrowed English (`búfer`, `registro`, `ratón`, `contraseña`, `activar`),
one word for one concept, and meaning that follows the English msgid. Kept on purpose:
`host`; the author's Latin American `agregar`, `ingrese` and `presione`, where GNOME's
Spain-leaning Spanish says `añadir`, `introduzca` and `pulse`; `fragmento` for a
snippet, as GNOME's `recorte` reads as clippings beside Copy and Paste; `por defecto`,
`Atajo`, `Fuente`, `Limpiar` and `Reiniciar y limpiar`; `Eliminar` for both Remove and
Delete; and `administrador` for a manager, where GNOME's Spanish says `gestor`. `Usted`
for sentences, the infinitive for commands, menu items and checkboxes. A word is checked
against GNOME's Spanish by unpacking Ubuntu's `language-pack-gnome-es-base`
(`apt-get download`, then `dpkg-deb -x`) and reading the catalogs in its
`locale-langpack/es/LC_MESSAGES/*.mo` with `gettext`.

### Placeholders and assembled messages

A positional `{}` keeps the English order: the code fills them in that order, and only a
reader can tell a swapped pair, as the mount messages risk. A message the code builds
from two or three msgids, such as `There are` and `open consoles, exit anyway?`, is read
assembled, not as fragments. The English edge stays: a colon, a trailing space, an
ellipsis. The Backspace and Delete combos keep their tabs and bracketed text.

### Messages spelled alike in both languages

`SAME_IN_SPANISH` in `tests/test_i18n.py` lists the messages spelled alike in both
languages (`Host`, `SSH`, `General` and the rest). `test_no_spanish_message_is_left_in_english`
fails on any other translation that reads as its msgid, bar case and access key, which
every check above passes and which shows English; `test_the_list_of_messages_spelled_alike_in_spanish_is_true`
fails on an entry since translated. A correct Spanish word that equals an English msgid
goes on the list with its reason beside it, not a worse word in its place.

### Questions

A question opens with `¿`, which `test_every_spanish_question_opens_with_an_inverted_mark`
holds the catalog to. The code closes three with ` [name]?`, so their translations open
and do not close: `Delete folder`, `Do you really want to remove host` and `Do you
really want to remove all hosts in group`. `Close console` is a fourth, and is a menu
label too, so it cannot open with one; the question needs a msgid of its own, which
changes `app.py` and every catalog, and is left for a follow-up.

### The scenario that reads the Spanish

`test_gcm_shows_spanish_where_it_reads_the_catalog` starts GCM and reads every text the
main window, Preferences and the host dialog draw, under `LANG=en_US.UTF-8
LANGUAGE=es`, the stand-in #359 measured, and under `LANG=es_CL.UTF-8`, a real Spanish
locale. To measure by hand use either: under `C.UTF-8` glibc ignores `LANGUAGE`. It reads
the buttons of the three file dialogs (#619) and of the dialog that asks for a text (#661)
too. Each case builds its locale in the test's folder with `localedef --no-archive` and
`LOCPATH`, since a machine may have neither generated and CI fails a skipped test. Both
scenarios leave out GTK's stock buttons, the `gtk-add` and `gtk-delete` of the host dialog's
port forwarding page, whose text is GTK's own catalog's and stays English on a machine
without GTK's Spanish.

## Every message translated

Every message GCM shows is translated in every catalog, and `tests/test_i18n.py` holds
each to it (#359). A message added to the code or the glade comes with its translation
in every catalog. An empty `msgstr` shows the English msgid, which is how each catalog
came to leave about 200 untranslated.

- A translation keeps its msgid's placeholders by name, its underscores, its markup,
  its newlines and its tabs.
- In the menu bar and in the application menu, listed in the test's `MENUS`, each
  label's access key is its own, in every catalog and in English, whose labels are the
  msgids. The menu bar's Hosts is `H_osts`, since `_Help` has H: measured with real input,
  two labels with one key opened their menus by turns (#382). Korean writes a key as
  GNOME's Korean does, `파일(_F)`.
- The two buttons of each file dialog (#619), and of `EntryDialog`, which asks for a text or
  a password (#661), listed in `DIALOG_BUTTONS` beside `MENUS`, are held to the same: in
  each dialog the two keys differ, Cancel's from Open's, Save's or OK's, in every catalog and
  in English. A message that names `key_file` keeps it as written, underscore and all, as
  `GCM_PASSWORD` is kept: the test's `_UNDERSCORED_NAMES` lists both, as names and not access
  keys (#639).
- The test reads `_()` in either quote, since a message inside an f-string takes the
  other quote, `f"{_('Invalid file')}: {e}"`, unless it holds an apostrophe, as
  `_("Can't open file for writing")` does, which Python 3.12 allows in double quotes
  there. It reads a glade text as GtkBuilder looks it up, edge spaces included.
  Measured with a catalog holding both forms of a label that ends in a space,
  GtkBuilder showed the spaced form's translation.
- A catalog keeps no entry that nothing uses, bar `translator-credits`, which names its
  translators.
- A `msgstr` that is its own msgid passes msgfmt and the test alike, and shows English.
  Korean held nine and Polish one, found by asking `gettext` which messages in use come
  back as their msgids.

## A locale that is not UTF-8 (#618)

glibc, which translates the glade file's texts for GtkBuilder, gives each back in the
locale's own encoding unless the domain is bound to a codeset, and GtkBuilder takes only
UTF-8. Under `de_DE.ISO-8859-1` a label with an umlaut was invalid text, and the host dialog
raised. `bindtextdomain` in `app.py` now calls `locale.bind_textdomain_codeset(app_name,
"UTF-8")` beside `locale.bindtextdomain`.

Measured on 718aa8c (GTK 3.24.52, Python 3.14.4, glibc 2.43) on an Xvfb of its own, with
locales built by `localedef --no-archive` as the Spanish scenario builds its own. The
scenario starts GCM as `main()` does, opens Preferences and Add Host through their actions,
and reads every text the windows draw:

| locale | exit | `Invalid UTF-8` warnings | what raised |
|---|---|---|---|
| `de_DE.UTF-8` | 0 | 0 | |
| `de_DE.ISO-8859-1` | 1 | 7 | `UnicodeDecodeError`, byte 0xfc |
| `ru_RU.KOI8-R` | 1 | 26 | `UnicodeDecodeError`, byte 0xec |
| `ko_KR.EUC-KR` | 1 | 27 | `UnicodeDecodeError`, byte 0xb7 |

Each exception came from `split_hint_column`, in `Whost.new`: the Add Host dialog did not
open. With the call all three locales exit 0, with no warning and no traceback, and the JSON
of every text the three windows draw is byte for byte the UTF-8 locale's of the same
language.

- There is no guard for the call's absence. `locale.bind_textdomain_codeset` is in the
  module on Python 3.12.3, 3.12.16, 3.13.18, 3.14.4 and 3.15.2, raises no warning under
  `-W error`, and returns None before a bind and `UTF-8` after it. It binds the one domain it
  is given.
- So GTK's own domain and Python's `gettext` are not touched, which was measured by hand
  with Ubuntu's `language-pack-gnome-de-base` unpacked and its `gtk30` catalog bound after
  GTK started, under `de_DE.UTF-8` and `de_DE.ISO-8859-1`, with the call and without. GTK's
  domain reports UTF-8 throughout, as GTK binds it itself. A message box's buttons
  (`Abbrechen`, `OK`), the stock labels and the file chooser's texts read the same in all
  four runs, and so do Python's `gettext` (`Hinzufügen`, `Ungültige Datei`), which returns
  `str`. CI has no GTK catalog, so no test can show this half.
- `test_gcm_draws_in_a_locale_that_is_not_utf8_what_it_draws_in_utf8` is the test: the
  scenario under each legacy locale and its UTF-8 sibling, which must exit 0, warn of no
  `Invalid UTF-8` and draw the same windows, menus and file dialogs, with the catalog's
  `Add`, which is not ASCII in any of the three, among them. It prints its JSON as ASCII, so
  that a locale's encoding cannot break it, and reads the child's output as UTF-8 with what
  is not valid replaced, since the child's stderr is in the locale's own encoding.

## The buttons of a file dialog (#619)

The file dialogs are Import Servers, Export Servers, Save Buffer and the host dialog's
Browse, which calls `show_open_dialog` as Import does. Their buttons were `_Cancel`, and
`document-open` or `document-save`. GTK translates a label given to `add_button` only when
it is a stock id. Measured under `de_DE.UTF-8` with GTK's German catalog bound, the rest of
each dialog was German (`Zuletzt verwendet`, `Größe`), Cancel drew `Cancel`, and the other
button drew `document-open` or `document-save`, which are icon names and not stock ids.

| `add_button(...)` | drawn under German | image |
|---|---|---|
| `gtk-cancel`, `gtk-save`, `gtk-open` | `Abbrechen`, `Speichern`, `Öffnen` | one on each where `gtk-button-images` is on, which `Wmain.__init__` sets |
| `_Cancel`, `_Save` | `Cancel`, `Save` | none |

Decision: the three buttons come from **GCM's catalog**, `_("_Cancel")`, `_("_Open")` and
`_("_Save")`, through `add_file_dialog_buttons`, which `show_open_dialog` and
`Wmain.save_text_to_file` both call. The alternative is GTK's stock ids, which draw the
desktop's language wherever GTK has a catalog, a language GCM has none for included.
Weighed on purpose, and against it:

1. `Wmain.__init__` turns `gtk-button-images` on, and a stock button then draws an icon:
   measured, a red cross on Cancel and a disk on Save, a change of look nobody asked for. A
   plain label draws none.
2. Stock ids are deprecated since GTK 3.10.
3. A test cannot show the language. CI has no GTK catalog but English, which is why the
   scenario tests leave stock buttons out, so a stock button reads `Save` there under any
   locale. With GCM's catalog the test reads `Abbrechen` and `Guardar` from the real dialog.
4. These are buttons GCM adds, so they are GCM's messages, as the glade's `OK`, `Cancel` and
   `Close` are, and every message GCM shows is translated in every catalog.
5. The cost: a language GCM has no catalog for keeps English buttons, as it does for every
   other text of GCM's own, Preferences' `OK` and `Cancel` included (ADR-0003), and three
   msgids go into eight catalogs.

The words are each catalog's own where it has them: `Cancel`, `Open` and `Save as` are
msgids in every catalog, so GCM's Cancel reads alike wherever it is drawn. They are GTK's own
words in de, es, fr, it, ko and pl, with three access keys in each language that differ.
Two differ from the language pack GTK ships: Russian says `Отмена` where GTK's stock label
is `Отменить`, and puts Save's key on its first letter, `_Сохранить`, where GTK puts it on
`х`; and Portuguese says `Salvar` where the pack is Portugal's and says `Guardar`, as GCM's
`pt` catalog is Brazilian.

The test: the scenario that starts GCM also opens the three file dialogs as the code does,
builds the dialog that asks for a text (#661), and reads each one's Cancel and accept
button, as the label given and the text drawn. The English scenarios and the one under
`C.UTF-8` with `LANGUAGE=de` expect the msgids, the Spanish ones the Spanish catalog's text,
and the legacy-locale one what its UTF-8 sibling draws. A source rule holds all of `app.py`
to no button text without `_()`, an icon name among them and a stock id aside, however it is
given: written in the call, in either arm of a conditional, through a name, which is how
`show_open_dialog` gave it, or in a row that a loop unpacks, as `BufferViewer` makes its
buttons. It reads `add_button`, `add_buttons`, `set_label`, the two constructors
`new_with_label` and `new_with_mnemonic`, and the `label=` of each `Gtk` class whose name
ends in `Button`, and it is held to the sources it must and must not flag, as the rule of
`tests/test_dialog_parents.py` is. Widened from icon names (#661), it found the three
buttons that drew English in every language: `EntryDialog`'s `_OK` and `_Cancel`, and the
`_Cancel` of Save Transcript's progress, which are `_("_OK")` and `_("_Cancel")` now.

## What GCM says before its window opens (#639)

`bindtextdomain(domain_name, locale_dir)` runs at the module level of `app.py`, when it is
imported, so everything `main()` and `Wmain.__init__` do runs after the catalog is bound.
What the module does before that cannot translate. Everything `app.py`,
`src/gnome_connection_manager/main.py`, `src/gnome_connection_manager/__main__.py` and
`src/gnome_connection_manager/utils/wslg.py` show or print before the window appears:

| Where | Text | Shown through | Catalog bound | Decision |
|---|---|---|---|---|
| `app.py` import, no `gi` | "python3-gi required: ..." | `logger.critical`, then `sys.exit(1)` | no | a log line, stays English |
| `app.py` import, `assert` on `HOME` (twice) | "FATAL: Could not determine / locate home directory ..." | `AssertionError` | no | stays: raised before `bindtextdomain`, and an assertion is no message |
| `require_expect` | "You must install expect" | `Gtk.MessageDialog` with a display, stderr without | yes | translated |
| `require_expect` | "Install it with: sudo apt install expect" | stderr only | yes | the sentence is translated, the command is not: it is `EXPECT_INSTALL_COMMAND` |
| `require_config_dir` | its message | dialog or stderr | yes | already `_()` |
| `require_config_dir` | path and `OSError` text | the dialog's detail | yes | no GCM text; the `OSError` text is libc's, in the locale |
| `require_readable_config` | its message and "Nothing has been changed ..." | dialog or stderr | yes | already `_()` |
| `require_readable_config` | `UnreadableError`'s text: path, line, the parser's words | the dialog's detail | yes | stays: a technical detail from `configfile` and `configparser`, not from the four files |
| `main()` | WSLg's notice | `print(_(notice), file=sys.stderr)` | yes | already translated: `src/gnome_connection_manager/utils/wslg.py` marks it with `N_`, which `main()` translates where it prints |
| `Wmain.__init__`, `load_encryption_key` | "Error trying to open key_file: {error}" | `msgbox`, before the window is shown | yes | translated |
| `Wmain.__init__`, `initialise_encyption_key` | "Error initialising key_file: {error}" | `msgbox` | yes | translated |
| `Wmain.update_visual` | "System doesn't support transparency" | `sys.stderr.write`, at start-up, from `Wmain.__init__`, when there is no compositor, and from `Wmain.on_composited_changed` as one stops (#660) | yes | translated: it says why Preferences' Transparency does nothing, and goes out as the WSLg notice does, not through `logger` |
| `require_config_dir` | `logger.debug` of the directory chosen | log | yes | a log line, stays English |
| `main.py`, `__main__.py` | nothing is printed | | | nothing to do |

`Wmain.on_tab_scroll`'s `[D] on_tab_scroll: ...` line is a debug line for a log, and is not
shown before the window. The five texts now wrapped are `You must install expect`, its
advice `Install it with: {}`, `Error trying to open key_file`, `Error initialising
key_file` and `System doesn't support transparency`. A msgid keeps `key_file` as written,
as `GCM_PASSWORD` is kept, and the command is filled into the advice, so that no catalog
holds it.

The tests, in `tests/test_i18n.py`:

- `untranslated_texts` is a function of a source, and fails on a string literal that
  reaches a message box or stderr without `_()`: in the functions of `STARTUP_FUNCTIONS`
  for `app.py`, and in any call of the other three files. It follows a name to what it was
  assigned, in the function and then at the module level, and reads either arm of a
  conditional and an f-string's parts bar their format specs. Only `_` translates: `N_`
  gives the English text back. `NOT_TEXT` names the one constant it does not follow,
  `EXPECT_INSTALL_COMMAND`, with the reason, and a field read, `CONFIG_DIRECTORY.path`, is
  not followed either: following it reached `os.getenv("HOME")`, a variable's name.
- `test_every_write_to_stderr_is_in_a_checked_function` holds every write to stderr to
  `STARTUP_FUNCTIONS` or to `STDERR_FOR_A_LOG`, which is kept exact as `EXEMPT` is in
  `tests/test_dialog_parents.py`. So a new one is read by a person, who translates it or
  lists it with the reason it is for a log.
- Behaviour tests set the German catalog as `app_module._` and read the expected text from
  `lang/de_DE.po`: `require_expect` on stderr and in a dialog, the two key-file messages,
  and `Wmain.update_visual`. They are in `tests/test_package.py`, `tests/test_encryption.py`
  and `tests/test_wmain.py`, which `tests/test_mutmut_config.py` requires in the mutmut
  selection. `tests/test_i18n.py` takes no `app_module` and imports nothing of the package,
  so it needs no place there: its rules read `app.py` as text.

## A catalog in a rebase

Resolve a conflict in a catalog entry by entry, never by keeping both blocks between the
markers. Git keeps the lines both sides share at the start and the end of a conflict
outside its markers. Where both sides had added an entry whose `msgstr` is `""`, the
conflict held the two msgids alone, above one `msgstr ""`, so the joined file held a
msgid with no `msgstr`, and `msgfmt --check` refused it: `missing 'msgstr' section`.
With both entries translated, the conflict held each whole, and the joined file passed.
Measured on 2026-11-11 (#495) in a clone, where two branches each added an entry at the
end of `lang/es_ES.po` and one was rebased onto the other.

A message added in the code comes with its translation in every catalog, so two commits
that each add one may conflict in every catalog. For each catalog in conflict, start
from HEAD's, which in a rebase is the branch being rebased onto with the commits replayed
so far, and apply what the commit being replayed changed over its parent, entry by entry:
the entries it added, changed and removed. Then compile and check:

```bash
git diff --name-only --diff-filter=U -- lang/        # the catalogs in conflict
git diff REBASE_HEAD^ REBASE_HEAD -- lang/es_ES.po    # what the replayed commit changed in one
uv run doit lang_compile
msgfmt --check -o /dev/null lang/es_ES.po             # for each catalog in conflict
```

`doit lang_compile` fails while a catalog still holds conflict markers, as msgfmt refuses
them, and not because another file is unmerged: with `README.md` unmerged and the
catalog resolved and staged, it compiled every catalog. Where `tools/build_mo.py`
compiles in msgfmt's place, a catalog with markers was not tried.

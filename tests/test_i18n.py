"""Every user-visible string is English, and has an entry in every catalog.

The msgids are English (ADR-0003, #390), so a locale GCM has no catalog for -- `C`,
`C.UTF-8`, a language it lacks -- shows them as they are, in the Python messages and in the
glade file's texts alike. That holds only while no msgid is Spanish, which is what
`test_no_message_is_spanish` keeps. A message with no entry in a catalog shows in English
there, and is untranslated: that is what the other tests here keep out.

The last sections hold three more things to the sources and to real GTK: the scenario that
starts GCM under a locale that is not UTF-8 draws what the UTF-8 locale draws (#618); no
button's text in `app.py` is a literal nobody translated, an icon name among them, and the
buttons of the file dialogs and of the dialog that asks for a text are GCM's own translated
labels (#619, #661); and no message shown before the window opens, or written to stderr, is
English text nobody translated (#639). The two source rules are functions of a source, held
to the sources they must and must not flag as `tests/test_dialog_parents.py` holds its rule.
Nothing here imports the package or takes `app_module`, so `tests/test_mutmut_config.py`
does not ask for this file in the mutmut selection: the rules read `app.py` as text.
"""

from __future__ import annotations

import ast
import gettext
import json
import os
import re
import string
import subprocess
from pathlib import Path
from xml.etree import ElementTree

import pytest

from tests.scenario import glib_complaints, run_script
from tests.test_dialog_parents import Calls, Finding, gtk_attribute

REPO = Path(__file__).resolve().parents[1]
PACKAGE = REPO / "src" / "gnome_connection_manager"
APP = PACKAGE / "app.py"
# The modules that hold user-visible strings. A connection type marks its messages with
# N_ where it is defined, and app.py translates them where it shows them (#228). So does
# `host_from_dialog` for the two checks of its own (#630).
SOURCES = (
    APP,
    PACKAGE / "utils" / "connections.py",
    PACKAGE / "utils" / "hosts.py",
    PACKAGE / "utils" / "wslg.py",
)
PO_DIR = REPO / "lang"

# A literal in either quote. Five messages sit in single quotes inside f-strings, such as
# f"{_('Invalid file')}: {e}", and a pattern that took double quotes alone never saw
# them: measured, it found 265 messages where an AST walk of the sources finds 270 (#359).
_GETTEXT_CALL = re.compile(r"""_\(\s*("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')\s*\)""")

# Whether a msgid is Spanish. The msgids were Spanish until #390, and a Spanish one shows
# to everyone whose locale has no catalog, `C` and `C.UTF-8` among them. Accents alone do
# not answer that: "Permitir que las aplicaciones escriban en el portapapeles (OSC 52)"
# carried none, so it reached the preferences dialog untranslated with these checks passing
# (#90). Function words settle it, but only ones that are not also ordinary English: `no`,
# `con`, `sin`, `de`, `un` and `al` all appear in English UI text, and including `no`
# flagged "No open consoles".
#
# That caught fewer than half of the Spanish msgids #390 replaced: "Agregar", "Puerto Local"
# and "Siempre" carry no accent and no function word. The longer list is the words of those
# msgids that no English msgid uses, of four letters or more and not English words
# themselves (`active`, `anterior`, `central`, `final`, `mouse` and `todo` are), and with it
# all but two were caught: "Hay" and "Ver buffer", made of shorter words. A Spanish word in
# neither list still passes, so review is the rest of this guard.
_SPANISH = re.compile(
    r"[áéíóúñü¿¡]"
    r"|\b(el|los|las|una|del|para|por|que|su|desde|hasta|todos|esta|este"
    r"|abiertas|abra|abrir|acción|activar|actualizaciones|actualizar|agente|agregar"
    r"|alternas|ancho|anexar|aplicaciones|archivo|asignado|atajo|atajos|atencion|atención"
    r"|autenticación|blanco|botón|buscar|campana|campos|cerrar|clave|clonar|colores"
    r"|comando|comandos|como|compresión|comprobar|conectar|configuracion|confirma"
    r"|confirmar|consola|consolas|contiene|continuar|contraer|copiar|crear|crudo|cuando"
    r"|debe|defecto|dejar|derecho|desactiva|descripcion|descripción|desea|deshabilitar"
    r"|detiene|dinámica|dinámico|direccion|donar|duplicar|editar|eliminar|entrada|enviar"
    r"|errores|escriban|escritura|existe|existente|expandir|exportar|fijo|fondo"
    r"|formato|franjas|fuente|grabación|grabar|grupo|guardar|habilitar|historial"
    r"|horizontalmente|importar|incluye|ingresar|ingrese|iniciar|inicio|intervalo"
    r"|introducir|invalida|invalido|invertir|limpiar|lista|llegar|línea|líneas|marcar"
    r"|milisegundos|mismo|mostrar|nivel|nombre|notificar|nueva|nuevo|nunca|obligatorios"
    r"|ocultar|opciones|palabras|pantalla|paquetes|parámetros|pasar|pegar|permitir"
    r"|pestaña|portapapeles|predefinidos|preferencias|primer|privada|programa|propiedades"
    r"|puede|puerto|puertos|quitar|recibir|reconectar|reconstruyendo|redirección|redirigir"
    r"|registro|reiniciar|remoto|renombrar|requiere|ruta|salida|salir|salto|secuencias"
    r"|segundos|seleccionado|seleccionar|seleccione|selección|separador|separar|sequencias"
    r"|servidor|servidores|sesion|sesión|siempre|sobreescribirá|subgrupos|sólo|tamaño"
    r"|teclas|termina|texto|tiempo|tiene|tipo|todas|todavía|transcripción"
    r"|transparencia|título|túnel|unir|usar|usuario|utilizar|varios|ventana|verticalmente"
    r"|último"
    r")\b",
    re.I,
)
_MSGID = re.compile(r'^msgid "(.*)"$', re.M)
_ESCAPES = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}


def unescape(text):
    """Undo .po escaping, so a msgid compares equal to the string gettext looks up.

    Without this a glade label containing a tab or newline never matches its catalog
    entry, and the check silently passes over exactly the strings most likely to be
    mis-transcribed by hand.
    """
    out, index = [], 0
    while index < len(text):
        char = text[index]
        if char == "\\" and index + 1 < len(text):
            out.append(_ESCAPES.get(text[index + 1], text[index + 1]))
            index += 2
            continue
        out.append(char)
        index += 1
    return "".join(out)


_CONTINUATION = re.compile(r'^"(.*)"$', re.M)


def catalog_msgids(po):
    """Every msgid in a .po, including gettext's multi-line continuation form.

    A long entry is written as `msgid ""` followed by quoted continuation lines; a
    naive single-line regex reports those as missing.
    """
    ids, current, collecting = set(), None, False
    for raw in po.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("msgid "):
            if current is not None:
                ids.add(current)
            current, collecting = unescape(line[6:].strip()[1:-1]), True
        elif line.startswith("msgstr"):
            if current is not None:
                ids.add(current)
            current, collecting = None, False
        elif collecting and line.startswith('"') and line.endswith('"'):
            current = (current or "") + unescape(line[1:-1])
    if current is not None:
        ids.add(current)
    return ids


def gettext_calls(text):
    """The messages `_()` is given in `text`, each literal read as Python reads it.

    The catalogs' msgids are unescaped, so a message kept as written, `\\n` as a
    backslash and an n, never matched its entry and was reported missing from every
    catalog (#298).
    """
    return {ast.literal_eval(s) for s in _GETTEXT_CALL.findall(text) if len(s) > 2}


def translatable_strings():
    return {s for path in SOURCES for s in gettext_calls(path.read_text(encoding="utf-8"))}


def test_extraction_finds_a_realistic_number_of_strings():
    """Guards the guard: a broken regex would make every check below vacuous."""
    assert len(translatable_strings()) > 100


def test_a_message_is_read_as_python_reads_it():
    """Not as `unescape` reads a msgid, which knows nothing of `\\u00e9`."""
    source = r'_("one\ntwo") _("a \"quoted\" word") _("\u00e9t\u00e9")'
    assert gettext_calls(source) == {"one\ntwo", 'a "quoted" word', "été"}


def test_a_single_quoted_message_is_found():
    """As inside an f-string, where the other quote is taken."""
    source = """f"{_('There are')} {count} {_('open consoles, exit anyway?')}" _('')"""
    assert gettext_calls(source) == {"There are", "open consoles, exit anyway?"}


def test_a_message_with_an_escape_matches_its_catalog_entry(tmp_path):
    """The case #298 measured: `\\n` in the source and in a catalog's msgid."""
    po = tmp_path / "xx.po"
    po.write_text('msgid "one\\ntwo"\nmsgstr "eins\\nzwei"\n', encoding="utf-8")
    assert gettext_calls(r'_("one\ntwo")') <= catalog_msgids(po)


def spanish_marks(msgid):
    """What marks a msgid as Spanish: its accents, its function words and its words."""
    return [match.group(0) for match in _SPANISH.finditer(msgid)]


def test_no_message_is_spanish():
    """A Spanish msgid shows as it is wherever GCM reads no catalog (#390).

    Under `C` or `C.UTF-8`, with no locale set, and in a language GCM has no catalog for,
    both Python's gettext and glibc, which translates the glade file's texts, give back
    the msgid. So a msgid is the text everyone with no catalog reads, and it is English.
    """
    spanish = {
        msgid: spanish_marks(msgid)
        for msgid in sorted(translatable_strings() | glade_strings())
        if spanish_marks(msgid)
    }

    assert not spanish, f"these msgids are Spanish; write them in English: {spanish}"


@pytest.mark.parametrize(
    "msgid",
    [
        "Agregar",
        "Puerto Local",
        "Ruta de logs",
        "Copiar y Pegar",
        "Siempre",
        "Configuración",
        "Permitir que las aplicaciones escriban en el portapapeles (OSC 52)",
    ],
)
def test_a_spanish_message_is_caught(msgid):
    """Guards the guard: the first four carry no accent and no function word."""
    assert spanish_marks(msgid)


@pytest.mark.parametrize(
    "msgid",
    [
        "Add",
        "Local Port",
        "Logs path",
        "Copy and Paste",
        "Always",
        "No open consoles",
        "Let applications write to the clipboard (OSC 52)",
    ],
)
def test_an_english_message_is_not_caught(msgid):
    assert not spanish_marks(msgid)


def test_every_string_appears_in_every_catalog():
    """A msgid absent from a catalog is invisible to that language's translator."""
    strings = translatable_strings()
    missing = {}
    for po in sorted(PO_DIR.glob("*.po")):
        absent = strings - catalog_msgids(po)
        if absent:
            missing[po.name] = sorted(absent)[:5]

    assert not missing, f"msgids missing from catalogs: {missing}"


def catalog_entries(po):
    """msgid -> msgstr for a .po, handling continuation lines."""
    entries, msgid, msgstr, field = {}, None, "", None
    for raw in po.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if line.startswith("msgid "):
            if msgid is not None:
                entries[msgid] = msgstr
            msgid, msgstr, field = unescape(line[6:].strip()[1:-1]), "", "id"
        elif line.startswith("msgstr "):
            msgstr, field = unescape(line[7:].strip()[1:-1]), "str"
        elif line.startswith('"') and line.endswith('"') and field:
            if field == "id":
                msgid += unescape(line[1:-1])
            else:
                msgstr += unescape(line[1:-1])
    if msgid is not None:
        entries[msgid] = msgstr
    return entries


DE_PO = PO_DIR / "de_DE.po"


def german_catalog() -> gettext.NullTranslations:
    """GCM's German catalog as `bindtextdomain` installs it, read from the compiled `.mo`.

    A test of the code that runs under the `gi` stub hands its `gettext` to `app_module._`,
    to see the German text GCM says: that code reads the locale of the machine otherwise,
    and a developer's may be anything. The tests of #639 use it.
    """
    return gettext.translation("gcm-lang", str(PO_DIR), languages=["de"])


def german_text(msgid: str) -> str:
    """The German source's text for `msgid`, which has to differ from the msgid: a test that
    expects German would pass on English, if the catalog gave the msgid back."""
    text: str = catalog_entries(DE_PO)[msgid]
    assert text
    assert text != msgid
    return text


# -- the glade file carries half the UI text (#80) ---------------------------

GLADE = REPO / "data" / "ui" / "gnome-connection-manager.glade"

# Not UI text. Glade emits placeholder names for unnamed widgets, and localhost is a
# host name, where a translation would be wrong. The connection types were here too, until
# the host dialog took its list from the registry (#228).
_NOT_UI_TEXT = {"label", "page 1", "page 2", "localhost"}
_PLACEHOLDER_PREFIX = "__glade_unnamed_"


def glade_strings(glade=GLADE):
    """Each translatable text as GtkBuilder looks it up: as written, edge spaces and all.

    Measured with a catalog holding both forms of a label that ends in a space, GtkBuilder
    showed the spaced form's translation. Stripped here, the check asked every catalog for
    an entry nothing reads, and none for the one the label shows (#359).
    """
    tree = ElementTree.parse(glade)
    found = set()
    for tag in ("property", "item"):
        for element in tree.iter(tag):
            if element.get("translatable") != "yes":
                continue
            text = element.text or ""
            bare = text.strip()
            if not bare or bare in _NOT_UI_TEXT:
                continue
            found.add(text)
    return found


def test_a_glade_text_keeps_its_edge_spaces(tmp_path):
    glade = tmp_path / "x.glade"
    glade.write_text(
        '<interface><object class="GtkLabel">'
        '<property name="label" translatable="yes">Enter text: </property>'
        "</object></interface>",
        encoding="utf-8",
    )
    assert glade_strings(glade) == {"Enter text: "}


def test_no_glade_text_is_a_placeholder_and_the_toolbar_buttons_are_labelled():
    """Glade's `__glade_unnamed_N` placeholders showed as button labels (#388)."""
    tree = ElementTree.parse(GLADE)
    for element in tree.iter("property"):
        assert not (element.text or "").strip().startswith(_PLACEHOLDER_PREFIX)
    expected = {
        "app.split-horizontal": "Split Horizontal",
        "app.split-vertical": "Split Vertical",
        "app.unsplit": "Unsplit",
        "app.all-to-main-window": "Move All to Main Window",
        "app.preferences": "Preferences",
        "app.search-back": "Find Previous",
        "app.search-next": "Find Next",
    }
    found = {}
    for obj in tree.iter("object"):
        props = {p.get("name"): p.text for p in obj.findall("property")}
        if props.get("action-name") in expected:
            found[props["action-name"]] = props.get("label")
    assert found == expected


def test_glade_string_extraction_finds_a_realistic_number():
    """Guards the guard: a broken parse would make the checks below vacuous."""
    assert len(glade_strings()) > 50


def test_every_glade_string_appears_in_every_catalog():
    strings = glade_strings()
    missing = {}
    for po in sorted(PO_DIR.glob("*.po")):
        absent = strings - catalog_msgids(po)
        if absent:
            missing[po.name] = sorted(s[:50] for s in absent)[:5]

    assert not missing, f"glade msgids missing from catalogs: {missing}"


# -- every catalog translates every message, keeping what the code relies on (#359) --

CATALOGS = sorted(PO_DIR.glob("*.po"))
_TAG = re.compile(r"<[^>]+>")
# GNOME's convention: its msgstr names the catalog's translators, and translates nothing.
_NOT_A_TRANSLATION = {"translator-credits"}


def compiled(po):
    """The catalog GCM loads for a source: `lang/de_DE.po` compiles to `lang/de/...`."""
    return PO_DIR / po.stem.split("_")[0] / "LC_MESSAGES" / "gcm-lang.mo"


@pytest.mark.parametrize("po", CATALOGS, ids=lambda po: po.stem)
def test_every_message_is_translated_in_every_catalog(po):
    """A message a catalog leaves untranslated shows in English there.

    Each of the seven catalogs left about 200 so, until #359 translated them, and a
    message added since has to come with its translations.
    """
    entries = catalog_entries(po)
    untranslated = sorted(s for s in translatable_strings() | glade_strings() if not entries.get(s))

    assert not untranslated, f"{po.name} has no translation for: {[s[:60] for s in untranslated]}"


def format_fields(text):
    """The `str.format` fields in a message, positional `{}` as an empty name."""
    return sorted(field for _, field, _, _ in string.Formatter().parse(text) if field is not None)


def form_problems(msgid, msgstr):
    """What a translation changed of the parts the code relies on."""
    problems = []
    try:
        if format_fields(msgid) != format_fields(msgstr):
            problems.append("placeholders")
    except ValueError:
        problems.append("a lone brace")
    # A menu label's underscore marks its access key, and one a translation adds to any
    # other label marks one there: a menu built from a model reads it so.
    if msgid.count("_") != msgstr.count("_"):
        problems.append("underscores")
    if _TAG.findall(msgid) != _TAG.findall(msgstr):
        problems.append("markup")
    if msgid.count("\n") != msgstr.count("\n"):
        problems.append("newlines")
    if msgid.count("\t") != msgstr.count("\t"):
        problems.append("tabs")
    return problems


@pytest.mark.parametrize(
    ("msgid", "msgstr", "problem"),
    [
        ("Pane {}", "Bereich", "placeholders"),
        ("Paste {lines} lines", "{zeilen} Zeilen einfügen", "placeholders"),
        ("Mounted ({})", "Eingehängt ({)", "a lone brace"),
        ("_File", "Datei", "underscores"),
        ("Copy", "_Kopieren", "underscores"),
        ("<span size='smaller'>{name}</span>", "<span>{name}</span>", "markup"),
        ("written by\nCopyright", "geschrieben von Copyright", "newlines"),
        ("TTY Erase \t[@7]", "TTY-Löschen [@7]", "tabs"),
    ],
)
def test_a_broken_translation_is_caught(msgid, msgstr, problem):
    assert problem in form_problems(msgid, msgstr)


def test_a_faithful_translation_passes():
    assert (
        form_problems("Could not mount {} at {}: {}", "Не удалось смонтировать {} в {}: {}") == []
    )
    assert form_problems("_Help", "H_ilfe") == []


@pytest.mark.parametrize("po", CATALOGS, ids=lambda po: po.stem)
def test_every_translation_keeps_what_the_code_relies_on(po):
    """Placeholders by name, an underscore, markup, newlines and tabs, as the msgid has them.

    A placeholder lost is a KeyError or a value missing from the message, and an
    underscore lost is a menu without its access key.
    """
    broken = {
        msgid[:50]: problems
        for msgid, msgstr in catalog_entries(po).items()
        if msgid and msgstr and msgid not in _NOT_A_TRANSLATION
        for problems in [form_problems(msgid, msgstr)]
        if problems
    }

    assert not broken, f"{po.name}: {broken}"


# The labels that carry an access key, by the menu each is in: _build_menus gives the menu
# bar its submenus and the application menu its three items, and install_menubar adds
# H_osts before Help. Two labels in one menu with one key are reached only by pressing it
# again, so each translation gives each label a key of its own (#359).
MENUS = {
    "menu bar": ("_File", "_Edit", "_View", "_Terminal", "_Servers", "H_osts", "_Help"),
    "application menu": ("_Preferences", "_About", "_Quit"),
}
# The two buttons of each file dialog `add_file_dialog_buttons` fills (#619), and of
# `EntryDialog`, which asks for a text or a password (#661): Cancel, and the one that
# accepts. Their labels carry access keys as the menus' do, from GCM's catalog.
DIALOG_BUTTONS = {
    "file dialog that opens": ("_Cancel", "_Open"),
    "file dialog that saves": ("_Cancel", "_Save"),
    "dialog that asks for a text": ("_OK", "_Cancel"),
}
# Names that hold an underscore and are no access key, kept as written in every catalog.
_UNDERSCORED_NAMES = ("GCM_PASSWORD",)


def access_key(label):
    return label[label.index("_") + 1].lower()


def test_every_label_with_an_access_key_is_in_a_listed_menu():
    """So a label added to a menu or a dialog is checked against the others there."""
    listed = {label for labels in (*MENUS.values(), *DIALOG_BUTTONS.values()) for label in labels}
    keyed = {
        s
        for s in translatable_strings() | glade_strings()
        if "_" in s and not any(name in s for name in _UNDERSCORED_NAMES)
    }

    assert keyed == listed


# English has no catalog: its labels are the msgids, so `None` stands for English here, where
# a test is about what each language shows.
LANGUAGES = [None, *CATALOGS]


def language_name(po):
    return "English" if po is None else po.name


@pytest.mark.parametrize("po", LANGUAGES, ids=lambda po: "msgids" if po is None else po.stem)
def test_each_menu_gives_its_labels_keys_of_their_own(po):
    """Two labels in one menu with one key open their menus by turns (#382).

    Measured with real input, Alt+H opened Hosts and Help alternately while English gave
    both H. English is the msgids themselves, `H_osts` and `_Help`.
    """
    entries = {} if po is None else catalog_entries(po)
    for menu, labels in MENUS.items():
        keys = {label: access_key(entries.get(label) or label) for label in labels}

        assert len(set(keys.values())) == len(keys), f"{language_name(po)}, the {menu}: {keys}"


@pytest.mark.parametrize("po", LANGUAGES, ids=lambda po: "msgids" if po is None else po.stem)
def test_each_dialog_gives_its_buttons_keys_of_their_own(po):
    """Cancel and the button beside it share no key, in the msgids and in each catalog (#619).

    The labels are GCM's own since #619, and since #661 for the dialog that asks for a text:
    GTK translated only a stock id, and these were plain text. A language words them as it
    words its other texts, and gives each its key.
    """
    entries = {} if po is None else catalog_entries(po)
    for dialog, labels in DIALOG_BUTTONS.items():
        keys = {label: access_key(entries.get(label) or label) for label in labels}

        assert len(set(keys.values())) == len(keys), f"{language_name(po)}, the {dialog}: {keys}"


@pytest.mark.parametrize("po", CATALOGS, ids=lambda po: po.stem)
def test_every_compiled_catalog_matches_its_source(po):
    """GCM loads the .mo, so a .po changed and not compiled changes nothing."""
    with compiled(po).open("rb") as handle:
        catalog = gettext.GNUTranslations(handle)
    stale = sorted(
        msgid
        for msgid, msgstr in catalog_entries(po).items()
        if msgid and msgstr and catalog.gettext(msgid) != msgstr
    )

    assert not stale, f"{compiled(po).relative_to(REPO)} is behind {po.name}: {stale[:5]}"


# -- the older translations #359's reviewers flagged, settled (#381) --

# What each flagged translation said wrong, and what the compiled catalog must say now.
SETTLED_OLDER = (
    ("de", "There are", "Es gibt"),
    ("de", "Invalid file", "Ungültige Datei"),
    ("de", "Clone console", "Terminal klonen"),
    ("de", "Enable logging", "Protokollierung aktivieren"),
    ("fr", "Enter new name", "Entrez le nouveau nom"),
    ("fr", "Invalid password", "Mot de passe incorrect"),
    ("fr", "Paste on right click", "Coller au clic droit"),
    (
        "it",
        "To create subgroups use format group1/group2/group3",
        "Per creare sottogruppi utilizzare il formato gruppo1/gruppo2/gruppo3",
    ),
    ("ko", "There are", "열린 콘솔이"),
    ("ko", "Enable logging", "로그 기록 활성화"),
    ("ko", "Enable Logging", "로그 기록 활성화"),
    ("pl", "Close console", "Zamknij konsolę"),
    ("pl", "Buffer size", "Rozmiar bufora"),
    ("pl", "User", "Użytkownik"),
    ("pt", "Error connecting to server", "Erro ao conectar ao servidor"),
    ("pt", "Key sequences", "Sequências de Teclas"),
    ("ru", "Key sequences", "Последовательности клавиш"),
)


@pytest.mark.parametrize(("lang", "msgid", "msgstr"), SETTLED_OLDER)
def test_a_flagged_older_translation_is_settled(lang: str, msgid: str, msgstr: str) -> None:
    """The compiled catalog GCM loads gives the settled text, not the one reviewers flagged."""
    with (PO_DIR / lang / "LC_MESSAGES" / "gcm-lang.mo").open("rb") as handle:
        assert gettext.GNUTranslations(handle).gettext(msgid) == msgstr


# -- one name for Preferences, and no entry left unused (#383) --

# A label app.py gives the action that opens Preferences, wrapped or not.
_PREFERENCES_LABEL = re.compile(r'_\(\s*("(?:[^"\\]|\\.)*")\s*\),\s*"app\.preferences"')
# An access key marked as most catalogs mark it, `_Preferences`, or as GNOME's Korean does,
# `기본 설정(_P)`.
_ACCESS_KEY = re.compile(r"\(_\w\)|_")


def preferences_menu_labels() -> list[str]:
    """The labels `app.py` gives the action that opens Preferences, as Python reads them."""
    text = APP.read_text(encoding="utf-8")
    return [ast.literal_eval(label) for label in _PREFERENCES_LABEL.findall(text)]


def preferences_properties(glade: Path = GLADE) -> list[tuple[str, ElementTree.Element]]:
    """What names Preferences in the glade file: (`title` or `tooltip`, its property).

    The title is the window's, `wConfig`'s. The tooltip is the main toolbar button's, which
    has no id of its own to find it by, so it is the one on the same action as the menus.
    """
    found = []
    for element in ElementTree.parse(glade).iter("object"):
        properties = {prop.get("name"): prop for prop in element.findall("property")}
        action = properties.get("action-name")
        opens_preferences = action is not None and action.text == "app.preferences"
        if element.get("id") == "wConfig" and "title" in properties:
            found.append(("title", properties["title"]))
        if opens_preferences and "tooltip-text" in properties:
            found.append(("tooltip", properties["tooltip-text"]))
    return found


def without_access_key(label: str) -> str:
    """A menu label's name: the label with its access key taken off."""
    return _ACCESS_KEY.sub("", label)


@pytest.mark.parametrize(
    ("label", "name"),
    [
        pytest.param("_Preferences", "Preferences", id="underscore"),
        pytest.param("기본 설정(_P)", "기본 설정", id="bracketed"),
        pytest.param("Preferences", "Preferences", id="no-key"),
    ],
)
def test_an_access_key_is_taken_off_a_label(label: str, name: str) -> None:
    """The key is an underscore before a letter, or, in Korean, one in brackets after the name."""
    assert without_access_key(label) == name


def test_the_texts_that_name_preferences_are_found() -> None:
    """Guards the guard: finding nothing would make the checks below vacuous.

    Each glade text must be translatable too. GtkBuilder shows one that is not as its
    msgid in every language, and reads no catalog for it.
    """
    found = preferences_properties()

    assert sorted(preferences_menu_labels()) == ["Preferences", "_Preferences"]
    assert sorted(what for what, _ in found) == ["title", "tooltip"]
    assert {prop.get("translatable") for _, prop in found} == {"yes"}


@pytest.mark.parametrize("po", LANGUAGES, ids=lambda po: "msgids" if po is None else po.stem)
def test_the_preferences_window_is_named_as_its_menu_items_are(po: Path | None) -> None:
    """The window's title and its toolbar button's tooltip say what the menu items say.

    Each as it reads in the catalog, the menu items without their access keys. The title
    and the tooltip were the msgid `Configuración`, which English gave as Settings and six
    of the seven other catalogs gave otherwise than the menu items. Only German agreed
    (#383).
    """
    entries: dict[str, str] = {} if po is None else catalog_entries(po)

    def shown(msgid: str) -> str:
        # What gettext gives: the msgid itself, where the catalog has no translation.
        return entries.get(msgid) or msgid

    menu_items = {label: without_access_key(shown(label)) for label in preferences_menu_labels()}
    named = {what: shown(prop.text or "") for what, prop in preferences_properties()}

    where = language_name(po)
    assert len(set(menu_items.values())) == 1, f"{where}: its menu items differ: {menu_items}"
    assert set(named.values()) == set(menu_items.values()), (
        f"{where}: the menu items say {menu_items}, but the window and its button say {named}"
    )


# What is shown under `Cannot open the editor` where an editor command, or $VISUAL or $EDITOR,
# cannot be read (#683): the msgid, as `open_file_location` gives it to `_()`.
EDITOR_COMMAND_HELP = (
    "Every quote must be closed. “Editor command” in Preferences can use only {file}, "
    "{line} and {col}, and {{ or }} for a brace."
)


@pytest.mark.parametrize("po", LANGUAGES, ids=lambda po: "msgids" if po is None else po.stem)
def test_the_editor_message_names_the_setting_as_preferences_draws_it(po: Path | None) -> None:
    """The message tells where to look, so it holds the label Preferences draws for Editor
    command, as each language gives it, and no other word for it (#683)."""
    entries: dict[str, str] = {} if po is None else catalog_entries(po)
    label = entries.get("Editor command") or "Editor command"
    message = entries.get(EDITOR_COMMAND_HELP) or EDITOR_COMMAND_HELP

    assert label in message, f"{language_name(po)}: {label!r} is not in {message!r}"
    if po is not None:
        assert message != EDITOR_COMMAND_HELP, f"{po.name} has no translation of it"


# What Open Log Folder adds, for a host whose Enable Logging is off, to its message that there
# are no logs yet (#591): the msgid, as `open_selected_logs` gives it to `_()`, and the two
# texts it names, as the host dialog's glade file draws them.
LOG_TIP = "To log this host's sessions, edit it and tick “Enable Logging” on its Terminal tab."
LOG_TIP_NAMES = ("Enable Logging", "Terminal")


def test_the_texts_the_log_tip_names_are_the_host_dialogs() -> None:
    """Guards the guard: reword either in the glade file and the tip would name a text the
    dialog no longer draws, with the test below comparing it with the old one."""
    assert set(LOG_TIP_NAMES) <= glade_strings()
    assert all(name in LOG_TIP for name in LOG_TIP_NAMES)


@pytest.mark.parametrize("po", LANGUAGES, ids=lambda po: "msgids" if po is None else po.stem)
def test_the_log_tip_names_the_checkbox_and_the_tab_as_the_host_dialog_draws_them(
    po: Path | None,
) -> None:
    """The tip tells where to look, so it holds the label the host dialog draws for Enable
    Logging and the name of its Terminal tab, as each language gives them (#591)."""
    entries: dict[str, str] = {} if po is None else catalog_entries(po)
    tip = entries.get(LOG_TIP) or LOG_TIP

    for name in LOG_TIP_NAMES:
        label = entries.get(name) or name
        assert label in tip, f"{language_name(po)}: {label!r} is not in {tip!r}"
    if po is not None:
        assert tip != LOG_TIP, f"{po.name} has no translation of it"


@pytest.mark.parametrize("po", CATALOGS, ids=lambda po: po.stem)
def test_no_catalog_keeps_an_entry_nothing_uses(po: Path) -> None:
    """An entry nothing asks for is never shown, and is kept in step with the rest for nothing.

    `Configuración` was one once the Preferences window took the Edit menu's msgid (#383).
    The header is the entry with an empty msgid. A message that moves to a module outside
    `SOURCES` shows up here as well, which is the cue to list the module.
    """
    used = translatable_strings() | glade_strings() | _NOT_A_TRANSLATION | {""}
    unused = sorted(catalog_msgids(po) - used)

    assert not unused, f"{po.name} keeps entries nothing uses: {[s[:60] for s in unused]}"


# -- GCM shows English where it reads no catalog (#390) --

# GCM started as it starts itself, `register` and then `activate`, with Preferences and the
# dialog Add Host opens brought up through their actions. It prints, as JSON on its last
# line, every text the windows draw: labels, buttons, menu items, tooltips, tab names and
# titles. Then it opens the three file dialogs as the code does, Import and Export, which
# are `show_open_dialog`, and Save Buffer, and reads each one's two buttons: the label given
# and the text drawn (#619). It reads those of the dialog that asks for a text too (#661).
# The JSON is ASCII, so that a locale whose encoding is not UTF-8 cannot break it (#618). It
# runs in a clean interpreter, as conftest stubs gi for the whole session.
_ENGLISH_SCRIPT = r'''
"""Start GCM as it starts itself, open Preferences and the Add Host dialog through their
actions, read the buttons of the three file dialogs and of the dialog that asks for a text,
and print every text the windows draw and those buttons as JSON (the last line of stdout)."""
import faulthandler, json, locale, os, sys, tempfile, time, traceback
faulthandler.dump_traceback_later(75, exit=True)
os.environ["HOME"] = tempfile.mkdtemp(); os.environ.pop("XDG_CONFIG_HOME", None)
os.environ["SHELL"] = "/bin/sh"; sys.argv = ["gcm"]
try:
    locale.setlocale(locale.LC_ALL, "")
    locale_ok = True
except locale.Error:
    locale_ok = False
import gi
gi.require_version("Gtk", "3.0"); gi.require_version("Vte", "2.91")
from gi.repository import Gio, GLib, Gtk
from gnome_connection_manager import app

app.conf.CHECK_UPDATES = False
app.conf.STARTUP_LOCAL = False
application = app.GcmApplication()
assert application.register(None)
application.activate()

def pump(seconds=0.5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        Gtk.main_iteration_do(False)
        time.sleep(0.005)

pump(1.0)
application.activate_action("preferences", None)
pump(1.0)
application.activate_action("add-host", None)
pump(1.0)

def model_labels(model, found):
    for i in range(model.get_n_items()):
        label = model.get_item_attribute_value(i, "label", None)
        if label is not None:
            found.append(label.get_string())
        for name in (Gio.MENU_LINK_SECTION, Gio.MENU_LINK_SUBMENU):
            child = model.get_item_link(i, name)
            if child is not None:
                model_labels(child, found)
    return found

LABELLED = (Gtk.Button, Gtk.MenuItem, Gtk.Expander, Gtk.Frame, Gtk.ToolButton)

def texts(widget, found):
    # A stock button's text is GTK's, from its own catalog, which a machine without GTK's Spanish
    # draws in English: Add and Delete here, measured (#391). Not a text of GCM's to translate.
    if isinstance(widget, Gtk.Button) and widget.props.use_stock:
        return found
    if isinstance(widget, Gtk.Window) and widget.get_title():
        found.add(widget.get_title())
    if isinstance(widget, Gtk.Label):
        found.add(widget.get_text())
    elif isinstance(widget, LABELLED) and widget.get_label():
        found.add(widget.get_label())
    if isinstance(widget, Gtk.Entry) and widget.get_placeholder_text():
        found.add(widget.get_placeholder_text())
    tip = widget.get_tooltip_text()
    if tip:
        found.add(tip)
    if isinstance(widget, Gtk.Notebook):
        for i in range(widget.get_n_pages()):
            tab = widget.get_tab_label(widget.get_nth_page(i))
            if tab is not None:
                texts(tab, found)
    if isinstance(widget, Gtk.MenuItem) and widget.get_submenu() is not None:
        texts(widget.get_submenu(), found)
    if isinstance(widget, Gtk.Bin) and widget.get_child() is not None:
        texts(widget.get_child(), found)
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            texts(child, found)
    return found

windows = {}
for window in Gtk.Window.list_toplevels():
    if window.get_visible():
        windows[window.get_title() or window.get_name()] = sorted(texts(window, set()))
menus = model_labels(application.get_menubar(), [])

def first_label(widget):
    """The text of the first Gtk.Label inside `widget`, as it is drawn: a button's label
    has no access key's underscore there."""
    if isinstance(widget, Gtk.Label):
        return widget.get_text()
    if isinstance(widget, Gtk.Container):
        for child in widget.get_children():
            found = first_label(child)
            if found is not None:
                return found
    return None

def read_file_dialog(open_it):
    """`open_it` opens a file dialog and waits in it. A moment on, the dialog's two buttons
    are read, each as [the label it was given, the text it draws], and the dialog is answered
    with Cancel, whatever goes wrong; what was read is judged once the call has returned. A
    callback that raises is printed and the script goes on, and a dialog nobody answers holds
    run() until the watchdog above ends the process."""
    seen = {}

    def look():
        seen["looked"] = True
        found = []
        try:
            found = [each for each in Gtk.Window.list_toplevels()
                     if isinstance(each, Gtk.FileChooserDialog) and each.get_visible()]
            seen["read"] = [
                {name: [button.get_label(), first_label(button)]
                 for name, response in (("cancel", Gtk.ResponseType.CANCEL),
                                        ("accept", Gtk.ResponseType.OK))
                 for button in [each.get_widget_for_response(response)]}
                for each in found
            ]
        except BaseException:
            seen["error"] = traceback.format_exc()
        finally:
            others = [each for each in Gtk.Window.list_toplevels()
                      if isinstance(each, Gtk.Dialog) and each.get_visible()]
            for each in found or others:
                each.response(Gtk.ResponseType.CANCEL)
        return False

    source = GLib.timeout_add(200, look)
    try:
        open_it()
    finally:
        if "looked" not in seen:
            GLib.source_remove(source)
    if "error" in seen:
        raise AssertionError(seen["error"])
    count = len(seen.get("read", ()))
    if count != 1:
        raise AssertionError("%d file dialogs were up" % count)
    return seen["read"][0]

controller = application._controller
file_dialogs = {
    "open": read_file_dialog(
        lambda: app.show_open_dialog(controller.wMain, "Open", Gtk.FileChooserAction.OPEN)),
    "save": read_file_dialog(
        lambda: app.show_open_dialog(controller.wMain, "Save as", Gtk.FileChooserAction.SAVE)),
    "buffer": read_file_dialog(
        lambda: controller.save_text_to_file("text", name="gcm.txt", folder=os.environ["HOME"])),
}
# The dialog that asks for a text, or a password: its two buttons, OK first (#661).
asking = app.EntryDialog("Rename console", "Enter new name", parent=controller.wMain)
file_dialogs["text"] = {
    name: [button.get_label(), first_label(button)]
    for name, button in zip(("accept", "cancel"), asking.action_area.get_children())
}
asking.destroy()
print(json.dumps({"locale_ok": locale_ok, "windows": windows, "menus": sorted(set(menus)),
                  "file_dialogs": file_dialogs}))
sys.stdout.flush()
os._exit(0)
'''


_SCRUBBED = {"LANG", "LANGUAGE", "GCM_DATA_DIR", "GCM_GLADE_DIR", "GCM_SCRIPTS_DIR"}


def expected_file_dialogs(entries: dict[str, str] | None) -> dict[str, dict[str, list[str]]]:
    """The buttons of the three file dialogs and of the dialog that asks for a text, as GCM
    draws them, for the scenario to match (#619, #661).

    Each is `[the label given, the text drawn]`. `entries` is a catalog's msgid -> msgstr,
    or None for English, which has no catalog and draws the msgids. The label is the
    catalog's text where it has one, else the msgid, and the text drawn is the label
    without its underscore, which GTK takes for the access key: Korean's `취소(_C)` draws as
    `취소(C)`. Import is the dialog that opens, Export and Save Buffer the ones that save,
    and `text` is `EntryDialog`.
    """

    def button(msgid: str) -> list[str]:
        label = (entries or {}).get(msgid) or msgid
        return [label, label.replace("_", "", 1)]

    return {
        "open": {"cancel": button("_Cancel"), "accept": button("_Open")},
        "save": {"cancel": button("_Cancel"), "accept": button("_Save")},
        "buffer": {"cancel": button("_Cancel"), "accept": button("_Save")},
        "text": {"cancel": button("_Cancel"), "accept": button("_OK")},
    }


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for real windows",
)
@pytest.mark.parametrize(
    ("lang", "language"),
    [
        pytest.param("", "", id="no-LANG"),
        pytest.param("C.UTF-8", "", id="C.UTF-8"),
        pytest.param("C.UTF-8", "nl", id="C.UTF-8-LANGUAGE=nl"),
        pytest.param("en_US.UTF-8", "", id="en_US.UTF-8"),
        pytest.param("en_US.UTF-8", "nl", id="en_US.UTF-8-LANGUAGE=nl"),
    ],
)
def test_gcm_shows_english_where_it_reads_no_catalog(lang, language):
    """With no locale set, under `C.UTF-8` and in a language GCM has no catalog for, GCM drew
    its Spanish msgids (#390).

    Measured on 9c8504c: the main window, Preferences and the host dialog each drew many of
    their texts so, and `LANG=en_US.UTF-8` alone drew none. Python's gettext stops at `C`,
    and glibc, which translates the glade file's texts, ignores `LANGUAGE` while
    `LC_MESSAGES` is `C` or `C.UTF-8`, so neither half reads a catalog there. English has no
    catalog now, so the `en_US.UTF-8` cases are the English locale that had one before.
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    # The developer's own LANG, LANGUAGE and LC_* would decide the locale the case sets, or
    # leaves unset. GCM_DATA_DIR, which the shell in a tab of a GCM up to 2.3.0 carries, would
    # have the scenario read another checkout's glade file from a worktree.
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in _SCRUBBED and not key.startswith("LC_")
    }
    if lang:
        environment["LANG"] = lang
    if language:
        environment["LANGUAGE"] = language

    result = run_script(_ENGLISH_SCRIPT, env=environment, timeout=90, word=None)

    # run_script fails on what a signal handler raised, which PyGObject prints before
    # carrying on; the criticals GLib reported are held out as the registry scenarios hold
    # them out. Measured on this change: all five cases print one line on stderr, "System
    # doesn't support transparency", which is neither.
    assert glib_complaints(result.stderr) == [], result.stderr[-2000:]
    shown = json.loads(result.stdout.strip().splitlines()[-1])
    windows = shown["windows"]
    spanish = {
        title: marked
        for title, texts in windows.items()
        if (marked := [text for text in texts if spanish_marks(text)])
    }

    where = f"LANG={lang or '<unset>'} (set: {shown['locale_ok']}) LANGUAGE={language or '<unset>'}"
    assert not spanish, f"{where}: these are Spanish: {spanish}"
    # English, not merely not Spanish: the texts the bug showed as Agregar, Separador de
    # Palabras and Editar Host.
    assert {"Gnome Connection Manager", "Preferences", "Edit Host"} <= set(windows)
    assert {"Add", "Edit", "Remove", "Add new host"} <= set(windows["Gnome Connection Manager"])
    assert {"Word separator", "Buffer size", "Logs path"} <= set(windows["Preferences"])
    assert {"Name", "Port", "Private key"} <= set(windows["Edit Host"])
    # The buttons of the file dialogs are the msgids: Cancel, Open and Save, where they read
    # `_Cancel`, `document-open` and `document-save` (#619), and those of the dialog that
    # asks for a text are OK and Cancel (#661).
    assert shown["file_dialogs"] == expected_file_dialogs(None), where


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for real windows",
)
def test_gcm_draws_no_german_under_c_utf8_with_language_de():
    """`LANG=C.UTF-8 LANGUAGE=de` drew one window in two languages (#395).

    Python's `gettext` read `LANGUAGE=de` and translated the code's texts, while glibc, which
    translates the glade file's, ignores `LANGUAGE` under a `C` messages locale and left them
    as their English msgids. Under `C` every window is English now, from both halves.
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in _SCRUBBED and not key.startswith("LC_")
    }
    environment["LANG"] = "C.UTF-8"
    environment["LANGUAGE"] = "de"

    result = run_script(_ENGLISH_SCRIPT, env=environment, timeout=90, word=None)

    assert glib_complaints(result.stderr) == [], result.stderr[-2000:]
    shown = json.loads(result.stdout.strip().splitlines()[-1])
    windows = shown["windows"]
    assert {"Gnome Connection Manager", "Preferences", "Edit Host"} <= set(windows)

    entries = catalog_entries(PO_DIR / "de_DE.po")
    german = {
        without_access_key(msgstr)
        for msgid, msgstr in entries.items()
        if msgid and msgstr and without_access_key(msgstr) != without_access_key(msgid)
    }
    # A German text that is also an English msgid is English, `Name` among them.
    german -= {without_access_key(msgid) for msgid in entries}
    drawn = {
        title: [text for text in texts if without_access_key(text) in german]
        for title, texts in windows.items()
    }
    drawn_german = {title: found for title, found in drawn.items() if found}
    menus = [text for text in shown["menus"] if without_access_key(text) in german]
    assert not drawn_german, f"these are German: {drawn_german}"
    assert not menus, f"these menus are German: {menus}"
    assert {"Add", "Edit", "Remove", "Add new host"} <= set(windows["Gnome Connection Manager"])
    assert {"Word separator", "Buffer size", "Logs path"} <= set(windows["Preferences"])
    assert {"Name", "Port", "Private key"} <= set(windows["Edit Host"])
    # The buttons of the file dialogs, and of the dialog that asks for a text, come from
    # GCM's catalog as the rest of GCM's texts do, so under `C` they are English too, and
    # not GTK's, which read LANGUAGE (#619, #661).
    assert shown["file_dialogs"] == expected_file_dialogs(None)


# -- the Spanish catalog (#391) --

ES_PO = PO_DIR / "es_ES.po"
# The messages whose Spanish is the English text, bar case and the access key's place: names
# of programs and protocols, and words the two languages spell alike. `H_osts` is `_Hosts`
# here, the word being the same. A translation that reads as its msgid and is not listed was
# left in English, which passes every check above and shows English to a Spanish reader.
SAME_IN_SPANISH = frozenset(
    {
        "FreeRDP",
        "General",
        "Gnome Connection Manager",
        "H_osts",
        "Host",
        "Local",
        "RDP",
        "SSH",
        "TERM",
        "Terminal",
        "_Terminal",
    }
)


def left_in_english(msgid: str, msgstr: str) -> bool:
    """Whether a translation is its msgid: the same words, bar case and the access key."""
    return without_access_key(msgstr).casefold() == without_access_key(msgid).casefold()


@pytest.mark.parametrize(
    ("msgid", "msgstr", "left"),
    [
        pytest.param("Cancel", "Cancel", True, id="same"),
        pytest.param("Keep-Alive", "Keep-alive", True, id="case"),
        pytest.param("_Edit", "E_dit", True, id="access-key"),
        pytest.param("Cancel", "Cancelar", False, id="translated"),
        pytest.param("Copy", "Copiar", False, id="translated-2"),
    ],
)
def test_a_translation_left_as_the_english_is_caught(msgid: str, msgstr: str, left: bool) -> None:
    assert left_in_english(msgid, msgstr) is left


def test_no_spanish_message_is_left_in_english() -> None:
    """The other checks pass a `msgstr` that is its own msgid, and GCM shows English there."""
    entries = catalog_entries(ES_PO)
    left = sorted(
        msgid
        for msgid, msgstr in entries.items()
        if msgid and msgstr and msgid not in _NOT_A_TRANSLATION
        if left_in_english(msgid, msgstr) and msgid not in SAME_IN_SPANISH
    )

    assert not left, f"es_ES.po leaves these in English: {[m[:50] for m in left]}"


def test_the_list_of_messages_spelled_alike_in_spanish_is_true() -> None:
    """So a message since translated is taken off the list, not excused for ever."""
    entries = catalog_entries(ES_PO)
    used = translatable_strings() | glade_strings()
    stale = sorted(
        msgid
        for msgid in SAME_IN_SPANISH
        if msgid not in used or not left_in_english(msgid, entries.get(msgid, ""))
    )

    assert not stale, f"these are translated, or no longer used: {stale}"


# Questions the code finishes with a `?` of its own, after a name: "{} [{}]?". Their Spanish
# opens the question, and the code closes it.
ASKED_WITH_A_MARK_ADDED = (
    "Delete folder",
    "Do you really want to remove all hosts in group",
    "Do you really want to remove host",
)


def unopened_question(msgid: str, msgstr: str) -> bool:
    """Whether a Spanish question lacks its `¿`: a msgid that ends in `?`, or one the code
    puts a `?` after. A `?` elsewhere, as in `Ctrl+?` or `{?Label}`, is no question."""
    if msgid in ASKED_WITH_A_MARK_ADDED:
        return not msgstr.startswith("¿")
    return msgid.endswith("?") and "¿" not in msgstr


@pytest.mark.parametrize(
    ("msgid", "msgstr", "unopened"),
    [
        pytest.param("Paste {lines} lines?", "¿Pegar {lines} líneas?", False, id="opened"),
        pytest.param("Paste {lines} lines?", "Pegar {lines} líneas?", True, id="not-opened"),
        pytest.param("open consoles, exit anyway?", "consolas, ¿salir?", False, id="mid-sentence"),
        pytest.param(
            "Do you really want to remove host", "¿Eliminar el host", False, id="code-adds-the-mark"
        ),
        pytest.param(
            "Do you really want to remove host", "Eliminar el host", True, id="code-adds-not-opened"
        ),
        pytest.param(
            "ASCII Delete \t[Ctrl+? 0x7F]",
            "ASCII Supr. \t[Ctrl+? 0x7F]",
            False,
            id="not-a-question",
        ),
    ],
)
def test_an_unopened_question_is_caught(msgid: str, msgstr: str, unopened: bool) -> None:
    assert unopened_question(msgid, msgstr) is unopened


def test_every_spanish_question_opens_with_an_inverted_mark() -> None:
    """The old text asked five questions without one (#391)."""
    unopened = sorted(
        msgid[:50]
        for msgid, msgstr in catalog_entries(ES_PO).items()
        if msgstr and unopened_question(msgid, msgstr)
    )

    assert not unopened, f"es_ES.po asks these without ¿: {unopened}"


# -- GCM shows Spanish where it reads the catalog (#391) --


def build_private_locale(name: str, folder: Path) -> bool:
    """Build the locale `name`, `es_CL.UTF-8`, in `folder`, for glibc to find through LOCPATH.

    Measured: `localedef --no-archive -i es_CL -f UTF-8 -c <folder>/es_CL.UTF-8` needs no
    root and takes under a second, where the locale's source is installed (`locales`).
    """
    source, _, charset = name.partition(".")
    subprocess.run(
        ["localedef", "--no-archive", "-i", source, "-f", charset, "-c", str(folder / name)],
        capture_output=True,
        check=False,
    )
    return (folder / name).is_dir()


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for real windows",
)
@pytest.mark.parametrize(
    ("lang", "language"),
    [
        pytest.param("en_US.UTF-8", "es", id="en_US.UTF-8-LANGUAGE=es"),
        pytest.param("es_CL.UTF-8", "", id="es_CL.UTF-8"),
    ],
)
def test_gcm_shows_spanish_where_it_reads_the_catalog(lang, language, tmp_path):
    """The main window, Preferences and the host dialog draw the Spanish catalog, in the
    Python messages and in the glade file's texts alike (#391).

    `en_US.UTF-8` with `LANGUAGE=es` is the stand-in #359 measured; `es_CL.UTF-8` is a real
    Spanish locale, the original author's, which has no catalog of its own and so reads `es`.
    Under `C.UTF-8` glibc ignores LANGUAGE, which is why neither case uses it.
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in _SCRUBBED | {"LOCPATH"} and not key.startswith("LC_")
    }
    # Both locales are built in the test's folder, so that no case needs one generated on the
    # machine: a developer's may lack either, and CI turns a skip into a failure.
    if not build_private_locale(lang, tmp_path):
        pytest.skip(f"localedef cannot build {lang} here")
    environment["LOCPATH"] = str(tmp_path)
    environment["LANG"] = lang
    if language:
        environment["LANGUAGE"] = language

    result = run_script(_ENGLISH_SCRIPT, env=environment, timeout=90, word=None)

    assert glib_complaints(result.stderr) == [], result.stderr[-2000:]
    shown = json.loads(result.stdout.strip().splitlines()[-1])
    assert shown["locale_ok"], f"{lang} could not be set"
    entries = catalog_entries(ES_PO)
    windows = shown["windows"]
    drawn = {text for texts in windows.values() for text in texts} | set(shown["menus"])

    # The texts that are still an English msgid: untranslated, or hard-coded in English.
    english = {without_access_key(m) for m in translatable_strings() | glade_strings()}
    excused = {without_access_key(m) for m in SAME_IN_SPANISH}
    left = sorted(t for t in drawn if without_access_key(t) in english - excused)
    assert not left, f"{lang}: these are still English: {left}"
    # Spanish, not merely not English: one title and one label from each half.
    assert {"Gnome Connection Manager", entries["Preferences"], entries["Edit Host"]} <= set(
        windows
    )
    assert {entries[m] for m in ("Add", "Edit", "Remove")} <= set(
        windows["Gnome Connection Manager"]
    )
    assert {entries[m] for m in ("Word separator", "Buffer size", "Logs path")} <= set(
        windows[entries["Preferences"]]
    )
    # The file dialogs' buttons are the catalog's too: Cancelar, Abrir and Guardar (#619),
    # and the text dialog's, Aceptar and Cancelar (#661).
    assert shown["file_dialogs"] == expected_file_dialogs(entries)


# -- GCM draws in a locale that is not UTF-8 what it draws in UTF-8 (#618) --


def run_scenario(lang: str, locales: Path) -> subprocess.CompletedProcess[str]:
    """`_ENGLISH_SCRIPT` as GCM runs under the locale `lang`, built in `locales`.

    `run_script` reads the output as UTF-8, with what is not valid replaced: the child of a
    locale that is not UTF-8 writes its stderr in the locale's own encoding, which a strict
    decoding would raise on. The script is ASCII for the same reason, as the child decodes
    its `-c` argument in the locale's encoding.
    """
    assert _ENGLISH_SCRIPT.isascii()
    environment = {
        key: value
        for key, value in os.environ.items()
        if key not in _SCRUBBED | {"LOCPATH"} and not key.startswith("LC_")
    }
    environment["LOCPATH"] = str(locales)
    environment["LANG"] = lang
    return run_script(_ENGLISH_SCRIPT, env=environment, timeout=90, word=None)


@pytest.mark.skipif(
    not os.environ.get("DISPLAY") and not os.environ.get("WAYLAND_DISPLAY"),
    reason="needs a display for real windows",
)
@pytest.mark.parametrize(
    ("utf8", "legacy", "po"),
    [
        pytest.param("de_DE.UTF-8", "de_DE.ISO-8859-1", "de_DE.po", id="de_DE.ISO-8859-1"),
        pytest.param("ru_RU.UTF-8", "ru_RU.KOI8-R", "ru_RU.po", id="ru_RU.KOI8-R"),
        pytest.param("ko_KR.UTF-8", "ko_KR.EUC-KR", "ko_KO.po", id="ko_KR.EUC-KR"),
    ],
)
def test_gcm_draws_in_a_locale_that_is_not_utf8_what_it_draws_in_utf8(
    utf8: str, legacy: str, po: str, tmp_path: Path
) -> None:
    """Under a locale whose encoding is not UTF-8, GCM drew invalid text, and Add Host raised (#618).

    glibc, which translates the glade file's texts for GtkBuilder, gave each back in the
    locale's own encoding, and GTK takes only UTF-8. Measured on 718aa8c with locales built
    by `localedef`, under a scenario that starts GCM and opens the main window, Preferences
    and Add Host: `de_DE.ISO-8859-1`, `ru_RU.KOI8-R` and `ko_KR.EUC-KR` exited 1 with
    `UnicodeDecodeError`, from `split_hint_column` in `Whost.new`, and GTK warned `Invalid
    UTF-8` 7, 26 and 27 times; the UTF-8 locale of each language exited 0 with none. With
    `bind_textdomain_codeset` all three draw, byte for byte, what their UTF-8 sibling draws.
    """
    pytest.importorskip("gi", reason="PyGObject not available")
    # Both locales are built in the test's folder, as the Spanish scenario builds its own.
    for lang in (utf8, legacy):
        if not build_private_locale(lang, tmp_path):
            pytest.skip(f"localedef cannot build {lang} here")

    # run_script fails either run on an exit status but 0 and on a traceback: the sibling's
    # was not looked at for one before (#622).
    sibling = run_scenario(utf8, tmp_path)
    result = run_scenario(legacy, tmp_path)

    # glib_complaints leaves out Pango-WARNING and Gtk-WARNING, which is how GTK reports it.
    assert "Invalid UTF-8" not in result.stderr, result.stderr[-2000:]
    assert glib_complaints(result.stderr) == [], result.stderr[-2000:]
    expected = json.loads(sibling.stdout.strip().splitlines()[-1])
    shown = json.loads(result.stdout.strip().splitlines()[-1])
    # A locale that could not be set would draw two equal English windows, and pass below.
    assert expected["locale_ok"], f"{utf8} could not be set"
    assert shown["locale_ok"], f"{legacy} could not be set"
    # A text a codeset would break: the translation of a glade text, not ASCII in any of the
    # three languages, and read from the catalog, as a typed copy could drift from it.
    entries = catalog_entries(PO_DIR / po)
    add = entries["Add"]
    assert not add.isascii(), f"{po} translates Add as {add!r}, which breaks nothing"
    for lang, run in ((utf8, expected), (legacy, shown)):
        drawn = {text for texts in run["windows"].values() for text in texts}
        assert add in drawn, f"{lang} did not draw {add!r}"
    for what in ("windows", "menus", "file_dialogs"):
        assert shown[what] == expected[what], f"{legacy} draws {what} as {utf8} does not"
    # And the buttons of those dialogs are the catalog's, as the Spanish scenario holds them.
    assert expected["file_dialogs"] == expected_file_dialogs(entries)


# -- a source rule reads the text a call can show: the shared part (#619, #639) --

# What `Calls.where()` names the level of a module: the names assigned there are the module's.
MODULE = "<module>"


class Assignments(Calls):
    """`Calls`, and each name's assignments too, by where the assignment stands.

    A text reaches a button or a message through a name as often as it is written in the
    call, `message = "..."` and then `msgbox(message)`, so a rule that read only the call
    would pass the second form.
    """

    def __init__(self) -> None:
        super().__init__()
        self.assigned: dict[str, dict[str, list[ast.expr]]] = {}

    def _keep(self, target: ast.expr, value: ast.expr | None) -> None:
        if isinstance(target, ast.Name) and value is not None:
            self.assigned.setdefault(self.where(), {}).setdefault(target.id, []).append(value)

    def visit_Assign(self, node: ast.Assign) -> None:
        for target in node.targets:
            self._keep(target, node.value)
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign) -> None:
        self._keep(node.target, node.value)
        self.generic_visit(node)

    def visit_AugAssign(self, node: ast.AugAssign) -> None:
        self._keep(node.target, node.value)
        self.generic_visit(node)

    def visit_For(self, node: ast.For) -> None:
        """A loop over rows written out gives each name of its target what stands in its place
        in each row, as in `for label, handler in ((_("Close"), f), ...)`, which is how
        `BufferViewer` makes its buttons."""
        for row in node.iter.elts if isinstance(node.iter, ast.Tuple | ast.List) else []:
            if isinstance(node.target, ast.Tuple) and isinstance(row, ast.Tuple | ast.List):
                for target, value in zip(node.target.elts, row.elts, strict=False):
                    self._keep(target, value)
            else:
                self._keep(node.target, row)
        self.generic_visit(node)

    def names(self, where: str) -> dict[str, list[ast.expr]]:
        """What each name can be where `where` stands: the function's own assignments, and
        the module's for a name the function does not assign. A name assigned nowhere in the
        source is missing, and no literal."""
        return {**self.assigned.get(MODULE, {}), **self.assigned.get(where, {})}


def parse_source(source: str) -> Assignments:
    walker = Assignments()
    walker.visit(ast.parse(source))
    return walker


def callee(call: ast.Call) -> str | None:
    """The name a call is made by: `add_button` for `dialog.add_button(...)`."""
    function = call.func
    if isinstance(function, ast.Attribute):
        return function.attr
    return function.id if isinstance(function, ast.Name) else None


def literals(
    node: ast.expr,
    names: dict[str, list[ast.expr]],
    skip: frozenset[str] = frozenset(),
    seen: frozenset[str] = frozenset(),
) -> list[str]:
    """Each string literal an expression can be made of, bar those inside a call of `_`.

    Its own; either arm of a conditional, but not its test; the parts of an f-string, but
    not a field's format spec, where `{n:d}` holds no text; a call's arguments and its
    receiver, as `"{}".format(x)` and `_("..").format(x)` build their text from both; and
    what a name was assigned, from `names`. Not what a subscript is indexed with, `row["name"]`
    being a key, and not a field read, `CONFIG_DIRECTORY.path`, which is a value of the
    object and not text from the arguments that built it: following that one reached
    `os.getenv("HOME")`, a variable's name. Nor a name in `skip`, a constant that is no
    text, or one already followed on the way here, so that `a = b` and `b = a` end. Only
    `_` translates: `N_` marks a message and gives it back in English.
    """
    if isinstance(node, ast.Constant):
        return [node.value] if isinstance(node.value, str) else []
    if isinstance(node, ast.Name):
        if node.id in skip or node.id in seen:
            return []
        return [
            text
            for value in names.get(node.id, [])
            for text in literals(value, names, skip, seen | {node.id})
        ]
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Name) and node.func.id == "_":
            return []
        receiver = [node.func.value] if isinstance(node.func, ast.Attribute) else []
        parts = [*receiver, *node.args, *(each.value for each in node.keywords)]
        return [text for part in parts for text in literals(part, names, skip, seen)]
    if isinstance(node, ast.IfExp):
        return [*literals(node.body, names, skip, seen), *literals(node.orelse, names, skip, seen)]
    if isinstance(node, ast.FormattedValue | ast.Subscript):
        return literals(node.value, names, skip, seen)
    if isinstance(node, ast.Attribute):
        return []
    return [
        text
        for child in ast.iter_child_nodes(node)
        if isinstance(child, ast.expr)
        for text in literals(child, names, skip, seen)
    ]


# -- no button's text is a literal nobody translated (#619, #661) --

# A button draws the text it is given as it stands: `_Cancel` as Cancel in every language, and
# an icon's name, `document-save`, hyphen and all. A `gtk-` name is a stock id, which GTK
# translates, and is left alone.
# The calls whose first argument is a button's text. `set_label` is read whatever it is
# called on, a button, a menu item or a label: each draws what it is given, and GCM translates
# what it draws.
BUTTON_TEXT_FIRST = frozenset({"add_button", "new_with_label", "new_with_mnemonic", "set_label"})


def button_texts(parsed: Assignments) -> list[tuple[str, int, ast.expr]]:
    """Each text a source hands to a button, as (where, line, the expression that is the text).

    `add_button`, `new_with_label`, `new_with_mnemonic` and `set_label` take it as their first
    argument; `add_buttons` as every argument at an even place, each other one being a
    response; and each Gtk class whose name ends in `Button` as `label=`.
    """
    found: list[tuple[str, int, ast.expr]] = []
    for where, call in parsed.calls:
        name = callee(call)
        if name in BUTTON_TEXT_FIRST and call.args:
            found.append((where, call.lineno, call.args[0]))
        elif name == "add_buttons":
            found.extend((where, call.lineno, each) for each in call.args[::2])
        elif (gtk_attribute(call.func) or "").endswith("Button"):
            found.extend(
                (where, call.lineno, each.value) for each in call.keywords if each.arg == "label"
            )
    return found


def untranslated_button_texts(source: str) -> list[Finding]:
    """The text literals `source` hands to a button without a call of `_`, stock ids aside."""
    parsed = parse_source(source)
    found = {
        Finding(where, line, text)
        for where, line, expression in button_texts(parsed)
        for text in literals(expression, parsed.names(where))
        if holds_text(text) and not text.startswith("gtk-")
    }
    return sorted(found, key=lambda each: (each.line, each.what))


def test_no_button_text_in_app_is_untranslated() -> None:
    """`show_open_dialog` and Save Buffer gave `document-open` and `document-save` as their
    buttons' text, which drew as it stands: an icon name is no stock id (#619). `EntryDialog`
    and Save Transcript's progress gave `_OK` and `_Cancel` with no `_()`, so they read as
    English in every language (#661)."""
    found = untranslated_button_texts(APP.read_text(encoding="utf-8"))

    assert not found, (
        "these buttons are given a text with no call of _(), which they draw as written in "
        "every language; translate it and add it to every catalog (#619, #661):\n  "
        + "\n  ".join(map(str, found))
    )


def test_app_hands_the_rule_some_button_texts() -> None:
    """Guards the guard: a rule that found no button would pass with every one in the file."""
    texts = button_texts(parse_source(APP.read_text(encoding="utf-8")))

    assert len(texts) >= 4, [(where, line) for where, line, _ in texts]


UNTRANSLATED_BUTTONS = {
    "a literal": ('d.add_button("document-save", 1)', ["document-save"]),
    "the label of a Gtk.Button": ('Gtk.Button(label="edit-copy-symbolic")', ["edit-copy-symbolic"]),
    "every text add_buttons is given": (
        'd.add_buttons("window-close", 1, "document-open", 2)',
        ["document-open", "window-close"],
    ),
    "either arm of a conditional": (
        'd.add_button("document-save" if a else "document-open", 1)',
        ["document-open", "document-save"],
    ),
    "a name assigned in the function": (
        'def f(d):\n    name = "document-open"\n    d.add_button(name, 1)\n',
        ["document-open"],
    ),
    "a module constant": (
        'NAME = "document-open"\ndef f(d):\n    d.add_button(NAME, 1)\n',
        ["document-open"],
    ),
    "a label given to the constructor": (
        'Gtk.Button.new_with_label("document-save")',
        ["document-save"],
    ),
    "a label with a mnemonic": ('Gtk.Button.new_with_mnemonic("go-next")', ["go-next"]),
    "a check button's label": ('Gtk.CheckButton(label="view-refresh")', ["view-refresh"]),
    "a plain label": ('d.add_button("_Cancel", 1)', ["_Cancel"]),
    "a label that is a word": ('Gtk.Button(label="Cancel")', ["Cancel"]),
    "a menu button's label": ('Gtk.MenuButton(label="Snippets")', ["Snippets"]),
    "a label set later": ('button.set_label("Stop")', ["Stop"]),
    "a label marked and not translated": ('Gtk.Button(label=N_("Stop"))', ["Stop"]),
    "text beside a name": ('Gtk.Button(label=f"Copy {name}")', ["Copy "]),
    "a row of a loop": (
        'def f():\n    for label, act in ((_("Close"), g), ("Copy all", h)):\n'
        "        Gtk.Button(label=label)\n",
        ["Copy all"],
    ),
}

TRANSLATED_BUTTONS = {
    "a stock id, which GTK translates": 'd.add_button("gtk-save", 1)',
    "a translated label": 'd.add_button(_("_Save"), 1)',
    "a translated label in either arm": 'd.add_button(_("_Save") if a else _("_Open"), 1)',
    "a button made from an icon": 'Gtk.Button.new_from_icon_name("edit-copy", 1)',
    "an image of an icon": 'Gtk.Image.new_from_icon_name("document-save", 1)',
    "a name the function translates over the module's": (
        'NAME = "document-open"\ndef f(d):\n    NAME = _("_Open")\n    d.add_button(NAME, 1)\n'
    ),
    "a name that is assigned from another": (
        "def f(d):\n    a = b\n    b = a\n    d.add_button(a, 1)\n"
    ),
    "a label of names and signs": 'Gtk.CheckButton(label=f"{key.title()} ({program})")',
    "a loop over translated labels": (
        'def f():\n    for label, act in ((_("Copy all"), g),):\n        Gtk.Button(label=label)\n'
    ),
    "a label of another widget": 'Gtk.Label(label="document-save")',
}


@pytest.mark.parametrize(
    ("source", "texts"), list(UNTRANSLATED_BUTTONS.values()), ids=list(UNTRANSLATED_BUTTONS)
)
def test_the_button_rule_flags_a_text_with_no_translation_however_it_is_given(
    source: str, texts: list[str]
) -> None:
    assert [each.what for each in untranslated_button_texts(source)] == texts


@pytest.mark.parametrize("source", list(TRANSLATED_BUTTONS.values()), ids=list(TRANSLATED_BUTTONS))
def test_the_button_rule_leaves_a_translated_label_alone(source: str) -> None:
    assert untranslated_button_texts(source) == []


def test_the_button_rule_names_the_line_and_the_function() -> None:
    source = "x = 1\n\n\ndef f(d):\n    y = 2\n    d.add_button('document-save', 1)\n"

    assert untranslated_button_texts(source) == [Finding("f", 6, "document-save")]


# -- what GCM says before its window opens is translated (#639) --

# The functions of `app.py` that say something before the window is there, named as
# `Calls.where()` names a function, a method with its class: the three checks `main()` runs
# first, `main()` itself, which prints WSLg's notice, and the line `update_visual` writes
# where there is no compositor. The key-file functions were here while they reported through
# a message box: they raise now, and a save or the window says it (#599). The catalog is bound
# by then: `bindtextdomain` runs when `app.py` is imported, and everything here runs after it.
STARTUP_FUNCTIONS = (
    "require_expect",
    "require_config_dir",
    "require_readable_config",
    "main",
    "Wmain.update_visual",
)
# What the rule reads, and in which functions: the start-up ones of `app.py`, and any of the
# other three files. `main.py`, `__main__.py` and `utils/wslg.py` print nothing themselves,
# so a call that shows text appearing in one is a new message, whatever function it is in.
CHECKED = {
    APP: STARTUP_FUNCTIONS,
    PACKAGE / "main.py": None,
    PACKAGE / "__main__.py": None,
    PACKAGE / "utils" / "wslg.py": None,
}
# Names the rule does not follow to what they were assigned, each with why it is no text.
NOT_TEXT = {"EXPECT_INSTALL_COMMAND": "a command to type as it is, which no catalog translates"}
# The writes to stderr outside STARTUP_FUNCTIONS, each with why it is not read as a message.
STDERR_FOR_A_LOG = {
    "Wmain.on_tab_scroll": "a debug line, marked [D]: for a log, not shown before the window"
}
# The calls that put text before a person, bar what is written to stderr: the helpers show
# their first argument and a `detail=` under it, and a secondary text is its argument.
MESSAGE_HELPERS = frozenset({"msgbox", "msginfo", "msgconfirm"})
SECONDARY_TEXTS = frozenset({"format_secondary_text", "format_secondary_markup"})
# A `{field}` of a format string, which holds a name or a number and no text to translate.
FORMAT_FIELD = re.compile(r"\{[^{}]*\}")


def is_stderr_write(call: ast.Call) -> bool:
    """Whether a call writes to stderr: `print(..., file=sys.stderr)` or `sys.stderr.write(...)`."""
    name = callee(call)
    if name == "print":
        return any(
            each.arg == "file" and ast.unparse(each.value) == "sys.stderr" for each in call.keywords
        )
    return (
        name == "write"
        and isinstance(call.func, ast.Attribute)
        and ast.unparse(call.func.value) == "sys.stderr"
    )


def shown_text(call: ast.Call) -> list[ast.expr]:
    """The expressions of a call that are text for a person to read, or none.

    A message dialog's `text=`, a secondary text's argument, a message helper's first
    argument and its `detail=`, and what `print` or `sys.stderr.write` is given for stderr.
    """
    name = callee(call)
    if name in MESSAGE_HELPERS:
        return [
            *call.args[:1],
            *(each.value for each in call.keywords if each.arg == "detail"),
        ]
    if name == "MessageDialog":
        return [each.value for each in call.keywords if each.arg == "text"]
    if name in SECONDARY_TEXTS:
        return call.args[:1]
    if is_stderr_write(call):
        return call.args if name == "print" else call.args[:1]
    return []


def holds_text(literal: str) -> bool:
    """Whether a literal has a letter outside its `{fields}`: `{path}: {error}` has none."""
    return any(character.isalpha() for character in FORMAT_FIELD.sub("", literal))


def untranslated_texts(source: str, functions: tuple[str, ...] | None) -> list[Finding]:
    """The text literals that reach a message box or stderr without a call of `_`.

    From the calls in `functions`, as `Calls.where()` names them, or from every call of the
    source where `functions` is None. A literal counts where it has a letter outside its
    `{fields}`, and is read wherever the text can come from: written in the call, either
    arm of a conditional, or assigned to a name the call is given.
    """
    parsed = parse_source(source)
    found = {
        Finding(where, call.lineno, text)
        for where, call in parsed.calls
        if functions is None or where in functions
        for expression in shown_text(call)
        for text in literals(expression, parsed.names(where), frozenset(NOT_TEXT))
        if holds_text(text)
    }
    return sorted(found, key=lambda each: (each.line, each.what))


def unchecked_stderr_writes(source: str, functions: tuple[str, ...] | None) -> list[Finding]:
    """Each write to stderr that stands in no function the rule above reads.

    A function the rule reads is in `functions`, and a write that is for a log is in
    `STDERR_FOR_A_LOG`. The text of any other is read by nobody. Where `functions` is None the
    rule reads every call of the file, so none is left unread.
    """
    found = [
        Finding(where, call.lineno, ast.unparse(call))
        for where, call in parse_source(source).calls
        if is_stderr_write(call)
        and functions is not None
        and where not in functions
        and where not in STDERR_FOR_A_LOG
    ]
    return sorted(found, key=lambda each: each.line)


def functions_defined(source: str) -> set[str]:
    """The functions of a source, named as `Calls.where()` names them: `main`, `Wmain.on_tab_scroll`."""
    found: set[str] = set()
    for node in ast.parse(source).body:
        if isinstance(node, ast.FunctionDef):
            found.add(node.name)
        elif isinstance(node, ast.ClassDef):
            found.update(
                f"{node.name}.{each.name}"
                for each in node.body
                if isinstance(each, ast.FunctionDef)
            )
    return found


def test_no_start_up_message_is_untranslated() -> None:
    """GCM said `You must install expect`, its advice and `System doesn't support
    transparency` in English under every locale (#639)."""
    found = {
        path.relative_to(REPO).as_posix(): [str(each) for each in findings]
        for path, functions in CHECKED.items()
        if (findings := untranslated_texts(path.read_text(encoding="utf-8"), functions))
    }

    assert not found, (
        "these literals reach a message box or stderr with no call of _(), so every locale "
        "reads them in English; translate them and add them to every catalog (#639):\n  "
        + "\n  ".join(f"{name}: {each}" for name, each in found.items())
    )


def test_every_start_up_function_is_a_function_of_app() -> None:
    """Guards the guard: a name that matches no function reads nothing."""
    missing = sorted(set(STARTUP_FUNCTIONS) - functions_defined(APP.read_text(encoding="utf-8")))

    assert not missing, f"STARTUP_FUNCTIONS names functions app.py does not define: {missing}"


def test_the_start_up_functions_show_the_rule_some_text() -> None:
    """Guards the guard: a rule that finds no call that shows text passes with any text."""
    parsed = parse_source(APP.read_text(encoding="utf-8"))
    shown = [
        where for where, call in parsed.calls if where in STARTUP_FUNCTIONS and shown_text(call)
    ]

    assert len(shown) >= 10, shown


def test_every_write_to_stderr_is_in_a_checked_function() -> None:
    """A write to stderr elsewhere in `app.py` is a message nobody has read for a translation.

    Each stands in a function the rule above reads, or in `STDERR_FOR_A_LOG` with the reason
    it is not a message: a person reads a new one and translates it, or lists it so.
    """
    unchecked = {
        path.relative_to(REPO).as_posix(): [str(each) for each in findings]
        for path, functions in CHECKED.items()
        if (findings := unchecked_stderr_writes(path.read_text(encoding="utf-8"), functions))
    }

    assert not unchecked, (
        "these write to stderr outside the functions test_no_start_up_message_is_untranslated "
        "reads: add the function to STARTUP_FUNCTIONS and translate the text, or list it in "
        f"STDERR_FOR_A_LOG with the reason it is for a log: {unchecked}"
    )


def test_each_write_for_a_log_is_still_a_write_to_stderr() -> None:
    """A removed write must come off the list, or the list outlives its reasons and excuses
    the next write that is made in its place, as `EXEMPT` does in test_dialog_parents."""
    written = {
        where
        for path in CHECKED
        for where, call in parse_source(path.read_text(encoding="utf-8")).calls
        if is_stderr_write(call)
    }

    stale = sorted(set(STDERR_FOR_A_LOG) - written)
    assert not stale, f"these functions write nothing to stderr now: {stale}"


def test_the_constant_the_rule_does_not_follow_is_one_app_assigns() -> None:
    """A name in `NOT_TEXT` that nothing assigns any more would excuse the next one of its name."""
    assigned = parse_source(APP.read_text(encoding="utf-8")).assigned.get(MODULE, {})

    assert sorted(set(NOT_TEXT) - set(assigned)) == []


# Each source with the texts the rule must find in it, and the sources it must leave alone.
UNTRANSLATED = {
    "text in an f-string beside a translated one": (
        'def require_expect():\n    print(f"{m}. Install it with: sudo", file=sys.stderr)\n',
        [". Install it with: sudo"],
    ),
    "a name assigned a text, given to a message dialog": (
        'def require_expect():\n    m = "You must install expect"\n    Gtk.MessageDialog(text=m)\n',
        ["You must install expect"],
    ),
    "a message box's f-string": (
        'def require_config_dir():\n    msgbox(f"Error trying to open the folder: {e}")\n',
        ["Error trying to open the folder: "],
    ),
    "a write to stderr": (
        'def main():\n    sys.stderr.write("System doesn\'t support transparency\\n")\n',
        ["System doesn't support transparency\n"],
    ),
    "a command given to a translated sentence": (
        "def require_expect():\n"
        '    print(_("Install it with: {}").format("sudo apt install expect"), file=sys.stderr)\n',
        ["sudo apt install expect"],
    ),
    "a module constant": (
        'MESSAGE = "You must install expect"\n'
        "def require_expect():\n"
        "    print(MESSAGE, file=sys.stderr)\n",
        ["You must install expect"],
    ),
    "a message marked and not translated": (
        'def require_expect():\n    print(N_("You must install expect"), file=sys.stderr)\n',
        ["You must install expect"],
    ),
    "either arm of a conditional": (
        'def main():\n    print("Install expect" if a else _("x"), file=sys.stderr)\n',
        ["Install expect"],
    ),
    "the detail of a message box": (
        'def main():\n    msgbox(_("x"), detail="Something went wrong")\n',
        ["Something went wrong"],
    ),
    "a secondary text": (
        'def main():\n    dialog.format_secondary_text("Something went wrong")\n',
        ["Something went wrong"],
    ),
    "a secondary text in markup": (
        'def main():\n    dialog.format_secondary_markup("<b>Something</b>")\n',
        ["<b>Something</b>"],
    ),
    "a confirmation": ('def main():\n    msgconfirm("Quit anyway?")\n', ["Quit anyway?"]),
    "a notice": ('def main():\n    msginfo("It worked")\n', ["It worked"]),
    "the second text print is given": (
        'def main():\n    print(_("x"), "Something went wrong", file=sys.stderr)\n',
        ["Something went wrong"],
    ),
    "a keyword given to a translated sentence": (
        'def main():\n    msgbox(_("{}").format(what="the key file"))\n',
        ["the key file"],
    ),
    "a text added to a name": (
        'def main():\n    m = _("x")\n    m += "Something went wrong"\n    msgbox(m)\n',
        ["Something went wrong"],
    ),
    "a name annotated with a text": (
        'def main():\n    m: str = "Something went wrong"\n    msgbox(m)\n',
        ["Something went wrong"],
    ),
}

TRANSLATED = {
    "a translated text beside an error": (
        "def require_config_dir():\n    msgbox(f\"{_('Invalid file')}: {e}\")\n"
    ),
    "a text that is translated as it is given": (
        "def main():\n    print(_(notice), file=sys.stderr)\n"
    ),
    "a name assigned a translated text": (
        'def require_expect():\n    m = _("x")\n    print(f"{m}\\n{d}", file=sys.stderr)\n'
    ),
    "a translated text and a line end": ('def main():\n    sys.stderr.write(_("x") + "\\n")\n'),
    "a command that no catalog translates": (
        'EXPECT_INSTALL_COMMAND = "sudo apt install expect"\n'
        "def require_expect():\n"
        '    print(_("Install it with: {}").format(EXPECT_INSTALL_COMMAND), file=sys.stderr)\n'
    ),
    "a format string of fields alone": (
        'def main():\n    msgbox("{path}: {error}".format(path=p, error=e))\n'
    ),
    "a field with a format spec": "def main():\n    msgbox(f\"{_('x')} {n:d}\")\n",
    "a log line": 'def main():\n    logger.debug("a log line, not shown")\n',
    "a call in a function that is not listed": 'def helper():\n    msgbox("x")\n',
    "a key that indexes": 'def main():\n    msgbox(_("x") + rows["name"])\n',
    "a name assigned from another": (
        "def main():\n    a = b\n    b = a\n    print(a, file=sys.stderr)\n"
    ),
    "a name the function translates over the module's": (
        'M = "Something went wrong"\ndef main():\n    M = _("x")\n    msgbox(M)\n'
    ),
    "a name assigned nowhere": "def main():\n    msgbox(message)\n",
    "text written to stdout": ('def main():\n    print("Something went wrong", file=sys.stdout)\n'),
    "a field of a constant built from a variable's name": (
        'CONFIG = resolve(os.getenv("HOME"))\ndef main():\n    msgbox(f"{CONFIG.path}: {e}")\n'
    ),
    "a conditional's test": ('def main():\n    msgbox(_("x") if a == "Something" else _("y"))\n'),
    "a message dialog's translated text": (
        "def require_expect():\n"
        '    Gtk.MessageDialog(modal=True, text=_("You must install expect"))\n'
    ),
}


@pytest.mark.parametrize(("source", "texts"), list(UNTRANSLATED.values()), ids=list(UNTRANSLATED))
def test_the_start_up_rule_flags_a_text_with_no_translation_however_it_is_given(
    source: str, texts: list[str]
) -> None:
    assert [each.what for each in untranslated_texts(source, STARTUP_FUNCTIONS)] == texts


@pytest.mark.parametrize("source", list(TRANSLATED.values()), ids=list(TRANSLATED))
def test_the_start_up_rule_leaves_a_translated_text_alone(source: str) -> None:
    assert untranslated_texts(source, STARTUP_FUNCTIONS) == []


def test_the_start_up_rule_reads_every_function_where_it_is_given_none() -> None:
    """As it reads `main.py`, `__main__.py` and `utils/wslg.py`, whose functions are all
    checked, bar `STARTUP_FUNCTIONS`, which names those of `app.py`."""
    source = 'def helper():\n    msgbox("x")\n'

    assert [each.what for each in untranslated_texts(source, None)] == ["x"]
    assert untranslated_texts(source.replace('"x"', '_("x")'), None) == []


def test_the_start_up_rule_names_the_line_and_the_function() -> None:
    source = (
        'x = 1\n\n\nclass Wmain:\n    def update_visual(self):\n        sys.stderr.write("hi")\n'
    )

    assert untranslated_texts(source, STARTUP_FUNCTIONS) == [
        Finding("Wmain.update_visual", 6, "hi")
    ]


@pytest.mark.parametrize(
    ("source", "where"),
    [
        pytest.param(
            'def helper():\n    print("x", file=sys.stderr)\n', ["helper"], id="a function"
        ),
        pytest.param(
            'def helper():\n    def inner():\n        sys.stderr.write("x")\n',
            ["helper"],
            id="a function nested in one",
        ),
        pytest.param(
            'class C:\n    def m(self):\n        sys.stderr.write("x")\n', ["C.m"], id="a method"
        ),
        pytest.param('sys.stderr.write("x")\n', ["<module>"], id="the module"),
        pytest.param('def main():\n    sys.stderr.write("x")\n', [], id="a start-up function"),
        pytest.param(
            'class Wmain:\n    def update_visual(self):\n        print("x", file=sys.stderr)\n',
            [],
            id="a start-up method",
        ),
        pytest.param(
            "class Wmain:\n    def on_tab_scroll(self):\n"
            '        sys.stderr.write("[D] on_tab_scroll")\n',
            [],
            id="a write for a log",
        ),
        pytest.param('def helper():\n    print("x")\n', [], id="stdout"),
        pytest.param('def helper():\n    logger.error("x")\n', [], id="a log"),
    ],
)
def test_the_sweep_finds_a_write_to_stderr_outside_the_functions_it_reads(
    source: str, where: list[str]
) -> None:
    found = unchecked_stderr_writes(source, STARTUP_FUNCTIONS)

    assert [each.where for each in found] == where


def test_the_sweep_leaves_a_file_whose_functions_are_all_read_alone() -> None:
    """Where `functions` is None the start-up rule reads every call, so no write is unread."""
    assert unchecked_stderr_writes('def helper():\n    print("x", file=sys.stderr)\n', None) == []

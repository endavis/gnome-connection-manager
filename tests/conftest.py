"""Shared pytest fixtures for importing gnome_connection_manager without GTK."""

from __future__ import annotations

import importlib
import os
import shutil
import sys
import types
from pathlib import Path
from typing import TYPE_CHECKING

import click.globals
import pytest

from tests import xdisplay

if TYPE_CHECKING:
    from collections.abc import Iterator

# The tests taken from pyproject-template import their helper as `agent_roster`. That works
# there because the template's tests/ is not a package, so pytest puts the folder itself on
# sys.path. GCM's is a package, `from tests import test_install` among others, so the
# folder goes on the path here, for them (#324).
sys.path.insert(0, str(Path(__file__).resolve().parent))

# Mutation memory limit (#1553). A mutant can turn a loop into one that never ends
# and keeps allocating. mutmut limits a mutant's CPU time, not its memory, so one
# such mutant used up the memory of a CI runner and of a developer machine. The
# limit is set here, once per test process, because every mutant is tested in a
# process that loads this file, whichever process isolation mutmut uses. A mutant
# that hits the limit fails with MemoryError, which counts as killed.
MUTATION_MEMORY_LIMIT_ENV = "MUTATION_MEMORY_LIMIT_MB"
MUTATION_MEMORY_LIMIT_DEFAULT_MB = 2048


def _mutation_memory_limit_mb() -> int:
    """Return the limit in megabytes from the environment, 0 for no limit."""
    raw = os.environ.get(MUTATION_MEMORY_LIMIT_ENV, "").strip()
    if not raw:
        return MUTATION_MEMORY_LIMIT_DEFAULT_MB
    try:
        megabytes = int(raw)
    except ValueError:
        megabytes = -1
    if megabytes < 0:
        raise pytest.UsageError(
            f"{MUTATION_MEMORY_LIMIT_ENV}={raw!r} is not valid: use a whole number of "
            "megabytes, or 0 for no limit"
        )
    return megabytes


def _limit_memory() -> None:
    """Limit the address space of this process, never loosening a limit already set."""
    megabytes = _mutation_memory_limit_mb()
    try:
        import resource  # absent on Windows
    except ImportError:
        return
    if not megabytes:
        return
    limit = megabytes * 1024**2
    try:
        soft, hard = resource.getrlimit(resource.RLIMIT_AS)
        # The soft limit never exceeds the hard one, so a soft limit above `limit`
        # is the only case that needs lowering, and `limit` is then below the hard one.
        if soft == resource.RLIM_INFINITY or soft > limit:
            resource.setrlimit(resource.RLIMIT_AS, (limit, hard))
    except (ValueError, OSError):
        # macOS may refuse RLIMIT_AS. A run without the limit is the run as it was.
        return


# mutmut is in sys.modules in every process that tests a mutant, and in none of a
# plain pytest run: this file loads before any test can import it.
if "mutmut" in sys.modules:
    _limit_memory()


# --- private display for the tests that drive real GTK -------------------------------
#
# A handful of tests deliberately spawn real Gtk/Vte windows and let them settle for a
# couple of seconds. On a live desktop -- WSLg in particular -- those windows map on the
# developer's screen and steal keyboard and pointer focus mid-run. Give them an Xvfb of
# their own instead: still a real X server driving real GTK, just not the one being
# looked at.
#
# With no Xvfb, because it is not installed or did not come up, the developer's desktop is
# not the fallback either (#603): the run clears DISPLAY and WAYLAND_DISPLAY, pins
# GDK_BACKEND=x11 and says why once on stderr, so the tests that need a display skip. CI
# installs xvfb and fails on any skip, so a CI image without it still fails there.
#
# This has to happen in pytest_configure, before collection: the tests gate themselves
# with @pytest.mark.skipif on DISPLAY and WAYLAND_DISPLAY, which is evaluated at import
# time, so setting or clearing them from a fixture would be too late to un-skip or skip
# them.
#
# Set GCM_TEST_REAL_DISPLAY=1 to keep the real desktop, which is what you want when
# measuring against the compositor GCM actually ships on.

_xvfb_process = None


def _withhold_the_desktop() -> None:
    """Keep a run that has no Xvfb off the developer's display, and say why once (#603).

    Called where `xdisplay.start()` returned None. A test gated on a display then skips, as
    it does on a machine with no screen, and nothing a test starts inherits a way to the
    desktop.
    """
    os.environ.pop("DISPLAY", None)
    os.environ.pop("WAYLAND_DISPLAY", None)
    # Popping the two is not enough, so the backend is pinned as the Xvfb branch pins it.
    # Measured (#603): with DISPLAY and WAYLAND_DISPLAY both unset and GDK_BACKEND unset, a
    # GTK 3 process still connected to $XDG_RUNTIME_DIR/wayland-0, libwayland's default
    # name, and so reached a Wayland session; with GDK_BACKEND=x11 it made no connection.
    # tests/test_conftest.py measures it again, against a socket of its own.
    os.environ["GDK_BACKEND"] = "x11"
    # `start()` is None for two reasons, and the message says which: there is no Xvfb on the
    # PATH, or there is one and it did not come up (no free display number, the process
    # exited, its lock never named it). `which` reads the PATH `start()` read.
    if shutil.which("Xvfb") is None:
        reason = "Xvfb is not installed"
        remedy = "Install the xvfb package, or set"
    else:
        reason = "Xvfb is installed but did not start"
        remedy = "Set"
    print(
        f"GCM tests: {reason}, so the tests that need a display are skipped. "
        f"{remedy} GCM_TEST_REAL_DISPLAY=1 to run them on your display.",
        file=sys.stderr,
    )


def pytest_configure(config):
    global _xvfb_process
    # Before any of the display handling, and before every early return below: HOME alone
    # no longer settles which directory GCM configures itself from (#192). A stray
    # XDG_CONFIG_HOME is absolute, so it survives a redirected HOME and sends the tests at
    # the real ~/.config/gcm -- and the real-GTK tests build a Wmain, which writes
    # .gcm.key. GitHub's runners set it; so do some desktops. Popping it here reaches the
    # subprocess tests too, which inherit this environment and set only HOME themselves.
    os.environ.pop("XDG_CONFIG_HOME", None)
    # The same goes for the three paths a GCM up to 2.3.0 gives its tabs (#636): its main()
    # set them with setdefault. A shell in such a tab inherits them, and app.py takes its
    # data folder from GCM_DATA_DIR when it is imported: the suite then read the running
    # GCM's data/ -- its glade file and scripts -- instead of the checkout's (#547). A
    # developer's own GCM may still be that old, so they go.
    for name in ("GCM_DATA_DIR", "GCM_GLADE_DIR", "GCM_SCRIPTS_DIR"):
        os.environ.pop(name, None)
    # mutmut makes every pytest run in its own process, setting MUTANT_UNDER_TEST for each:
    # its stats run, its clean run, then a forked child for each mutant. GTK stays
    # connected to the display it first opened, and pytest_unconfigure ends that run's
    # Xvfb: measured, the next run to draw a real window exited 1 with no message, and each
    # child would inherit the connection. So the real gi is kept out of mutmut's process,
    # and a test that asks for it with pytest.importorskip skips there (#326). A pytest a
    # test starts inherits the variable but not mutmut, and keeps the real gi: it makes
    # one run. The app_module fixture's stub replaces the None while a test uses it.
    if "MUTANT_UNDER_TEST" in os.environ and "mutmut" in sys.modules:
        sys.modules["gi"] = None
        # Nor does that process get an Xvfb: with the real gi kept out and the real-GTK
        # scenarios deselected, nothing there draws on one, measured, and each mutant's run
        # would start one. Before #628 that leaked. mutmut ends a mutant that runs too long
        # with SIGXCPU, then SIGKILL, so pytest_unconfigure never ran, and a day of local
        # runs left 109 Xvfbs running, on all but one of the display numbers
        # xdisplay.free_number tries (#341). An Xvfb now ends with the process that started
        # it, killed or not (#628). Nor the developer's display: a selected test that reached
        # it would open a window there for every mutant. A pytest a test starts has no mutmut
        # in it, and starts an Xvfb of its own.
        os.environ.pop("DISPLAY", None)
        os.environ.pop("WAYLAND_DISPLAY", None)
        return
    if os.environ.get("GCM_TEST_REAL_DISPLAY"):
        return
    # Under xdist this hook runs in the controller and again in every worker. The
    # controller configures first and workers inherit its environment, so they already
    # have DISPLAY pointing at the server it started. Starting one per worker would be
    # wasteful, and worse: picking a free display number is a check followed by a bind,
    # so two workers racing can choose the same number, and the one that loses falls
    # back to the developer's real desktop -- the exact thing this exists to prevent.
    if os.environ.get("PYTEST_XDIST_WORKER"):
        return
    started = xdisplay.start()
    if started is None:
        # No Xvfb, or it failed to come up. The developer's display is not the fallback
        # (#603): the real-GTK tests would map their windows on it, and under Wayland
        # take the session itself. They skip instead, and CI, which installs xvfb and
        # fails on a skip, still catches a missing one. The two returns above come first
        # on purpose: a run on the real display asked for it, and a worker already has
        # its controller's environment, and the one message the controller printed.
        _withhold_the_desktop()
        return
    _xvfb_process, display = started
    os.environ["DISPLAY"] = display
    os.environ["GDK_BACKEND"] = "x11"
    # WSLg exports both, and GTK prefers Wayland whenever WAYLAND_DISPLAY is set, which
    # would send the windows straight back to the real desktop.
    os.environ.pop("WAYLAND_DISPLAY", None)
    # A launcher that scales GCM under WSLg can export GDK_SCALE, and a shell in a GCM
    # tab inherits it; WSLg itself sets none. Wayland ignores it, but on X11 it is
    # applied, so a 1920x1080 screen reports a 960x540 workarea and the geometry
    # assertions are measuring a screen that does not exist.
    os.environ.pop("GDK_SCALE", None)
    os.environ.pop("GDK_DPI_SCALE", None)


def pytest_unconfigure(config):
    global _xvfb_process
    if _xvfb_process is None:
        return
    xdisplay.stop(_xvfb_process)
    _xvfb_process = None


class DummyAttribute:
    """Generic attribute acting as callable, namespace, and GTK-compatible base."""

    def __init__(self):
        self._attrs: dict[str, DummyAttribute] = {}

    def __call__(self, *args, **kwargs):
        return self

    def __getattr__(self, name: str):
        attr = self._attrs.get(name)
        if attr is None:
            attr = DummyAttribute()
            self._attrs[name] = attr
        return attr

    def __setattr__(self, name: str, value):
        if name == "_attrs":
            super().__setattr__(name, value)
        else:
            self._attrs[name] = value

    def __or__(self, other):
        return self

    __ror__ = __or__

    def __mro_entries__(self, bases):
        return (object,)


class DummyModule(types.ModuleType):
    """Module whose attributes lazily materialize into DummyAttribute objects."""

    def __init__(self, name: str):
        super().__init__(name)
        self._attributes: dict[str, object] = {}

    def __getattr__(self, name: str):
        attr = self._attributes.get(name)
        if attr is None:
            attr = DummyAttribute()
            self._attributes[name] = attr
        return attr

    def __setattr__(self, name: str, value):
        if name in {"_attributes", "__name__", "__doc__"}:
            super().__setattr__(name, value)
        else:
            self._attributes[name] = value


def make_gtk_class(name: str):
    class _Widget:
        def __init__(self, *args, **kwargs):
            pass

        def set_transient_for(self, *_args, **_kwargs):
            pass

        def set_application(self, *_args, **_kwargs):
            pass

        def show_all(self):
            pass

        def present(self):
            pass

        # The dialog surface save_session_transcript drives. Every method here is
        # asserted against the real Gtk.Dialog in test_transcript.py -- a fake that
        # offers something GTK lacks is how #30 and #41 shipped.
        def set_icon_from_file(self, *_args, **_kwargs):
            pass

        def add_button(self, *_args, **_kwargs):
            pass

        def get_content_area(self):
            return _Widget()

        def pack_start(self, *_args, **_kwargs):
            pass

        def connect(self, *_args, **_kwargs):
            return 0

        def destroy(self):
            pass

    _Widget.__name__ = name
    return _Widget


class DummyMessageDialog:
    def __init__(self, *args, **kwargs):
        self.value = kwargs.get("text")

    def set_icon_from_file(self, *args, **_kwargs):
        pass

    def run(self):
        return 0

    def destroy(self):
        pass


class DummyBuilder:
    def set_translation_domain(self, *_args, **_kwargs):
        pass

    def expose_object(self, *_args, **_kwargs):
        pass

    def add_objects_from_file(self, *_args, **_kwargs):
        pass

    def get_object(self, *_args, **_kwargs):
        return make_gtk_class("GtkWidget")()


class DummyTerminal:
    def spawn_async(self, *args, **kwargs):
        pass

    def feed_child(self, *args, **kwargs):
        pass

    def feed_child_binary(self, *args, **kwargs):
        pass


class DummyRGBA:
    def __init__(self):
        self.red = 0
        self.green = 0
        self.blue = 0

    def to_color(self):
        return object()


@pytest.fixture
def app_module(monkeypatch: pytest.MonkeyPatch, tmp_path: Path):
    """Import gnome_connection_manager.app with stubbed gi modules."""
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setattr(os, "system", lambda *_args, **_kwargs: 0)

    fake_gi = types.ModuleType("gi")
    fake_gi.require_version = lambda *args, **kwargs: None
    repository = types.ModuleType("gi.repository")
    fake_gi.repository = repository

    gtk_module = DummyModule("Gtk")
    gtk_module.MessageDialog = DummyMessageDialog
    gtk_module.Builder = DummyBuilder
    gtk_module.Window = make_gtk_class("GtkWindow")
    gtk_module.Dialog = make_gtk_class("GtkDialog")
    gtk_module.Application = make_gtk_class("GtkApplication")
    gtk_module.HBox = make_gtk_class("GtkHBox")
    gtk_module.TextView = make_gtk_class("GtkTextView")
    gtk_module.CellEditable = make_gtk_class("GtkCellEditable")
    gtk_module.CellRendererText = make_gtk_class("GtkCellRendererText")
    gtk_module.ButtonsType = types.SimpleNamespace(OK=1, OK_CANCEL=2)
    gtk_module.MessageType = types.SimpleNamespace(ERROR=0, QUESTION=1, WARNING=2, INFO=3)
    gtk_module.ResponseType = types.SimpleNamespace(OK=1, CANCEL=2)
    gtk_module.events_pending = lambda: False

    gdk_module = DummyModule("Gdk")
    gdk_module.ModifierType = types.SimpleNamespace(
        CONTROL_MASK=1, SHIFT_MASK=2, MOD1_MASK=4, SUPER_MASK=8
    )
    gdk_module.ScrollDirection = types.SimpleNamespace(UP=0, DOWN=1, LEFT=2, RIGHT=3, SMOOTH=4)
    gdk_module.RGBA = DummyRGBA
    gdk_module.Color = object
    gdk_module.keyval_name = lambda *_args, **_kwargs: "KEY"

    gio_module = DummyModule("Gio")
    glib_module = DummyModule("GLib")
    gobject_module = DummyModule("GObject")
    pango_module = DummyModule("Pango")

    vte_module = DummyModule("Vte")
    vte_module.Terminal = DummyTerminal
    vte_module.MAJOR_VERSION = 0
    vte_module.MINOR_VERSION = 60
    vte_module.PtyFlags = types.SimpleNamespace(DEFAULT=0)
    vte_module.Format = types.SimpleNamespace(TEXT=0, HTML=1)
    vte_module.EraseBinding = types.SimpleNamespace(AUTO=0, BS=1, DEL=2)

    class DummyRegex:
        @staticmethod
        def new_for_search(*_args, **_kwargs):
            return object()

        @staticmethod
        def new_for_match(*_args, **_kwargs):
            return object()

    vte_module.Regex = DummyRegex

    for name, module in {
        "Gtk": gtk_module,
        "Gdk": gdk_module,
        "Gio": gio_module,
        "GLib": glib_module,
        "GObject": gobject_module,
        "Pango": pango_module,
        "Vte": vte_module,
    }.items():
        setattr(repository, name, module)
        monkeypatch.setitem(sys.modules, f"gi.repository.{name}", module)

    # app.py imports GtkVnc and GdkX11 optionally. The stub repository has neither, so
    # Python would look in sys.modules and take the real module a test on the same xdist
    # worker had imported (#528). A None entry makes the import fail, so both are None.
    for optional in ("GtkVnc", "GdkX11"):
        monkeypatch.setitem(sys.modules, f"gi.repository.{optional}", None)

    monkeypatch.setitem(sys.modules, "gi", fake_gi)
    monkeypatch.setitem(sys.modules, "gi.repository", repository)

    sys.modules.pop("gnome_connection_manager.app", None)
    module = importlib.import_module("gnome_connection_manager.app")

    # Nothing is shimmed here on purpose. This fixture used to replace
    # base64.b64encode with one that accepted str, and app.xor with one that accepted
    # bytes, so that the legacy XOR helpers appeared to round-trip. They never did on
    # Python 3 -- both raised TypeError, swallowed it and returned "" -- and because
    # monkeypatch.setattr(module.base64, ...) mutates the stdlib module object, the
    # shim applied to the whole test session rather than to the fake. That is the same
    # drift between a fake and the real API that caused #30 and #41, and it hid #141
    # until the functions were read against production.

    return module


@pytest.fixture(autouse=True)
def _isolated_click_context() -> Iterator[None]:
    """Give each test an empty click context stack, and restore the previous one.

    mutmut 3.10 runs its stats pass inside its own ``run`` click command, so
    ``click.get_current_context(silent=True)`` returns mutmut's context instead of
    ``None``. A test that writes ``ctx.meta`` or pushes a context then leaks into
    later tests, and only under mutmut (pyproject-template#1387).

    click has no public API to clear the stack; ``click.globals._local.stack`` is
    the private list it lives in. ``_local`` is read directly, so a click release
    that renames it raises ``AttributeError`` here rather than silently isolating
    nothing; ``tests/test_conftest_click_isolation.py`` also asserts it exists.
    """
    local = click.globals._local
    had_stack = hasattr(local, "stack")
    original = getattr(local, "stack", None)
    local.stack = []
    try:
        yield
    finally:
        if had_stack:
            local.stack = original
        else:
            del local.stack


@pytest.fixture(autouse=True)
def _isolated_git_config(tmp_path_factory: pytest.TempPathFactory) -> Iterator[None]:
    """Make every git subprocess ignore the developer's global and system config.

    A developer's ``tag.gpgsign`` / ``commit.gpgsign`` / hooks would otherwise
    make tests that run real ``git commit`` or ``git tag`` in ``tmp_path``
    repositories depend on the machine (pyproject-template#1292).

    It sets and restores only its own two variables, without ``monkeypatch``: as the
    first autouse fixture to ask for ``monkeypatch``, this one would hold it until
    after a module's own fixtures had put the environment back, and its undo would
    then delete a variable a test had set with it. Measured, that broke
    ``tests/test_main.py``'s check that its tests leave the environment as found.
    """
    config = tmp_path_factory.mktemp("git-config") / "gitconfig"
    config.write_text("", encoding="utf-8")
    values = {"GIT_CONFIG_GLOBAL": str(config), "GIT_CONFIG_NOSYSTEM": "1"}
    saved = {name: os.environ.get(name) for name in values}
    os.environ.update(values)
    try:
        yield
    finally:
        for name, value in saved.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value

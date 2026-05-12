"""AdwApplication subclass for Stacks."""
from __future__ import annotations

import logging
import os

from gi.repository import Adw, Gdk, Gio, Gtk

from .async_utils import BackgroundRunner
from .settings import APP_ID, Settings
from .window import StacksWindow

log = logging.getLogger(__name__)

COLOR_SCHEME_MAP = {
    "follow-system": Adw.ColorScheme.DEFAULT,
    "force-light": Adw.ColorScheme.FORCE_LIGHT,
    "force-dark": Adw.ColorScheme.FORCE_DARK,
}


class StacksApplication(Adw.Application):
    """Top-level application object."""

    def __init__(self, version: str) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
            resource_base_path="/land/rob/stacks",
        )
        self.version = version
        self.settings = Settings.get_default()
        self.window: StacksWindow | None = None
        self.runner: BackgroundRunner | None = None

        self._setup_actions()
        self._apply_color_scheme()
        self.settings.connect("color-scheme", self._apply_color_scheme)

    # GApplication overrides -----------------------------------------------------------

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        self.runner = BackgroundRunner(name="stacks-bg")
        self._load_css()

    def do_activate(self) -> None:
        if self.window is None:
            self.window = StacksWindow(application=self)
            self.settings.restore_window(self.window)
        self.window.present()

    def do_open(self, files, n_files, hint) -> None:
        self.do_activate()
        for f in files:
            path = f.get_path()
            if path and self.window is not None:
                self.window.open_local_book(path)

    def do_shutdown(self) -> None:
        if self.window is not None:
            self.settings.remember_window(self.window)
        if self.runner is not None:
            self.runner.stop()
            self.runner = None
        Adw.Application.do_shutdown(self)

    # Setup ----------------------------------------------------------------------------

    def _setup_actions(self) -> None:
        actions = [
            ("about", self._on_about, None),
            ("preferences", self._on_preferences, ("<Primary>comma",)),
            ("sign-out", self._on_sign_out, None),
            ("quit", lambda *_: self.quit(), ("<Primary>q",)),
        ]
        for name, callback, accels in actions:
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", callback)
            self.add_action(action)
            if accels:
                self.set_accels_for_action(f"app.{name}", list(accels))

    def _load_css(self) -> None:
        provider = Gtk.CssProvider()
        provider.load_from_resource("/land/rob/stacks/css/style.css")
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(),
            provider,
            Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION,
        )

    def _apply_color_scheme(self, *_args) -> None:
        scheme = COLOR_SCHEME_MAP.get(self.settings.color_scheme, Adw.ColorScheme.DEFAULT)
        self.get_style_manager().set_color_scheme(scheme)

    # Action callbacks -----------------------------------------------------------------

    def _on_about(self, *_args) -> None:
        about = Adw.AboutDialog(
            application_name="Stacks",
            application_icon=APP_ID,
            developer_name="The Stacks Contributors",
            version=self.version,
            copyright="© 2026 The Stacks Contributors",
            license_type=Gtk.License.GPL_3_0,
            website="https://github.com/rob-land/stacks",
            issue_url="https://github.com/rob-land/stacks/issues",
        )
        about.present(self.window)

    def _on_preferences(self, *_args) -> None:
        from .preferences import StacksPreferencesWindow
        prefs = StacksPreferencesWindow()
        prefs.present(self.window)

    def _on_sign_out(self, *_args) -> None:
        if self.window is not None:
            self.window.sign_out()

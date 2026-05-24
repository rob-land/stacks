"""Preferences dialog."""
from __future__ import annotations

from gi.repository import Adw, GLib, Gtk

from .settings import Settings

COLOR_SCHEME_INDEX = {"follow-system": 0, "force-light": 1, "force-dark": 2}
COLOR_SCHEME_REVERSE = {v: k for k, v in COLOR_SCHEME_INDEX.items()}

DICTIONARY_INDEX = {"wiktionary": 0, "dictionaryapi": 1}
DICTIONARY_REVERSE = {v: k for k, v in DICTIONARY_INDEX.items()}


@Gtk.Template(resource_path="/land/rob/stacks/ui/preferences.ui")
class StacksPreferencesWindow(Adw.PreferencesDialog):
    __gtype_name__ = "StacksPreferencesWindow"

    color_scheme_row: Adw.ComboRow = Gtk.Template.Child()
    font_family_row: Adw.ComboRow = Gtk.Template.Child()
    font_size_row: Adw.SpinRow = Gtk.Template.Child()
    line_height_row: Adw.SpinRow = Gtk.Template.Child()
    page_margin_row: Adw.SpinRow = Gtk.Template.Child()
    dictionary_source_row: Adw.ComboRow = Gtk.Template.Child()
    e_ink_row: Adw.SwitchRow = Gtk.Template.Child()
    keep_screen_on_row: Adw.SwitchRow = Gtk.Template.Child()
    server_row: Adw.ActionRow = Gtk.Template.Child()
    account_row: Adw.ActionRow = Gtk.Template.Child()
    sign_out_button: Gtk.Button = Gtk.Template.Child()

    def __init__(self) -> None:
        super().__init__()
        self.settings = Settings.get_default()

        self.color_scheme_row.set_selected(COLOR_SCHEME_INDEX.get(self.settings.color_scheme, 0))
        self.color_scheme_row.connect("notify::selected", self._on_color_scheme_changed)

        self._select_combo(self.font_family_row, self.settings.font_family)
        self.font_family_row.connect("notify::selected", self._on_font_family_changed)

        self.font_size_row.set_value(self.settings.font_size)
        self.font_size_row.connect("notify::value", self._on_font_size_changed)

        self.line_height_row.set_value(self.settings.line_height)
        self.line_height_row.connect("notify::value", self._on_line_height_changed)

        self.page_margin_row.set_value(self.settings.page_margin)
        self.page_margin_row.connect("notify::value", self._on_page_margin_changed)

        self.dictionary_source_row.set_selected(
            DICTIONARY_INDEX.get(self.settings.dictionary_source, 0)
        )
        self.dictionary_source_row.connect("notify::selected", self._on_dictionary_changed)

        self.e_ink_row.set_active(self.settings.e_ink_mode)
        self.e_ink_row.connect("notify::active", self._on_e_ink_changed)

        self.keep_screen_on_row.set_active(self.settings.keep_screen_on)
        self.keep_screen_on_row.connect("notify::active", self._on_keep_screen_on_changed)

        self.server_row.set_subtitle(GLib.markup_escape_text(self.settings.server_url or "—"))
        self.account_row.set_subtitle(GLib.markup_escape_text(self.settings.username or "—"))
        self.sign_out_button.connect("clicked", self._on_sign_out_clicked)

    def _select_combo(self, row: Adw.ComboRow, value: str) -> None:
        model = row.get_model()
        for i in range(model.get_n_items()):
            if model.get_string(i) == value:
                row.set_selected(i)
                return

    def _on_color_scheme_changed(self, row, _spec) -> None:
        self.settings.color_scheme = COLOR_SCHEME_REVERSE.get(row.get_selected(), "follow-system")

    def _on_font_family_changed(self, row, _spec) -> None:
        model = row.get_model()
        self.settings.font_family = model.get_string(row.get_selected())

    def _on_font_size_changed(self, row, _spec) -> None:
        self.settings.font_size = int(row.get_value())

    def _on_line_height_changed(self, row, _spec) -> None:
        self.settings.line_height = float(row.get_value())

    def _on_page_margin_changed(self, row, _spec) -> None:
        self.settings.page_margin = int(row.get_value())

    def _on_dictionary_changed(self, row, _spec) -> None:
        self.settings.dictionary_source = DICTIONARY_REVERSE.get(row.get_selected(), "wiktionary")

    def _on_e_ink_changed(self, row, _spec) -> None:
        self.settings.e_ink_mode = row.get_active()

    def _on_keep_screen_on_changed(self, row, _spec) -> None:
        self.settings.keep_screen_on = row.get_active()

    def _on_sign_out_clicked(self, _btn) -> None:
        app = self.get_root().get_application() if self.get_root() else None
        if app is not None:
            app.activate_action("sign-out", None)
        self.close()

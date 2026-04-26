"""Login + server discovery screen."""
from __future__ import annotations

import logging
import threading
from typing import Optional

from gi.repository import Adw, GLib, GObject, Gtk

from ..jellyfin.client import JellyfinClient, JellyfinError
from ..jellyfin.discovery import DiscoveredServer, ServerDiscovery
from ..settings import Settings

log = logging.getLogger(__name__)


@Gtk.Template(resource_path="/io/github/robland/Finlit/ui/login.ui")
class FinlitLoginView(Adw.Bin):
    __gtype_name__ = "FinlitLoginView"

    __gsignals__ = {
        "authenticated": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    servers_list: Gtk.ListBox = Gtk.Template.Child()
    rescan_button: Gtk.Button = Gtk.Template.Child()
    discovery_spinner: Gtk.Spinner = Gtk.Template.Child()
    server_url_row: Adw.EntryRow = Gtk.Template.Child()
    username_row: Adw.EntryRow = Gtk.Template.Child()
    password_row: Adw.PasswordEntryRow = Gtk.Template.Child()
    login_button: Gtk.Button = Gtk.Template.Child()
    status_label: Gtk.Label = Gtk.Template.Child()

    def __init__(self, *, window) -> None:
        super().__init__()
        self.window = window
        self.settings = Settings.get_default()
        self.server_url_row.set_text(self.settings.server_url)
        self.username_row.set_text(self.settings.username)
        self.login_button.connect("clicked", self._on_login_clicked)
        self.rescan_button.connect("clicked", lambda *_: self._start_discovery())
        self._discovery: ServerDiscovery | None = None
        self._start_discovery()

    def _start_discovery(self) -> None:
        # Reset list
        for row in list(self.servers_list):
            self.servers_list.remove(row)
        self.discovery_spinner.set_visible(True)
        self.discovery_spinner.start()
        self._discovery = ServerDiscovery(on_server=lambda s: GLib.idle_add(self._add_server_row, s))
        self._discovery.start()
        # Stop spinning after a few seconds
        GLib.timeout_add_seconds(4, self._stop_spinner)

    def _stop_spinner(self) -> bool:
        self.discovery_spinner.stop()
        self.discovery_spinner.set_visible(False)
        return False

    def _add_server_row(self, server: DiscoveredServer) -> bool:
        row = Adw.ActionRow(title=server.name, subtitle=server.url, activatable=True)
        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        row.connect("activated", lambda *_: self._select_server(server))
        self.servers_list.append(row)
        return False

    def _select_server(self, server: DiscoveredServer) -> None:
        self.server_url_row.set_text(server.url)
        self.username_row.grab_focus()

    def _set_status(self, message: str, *, error: bool = True) -> None:
        self.status_label.set_label(message)
        self.status_label.set_visible(True)
        if error:
            self.status_label.add_css_class("error")
        else:
            self.status_label.remove_css_class("error")

    def _on_login_clicked(self, _btn) -> None:
        url = self.server_url_row.get_text().strip()
        username = self.username_row.get_text().strip()
        password = self.password_row.get_text()
        if not url or not username:
            self._set_status("Server URL and username are required.")
            return
        self.login_button.set_sensitive(False)
        self.status_label.set_visible(False)
        threading.Thread(
            target=self._do_login,
            args=(url, username, password),
            daemon=True,
            name="finlit-login",
        ).start()

    def _do_login(self, url: str, username: str, password: str) -> None:
        try:
            client = JellyfinClient(
                base_url=url,
                device_id=self.settings.device_id,
            )
            client.system_info()  # validate URL early
            client.authenticate(username, password)
            self.settings.server_url = url
            self.settings.username = username
            GLib.idle_add(self._on_login_success, client)
        except JellyfinError as exc:
            GLib.idle_add(self._on_login_failure, str(exc))
        except Exception as exc:
            log.exception("Login failed")
            GLib.idle_add(self._on_login_failure, f"Could not reach server: {exc}")

    def _on_login_success(self, client: JellyfinClient) -> bool:
        self.login_button.set_sensitive(True)
        self.window.library_manager.remember_credentials(self.settings.username, client.token or "")
        self.emit("authenticated", client)
        return False

    def _on_login_failure(self, message: str) -> bool:
        self.login_button.set_sensitive(True)
        self._set_status(message)
        return False

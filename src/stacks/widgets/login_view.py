"""Login + server discovery screen."""
from __future__ import annotations

import logging
import threading
from typing import Optional

from gi.repository import Adw, GLib, GObject, Gtk

from ..jellyfin.client import JellyfinAuthError, JellyfinClient, JellyfinError
from ..jellyfin.discovery import DiscoveredServer, ServerDiscovery
from ..settings import Settings

log = logging.getLogger(__name__)

# How often we ask the server whether the user has approved the Quick Connect
# code yet. Jellyfin's reference clients poll every 3–5s; we sit at the lower
# end so the UI feels responsive after the user enters the code.
QUICK_CONNECT_POLL_INTERVAL_SECONDS = 3


@Gtk.Template(resource_path="/land/rob/stacks/ui/login.ui")
class StacksLoginView(Adw.Bin):
    __gtype_name__ = "StacksLoginView"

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
    quick_connect_button: Gtk.Button = Gtk.Template.Child()
    quick_connect_box: Gtk.Box = Gtk.Template.Child()
    quick_connect_code_label: Gtk.Label = Gtk.Template.Child()
    quick_connect_status_label: Gtk.Label = Gtk.Template.Child()
    quick_connect_spinner: Gtk.Spinner = Gtk.Template.Child()
    quick_connect_cancel_button: Gtk.Button = Gtk.Template.Child()
    status_label: Gtk.Label = Gtk.Template.Child()

    def __init__(self, *, window) -> None:
        super().__init__()
        self.window = window
        self.settings = Settings.get_default()
        self.server_url_row.set_text(self.settings.server_url)
        self.username_row.set_text(self.settings.username)
        self.login_button.connect("clicked", self._on_login_clicked)
        self.quick_connect_button.connect("clicked", self._on_quick_connect_clicked)
        self.quick_connect_cancel_button.connect("clicked", self._on_quick_connect_cancel)
        self.rescan_button.connect("clicked", lambda *_: self._start_discovery())
        self._discovery: ServerDiscovery | None = None
        self._qc_client: JellyfinClient | None = None
        self._qc_secret: str | None = None
        self._qc_poll_source: int = 0
        self._qc_cancelled = False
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
        row = Adw.ActionRow(
            title=GLib.markup_escape_text(server.name),
            subtitle=GLib.markup_escape_text(server.url),
            activatable=True,
        )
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
        self._set_inputs_sensitive(False)
        self.status_label.set_visible(False)
        threading.Thread(
            target=self._do_login,
            args=(url, username, password),
            daemon=True,
            name="stacks-login",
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
        self._set_inputs_sensitive(True)
        self.window.library_manager.remember_credentials(self.settings.username, client.token or "")
        self.emit("authenticated", client)
        return False

    def _on_login_failure(self, message: str) -> bool:
        self._set_inputs_sensitive(True)
        self._set_status(message)
        return False

    # Quick Connect -----------------------------------------------------------

    def _set_inputs_sensitive(self, sensitive: bool) -> None:
        for w in (
            self.login_button,
            self.quick_connect_button,
            self.server_url_row,
            self.username_row,
            self.password_row,
        ):
            w.set_sensitive(sensitive)

    def _on_quick_connect_clicked(self, _btn) -> None:
        url = self.server_url_row.get_text().strip()
        if not url:
            self._set_status("Server URL is required for Quick Connect.")
            return
        self._set_inputs_sensitive(False)
        self.status_label.set_visible(False)
        self._qc_cancelled = False
        threading.Thread(
            target=self._do_quick_connect_initiate,
            args=(url,),
            daemon=True,
            name="stacks-quick-connect",
        ).start()

    def _do_quick_connect_initiate(self, url: str) -> None:
        try:
            client = JellyfinClient(
                base_url=url,
                device_id=self.settings.device_id,
            )
            client.system_info()  # validate URL early
            if not client.quick_connect_enabled():
                raise JellyfinError("Quick Connect is not enabled on this server.")
            state = client.quick_connect_initiate()
            secret = state.get("Secret") or ""
            code = state.get("Code") or ""
            if not secret or not code:
                raise JellyfinError("Server did not return a Quick Connect code.")
            self.settings.server_url = url
            GLib.idle_add(self._on_quick_connect_ready, client, secret, code)
        except JellyfinError as exc:
            GLib.idle_add(self._on_quick_connect_failure, str(exc))
        except Exception as exc:
            log.exception("Quick Connect initiation failed")
            GLib.idle_add(self._on_quick_connect_failure, f"Could not reach server: {exc}")

    def _on_quick_connect_ready(
        self,
        client: JellyfinClient,
        secret: str,
        code: str,
    ) -> bool:
        if self._qc_cancelled:
            return False
        self._qc_client = client
        self._qc_secret = secret
        self.quick_connect_code_label.set_label(code)
        self.quick_connect_status_label.set_label("Waiting for approval…")
        self.quick_connect_box.set_visible(True)
        self.quick_connect_spinner.start()
        self._qc_poll_source = GLib.timeout_add_seconds(
            QUICK_CONNECT_POLL_INTERVAL_SECONDS, self._poll_quick_connect
        )
        return False

    def _poll_quick_connect(self) -> bool:
        if self._qc_cancelled or self._qc_client is None or not self._qc_secret:
            return False
        threading.Thread(
            target=self._do_quick_connect_check,
            args=(self._qc_client, self._qc_secret),
            daemon=True,
            name="stacks-quick-connect-poll",
        ).start()
        # Re-arm the timer; the worker thread will stop the loop via
        # _finish_quick_connect / _on_quick_connect_failure when the flow
        # resolves.
        return True

    def _do_quick_connect_check(self, client: JellyfinClient, secret: str) -> None:
        try:
            state = client.quick_connect_check_state(secret)
        except JellyfinAuthError:
            if self._qc_cancelled:
                return
            GLib.idle_add(self._on_quick_connect_failure, "Quick Connect was rejected.")
            return
        except JellyfinError as exc:
            if self._qc_cancelled:
                return
            GLib.idle_add(self._on_quick_connect_failure, str(exc))
            return
        except Exception as exc:
            if self._qc_cancelled:
                return
            log.exception("Quick Connect poll failed")
            GLib.idle_add(self._on_quick_connect_failure, f"Could not reach server: {exc}")
            return
        if self._qc_cancelled or not state.get("Authenticated"):
            return
        try:
            user = client.authenticate_with_quick_connect(secret)
            if self._qc_cancelled:
                return
            name = user.get("Name") or ""
            if name:
                self.settings.username = name
            GLib.idle_add(self._on_login_success, client)
            GLib.idle_add(self._finish_quick_connect)
        except JellyfinError as exc:
            if self._qc_cancelled:
                return
            GLib.idle_add(self._on_quick_connect_failure, str(exc))
        except Exception as exc:
            if self._qc_cancelled:
                return
            log.exception("Quick Connect final auth failed")
            GLib.idle_add(self._on_quick_connect_failure, f"Could not finish sign-in: {exc}")

    def _finish_quick_connect(self) -> bool:
        self._stop_quick_connect_polling()
        self.quick_connect_box.set_visible(False)
        self.quick_connect_spinner.stop()
        return False

    def _stop_quick_connect_polling(self) -> None:
        if self._qc_poll_source:
            GLib.source_remove(self._qc_poll_source)
            self._qc_poll_source = 0
        self._qc_client = None
        self._qc_secret = None

    def _on_quick_connect_cancel(self, _btn) -> None:
        self._qc_cancelled = True
        self._stop_quick_connect_polling()
        self.quick_connect_box.set_visible(False)
        self.quick_connect_spinner.stop()
        self._set_inputs_sensitive(True)

    def _on_quick_connect_failure(self, message: str) -> bool:
        self._stop_quick_connect_polling()
        self.quick_connect_box.set_visible(False)
        self.quick_connect_spinner.stop()
        self._set_inputs_sensitive(True)
        self._set_status(message)
        return False

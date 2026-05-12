"""Login screen — server discovery, Quick Connect, password fallback.

Mirrors the structure of jamjar's login dialog: an `Adw.NavigationView`
with three pages (servers / manual / auth). Quick Connect is the
primary auth path; "Use a password instead" reveals the password form.
"""
from __future__ import annotations

import logging
import threading
from typing import Optional

from gi.repository import Adw, Gdk, GLib, GObject, Gtk

from ..jellyfin.client import JellyfinAuthError, JellyfinClient, JellyfinError
from ..jellyfin.discovery import DiscoveredServer, ServerDiscovery
from ..settings import Settings

log = logging.getLogger(__name__)

QUICK_CONNECT_POLL_INTERVAL_SECONDS = 3


@Gtk.Template(resource_path="/land/rob/stacks/ui/login.ui")
class StacksLoginView(Adw.Bin):
    __gtype_name__ = "StacksLoginView"

    __gsignals__ = {
        "authenticated": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    nav                  = Gtk.Template.Child()
    discovery_status     = Gtk.Template.Child()
    discovered_group     = Gtk.Template.Child()
    rescan_row           = Gtk.Template.Child()
    manual_row           = Gtk.Template.Child()
    address_entry        = Gtk.Template.Child()
    manual_continue      = Gtk.Template.Child()
    quick_connect_view   = Gtk.Template.Child()
    quick_connect_code   = Gtk.Template.Child()
    quick_connect_copy   = Gtk.Template.Child()
    qc_error             = Gtk.Template.Child()
    qc_retry             = Gtk.Template.Child()
    qc_status            = Gtk.Template.Child()
    password_switch_row  = Gtk.Template.Child()
    password_view        = Gtk.Template.Child()
    username_entry       = Gtk.Template.Child()
    password_entry       = Gtk.Template.Child()
    password_back        = Gtk.Template.Child()
    password_signin      = Gtk.Template.Child()
    password_error       = Gtk.Template.Child()

    def __init__(self, *, window) -> None:
        super().__init__()
        self.window = window
        self.settings = Settings.get_default()

        self._discovery: ServerDiscovery | None = None
        self._selected_url: Optional[str] = None
        self._qc_client: JellyfinClient | None = None
        self._qc_secret: Optional[str] = None
        self._qc_poll_source: int = 0
        self._qc_cancelled = False

        self.rescan_row.connect("activated", lambda *_: self._start_discovery())
        self.manual_row.connect("activated", lambda *_: self.nav.push_by_tag("manual"))
        self.manual_continue.connect("clicked", self._on_manual_continue)
        self.quick_connect_copy.connect("clicked", self._on_copy_code)
        self.qc_retry.connect("clicked", lambda *_: self._start_quick_connect())
        self.password_switch_row.connect("activated", lambda *_: self._show_password())
        self.password_back.connect("clicked", lambda *_: self._show_quick_connect_and_retry())
        self.password_signin.connect("clicked", self._on_password_submit)

        GLib.idle_add(self._start_discovery)

    # ------- discovery -------

    def _start_discovery(self) -> bool:
        self.discovery_status.set_title("Looking for Jellyfin servers…")
        self.discovery_status.set_description(
            "Make sure your Jellyfin server is on the same network.")
        self.discovered_group.set_visible(False)
        for child in list(self.discovered_group):
            if isinstance(child, Adw.ActionRow):
                self.discovered_group.remove(child)

        self._discovery = ServerDiscovery(
            on_server=lambda s: GLib.idle_add(self._add_server_row, s))
        self._discovery.start()
        GLib.timeout_add_seconds(4, self._discovery_finished)
        return False

    def _discovery_finished(self) -> bool:
        # If no rows were added, update the status page with the empty state.
        has_any = any(isinstance(c, Adw.ActionRow) for c in self.discovered_group)
        if not has_any:
            self.discovery_status.set_title("No servers found")
            self.discovery_status.set_description(
                "Make sure your server is on the same network, or connect manually below.")
        return False

    def _add_server_row(self, server: DiscoveredServer) -> bool:
        # Flip the status page wording to indicate success the moment we
        # have at least one row in hand.
        count = sum(1 for c in self.discovered_group if isinstance(c, Adw.ActionRow)) + 1
        self.discovery_status.set_title(
            f"Found {count} server" + ("s" if count != 1 else ""))
        self.discovery_status.set_description("")
        self.discovered_group.set_visible(True)

        row = Adw.ActionRow(
            title=GLib.markup_escape_text(server.name),
            subtitle=GLib.markup_escape_text(server.url),
            activatable=True,
        )
        row.add_prefix(Gtk.Image.new_from_icon_name("network-server-symbolic"))
        row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
        row.connect("activated", lambda *_: self._select_server(server.url))
        self.discovered_group.add(row)
        return False

    # ------- server selection / manual entry -------

    def _on_manual_continue(self, _btn) -> None:
        addr = self.address_entry.get_text().strip()
        if not addr:
            return
        if not addr.startswith(("http://", "https://")):
            addr = "http://" + addr
        self._select_server(addr)

    def _select_server(self, url: str) -> None:
        self._selected_url = url
        self.settings.server_url = url
        self.nav.push_by_tag("auth")
        self._show_quick_connect()
        self._start_quick_connect()

    # ------- quick connect -------

    def _show_quick_connect(self) -> None:
        self.password_view.set_visible(False)
        self.quick_connect_view.set_visible(True)

    def _show_quick_connect_and_retry(self) -> None:
        self._show_quick_connect()
        self._start_quick_connect()

    def _show_password(self) -> None:
        self._qc_cancelled = True
        self._stop_quick_connect_polling()
        self.password_view.set_visible(True)
        self.quick_connect_view.set_visible(False)
        self.username_entry.grab_focus()

    def _show_qc_error(self, message: str) -> None:
        self.qc_error.set_label(message)
        self.qc_error.set_visible(True)
        self.qc_retry.set_visible(True)
        self.quick_connect_code.set_label("------")

    def _start_quick_connect(self) -> None:
        url = self._selected_url
        if not url:
            return
        self._qc_cancelled = False
        self._stop_quick_connect_polling()
        self.qc_error.set_visible(False)
        self.qc_retry.set_visible(False)
        self.quick_connect_code.set_label("------")
        threading.Thread(
            target=self._do_quick_connect_initiate,
            args=(url,),
            daemon=True,
            name="stacks-quick-connect",
        ).start()

    def _do_quick_connect_initiate(self, url: str) -> None:
        try:
            client = JellyfinClient(base_url=url, device_id=self.settings.device_id)
            client.system_info()
            if not client.quick_connect_enabled():
                # Server disabled QC — drop to the password form.
                GLib.idle_add(lambda: (self._show_password(), False)[1])
                return
            state = client.quick_connect_initiate()
            secret = state.get("Secret") or ""
            code = state.get("Code") or ""
            if not secret or not code:
                raise JellyfinError("Server did not return a Quick Connect code.")
            GLib.idle_add(self._on_quick_connect_ready, client, secret, code)
        except JellyfinError as exc:
            GLib.idle_add(lambda m=str(exc): (self._show_qc_error(m), False)[1])
        except Exception as exc:
            log.exception("Quick Connect initiation failed")
            msg = f"Could not reach server: {exc}"
            GLib.idle_add(lambda m=msg: (self._show_qc_error(m), False)[1])

    def _on_quick_connect_ready(self, client: JellyfinClient, secret: str, code: str) -> bool:
        if self._qc_cancelled:
            return False
        self._qc_client = client
        self._qc_secret = secret
        self.quick_connect_code.set_label(code)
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
        return True

    def _do_quick_connect_check(self, client: JellyfinClient, secret: str) -> None:
        try:
            state = client.quick_connect_check_state(secret)
        except JellyfinAuthError:
            if not self._qc_cancelled:
                GLib.idle_add(lambda: (self._show_qc_error(
                    "Quick Connect was rejected."), False)[1])
            return
        except JellyfinError as exc:
            if not self._qc_cancelled:
                GLib.idle_add(lambda m=str(exc): (self._show_qc_error(m), False)[1])
            return
        except Exception as exc:
            if self._qc_cancelled:
                return
            log.exception("Quick Connect poll failed")
            msg = f"Could not reach server: {exc}"
            GLib.idle_add(lambda m=msg: (self._show_qc_error(m), False)[1])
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
        except JellyfinError as exc:
            if not self._qc_cancelled:
                GLib.idle_add(lambda m=str(exc): (self._show_qc_error(m), False)[1])
        except Exception as exc:
            if self._qc_cancelled:
                return
            log.exception("Quick Connect final auth failed")
            msg = f"Could not finish sign-in: {exc}"
            GLib.idle_add(lambda m=msg: (self._show_qc_error(m), False)[1])

    def _stop_quick_connect_polling(self) -> None:
        if self._qc_poll_source:
            GLib.source_remove(self._qc_poll_source)
            self._qc_poll_source = 0
        self._qc_client = None
        self._qc_secret = None

    def _on_copy_code(self, _btn) -> None:
        display = Gdk.Display.get_default()
        if display is not None:
            display.get_clipboard().set(self.quick_connect_code.get_label())

    # ------- password -------

    def _on_password_submit(self, _btn) -> None:
        url = self._selected_url
        if not url:
            return
        username = self.username_entry.get_text().strip()
        password = self.password_entry.get_text()
        if not username:
            return
        self._set_password_inputs_sensitive(False)
        self.password_error.set_visible(False)
        threading.Thread(
            target=self._do_password_login,
            args=(url, username, password),
            daemon=True,
            name="stacks-login",
        ).start()

    def _do_password_login(self, url: str, username: str, password: str) -> None:
        try:
            client = JellyfinClient(base_url=url, device_id=self.settings.device_id)
            client.system_info()
            client.authenticate(username, password)
            self.settings.username = username
            GLib.idle_add(self._on_login_success, client)
        except JellyfinError as exc:
            GLib.idle_add(self._on_password_failure, str(exc))
        except Exception as exc:
            log.exception("Login failed")
            GLib.idle_add(self._on_password_failure,
                          f"Could not reach server: {exc}")

    def _set_password_inputs_sensitive(self, sensitive: bool) -> None:
        for w in (self.password_signin, self.password_back, self.username_entry,
                  self.password_entry):
            w.set_sensitive(sensitive)

    def _on_password_failure(self, message: str) -> bool:
        self._set_password_inputs_sensitive(True)
        self.password_error.set_label(message)
        self.password_error.set_visible(True)
        return False

    # ------- finalize -------

    def _on_login_success(self, client: JellyfinClient) -> bool:
        self._qc_cancelled = True
        self._stop_quick_connect_polling()
        self.window.library_manager.remember_credentials(
            self.settings.username, client.token or "")
        self.emit("authenticated", client)
        return False

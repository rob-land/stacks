"""Main application window."""
from __future__ import annotations

import logging

from gi.repository import Adw, Gio, GLib, Gtk

from .jellyfin.client import JellyfinClient
from .library.manager import LibraryManager
from .settings import Settings
from .widgets.library_view import StacksLibraryView
from .widgets.login_view import StacksLoginView
from .widgets.reader_view import StacksReaderView

log = logging.getLogger(__name__)


@Gtk.Template(resource_path="/land/rob/stacks/ui/window.ui")
class StacksWindow(Adw.ApplicationWindow):
    __gtype_name__ = "StacksWindow"

    main_stack: Gtk.Stack = Gtk.Template.Child()
    toast_overlay: Adw.ToastOverlay = Gtk.Template.Child()

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        log.info("StacksWindow init")
        self.settings = Settings.get_default()
        self.library_manager = LibraryManager()
        self.client: JellyfinClient | None = None

        self._login_view: StacksLoginView | None = None
        self._library_view: StacksLibraryView | None = None
        self._reader_view: StacksReaderView | None = None

        # Reading-session tracker only counts time when the window is focused
        # and the reader view is on top — keeps "30 minutes today" honest if
        # the user switched apps or popped open the library mid-read.
        self.library_manager.sessions.set_active_predicate(self._reader_is_active)
        self.connect("close-request", self._on_close_request)

        # Session-manager inhibit cookie; 0 = no inhibit held. Released on
        # close-request and whenever the reader view stops being on top.
        self._inhibit_cookie: int = 0
        self.settings.connect("keep-screen-on", self._refresh_idle_inhibit)

        self._install_help_overlay()

        # Suite-standard window action: any child widget can fire a
        # toast via widget.activate_action("win.toast", GLib.Variant("s", msg)).
        toast_action = Gio.SimpleAction.new("toast", GLib.VariantType.new("s"))
        toast_action.connect("activate",
            lambda _a, p: self.toast_overlay.add_toast(Adw.Toast.new(p.get_string())))
        self.add_action(toast_action)

        self._connect_existing_account_or_login()

    # Public API ----------------------------------------------------------------------

    def show_toast(self, message: str, *, timeout: int = 3) -> None:
        toast = Adw.Toast(title=message, timeout=timeout)
        self.toast_overlay.add_toast(toast)

    def open_local_book(self, path: str) -> None:
        book = self.library_manager.import_local(path)
        if book is None:
            self.show_toast("Could not open that book")
            return
        self.show_reader(book)

    def show_reader(self, book) -> None:
        log.info("show_reader: id=%s file=%s", book.item_id, book.file_path)
        if self._reader_view is None:
            self._reader_view = StacksReaderView(window=self)
            self.main_stack.add_named(self._reader_view, "reader")
            self._reader_view.connect("back", lambda *_: self.show_library())
        self._reader_view.load_book(book)
        self.main_stack.set_visible_child_name("reader")
        self._refresh_idle_inhibit()

    def show_library(self) -> None:
        log.info("show_library")
        # Leaving the reader (back button, sign out, etc.) closes the session
        # so its active_seconds get flushed to the DB.
        self.library_manager.end_reading_session()
        if self._library_view is None:
            self._library_view = StacksLibraryView(window=self)
            self.main_stack.add_named(self._library_view, "library")
            self._library_view.connect("book-activated", self._on_book_activated)
        self.main_stack.set_visible_child_name("library")
        self._library_view.refresh()
        self._refresh_idle_inhibit()

    def show_login(self) -> None:
        if self._login_view is None:
            self._login_view = StacksLoginView(window=self)
            self.main_stack.add_named(self._login_view, "login")
            self._login_view.connect("authenticated", self._on_authenticated)
        self.main_stack.set_visible_child_name("login")
        self._refresh_idle_inhibit()

    def sign_out(self) -> None:
        self.library_manager.end_reading_session()
        # Fire-and-forget the logout POST off-main-thread so a slow or
        # unreachable server doesn't freeze the UI; we don't care about
        # the result — local state clears immediately either way.
        if self.client is not None:
            client = self.client
            app = self.get_application()
            if app is not None and getattr(app, "runner", None) is not None:
                app.runner.submit(client.logout)
            else:
                # Tests or no-runner paths: best-effort sync call.
                try:
                    client.logout()
                except Exception:
                    log.exception("Failed to revoke Jellyfin token")
        self.library_manager.forget_credentials()
        self.settings.user_id = ""
        self.settings.username = ""
        self.show_login()
        self.show_toast("Signed out")

    def handle_session_expired(self) -> None:
        """Drop the stale token and bounce the user back to login."""
        self.library_manager.end_reading_session()
        self.client = None
        self.library_manager.forget_credentials()
        self.show_login()
        self.show_toast("Session expired — please sign in again")

    # Internals -----------------------------------------------------------------------

    def _install_help_overlay(self) -> None:
        builder = Gtk.Builder.new_from_resource(
            "/land/rob/stacks/ui/help-overlay.ui"
        )
        overlay = builder.get_object("help_overlay")
        self.set_help_overlay(overlay)

    def _connect_existing_account_or_login(self) -> None:
        token = self.library_manager.load_token()
        url = self.settings.server_url
        user_id = self.settings.user_id
        if token and url and user_id:
            self.client = JellyfinClient(
                base_url=url,
                device_id=self.settings.device_id,
                token=token,
                user_id=user_id,
            )
            self.library_manager.attach_client(self.client)
            self.show_library()
        else:
            self.show_login()

    def _on_authenticated(self, _view, client: JellyfinClient) -> None:
        self.client = client
        self.library_manager.attach_client(client)
        self.show_library()

    def _on_book_activated(self, _view, book) -> None:
        log.info("book-activated signal received: %s", book.item_id)
        self.show_reader(book)

    def _reader_is_active(self) -> bool:
        return (
            self.is_active()
            and self.main_stack.get_visible_child_name() == "reader"
        )

    def _on_close_request(self, *_args) -> bool:
        # GTK delivers close-request before the window tears down, giving us a
        # last chance to flush the in-flight reading session to disk.
        self.library_manager.end_reading_session()
        self._release_idle_inhibit()
        return False  # let GTK proceed with the close

    def _refresh_idle_inhibit(self, *_args) -> None:
        app = self.get_application()
        if app is None:
            return
        should_inhibit = (
            self.settings.keep_screen_on
            and self.main_stack.get_visible_child_name() == "reader"
        )
        if should_inhibit and not self._inhibit_cookie:
            # Returns 0 if the session manager / portal isn't reachable; we'll
            # just retry the next time this is called, which is harmless.
            self._inhibit_cookie = app.inhibit(
                self, Gtk.ApplicationInhibitFlags.IDLE, "Reading"
            )
        elif not should_inhibit and self._inhibit_cookie:
            self._release_idle_inhibit()

    def _release_idle_inhibit(self) -> None:
        if not self._inhibit_cookie:
            return
        app = self.get_application()
        if app is not None:
            app.uninhibit(self._inhibit_cookie)
        self._inhibit_cookie = 0

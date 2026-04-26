"""Library browse + download view."""
from __future__ import annotations

import logging

from gi.repository import Adw, GLib, GObject, Gtk

from .book_card import BookCard

log = logging.getLogger(__name__)


@Gtk.Template(resource_path="/io/github/robland/Finlit/ui/library.ui")
class FinlitLibraryView(Adw.Bin):
    __gtype_name__ = "FinlitLibraryView"

    __gsignals__ = {
        "book-activated": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    library_stack: Gtk.Stack = Gtk.Template.Child()
    books_flow: Gtk.FlowBox = Gtk.Template.Child()
    refresh_button: Gtk.Button = Gtk.Template.Child()
    search_entry: Gtk.SearchEntry = Gtk.Template.Child()

    def __init__(self, *, window) -> None:
        super().__init__()
        self.window = window
        self.manager = window.library_manager
        self.refresh_button.connect("clicked", lambda *_: self.refresh(force=True))
        self.search_entry.connect("search-changed", self._on_search_changed)
        self._search_query = ""
        self._populate_from_local()

    # Public ------------------------------------------------------------------------

    def refresh(self, *, force: bool = False) -> None:
        self._populate_from_local()
        if not self.manager._client:
            return
        self.library_stack.set_visible_child_name("loading" if force else self.library_stack.get_visible_child_name() or "loading")
        self.manager.fetch_remote_books_async(self._on_remote_loaded)

    def _populate_from_local(self) -> None:
        books = self.manager.local_books()
        self._render_books(books)

    def _on_remote_loaded(self, books, error) -> None:
        if error is not None:
            self.window.show_toast(f"Could not refresh library: {error}")
            self._populate_from_local()
            return
        self._render_books(books)

    def _render_books(self, books) -> None:
        for child in list(self.books_flow):
            self.books_flow.remove(child)
        filtered = self._filter(books)
        if not filtered:
            self.library_stack.set_visible_child_name("empty")
            return
        for book in filtered:
            card = BookCard(book)
            card.connect("clicked", self._on_card_clicked, book)
            self.books_flow.append(card)
        self.library_stack.set_visible_child_name("grid")

    def _filter(self, books):
        if not self._search_query:
            return books
        q = self._search_query.lower()
        return [
            b for b in books
            if q in b.title.lower()
            or any(q in author.lower() for author in b.authors)
            or q in (b.series or "").lower()
        ]

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_query = entry.get_text().strip()
        self._populate_from_local()

    def _on_card_clicked(self, _card, book) -> None:
        if book.downloaded and book.file_path:
            self.emit("book-activated", book)
            return
        self.window.show_toast(f"Downloading {book.title}…")

        def on_done(error):
            if error is not None:
                self.window.show_toast(f"Download failed: {error}")
                return
            updated = self.manager.get_local_book(book.item_id)
            if updated is not None:
                self.window.show_toast(f"Downloaded {updated.title}")
                self._populate_from_local()
                self.emit("book-activated", updated)

        self.manager.download_async(book, on_done=on_done)

"""Library browse + download view.

Three top-level tabs:

* **Reading** — books with progress 0% < p < 99%, sorted by most-recent
  open. This is the first thing the user sees once authenticated.
* **Authors** — alphabetical by surname; clicking an author drills down
  to a sub-page that lists their books in title order.
* **All** — flat grid of every book in the library, used when the user
  wants a wide overview rather than the per-author flow.

Population is incremental: we first paint whatever's in the local DB
(immediate, no network) and then stream pages off Jellyfin in the
background, repainting as each batch lands.
"""
from __future__ import annotations

import logging
import unicodedata
from typing import Dict, List, Optional

from gi.repository import Adw, GLib, GObject, Gtk

from ..jellyfin.client import JellyfinAuthError
from ..library.models import LocalBook
from .book_card import BookCard
from .stats_view import StacksStatsView

log = logging.getLogger(__name__)


@Gtk.Template(resource_path="/land/rob/stacks/ui/library.ui")
class StacksLibraryView(Adw.Bin):
    __gtype_name__ = "StacksLibraryView"

    __gsignals__ = {
        "book-activated": (GObject.SignalFlags.RUN_FIRST, None, (object,)),
    }

    nav_view: Adw.NavigationView = Gtk.Template.Child()
    view_stack: Adw.ViewStack = Gtk.Template.Child()
    refresh_button: Gtk.Button = Gtk.Template.Child()
    search_entry: Gtk.SearchEntry = Gtk.Template.Child()
    search_bar: Gtk.SearchBar = Gtk.Template.Child()

    reading_stack: Gtk.Stack = Gtk.Template.Child()
    reading_flow: Gtk.FlowBox = Gtk.Template.Child()

    authors_stack: Gtk.Stack = Gtk.Template.Child()
    authors_list: Gtk.ListBox = Gtk.Template.Child()

    all_stack: Gtk.Stack = Gtk.Template.Child()
    all_flow: Gtk.FlowBox = Gtk.Template.Child()
    loading_banner: Gtk.Label = Gtk.Template.Child()

    stats_container: Gtk.Box = Gtk.Template.Child()

    def __init__(self, *, window) -> None:
        super().__init__()
        self.window = window
        self.manager = window.library_manager

        self.refresh_button.connect("clicked", lambda *_: self.refresh(force=True))
        self.search_entry.connect("search-changed", self._on_search_changed)
        self.view_stack.connect("notify::visible-child-name", self._on_tab_changed)

        self._search_query = ""
        self._cards_by_id: Dict[str, BookCard] = {}
        self._all_books: List[LocalBook] = []
        self._loaded_local_once = False
        self._stats_view = StacksStatsView(window=window)
        self.stats_container.append(self._stats_view)
        # Keep flow population off the GTK frame. We chunk inserts so a
        # 1000+ book library doesn't freeze the UI on first paint.
        self._all_render_token = 0
        self._reading_render_token = 0
        self._dirty: set[str] = set()  # tab names whose grid is out of date

    # Public ------------------------------------------------------------------

    def refresh(self, *, force: bool = False) -> None:
        """Re-render from cache and (if signed in) refetch from the server."""
        self._populate_from_local()
        if self._active_tab() == "stats":
            self._stats_view.refresh()
        self._maybe_auto_open()
        if self.manager._client is None:
            return
        if force or not self._loaded_local_once:
            self._show_loading_indicators()
        self._loaded_local_once = True

        def on_page(merged: List[LocalBook], fetched: int, total: int) -> None:
            self._merge_into_state(merged)
            # Mark every grid dirty, but only re-render the lightweight ones
            # mid-sync (Reading + Authors). Rebuilding the All grid on every
            # 200-book page would tear down the user's scroll position
            # repeatedly; that one waits for on_done.
            self._mark_dirty()
            if "reading" in self._dirty:
                self._dirty.discard("reading")
                self._render_reading()
            if "authors" in self._dirty:
                self._dirty.discard("authors")
                self._render_authors()
            self._kickoff_cover_prefetch(merged)
            if total > 0 and fetched < total:
                self.loading_banner.set_label(f"Loaded {fetched}/{total} books…")
                self.loading_banner.set_visible(True)
            else:
                self.loading_banner.set_visible(False)

        def on_done(error: Optional[Exception]) -> None:
            self.loading_banner.set_visible(False)
            self._mark_dirty()
            self._render_active_tab()
            if isinstance(error, JellyfinAuthError):
                self.window.handle_session_expired()
                return
            if error is not None:
                self.window.show_toast(f"Could not refresh library: {error}")

        self.manager.fetch_remote_books_paginated_async(on_page, on_done)

    def _maybe_auto_open(self) -> None:
        # Debug helper: with STACKS_DEBUG_AUTOOPEN=<id>, programmatically
        # trigger the click handler for the first downloaded book whose
        # item_id starts with that value. Lets us reproduce open-book bugs
        # in headless test runs without needing real GTK pointer events.
        import os as _os
        target = _os.environ.get("STACKS_DEBUG_AUTOOPEN")
        if not target:
            return
        for book in self._all_books:
            if book.item_id.startswith(target) and book.downloaded:
                log.info("STACKS_DEBUG_AUTOOPEN: triggering click for %s", book.item_id)
                GLib.idle_add(lambda b=book: (self._on_card_clicked(None, b), False)[1])
                return
        log.warning("STACKS_DEBUG_AUTOOPEN: no downloaded book matches %r", target)

    # Tab/data plumbing -------------------------------------------------------

    def _populate_from_local(self) -> None:
        books = self.manager.local_books()
        self._all_books = books
        self._mark_dirty()
        # Render the visible tab now; the others render lazily when their
        # tab becomes active.
        self._render_active_tab()
        # Try to display covers we already have on disk.
        for book in books:
            self._kickoff_cover_for(book)

    def _show_loading_indicators(self) -> None:
        if not self._all_books:
            self.reading_stack.set_visible_child_name("loading")
            self.authors_stack.set_visible_child_name("loading")
            self.all_stack.set_visible_child_name("loading")

    def _merge_into_state(self, page: List[LocalBook]) -> None:
        index = {b.item_id: i for i, b in enumerate(self._all_books)}
        for book in page:
            if book.item_id in index:
                self._all_books[index[book.item_id]] = book
            else:
                self._all_books.append(book)

    def _kickoff_cover_prefetch(self, books: List[LocalBook]) -> None:
        for book in books:
            self._kickoff_cover_for(book)

    def _kickoff_cover_for(self, book: LocalBook) -> None:
        def on_ready(b: LocalBook, path):
            if not path:
                return
            card = self._cards_by_id.get(b.item_id)
            if card is not None:
                card.set_cover_path(path)
        self.manager.prefetch_cover_async(book, on_ready)

    # Rendering --------------------------------------------------------------

    def _mark_dirty(self) -> None:
        self._dirty.update({"reading", "authors", "all"})

    def _active_tab(self) -> str:
        return self.view_stack.get_visible_child_name() or "reading"

    def _render_active_tab(self) -> None:
        active = self._active_tab()
        # Reading is small (only in-progress books) and Authors is cheap
        # (<300 rows), so refresh both eagerly whenever something changes.
        # The All grid is the expensive one — render only when it's the
        # active tab, so a 1000-book library doesn't churn the widget tree
        # in the background.
        renderers = {
            "reading": self._render_reading,
            "authors": self._render_authors,
            "all": self._render_all,
        }
        for name in ("reading", "authors"):
            if name in self._dirty:
                self._dirty.discard(name)
                renderers[name]()
        if active == "all" and "all" in self._dirty:
            self._dirty.discard("all")
            renderers["all"]()

    def _render_all_views(self) -> None:
        # Used by the search-changed path: we want all tabs to reflect the
        # current filter. Mark dirty and re-render whatever is active; other
        # tabs catch up on tab change.
        self._mark_dirty()
        self._render_active_tab()

    def _filter_books(self, books: List[LocalBook]) -> List[LocalBook]:
        if not self._search_query:
            return books
        q = _normalize(self._search_query)
        return [
            b for b in books
            if q in _normalize(b.title)
            or q in _normalize(b.series or "")
            or any(q in _normalize(a) for a in b.authors)
        ]

    def _render_reading(self) -> None:
        in_progress = [b for b in self._all_books if 0.5 < (b.progress or 0.0) < 99.0]
        in_progress = self._filter_books(in_progress)
        in_progress.sort(key=lambda b: (b.last_opened_at or 0.0), reverse=True)
        if not in_progress:
            self.reading_stack.set_visible_child_name("empty")
            _clear_flow(self.reading_flow)
            return
        self._reading_render_token += 1
        self._populate_flow_chunked(
            self.reading_flow, in_progress, token_attr="_reading_render_token",
            chunk=24,
        )
        self.reading_stack.set_visible_child_name("grid")

    def _render_all(self) -> None:
        books = self._filter_books(self._all_books)
        books.sort(key=lambda b: (b.title_sort_key, b.author_sort_key))
        if not books:
            self.all_stack.set_visible_child_name("empty")
            _clear_flow(self.all_flow)
            return
        self._all_render_token += 1
        self._populate_flow_chunked(
            self.all_flow, books, token_attr="_all_render_token", chunk=48,
        )
        self.all_stack.set_visible_child_name("grid")

    def _populate_flow_chunked(
        self,
        flow: Gtk.FlowBox,
        books: List[LocalBook],
        *,
        token_attr: str,
        chunk: int,
    ) -> None:
        """Insert ``books`` into ``flow`` a chunk at a time, yielding to the
        GTK main loop between chunks so the UI stays responsive even with
        hundreds of items.
        """
        _clear_flow(flow)
        token = getattr(self, token_attr)
        index = [0]

        def step() -> bool:
            # If the data has been replaced underneath us, stop scheduling
            # additional chunks for this render pass.
            if getattr(self, token_attr) != token:
                return False
            i = index[0]
            end = min(i + chunk, len(books))
            for j in range(i, end):
                book = books[j]
                card = BookCard(book)
                card.connect("clicked", self._on_card_clicked, book)
                flow.append(card)
                self._cards_by_id[book.item_id] = card
                cached = self.manager.cover_path_for(book)
                if cached:
                    card.set_cover_path(cached)
            index[0] = end
            if end >= len(books):
                return False
            return True

        # Render the first chunk synchronously so the user sees content
        # immediately, then yield for the rest.
        step()
        if index[0] < len(books):
            GLib.idle_add(step, priority=GLib.PRIORITY_DEFAULT_IDLE)

    def _render_authors(self) -> None:
        groups: Dict[str, List[LocalBook]] = {}
        for book in self._all_books:
            author = book.primary_author or "Unknown author"
            groups.setdefault(author, []).append(book)

        # Apply search across the author *and* their book titles.
        if self._search_query:
            q = _normalize(self._search_query)
            groups = {
                author: books for author, books in groups.items()
                if q in _normalize(author)
                or any(q in _normalize(b.title) for b in books)
            }

        ordered = sorted(groups.items(), key=lambda pair: (
            _author_sort(pair[0]),
            pair[0].lower(),
        ))

        # Rebuild the listbox.
        for child in list(self.authors_list):
            self.authors_list.remove(child)

        if not ordered:
            self.authors_stack.set_visible_child_name("empty")
            return

        for author, books in ordered:
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(author),
                subtitle=f"{len(books)} book" if len(books) == 1 else f"{len(books)} books",
                activatable=True,
            )
            row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
            row.connect("activated", lambda _r, a=author, bs=books: self._open_author(a, bs))
            self.authors_list.append(row)

        self.authors_stack.set_visible_child_name("list")

    def _open_author(self, author: str, books: List[LocalBook]) -> None:
        page = _AuthorPage(author=author, books=books, parent=self)
        self.nav_view.push(page)

    # Events -----------------------------------------------------------------

    def _on_tab_changed(self, *_args) -> None:
        log.debug("tab changed -> %s", self._active_tab())
        if self._active_tab() == "stats":
            self._stats_view.refresh()
        self._render_active_tab()

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_query = entry.get_text().strip()
        self._render_all_views()

    def _on_card_clicked(self, _card, book: LocalBook) -> None:
        # Always look up the freshest copy — the BookCard captures a snapshot
        # at creation time, but a download initiated from a previous click
        # may have flipped 'downloaded' to True since.
        latest = self.manager.get_local_book(book.item_id) or book
        log.info(
            "card click: item=%s title=%r downloaded=%s file_path=%r",
            latest.item_id, latest.title, latest.downloaded, latest.file_path,
        )
        if latest.downloaded and latest.file_path:
            self.emit("book-activated", latest)
            return
        self.window.show_toast(f"Downloading {latest.title}…")

        def on_done(error):
            if isinstance(error, JellyfinAuthError):
                self.window.handle_session_expired()
                return
            if error is not None:
                log.warning("download error: %s", error)
                self.window.show_toast(f"Download failed: {error}")
                return
            updated = self.manager.get_local_book(latest.item_id)
            if updated is None:
                log.warning("download finished but DB has no row for %s", latest.item_id)
                return
            log.info("download done: %s -> %s", updated.item_id, updated.file_path)
            self.window.show_toast(f"Downloaded {updated.title}")
            self._populate_from_local()
            self.emit("book-activated", updated)

        self.manager.download_async(latest, on_done=on_done)


class _AuthorPage(Adw.NavigationPage):
    """A pushed sub-page that lists every book by a given author."""

    __gtype_name__ = "StacksAuthorPage"

    def __init__(self, *, author: str, books: List[LocalBook], parent: StacksLibraryView) -> None:
        super().__init__(title=author, tag=f"author:{author}")
        self._parent = parent

        toolbar = Adw.ToolbarView()
        header = Adw.HeaderBar()
        toolbar.add_top_bar(header)

        scroller = Gtk.ScrolledWindow(hscrollbar_policy=Gtk.PolicyType.NEVER)
        clamp = Adw.Clamp(maximum_size=1200, tightening_threshold=600)
        flow = Gtk.FlowBox(
            homogeneous=False,
            row_spacing=18,
            column_spacing=18,
            margin_top=18,
            margin_bottom=18,
            margin_start=18,
            margin_end=18,
            selection_mode=Gtk.SelectionMode.NONE,
            min_children_per_line=1,
            max_children_per_line=8,
            valign=Gtk.Align.START,
        )
        clamp.set_child(flow)
        scroller.set_child(clamp)
        toolbar.set_content(scroller)

        ordered = sorted(books, key=lambda b: b.title_sort_key)
        for book in ordered:
            card = BookCard(book)
            card.connect("clicked", self._on_card_clicked, book)
            flow.append(card)
            parent._cards_by_id[book.item_id] = card
            cached = parent.manager.cover_path_for(book)
            if cached:
                card.set_cover_path(cached)

        self.set_child(toolbar)

    def _on_card_clicked(self, _card, book: LocalBook) -> None:
        # Pop back to root before opening the reader so navigation stays clean.
        self._parent.nav_view.pop_to_tag("root")
        self._parent._on_card_clicked(_card, book)


# Helpers --------------------------------------------------------------------


def _clear_flow(flow: Gtk.FlowBox) -> None:
    for child in list(flow):
        flow.remove(child)


def _normalize(text: str) -> str:
    """Casefolded, accent-insensitive search key."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    return stripped.casefold()


def _author_sort(author: str) -> str:
    from ..library.models import _author_sort_key
    return _author_sort_key(author)

"""Coordinates the local library, downloads, and sync."""
from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, List, Optional, Sequence

from gi.repository import GLib

from ..async_utils import run_in_background
from ..jellyfin.client import JellyfinAuthError, JellyfinBook, JellyfinClient
from ..settings import Settings, user_cache_dir, user_data_dir
from .database import Database
from .models import Bookmark, Highlight, LocalBook, ReadingProgress, ReadingSession
from .secret import clear_token, lookup_token, store_token
from .sessions import SessionTracker
from .sync import SyncEngine

log = logging.getLogger(__name__)


class LibraryManager:
    def __init__(self) -> None:
        self.settings = Settings.get_default()
        self.books_dir = os.path.join(user_data_dir(), "books")
        self.covers_dir = os.path.join(user_cache_dir(), "covers")
        os.makedirs(self.books_dir, exist_ok=True)
        os.makedirs(self.covers_dir, exist_ok=True)
        self.db = Database(os.path.join(user_data_dir(), "stacks.db"))
        self.sync = SyncEngine(self.db)
        # Default predicate counts the session as active whenever it's running;
        # the window installs a tighter predicate that also checks focus +
        # which view is on top.
        self.sessions = SessionTracker(self.db, is_active=lambda: True)
        self._client: JellyfinClient | None = None
        self._cover_pool = ThreadPoolExecutor(
            max_workers=4, thread_name_prefix="stacks-cover"
        )
        self._cover_inflight: set[str] = set()
        self._cover_inflight_lock = threading.Lock()

    # Auth ---------------------------------------------------------------------------

    def attach_client(self, client: JellyfinClient) -> None:
        self._client = client
        self.sync.attach(client)
        self.settings.server_url = client.base_url
        if client.user_id:
            self.settings.user_id = client.user_id
        if client.token and client.user_id and self.settings.username:
            store_token(client.base_url, self.settings.username, client.token)
        self.sync.schedule()

    def remember_credentials(self, username: str, token: str) -> None:
        self.settings.username = username
        store_token(self.settings.server_url, username, token)

    def load_token(self) -> Optional[str]:
        username = self.settings.username
        url = self.settings.server_url
        if not username or not url:
            return None
        return lookup_token(url, username)

    def forget_credentials(self) -> None:
        if self.settings.username and self.settings.server_url:
            clear_token(self.settings.server_url, self.settings.username)
        self._client = None
        self.sync.attach(None)

    # Library --------------------------------------------------------------------------

    def local_books(self) -> List[LocalBook]:
        return self.db.all_books()

    def get_local_book(self, item_id: str) -> Optional[LocalBook]:
        return self.db.get_book(item_id)

    def merge_remote(self, remote_books: Sequence[JellyfinBook]) -> List[LocalBook]:
        existing = {b.item_id: b for b in self.db.all_books()}
        merged: list[LocalBook] = []
        for r in remote_books:
            current = existing.get(r.item_id)
            # Take the higher of local/remote progress so we don't lose offline reading.
            progress = current.progress if current else 0.0
            if r.server_played_pct > progress:
                progress = r.server_played_pct
            local = LocalBook(
                item_id=r.item_id,
                title=r.name,
                authors=r.authors,
                series=r.series,
                overview=r.overview or (current.overview if current else ""),
                file_format=r.file_format or (current.file_format if current else ""),
                file_path=current.file_path if current else "",
                cover_path=current.cover_path if current else None,
                server_url=self.settings.server_url,
                progress=progress,
                downloaded=bool(current and current.downloaded and os.path.exists(current.file_path or "")),
                last_opened_at=current.last_opened_at if current else 0.0,
                sort_title=r.sort_name or r.name,
                cover_url=r.cover_url or "",
            )
            self.db.upsert_book(local)
            merged.append(local)
        return merged

    def fetch_remote_books_async(self, callback: Callable[[List[LocalBook] | None, Exception | None], None]) -> None:
        if self._client is None:
            callback(None, RuntimeError("Not signed in"))
            return

        def worker() -> None:
            try:
                merged_all: list[LocalBook] = []

                def on_page(page: List[JellyfinBook], fetched: int, total: int) -> bool:
                    merged = self.merge_remote(page)
                    merged_all.extend(merged)
                    return True

                # iter_books drives the pagination; we just consume.
                for _ in self._client.iter_books(on_page=on_page):
                    pass
                GLib.idle_add(lambda: callback(merged_all, None))
            except Exception as exc:
                log.exception("Failed to fetch remote books")
                GLib.idle_add(lambda exc=exc: callback(None, exc))

        run_in_background(worker)

    def fetch_remote_books_paginated_async(
        self,
        on_page: Callable[[List[LocalBook], int, int], None],
        on_done: Callable[[Optional[Exception]], None],
    ) -> None:
        """Stream remote books in pages, calling ``on_page`` per batch.

        Both callbacks are dispatched on the GTK main thread. ``fetched`` is the
        cumulative count after this page; ``total`` is the server's reported total
        (may be 0 on early pages until the server replies).
        """
        if self._client is None:
            on_done(RuntimeError("Not signed in"))
            return

        def worker() -> None:
            try:
                def page_cb(page: List[JellyfinBook], fetched: int, total: int) -> bool:
                    merged = self.merge_remote(page)
                    GLib.idle_add(lambda: (on_page(merged, fetched, total), False)[1])
                    return True

                for _ in self._client.iter_books(on_page=page_cb):
                    pass
                GLib.idle_add(lambda: on_done(None))
            except Exception as exc:
                log.exception("Failed to fetch remote books")
                GLib.idle_add(lambda exc=exc: on_done(exc))

        run_in_background(worker)

    # Cover prefetch -----------------------------------------------------------------

    def cover_path_for(self, book: LocalBook) -> Optional[str]:
        if book.cover_path and os.path.exists(book.cover_path):
            return book.cover_path
        return None

    def prefetch_cover_async(
        self,
        book: LocalBook,
        on_ready: Callable[[LocalBook, Optional[str]], None],
    ) -> None:
        """Download a small cover thumbnail in the background, if missing.

        ``on_ready(book, path_or_None)`` runs on the GTK thread when complete.
        """
        existing = self.cover_path_for(book)
        if existing:
            on_ready(book, existing)
            return
        if not book.cover_url or self._client is None:
            on_ready(book, None)
            return
        with self._cover_inflight_lock:
            if book.item_id in self._cover_inflight:
                return
            self._cover_inflight.add(book.item_id)

        def worker() -> None:
            client = self._client
            dest = os.path.join(self.covers_dir, f"{book.item_id}.jpg")
            try:
                if client is None:
                    raise RuntimeError("client gone")
                client.download_cover(book.cover_url, dest)
                book.cover_path = dest
                self.db.update_book_paths(book.item_id, cover_path=dest)
                GLib.idle_add(lambda: (on_ready(book, dest), False)[1])
            except Exception:
                log.exception("Cover prefetch failed for %s", book.item_id)
                GLib.idle_add(lambda: (on_ready(book, None), False)[1])
            finally:
                with self._cover_inflight_lock:
                    self._cover_inflight.discard(book.item_id)

        self._cover_pool.submit(worker)

    # Downloading --------------------------------------------------------------------

    def download_async(
        self,
        book: LocalBook,
        on_progress: Callable[[float], None] | None = None,
        on_done: Callable[[Optional[Exception]], None] | None = None,
    ) -> None:
        if self._client is None:
            if on_done:
                on_done(RuntimeError("Not signed in"))
            return

        def worker() -> None:
            try:
                ext = (book.file_format or "").lower()
                # Resolve container/extension on demand if the index didn't carry it.
                if not ext or ext == "binary":
                    try:
                        details = self._client.fetch_media_source(book.item_id)
                        sources = details.get("MediaSources") or []
                        if sources:
                            ext = (sources[0].get("Container") or "").lower() or ext
                    except Exception:
                        log.exception("Could not fetch media source for %s", book.item_id)
                if not ext or ext == "binary":
                    ext = "epub"
                dest = os.path.join(self.books_dir, f"{book.item_id}.{ext}")
                self._client.download_book(book.item_id, dest)
                cover_path = book.cover_path
                if book.cover_url and not (cover_path and os.path.exists(cover_path)):
                    cover_path = os.path.join(self.covers_dir, f"{book.item_id}.jpg")
                    try:
                        self._client.download_cover(book.cover_url, cover_path)
                    except Exception:
                        log.exception("Cover download failed")
                book.file_format = ext
                book.file_path = dest
                book.cover_path = cover_path
                book.downloaded = True
                self.db.upsert_book(book)
                if on_done:
                    GLib.idle_add(lambda: on_done(None))
            except Exception as exc:
                log.exception("Download failed")
                if on_done:
                    GLib.idle_add(lambda exc=exc: on_done(exc))

        run_in_background(worker)

    def import_local(self, path: str) -> Optional[LocalBook]:
        if not os.path.isfile(path):
            return None
        item_id = f"local:{os.path.basename(path)}"
        ext = os.path.splitext(path)[1].lstrip(".").lower() or "epub"
        dest = os.path.join(self.books_dir, f"{item_id}.{ext}")
        if os.path.abspath(path) != os.path.abspath(dest):
            shutil.copyfile(path, dest)
        title = os.path.splitext(os.path.basename(path))[0]
        book = LocalBook(
            item_id=item_id,
            title=title,
            authors=[],
            series="",
            overview="",
            file_format=ext,
            file_path=dest,
            cover_path=None,
            server_url="",
            progress=0.0,
            downloaded=True,
            last_opened_at=time.time(),
            sort_title=title,
            cover_url="",
        )
        self.db.upsert_book(book)
        return book

    # Reading state ------------------------------------------------------------------

    def save_progress(self, book_id: str, chapter_index: int, chapter_pct: float, overall_pct: float) -> None:
        progress = ReadingProgress(
            book_id=book_id,
            chapter_index=chapter_index,
            chapter_percent=chapter_pct,
            overall_percent=overall_pct,
        )
        self.db.save_progress(progress)
        self.db.touch_book(book_id, time.time())
        self.sync.schedule()

    def load_progress(self, book_id: str) -> Optional[ReadingProgress]:
        return self.db.load_progress(book_id)

    # Annotations --------------------------------------------------------------------

    def highlights_for_chapter(self, book_id: str, chapter_index: int) -> List[Highlight]:
        return self.db.highlights_for_chapter(book_id, chapter_index)

    def add_highlight(self, highlight: Highlight) -> None:
        self.db.add_highlight(highlight)
        self.sync.schedule()

    def update_note(self, highlight_id: str, note: str) -> None:
        self.db.update_highlight_note(highlight_id, note, time.time())
        self.sync.schedule()

    def remove_highlight(self, highlight_id: str) -> None:
        self.db.delete_highlight(highlight_id)
        self.sync.schedule()

    def all_highlights(self, book_id: str) -> List[Highlight]:
        return self.db.highlights_for_book(book_id)

    def add_bookmark(self, bookmark: Bookmark) -> None:
        self.db.add_bookmark(bookmark)
        self.sync.schedule()

    def remove_bookmark(self, bookmark_id: str) -> None:
        self.db.delete_bookmark(bookmark_id)
        self.sync.schedule()

    def bookmarks(self, book_id: str) -> List[Bookmark]:
        return self.db.bookmarks_for_book(book_id)

    # Reading sessions ----------------------------------------------------------------

    def start_reading_session(self, book_id: str) -> None:
        self.sessions.start(book_id)

    def end_reading_session(self) -> None:
        self.sessions.end()

    def reading_sessions(self) -> List[ReadingSession]:
        return self.db.all_sessions()

    def reading_seconds_by_day(self) -> dict[str, float]:
        return self.db.seconds_by_day()

    def reading_seconds_by_day_for_book(self, book_id: str) -> dict[str, float]:
        return self.db.seconds_by_day_for_book(book_id)

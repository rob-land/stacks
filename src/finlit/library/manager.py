"""Coordinates the local library, downloads, and sync."""
from __future__ import annotations

import logging
import os
import shutil
import threading
import time
from typing import Callable, List, Optional

from gi.repository import GLib

from ..jellyfin.client import JellyfinBook, JellyfinClient
from ..settings import Settings, user_cache_dir, user_data_dir
from .database import Database
from .models import Bookmark, Highlight, LocalBook, ReadingProgress
from .secret import clear_token, lookup_token, store_token
from .sync import SyncEngine

log = logging.getLogger(__name__)


class LibraryManager:
    def __init__(self) -> None:
        self.settings = Settings.get_default()
        self.books_dir = os.path.join(user_data_dir(), "books")
        self.covers_dir = os.path.join(user_cache_dir(), "covers")
        os.makedirs(self.books_dir, exist_ok=True)
        os.makedirs(self.covers_dir, exist_ok=True)
        self.db = Database(os.path.join(user_data_dir(), "finlit.db"))
        self.sync = SyncEngine(self.db)
        self._client: JellyfinClient | None = None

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

    def merge_remote(self, remote_books: List[JellyfinBook]) -> List[LocalBook]:
        existing = {b.item_id: b for b in self.db.all_books()}
        merged: list[LocalBook] = []
        for r in remote_books:
            current = existing.get(r.item_id)
            local = LocalBook(
                item_id=r.item_id,
                title=r.name,
                authors=r.authors,
                series=r.series,
                overview=r.overview,
                file_format=r.file_format,
                file_path=current.file_path if current else "",
                cover_path=current.cover_path if current else None,
                server_url=self.settings.server_url,
                progress=current.progress if current else r.server_played_pct,
                downloaded=bool(current and current.downloaded and os.path.exists(current.file_path or "")),
                last_opened_at=current.last_opened_at if current else 0.0,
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
                remote = self._client.list_books()
                merged = self.merge_remote(remote)
                GLib.idle_add(lambda: callback(merged, None))
            except Exception as exc:
                log.exception("Failed to fetch remote books")
                GLib.idle_add(lambda: callback(None, exc))

        threading.Thread(target=worker, daemon=True, name="finlit-list-books").start()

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
                ext = (book.file_format or "epub").lower()
                if not ext or ext == "binary":
                    ext = "epub"
                dest = os.path.join(self.books_dir, f"{book.item_id}.{ext}")
                self._client.download_book(book.item_id, dest)
                cover_path = book.cover_path
                remote_book = next(
                    (b for b in self._client.list_books() if b.item_id == book.item_id),
                    None,
                )
                if remote_book and remote_book.cover_url:
                    cover_path = os.path.join(self.covers_dir, f"{book.item_id}.jpg")
                    try:
                        self._client.download_cover(remote_book.cover_url, cover_path)
                    except Exception:
                        log.exception("Cover download failed")
                book.file_path = dest
                book.cover_path = cover_path
                book.downloaded = True
                self.db.upsert_book(book)
                if on_done:
                    GLib.idle_add(lambda: on_done(None))
            except Exception as exc:
                log.exception("Download failed")
                if on_done:
                    GLib.idle_add(lambda: on_done(exc))

        threading.Thread(target=worker, daemon=True, name="finlit-download").start()

    def import_local(self, path: str) -> Optional[LocalBook]:
        if not os.path.isfile(path):
            return None
        item_id = f"local:{os.path.basename(path)}"
        ext = os.path.splitext(path)[1].lstrip(".").lower() or "epub"
        dest = os.path.join(self.books_dir, f"{item_id}.{ext}")
        if os.path.abspath(path) != os.path.abspath(dest):
            shutil.copyfile(path, dest)
        book = LocalBook(
            item_id=item_id,
            title=os.path.splitext(os.path.basename(path))[0],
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
